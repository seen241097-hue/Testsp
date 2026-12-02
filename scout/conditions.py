"""Điều kiện sản phẩm do người dùng đặt: chiều ngang túi, giá nhập 1688, số ngăn.

Mỗi điều kiện có "từ" và "đến" (để trống = không giới hạn). Kết quả kiểm tra:
- "Đạt": mọi điều kiện đã đặt đều kiểm tra được và nằm trong khoảng;
- "Không đạt": ít nhất một điều kiện có số liệu rõ ràng nằm ngoài khoảng;
- "Chưa rõ": không có điều kiện nào sai, nhưng còn điều kiện chưa có số liệu để kiểm tra.

Quy ước: kích thước túi ghi dạng "ngang x cao x rộng" (vd 25x14x7cm) → chiều ngang là số đầu tiên.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .util import norm, to_float

PASS, FAIL, UNKNOWN, NONE = "Đạt", "Không đạt", "Chưa rõ", ""

_NUM = r"(\d+(?:[.,]\d+)?)"
_DIMS = re.compile(_NUM + r"\s*(?:cm)?\s*[x×*✕]\s*" + _NUM, re.I)
_WIDTH_WORDS = re.compile(r"(?:ngang|chieu ngang|chieu dai|长|width|length)\s*[:：=]?\s*" + _NUM + r"\s*(?:cm|厘米)?", re.I)
_SINGLE_CM = re.compile(_NUM + r"\s*(?:cm|厘米)", re.I)
_COMP_ZH = re.compile(r"(\d+)\s*(?:个)?\s*(?:隔层|夹层|层|仓|格)")
_COMP_VI = re.compile(r"(\d+)\s*ngan")


def _f(v):
    f = to_float(v)
    return None if f is None or f <= 0 else f


@dataclass
class Conditions:
    width_min: float | None = None
    width_max: float | None = None
    price_min_cny: float | None = None
    price_max_cny: float | None = None
    comp_min: int | None = None
    comp_max: int | None = None
    price_unit: str = "CNY"
    price_min_raw: float | None = None
    price_max_raw: float | None = None

    @property
    def active(self) -> bool:
        return any(v is not None for v in (self.width_min, self.width_max, self.price_min_cny,
                                           self.price_max_cny, self.comp_min, self.comp_max))

    def describe(self) -> str:
        def rng(a, b, unit):
            if a is None and b is None:
                return ""
            if a is not None and b is not None:
                return f"{a:g}–{b:g}{unit}"
            return f"≥ {a:g}{unit}" if a is not None else f"≤ {b:g}{unit}"
        parts = []
        w = rng(self.width_min, self.width_max, " cm")
        if w:
            parts.append(f"chiều ngang {w}")
        unit = " ¥" if self.price_unit == "CNY" else " ₫"
        p = rng(self.price_min_raw, self.price_max_raw, unit)
        if p:
            parts.append(f"giá nhập {p}")
        c = rng(self.comp_min, self.comp_max, " ngăn")
        if c:
            parts.append(c)
        return "; ".join(parts)


def from_cfg(cfg: dict) -> Conditions:
    c = cfg.get("conditions", {}) or {}
    rate = float(cfg.get("costs", {}).get("exchange_rate_vnd_per_cny", 3700)) or 3700
    unit = str(c.get("price_unit", "CNY")).upper()
    pmin, pmax = _f(c.get("price_min")), _f(c.get("price_max"))
    conv = (lambda x: x / rate) if unit == "VND" else (lambda x: x)
    cmin, cmax = _f(c.get("compartments_min")), _f(c.get("compartments_max"))
    return Conditions(
        width_min=_f(c.get("width_min_cm")), width_max=_f(c.get("width_max_cm")),
        price_min_cny=conv(pmin) if pmin else None, price_max_cny=conv(pmax) if pmax else None,
        comp_min=int(cmin) if cmin else None, comp_max=int(cmax) if cmax else None,
        price_unit="VND" if unit == "VND" else "CNY", price_min_raw=pmin, price_max_raw=pmax,
    )


def _get(attrs: dict, *keys):
    n = {norm(k): v for k, v in (attrs or {}).items()}
    for k in keys:
        if norm(k) in n and n[norm(k)] not in (None, ""):
            return n[norm(k)]
    return None


def parse_width(attrs: dict, text: str = "") -> float | None:
    """Chiều ngang túi (cm) từ đặc điểm hoặc tiêu đề."""
    v = _get(attrs, "chiều ngang", "chieu ngang cm", "chiều ngang (cm)")
    if v is not None and _f(v):
        return _f(v)
    for src in (_get(attrs, "kích thước", "size túi") or "", text or ""):
        src = str(src)
        m = _DIMS.search(src)
        if m:
            return _f(m.group(1))
        m = _WIDTH_WORDS.search(norm(src) + " " + src)
        if m:
            return _f(m.group(1))
        if src and src is not text:
            m = _SINGLE_CM.search(src)
            if m:
                return _f(m.group(1))
    return None


def parse_compartments(attrs: dict, text: str = "") -> int | None:
    """Số ngăn. '1 ngăn chính + 1 ngăn khóa kéo trong' → 2; '3 ngăn trong + 1 ngăn ngoài' → 4."""
    v = _get(attrs, "số ngăn", "so ngan")
    if v is not None and _f(v):
        return int(_f(v))
    ngan = _get(attrs, "ngăn")
    if ngan:
        nums = [int(x) for x in _COMP_VI.findall(norm(ngan))]
        if nums:
            return sum(nums)
    m = _COMP_ZH.findall(text or "")
    if m:
        return max(int(x) for x in m)
    return None


def _check(value, lo, hi, label, unit):
    if lo is None and hi is None:
        return None, None
    if value is None:
        return UNKNOWN, f"chưa rõ {label}"
    if lo is not None and value < lo - 1e-9:
        return FAIL, f"{label} {value:g}{unit} < {lo:g}{unit}"
    if hi is not None and value > hi + 1e-9:
        return FAIL, f"{label} {value:g}{unit} > {hi:g}{unit}"
    return PASS, f"{label} {value:g}{unit} ✓"


def evaluate(cond: Conditions, width=None, comps=None, price_cny=None, check_price: bool = True):
    """Trả về (trạng thái, ghi chú)."""
    if not cond.active:
        return NONE, ""
    results = [
        _check(width, cond.width_min, cond.width_max, "ngang", " cm"),
        _check(comps, cond.comp_min, cond.comp_max, "số ngăn", ""),
    ]
    if check_price:
        results.append(_check(price_cny, cond.price_min_cny, cond.price_max_cny, "giá", " ¥"))
    results = [r for r in results if r[0]]
    if not results:
        return NONE, ""
    states = [r[0] for r in results]
    status = FAIL if FAIL in states else (UNKNOWN if UNKNOWN in states else PASS)
    return status, "; ".join(r[1] for r in results)


def check_offer(offer, cond: Conditions):
    w = parse_width(offer.attributes, offer.title)
    c = parse_compartments(offer.attributes, offer.title)
    return evaluate(cond, w, c, offer.unit_price_cny)


def check_product(product, cond: Conditions):
    """Kiểm tra sản phẩm trong video (chỉ kích thước, số ngăn – giá nhập kiểm ở nguồn 1688)."""
    w = parse_width(product.features, "")
    c = parse_compartments(product.features, "")
    return evaluate(cond, w, c, None, check_price=False)
