"""Bước 2: đối chiếu nguồn 1688 với sản phẩm trong video.

Nhãn:
- "Đã xác minh đúng mẫu": đã kiểm tra hàng mẫu và không có điểm khác, HOẶC mã mẫu trùng
  và mọi khóa ưu tiên (ngăn/khóa/dây) đều có ở cả hai bên và khớp, không có điểm khác.
- "Mẫu tương tự": có ít nhất một đặc điểm quan sát được bị khác (liệt kê cụ thể).
- "Cần xác minh": trông giống nhưng còn thiếu thông tin để khẳng định.

Giá nhập lấy theo đúng biến thể và bậc số lượng đặt, không lấy giá thấp nhất hiển thị.
"""
from __future__ import annotations

from . import conditions as cnd
from .models import Product, SourceOffer
from .util import nkv, norm, norm_code

VERIFIED = "Đã xác minh đúng mẫu"
NEED_CHECK = "Cần xác minh"
SIMILAR = "Mẫu tương tự"
LABEL_RANK = {VERIFIED: 0, NEED_CHECK: 1, SIMILAR: 2}


def link_offers(products: list[Product], offers: list, key_attr: str = "link_to") -> list:
    """Gắn bản ghi (nguồn 1688 hoặc listing) vào sản phẩm theo product_key / mã mẫu / ID / link video."""
    index: dict[str, Product] = {}
    for p in products:
        index[norm_code(p.id)] = p
        if p.model_code:
            index[norm_code(p.model_code)] = p
        for v in p.videos:
            if v.product_key:
                index[norm_code(v.product_key)] = p
            index[norm_code(v.url)] = p
            index[norm_code(v.id)] = p
    orphans = []
    for o in offers:
        p = index.get(norm_code(getattr(o, key_attr)))
        if p is None:
            orphans.append(o)
            continue
        o.product_id = p.id
    return orphans


def compare_attributes(product: Product, offer: SourceOffer, priority_keys: list[str], pw: float):
    matched, diff, unknown = [], [], []
    total_w = got_w = 0.0
    oattr = {norm(k): (k, v) for k, v in offer.attributes.items()}
    for k, pv in product.features.items():
        nk = norm(k)
        w = pw if nk in priority_keys else 1.0
        total_w += w
        if nk not in oattr:
            unknown.append(k)
            continue
        ov = oattr[nk][1]
        if norm(ov) == norm(pv):
            matched.append(k)
            got_w += w
        else:
            diff.append(f"{k}: video '{pv}' ≠ 1688 '{ov}'")
    score = got_w / total_w if total_w else 0.0
    return matched, diff, unknown, score


def variant_matches(product: Product, offer: SourceOffer) -> tuple[bool, str]:
    if not product.variant:
        return True, ""
    if not offer.variant:
        return True, "nguồn không ghi biến thể – cần hỏi lại nhà cung cấp"
    pv, ov = nkv(product.variant), nkv(offer.variant)
    disp = {norm(k): f"{k}={v}" for k, v in offer.variant.items()}
    bad = [k for k, v in pv.items() if k in ov and ov[k] != v]
    if bad:
        return False, "khác biến thể: " + ", ".join(disp[k] for k in bad)
    return True, ""


def price_for_qty(offer: SourceOffer, qty: int) -> tuple[float | None, str]:
    if not offer.tiers:
        return None, "không có bảng giá"
    notes = []
    tiers = sorted(offer.tiers, key=lambda t: t.min_qty)
    chosen = None
    for t in tiers:
        if qty >= t.min_qty and (t.max_qty is None or qty <= t.max_qty):
            chosen = t
    if chosen is None:
        chosen = tiers[0]
        notes.append(f"SL {qty} dưới bậc giá thấp nhất ({tiers[0].min_qty}) – dùng giá bậc đầu")
    if offer.moq and qty < offer.moq:
        notes.append(f"SL {qty} < MOQ {offer.moq}")
    notes.insert(0, f"giá bậc {chosen.min_qty}{'+' if chosen.max_qty is None else '-' + str(chosen.max_qty)} cho SL {qty}")
    return chosen.price_cny, "; ".join(notes)


def evaluate_offers(product: Product, cfg: dict) -> None:
    mcfg = cfg.get("matching", {})
    pkeys = [norm(k) for k in mcfg.get("priority_keys", [])]
    pw = float(mcfg.get("priority_weight", 2.0))
    qty = int(cfg.get("run", {}).get("order_qty", 50))

    for o in product.sources:
        o.matched_keys, o.diff_keys, o.unknown_keys, o.match_score = compare_attributes(product, o, pkeys, pw)
        code_same = bool(product.model_code and o.model_code and norm_code(product.model_code) == norm_code(o.model_code))
        if o.diff_keys:
            o.match_label = SIMILAR
        elif o.sample_checked:
            o.match_label = VERIFIED
        elif code_same and pkeys and all(k in {norm(x) for x in o.matched_keys} for k in pkeys):
            o.match_label = VERIFIED
        else:
            o.match_label = NEED_CHECK
        o.variant_ok, vnote = variant_matches(product, o)
        price, pnote = price_for_qty(o, qty)
        o.unit_price_cny = price if o.variant_ok else None
        o.price_note = "; ".join(x for x in (vnote, pnote if o.variant_ok else "giá này thuộc biến thể khác – không dùng") if x)
        ev = [f"khớp: {', '.join(o.matched_keys) or '—'}"]
        if o.unknown_keys:
            ev.append(f"chưa đối chiếu được: {', '.join(o.unknown_keys)}")
        if o.diff_keys:
            ev.append("khác: " + "; ".join(o.diff_keys))
        if code_same:
            ev.append(f"mã mẫu trùng ({o.model_code})")
        if o.sample_checked:
            ev.append("đã kiểm tra hàng mẫu")
        if o.evidence:
            ev.append(o.evidence)
        o.evidence = " | ".join(ev)

    cond = cnd.from_cfg(cfg)
    for o in product.sources:
        o.cond_status, o.cond_note = cnd.check_offer(o, cond)
    ok = lambda o: o.variant_ok and o.cond_status != cnd.FAIL  # noqa: E731
    ranked = sorted(
        product.sources,
        key=lambda o: (not ok(o), o.cond_status == cnd.UNKNOWN, LABEL_RANK.get(o.match_label, 9), -o.match_score,
                       o.unit_price_cny if o.unit_price_cny is not None else 1e9),
    )
    product.best_source = None
    used_urls: set[str] = set()
    alt = 0
    for o in ranked:
        o.rank = 0
        if product.best_source is None and ok(o):
            product.best_source, o.rank = o, 1
            used_urls.add(o.url)
        elif o.url not in used_urls and alt < 3 and ok(o):
            alt += 1
            o.rank = 1 + alt
            used_urls.add(o.url)


RANK_LABEL = {0: "Không dùng (biến thể khác / không đạt điều kiện / dư)", 1: "Khớp nhất", 2: "Thay thế 1", 3: "Thay thế 2", 4: "Thay thế 3"}
