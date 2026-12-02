"""Bước 3 (tiếp): đánh giá thị trường VN, chấm điểm 100 và gắn trạng thái đề xuất."""
from __future__ import annotations

import math

from . import conditions as cnd
from .matching import NEED_CHECK, SIMILAR, VERIFIED
from .models import Product
from .signals import intent_ratio
from .util import norm, quantile

STATUS_PRIORITY = "Ưu tiên test"
STATUS_SMALL = "Test nhỏ"
STATUS_VERIFY = "Cần xác minh"
STATUS_DROP = "Tạm bỏ"

COMPONENT_LABELS = {
    "nhu_cau": "Nhu cầu",
    "bien_loi_nhuan": "Biên lợi nhuận",
    "canh_tranh": "Cạnh tranh (cao = ít đối thủ)",
    "nguon_hang": "Độ chắc chắn nguồn hàng",
    "noi_dung": "Khả năng làm nội dung",
}


def assess_market(p: Product) -> None:
    same = [l for l in p.listings if l.match_type == "Cùng mẫu"]
    sim = [l for l in p.listings if l.match_type != "Cùng mẫu"]
    sold_all = [l.sold for l in p.listings if l.sold is not None]
    sold_same = [l.sold for l in same if l.sold is not None]
    prices = [l.price_vnd for l in (same or p.listings) if l.price_vnd]
    top = max(p.listings, key=lambda l: l.sold or 0, default=None)
    m = {
        "same_count": len(same), "similar_count": len(sim),
        "sold_total": sum(sold_all) if sold_all else None,
        "sold_same": sum(sold_same) if sold_same else None,
        "price_p25": quantile(prices, "p25"), "price_median": quantile(prices, "median"),
        "price_p75": quantile(prices, "p75"),
        "top_share": (top.sold / sum(sold_all)) if top and top.sold and sold_all and sum(sold_all) else None,
        "missing_sold": sum(1 for l in p.listings if l.sold is None),
    }
    obs = []
    if p.listings:
        obs.append(f"{len(same)} listing cùng mẫu, {len(sim)} listing tương tự")
        if m["sold_total"] is not None:
            obs.append(f"tổng lượt bán hiển thị {m['sold_total']:,}")
        if m["price_median"]:
            obs.append(f"giá phổ biến {m['price_p25']:,.0f}–{m['price_p75']:,.0f}đ (trung vị {m['price_median']:,.0f}đ)")
        if m["missing_sold"]:
            obs.append(f"{m['missing_sold']} listing không có lượt bán")
    else:
        obs.append("chưa có listing tham chiếu trên Shopee/TikTok Shop")
    m["observed"] = "; ".join(obs)
    p.market = m


def _clamp(x: float) -> float:
    return max(0.0, min(100.0, x))


