"""Đăng Reels bằng trình duyệt đã đăng nhập Facebook (giống ReelHub).

* Mỗi tài khoản Facebook có một hồ sơ Google Chrome riêng trong thư mục dữ liệu (browser/<mã>).
  App CHỈ dùng Google Chrome có sẵn trên máy. Bạn TỰ đăng nhập trong cửa sổ đó – app không bao giờ thấy hay lưu mật khẩu.
* Quét Page: đọc danh sách Page tài khoản quản lý từ Meta Business Suite bằng phiên đăng nhập đó.
* Đăng Reel: mở trình soạn Reels của Business Suite cho đúng Page → tải video → điền mô tả → Tiếp → Chia sẻ.
* Mọi thao tác chạy tuần tự trên MỘT luồng riêng (Playwright yêu cầu vậy và 1 hồ sơ chỉ mở được 1 lần).
* Lỗi: chụp màn hình vào thư mục browser_logs để xem Facebook đang hiện gì.

Facebook hay đổi giao diện: nút được tìm theo chữ hiển thị (tiếng Việt và tiếng Anh) thay vì mã ẩn, nên ít hỏng hơn;
khi hỏng, ảnh chụp lỗi cho biết bước nào cần sửa.
"""
from __future__ import annotations

import os
import queue
import re
import threading
import time
from concurrent.futures import Future
from pathlib import Path

from ..paths import data_dir
from ..util import now_vn

COMPOSER_URL = os.environ.get("SCOUT_FB_COMPOSER",
                              "https://business.facebook.com/latest/reels_composer/?asset_id={page_id}")
PAGES_URL = os.environ.get("SCOUT_FB_PAGES_URL", "https://business.facebook.com/content_management")
HOME_URL = os.environ.get("SCOUT_FB_HOME", "https://www.facebook.com/")
GRAPH = "https://graph.facebook.com/v21.0"
PROFILE_URL = "https://www.facebook.com/profile.php?id={uid}"
COOKIE_DOMAIN = "facebook.com"

NEXT_RE = re.compile(r"^\s*(Tiếp|Tiếp tục|Next|Continue)\s*$", re.I)
SHARE_RE = re.compile(r"^\s*(Chia sẻ|Chia sẻ ngay|Đăng|Đăng ngay|Share|Share now|Publish|Post)\s*$", re.I)
DONE_RE = re.compile(r"(đã chia sẻ|đã đăng|thước phim của bạn đã|reel của bạn đã|reel đã được|your reel (is|has been|was)|"
                     r"reel (shared|published|posted)|has been shared|đang xử lý thước phim|processing your reel)", re.I)
BLOCK_RE = re.compile(r"(checkpoint|two_step_verification|/login)", re.I)


class BrowserError(RuntimeError):
    def __init__(self, msg: str, shot: str = ""):
        super().__init__(msg + (f" (ảnh chụp: {shot})" if shot else ""))
        self.shot = shot


def profiles_dir() -> Path:
    d = data_dir() / "browser"
    d.mkdir(parents=True, exist_ok=True)
    return d


def logs_dir() -> Path:
    d = data_dir() / "browser_logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def available() -> str:
    """'' nếu dùng được, ngược lại lý do."""
    try:
        import playwright.sync_api  # noqa: F401
        return ""
    except Exception as e:  # noqa: BLE001
        return f"Bản app này thiếu thành phần trình duyệt (playwright): {e}"


