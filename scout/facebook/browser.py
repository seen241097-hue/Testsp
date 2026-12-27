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
              "https://adsmanager.facebook.com/adsmanager/manage/campaigns", "https://business.facebook.com/latest/content_calendar",
              "https://www.facebook.com/creatorstudio/home"]
# lỗi do ỨNG DỤNG của mã quyền (không phải do video/bài) → thử mã của ứng dụng khác
# Mã quyền hết hiệu lực (đổi mật khẩu, Facebook đăng xuất vì bảo mật, hết hạn) – lỗi 190
SESSION_ERR_RE = re.compile(r"Error validating access token|session has been invalidated|Session has expired|"
                            r"has not authorized application|user logged out|changed (?:their|the) password|\(#190\)|"
                            r"\bcode\W{0,3}190\b", re.I)
APP_ERR_RE = re.compile(r"Error loading application|\(#10\)|\(#200\)|\(#3\)|permission|not authorized|OAuthException|"
                        r"Invalid OAuth|Session has expired|application does not have|App not installed|Unsupported post request|"
                        + SESSION_ERR_RE.pattern, re.I)
RELOGIN_MSG = ("Phiên đăng nhập Facebook của tài khoản quản lý Page này đã hết hiệu lực (do đổi mật khẩu hoặc Facebook "
               "đăng xuất vì lý do bảo mật). Vào Acc FB → bấm 'Đăng nhập lại' cho tài khoản đó, xong quay lại bấm Làm mới.")
HOME_URL = os.environ.get("SCOUT_FB_HOME", "https://www.facebook.com/")
GRAPH = "https://graph.facebook.com/v21.0"
PROFILE_URL = "https://www.facebook.com/profile.php?id={uid}"
COOKIE_DOMAIN = "facebook.com"

NEXT_RE = re.compile(r"^\s*(Tiếp|Tiếp tục|Next|Continue)\s*$", re.I)
SHARE_RE = re.compile(r"^\s*(Chia sẻ|Chia sẻ ngay|Đăng|Đăng ngay|Đăng bài|Share|Share now|Publish|Post)\s*$", re.I)
DONE_RE = re.compile(r"(đã chia sẻ|đã đăng|bài viết của bạn đã|your post (is|has been|was)|post (shared|published)|thước phim của bạn đã|reel của bạn đã|reel đã được|your reel (is|has been|was)|"
                     r"reel (shared|published|posted)|has been shared|đang xử lý thước phim|processing your reel|đã lên lịch|scheduled|đang đăng thước phim|đang chia sẻ|đã được chia sẻ|đã được đăng)", re.I)
POPUP_RE = re.compile(r"^\s*(Xong|OK|Đã hiểu|Để sau|Lúc khác|Bỏ qua|Không phải bây giờ|Done|Got it|Not now|Skip|Later)\s*$", re.I)
FOOTER_JS = """([nextSrc, shareSrc]) => {
  const N = new RegExp(nextSrc, 'i'), S = new RegExp(shareSrc, 'i');
  document.querySelectorAll('[data-scout-act]').forEach(e => e.removeAttribute('data-scout-act'));
  let best = null;
  for (const e of document.querySelectorAll('button,[role=button]')) {
    const t = (e.innerText || e.getAttribute('aria-label') || '').trim();
    if (!t || t.length > 30) continue;
    const k = N.test(t) ? 'next' : S.test(t) ? 'share' : null;
    if (!k) continue;
    const r = e.getBoundingClientRect();
    if (r.width < 20 || r.height < 14 || r.bottom < 0 || r.top > innerHeight) continue;
    if (e.closest('[role=radiogroup],[role=tablist],[role=progressbar],nav,ol')) continue;   // thanh bước Tạo/Chỉnh sửa/Chia sẻ
    if (e.querySelector('input[type=radio]') || e.getAttribute('role') === 'radio' || e.getAttribute('aria-checked') !== null) continue;
    const st = getComputedStyle(e);
    if (st.visibility === 'hidden' || st.display === 'none') continue;
    const dis = !!e.disabled || e.getAttribute('aria-disabled') === 'true';
    if (!best || r.top > best.r.top + 2 || (Math.abs(r.top - best.r.top) <= 2 && r.left > best.r.left)) best = {e, k, dis, r, t};
  }
  if (!best || best.r.top < innerHeight * 0.45) return null;      // nút hành động luôn nằm ở chân trình soạn
  best.e.setAttribute('data-scout-act', '1');
  return {kind: best.k, disabled: best.dis, text: best.t};
}"""
# Dấu hiệu video đã nằm trong bài: khung xem trước, tên file, nút xoá/sửa video. Trình soạn BÀI VIẾT cho bấm Đăng khi mới có chữ.
MEDIA_JS = """(name) => {
  const big = e => { const r = e.getBoundingClientRect(); return r.width > 30 && r.height > 30 };
  let n = document.querySelectorAll('video').length;
  n += [...document.querySelectorAll('img')].filter(e => /^(blob|data):/.test(e.currentSrc || e.src || '') && big(e)).length;
  const lab = /(xo[áa]|gỡ|chỉnh sửa|thay|remove|delete|edit|replace) (video|file phương tiện|media)/i;
  n += [...document.querySelectorAll('button,[role=button]')].filter(e => lab.test(e.getAttribute('aria-label') || e.innerText || '')).length;
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (w.nextNode()) {
    const e = w.currentNode.parentElement;
    if (w.currentNode.data.includes(name) && e && !e.closest('[contenteditable=true],script,style')) n++;
  }
  return n;
}"""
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