def score_product(p: Product, cfg: dict) -> None:
    w = dict(cfg.get("scoring", {}).get("weights", {}))
    tot = sum(w.values()) or 1.0
    w = {k: v / tot for k, v in w.items()}
    reasons: list[str] = []
    m, eco = p.market, p.economics
    passing = [v for v in p.videos if v.passes_filter] or p.videos

    # Nhu cầu: lượt bán VN (chính) + bình luận có ý định mua + xem/ngày (chỉ là tín hiệu phụ)
    parts, weights = [], []
    if m.get("sold_total") is not None:
        s = _clamp(20 * math.log10(m["sold_total"] + 1))
        parts.append(s); weights.append(0.5)
        reasons.append(f"Nhu cầu: {m['sold_total']:,} lượt bán hiển thị trên sàn VN → {s:.0f}")
    ratios = [r for r in (intent_ratio(v) for v in p.videos) if r is not None]
    if ratios:
        r = sum(ratios) / len(ratios)
        s = _clamp(r / 0.3 * 100)
        parts.append(s); weights.append(0.3)
        reasons.append(f"Nhu cầu: {r:.0%} bình luận hỏi giá/nơi mua/màu-size → {s:.0f}")
    vpds = [v.views_per_day for v in p.videos if v.views_per_day]
    if vpds:
        s = _clamp(20 * math.log10(max(vpds)))
        parts.append(s); weights.append(0.2)
        reasons.append(f"Nhu cầu: xem/ngày cao nhất {max(vpds):,.0f} (chỉ là tín hiệu phụ) → {s:.0f}")
    demand = sum(a * b for a, b in zip(parts, weights)) / sum(weights) if weights else 30.0
    if not weights:
        reasons.append("Nhu cầu: thiếu dữ liệu → tạm 30")

    # Biên lợi nhuận (kịch bản cơ sở)
    base = (eco.get("scenarios") or {}).get("co_so")
    if base and base["margin_before_ads"] is not None:
        margin = _clamp(base["margin_before_ads"] * 200)
        reasons.append(f"Biên LN: lãi trước QC {base['margin_before_ads']:.0%} giá bán (cơ sở) → {margin:.0f}")
    else:
        margin = 0.0
        reasons.append("Biên LN: chưa có giá vốn đúng biến thể → 0")

    # Cạnh tranh
    if p.listings:
        comp = _clamp(100 - 8 * m["same_count"] - 2 * m["similar_count"])
        if m.get("top_share") and m["top_share"] > 0.6 and (m.get("sold_total") or 0) > 5000:
            comp = _clamp(comp - 15)
            reasons.append("Cạnh tranh: một shop chiếm >60% lượt bán")
        reasons.append(f"Cạnh tranh: {m['same_count']} cùng mẫu, {m['similar_count']} tương tự → {comp:.0f}")
    else:
        comp = 50.0
        reasons.append("Cạnh tranh: chưa có dữ liệu sàn → 50 (trung tính)")

    # Nguồn hàng
    s = p.best_source
    if s is None:
        src = 0.0
        reasons.append("Nguồn: chưa có nguồn 1688 đúng biến thể → 0")
    else:
        src = {VERIFIED: 100.0, NEED_CHECK: 55.0, SIMILAR: 25.0}.get(s.match_label, 0.0)
        if "MOQ" in s.price_note:
            src -= 15
        if s.weight_kg is None or s.cn_ship_cny is None:
            src -= 10
        src = _clamp(src)
        reasons.append(f"Nguồn: '{s.match_label}', khớp {s.match_score:.0%} → {src:.0f}")

    # Nội dung
    n_good = len([v for v in p.videos if v.passes_filter])
    ers = [v.engagement_rate for v in passing if v.engagement_rate is not None]
    er = sum(ers) / len(ers) if ers else 0.0
    content = _clamp(min(n_good, 3) / 3 * 40 + min(er / 0.08, 1) * 30 + min(len(p.features), 4) / 4 * 30)
    reasons.append(f"Nội dung: {n_good} video đạt ngưỡng, tương tác TB {er:.1%}, {len(p.features)} điểm nhận dạng → {content:.0f}")

    comps = {"nhu_cau": demand, "bien_loi_nhuan": margin, "canh_tranh": comp, "nguon_hang": src, "noi_dung": content}
    p.score_parts = comps
    p.score = round(sum(comps[k] * w.get(k, 0) for k in comps), 1)
    p.score_reasons = reasons


