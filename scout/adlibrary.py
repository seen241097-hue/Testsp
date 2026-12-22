"""Tab "Tìm quảng cáo": quét Thư viện quảng cáo công khai của Facebook theo từ khóa rồi đề xuất mẫu đáng xem.

Hai cách đọc trang công khai facebook.com/ads/library, đều KHÔNG dùng tài khoản Facebook nào của người dùng:
"serpapi" = SerpApi (gói miễn phí có lượt mỗi tháng, providers/serpapi.py); "apify" = actor Apify (tốn tín dụng).
(Từng thử tự mở trình duyệt trên máy ở v1.3.111: Facebook trả 403 ngay → đã gỡ, không làm lại.)
Thư viện quảng cáo không công bố lượt thích / đơn hàng / chi tiêu của quảng cáo thương mại, nên điểm đề xuất chỉ dựa
trên: khớp từ khóa, số ngày đã chạy và số bản cùng mẫu đang chạy (chạy lâu, nhân nhiều bản → nhiều khả năng hiệu quả).

Kết quả lần quét gần nhất lưu ở <thư mục dữ liệu>/tim_quang_cao.json.
"""
from __future__ import annotations

import json
import re
import urllib.parse

from .paths import data_dir
from .providers import apify, serpapi
from .util import fmt_vn, now_vn, parse_dt, strip_accents, to_int

CACHE_FILE = "tim_quang_cao.json"
DEFAULT_ACTOR = "curious_coder/facebook-ads-library-scraper"
# máy cũ có config.toml riêng, chưa có mục [auto.facebook_ads] → dùng mặc định này
DEFAULT_INPUT = {"urls": "{urls}", "limitPerSource": "{limit}", "scrapeAdDetails": False}
COUNTRIES = ("VN", "TH", "PH", "MY", "ID", "US", "ALL")
MAX_KEYWORDS = 5
MIN_LIMIT, MAX_LIMIT = 10, 200       # actor không chịu chạy khi xin dưới 10 kết quả


def split_keywords(text: str) -> list[str]:
    out = []
    for k in re.split(r"[,;\n]+", str(text or "")):
        k = " ".join(k.split())[:100]
        if k and k.lower() not in [o.lower() for o in out]:
            out.append(k)
    return out[:MAX_KEYWORDS]


def library_url(keyword: str, country: str = "VN", active: str = "active", media: str = "all") -> str:
    q = {"active_status": active, "ad_type": "all", "country": country, "q": keyword,
         "search_type": "keyword_unordered", "media_type": media}
    return "https://www.facebook.com/ads/library/?" + urllib.parse.urlencode(q)


def _http(u) -> str:
    """Chỉ nhận địa chỉ http(s) – link trong quảng cáo do người lạ đặt."""
    u = str(u or "").strip()
    return u if re.match(r"https?://", u, re.I) else ""


def _text(v) -> str:
    if isinstance(v, dict):
        v = apify.pick(v, "text", "markup.__html")
    s = re.sub(r"<br\s*/?>", "\n", str(v or ""), flags=re.I)
    s = re.sub(r"<[^>]+>", "", s).strip()
    return "" if "{{" in s else s          # quảng cáo danh mục chỉ có mẫu {{product.name}} → lấy ở thẻ con


def _dicts(v) -> list[dict]:
    """Danh sách dict; phần tử là link trần → {"image": link}."""
    return [x if isinstance(x, dict) else {"image": x} for x in v if isinstance(x, (dict, str))] if isinstance(v, list) else []


