"""Bước 3: giá vốn về kho, lãi trước quảng cáo, CPA hòa vốn, lãi sau quảng cáo (3 kịch bản).

Mỗi khoản phí chỉ xuất hiện đúng một lần:
- Theo sản phẩm (giá vốn về kho): tiền hàng, ship nội địa TQ, phí dịch vụ đặt hàng (% tiền hàng),
  cước TQ→VN (theo kg), thuế/phí NK (% tiền hàng).
- Theo đơn bán: phí sàn (% giá bán), phí thanh toán (% giá bán), đóng gói, hỗ trợ ship,
  dự phòng hoàn (tỷ lệ hoàn × chi phí mỗi đơn hoàn), chi phí khác.

CPA hòa vốn = lãi trước quảng cáo của một đơn thành công (tối thiểu 0) – tức số tiền quảng cáo
tối đa cho một đơn để đơn đó hòa vốn với các giả định đang dùng.
"""
from __future__ import annotations

from .config import is_assumption
from .models import Product
from .util import quantile

COST_LABELS = {
    "exchange_rate_vnd_per_cny": "Tỷ giá VND/CNY",
    "cn_domestic_ship_cny_per_unit": "Ship nội địa TQ (CNY/sp, mặc định)",
    "order_service_fee_pct": "Phí dịch vụ đặt hàng (% tiền hàng)",
    "freight_vnd_per_kg": "Cước TQ→VN (VND/kg)",
    "default_weight_kg": "Cân nặng mặc định (kg)",
    "import_tax_pct": "Thuế/phí nhập khẩu (% tiền hàng)",
    "platform_fee_pct": "Phí sàn (% giá bán)",
    "payment_fee_pct": "Phí thanh toán (% giá bán)",
    "packaging_vnd_per_order": "Đóng gói (VND/đơn)",
    "shipping_subsidy_vnd_per_order": "Hỗ trợ vận chuyển (VND/đơn)",
    "return_cost_vnd_per_returned_order": "Chi phí mỗi đơn hoàn (VND)",
    "other_vnd_per_order": "Chi phí khác (VND/đơn)",
    "fallback_markup": "Hệ số giá bán khi thiếu tham chiếu",
}


def landed_cost(price_cny: float, c: dict, cn_ship_cny: float | None, weight_kg: float | None,
                freight_multiplier: float = 1.0) -> dict:
    rate = c["exchange_rate_vnd_per_cny"]
    goods = price_cny * rate
    ship_cn = (cn_ship_cny if cn_ship_cny is not None else c["cn_domestic_ship_cny_per_unit"]) * rate
    service = goods * c["order_service_fee_pct"]
    w = weight_kg if weight_kg is not None else c["default_weight_kg"]
    freight = w * c["freight_vnd_per_kg"] * freight_multiplier
    tax = goods * c["import_tax_pct"]
    total = goods + ship_cn + service + freight + tax
    return {"goods": goods, "ship_cn": ship_cn, "service": service, "freight": freight, "tax": tax, "total": total}


def per_order(price_vnd: float, landed: float, c: dict, return_rate: float) -> dict:
    platform = price_vnd * c["platform_fee_pct"]
    payment = price_vnd * c["payment_fee_pct"]
    reserve = return_rate * c["return_cost_vnd_per_returned_order"]
    fixed = c["packaging_vnd_per_order"] + c["shipping_subsidy_vnd_per_order"] + c["other_vnd_per_order"]
    profit = price_vnd - landed - platform - payment - reserve - fixed
    return {"platform": platform, "payment": payment, "return_reserve": reserve, "fixed": fixed,
            "profit_before_ads": profit, "breakeven_cpa": max(profit, 0.0)}


def market_prices(product: Product) -> tuple[list[float], str]:
    same = [l.price_vnd for l in product.listings if l.match_type == "Cùng mẫu" and l.price_vnd]
    if same:
        return same, "giá listing cùng mẫu"
    sim = [l.price_vnd for l in product.listings if l.price_vnd]
    if sim:
        return sim, "giá listing tương tự (chưa có listing cùng mẫu)"
    return [], ""


def compute(product: Product, cfg: dict) -> None:
    c = cfg["costs"]
    s = product.best_source
    eco: dict = {"assumptions": [], "scenarios": {}, "missing": []}
    assumed = [COST_LABELS.get(k, k) for k in c if k != "verified_cost_keys" and is_assumption(cfg, k)]
    eco["assumptions"] = assumed
    if s is None or s.unit_price_cny is None:
        eco["missing"].append("giá nhập 1688 đúng biến thể")
        product.economics = eco
        return
    if s.cn_ship_cny is None:
        eco["missing_soft"] = ["ship nội địa TQ (dùng mặc định)"]
    if s.weight_kg is None:
        eco.setdefault("missing_soft", []).append("cân nặng (dùng mặc định)")

    prices, basis = market_prices(product)
    base_landed = landed_cost(s.unit_price_cny, c, s.cn_ship_cny, s.weight_kg)["total"]
    eco["landed_cost"] = base_landed
    eco["price_basis"] = basis or f"GIẢ ĐỊNH: giá vốn × {c['fallback_markup']} (chưa có listing VN)"

    for key, sc in cfg.get("scenarios", {}).items():
        lc = landed_cost(s.unit_price_cny, c, s.cn_ship_cny, s.weight_kg, sc.get("freight_multiplier", 1.0))
        price = quantile(prices, sc.get("price_basis", "median")) if prices else base_landed * c["fallback_markup"]
        po = per_order(price, lc["total"], c, sc.get("return_rate", 0.1))
        assumed_cpa = price * sc.get("assumed_cpa_pct_of_price", 0.2)
        eco["scenarios"][key] = {
            "label": sc.get("label", key),
            "price": price,
            "landed": lc["total"],
            "profit_before_ads": po["profit_before_ads"],
            "breakeven_cpa": po["breakeven_cpa"],
            "assumed_cpa": assumed_cpa,
            "profit_after_ads": po["profit_before_ads"] - assumed_cpa,
            "margin_before_ads": po["profit_before_ads"] / price if price else None,
        }
    product.economics = eco
    base = eco["scenarios"].get("co_so") or next(iter(eco["scenarios"].values()), None)
    product.expected_price = base["price"] if base else None
