"""Nhà cung cấp dữ liệu Apify (https://apify.com) – chạy "actor" thu thập dữ liệu công khai.

Cần APIFY_TOKEN (Apify Console → Settings → API & Integrations). Mỗi nền tảng dùng một actor,
cấu hình trong [auto.*] của config.toml (tên actor + mẫu input). Lưu ý: actor là của bên thứ ba,
bạn tự chịu trách nhiệm tuân thủ điều khoản của nền tảng và của actor; chi phí tính theo Apify.

Các hàm map_* chuyển kết quả về cấu trúc nội bộ, chấp nhận nhiều tên trường khác nhau để
đổi actor mà không phải sửa mã.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from ..models import Listing, PriceTier, SourceOffer, Video, listing_id, source_id, video_id
from ..util import VN_TZ, now_vn, parse_dt, to_float, to_int
from .tiktok_research import NotConfigured

API = "https://api.apify.com/v2"


def token() -> str:
    t = os.environ.get("APIFY_TOKEN")
    if not t:
        raise NotConfigured("Chưa có APIFY_TOKEN – vào Cài đặt để nhập")
    return t


def fill(template, **values):
    """Thay '{query}', '{limit}'… trong mẫu input (giữ đúng kiểu số/danh sách)."""
    if isinstance(template, dict):
        return {k: fill(v, **values) for k, v in template.items()}
    if isinstance(template, list):
        return [fill(v, **values) for v in template]
    if isinstance(template, str):
        m = re.fullmatch(r"\{(\w+)\}", template)
        if m and m.group(1) in values:
            return values[m.group(1)]
        return re.sub(r"\{(\w+)\}", lambda mm: str(values.get(mm.group(1), mm.group(0))), template)
    return template


class NoRetry(RuntimeError):
    """Lỗi không nên tự chạy lại (đã chạy lâu / người dùng dừng) – tránh tốn thêm tín dụng."""
    no_retry = True


class Cancelled(NoRetry):
    pass


class QuotaExceeded(NoRetry):
    """Tài khoản Apify hết hạn mức tháng – mọi lượt chạy bị từ chối tới chu kỳ mới hoặc tới khi nâng hạn mức."""


def _quota_message() -> str:
    """Câu báo hết hạn mức, kèm số đã dùng và ngày làm mới nếu hỏi được Apify."""
    extra = ""
    try:
        req = urllib.request.Request(f"{API}/users/me/limits", headers={"Authorization": f"Bearer {token()}"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            d = json.loads(resp.read().decode("utf-8")).get("data") or {}
        used, cap = pick(d, "current.monthlyUsageUsd"), pick(d, "limits.maxMonthlyUsageUsd")
        if used is not None and cap is not None:
            extra += f" (đã dùng {float(used):.2f}/{float(cap):.2f} USD)"
        end = parse_dt(pick(d, "monthlyUsageCycle.endAt"))
        if end:
            extra += f". Hạn mức làm mới sau ngày {end.astimezone(VN_TZ):%d/%m/%Y}"
    except Exception:  # noqa: BLE001 – chỉ là thông tin thêm
        pass
    return ("Tài khoản Apify đã hết hạn mức tháng này" + extra +
            ". Cách xử lý: chờ kỳ mới, hoặc vào console.apify.com → Billing để nâng gói / tăng hạn mức")


_local = threading.local()


def set_progress(hook=None, cancel=None, label: str = ""):
    """Đặt hàm báo tiến độ / cờ dừng cho các lần gọi run_actor trong luồng hiện tại."""
    _local.hook, _local.cancel, _local.label = hook, cancel, label


def _api(method: str, path: str, body=None, timeout: int = 60):
    req = urllib.request.Request(f"{API}{path}", method=method,
                                 data=json.dumps(body).encode("utf-8") if body is not None else None,
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {token()}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8") or "null")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        if e.code == 402 or re.search(r"usage hard limit|usage limit exceeded|not-enough-usage", detail, re.I):
            raise QuotaExceeded(_quota_message()) from e
        if e.code in (401, 403):
            raise NoRetry(f"Apify từ chối ({e.code}) – kiểm tra token / quyền dùng actor: {detail}") from e
        raise RuntimeError(f"Apify HTTP {e.code}: {detail}") from e
    return data.get("data", data) if isinstance(data, dict) else data


def run_actor(actor: str, run_input: dict, timeout: int | None = None) -> list[dict]:
    """Chạy actor bất đồng bộ: khởi chạy → theo dõi tiến độ → lấy kết quả. Không bị cắt ở 5 phút."""
    timeout = timeout or int(os.environ.get("SCOUT_ACTOR_TIMEOUT", "900"))
    hook, cancel = getattr(_local, "hook", None), getattr(_local, "cancel", None)
    label = getattr(_local, "label", "") or actor
    run = _api("POST", f"/acts/{actor.replace('/', '~')}/runs", run_input)
    run_id, ds = run["id"], run.get("defaultDatasetId")
    t0 = time.monotonic()
    status = run.get("status", "READY")
    while status in ("READY", "RUNNING", "TIMING-OUT", "ABORTING"):
        if cancel is not None and cancel.is_set():
            try:
                _api("POST", f"/actor-runs/{run_id}/abort")
            finally:
                raise Cancelled("Đã dừng theo yêu cầu")
        elapsed = time.monotonic() - t0
        if elapsed > timeout:
            try:
                _api("POST", f"/actor-runs/{run_id}/abort")
            finally:
                raise NoRetry(f"Quá {timeout // 60} phút chưa xong – đã dừng lượt chạy (thử giảm số video)")
        time.sleep(4)
        try:
            run = _api("GET", f"/actor-runs/{run_id}")
            status = run.get("status", status)
            n = None
            if ds:
                info = _api("GET", f"/datasets/{ds}")
                n = (info or {}).get("itemCount")
        except RuntimeError:
            continue                                   # lỗi mạng thoáng qua khi theo dõi → hỏi lại
        if hook:
            m, s = divmod(int(time.monotonic() - t0), 60)
            hook(label, f"đang chạy {m}:{s:02d}" + (f" · đã lấy {n} kết quả" if n else ""))
    if status != "SUCCEEDED":
        raise NoRetry(f"Lượt chạy Apify kết thúc với trạng thái {status}: {run.get('statusMessage', '')}")
    items = _api("GET", f"/datasets/{ds}/items?format=json&clean=true", timeout=120) if ds else []
    if hook:
        hook(label, f"xong · {len(items or [])} kết quả")
    return items if isinstance(items, list) else []


def fetch_dataset_url(url: str) -> list[dict]:
    if "token=" not in url:
        url += ("&" if "?" in url else "?") + "token=" + urllib.parse.quote(token())
    if "format=" not in url:
        url += "&format=json"
    with urllib.request.urlopen(url, timeout=60) as r:
        data = json.loads(r.read().decode("utf-8"))
    return data if isinstance(data, list) else []


def pick(item: dict, *paths, default=None):
    """Lấy giá trị đầu tiên khác rỗng theo danh sách đường dẫn 'a.b.c'."""
    for p in paths:
        cur = item
        for part in p.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                cur = None
                break
        if cur not in (None, "", [], {}):
            return cur
    return default


# ------------------------------------------------------------------ video
def map_video(item: dict, platform: str, keyword: str, category: str) -> Video | None:
    url = pick(item, "webVideoUrl", "videoPageUrl", "shareUrl", "url", "postUrl", "share_url")
    if not url and platform == "douyin":
        aid = pick(item, "awemeId", "aweme_id", "id")
        url = f"https://www.douyin.com/video/{aid}" if aid else None
    if not url or not isinstance(url, str):
        return None
    caption = pick(item, "text", "desc", "title", "description", "caption", default="")
    tags = pick(item, "hashtags", "hashtagNames", "textExtra", default=[])
    if isinstance(tags, list):
        names = [t.get("name") if isinstance(t, dict) else str(t) for t in tags]
        names = [n for n in names if n]
        if names:
            caption = f"{caption} " + " ".join("#" + n for n in names)
    posted = pick(item, "createTimeISO", "publishedAt", "createTime", "create_time", "publishTime")
    cover = pick(item, "videoMeta.coverUrl", "videoMeta.originalCoverUrl", "coverUrl", "cover", "thumbnail",
                 "thumbnailUrl", "dynamicCover", "originCover", default="")
    if isinstance(cover, dict):
        cover = (cover.get("url_list") or cover.get("urlList") or [""])[0]
    if isinstance(cover, list):
        cover = cover[0] if cover else ""
    if not cover:
        lst = pick(item, "video.cover.url_list", "video.origin_cover.url_list", default=[])
        cover = lst[0] if isinstance(lst, list) and lst else ""
    dur = to_float(pick(item, "videoMeta.duration", "duration", "videoDuration", "video.duration"))
    if dur and dur > 1000:          # một số nguồn trả mili giây
        dur = dur / 1000
    return Video(
        id=video_id(platform, url), platform=platform, url=url,
        channel=str(pick(item, "authorMeta.name", "authorMeta.nickName", "authorNickname", "author.nickname",
                         "authorUniqueId", "author", default="")),
        posted_at=parse_dt(posted), fetched_at=now_vn(),
        views=to_int(pick(item, "playCount", "viewCount", "views", "stats.playCount")),
        likes=to_int(pick(item, "diggCount", "likeCount", "likes", "stats.diggCount")),
        comments=to_int(pick(item, "commentCount", "comments", "stats.commentCount")),
        shares=to_int(pick(item, "shareCount", "shares", "stats.shareCount")),
        description=str(caption or "")[:1000], category=category, keyword=keyword,
        cover_url=str(cover or ""), duration=int(round(dur)) if dur else None,
        data_label=f"Apify ({'TikTok VN' if platform == 'tiktok_vn' else 'Douyin'})",
    )


# ------------------------------------------------------------------ 1688
_TIER_RE = re.compile(r"(?:≥|>=|>)?\s*(\d+)\s*(?:[~\-–至到]\s*(\d+))?")


def parse_apify_tiers(raw) -> list[PriceTier]:
    tiers = []
    for t in raw or []:
        if not isinstance(t, dict):
            continue
        q = str(pick(t, "quantity", "beginAmount", "startQuantity", "minQuantity", default=""))
        price = to_float(pick(t, "price", "value"))
        m = _TIER_RE.search(q)
        if price is None or not m:
            continue
        lo, hi = int(m.group(1)), (int(m.group(2)) if m.group(2) else None)
        tiers.append(PriceTier(lo, hi, price))
    tiers.sort(key=lambda t: t.min_qty)
    for a, b in zip(tiers, tiers[1:]):        # bậc chỉ có số bắt đầu → suy ra số kết thúc
        if a.max_qty is None:
            a.max_qty = b.min_qty - 1
    return tiers


def map_offer(item: dict, product_id: str) -> SourceOffer | None:
    url = pick(item, "url", "detailUrl", "offerUrl", "productUrl")
    oid = pick(item, "offerId", "productId", "id")
    if not url and oid:
        url = f"https://detail.1688.com/offer/{oid}.html"
    if not url:
        return None
    tiers = parse_apify_tiers(pick(item, "priceTiers", "priceRanges", "tieredPrices", default=[]))
    if not tiers:
        p = to_float(pick(item, "price", "priceInfo.price", "minPrice"))
        moq = to_int(pick(item, "moq", "minOrderQuantity", "quantityBegin")) or 1
        if p is not None:
            tiers = [PriceTier(moq, None, p)]
    return SourceOffer(
        id=source_id(url), url=url, link_to=product_id,
        supplier=str(pick(item, "sellerName", "companyName", "shopName", "supplier", default="")),
        title=str(pick(item, "title", "subject", "name", default="")),
        tiers=tiers, moq=to_int(pick(item, "moq", "minOrderQuantity", "quantityBegin")) or (tiers[0].min_qty if tiers else None),
        checked_at=now_vn(), image_url=str(pick(item, "imageUrl", "image", "imgUrl", default="")),
        evidence="Tìm tự động (Apify) – chưa xem chi tiết SKU", data_label="Apify (1688)",
    )


# ------------------------------------------------------------------ Shopee / TikTok Shop
def map_listing(item: dict, product_id: str, platform: str = "shopee") -> Listing | None:
    row_type = item.get("rowType")
    if row_type and row_type != "product_listing":
        return None
    url = pick(item, "product_url", "url", "productUrl", "link")
    if not url:
        shop, it = pick(item, "shop_id", "shopid", "shopId"), pick(item, "item_id", "itemid", "itemId")
        url = f"https://shopee.vn/product/{shop}/{it}" if shop and it else None
    if not url:
        return None
    price = to_float(pick(item, "price", "price_min", "priceMin", "currentPrice"))
    if price is not None and price > 1e9:       # một số nguồn trả giá × 100000
        price = price / 100000
    return Listing(
        id=listing_id(platform, url), platform=platform, url=url, link_to=product_id,
        title=str(pick(item, "title", "name", default="")), shop=str(pick(item, "shop_name", "shopName", "seller", default="")),
        price_vnd=price, sold=to_int(pick(item, "sold", "historical_sold", "historicalSold", "monthly_sold", "soldCount")),
        rating=to_float(pick(item, "rating_star", "rating", "ratingStar")),
        reviews=to_int(pick(item, "rating_count", "ratingCount", "reviews")),
        match_type="Tương tự", fetched_at=now_vn(), data_label=f"Apify ({'Shopee' if platform == 'shopee' else 'TikTok Shop'})",
    )
