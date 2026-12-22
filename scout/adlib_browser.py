"""Quét Thư viện quảng cáo Facebook miễn phí: mở trang công khai bằng một cửa sổ Chrome riêng rồi đọc dữ liệu trang tải về.

* Phiên trình duyệt mới hoàn toàn (như ẩn danh), KHÔNG đăng nhập, không dùng hồ sơ/cookie của tài khoản Facebook nào.
* Cửa sổ hiện ra bình thường, không giả dạng. Cuộn chậm, có giới hạn số quảng cáo.
* Facebook chặn / đòi đăng nhập / CAPTCHA → DỪNG ngay và nghỉ BLOCK_HOURS giờ. Không tìm cách vượt.
"""
from __future__ import annotations

import json
import os
import random
import re
import time

from .paths import data_dir
from .providers.apify import Cancelled
from .util import now_vn

HEADLESS = False                 # chỉ kiểm thử mới bật
PAUSE = (2.0, 4.0)               # giây nghỉ giữa hai lần cuộn
KEYWORD_PAUSE = (8.0, 15.0)
FIRST_WAIT = 25                  # chờ kết quả đầu tiên
KEYWORD_MAX = 240
BLOCK_HOURS = 12
MAX_LIMIT = 100
BLOCK_FILE = "tim_quang_cao_nghi.json"

_BLOCK_URL = re.compile(r"/(login|checkpoint|captcha)\b", re.I)
_BLOCK_TEXT = re.compile(r"temporarily blocked|tạm thời bị chặn|unusual (activity|traffic)|hoạt động bất thường|"
                         r"security check|kiểm tra bảo mật|captcha|try again later|thử lại sau", re.I)
_BLOCK_JSON = re.compile(r"rate limit exceeded|temporarily blocked", re.I)
_EMPTY_TEXT = re.compile(r"no ads match|không có quảng cáo nào (khớp|phù hợp)|0 (results|kết quả)", re.I)


class Blocked(RuntimeError):
    pass


def _block_until() -> float:
    try:
        return float(json.loads((data_dir() / BLOCK_FILE).read_text(encoding="utf-8")).get("until") or 0)
    except (OSError, ValueError, AttributeError, TypeError):
        return 0.0


def _blocked(detail: str) -> Blocked:
    try:
        (data_dir() / BLOCK_FILE).write_text(json.dumps({"until": time.time() + BLOCK_HOURS * 3600}), encoding="utf-8")
    except OSError:
        pass
    return Blocked(f"Facebook không cho quét tự động lúc này ({detail}). App đã dừng và nghỉ {BLOCK_HOURS} giờ. "
                   "Trong lúc chờ, dùng link Mở Thư viện quảng cáo để xem trực tiếp")


def find_ads(obj) -> list[dict]:
    """Mọi quảng cáo (dict có ad_archive_id + snapshot) nằm ở bất kỳ đâu trong khối JSON, đúng thứ tự xuất hiện."""
    out, stack = [], [obj]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            if (x.get("ad_archive_id") or x.get("adArchiveID")) and isinstance(x.get("snapshot"), dict):
                out.append(x)
            else:
                stack.extend(reversed(list(x.values())))
        elif isinstance(x, list):
            stack.extend(reversed(x))
    return out


def parse_payload(text: str) -> list[dict]:
    """Nội dung Facebook trả về: một JSON, hoặc nhiều JSON mỗi dòng, có thể kèm tiền tố 'for (;;);'."""
    text = re.sub(r"^\s*for\s*\(;;\);", "", text or "")
    try:
        return find_ads(json.loads(text))
    except ValueError:
        out = []
        for line in text.splitlines():
            try:
                out += find_ads(json.loads(line))
            except ValueError:
                continue
        return out


def _launch(pw):
    ch = os.environ.get("SCOUT_BROWSER_CHANNEL", "chrome")
    last = None
    for c in ([ch] if ch not in ("auto", "") else ["chrome", None]):
        try:
            return pw.chromium.launch(headless=HEADLESS, **({"channel": c} if c else {}))
        except Exception as e:  # noqa: BLE001
            last = e
    if re.search(r"not found|executable", str(last), re.I):
        raise RuntimeError("Máy chưa cài Google Chrome – tải tại https://www.google.com/chrome/ rồi thử lại")
    raise RuntimeError(f"Không mở được Google Chrome: {str(last)[:200]}")


def _save_shot(page) -> str:
    try:
        d = data_dir() / "browser_logs"
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{now_vn():%Y%m%d-%H%M%S}-thu-vien-quang-cao.png"
        page.screenshot(path=str(p))
        return str(p)
    except Exception:  # noqa: BLE001
        return ""


