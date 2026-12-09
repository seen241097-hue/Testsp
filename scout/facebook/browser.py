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
POST_COMPOSER_URL = os.environ.get("SCOUT_FB_POST_COMPOSER",
                                   "https://business.facebook.com/latest/composer/?asset_id={page_id}")
ADD_MEDIA_RE = re.compile(r"(Thêm ảnh\/video|Ảnh\/video|Thêm video|Add photo\/video|Photo\/video|Add video)", re.I)
PAGES_URL = os.environ.get("SCOUT_FB_PAGES_URL", "https://business.facebook.com/content_management")
ADS_URLS = ["https://adsmanager.facebook.com/adsmanager/manage/campaigns", "https://business.facebook.com/adsmanager/manage/campaigns"]
TOKEN_URLS = [PAGES_URL, "https://business.facebook.com/latest/home", "https://business.facebook.com/business_locations",
              "https://adsmanager.facebook.com/adsmanager/manage/campaigns"]
HOME_URL = os.environ.get("SCOUT_FB_HOME", "https://www.facebook.com/")
GRAPH = "https://graph.facebook.com/v21.0"
PROFILE_URL = "https://www.facebook.com/profile.php?id={uid}"
COOKIE_DOMAIN = "facebook.com"

NEXT_RE = re.compile(r"^\s*(Tiếp|Tiếp tục|Next|Continue)\s*$", re.I)
SHARE_RE = re.compile(r"^\s*(Chia sẻ|Chia sẻ ngay|Đăng|Đăng ngay|Đăng bài|Share|Share now|Publish|Post)\s*$", re.I)
DONE_RE = re.compile(r"(đã chia sẻ|đã đăng|bài viết của bạn đã|your post (is|has been|was)|post (shared|published)|thước phim của bạn đã|reel của bạn đã|reel đã được|your reel (is|has been|was)|"
                     r"reel (shared|published|posted)|has been shared|đang xử lý thước phim|processing your reel)", re.I)
