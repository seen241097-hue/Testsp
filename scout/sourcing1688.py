"""Tìm sản phẩm 1688 bằng hình ảnh – chạy trên Google Chrome của chính bạn (hồ sơ riêng "1688").

* Dán ảnh → app mở 1688.com (chạy ẩn) → bấm nút tìm bằng ảnh (camera) → đưa ảnh lên → đọc danh sách sản phẩm.
* Xem chi tiết: mở trang sản phẩm detail.1688.com → lấy tiêu đề, giá, thuộc tính, mô tả và toàn bộ ảnh shop cung cấp
  (ảnh chính + ảnh trong phần mô tả).
* Tải ảnh: lưu vào Ảnh/MKT-TALLC/1688/<mã sản phẩm>/ kèm file mo_ta.txt.
* 1688 đôi khi bắt đăng nhập hoặc kéo thanh trượt xác minh: app KHÔNG tự vượt qua – bấm "Mở cửa sổ 1688"
  để bạn tự đăng nhập / kéo thanh trượt một lần, sau đó tìm tiếp bình thường.
"""
from __future__ import annotations

import base64
import json
import os
import re
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .util import fmt_vn, now_vn

HOME = os.environ.get("SCOUT_1688_HOME", "https://www.1688.com/")
DETAIL = os.environ.get("SCOUT_1688_DETAIL", "https://detail.1688.com/offer/{oid}.html")
KEY = "site_1688"
LOGIN_URL = os.environ.get("SCOUT_1688_LOGIN", "https://login.1688.com/member/signin.htm")
IMG_HOSTS = re.compile(r"^https?://([\w-]+\.)*(alicdn\.com|1688\.com|taobaocdn\.com|tbcdn\.cn"
                       + ("|" + re.escape(os.environ["SCOUT_1688_TEST_HOST"]) if os.environ.get("SCOUT_1688_TEST_HOST") else "")
                       + r")(:\d+)?/", re.I)
CAMERA_RE = re.compile(r"(图片搜索|以图搜|拍照搜|搜图|图搜|上传图片|Tìm bằng hình|Image search|Search by image)", re.I)
CAPTCHA_RE = re.compile(r"(punish|_____tmd_____|x5secdata|captcha)", re.I)
LOGIN_RE = re.compile(r"(login\.1688\.com|login\.taobao\.com|passport\.)", re.I)


class Need(RuntimeError):
    """1688 cần bạn tự thao tác (đăng nhập / kéo thanh xác minh)."""


def default_root() -> Path:
    base = Path.home() / "Pictures"
    if not base.is_dir():
        base = Path.home()
    return base / "MKT-TALLC"


def _img_settings_file() -> Path:
    from .paths import data_dir
    return data_dir() / "images.json"


