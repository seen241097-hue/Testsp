"""Chuyển kết quả phân tích thành các dòng cho từng tab."""
from __future__ import annotations

from ..economics import COST_LABELS
from ..matching import RANK_LABEL
from ..models import PLATFORM_LABEL, Product, Video
from ..scoring import COMPONENT_LABELS
from ..signals import intent_ratio
from ..util import fmt_vn, now_vn
from .merge import Link

# Cột phụ thuộc nguồn 1688 / thị trường – để trống (giữ số cũ) nếu nguồn đó lỗi trong lần chạy này
DERIVED_COLS = [
    "Trạng thái", "Điểm (100)", "Giá vốn về kho", "Giá bán dự kiến",
    "CPA hòa vốn – Thận trọng", "CPA hòa vốn – Cơ sở", "CPA hòa vốn – Lạc quan",
    "Lãi sau QC – Thận trọng", "Lãi sau QC – Cơ sở", "Lãi sau QC – Lạc quan",
    "Lý do đề xuất", "Rủi ro chính", "Điều kiện sản phẩm", "Cần kiểm tra trước khi nhập", "Góc quảng cáo thử",
    "Chi tiết chấm điểm", "Nguồn 1688 khớp nhất", "Nhãn nguồn", "Thị trường VN (quan sát)", "Giả định đang dùng",
]


def _cond_text(p: Product):
    parts = []
    if p.cond_status:
        parts.append(f"Sản phẩm: {p.cond_status} ({p.cond_note})")
    if p.best_source and p.best_source.cond_status:
        parts.append(f"Nguồn chọn: {p.best_source.cond_status} ({p.best_source.cond_note})")
    elif any(o.variant_ok for o in p.sources) and all(o.cond_status == "Không đạt" for o in p.sources if o.variant_ok):
        parts.append("Không nguồn 1688 nào đạt")
    return "\n".join(parts) or None


def _r(x, nd=0):
    return None if x is None else round(x, nd) if nd else int(round(x))


def _feat(d: dict) -> str:
    return "; ".join(f"{k}={v}" for k, v in d.items())


def best_video(p: Product, platform: str | None = None) -> Video | None:
    vids = [v for v in p.videos if platform is None or v.platform == platform]
    if not vids:
        return None
    return max(vids, key=lambda v: (v.passes_filter, intent_ratio(v) or 0, v.views_per_day or 0))


def product_record(p: Product, cfg: dict, failed_upstream: list[str], user: str = "") -> dict:
    sc = p.economics.get("scenarios", {})
    w = cfg.get("scoring", {}).get("weights", {})
    tot = sum(w.values()) or 1
    detail = [f"{COMPONENT_LABELS[k]}: {v:.0f} × {w.get(k, 0) / tot:.0%}" for k, v in p.score_parts.items()]
    bv = best_video(p)
    s = p.best_source
    assumptions = []
    if p.economics.get("price_basis"):
        assumptions.append("Giá bán: " + p.economics["price_basis"])
    if p.economics.get("assumptions"):
        assumptions.append("GIẢ ĐỊNH: " + ", ".join(p.economics["assumptions"]))
    if p.economics.get("missing_soft"):
        assumptions.append("Dùng mặc định cho: " + ", ".join(p.economics["missing_soft"]))
    rec = {
        "ID sản phẩm": p.id, "Tên sản phẩm": p.name, "Ngành hàng": p.category,
        "Trạng thái": p.status, "Điểm (100)": p.score,
        "Giá vốn về kho": _r(p.economics.get("landed_cost")), "Giá bán dự kiến": _r(p.expected_price),
        "Lý do đề xuất": p.reason, "Rủi ro chính": "\n".join(f"• {x}" for x in p.risks),
        "Cần kiểm tra trước khi nhập": "\n".join(f"• {x}" for x in p.to_verify) or "—",
        "Góc quảng cáo thử": p.ad_angle,
        "Chi tiết chấm điểm": "\n".join(detail + ["—"] + p.score_reasons),
        "Nguồn 1688 khớp nhất": Link(s.url, s.supplier or "1688") if s else None,
        "Điều kiện sản phẩm": _cond_text(p),
        "Nhãn nguồn": s.match_label if s else ("Không có biến thể phù hợp" if p.sources else "Chưa có nguồn"),
        "Video tốt nhất": Link(bv.url, PLATFORM_LABEL.get(bv.platform, bv.platform)) if bv else None,
        "Số video TikTok / Douyin": f"{sum(v.platform == 'tiktok_vn' for v in p.videos)} / {sum(v.platform == 'douyin' for v in p.videos)}",
        "ID video liên quan": ", ".join(v.id for v in p.videos),
        "ID nguồn 1688": ", ".join(o.id for o in sorted(p.sources, key=lambda o: (o.rank == 0, o.rank)) if o.rank) or None,
        "ID listing VN": ", ".join(l.id for l in p.listings) or None,
        "Thị trường VN (quan sát)": p.market.get("observed"),
        "Giả định đang dùng": "\n".join(assumptions),
        "Nhãn dữ liệu": ", ".join(sorted(p.data_labels)),
        "Người tìm": p.first_finder or user or None,
        "Người đã gặp": ", ".join(p.finders or ([user] if user else [])) or None,
        "Mới / Đã gặp": "Mới" if p.is_new else "Đã gặp trước",
        "Lần đầu tìm thấy": p.first_seen or None,
        "Số lần xuất hiện": p.times_seen,
        "Cập nhật lúc": fmt_vn(now_vn()),
    }
    for key, label in (("than_trong", "Thận trọng"), ("co_so", "Cơ sở"), ("lac_quan", "Lạc quan")):
        x = sc.get(key)
        rec[f"CPA hòa vốn – {label}"] = _r(x["breakeven_cpa"]) if x else None
        rec[f"Lãi sau QC – {label}"] = _r(x["profit_after_ads"]) if x else None
    if failed_upstream:
        for c in DERIVED_COLS:
            rec[c] = None
    return rec


