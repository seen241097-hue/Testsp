"""Tab "Tìm video": tìm video TikTok VN / Douyin theo từ khóa và hiển thị ngay trong app.

Khác với "Chạy phân tích" (tìm → nhận diện → 1688 → Shopee → Sheets một mạch), ở đây chỉ tìm
video để xem trước. Người dùng xem lưới video, lọc/sắp xếp, tick chọn video ưng ý rồi mới bấm
"Phân tích sản phẩm" – lúc đó các video đã chọn được đưa vào quy trình (không tìm lại video).

Kết quả lần tìm gần nhất được lưu ở <thư mục dữ liệu>/tim_video.json để mở lại app vẫn thấy.
"""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime

from . import auto_search, signals
from .keywords import expand_keywords
from .models import Comment, Video
from .paths import data_dir
from .util import fmt_vn, now_vn, parse_dt

CACHE_FILE = "tim_video.json"
_DT_FIELDS = ("posted_at", "fetched_at")


def video_to_dict(v: Video) -> dict:
    d = asdict(v)
    for k in _DT_FIELDS:
        d[k] = d[k].isoformat() if isinstance(d[k], datetime) else None
    return d


def video_from_dict(d: dict) -> Video:
    d = dict(d)
    for k in _DT_FIELDS:
        d[k] = parse_dt(d.get(k))
    fields = Video.__dataclass_fields__
    return Video(**{k: v for k, v in d.items() if k in fields})


def card(v: Video, hist=None) -> dict:
    """Dữ liệu hiển thị một thẻ video."""
    age_days = None
    if v.posted_at and v.fetched_at:
        age_days = max((v.fetched_at - v.posted_at).total_seconds() / 86400, 0)
    intent = sum(v.intent_counts.values()) if v.intent_counts else 0
    cached = hist.video_cache(v.id) if hist else None
    product = None
    if cached and cached.get("product_id"):
        info = hist.info(cached["product_id"])
        if info:
            product = {"id": cached["product_id"], "name": info.get("name", ""),
                       "finder": info.get("first_finder", ""), "first_seen": info.get("first_seen", "")}
    return {
        "id": v.id, "platform": v.platform, "url": v.url, "cover": v.cover_url, "duration": v.duration,
        "caption": v.description, "channel": v.channel, "keyword": v.keyword,
        "posted": fmt_vn(v.posted_at), "age_days": age_days,
        "views": v.views, "likes": v.likes, "comments": v.comments, "shares": v.shares,
        "views_per_day": v.views_per_day, "engagement": v.engagement_rate,
        "intent": intent, "intent_detail": v.intent_counts, "comments_analyzed": v.total_comments_analyzed,
        "passes": v.passes_filter, "filter_note": v.filter_note, "product": product,
    }


def cards_with_sim(result: dict, hist=None) -> list[dict]:
    out = []
    for d in result.get("videos", []):
        c = card(video_from_dict(d), hist)
        if d.get("sim") is not None:
            c["sim"], c["sim_why"] = d["sim"], d.get("sim_why", "")
        out.append(c)
    return out


def search(cfg: dict, keyword: str, platforms: set, log, with_retry, hist=None, hook=None, cancel=None,
           kw_rows: list[dict] | None = None) -> dict:
    """Tìm video cho MỘT từ khóa (hoặc các cặp từ khóa Việt–Trung có sẵn `kw_rows`), tính chỉ số.
    Trả về {"videos": [...], "keyword": ...}; tìm bằng từ khóa thì lưu luôn bộ nhớ đệm."""
    kws = kw_rows or expand_keywords([keyword], cfg)
    videos, comments = auto_search.search_videos(cfg, kws, platforms, log, with_retry, hook=hook, cancel=cancel)
    if cancel is not None and cancel.is_set() and not videos:
        return load_cache() or {}             # dừng giữa chừng → giữ kết quả lần trước
    signals.analyze_comments(videos, comments)
    for v in videos:
        signals.compute_metrics(v)
        signals.apply_filter(v, cfg)
    result = {
        "keyword": keyword, "zh": kws[0]["zh"] if kws else "", "searched_at": fmt_vn(now_vn()),
        "videos": [video_to_dict(v) for v in videos],
        "comments": [{"video_id": c.video_id, "text": c.text} for c in comments],
    }
    if not kw_rows:
        save_cache(result)
    return result


def save_cache(result: dict):
    try:
        (data_dir() / CACHE_FILE).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def load_cache() -> dict | None:
    try:
        return json.loads((data_dir() / CACHE_FILE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def cards_from_result(result: dict | None, hist=None) -> list[dict]:
    if not result:
        return []
    return cards_with_sim(result, hist)


def selected(result: dict, ids: list[str]) -> tuple[list[Video], list[Comment]]:
    want = set(ids)
    vids = [video_from_dict(d) for d in result.get("videos", []) if d.get("id") in want]
    cmts = [Comment(c["video_id"], c["text"]) for c in result.get("comments", []) if c.get("video_id") in want]
    for v in vids:                      # chỉ số tính lại trong quy trình
        v.intent_counts, v.total_comments_analyzed = {}, 0
    return vids, cmts