def decide(p: Product, cfg: dict) -> None:
    th = cfg.get("scoring", {}).get("thresholds", {})
    eco, s, m = p.economics, p.best_source, p.market
    base = (eco.get("scenarios") or {}).get("co_so")
    cautious = (eco.get("scenarios") or {}).get("than_trong")
    to_verify, risks = [], []

    cond = cnd.from_cfg(cfg)
    if cond.active and not p.cond_status:
        p.cond_status, p.cond_note = cnd.check_product(p, cond)
    usable = [o for o in p.sources if o.variant_ok]          # bỏ qua dòng thuộc biến thể khác
    src_fail = bool(usable) and all(o.cond_status == cnd.FAIL for o in usable)
    if s is None:
        if src_fail:
            to_verify.append("Không có nguồn 1688 đạt điều kiện (" + cond.describe() + ") – tìm nguồn khác")
        elif p.sources:
            to_verify.append("Hỏi nhà cung cấp giá đúng biến thể " + ", ".join(f"{k}={v}" for k, v in p.variant.items()))
        else:
            to_verify.append("Tìm nguồn 1688 (từ khóa TQ/ảnh) và nhập vào nguon_1688.csv")
    else:
        if s.match_label != VERIFIED:
            to_verify.append("Đặt hàng mẫu hoặc xin ảnh thật/video chi tiết để xác nhận đúng mẫu")
        if s.unknown_keys:
            to_verify.append("Đối chiếu thêm: " + ", ".join(s.unknown_keys))
        if s.diff_keys:
            to_verify.append("Điểm khác so với video: " + "; ".join(s.diff_keys))
        if s.weight_kg is None:
            to_verify.append("Cân nặng thực tế để tính cước")
        if "MOQ" in s.price_note:
            risks.append(s.price_note)
        if s.cond_status == cnd.UNKNOWN:
            to_verify.append("Hỏi nhà cung cấp để kiểm điều kiện: " + s.cond_note)

    if m.get("same_count", 0) >= 8:
        risks.append(f"Đã có {m['same_count']} shop bán cùng mẫu – dễ bị đua giá")
    if not p.listings:
        risks.append("Chưa có giá tham chiếu VN – giá bán đang là giả định")
    if base and base["margin_before_ads"] is not None and base["margin_before_ads"] < 0.2:
        risks.append(f"Biên trước QC mỏng ({base['margin_before_ads']:.0%})")
    if cautious and cautious["profit_after_ads"] < 0:
        risks.append("Kịch bản thận trọng lỗ sau quảng cáo")
    if eco.get("assumptions"):
        risks.append("Chi phí còn giả định: " + ", ".join(eco["assumptions"][:4]) + ("…" if len(eco["assumptions"]) > 4 else ""))
    missing_metrics = [v.id for v in p.videos if "Thiếu" in v.calc_note]
    if missing_metrics:
        risks.append(f"{len(missing_metrics)} video thiếu chỉ số")

    if s is None or (s and s.match_label != VERIFIED):
        status = STATUS_VERIFY
        if base and base["profit_before_ads"] <= 0:
            status = STATUS_DROP
    elif base and base["profit_before_ads"] <= 0:
        status = STATUS_DROP
    elif p.score >= th.get("uu_tien_test", 70):
        status = STATUS_PRIORITY
    elif p.score >= th.get("test_nho", 50):
        status = STATUS_SMALL
    else:
        status = STATUS_DROP
    cond_drop = ""
    if p.cond_status == cnd.FAIL:
        cond_drop = "Sản phẩm trong video không đạt điều kiện: " + p.cond_note
    elif src_fail:
        cond_drop = "Mọi nguồn 1688 tìm được đều không đạt điều kiện: " + "; ".join(
            dict.fromkeys(o.cond_note for o in usable if o.cond_note))
    if cond_drop:
        status = STATUS_DROP

    # Lý do cụ thể
    best_parts = sorted(p.score_parts.items(), key=lambda kv: -kv[1])
    strong = ", ".join(f"{COMPONENT_LABELS[k]} {v:.0f}" for k, v in best_parts[:2])
    weak = ", ".join(f"{COMPONENT_LABELS[k]} {v:.0f}" for k, v in best_parts[-2:])
    if cond_drop:
        reason = cond_drop
    elif status == STATUS_VERIFY:
        reason = "Chưa đủ căn cứ để nhập: " + "; ".join(to_verify[:2])
    elif status == STATUS_DROP and base and base["profit_before_ads"] <= 0:
        reason = f"Lỗ ngay trước quảng cáo ({base['profit_before_ads']:,.0f}đ/đơn ở giá {base['price']:,.0f}đ)"
    else:
        facts = [f"Điểm {p.score:.0f}/100"]
        if m.get("sold_same"):
            facts.append(f"{m['sold_same']:,} lượt bán hiển thị của {m['same_count']} listing cùng mẫu")
        elif m.get("sold_total"):
            facts.append(f"{m['sold_total']:,} lượt bán hiển thị (listing tương tự)")
        ratios = [r for r in (intent_ratio(v) for v in p.videos) if r is not None]
        if ratios:
            facts.append(f"{sum(ratios) / len(ratios):.0%} bình luận hỏi giá/nơi mua/màu-size")
        if base:
            facts.append(f"CPA hòa vốn cơ sở {base['breakeven_cpa']:,.0f}đ ({base['breakeven_cpa'] / base['price']:.0%} giá bán)")
        if s:
            facts.append(f"nguồn: {s.match_label}")
        reason = " · ".join(facts) + f". Mạnh: {strong}; yếu: {weak}"
    p.status, p.reason, p.risks, p.to_verify = status, reason, risks, to_verify
    p.ad_angle = ad_angle(p)


def ad_angle(p: Product) -> str:
    intents: dict[str, int] = {}
    for v in p.videos:
        for k, n in v.intent_counts.items():
            intents[k] = intents.get(k, 0) + n
    feats = [v for k, v in p.features.items() if norm(k) not in {"mau", "kich thuoc"}][:3]
    hook = "Cận cảnh " + ", ".join(feats) if feats else "Demo sản phẩm"
    top = max(intents, key=intents.get) if intents else ""
    follow = {
        "Hỏi giá": "báo giá ngay trên màn hình và so với giá ngoài tiệm",
        "Hỏi nơi mua": "chỉ rõ giỏ hàng/link trong 3 giây đầu",
        "Hỏi màu/kích thước": "xếp đồ thật vào túi để thấy kích thước, lướt qua các màu",
    }.get(top, "thử dùng thực tế trong một tình huống hằng ngày")
    return f"{hook} trong 3 giây đầu; {follow}."