def summary_record(p: Product, run_id: str, user: str) -> dict:
    """Dòng cho tab TỔNG HỢP: ngày, người chạy, link sản phẩm, giá, link video, lượt xem, điểm."""
    tt, dy = best_video(p, "tiktok_vn"), best_video(p, "douyin")
    s = p.best_source
    return {
        "ID dòng": f"{run_id}|{p.id}", "Ngày": fmt_vn(now_vn()), "Người chạy": user or None,
        "Tên sản phẩm": p.name,
        "Link sản phẩm (1688)": Link(s.url, "1688") if s else None,
        "Giá nhập 1688 (¥)": s.unit_price_cny if s else None,
        "Giá bán dự kiến (₫)": _r(p.expected_price),
        "Link video TikTok": Link(tt.url, "TikTok") if tt else None,
        "Lượt xem TikTok": tt.views if tt else None,
        "Link video Douyin": Link(dy.url, "Douyin") if dy else None,
        "Lượt xem Douyin": dy.views if dy else None,
        "Điểm đánh giá (100)": p.score, "Trạng thái": p.status, "ID sản phẩm": p.id,
    }


def video_record(v: Video, user: str = "") -> dict:
    intent = sum(v.intent_counts.values()) if v.total_comments_analyzed else None
    return {
        "ID video": v.id, "Nền tảng": PLATFORM_LABEL.get(v.platform, v.platform), "Link": Link(v.url, "Mở video"),
        "Kênh": v.channel, "Ngày đăng": fmt_vn(v.posted_at), "Thời điểm lấy số liệu": fmt_vn(v.fetched_at),
        "Lượt xem": v.views, "Thích": v.likes, "Bình luận": v.comments, "Chia sẻ": v.shares,
        "Tỷ lệ tương tác": _r(v.engagement_rate, 4), "Xem TB/ngày": _r(v.views_per_day),
        "Cách tính / chỉ số thiếu": v.calc_note,
        "BL đã phân tích": v.total_comments_analyzed or None, "BL ý định mua": intent,
        "Chi tiết ý định": ", ".join(f"{k}: {n}" for k, n in v.intent_counts.items()) or ("Chỉ có BL xã giao" if v.total_comments_analyzed else "Chưa có bình luận"),
        "Đạt ngưỡng lọc": v.filter_note, "Từ khóa": v.keyword, "Ngành hàng": v.category,
        "ID sản phẩm": v.product_id or "Chưa gán sản phẩm", "Tên sản phẩm trong video": v.product_name,
        "Đặc điểm nhận dạng": _feat(v.features) + (f" | biến thể: {_feat(v.variant)}" if v.variant else ""),
        "Mốc thời gian thấy SP": v.product_timestamp, "Nhãn dữ liệu": v.data_label, "Người tìm": user or None,
    }