UPLOAD_RE = re.compile(r"(Thêm video|Tải video lên|Tải lên|Chọn video|Chọn tệp|Upload video|Upload|Add video|Select video|Kéo và thả|Drag and drop)", re.I)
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
        self.last_scan: dict = {}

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
            name = re.sub(r"\s*[|–-]\s*Facebook\s*$", "", re.sub(r"^\(\d+\)\s*", "", t)).strip()
            return uid if not name or name.lower() == "facebook" else name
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
        """Mọi Page tài khoản quản lý: Page cá nhân + Page trong các doanh nghiệp (Business portfolio).

        Lấy mã truy cập từ phiên đăng nhập Business Suite/Ads Manager rồi đọc qua Graph API:
          /me/accounts, /me/businesses → owned_pages + client_pages (đủ trang, mỗi trang 100).
        Không lấy được mã → đọc danh sách trên facebook.com (cuộn đến hết). Kết quả ghi vào self.last_scan để báo.
        """
        def run():
            ctx = self._open(key, headless=headless)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                if not self._uid(ctx):
                    raise BrowserError("Tài khoản chưa đăng nhập – bấm 'Đăng nhập lại'")
                tok = self._find_token(page)
                info = {"method": "", "personal": 0, "business": 0, "businesses": [], "errors": [], "name": ""}
                pages: dict[str, dict] = {}
                if tok:
                    info["method"] = "token"
                    me = self._gget(page, f"{GRAPH}/me?fields=id,name&access_token={tok}")
                    info["name"] = me.get("name", "")
                    fields = "id,name,username,access_token,tasks,category,link,picture{url}"
                    for pg in self._gall(page, f"{GRAPH}/me/accounts?fields={fields}&limit=100&access_token={tok}", info):
                        pg["source"] = "me"              # có trong /me/accounts = tài khoản có vai trò trực tiếp trên Page
                        pages[pg["id"]] = pg
                    info["personal"] = len(pages)
                    for biz in self._gall(page, f"{GRAPH}/me/businesses?fields=id,name&limit=100&access_token={tok}", info):
                        n0 = len(pages)
                        for edge in ("owned_pages", "client_pages"):
                            for pg in self._gall(page, f"{GRAPH}/{biz['id']}/{edge}?fields={fields}&limit=100&access_token={tok}", info):
                                pg["business"] = biz.get("name", "") or biz["id"]
                                if pg["id"] in pages:
                                    pages[pg["id"]].setdefault("business", pg["business"])
                                else:
                                    pages[pg["id"]] = pg
                        info["businesses"].append(f"{biz.get('name')}: {len(pages) - n0}")
                    info["business"] = len(pages) - info["personal"]
                if not pages:
                    info["method"] = "dom"
                    for pg in self._pages_from_dom(page):
                        pages[pg["id"]] = pg
                self.last_scan = info
                if not pages:
                    raise BrowserError("Không đọc được danh sách Page", self._shot(page, "scan"))
                return list(pages.values())
            finally:
                ctx.close()
        return self.call("Quét Page bằng trình duyệt", run)

    def _find_token(self, page) -> str:
        """Mã truy cập trong trang Business Suite/Ads Manager của phiên đăng nhập (thử lần lượt nhiều trang)."""
        for url in TOKEN_URLS:
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(3500)
            except Exception:  # noqa: BLE001
                continue
            if "checkpoint" in page.url:
                raise BrowserError("Facebook yêu cầu xác minh tài khoản (checkpoint) – bấm 'Hiện trình duyệt' để xử lý",
                                   self._shot(page, "checkpoint"))
            if BLOCK_RE.search(page.url):
                continue                             # trang này đòi đăng nhập riêng → thử trang khác
            html = page.content()
            for tok in dict.fromkeys(re.findall(r"(EAA[A-Za-z0-9]{30,})", html)):
                if self._gget(page, f"{GRAPH}/me?fields=id&access_token={tok}").get("id"):
                    return tok
        return ""

    def ads_token(self, key: str, headless: bool = True) -> dict:
        """Quyền đọc Trình quản lý quảng cáo từ phiên đăng nhập: {"token", "cookie", "ua"}.
        Mã của Ads Manager gắn với phiên trình duyệt → mọi lời gọi sau phải gửi kèm cookie phiên đó."""
        def run():
            ctx = self._open(key, headless=headless)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                if not self._uid(ctx):
                    raise BrowserError("Tài khoản chưa đăng nhập – bấm 'Đăng nhập lại' ở Acc FB")
                for url in ADS_URLS:
                    try:
                        page.goto(url, wait_until="domcontentloaded", timeout=60000)
                        page.wait_for_timeout(5000)
                    except Exception:  # noqa: BLE001
                        continue
                    if "checkpoint" in page.url:
                        raise BrowserError("Facebook yêu cầu xác minh tài khoản – bấm 'Hiện trình duyệt' ở Acc FB",
                                           self._shot(page, "checkpoint"))
                    html = page.content()
                    for tok in dict.fromkeys(re.findall(r"(EAA[A-Za-z0-9]{30,})", html)):
                        if "data" in self._gget(page, f"{GRAPH}/me/adaccounts?limit=1&fields=id&access_token={tok}"):
                            cookie = "; ".join(f"{c['name']}={c['value']}" for c in ctx.cookies()
                                               if c.get("domain", "").endswith(COOKIE_DOMAIN))
                            return {"token": tok, "cookie": cookie, "ua": page.evaluate("navigator.userAgent"),
                                    "graph": GRAPH}
                raise BrowserError("Không lấy được quyền đọc quảng cáo – mở Trình quản lý quảng cáo một lần bằng "
                                   "'Hiện trình duyệt' ở Acc FB rồi thử lại", self._shot(page, "ads"))
            finally:
                ctx.close()
        return self.call("Kết nối Trình quản lý quảng cáo", run)

    @staticmethod
    def _gget(page, url: str) -> dict:
        try:
            r = page.request.get(url, timeout=30000)
            return r.json() if r.ok else {"error": (r.json() if "json" in (r.headers.get("content-type") or "") else {})}
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    def _gall(self, page, url: str, info: dict) -> list[dict]:
        out = []
        for _ in range(60):                          # tối đa 6.000 mục
            data = self._gget(page, url)
            if "data" not in data:
                err = data.get("error") or {}
                info["errors"].append(str(err.get("error", err))[:200] if isinstance(err, dict) else str(err)[:200])
                break
            out += data["data"]
            url = (data.get("paging") or {}).get("next")
            if not url:
                break
        return out

    @staticmethod
    def _pages_from_dom(page) -> list[dict]:
        page.goto("https://www.facebook.com/pages/?category=your_pages", wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
        last, same = -1, 0
        for _ in range(150):                         # cuộn đến khi không còn Page mới (tối đa ~150 lần)
            page.mouse.wheel(0, 4000)
            page.wait_for_timeout(900)
            n = page.eval_on_selector_all("a[href*='facebook.com/']", "els=>els.length")
            same = same + 1 if n == last else 0
            if same >= 4:
                break
            last = n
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
        return self._post("reel", key, page_id, video, caption, headless, upload_timeout)

    def post_video(self, key: str, page_id: str, video: str, caption: str, headless: bool | None = None,
                   upload_timeout: int = 900) -> dict:
        """Đăng video dạng BÀI VIẾT (không phải Reels) bằng trình soạn bài viết của Business Suite."""
        return self._post("video", key, page_id, video, caption, headless, upload_timeout)

    @staticmethod
    def _where(page) -> str:
        """Tóm tắt trang Facebook đang hiện (địa chỉ + vài dòng chữ) để biết vì sao lỗi."""
        try:
            url = re.sub(r"[?#].*", "", page.url)
            txt = page.locator("body").inner_text(timeout=3000)
            lines = [ln.strip() for ln in txt.splitlines() if 3 <= len(ln.strip()) <= 80][:12]
            return f" | Trang: {url} | Chữ trên trang: " + " · ".join(lines)[:400]
        except Exception:  # noqa: BLE001
            return ""

    def _attach(self, page, video: str, kind: str):
        """Đưa file video vào trình soạn: ô chọn file có sẵn, hoặc bấm 'Thêm video'/'Tải lên' để hiện ô chọn file."""
        if re.search(r"/login|checkpoint", page.url) or page.locator("input[type=password]").count():
            raise BrowserError("Facebook đang đòi đăng nhập lại – vào Acc FB bấm 'Đăng nhập lại'", self._shot(page, "dang_nhap"))
        inp = page.locator("input[type=file]")
        end = time.time() + 20
        while time.time() < end:
            if inp.count():
                inp.first.set_input_files(video)
                return
            page.wait_for_timeout(1000)
        for rx in (UPLOAD_RE, ADD_MEDIA_RE):
            for btn in (page.get_by_role("button", name=rx), page.get_by_text(rx)):
                if not btn.count():
                    continue
                try:
                    with page.expect_file_chooser(timeout=8000) as fc:
                        btn.first.click()
                    fc.value.set_files(video)
                    return
                except Exception:  # noqa: BLE001
                    page.wait_for_timeout(1500)
                    if inp.count():
                        inp.first.set_input_files(video)
                        return
        inp.first.wait_for(state="attached", timeout=25000)
        inp.first.set_input_files(video)

    def _post(self, kind: str, key: str, page_id: str, video: str, caption: str, headless: bool | None,
              upload_timeout: int) -> dict:
        headless = self.headless_default if headless is None else headless
        label = "Reels" if kind == "reel" else "bài viết"

        def run():
            ctx = self._open(key, headless=headless)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            step = f"mở trình soạn {label}"
            try:
                page.goto((COMPOSER_URL if kind == "reel" else POST_COMPOSER_URL).format(page_id=page_id),
                          wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
                if BLOCK_RE.search(page.url):
                    raise BrowserError("Facebook yêu cầu đăng nhập lại/xác minh (checkpoint) – bấm 'Hiện trình duyệt'",
                                       self._shot(page, "checkpoint"))
                step = "tải video lên"
                self._attach(page, video, kind)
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
                        return {"url": f"https://www.facebook.com/{page_id}/{'reels' if kind == 'reel' else 'videos'}/",
                                "video_id": ""}
                    page.wait_for_timeout(2000)
                raise BrowserError("Đã bấm Chia sẻ nhưng chưa thấy Facebook xác nhận – kiểm tra Page trước khi đăng lại",
                                   self._shot(page, "confirm"))
            except BrowserError:
                raise
            except Exception as e:  # noqa: BLE001
                raise BrowserError(f"Lỗi ở bước {step}: {type(e).__name__}: {str(e)[:160]}{self._where(page)}",
                                   self._shot(page, step))
            finally:
                ctx.close()
        return self.call(f"Đăng {label} · {Path(video).name}", run)


_worker: BrowserWorker | None = None


def worker() -> BrowserWorker:
    global _worker
    if _worker is None:
        _worker = BrowserWorker()
    return _worker