def map_ad(item: dict, now=None) -> dict | None:
    """Một dòng kết quả (Apify: nội dung nằm trong "snapshot"; SerpApi: nằm phẳng) → thẻ quảng cáo."""
    pick = apify.pick
    aid = str(pick(item, "ad_archive_id", "adArchiveID", "adArchiveId", "Ad Archive ID", default="")).strip()
    if not re.fullmatch(r"\d{5,30}", aid):
        return None
    now = now or now_vn()
    snap = item.get("snapshot") if isinstance(item.get("snapshot"), dict) else item
    cards = _dicts(snap.get("cards"))
    images, videos = _dicts(snap.get("images")), _dicts(snap.get("videos"))

    def first(sources, *keys):
        for s in sources:
            v = pick(s, *keys)
            if v:
                return v
        return ""

    def text(*keys):
        for s in [snap, *cards]:
            for k in keys:
                t = _text(s.get(k))
                if t:
                    return t
        return ""

    video = _http(first(videos + cards, "video_hd_url", "videoHdUrl", "video_sd_url", "videoSdUrl",
                        "video_hd", "video_sd"))
    image = _http(first(videos + cards, "video_preview_image_url", "videoPreviewImageUrl", "video_preview_image") or
                  first(images + cards, "resized_image_url", "resizedImageUrl", "original_image_url", "originalImageUrl",
                        "resized_image", "original_image", "image"))
    start = parse_dt(pick(item, "start_date", "startDate", "start_date_formatted", "startDateFormatted"))
    end = parse_dt(pick(item, "end_date", "endDate", "end_date_formatted", "endDateFormatted"))
    active = item.get("is_active", item.get("isActive")) is not False
    days = None
    if start:
        stop = now if active or not end else min(end, now)
        days = max((stop - start).days, 0)
    plats = pick(item, "publisher_platform", "publisherPlatform", "publisher_platforms", default=[])
    page_id = str(pick(item, "page_id", "pageID", "pageId", default=""))
    page_url = _http(pick(snap, "page_profile_uri", "pageProfileUri"))
    if not page_url and page_id.isdigit():
        page_url = f"https://www.facebook.com/{page_id}"
    return {
        "id": aid, "url": f"https://www.facebook.com/ads/library/?id={aid}",
        "page": str(pick(item, "page_name", "pageName", default="") or pick(snap, "page_name", "pageName", default="")),
        "page_id": page_id, "page_url": page_url,
        "page_likes": to_int(pick(snap, "page_like_count", "pageLikeCount")),
        "text": text("body")[:3000], "title": text("title")[:300],
        "cta": text("cta_text", "ctaText", "call_to_action")[:60],
        "link": _http(first([snap, *cards], "link_url", "linkUrl")),
        "image": image, "video": video, "kind": "video" if video else "image" if image else "",
        "platforms": [str(p).lower() for p in plats] if isinstance(plats, list) else [],
        "start": start.strftime("%d/%m/%Y") if start else "", "days": days, "active": active,
        "variants": max(to_int(pick(item, "collation_count", "collationCount")) or 1, 1),
        "group": str(pick(item, "collation_id", "collationId", "collationID", default="")),
    }


def dedupe(ads: list[dict]) -> list[dict]:
    """Cùng mẫu (cùng nhóm của Facebook, hoặc cùng Page + cùng lời) chỉ giữ 1 thẻ – bản chạy lâu nhất."""
    out: dict = {}
    seen, alias = set(), {}
    for a in ads:
        if a["id"] in seen:
            continue
        seen.add(a["id"])
        keys = [("id", a["id"])]
        if a["group"]:
            keys.append(("g", a["group"]))
        if a["text"]:
            keys.append(("t", a["page_id"] or a["page"], a["text"]))
        root = next((alias[k] for k in keys if k in alias), None)
        if root is None:
            root = keys[0]
            out[root] = dict(a, _n=1)
        else:
            old = out[root]
            keep = dict(a if (a["days"] or 0) > (old["days"] or 0) else old)
            keep["_n"] = old["_n"] + 1
            keep["variants"] = max(old["variants"], a["variants"])
            out[root] = keep
        for k in keys:
            alias.setdefault(k, root)
    res = []
    for a in out.values():
        a["variants"] = max(a["variants"], a.pop("_n"))
        res.append(a)
    return res


def _words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", strip_accents(s).lower())