class BrowserWorker:
    """Một luồng duy nhất giữ Playwright; các yêu cầu xếp hàng và chạy lần lượt."""

    def __init__(self, channel: str | None = None, headless_default: bool = False):
        self.channel = channel if channel is not None else os.environ.get("SCOUT_BROWSER_CHANNEL", "chrome")
        self.headless_default = headless_default
        self.q: queue.Queue = queue.Queue()
        self.current = ""
        self._pw = None
        self._thread: threading.Thread | None = None
        self.stop_login = threading.Event()

    # ------------------------------------------------------------------ hạ tầng
    def _ensure(self):
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="fb-browser")
        self._thread.start()

    def _loop(self):
        while True:
            label, fn, args, fut = self.q.get()
            self.current = label
            try:
                if self._pw is None:
                    from playwright.sync_api import sync_playwright
                    self._pw = sync_playwright().start()
                fut.set_result(fn(*args))
            except BaseException as e:  # noqa: BLE001
                fut.set_exception(e)
            finally:
                self.current = ""

    def call(self, label: str, fn, *args, timeout: float | None = None):
        why = available()
        if why:
            raise BrowserError(why)
        self._ensure()
        fut: Future = Future()
        self.q.put((label, fn, args, fut))
        return fut.result(timeout=timeout)

    def pending(self) -> int:
        return self.q.qsize() + (1 if self.current else 0)

    def _open(self, key: str, headless: bool):
        prof = profiles_dir() / re.sub(r"[^\w.-]", "_", key)
        prof.mkdir(parents=True, exist_ok=True)
        kw = dict(user_data_dir=str(prof), headless=headless, viewport=None if not headless else {"width": 1366, "height": 900},
                  args=["--start-maximized", "--disable-blink-features=AutomationControlled"], locale="vi-VN")
        chans = [self.channel] if self.channel not in ("auto", "") else ["chrome", None]   # "auto" chỉ dùng khi kiểm thử
        last = None
        for ch in chans:
            try:
                return self._pw.chromium.launch_persistent_context(**({**kw, "channel": ch} if ch else kw))
            except Exception as e:  # noqa: BLE001
                last = e
        if "chrome" in chans and ("not found" in str(last).lower() or "executable" in str(last).lower()):
            raise BrowserError("Máy chưa cài Google Chrome – tải tại https://www.google.com/chrome/ rồi thử lại")
        raise BrowserError(f"Không mở được Google Chrome: {last}")

    @staticmethod
    def _shot(page, tag: str) -> str:
        try:
            p = logs_dir() / f"{now_vn():%Y%m%d-%H%M%S}-{re.sub(r'[^\w]', '_', tag)[:40]}.png"
            page.screenshot(path=str(p), full_page=False)
            return str(p)
        except Exception:  # noqa: BLE001
            return ""

    @staticmethod
    def _uid(ctx) -> str:
        for c in ctx.cookies():
            if c.get("name") == "c_user" and COOKIE_DOMAIN in c.get("domain", ""):
                return c.get("value", "")
        return ""

    # ------------------------------------------------------------------ đăng nhập
    def login(self, key: str, wait_sec: int = 600) -> dict:
        """Mở cửa sổ để bạn tự đăng nhập; trả về {uid, name} khi thấy đăng nhập xong."""
        self.stop_login.clear()

        def run():
            ctx = self._open(key, headless=False)
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(HOME_URL, wait_until="domcontentloaded")
                end = time.time() + wait_sec
                while time.time() < end and not self.stop_login.is_set():
                    uid = self._uid(ctx)
                    if uid and not BLOCK_RE.search(page.url):
                        page.wait_for_timeout(1500)
                        return {"uid": uid, "name": self._name(page, uid)}
                    page.wait_for_timeout(1500)
                raise BrowserError("Hết thời gian chờ đăng nhập (10 phút) hoặc cửa sổ đã bị đóng")
            finally:
                ctx.close()
        return self.call("Đăng nhập Facebook", run)

    @staticmethod
    def _name(page, uid: str) -> str:
        try:
            page.goto(PROFILE_URL.format(uid=uid), wait_until="domcontentloaded")
            page.wait_for_timeout(2000)
            t = page.title() or ""
            return re.sub(r"\s*[|–-]\s*Facebook\s*$", "", re.sub(r"^\(\d+\)\s*", "", t)).strip() or uid
        except Exception:  # noqa: BLE001
            return uid

    def show(self, key: str, url: str = HOME_URL) -> None:
        """'Hiện trình duyệt': mở cửa sổ của tài khoản cho bạn tự xem/xử lý checkpoint; chờ đến khi bạn đóng."""
        def run():
            ctx = self._open(key, headless=False)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(url, wait_until="domcontentloaded")
            try:
                ctx.wait_for_event("close", timeout=0)
            except Exception:  # noqa: BLE001
                pass
        return self.call("Hiện trình duyệt", run)

    # ------------------------------------------------------------------ quét Page
    def scan_pages(self, key: str, headless: bool = True) -> list[dict]:
        """Danh sách Page tài khoản quản lý: [{id, name, username, access_token, tasks, picture}]"""
        def run():
            ctx = self._open(key, headless=headless)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                if not self._uid(ctx):
                    raise BrowserError("Tài khoản chưa đăng nhập – bấm 'Đăng nhập lại'")
                page.goto(PAGES_URL, wait_until="domcontentloaded")
                page.wait_for_timeout(4000)
                if BLOCK_RE.search(page.url):
                    raise BrowserError("Facebook yêu cầu đăng nhập lại/xác minh – bấm 'Hiện trình duyệt' để xử lý",
                                       self._shot(page, "checkpoint"))
                html = page.content()
                tok = next(iter(re.findall(r'"(EAAG[A-Za-z0-9]{40,})"', html) + re.findall(r"(EAAG[A-Za-z0-9]{40,})", html)), "")
                pages: list[dict] = []
                if tok:
                    url = (f"{GRAPH}/me/accounts?fields=id,name,username,access_token,tasks,category,link,"
                           f"picture{{url}}&limit=100&access_token={tok}")
                    for _ in range(30):
                        r = page.request.get(url)
                        data = r.json() if r.ok else {}
                        pages += data.get("data", [])
                        url = (data.get("paging") or {}).get("next")
                        if not url:
                            break
                if not pages:
                    pages = self._pages_from_dom(page)
                if not pages:
                    raise BrowserError("Không đọc được danh sách Page", self._shot(page, "scan"))
                return pages
            finally:
                ctx.close()
        return self.call("Quét Page bằng trình duyệt", run)

    @staticmethod
    def _pages_from_dom(page) -> list[dict]:
        page.goto("https://www.facebook.com/pages/?category=your_pages", wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
        for _ in range(8):
            page.mouse.wheel(0, 3000)
            page.wait_for_timeout(700)
        links = page.eval_on_selector_all(
            "a[href*='facebook.com/']", "els=>els.map(e=>[e.href,(e.innerText||'').trim()]).filter(x=>x[1])")
        out, seen = [], set()
        for href, text in links:
            m = re.search(r"profile\.php\?id=(\d+)", href) or re.search(r"facebook\.com/(\d{6,})/?$", href)
            if m and m.group(1) not in seen and len(text) < 120 and "\n" not in text:
                seen.add(m.group(1))
                out.append({"id": m.group(1), "name": text, "tasks": ["CREATE_CONTENT"]})
        return out

    # ------------------------------------------------------------------ đăng Reel
    def post_reel(self, key: str, page_id: str, video: str, caption: str, headless: bool | None = None,
                  upload_timeout: int = 900) -> dict:
        headless = self.headless_default if headless is None else headless

        def run():
            ctx = self._open(key, headless=headless)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            step = "mở trình soạn Reels"
            try:
                page.goto(COMPOSER_URL.format(page_id=page_id), wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
                if BLOCK_RE.search(page.url):
                    raise BrowserError("Facebook yêu cầu đăng nhập lại/xác minh (checkpoint) – bấm 'Hiện trình duyệt'",
                                       self._shot(page, "checkpoint"))
                step = "tải video lên"
                inp = page.locator("input[type=file]").first
                inp.wait_for(state="attached", timeout=45000)
                inp.set_input_files(video)
                step = "điền mô tả"
                box = page.locator("[contenteditable=true][role=textbox], div[contenteditable=true], textarea").first
                box.wait_for(state="visible", timeout=90000)
                box.click()
                page.keyboard.insert_text(caption)
                page.wait_for_timeout(800)
                step = "bấm Tiếp"
                deadline = time.time() + upload_timeout
                shared = False
                while time.time() < deadline:
                    share = page.get_by_role("button", name=SHARE_RE)
                    if share.count() and share.last.is_enabled():
                        step = "bấm Chia sẻ"
                        share.last.click()
                        shared = True
                        break
                    nxt = page.get_by_role("button", name=NEXT_RE)
                    if nxt.count() and nxt.last.is_enabled():
                        nxt.last.click()
                        page.wait_for_timeout(1500)
                        continue
                    page.wait_for_timeout(2000)          # video còn đang tải lên → nút còn mờ
                if not shared:
                    raise BrowserError("Hết thời gian chờ video tải lên/nút Chia sẻ", self._shot(page, "timeout"))
                step = "chờ Facebook xác nhận"
                end = time.time() + 300
                start_url = page.url
                while time.time() < end:
                    txt = page.locator("body").inner_text(timeout=10000)
                    if DONE_RE.search(txt) or page.url != start_url:
                        page.wait_for_timeout(2000)
                        return {"url": f"https://www.facebook.com/{page_id}/reels/", "video_id": ""}
                    page.wait_for_timeout(2000)
                raise BrowserError("Đã bấm Chia sẻ nhưng chưa thấy Facebook xác nhận – kiểm tra Page trước khi đăng lại",
                                   self._shot(page, "confirm"))
            except BrowserError:
                raise
            except Exception as e:  # noqa: BLE001
                raise BrowserError(f"Lỗi ở bước {step}: {type(e).__name__}: {str(e)[:200]}", self._shot(page, step))
            finally:
                ctx.close()
        return self.call(f"Đăng Reel · {Path(video).name}", run)


_worker: BrowserWorker | None = None


def worker() -> BrowserWorker:
    global _worker
    if _worker is None:
        _worker = BrowserWorker()
    return _worker
