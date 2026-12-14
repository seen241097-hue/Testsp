"""Tải video TikTok / Douyin không logo, tích hợp trong MKT-TALLC.

* TikTok → snaptik.vn ; Douyin → fdown.vn/douyin-video-downloader.
* App tự mở trang bằng Google Chrome (chạy ẩn), dán link, bấm "Tải xuống", lấy link MP4 không logo và lưu file.
* Lưu kèm file .txt cùng tên chứa mô tả gốc → khi đăng chọn "Giữ tiêu đề + hashtag gốc" là dùng được ngay.
* Mỗi video chỉ tải 1 lần (nhớ theo mã video).
Trang tải là dịch vụ của bên thứ ba: khi họ đổi giao diện, app báo lỗi kèm ảnh chụp trong browser_logs.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

from .paths import data_dir
from .util import fmt_vn, now_vn

SITES = {
    "tiktok": {"name": "TikTok", "page": "https://snaptik.vn/", "folder": "TikTok"},
    "douyin": {"name": "Douyin", "page": "https://fdown.vn/douyin-video-downloader", "folder": "Douyin"},
}
LINK_RE = {
    "tiktok": re.compile(r"https?://(?:[\w-]+\.)?tiktok\.com/\S+", re.I),
    "douyin": re.compile(r"https?://(?:[\w-]+\.)?(?:douyin\.com|iesdouyin\.com)/\S+", re.I),
}
ST_WAIT, ST_RUN, ST_DONE, ST_ERR, ST_SKIP = "Chờ", "Đang tải", "Xong", "Lỗi", "Đã tải trước đó"


def default_folder(site: str) -> str:
    return str(Path.home() / "Videos" / "MKT-TALLC" / SITES[site]["folder"])


def extract_links(site: str, text: str) -> list[str]:
    """Lấy link từ đoạn dán (kể cả khi dán cả câu chia sẻ của app TikTok/Douyin)."""
    out = []
    for m in LINK_RE[site].findall(text or ""):
        u = m.rstrip(".,;!）)】]\"'")
        if u not in out:
            out.append(u)
    return out


def video_key(site: str, url: str) -> str:
    m = re.search(r"/(?:video|photo)/(\d{8,})", url) or re.search(r"modal_id=(\d{8,})", url)
    return f"{site}:{m.group(1)}" if m else f"{site}:{hashlib.sha1(url.encode()).hexdigest()[:16]}"


def safe_title(t: str, n: int = 70) -> str:
    t = re.sub(r"#\S+|@\S+", "", t or "")
    t = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", t)
    t = re.sub(r"\s+", " ", t).strip().rstrip(".")
    return t[:n].strip() or "video"


# ---------------------------------------------------------------- thao tác trên từng trang tải
def _snaptik(page, url: str, timeout_ms: int) -> tuple[str, str, dict]:
    page.goto(SITES["tiktok"]["page"], wait_until="domcontentloaded", timeout=60000)
    page.fill("#url", url)
    before = _page_error(page)
    page.click("#submit")
    # chỉ nút tải thật (có downloadFile hoặc link http) – trang còn có liên kết bài viết "Cách tải video TikTok không logo"
    link = page.locator("a[onclick*='downloadFile'], a[href^='http']",
                        has_text=re.compile(r"Không Logo|No Watermark|Without Watermark", re.I)).first
    _wait_result(page, link, timeout_ms, "snaptik.vn", before)
    onclick = link.get_attribute("onclick") or ""
    m = re.search(r"downloadFile\(\s*this\s*,\s*'([^']+)'", onclick)
    href = link.get_attribute("href") or ""
    video = m.group(1) if m else (href if href.startswith("http") else "")
    if not video:
        raise RuntimeError("Không đọc được link MP4 không logo trên snaptik.vn")
    title = ""
    for sel in (".down .left p", ".down p", ".down img"):
        loc = page.locator(sel).first
        if loc.count():
            title = (loc.inner_text() if sel != ".down img" else loc.get_attribute("alt")) or ""
            if title.strip():
                break
    return video, title.strip(), {"Referer": "https://www.tiktok.com/"}


def _fdown(page, url: str, timeout_ms: int) -> tuple[str, str, dict]:
    page.goto(SITES["douyin"]["page"], wait_until="domcontentloaded", timeout=60000)
    page.fill("#dy-url", url)
    before = _page_error(page)
    page.click("#btn-dy-download")
    link = page.locator("#dy-result a", has_text=re.compile(r"không logo|no watermark", re.I)).first
    _wait_result(page, link, timeout_ms, "fdown.vn", before)
    video = link.get_attribute("href") or ""
    if not video.startswith("http"):
        video = page.evaluate("h=>new URL(h, location.href).href", video)
    title = ""
    t = page.locator("#dy-result .tk-result__title").first
    if t.count():
        title = t.inner_text()
    return video, title.strip(), {"Referer": SITES["douyin"]["page"]}


def _wait_result(page, link, timeout_ms: int, site_name: str, before: str = ""):
    """Chờ link tải xuất hiện; thấy thông báo lỗi MỚI của trang thì dừng sớm."""
    end = time.time() + timeout_ms / 1000
    while time.time() < end:
        if link.count():
            return
        err = _page_error(page)
        if err and err != before:
            raise RuntimeError(f"{site_name}: {err}")
        page.wait_for_timeout(500)
    raise RuntimeError(f"{site_name} không trả kết quả (link sai, video riêng tư hoặc trang đổi giao diện)")


def _page_error(page) -> str:
    try:
        for sel in (".alert", ".error", "[class*=error]", "#alert", ".message"):
            loc = page.locator(sel)
            for i in range(min(loc.count(), 5)):
                if loc.nth(i).is_visible():
                    txt = loc.nth(i).inner_text().strip()
                    if txt:
                        return txt[:200]
    except Exception:  # noqa: BLE001
        pass
    return ""


HANDLERS = {"tiktok": _snaptik, "douyin": _fdown}


# ---------------------------------------------------------------- hàng đợi tải
class Downloader:
    def __init__(self, worker=None, history_path: Path | None = None):
        self._worker = worker
        self.jobs: list[dict] = []
        self.lock = threading.Lock()
        self.hist_path = history_path or data_dir() / "downloads.json"
        self.history = self._load()
        self._running = False
        self.visible = False

    @property
    def worker(self):
        if self._worker is None:
            from .facebook.browser import BrowserWorker
            self._worker = BrowserWorker()            # luồng trình duyệt riêng, không chờ việc đăng bài
        return self._worker

    def _load(self) -> dict:
        try:
            return json.loads(self.hist_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _save(self):
        self.hist_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.hist_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.history, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.hist_path)

    def add(self, site: str, text: str, folder: str, sidecar: bool = True, redownload: bool = False,
            visible: bool = False) -> list[dict]:
        links = extract_links(site, text)
        if not links:
            raise ValueError(f"Không thấy link {SITES[site]['name']} nào trong nội dung đã dán")
        folder = folder or default_folder(site)
        Path(folder).mkdir(parents=True, exist_ok=True)
        added = []
        with self.lock:
            self.visible = visible
            for u in links:
                key = video_key(site, u)
                old = self.history.get(key)
                job = {"id": uuid.uuid4().hex[:10], "site": site, "url": u, "key": key, "folder": folder,
                       "sidecar": sidecar, "status": ST_WAIT, "title": "", "file": "", "size": 0, "error": "",
                       "created": fmt_vn(now_vn())}
                if old and not redownload and Path(old.get("file", "")).exists():
                    job.update(status=ST_SKIP, file=old["file"], title=old.get("title", ""), size=old.get("size", 0))
                self.jobs.insert(0, job)
                added.append(job)
            self.jobs = self.jobs[:500]
        self._kick()
        return added

    def _kick(self):
        with self.lock:
            if self._running:
                return
            self._running = True
        threading.Thread(target=self._run, daemon=True, name="downloader").start()

    def _run(self):
        try:
            while True:
                with self.lock:
                    job = next((j for j in reversed(self.jobs) if j["status"] == ST_WAIT), None)
                    if not job:
                        self._running = False
                        return
                    job["status"] = ST_RUN
                try:
                    self.worker.call(f"Tải {SITES[job['site']]['name']}", self._download, job)
                except Exception as e:  # noqa: BLE001
                    with self.lock:
                        job.update(status=ST_ERR, error=str(e)[:300])
                time.sleep(1.5)                         # nghỉ giữa các video, tránh bị trang tải chặn
        finally:
            with self.lock:
                self._running = False

    def _download(self, job: dict):
        """Chạy trong luồng Playwright của worker."""
        w = self.worker
        ctx = self._ctx_for(w)
        page = ctx.new_page()                    # mỗi video 1 tab mới trong cùng 1 cửa sổ Chrome
        try:
            try:
                video, title, headers = HANDLERS[job["site"]](page, job["url"], 60000)
                r = ctx.request.get(video, headers=headers, timeout=300000)
                body = r.body() if r.ok else b""
                if not r.ok or len(body) < 30000 or (body[4:8] != b"ftyp" and b"ftyp" not in body[:64]):
                    raise RuntimeError(f"File tải về không phải video MP4 (mã {r.status}, {len(body)} byte)")
            except Exception as e:
                from .facebook.browser import BrowserWorker
                shot = BrowserWorker._shot(page, f"tai_{job['site']}")
                raise RuntimeError(f"{e}" + (f" (ảnh chụp: {shot})" if shot else "")) from e
            vid = job["key"].split(":", 1)[1]
            name = f"{safe_title(title)} {vid}.mp4"
            path = Path(job["folder"]) / name
            path.write_bytes(body)
            if job["sidecar"] and title:
                path.with_suffix(".txt").write_text(title, encoding="utf-8")
            with self.lock:
                job.update(status=ST_DONE, title=title, file=str(path), size=len(body))
                self.history[job["key"]] = {"file": str(path), "title": title, "size": len(body),
                                            "at": fmt_vn(now_vn()), "url": job["url"]}
                self._save()
        finally:
            try:
                page.close()
            except Exception:  # noqa: BLE001
                pass

    def _ctx_for(self, w):
        """Một Chrome cho việc tải (giữ mở, mỗi video 1 tab). Đổi chế độ hiện/ẩn thì mở lại."""
        cur = getattr(self, "_br", None)
        if cur and cur[1] == self.visible and cur[0].is_connected():
            return cur[2]
        if cur:
            try:
                cur[0].close()
            except Exception:  # noqa: BLE001
                pass
        browser, last = None, None
        for ch in ([w.channel] if w.channel not in ("auto", "") else ["chrome", None]):
            try:
                kw = {"headless": not self.visible}
                browser = w._pw.chromium.launch(**({**kw, "channel": ch} if ch else kw))
                break
            except Exception as e:  # noqa: BLE001
                last = e
        if browser is None:
            raise RuntimeError(f"Không mở được Google Chrome: {last}")
        ctx = browser.new_context(locale="vi-VN", accept_downloads=True)
        self._br = (browser, self.visible, ctx)
        return ctx

    def public(self) -> dict:
        with self.lock:
            return {"jobs": [dict(j) for j in self.jobs[:300]], "running": self._running,
                    "defaults": {k: default_folder(k) for k in SITES}}

    def clear(self):
        with self.lock:
            self.jobs = [j for j in self.jobs if j["status"] in (ST_WAIT, ST_RUN)]


_dl: Downloader | None = None


def downloader() -> Downloader:
    global _dl
    if _dl is None:
        _dl = Downloader()
    return _dl


def open_folder(path: str):
    p = Path(path)
    p = p if p.is_dir() else p.parent
    if os.name == "nt":
        os.startfile(str(p))  # noqa: S606