def relevance(ad: dict, keywords: list[str]) -> float:
    """0–1: phần chữ của từ khóa (khớp nhất) có trong lời, tiêu đề, tên Page hoặc link."""
    link = urllib.parse.unquote(ad["link"])
    hay = _words(" ".join([ad["text"], ad["title"], ad["page"], link]))
    joined, have = " " + " ".join(hay) + " ", set(hay)
    best = 0.0
    for k in keywords:
        w = _words(k)
        if not w:
            continue
        if " " + " ".join(w) + " " in joined:
            return 1.0
        best = max(best, 0.8 * sum(x in have for x in w) / len(w))
    return best


def score(ad: dict, keywords: list[str]) -> tuple[int, list[str]]:
    rel = relevance(ad, keywords)
    days, n = ad["days"] or 0, ad["variants"]
    pts = 50 * rel + 30 * min(days / 60, 1) + 20 * min((n - 1) / 9, 1)
    if not ad["active"]:
        pts *= 0.6
    why = []
    if rel >= 1:
        why.append("đúng từ khóa")
    elif rel < 0.5:
        why.append("ít khớp từ khóa")
    if days >= 30:
        why.append(f"đã chạy {days} ngày")
    if n >= 3:
        why.append(f"{n} bản cùng mẫu")
    if not ad["active"]:
        why.append("đã tắt")
    return round(pts), why


def _rows_apify(cfg: dict, keywords: list[str], country: str, limit: int, active: str, media: str, hook, cancel) -> list:
    conf = (cfg.get("auto") or {}).get("facebook_ads") or {}
    urls = [{"url": library_url(k, country, active, media)} for k in keywords]
    apify.set_progress(hook, cancel, "Thư viện quảng cáo")
    try:
        return apify.run_actor(conf.get("actor") or DEFAULT_ACTOR,
                               apify.fill(conf.get("input") or DEFAULT_INPUT, urls=urls, limit=limit,
                                          query=keywords[0], country=country))
    finally:
        apify.set_progress()


def _rows_serpapi(keywords: list[str], country: str, limit: int, active: str, media: str, hook, cancel) -> tuple[list, str]:
    """(kết quả, ghi chú). Từ khóa sau bị lỗi → giữ kết quả các từ khóa trước vì đã tốn lượt."""
    rows: list = []
    for k in keywords:
        def on_page(n, k=k):
            if hook:
                hook(k, f"“{k}” – đã lấy {n} quảng cáo")
        on_page(0)
        try:
            rows += serpapi.ad_library(k, country, active, media, limit, on_page, cancel)
        except apify.Cancelled:
            raise
        except apify.NoRetry as e:
            if not rows:
                raise
            return rows, f"Dừng ở từ khóa “{k}”: {e}"
    return rows, ""


def search(cfg: dict, keywords: list[str], country: str = "VN", limit: int = 50, active: str = "active",
           media: str = "all", hook=None, cancel=None, source: str = "serpapi") -> dict:
    note = ""
    if source == "serpapi":
        items, note = _rows_serpapi(keywords, country, limit, active, media, hook, cancel)
    else:
        items = _rows_apify(cfg, keywords, country, limit, active, media, hook, cancel)
    rows = [i for i in items if isinstance(i, dict)]
    ads = [a for a in (map_ad(i) for i in rows) if a]
    if rows and not ads:
        err = next((str(i["error"]) for i in rows if i.get("error")), "")
        raise RuntimeError("Công cụ quét trả về dữ liệu lạ, không đọc được quảng cáo nào" + (f": {err[:200]}" if err else ""))
    ads = dedupe(ads)
    for a in ads:
        a["score"], a["why"] = score(a, keywords)
    ads.sort(key=lambda a: -a["score"])
    result = {"keywords": keywords, "country": country, "active": active, "media": media,
              "searched_at": fmt_vn(now_vn()), "raw_count": len(rows), "ads": ads,
              "note": note, "quota": serpapi.quota() if source == "serpapi" else {}}
    save_cache(result)
    return result


def save_cache(result: dict):
    try:
        (data_dir() / CACHE_FILE).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def load_cache() -> dict:
    try:
        d = json.loads((data_dir() / CACHE_FILE).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}
