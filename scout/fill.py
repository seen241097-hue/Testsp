"""Bổ sung nguồn 1688 / giá Shopee cho các sản phẩm đã có trên bảng tính nhưng chưa có link 1688.

Không tìm lại video: sản phẩm được dựng lại từ tab SẢN PHẨM ĐỀ XUẤT + tab VIDEO (số liệu đã lưu)
và lịch sử nhận diện (từ khóa tìm 1688/Shopee). Nhờ vậy chỉ tốn phí cho bước tìm nguồn.
"""
from __future__ import annotations

import re

from .models import PLATFORM_LABEL, Product, Video
from .sheets.schema import TAB_PRODUCTS, TAB_VIDEOS
from .util import parse_dt, parse_kv, to_int

PLATFORM_FROM_LABEL = {v: k for k, v in PLATFORM_LABEL.items()}
SKIP_REASONS = ("Sản phẩm trong video không đạt", "Mọi nguồn 1688")


def _rows(backend, tab):
    h, rows = backend.read(tab)
    return [dict(zip(h, r)) for r in rows] if h else []


def _blank(v) -> bool:
    return v is None or str(v).strip() == ""


def _intents(text) -> dict:
    out = {}
    for name, n in re.findall(r"([^,:]+):\s*(\d+)", str(text or "")):
        out[name.strip()] = int(n)
    return out


def _video_from_row(r: dict, hist) -> Video:
    feats_text = str(r.get("Đặc điểm nhận dạng") or "")
    feats, _, var = feats_text.partition("| biến thể:")
    cache = (hist.video_cache(str(r.get("ID video"))) if hist else None) or {}
    v = Video(
        id=str(r.get("ID video")), platform=PLATFORM_FROM_LABEL.get(str(r.get("Nền tảng")), str(r.get("Nền tảng") or "")),
        url=str(r.get("Link") or ""), channel=str(r.get("Kênh") or ""),
        posted_at=parse_dt(r.get("Ngày đăng")), fetched_at=parse_dt(r.get("Thời điểm lấy số liệu")),
        views=to_int(r.get("Lượt xem")), likes=to_int(r.get("Thích")), comments=to_int(r.get("Bình luận")),
        shares=to_int(r.get("Chia sẻ")), category=str(r.get("Ngành hàng") or ""), keyword=str(r.get("Từ khóa") or ""),
        product_name=str(r.get("Tên sản phẩm trong video") or ""), features=parse_kv(feats), variant=parse_kv(var),
        data_label=str(r.get("Nhãn dữ liệu") or ""), product_id=str(r.get("ID sản phẩm") or ""),
        zh_query=cache.get("zh_query", ""), vi_query=cache.get("vi_query", ""),
    )
    v.total_comments_analyzed = to_int(r.get("BL đã phân tích")) or 0
    v.intent_counts = _intents(r.get("Chi tiết ý định")) if v.total_comments_analyzed else {}
    return v


def pending_products(backend, hist) -> list[Product]:
    """Sản phẩm chưa có link 1688 (trừ sản phẩm đã bị loại vì không đạt điều kiện)."""
    prods = _rows(backend, TAB_PRODUCTS)
    vids_by_p: dict[str, list] = {}
    for r in _rows(backend, TAB_VIDEOS):
        pid = str(r.get("ID sản phẩm") or "")
        if pid and not pid.startswith("Chưa"):
            vids_by_p.setdefault(pid, []).append(r)
    out = []
    for r in prods:
        pid = str(r.get("ID sản phẩm") or "")
        if not pid or not _blank(r.get("Nguồn 1688 khớp nhất")):
            continue
        if str(r.get("Lý do đề xuất") or "").startswith(SKIP_REASONS):
            continue
        info = hist.info(pid) if hist else {}
        videos = [_video_from_row(vr, hist) for vr in vids_by_p.get(pid, [])]
        feats = {}
        for v in videos:
            for k, val in v.features.items():
                feats.setdefault(k, val)
        p = Product(id=pid, name=str(r.get("Tên sản phẩm") or info.get("name") or pid),
                    category=str(r.get("Ngành hàng") or info.get("category") or ""),
                    model_code=info.get("model_code", ""), features=feats, videos=videos)
        p.is_new = False
        p.first_seen = info.get("first_seen", "")
        p.first_finder = info.get("first_finder", "") or str(r.get("Người tìm") or "")
        p.finders = list(info.get("finders", []))
        for v in videos:
            if v.data_label:
                p.data_labels.add(v.data_label)
        out.append(p)
    return out
