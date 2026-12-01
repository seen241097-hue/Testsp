"""Bước 1: tính chỉ số video và phân loại bình luận có ý định mua."""
from __future__ import annotations

import re

from .config import video_filter
from .models import Comment, Video
from .util import norm

# Mẫu so khớp trên văn bản đã bỏ dấu (tiếng Việt) và nguyên văn (tiếng Trung)
INTENT_PATTERNS = {
    "Hỏi giá": [
        r"giá", r"\bgia (bn|bao|nhieu|sao|the nao|ca)", r"bao nhieu", r"\bbn\b", r"bnhieu", r"bao tien", r"\bnhiu\b", r"\d+k\b.*\?",
        "多少钱", "价格", "价钱", "几块", "贵吗",
    ],
    "Hỏi nơi mua": [
        r"mua o dau", r"mua dau", r"\blink\b", r"\bxin link\b", r"o dau ban", r"shop nao", r"dat hang",
        r"\border\b", r"\bib\b", r"\binbox\b", r"con hang", r"\bship\b", r"giỏ hàng", r"gio hang",
        "链接", "哪里买", "怎么买", "在哪买", "求链接", "有货", "同款", "小黄车", "下单",
    ],
    "Hỏi màu/kích thước": [
        r"màu", r"\bmau (gi|nao|khac|den|trang|be|nau|hong)\b", r"\bsize\b", r"kich thuoc", r"\bkich co\b", r"\bto khong\b", r"dung duoc",
        r"\bdai\b.*\brong\b", r"\bcm\b", r"vua (laptop|ipad|a4)",
        "颜色", "什么颜色", "尺寸", "多大", "能装", "有没有黑色", "有白色",
    ],
}
_COMPILED = {k: [re.compile(p) for p in v] for k, v in INTENT_PATTERNS.items()}


def classify_comment(text: str) -> str:
    """Trả về loại ý định mua, hoặc '' nếu là bình luận xã giao."""
    raw = text or ""
    folded = norm(raw) + " " + raw.lower()
    for label, pats in _COMPILED.items():
        if any(p.search(folded) for p in pats):
            return label
    return ""


def analyze_comments(videos: list[Video], comments: list[Comment]) -> None:
    by_vid: dict[str, list[Comment]] = {}
    for c in comments:
        c.intent = classify_comment(c.text)
        by_vid.setdefault(c.video_id, []).append(c)
    for v in videos:
        cs = by_vid.get(v.id, [])
        v.total_comments_analyzed = len(cs)
        counts: dict[str, int] = {}
        for c in cs:
            if c.intent:
                counts[c.intent] = counts.get(c.intent, 0) + 1
        v.intent_counts = counts


def intent_ratio(v: Video) -> float | None:
    if not v.total_comments_analyzed:
        return None
    return sum(v.intent_counts.values()) / v.total_comments_analyzed


def compute_metrics(v: Video) -> None:
    notes, missing = [], []
    for name, val in (("lượt xem", v.views), ("thích", v.likes), ("bình luận", v.comments), ("chia sẻ", v.shares)):
        if val is None:
            missing.append(name)
    parts = [(n, x) for n, x in (("thích", v.likes), ("bình luận", v.comments), ("chia sẻ", v.shares)) if x is not None]
    if v.views and parts:
        v.engagement_rate = sum(x for _, x in parts) / v.views
        notes.append("Tỷ lệ tương tác = (" + " + ".join(n for n, _ in parts) + ") / lượt xem")
    else:
        v.engagement_rate = None
        notes.append("Không tính được tỷ lệ tương tác (thiếu lượt xem hoặc toàn bộ tương tác)")
    if v.views is not None and v.posted_at and v.fetched_at:
        days = max((v.fetched_at - v.posted_at).total_seconds() / 86400, 1.0)
        v.views_per_day = v.views / days
        notes.append(f"Xem/ngày = lượt xem / {days:.1f} ngày (tối thiểu 1)")
    else:
        v.views_per_day = None
        notes.append("Không tính được xem/ngày (thiếu lượt xem hoặc ngày đăng)")
    if missing:
        notes.insert(0, "Thiếu: " + ", ".join(missing))
    v.calc_note = "; ".join(notes)


def apply_filter(v: Video, cfg: dict) -> None:
    f = video_filter(cfg, v.platform, v.category)
    reasons = []
    if v.posted_at and v.fetched_at and f.get("max_age_days"):
        age = (v.fetched_at - v.posted_at).days
        if age > f["max_age_days"]:
            reasons.append(f"đăng {age} ngày > {f['max_age_days']}")
    elif not v.posted_at:
        reasons.append("không rõ ngày đăng (vẫn giữ)")
    if f.get("min_views") and v.views is not None and v.views < f["min_views"]:
        reasons.append(f"xem {v.views:,} < {f['min_views']:,}")
    if f.get("min_engagement_rate") and v.engagement_rate is not None and v.engagement_rate < f["min_engagement_rate"]:
        reasons.append(f"tương tác {v.engagement_rate:.1%} < {f['min_engagement_rate']:.1%}")
    hard = [r for r in reasons if "vẫn giữ" not in r]
    v.passes_filter = not hard
    v.filter_note = "Đạt" if not reasons else ("; ".join(reasons))