def img_settings() -> dict:
    try:
        return json.loads(_img_settings_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def set_img_folder(folder: str) -> str:
    folder = (folder or "").strip().strip('"')
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
    d = img_settings()
    d["folder"] = folder
    _img_settings_file().write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return str(out_root())


def out_root() -> Path:
    """Thư mục lưu ảnh (bạn chọn trong app; mặc định Ảnh/MKT-TALLC)."""
    f = img_settings().get("folder")
    return Path(f) if f else default_root()


RESULTS_JS = r"""() => {
  const seen = new Map();
  // giá trên 1688 hay bị tách dòng: "¥\n53\n.2" -> 53.2
  const flat = s => (s || '').replace(/,/g, '').replace(/([¥￥])\s+/g, '$1').replace(/(\d)\s*\n\s*(\.\d)/g, '$1$2');
  const num = s => { s = flat(s); const m = s.match(/[¥￥]\s*([0-9]+(?:\.[0-9]+)?)/) || s.match(/([0-9]+\.[0-9]{1,2})/); return m ? m[1] : ''; };
  const pickImg = card => {
    const imgs = [...card.querySelectorAll('img')];
    const img = imgs.find(i => /ibank|O1CN/.test(i.currentSrc || i.src || i.getAttribute('data-src') || '') && !/-tps-\d+-\d+/.test(i.src || ''))
             || imgs.find(i => (i.naturalWidth || i.width || 0) >= 100) || imgs[0];
    let src = img ? (img.getAttribute('src') || img.getAttribute('data-src') || img.getAttribute('data-lazy-src') || '') : '';
    if (src.startsWith('//')) src = 'https:' + src;
    return [img, src];
  };
  const add = (oid, card, a) => {
    if (!oid || seen.has(oid)) return;
    const [img, src] = pickImg(card);
    const txt = (card.innerText || '').split('\n').map(s => s.trim()).filter(Boolean);
    const tEl = card.querySelector('[class*=titleText], [class*=offerTitle], [class*=title]');
    const title = ((a && a.getAttribute('title')) || (tEl && tEl.innerText) || (img && img.getAttribute('alt'))
                   || txt.find(t => t.length > 8 && !/[¥￥]/.test(t)) || '').trim();
    const attrs = txt.filter(t => /[:：]/.test(t) && t.length < 30).slice(0, 3).join(' · ');
    const shop = txt.find(t => /(公司|商行|厂|店|批发|工厂|贸易|经营部)/.test(t) && t.length < 40) || '';
    const sold = (txt.find(t => /(成交|已售|销量|\+件|万件)/.test(t) && /\d/.test(t) && !/起批/.test(t))
                  || txt.find(t => /件/.test(t) && /\d/.test(t) && !/起批/.test(t)) || '').slice(0, 30);
    const moq = (txt.find(t => /起批/.test(t)) || '').slice(0, 20);
    seen.set(oid, {offer_id: oid, url: 'https://detail.1688.com/offer/' + oid + '.html',
                   title: ((title.length < 6 && attrs) ? (title + ' ' + attrs).trim() : title).slice(0, 160),
                   price: num(card.innerText), image: src, shop: shop.slice(0, 60), sold, moq});
  };
  // trang tìm bằng ảnh 2025+: mỗi thẻ là [data-renderkey="..._<offerId>"]
  for (const card of document.querySelectorAll('[data-renderkey]')) {
    const m = (card.getAttribute('data-renderkey') || '').match(/(\d{6,})$/);
    if (m) add(m[1], card, null);
    if (seen.size >= 60) break;
  }
  if (!seen.size) for (const a of document.querySelectorAll('a[href*="offer/"], a[href*="offerId="], a[data-offer-id], [data-offerid] a')) {
    const href = a.href || '';
    const m = href.match(/offer\/(\d{6,})/) || href.match(/offerId=(\d{6,})/) || [null, a.getAttribute('data-offer-id') || (a.closest('[data-offerid]') || {getAttribute(){return ''}}).getAttribute('data-offerid')];
    const oid = m && m[1];
    if (!oid || seen.has(oid)) continue;
    let card = a;
    for (let i = 0; i < 7 && card.parentElement; i++) {
      if (card.querySelector('img') && /[¥￥]|\d+\.\d/.test(card.innerText || '')) break;
      card = card.parentElement;
    }
    add(oid, card, a);
    if (seen.size >= 60) break;
  }
  return [...seen.values()];
}"""

# nút "搜索" trong khung "以图搜款" (hiện sau khi đưa ảnh vào) – trang chủ 1688 bản 2025 không tự chuyển trang nữa
IMG_READY_JS = r"""() => [...document.querySelectorAll('[class*=previewList] img, [class*=imageSearchPopover] img, [class*=preview] img')]
  .some(i => i.offsetParent && /^(data:|blob:|https?:)/.test(i.src || ''))"""
IMG_SEARCH_BTN_JS = r"""() => {
  const vis = b => b.offsetParent && b.offsetWidth > 20 && !b.disabled;
  const all = [...document.querySelectorAll('button, [role=button], a')].filter(b => vis(b) && /^\s*搜\s*索\s*$/.test(b.innerText || ''));
  const pop = all.find(b => b.closest('[class*=imageSearch], [class*=popover], [class*=Popover], [class*=image-search]'))
           || all.find(b => /actionPrimary|primary/i.test(b.className || ''));
  const b = pop || null;
  if (!b) return false;
  b.scrollIntoView({block: 'center'}); b.click(); return true;
}"""

DETAIL_JS = r"""() => {
  const q = s => document.querySelector(s);
  const title = ((q('h1') || q('.title-text') || q('[class*=title] h1') || {}).innerText || document.title || '').trim();
  const attrs = [];
  for (const row of document.querySelectorAll('table tr, .offer-attr-item, [class*=attribute] li, [class*=attr] .item, dl')) {
    const t = (row.innerText || '').replace(/\s+/g, ' ').trim();
    if (t && t.length < 120 && /[:：]|\s/.test(t)) attrs.push(t);
    if (attrs.length > 60) break;
  }
  const priceTxt = ((q('[class*=price]') || {}).innerText || '').replace(/\s+/g, ' ').slice(0, 200);
  const shop = ((q('[class*=company-name]') || q('[class*=shop-name]') || q('[class*=companyName]') || {}).innerText || '').trim().slice(0, 80);
  const desc = ((q('#detailContentContainer') || q('[class*=detail-desc]') || q('[class*=description]') || q('.content-detail') || {}).innerText || '').trim().slice(0, 4000);
  const imgs = [];
  const add = (u, kind) => { if (!u) return; if (u.startsWith('//')) u = 'https:' + u; if (!/^https?:/.test(u)) return; imgs.push([u, kind]); };
  for (const im of document.querySelectorAll('img')) {
    const u = im.getAttribute('src') || im.getAttribute('data-src') || im.getAttribute('data-lazyload-src') || im.getAttribute('data-lazy-src') || '';
    const inDesc = !!im.closest('#detailContentContainer, [class*=detail-desc], [class*=description], .content-detail, [class*=desc]');
    const r = im.getBoundingClientRect();
    if ((im.naturalWidth && im.naturalWidth < 120) && !inDesc) continue;
    add(u, inDesc ? 'desc' : (r.top < 900 ? 'main' : 'other'));
  }
  return {title, attrs, price: priceTxt, shop, desc, imgs, html_len: document.documentElement.outerHTML.length};
}"""


def clean_img(u: str) -> str:
    """Ảnh gốc khổ lớn: bỏ đuôi thu nhỏ kiểu .220x220.jpg / _b.jpg / _.webp của alicdn."""
    u = (u or "").strip().replace("\\/", "/")
    if u.startswith("//"):
        u = "https:" + u
    u = re.sub(r"(\.(?:jpe?g|png|webp|gif))(?:_[^/?#]*|\.\d+x\d+[^/?#]*)$", r"\1", u, flags=re.I)
    u = re.sub(r"\.(?:\d+x\d+|search|summ)\.(jpe?g|png)$", r".\1", u, flags=re.I)
    return u


def offer_id(text: str) -> str:
    m = re.search(r"offer/(\d{6,})", text or "") or re.search(r"offerId=(\d{6,})", text or "") or re.fullmatch(r"\s*(\d{6,})\s*", text or "")
    return m.group(1) if m else ""


def decode_image(data_url: str) -> tuple[bytes, str]:
    m = re.match(r"data:image/(\w+);base64,(.*)$", data_url or "", re.S)
    if not m:
        raise ValueError("Ảnh không hợp lệ – dán (Ctrl+V) hoặc chọn file ảnh JPG/PNG/WEBP")
    ext = {"jpeg": "jpg"}.get(m.group(1).lower(), m.group(1).lower())
    raw = base64.b64decode(m.group(2))
    if len(raw) > 15 * 1024 * 1024:
        raise ValueError("Ảnh lớn quá 15MB")
    return raw, ext


class Source1688:
    def __init__(self, worker=None):
        self._w = worker
        self.lock = threading.Lock()
        self.last: dict = {"results": [], "at": "", "error": ""}

    @property
    def w(self):
        if self._w is None:
            from .facebook.browser import BrowserWorker
            self._w = BrowserWorker()
        return self._w

    # ------------------------------------------------------------ tiện ích
    def _check(self, page):
        url = page.url
        if LOGIN_RE.search(url):
            raise Need("1688 yêu cầu đăng nhập – bấm 'Mở cửa sổ 1688', đăng nhập tài khoản 1688 của bạn rồi tìm lại")
        txt = ""
        try:
            txt = page.locator("body").inner_text(timeout=3000)[:3000]
        except Exception:  # noqa: BLE001
            pass
        if CAPTCHA_RE.search(url) or page.locator("#nc_1_n1z, .nc_iconfont, #nocaptcha, .baxia-dialog").count() \
                or re.search(r"(请按住滑块|拖动到最右边|访问验证|安全验证|unusual traffic)", txt):
            raise Need("1688 bắt xác minh (kéo thanh trượt) – bấm 'Mở cửa sổ 1688', tự kéo thanh trượt rồi tìm lại. "
                       "App không tự vượt xác minh.")

    @staticmethod
    def _logged_in(ctx) -> bool | None:
        """Đã đăng nhập 1688 chưa (cookie __cn_logon__=true). None nếu không đọc được."""
        try:
            ck = {c["name"]: c["value"] for c in ctx.cookies(["https://www.1688.com", "https://login.1688.com"])}
        except Exception:  # noqa: BLE001
            return None
        if "__cn_logon__" in ck:
            return ck["__cn_logon__"] == "true"
        return bool(ck.get("cookie2") and ck.get("_tb_token_")) or None

    @staticmethod
    def _login_popup(page) -> bool:
        try:
            # chỉ khung đăng nhập thật (login.1688.com / login.taobao.com / passport…), KHÔNG phải khung "flow-connect"
            # luôn có sẵn trên trang chủ 1688
            return bool(page.evaluate("""() => [...document.querySelectorAll('iframe')].some(f => f.offsetParent
                && f.offsetWidth > 250 && f.offsetHeight > 250
                && /(login\\.1688\\.com|login\\.taobao\\.com|passport\\.|havanaone|member\\/signin)/i.test(f.src || ''))"""))
        except Exception:  # noqa: BLE001
            return False

    def show(self):
        """Mở Google Chrome bình thường (không bị app điều khiển) để bạn đăng nhập 1688 / kéo thanh xác minh.
        Trang đăng nhập 1688/Taobao chặn trình duyệt tự động nên phải đăng nhập theo cách này. Đóng cửa sổ khi xong."""
        self.w.open_manual(KEY, LOGIN_URL)

    def _not_manual(self):
        if self._w is not None and self._w.manual_open(KEY):
            raise Need("Cửa sổ đăng nhập 1688 đang mở – đăng nhập xong hãy ĐÓNG cửa sổ Chrome đó rồi bấm lại")

    # ------------------------------------------------------------ tìm bằng ảnh
    def search_image(self, img: bytes, ext: str = "jpg", visible: bool = False) -> list[dict]:
        self._not_manual()
        tmp = Path(tempfile.gettempdir()) / f"mkt1688_{int(time.time() * 1000)}.{ext}"
        tmp.write_bytes(img)
        w = self.w

        def run():
            ctx = w._open(KEY, headless=not visible)
            page = w._tab(ctx)
            before = set(ctx.pages)
            try:
                page.goto(HOME, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(2500)
                self._check(page)
                start = page.url
                # ô tải ảnh của nút "以图搜款" – chờ trang chạy xong (React gắn sự kiện) rồi mới đưa ảnh vào
                inp = page.locator('input[type=file][aria-label*="图"], input[type=file][accept*="jpg"]')
                try:
                    inp.first.wait_for(state="attached", timeout=20000)
                    page.wait_for_load_state("networkidle", timeout=15000)
                except Exception:  # noqa: BLE001
                    inp = page.locator("input[type=file]")
                page.wait_for_timeout(1500)
                if not inp.count():
                    for loc in (page.get_by_text(CAMERA_RE), page.locator("[class*=camera], [class*=img-search], [class*=imgSearch], "
                                                                          "[class*=image-search], [title*=图片], [aria-label*=图片]")):
                        if loc.count():
                            try:
                                with page.expect_file_chooser(timeout=6000) as fc:
                                    loc.first.click()
                                fc.value.set_files(str(tmp))
                                break
                            except Exception:  # noqa: BLE001
                                page.wait_for_timeout(1000)
                                if inp.count():
                                    break
                    else:
                        raise RuntimeError("Không thấy nút tìm bằng ảnh (camera) trên 1688.com" + w._where(page))
                before = set(ctx.pages)

                def give():
                    """Đưa ảnh vào ô 以图搜款 rồi bấm 搜索 trong khung ảnh (1688 bản 2025 chỉ hiện ảnh xem trước,
                    phải bấm 搜索 mới mở trang kết quả – thường ở tab mới)."""
                    if inp.count():
                        inp.first.set_input_files(str(tmp))
                    for _ in range(20):                       # chờ ảnh xem trước (tối đa ~10s) hoặc trang tự chuyển
                        page.wait_for_timeout(500)
                        if page.url != start or [x for x in ctx.pages if x not in before]:
                            return
                        try:
                            if page.evaluate(IMG_READY_JS):
                                break
                        except Exception:  # noqa: BLE001
                            pass
                    page.wait_for_timeout(600)
                    try:
                        if page.evaluate(IMG_SEARCH_BTN_JS):
                            return
                    except Exception:  # noqa: BLE001
                        pass
                    # không thấy nút trong khung ảnh: bấm nút 搜索 chính cạnh ô tìm kiếm
                    try:
                        btn = page.locator("button[class*=searchBtn], button:has-text('搜索')")
                        if btn.count() and page.evaluate(IMG_READY_JS):
                            btn.first.click(timeout=5000)
                    except Exception:  # noqa: BLE001
                        pass

                give()
                # 1688 mở trang kết quả (cùng tab hoặc tab mới)
                end = time.time() + 60
                res, cur = [], page
                while time.time() < end:
                    page.wait_for_timeout(1500)
                    for p in [page] + [x for x in ctx.pages if x not in before]:
                        if p.url != start and re.search(r"(youyuan|imageSearch|image_search|image-search|imgsearch|search)", p.url, re.I):
                            cur = p
                    self._check(cur)
                    if cur is page and page.url == start and self._logged_in(ctx) is not True and self._login_popup(page):
                        raise Need("1688 bật khung đăng nhập – cần đăng nhập 1688 trước. Bấm 'Mở cửa sổ 1688', đăng nhập, "
                                   "ĐÓNG cửa sổ đó rồi bấm Tìm lại.")
                    try:
                        cur.mouse.wheel(0, 1500)
                    except Exception:  # noqa: BLE001
                        pass
                    if cur is page and page.url == start and not getattr(page, "_retried", False) and time.time() > end - 45:
                        page._retried = True                       # chưa chuyển trang: đưa ảnh lại 1 lần
                        try:
                            give()
                        except Exception:  # noqa: BLE001
                            pass
                        continue
                    res = cur.evaluate(RESULTS_JS) if cur is not page or page.url != start else []
                    if len(res) >= 8 or (res and time.time() > end - 40):
                        cur.wait_for_timeout(1500)
                        res = cur.evaluate(RESULTS_JS)
                        break
                if not res:
                    if cur is page and page.url == start:
                        if self._logged_in(ctx) is not True:
                            raise Need("1688 chưa nhận ảnh vì chưa đăng nhập – bấm 'Mở cửa sổ 1688', đăng nhập, ĐÓNG cửa sổ đó rồi tìm lại.")
                        raise RuntimeError("1688 không mở trang kết quả sau khi đưa ảnh lên – thử lại, hoặc tick 'Hiện cửa sổ Chrome khi tìm' để xem"
                                           + w._where(cur))
                    raise RuntimeError("1688 chưa trả kết quả cho ảnh này" + w._where(cur))
                for r in res:
                    r["image"] = clean_img(r.get("image", ""))
                return res
            finally:
                for x in [x for x in ctx.pages if x not in before and x is not page]:
                    try:
                        x.close()
                    except Exception:  # noqa: BLE001
                        pass
                w._close(KEY, ctx, page)
        try:
            res = w.call("Tìm 1688 bằng ảnh", run, timeout=180)
        finally:
            tmp.unlink(missing_ok=True)
        with self.lock:
            self.last = {"results": res, "at": fmt_vn(now_vn()), "error": ""}
        return res

    # ------------------------------------------------------------ chi tiết sản phẩm
    def detail(self, oid: str, visible: bool = False) -> dict:
        self._not_manual()
        oid = offer_id(oid) or oid
        if not re.fullmatch(r"\d{6,}", oid or ""):
            raise ValueError("Mã/đường dẫn sản phẩm 1688 không hợp lệ")
        w = self.w

        def run():
            ctx = w._open(KEY, headless=not visible)
            page = w._tab(ctx)
            try:
                page.goto(DETAIL.format(oid=oid), wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(2500)
                self._check(page)
                for _ in range(14):                         # cuộn để tải ảnh phần mô tả (tải lười)
                    page.mouse.wheel(0, 1600)
                    page.wait_for_timeout(450)
                page.wait_for_timeout(1200)
                info = page.evaluate(DETAIL_JS)
                html = page.content()
                # ảnh trong dữ liệu trang (ảnh chính đủ khổ) + trang mô tả riêng nếu có
                extra = [(u, "main") for u in re.findall(r"https?:(?:\\?/){2}cbu01\.alicdn\.com(?:\\?/)img(?:\\?/)ibank(?:\\?/)[^\"'\s<>]+?\.(?:jpe?g|png|webp)", html)]
                desc_url = ""
                m = re.search(r'"(?:detailUrl|descUrl|detail_url)"\s*:\s*"([^"]+)"', html)
                if m:
                    desc_url = m.group(1).replace("\\/", "/")
                    desc_url = ("https:" + desc_url) if desc_url.startswith("//") else desc_url
                if desc_url:
                    try:
                        r = page.request.get(desc_url, timeout=30000)
                        body = r.text()
                        for u in re.findall(r"(?:https?:)?//[\w.-]*alicdn\.com/[^\"'\s<>\\]+?\.(?:jpe?g|png|webp)", body):
                            extra.append((u, "desc"))
                        if not info.get("desc"):
                            txt = re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", body))
                            info["desc"] = re.sub(r"\s+", " ", txt).strip()[:4000]
                    except Exception:  # noqa: BLE001
                        pass
                return info, extra
            finally:
                w._close(KEY, ctx, page)
        info, extra = w.call("Xem chi tiết 1688", run, timeout=180)
        main, desc, seen = [], [], set()
        for u, kind in list(info.get("imgs") or []) + extra:
            u = clean_img(u.replace("\\/", "/"))
            if not IMG_HOSTS.match(u) or u in seen or re.search(r"(sprite|icon|logo|avatar|\.gif$|/tps/|lazyload|blank)", u, re.I):
                continue
            seen.add(u)
            (desc if kind == "desc" else main).append(u)
        attrs = list(dict.fromkeys(a for a in info.get("attrs") or [] if a))[:40]
        return {"offer_id": oid, "url": DETAIL.format(oid=oid), "title": info.get("title", "").replace(" - 阿里巴巴", "").strip(),
                "price": info.get("price", ""), "shop": info.get("shop", ""), "attrs": attrs, "desc": info.get("desc", ""),
                "main_images": main[:40], "desc_images": desc[:80], "at": fmt_vn(now_vn())}

    # ------------------------------------------------------------ tải ảnh
    @staticmethod
    def fetch(url: str, timeout: int = 40) -> tuple[bytes, str]:
        if not IMG_HOSTS.match(url or ""):
            raise ValueError("Chỉ tải ảnh từ 1688/alicdn")
        req = urllib.request.Request(url, headers={"Referer": "https://detail.1688.com/",
                                                   "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131 Safari/537.36"})
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 – chỉ host ảnh 1688 (kiểm tra ở trên)
            return r.read(), r.headers.get("Content-Type", "image/jpeg")

    def download(self, oid: str, urls: list[str], meta: dict | None = None, folder: str = "") -> dict:
        oid = offer_id(oid) or re.sub(r"\D", "", oid or "") or "anh"
        dest = Path(folder) if folder else out_root() / "1688" / oid
        dest.mkdir(parents=True, exist_ok=True)
        ok, errors = 0, []
        for i, u in enumerate(urls, start=1):
            try:
                data, ctype = self.fetch(u)
                ext = ".png" if "png" in ctype else ".webp" if "webp" in ctype else ".jpg"
                (dest / f"{i:02d}{ext}").write_bytes(data)
                ok += 1
            except Exception as e:  # noqa: BLE001
                errors.append(f"{i}: {e}")
        if meta:
            lines = [meta.get("title", ""), meta.get("url", ""), "", "Giá: " + (meta.get("price") or ""), "Shop: " + (meta.get("shop") or ""),
                     "", "Thuộc tính:", *meta.get("attrs", []), "", "Mô tả:", meta.get("desc", "")]
            if meta.get("vi"):
                lines += ["", "— Bản dịch tiếng Việt —", meta["vi"]]
            (dest / "mo_ta.txt").write_text("\n".join(lines), encoding="utf-8")
        return {"folder": str(dest), "saved": ok, "errors": errors[:10]}


def translate_vi(meta: dict) -> str:
    """Dịch tiêu đề + thuộc tính + mô tả sang tiếng Việt bằng Gemini (gọn, giữ số đo/chất liệu)."""
    from .imageedit import GEMINI_URL, GEMINI_VISION_MODELS, _post_json
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key:
        raise RuntimeError("Chưa có khóa Gemini – vào Cài đặt nhập Google Gemini API key")
    text = "\n".join([meta.get("title", ""), *meta.get("attrs", [])[:30], meta.get("desc", "")[:3000]])
    sys_ = ("Dịch thông tin sản phẩm bán sỉ 1688 sau sang tiếng Việt tự nhiên cho người bán hàng online. Giữ nguyên số đo, "
            "chất liệu, mã, màu. Trình bày: Tên sản phẩm, Thông số (gạch đầu dòng), Mô tả ngắn. Chỉ trả về bản dịch.\n\n")
    body = {"contents": [{"role": "user", "parts": [{"text": sys_ + text}]}], "generationConfig": {"temperature": 0.2}}
    last = ""
    for model in GEMINI_VISION_MODELS:
        st, data = _post_json(GEMINI_URL.format(model=model), body, {"x-goog-api-key": key}, timeout=120)
        if st == 200:
            try:
                return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"]).strip()
            except (KeyError, IndexError, TypeError):
                last = "Gemini không trả bản dịch"
                continue
        last = (data.get("error") or {}).get("message", f"HTTP {st}")
        if st not in (400, 404):
            break
    raise RuntimeError(f"Gemini chưa dịch được: {last}")


_src: Source1688 | None = None


def source() -> Source1688:
    global _src
    if _src is None:
        _src = Source1688()
    return _src


def results_json(res) -> str:
    return json.dumps(res, ensure_ascii=False)


def img_query(url: str) -> str:
    return "/api/1688/img?u=" + urllib.parse.quote(url, safe="")