def source_records(p: Product, user: str = "") -> list[dict]:
    out = []
    for o in p.sources:
        out.append({
            "ID nguồn": o.id, "ID sản phẩm": p.id, "Vai trò": RANK_LABEL.get(o.rank, ""),
            "Link 1688": Link(o.url, "Mở 1688"), "Nhà cung cấp": o.supplier, "Tiêu đề": o.title,
            "Mã mẫu": o.model_code, "Biến thể": o.variant_text,
            "Giá theo biến thể & SL (CNY)": o.unit_price_cny, "Cách lấy giá": o.price_note,
            "MOQ": o.moq, "Ship nội địa TQ (CNY)": o.cn_ship_cny, "Cân nặng (kg)": o.weight_kg,
            "Mức độ khớp": o.match_label, "Điểm khớp": round(o.match_score, 3),
            "Điều kiện": (f"{o.cond_status}: {o.cond_note}" if o.cond_status else None),
            "Bằng chứng đối chiếu": o.evidence, "Thời điểm kiểm tra": fmt_vn(o.checked_at), "Nhãn dữ liệu": o.data_label,
            "Người tìm": user or None,
        })
    return out


def listing_record(l, user: str = "") -> dict:
    return {
        "ID listing": l.id, "ID sản phẩm": l.product_id or "Chưa gán", "Sàn": PLATFORM_LABEL.get(l.platform, l.platform),
        "Link": Link(l.url, "Mở listing"), "Tiêu đề": l.title, "Shop": l.shop, "Biến thể": l.variant_text,
        "Giá (VND)": _r(l.price_vnd), "Đã bán": l.sold, "Đánh giá (sao)": l.rating, "Số đánh giá": l.reviews,
        "Loại": l.match_type, "Thời điểm lấy số liệu": fmt_vn(l.fetched_at), "Nhãn dữ liệu": l.data_label,
        "Người tìm": user or None,
    }


def config_records(cfg: dict, keywords: list[dict]) -> list[dict]:
    t = fmt_vn(now_vn())
    rows = []

    def add(group, key, value, kind, desc=""):
        if isinstance(value, list):
            value = ", ".join(str(x) for x in value)
        rows.append({"Nhóm": group, "Khóa": key, "Giá trị": value, "Loại dữ liệu": kind, "Mô tả": desc, "Cập nhật lúc": t})

    run = cfg.get("run", {})
    for k in ("keywords", "categories", "days_back", "date_from", "date_to", "platforms", "mode", "order_qty"):
        add("Chạy", f"run.{k}", run.get(k), "Thiết lập")
    for kw in keywords:
        add("Từ khóa", f"kw.{kw['vi']}", kw["zh"] or "(chưa dịch được)", "Sinh tự động",
            "Thiếu từ điển: " + ", ".join(kw["missing"]) if kw["missing"] else "Từ khóa tiếng Trung để tìm Douyin/1688")
    for plat, f in cfg.get("filters", {}).items():
        for k, v in f.items():
            if k == "categories":
                for cat, cf in v.items():
                    for k2, v2 in cf.items():
                        add("Ngưỡng lọc", f"filters.{plat}.{cat}.{k2}", v2, "Thiết lập")
            else:
                add("Ngưỡng lọc", f"filters.{plat}.{k}", v, "Thiết lập")
    cond_labels = {"width_min_cm": "Chiều ngang tối thiểu (cm)", "width_max_cm": "Chiều ngang tối đa (cm)",
                   "price_unit": "Đơn vị giá nhập", "price_min": "Giá nhập tối thiểu", "price_max": "Giá nhập tối đa",
                   "compartments_min": "Số ngăn tối thiểu", "compartments_max": "Số ngăn tối đa",
                   "materials": "Chất liệu được chấp nhận"}
    for k, v in (cfg.get("conditions") or {}).items():
        add("Điều kiện sản phẩm", f"conditions.{k}", v if v not in (None, "", 0) else "(không giới hạn)", "Thiết lập",
            cond_labels.get(k, ""))
    verified = set(cfg.get("costs", {}).get("verified_cost_keys", []))
    for k, v in cfg.get("costs", {}).items():
        if k == "verified_cost_keys":
            continue
        add("Chi phí", f"costs.{k}", v, "Dữ liệu thực tế" if k in verified else "GIẢ ĐỊNH", COST_LABELS.get(k, ""))
    for sk, sc in cfg.get("scenarios", {}).items():
        for k, v in sc.items():
            add("Kịch bản", f"scenarios.{sk}.{k}", v, "GIẢ ĐỊNH" if k != "label" else "Thiết lập")
    for k, v in cfg.get("scoring", {}).get("weights", {}).items():
        add("Trọng số", f"weights.{k}", v, "Thiết lập", COMPONENT_LABELS.get(k, ""))
    for k, v in cfg.get("scoring", {}).get("thresholds", {}).items():
        add("Ngưỡng trạng thái", f"thresholds.{k}", v, "Thiết lập")
    return rows