def _scan(page, url: str, limit: int, say, cancel) -> list[dict]:
    """Một từ khóa: mở trang, đọc kết quả đầu, cuộn tới khi đủ hoặc hết."""
    found: dict[str, dict] = {}
    pending: list = []
    nav = {"status": 0}                                     # mã trả về của chính trang (kể cả khi trang rỗng)

    def on_response(resp):
        if resp.request.is_navigation_request() and resp.frame == page.main_frame:
            nav["status"] = resp.status
        if "/api/graphql" in resp.url:
            pending.append(resp)

    def add(rows):
        for r in rows:
            found.setdefault(str(r.get("ad_archive_id") or r.get("adArchiveID")), r)

    def drain():
        while pending:
            resp = pending.pop(0)
            try:
                text = resp.text()
            except Exception:  # noqa: BLE001 – phản hồi bị huỷ khi chuyển trang
                continue
            rows = parse_payload(text)
            add(rows)
            if not rows and (resp.status == 429 or _BLOCK_JSON.search(text[:3000])):
                raise _blocked("quá nhiều yêu cầu")

    def embedded():
        for t in page.eval_on_selector_all('script[type="application/json"]',
                                           "els=>els.map(e=>e.textContent).filter(t=>t.includes('ad_archive_id'))"):
            add(parse_payload(t))

    def body() -> str:
        try:
            return page.inner_text("body", timeout=3000)
        except Exception:  # noqa: BLE001
            return ""

    def check_block():
        if _BLOCK_URL.search(page.url):
            raise _blocked("trang đòi đăng nhập hoặc xác minh")
        if not found:
            m = _BLOCK_TEXT.search(body())
            if m:
                raise _blocked(f"trang báo “{m.group(0)}”")

    def rest(sec: float):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            if cancel is not None and cancel.is_set():
                raise Cancelled("Đã dừng theo yêu cầu")
            page.wait_for_timeout(200)

    page.on("response", on_response)
    try:
        err = None
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except Exception as e:  # noqa: BLE001
            err = e
        if nav["status"] in (401, 403, 429):
            raise _blocked(f"mã {nav['status']}")
        if err is not None:
            raise err
        t0 = time.monotonic()
        while not found:
            rest(1)
            drain()
            embedded()
            check_block()
            if not found and time.monotonic() - t0 > FIRST_WAIT:
                if _EMPTY_TEXT.search(body()):
                    return []
                shot = _save_shot(page)
                raise RuntimeError("Trang mở được nhưng app không đọc thấy quảng cáo nào (có thể Facebook vừa đổi giao diện)"
                                   + (f" – ảnh chụp: {shot}" if shot else ""))
        idle = 0
        while len(found) < limit and idle < 4 and time.monotonic() - t0 < KEYWORD_MAX:
            say(len(found))
            before = len(found)
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            rest(random.uniform(*PAUSE))
            drain()
            check_block()
            idle = 0 if len(found) > before else idle + 1
        return list(found.values())[:limit]
    finally:
        page.remove_listener("response", on_response)


def fetch(urls: list[tuple[str, str]], limit: int, hook=None, cancel=None) -> list[dict]:
    """urls: [(từ khóa, link Thư viện quảng cáo)]. Trả về dữ liệu thô như actor Apify."""
    left = _block_until() - time.time()
    if left > 0:
        raise Blocked(f"Facebook vừa chặn quét tự động – app đang nghỉ, thử lại sau {int(left // 3600) + 1} giờ nữa. "
                      "Trong lúc chờ, dùng link Mở Thư viện quảng cáo để xem trực tiếp")
    try:
        from playwright.sync_api import Error as PwError
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise RuntimeError("Bản app này thiếu thành phần trình duyệt") from e
    limit = min(limit, MAX_LIMIT)
    rows: list[dict] = []
    with sync_playwright() as pw:
        browser = _launch(pw)
        try:
            page = browser.new_context(locale="vi-VN", viewport={"width": 1280, "height": 900}).new_page()
            for i, (kw, url) in enumerate(urls):
                if i:
                    end = time.monotonic() + random.uniform(*KEYWORD_PAUSE)
                    while time.monotonic() < end:
                        if cancel is not None and cancel.is_set():
                            raise Cancelled("Đã dừng theo yêu cầu")
                        page.wait_for_timeout(200)

                def say(n, kw=kw):
                    if hook:
                        hook(kw, f"“{kw}” – đã đọc {n} quảng cáo")
                say(0)
                try:
                    rows += _scan(page, url, limit, say, cancel)
                except Blocked:
                    if not rows:
                        raise
                    break                                   # đã có kết quả từ khóa trước → giữ lại, không quét tiếp
        except PwError as e:
            if re.search(r"closed", str(e), re.I):
                raise RuntimeError("Cửa sổ quét đã bị đóng giữa chừng – bấm Quét quảng cáo để làm lại") from e
            if re.search(r"ERR_|Timeout", str(e)):
                raise RuntimeError("Không mở được trang Thư viện quảng cáo – kiểm tra mạng rồi thử lại") from e
            raise
        finally:
            try:
                browser.close()
            except Exception:  # noqa: BLE001
                pass
    return rows