def _prog(cb):
    """Bọc hàm báo tiến độ: chấp nhận thêm sub= (tên bước con) kể cả khi hàm cũ không nhận."""
    if cb is None:
        return lambda *a, **k: None

    def f(k, st, note="", sub=None):
        try:
            return cb(k, st, note, sub=sub)
        except TypeError:
            return cb(k, st, note)
    return f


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
        self._ctxs: dict = {}             # key → Chrome của tài khoản (mở sẵn, mỗi việc 1 tab mới)
        self._hl: dict = {}               # key → đang chạy ẩn?
        self._used: dict = {}             # key → lần dùng gần nhất
        self._views: set = set()          # tài khoản đang xem trong app
        self._frames: dict = {}           # key → {"img": jpeg, "url", "title", "at"}
        self._live_key = ""               # tài khoản đang đăng (để chụp khung hình trực tiếp)
        self._last_snap = 0.0

    # ------------------------------------------------------------------ hạ tầng
    def _ensure(self):
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="fb-browser")
        self._thread.start()

    IDLE_CLOSE_SEC = 15 * 60

    def _idle(self):
        """Đóng Chrome chạy ẩn của tài khoản không dùng quá 15 phút (cửa sổ đang hiện thì để bạn tự đóng)."""
        now = time.time()
        for k in list(self._ctxs):
            if self._hl.get(k) and k not in self._views and now - self._used.get(k, now) > self.IDLE_CLOSE_SEC:
                ctx = self._ctxs.pop(k, None)
                try:
                    ctx.close()
                except Exception:  # noqa: BLE001
                    pass

    def _loop(self):
        while True:
            try:
                label, fn, args, fut = self.q.get(timeout=60)
            except queue.Empty:
                if self._pw is not None:
                    self._idle()
                continue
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
        self._cur_key = key
        if self.manual_open(key):
            raise BrowserError("Cửa sổ Chrome đăng nhập của mục này đang mở – đăng nhập xong hãy ĐÓNG cửa sổ đó rồi bấm lại")
        return self._open_ctx(key, headless)

    def _open_ctx(self, key: str, headless: bool):
        """Chrome của tài khoản: dùng lại nếu đang mở (mỗi việc mở tab mới trong đó), chưa có thì mở.
        Cần cửa sổ hiện (đăng nhập / xem) mà Chrome đang chạy ẩn → mở lại dạng cửa sổ."""
        ctx = self._ctxs.get(key)
        if ctx is not None:
            if headless or not self._hl.get(key):
                self._used[key] = time.time()
                return ctx
            self._ctxs.pop(key, None)
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass
        ctx = self._launch(key, headless)
        self._ctxs[key], self._hl[key], self._used[key] = ctx, headless, time.time()
        ctx.on("close", lambda *_: self._ctxs.pop(key, None) if self._ctxs.get(key) is ctx else None)
        return ctx

    def open_manual(self, key: str, url: str) -> None:
        """Mở Google Chrome BÌNH THƯỜNG (app không điều khiển) với hồ sơ của key – dùng để bạn tự đăng nhập các trang
        chặn trình duyệt tự động (vd 1688/Taobao). Đóng cửa sổ khi xong, app dùng lại phiên đăng nhập."""
        import subprocess
        from ..desktop import find_chrome
        chrome = find_chrome()
        if not chrome:
            raise BrowserError("Máy chưa cài Google Chrome – tải tại https://www.google.com/chrome/")
        self.close_profile(key)
        prof = profiles_dir() / re.sub(r"[^\w.-]", "_", key)
        prof.mkdir(parents=True, exist_ok=True)
        self._manual = getattr(self, "_manual", {})
        old = self._manual.get(key)
        if old is not None and old.poll() is None:
            return                                   # cửa sổ đăng nhập đang mở sẵn
        self._manual[key] = subprocess.Popen([chrome, f"--user-data-dir={prof}", "--no-first-run",
                                              "--no-default-browser-check", "--new-window", url])

    def manual_open(self, key: str) -> bool:
        p = getattr(self, "_manual", {}).get(key)
        return p is not None and p.poll() is None

    def close_profile(self, key: str):
        """Đóng hẳn Chrome của 1 hồ sơ (vd trước khi đổi tên thư mục hồ sơ)."""
        def run():
            ctx = self._ctxs.pop(key, None)
            self._views.discard(key)
            if ctx is not None:
                try:
                    ctx.close()
                except Exception:  # noqa: BLE001
                    pass
        if self._thread and self._thread.is_alive():
            self.call("Đóng Chrome", run, timeout=60)

    @staticmethod
    def _tab(ctx):
        """Tab mới cho việc này (dùng tab trống sẵn có nếu có)."""
        for p in ctx.pages:
            if p.url in ("about:blank", "", "chrome://newtab/") and not getattr(p, "_scout_busy", False):
                p._scout_busy = True
                return p
        p = ctx.new_page()
        p._scout_busy = True
        return p

    def _close(self, key: str, ctx, page=None):
        """Xong việc: đóng tab của việc đó, Chrome của tài khoản vẫn mở cho việc sau."""
        self._used[key] = time.time()
        if page is None:
            return
        try:
            page._scout_busy = False
            if len(ctx.pages) > 1:
                page.close()
        except Exception:  # noqa: BLE001
            pass

    def _launch(self, key: str, headless: bool):
        prof = profiles_dir() / re.sub(r"[^\w.-]", "_", key)
        prof.mkdir(parents=True, exist_ok=True)
        kw = dict(user_data_dir=str(prof), headless=headless, viewport=None if not headless else {"width": 1366, "height": 960},
                  args=["--start-maximized", "--disable-blink-features=AutomationControlled"], locale="vi-VN")
        chans = [self.channel] if self.channel not in ("auto", "") else ["chrome", None]   # "auto" chỉ dùng khi kiểm thử
        # Bỏ cờ "--enable-automation" (thanh "Chrome đang được điều khiển…") và bật lại sandbox với Google Chrome thật
        kw["ignore_default_args"] = ["--enable-automation"]
        last = None
        for ch in chans:
            try:
                extra = {"channel": ch, "chromium_sandbox": True} if ch == "chrome" else ({"channel": ch} if ch else {})
                return self._pw.chromium.launch_persistent_context(**{**kw, **extra})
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
            page = self._tab(ctx)
            try:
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
                self._close(key, ctx, page)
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
        """'Mở cửa sổ Chrome': hiện Chrome của tài khoản (1 cửa sổ), mở trang trong TAB MỚI. Không chặn các việc khác –
        việc đăng bài tiếp theo cũng chạy thành tab mới trong chính cửa sổ này. Đóng cửa sổ khi xong."""
        def run():
            ctx = self._open(key, headless=False)
            page = self._tab(ctx)
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page._scout_busy = False
            try:
                page.bring_to_front()
            except Exception:  # noqa: BLE001
                pass
        return self.call("Hiện trình duyệt", run, timeout=90)

    # ------------------------------------------------------------------ quét Page
    def scan_pages(self, key: str, headless: bool = True) -> list[dict]:
        """Mọi Page tài khoản quản lý: Page cá nhân + Page trong các doanh nghiệp (Business portfolio).

        Lấy mã truy cập từ phiên đăng nhập Business Suite/Ads Manager rồi đọc qua Graph API:
          /me/accounts, /me/businesses → owned_pages + client_pages (đủ trang, mỗi trang 100).
        Không lấy được mã → đọc danh sách trên facebook.com (cuộn đến hết). Kết quả ghi vào self.last_scan để báo.
        """
        def run():
            ctx = self._open(key, headless=headless)
            page = self._tab(ctx)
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
                self._close(key, ctx, page)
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

    def _page_tokens(self, page, page_id: str, page_token: str = ""):
        """Lần lượt các mã quyền Page lấy được (mã đã lưu, rồi mã từ từng trang Business Suite / Trang / Ads Manager).
        Mỗi mã thuộc một ứng dụng Facebook khác nhau – ứng dụng này bị từ chối ('Error loading application', #10…)
        thì thử mã sau."""
        seen = set()
        cache = self.__dict__.setdefault("_tok_cache", {})
        hit = cache.get(page_id)
        if hit and time.time() - hit[1] < 3 * 3600:      # mã đã dùng được gần đây → khỏi mở lại các trang Facebook
            seen.add(hit[0])
            yield hit[0]
        if page_token and page_token not in seen:
            seen.add(page_token)
            yield page_token
        ucache = self.__dict__.setdefault("_utok_cache", {})
        acc = getattr(self, "_cur_key", "")
        for utok in [u for u, at in ucache.get(acc, []) if time.time() - at < 3 * 3600]:   # mã tài khoản đã lấy trước đó
            if utok in seen:
                continue
            seen.add(utok)
            ptok = self._gget(page, f"{GRAPH}/{page_id}?fields=access_token&access_token={utok}").get("access_token", "")
            if ptok and ptok not in seen:
                seen.add(ptok)
                yield ptok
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
                continue
            for utok in dict.fromkeys(re.findall(r"(EAA[A-Za-z0-9]{30,})", page.content())):
                if utok in seen:
                    continue
                seen.add(utok)
                lst = ucache.setdefault(acc, [])
                if utok not in [u for u, _ in lst]:
                    lst.append((utok, time.time()))
                    del lst[:-8]
                ptok = self._gget(page, f"{GRAPH}/{page_id}?fields=access_token&access_token={utok}").get("access_token", "")
                if ptok and ptok not in seen:
                    seen.add(ptok)
                    yield ptok

    def _with_tokens(self, page, page_id: str, page_token: str, start_fn, what: str):
        """Gọi start_fn(tok) với từng mã cho tới khi Facebook nhận. Trả về (tok, kết quả)."""
        errs = []
        for tok in self._page_tokens(page, page_id, page_token):
            try:
                res = start_fn(tok)
                self.__dict__.setdefault("_tok_cache", {})[page_id] = (tok, time.time())
                return tok, res
            except BrowserError as e:
                if APP_ERR_RE.search(str(e)):
                    self.__dict__.setdefault("_tok_cache", {}).pop(page_id, None)
                errs.append(str(e))
                if not APP_ERR_RE.search(str(e)):
                    raise
        if errs and all(SESSION_ERR_RE.search(e) for e in errs):
            raise BrowserError(RELOGIN_MSG)                 # mã cũ hết hiệu lực, phiên trình duyệt cũng không cho mã mới
        if errs:
            raise BrowserError(f"{errs[-1]} (đã thử {len(errs)} mã quyền khác nhau)")
        raise BrowserError(f"Không lấy được quyền {what} của Page (đăng nhập lại Facebook trong app)")

    def ads_token(self, key: str, headless: bool = True) -> dict:
        """Quyền đọc Trình quản lý quảng cáo từ phiên đăng nhập: {"token", "cookie", "ua"}.
        Mã của Ads Manager gắn với phiên trình duyệt → mọi lời gọi sau phải gửi kèm cookie phiên đó."""
        def run():
            ctx = self._open(key, headless=headless)
            page = self._tab(ctx)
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
                self._close(key, ctx, page)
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
                  upload_timeout: int = 900, progress=None) -> dict:
        return self._post("reel", key, page_id, video, caption, headless, upload_timeout, progress)

    def post_video(self, key: str, page_id: str, video: str, caption: str, headless: bool | None = None,
                   upload_timeout: int = 900, progress=None) -> dict:
        """Đăng video dạng BÀI VIẾT (không phải Reels) bằng trình soạn bài viết của Business Suite."""
        return self._post("video", key, page_id, video, caption, headless, upload_timeout, progress)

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
        # bỏ ô chỉ nhận ảnh: đưa video vào đó thì Facebook lặng lẽ bỏ qua, bài chỉ còn chữ
        inp = page.locator("input[type=file]:not([accept]), input[type=file][accept=''], input[type=file][accept*='video'], "
                           "input[type=file][accept*='*/*'], input[type=file][accept*='.mp4'], input[type=file][accept*='.mov']")
        end = time.time() + 20
        while time.time() < end:
            if inp.count():
                inp.first.set_input_files(video)
                return
            self._wait(page, 1000)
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
                    self._wait(page, 1500)
                    if inp.count():
                        inp.first.set_input_files(video)
                        return
        inp.first.wait_for(state="attached", timeout=25000)
        inp.first.set_input_files(video)

    def post_video_cta(self, key: str, page_id: str, video: str, caption: str, title: str = "",
                       page_token: str = "", progress=None, cta: bool = True, schedule_ts: int = 0) -> dict:
        """Video dạng BÀI VIẾT có nút 'Gửi tin nhắn' (Messenger) – đăng qua Graph API bằng phiên đăng nhập của Chrome.
        Trình soạn Business Suite không có nút này, nên app tải video lên theo từng phần rồi gắn call_to_action."""
        prog = _prog(progress)

        def run():
            ctx = self._open(key, headless=True)
            page = self._tab(ctx)
            self._live_key = key
            try:
                prog("tai", "doing", "Lấy mã đăng của Page từ phiên đăng nhập", sub="Lấy quyền đăng của Page")
                url = f"{GRAPH}/{page_id}/videos"
                size = Path(video).stat().st_size
                T = {"tok": ""}

                def post(form, tok=None):
                    r = page.request.post(url, multipart={**form, "access_token": tok or T["tok"]}, timeout=600000)
                    data = r.json() if "json" in (r.headers.get("content-type") or "") else {}
                    if not r.ok or "error" in data:
                        raise BrowserError(f"Facebook từ chối: {(data.get('error') or {}).get('message') or r.status}")
                    return data
                T["tok"], st = self._with_tokens(page, page_id, page_token,
                                                 lambda tok: post({"upload_phase": "start", "file_size": str(size)}, tok), "đăng bài")
                prog("tai", "done", "", sub="Lấy quyền đăng của Page")
                sess, vid = st["upload_session_id"], st.get("video_id", "")
                a, b = int(st["start_offset"]), int(st["end_offset"])
                with open(video, "rb") as fh:
                    while a < b:
                        fh.seek(a)
                        chunk = fh.read(b - a)
                        prog("tai", "doing", f"{a * 100 // max(size, 1)}%", sub="Tải video lên")
                        r = post({"upload_phase": "transfer", "upload_session_id": sess, "start_offset": str(a),
                                  "video_file_chunk": {"name": Path(video).name, "mimeType": "application/octet-stream",
                                                       "buffer": chunk}})
                        a, b = int(r["start_offset"]), int(r["end_offset"])
                prog("tai", "done", "100%", sub="Tải video lên")
                form = {"upload_phase": "finish", "upload_session_id": sess, "description": caption, "title": title[:250]}
                if cta:
                    form["call_to_action"] = '{"type":"MESSAGE_PAGE","value":{"app_destination":"MESSENGER"}}'
                if schedule_ts:
                    form.update(published="false", scheduled_publish_time=str(int(schedule_ts)))
                    prog("hen", "doing", "", sub="Đặt lịch đăng")
                else:
                    form["published"] = "true"
                    prog("dang", "doing", "", sub="Đăng bài" + (" kèm nút Gửi tin nhắn" if cta else ""))
                post(form)
                if schedule_ts:
                    from datetime import datetime
                    from ..util import VN_TZ
                    t = datetime.fromtimestamp(int(schedule_ts), VN_TZ)
                    prog("hen", "done", f"Đã hẹn trên Facebook lúc {t:%H:%M %d/%m} – Facebook tự đăng, tắt máy cũng được", sub="Đặt lịch đăng")
                    prog("hen", "done", "Facebook đã nhận lịch", sub="Facebook xác nhận lịch hẹn")
                    prog("dang", "wait", f"Facebook sẽ đăng lúc {t:%H:%M}")
                    prog("xacnhan", "wait", "Kiểm tra sau giờ hẹn ở Business Suite → Nội dung đã lên lịch")
                else:
                    prog("dang", "done", "Facebook đã nhận bài")
                    prog("xacnhan", "done", "Có nút Gửi tin nhắn" if cta else "Đăng xong")
                return {"url": f"https://www.facebook.com/{page_id}/videos/{vid}" if vid else
                        f"https://www.facebook.com/{page_id}/videos/", "video_id": vid}
            finally:
                self._live_key = ""
                self._close(key, ctx, page)
        return self.call(f"Đăng bài viết có nút Gửi tin nhắn · {Path(video).name}", run)

    def post_reel_api(self, key: str, page_id: str, video: str, caption: str, page_token: str = "", progress=None,
                      schedule_ts: int = 0) -> dict:
        """Reels qua Graph API (start → tải lên rupload → finish) bằng phiên Chrome của tài khoản.
        schedule_ts > 0: Facebook tự đăng đúng giờ (video_state=SCHEDULED) – tắt máy được."""
        prog = _prog(progress)

        def run():
            ctx = self._open(key, headless=True)
            page = self._tab(ctx)
            try:
                prog("tai", "doing", "Lấy mã đăng của Page từ phiên đăng nhập", sub="Lấy quyền đăng của Page")
                T = {"tok": ""}

                def call(url, form, tok=None):
                    r = page.request.post(url, form={**form, "access_token": tok or T["tok"]}, timeout=600000)
                    data = r.json() if "json" in (r.headers.get("content-type") or "") else {}
                    if not r.ok or "error" in data or data.get("success") is False:
                        raise BrowserError(f"Facebook từ chối: {(data.get('error') or {}).get('message') or data or r.status}")
                    return data
                T["tok"], st = self._with_tokens(page, page_id, page_token,
                                                 lambda tok: call(f"{GRAPH}/{page_id}/video_reels", {"upload_phase": "start"}, tok),
                                                 "đăng Reels")
                tok = T["tok"]
                prog("tai", "done", "", sub="Lấy quyền đăng của Page")
                vid = st.get("video_id")
                if not vid:
                    raise BrowserError(f"Facebook không cấp mã tải Reels: {st}")
                size = Path(video).stat().st_size
                prog("tai", "doing", f"{size // 1048576} MB", sub="Tải video lên")
                up_url = st.get("upload_url") or f"https://rupload.facebook.com/video-upload/{GRAPH.rsplit('/', 1)[-1]}/{vid}"
                r = page.request.post(up_url, data=Path(video).read_bytes(), timeout=1800000,
                                      headers={"Authorization": f"OAuth {tok}", "offset": "0", "file_size": str(size)})
                data = r.json() if "json" in (r.headers.get("content-type") or "") else {}
                if not r.ok or data.get("success") is False:
                    raise BrowserError(f"Tải Reels lên Facebook thất bại: {data or r.status}")
                prog("tai", "done", "100%", sub="Tải video lên")
                form = {"upload_phase": "finish", "video_id": vid, "description": caption}
                if schedule_ts:
                    form.update(video_state="SCHEDULED", scheduled_publish_time=str(int(schedule_ts)))
                    prog("hen", "doing", "", sub="Đặt lịch đăng")
                else:
                    form["video_state"] = "PUBLISHED"
                    prog("dang", "doing", "", sub="Đăng Reels")
                call(f"{GRAPH}/{page_id}/video_reels", form)
                if schedule_ts:
                    from datetime import datetime
                    from ..util import VN_TZ
                    t = datetime.fromtimestamp(int(schedule_ts), VN_TZ)
                    prog("hen", "done", f"Đã hẹn Reels trên Facebook lúc {t:%H:%M %d/%m} – Facebook tự đăng, tắt máy cũng được", sub="Đặt lịch đăng")
                    prog("hen", "done", "Facebook đã nhận lịch", sub="Facebook xác nhận lịch hẹn")
                    prog("dang", "wait", f"Facebook sẽ đăng lúc {t:%H:%M}")
                    prog("xacnhan", "wait", "Kiểm tra sau giờ hẹn ở Business Suite → Nội dung → Đã lên lịch")
                else:
                    prog("dang", "done", "Facebook đã nhận Reels")
                    prog("xacnhan", "done", "Đăng xong")
                return {"url": f"https://www.facebook.com/reel/{vid}", "video_id": vid}
            finally:
                self._close(key, ctx, page)
        return self.call(f"Hẹn Reels · {Path(video).name}" if schedule_ts else f"Đăng Reels (API) · {Path(video).name}", run)

    def _page_token_in(self, page, page_id: str, page_token: str = "") -> str:
        tok = page_token
        if not tok:
            utok = self._find_token(page)
            if not utok:
                raise BrowserError("Không lấy được quyền của Page (đăng nhập lại Facebook trong app)")
            tok = self._gget(page, f"{GRAPH}/{page_id}?fields=access_token&access_token={utok}").get("access_token", "")
        if not tok:
            raise BrowserError("Tài khoản không có quyền quản lý tin nhắn của Page này")
        return tok

    def fb_inbox(self, key: str, page_id: str, limit: int = 25, page_token: str = "") -> list[dict]:
        """Hộp thư Messenger của Page: [{id, updated, unread, name, psid, messages:[{id, text, from_page, at}]}] (mới nhất trước)."""
        def run():
            ctx = self._open(key, headless=True)
            page = self._tab(ctx)
            try:
                def read(tok):
                    url = (f"{GRAPH}/{page_id}/conversations?platform=messenger&limit={int(limit)}"
                           "&fields=id,updated_time,unread_count,participants,messages.limit(8){id,message,from,created_time}"
                           f"&access_token={tok}")
                    data = self._gget(page, url)
                    if data.get("error"):
                        e = data["error"]
                        e = (e.get("error") or e) if isinstance(e, dict) else {"message": str(e)}
                        raise BrowserError(f"Facebook từ chối đọc tin nhắn: {e.get('message') or e}")
                    return data
                _tok, data = self._with_tokens(page, page_id, page_token, read, "đọc tin nhắn")
                out = []
                for c in data.get("data") or []:
                    who = [p for p in ((c.get("participants") or {}).get("data") or []) if str(p.get("id")) != str(page_id)]
                    msgs = []
                    for m in reversed((c.get("messages") or {}).get("data") or []):
                        frm = m.get("from") or {}
                        msgs.append({"id": m.get("id"), "text": m.get("message") or "", "at": m.get("created_time") or "",
                                     "from_page": str(frm.get("id")) == str(page_id)})
                    out.append({"id": c.get("id"), "updated": c.get("updated_time") or "", "unread": int(c.get("unread_count") or 0),
                                "name": (who[0].get("name") if who else "") or "Khách", "psid": str(who[0].get("id")) if who else "",
                                "messages": msgs})
                return out
            finally:
                self._close(key, ctx, page)
        return self.call(f"Đọc tin nhắn Page {page_id}", run)

    def fb_send_message(self, key: str, page_id: str, psid: str, text: str, page_token: str = "") -> dict:
        """Gửi 1 tin nhắn trả lời khách (Messenger, trong 24 giờ kể từ tin cuối của khách)."""
        import json as _json

        def run():
            ctx = self._open(key, headless=True)
            page = self._tab(ctx)
            try:
                def send(tok):
                    r = page.request.post(f"{GRAPH}/{page_id}/messages", form={
                        "recipient": _json.dumps({"id": psid}), "message": _json.dumps({"text": text[:1900]}),
                        "messaging_type": "RESPONSE", "access_token": tok}, timeout=60000)
                    data = r.json() if "json" in (r.headers.get("content-type") or "") else {}
                    if not r.ok or "error" in data:
                        msg = str((data.get("error") or {}).get("message") or data or r.status)
                        if "24" in msg and ("window" in msg.lower() or "hour" in msg.lower()):
                            msg += " – Facebook chỉ cho trả lời trong 24 giờ kể từ tin nhắn cuối của khách"
                        raise BrowserError(f"Facebook chưa gửi được tin nhắn: {msg[:300]}")
                    return data
                _tok, data = self._with_tokens(page, page_id, page_token, send, "gửi tin nhắn")
                return {"message_id": data.get("message_id", ""), "recipient": data.get("recipient_id", psid)}
            finally:
                self._close(key, ctx, page)
        return self.call(f"Gửi tin nhắn Page {page_id}", run)

    def fb_video_edit(self, key: str, page_id: str, video_ids: list[str], op: str, schedule_ts: dict | None = None,
                      page_token: str = "") -> dict:
        """Sửa bài đã hẹn trên Facebook qua Graph API bằng phiên Chrome: op='delete' huỷ (xoá video chưa đăng),
        op='move' đổi giờ đăng (schedule_ts: {video_id: unix}). Trả về {video_id: "" nếu được | lý do lỗi}."""
        def run():
            ctx = self._open(key, headless=True)
            page = self._tab(ctx)
            out = {}
            try:
                tok = page_token
                if not tok:
                    utok = self._find_token(page)
                    if not utok:
                        raise BrowserError("Không lấy được quyền của Page để sửa bài hẹn")
                    tok = self._gget(page, f"{GRAPH}/{page_id}?fields=access_token&access_token={utok}").get("access_token", "")
                if not tok:
                    raise BrowserError("Tài khoản không có quyền sửa bài của Page này")
                for vid in video_ids:
                    try:
                        if op == "delete":
                            r = page.request.delete(f"{GRAPH}/{vid}?access_token={tok}", timeout=60000)
                        else:
                            r = page.request.post(f"{GRAPH}/{vid}", form={"access_token": tok, "published": "false",
                                                  "scheduled_publish_time": str(int((schedule_ts or {})[vid]))}, timeout=60000)
                        data = r.json() if "json" in (r.headers.get("content-type") or "") else {}
                        ok = r.ok and "error" not in data and data.get("success", True) is not False
                        out[vid] = "" if ok else str((data.get("error") or {}).get("message") or data or r.status)[:200]
                    except Exception as e:  # noqa: BLE001
                        out[vid] = str(e)[:200]
                return out
            finally:
                self._close(key, ctx, page)
        return self.call(f"{'Huỷ' if op == 'delete' else 'Dời'} {len(video_ids)} bài hẹn", run)

    def post_story_api(self, key: str, page_id: str, video: str, page_token: str = "", progress=None) -> dict:
        """Đăng video lên STORY của Page qua Graph API (/video_stories: start → rupload → finish) bằng phiên Chrome
        của tài khoản. Facebook không cho hẹn giờ Story → gọi đúng lúc bài được đăng.
        Yêu cầu của Facebook: 3–90 giây, dọc 9:16, tối thiểu 540×960."""
        prog = _prog(progress)

        def run():
            ctx = self._open(key, headless=True)
            page = self._tab(ctx)
            try:
                prog("story", "doing", "", sub="Story: lấy quyền đăng của Page")
                T = {"tok": ""}

                def call(url, form, tok=None):
                    r = page.request.post(url, form={**form, "access_token": tok or T["tok"]}, timeout=600000)
                    data = r.json() if "json" in (r.headers.get("content-type") or "") else {}
                    if not r.ok or "error" in data or data.get("success") is False:
                        raise BrowserError(f"Facebook từ chối Story: {(data.get('error') or {}).get('message') or data or r.status}")
                    return data
                T["tok"], st = self._with_tokens(page, page_id, page_token,
                                                 lambda tok: call(f"{GRAPH}/{page_id}/video_stories", {"upload_phase": "start"}, tok),
                                                 "đăng Story")
                tok = T["tok"]
                prog("story", "done", "", sub="Story: lấy quyền đăng của Page")
                vid = st.get("video_id")
                if not vid:
                    raise BrowserError(f"Facebook không cấp mã tải Story: {st}")
                size = Path(video).stat().st_size
                prog("story", "doing", f"{size // 1048576} MB", sub="Story: tải video lên")
                up_url = st.get("upload_url") or f"https://rupload.facebook.com/video-upload/{GRAPH.rsplit('/', 1)[-1]}/{vid}"
                r = page.request.post(up_url, data=Path(video).read_bytes(), timeout=1800000,
                                      headers={"Authorization": f"OAuth {tok}", "offset": "0", "file_size": str(size)})
                data = r.json() if "json" in (r.headers.get("content-type") or "") else {}
                if not r.ok or data.get("success") is False:
                    raise BrowserError(f"Tải video Story lên Facebook thất bại: {data or r.status}")
                prog("story", "done", "100%", sub="Story: tải video lên")
                prog("story", "doing", "", sub="Story: đăng lên Story")
                fin = call(f"{GRAPH}/{page_id}/video_stories", {"upload_phase": "finish", "video_id": vid})
                post_id = str(fin.get("post_id") or vid)
                prog("story", "done", "Đã đăng Story", sub="Story: đăng lên Story")
                return {"post_id": post_id, "video_id": vid, "url": f"https://www.facebook.com/stories/{page_id}"}
            finally:
                self._close(key, ctx, page)
        return self.call(f"Đăng Story · {Path(video).name}", run)

    # ------------------------------------------------------------------ xem trực tiếp trong app
    def _snap(self, key: str, page, force: bool = False):
        """Chụp khung hình cho màn hình 'Trình duyệt' trong app (chỉ khi đang mở xem tài khoản đó)."""
        if key not in self._views and key != self._live_key:
            return
        if not force and time.time() - self._last_snap < 0.6:
            return
        try:
            img = page.screenshot(type="jpeg", quality=55, timeout=5000)
            self._frames[key] = {"img": img, "url": page.url, "title": page.title(), "at": time.time(),
                                 "logged_in": bool(self._uid(page.context))}
            self._last_snap = time.time()
        except Exception:  # noqa: BLE001
            pass

    def _wait(self, page, ms: int):
        """Chờ, đồng thời cập nhật khung hình cho người xem trong app."""
        end = time.time() + ms / 1000
        while True:
            left = end - time.time()
            if left <= 0:
                break
            page.wait_for_timeout(int(min(left, 0.7) * 1000))
            if self._live_key:
                self._snap(self._live_key, page)

    def _vpage(self, key: str):
        ctx = self._ctxs.get(key)
        if ctx is None or key not in self._views:
            raise BrowserError("Trình duyệt của tài khoản này chưa mở – bấm 'Trình duyệt trong app'")
        pages = [p for p in ctx.pages if not p.url.startswith("devtools")]
        return pages[-1] if pages else ctx.new_page()

    def view_open(self, key: str, url: str = HOME_URL) -> dict:
        def run():
            ctx = self._open(key, headless=True)          # dùng lại Chrome đang mở của tài khoản (ẩn hoặc cửa sổ)
            self._views.add(key)
            page = self._vpage(key)
            if not page.url or page.url in ("about:blank", "chrome://newtab/"):
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(1200)
            self._snap(key, page, force=True)
            return self._view_state(key)
        return self.call("Mở trình duyệt trong app", run, timeout=90)

    def view_close(self, key: str):
        self._views.discard(key)
        self._frames.pop(key, None)

    def _view_state(self, key: str) -> dict:
        """Chỉ đọc dữ liệu đã lưu (gọi từ luồng khác được – không đụng vào Playwright)."""
        f = self._frames.get(key) or {}
        return {"open": key in self._views and key in self._ctxs, "url": f.get("url", ""), "title": f.get("title", ""),
                "at": f.get("at", 0), "logged_in": bool(f.get("logged_in")), "busy": self.current,
                "window": key in self._ctxs and not self._hl.get(key, True)}

    def view_frame(self, key: str) -> dict:
        """Khung hình mới nhất; nếu trình duyệt đang rảnh thì chụp mới (nhanh), đang đăng bài thì trả khung gần nhất."""
        if key in self._views and not self.current and not self.q.qsize():
            try:
                self.call("Xem trình duyệt", lambda: self._snap(key, self._vpage(key), force=True), timeout=8)
            except Exception:  # noqa: BLE001
                pass
        return self._frames.get(key) or {}

    def view_act(self, key: str, act: str, **kw) -> dict:
        """Thao tác từ app: click / cuộn / gõ chữ / phím / đi tới / lùi / tới / tải lại / trang chủ."""
        def run():
            page = self._vpage(key)
            if act == "click":
                page.mouse.click(float(kw.get("x", 0)), float(kw.get("y", 0)))
            elif act == "scroll":
                page.mouse.move(float(kw.get("x", 683)), float(kw.get("y", 480)))
                page.mouse.wheel(0, float(kw.get("dy", 400)))
            elif act == "type":
                page.keyboard.insert_text(str(kw.get("text", ""))[:2000])
            elif act == "key":
                page.keyboard.press(str(kw.get("key", "Enter")))
            elif act == "goto":
                u = str(kw.get("url") or HOME_URL).strip()
                page.goto(u if re.match(r"^https?://", u) else "https://" + u, wait_until="domcontentloaded", timeout=45000)
            elif act == "back":
                page.go_back(wait_until="domcontentloaded", timeout=30000)
            elif act == "forward":
                page.go_forward(wait_until="domcontentloaded", timeout=30000)
            elif act == "reload":
                page.reload(wait_until="domcontentloaded", timeout=45000)
            elif act == "home":
                page.goto(HOME_URL, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(700 if act in ("click", "scroll", "type", "key") else 1500)
            self._snap(key, page, force=True)
            return self._view_state(key)
        return self.call("Thao tác trình duyệt", run, timeout=60)

    def check_account(self, key: str) -> dict:
        """'Kiểm tra lại tài khoản': còn đăng nhập không, có bị checkpoint không, tên tài khoản."""
        def run():
            ctx = self._open(key, headless=True)
            try:
                page = self._tab(ctx)
                page.goto(HOME_URL, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(2500)
                self._snap(key, page, force=True)
                uid = self._uid(ctx)
                if BLOCK_RE.search(page.url):
                    state = "checkpoint"
                elif not uid or page.locator("input[name=pass], input[type=password]").count():
                    state = "logged_out"
                else:
                    state = "ok"
                return {"state": state, "uid": uid, "url": page.url}
            finally:
                self._close(key, ctx, page)
        return self.call("Kiểm tra lại tài khoản", run, timeout=120)

    # ------------------------------------------------------------------ đăng bài
    def _dismiss_popups(self, page) -> int:
        n = 0
        for _ in range(3):
            btn = page.get_by_role("button", name=POPUP_RE)
            try:
                if not btn.count():
                    break
                btn.first.click(timeout=3000)
                n += 1
                page.wait_for_timeout(500)
            except Exception:  # noqa: BLE001
                break
        return n

    ATTACH_WAIT = 120

    @staticmethod
    def _media(page, video: str) -> int:
        try:
            return int(page.evaluate(MEDIA_JS, Path(video).name))
        except Exception:  # noqa: BLE001 – trang đang chuyển: coi như chưa thấy
            return 0

    def _footer(self, page) -> dict | None:
        """Nút hành động ở chân trình soạn (Tiếp / Chia sẻ). Bỏ qua chữ 'Chia sẻ' trên thanh các bước phía trên."""
        try:
            return page.evaluate(FOOTER_JS, [NEXT_RE.pattern, SHARE_RE.pattern])
        except Exception:  # noqa: BLE001
            return None

    def _post(self, kind: str, key: str, page_id: str, video: str, caption: str, headless: bool | None,
              upload_timeout: int, progress=None) -> dict:
        headless = self.headless_default if headless is None else headless
        label = "Reels" if kind == "reel" else "bài viết"
        prog = _prog(progress)

        def run():
            ctx = self._open(key, headless=headless)
            page = self._tab(ctx)
            self._live_key = key
            step = f"mở trình soạn {label}"
            try:
                prog("tai", "doing", "", sub=f"Mở trình soạn {label}")
                page.goto((COMPOSER_URL if kind == "reel" else POST_COMPOSER_URL).format(page_id=page_id),
                          wait_until="domcontentloaded")
                self._wait(page, 3000)
                if BLOCK_RE.search(page.url):
                    raise BrowserError("Facebook yêu cầu đăng nhập lại/xác minh (checkpoint) – vào Acc FB bấm 'Kiểm tra lại tài khoản'",
                                       self._shot(page, "checkpoint"))
                prog("tai", "done", "", sub=f"Mở trình soạn {label}")
                step = "tải video lên"
                prog("tai", "doing", Path(video).name, sub="Chọn video")
                media0 = self._media(page, video)
                self._attach(page, video, kind)
                prog("tai", "done", "", sub="Chọn video")
                prog("tai", "doing", f"Đang tải {Path(video).name} lên Facebook", sub="Tải video lên")
                step = "điền mô tả"
                box = page.locator("[contenteditable=true][role=textbox], div[contenteditable=true], textarea").first
                box.wait_for(state="visible", timeout=90000)
                self._dismiss_popups(page)
                box.click()
                page.keyboard.insert_text(caption)
                self._wait(page, 800)
                prog("tai", "done", f"{len(caption)} ký tự", sub="Điền mô tả")
                prog("tai", "doing", "Chờ Facebook xử lý video", sub="Tải video lên")
                step = "chờ video tải xong"
                deadline = time.time() + upload_timeout
                shared, nexts, bare = False, 0, 0.0
                while time.time() < deadline:
                    self._dismiss_popups(page)
                    f = self._footer(page)
                    if f and not f["disabled"]:
                        if kind != "reel" and not nexts and self._media(page, video) <= media0:
                            bare = bare or time.time()       # nút đã sáng nhưng trong bài mới có chữ → chưa được bấm
                            if time.time() - bare > self.ATTACH_WAIT:
                                raise BrowserError("Video chưa gắn được vào bài nên app KHÔNG bấm Chia sẻ, chưa đăng gì lên Page. Thử lại được, không sợ trùng"
                                                   + self._where(page), self._shot(page, "thieu_video"))
                            self._wait(page, 2000)
                            continue
                        if f["kind"] == "next":
                            step = "bấm Tiếp"
                            if nexts == 0:
                                prog("tai", "done", "", sub="Tải video lên")
                                prog("tai", "doing", "Tạo → Chỉnh sửa → Chia sẻ", sub="Sang bước Chia sẻ")
                            page.locator("[data-scout-act]").first.click(timeout=10000)
                            nexts += 1
                            self._wait(page, 2000)
                            if nexts > 6:
                                raise BrowserError("Bấm 'Tiếp' nhiều lần mà chưa tới bước Chia sẻ", self._shot(page, "tiep"))
                            continue
                        step = "bấm Chia sẻ"
                        prog("tai", "done", "", sub="Sang bước Chia sẻ" if nexts else "Tải video lên")
                        prog("dang", "doing", "", sub=f"Bấm {f.get('text') or 'Chia sẻ'}")
                        page.locator("[data-scout-act]").first.click(timeout=15000)
                        shared = True
                        break
                    self._wait(page, 2000)          # video còn đang tải lên / kiểm tra bản quyền → nút còn mờ
                if not shared:
                    raise BrowserError("Hết thời gian chờ video tải lên / nút Chia sẻ" + self._where(page), self._shot(page, "timeout"))
                prog("dang", "done", "Đã bấm Chia sẻ")
                step = "chờ Facebook xác nhận"
                prog("xacnhan", "doing", "", sub="Chờ Facebook xác nhận")
                end = time.time() + 300
                start_url = page.url
                while time.time() < end:
                    txt = page.locator("body").inner_text(timeout=10000)
                    gone = self._footer(page) is None and not re.search(r"Tạo thước phim|Tạo bài viết|Create reel|Create post", txt)
                    if DONE_RE.search(txt) or page.url != start_url or gone:
                        self._wait(page, 2000)
                        prog("xacnhan", "done", "Facebook đã nhận bài", sub="Chờ Facebook xác nhận")
                        return {"url": f"https://www.facebook.com/{page_id}/{'reels' if kind == 'reel' else 'videos'}/",
                                "video_id": ""}
                    self._wait(page, 2000)
                raise BrowserError("Đã bấm Chia sẻ nhưng chưa thấy Facebook xác nhận – kiểm tra Page trước khi đăng lại",
                                   self._shot(page, "confirm"))
            except BrowserError:
                raise
            except Exception as e:  # noqa: BLE001
                raise BrowserError(f"Lỗi ở bước {step}: {type(e).__name__}: {str(e)[:160]}{self._where(page)}",
                                   self._shot(page, step))
            finally:
                self._snap(key, page, force=True)
                self._live_key = ""
                self._close(key, ctx, page)
        return self.call(f"Đăng {label} · {Path(video).name}", run)


_worker: BrowserWorker | None = None


def worker() -> BrowserWorker:
    global _worker
    if _worker is None:
        _worker = BrowserWorker()
    return _worker
