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

# Nhóm chất liệu: từ tiếng Việt (đã bỏ dấu) và từ tiếng Trung hay gặp trên tiêu đề 1688
MATERIALS = {
    "canvas": (["canvas", "vai canvas", "vai bo"], ["帆布"]),
    "da pu": (["da pu", "pu", "da tong hop", "simili", "gia da"], ["PU", "pu皮", "人造革", "仿皮"]),
    "da that": (["da that", "da bo", "da cuu"], ["真皮", "牛皮", "头层", "羊皮"]),
    "nylon": (["nylon", "vai du", "du"], ["尼龙"]),
    "oxford": (["oxford", "vai oxford"], ["牛津布"]),
    "polyester": (["polyester", "poly"], ["涤纶"]),
    "cotton": (["cotton", "vai bong", "vai cotton"], ["棉", "纯棉"]),
    "jean": (["jean", "denim", "vai bo jean"], ["牛仔"]),
    "long nhung": (["long", "nhung", "long xu", "long cuu"], ["毛绒", "绒", "羊羔毛"]),
    "coi": (["coi", "dan", "co", "may tre"], ["草编", "编织", "藤编"]),
    "nhua": (["nhua", "pvc", "silicon", "thach"], ["PVC", "塑料", "果冻", "硅胶"]),
    "vai": (["vai"], ["布", "帆布", "牛津布", "尼龙", "涤纶", "棉", "牛仔"]),
    "da": (["da"], ["皮", "PU", "真皮", "牛皮"]),
}


def _material_group(term: str):
    t = norm(term)
    for key, (vi, zh) in MATERIALS.items():
        if t == key or t in vi:
            return key, vi, zh
    return t, [t], []


def material_terms(materials) -> list[tuple]:
    if isinstance(materials, str):
        materials = [x for x in re.split(r"[,;/\n]", materials)]
    return [_material_group(m) for m in (materials or []) if str(m).strip()]


def check_material(terms, vi_text: str = "", zh_text: str = ""):
    """(trạng thái, ghi chú). vi_text: chất liệu bằng tiếng Việt; zh_text: tiêu đề tiếng Trung."""
    if not terms:
        return None, None
    want = ", ".join(k for k, _, _ in terms)
    v = norm(vi_text)
    if v:
        for key, vi, _ in terms:
            if any(re.search(rf"\b{re.escape(x)}\b", v) for x in vi):
                return PASS, f"chất liệu {vi_text} ✓"
        return FAIL, f"chất liệu '{vi_text}' ∉ {want}"
    if zh_text:
        low = zh_text.lower()
        for key, _, zh in terms:
            if any(z.lower() in low for z in zh):
                return PASS, f"chất liệu ({key}) ✓"
        known = [k for k, (_, zh) in MATERIALS.items() if k not in ("vai", "da") and any(z.lower() in low for z in zh)]
        if known:
            return FAIL, f"chất liệu {', '.join(known)} ∉ {want}"
    return UNKNOWN, "chưa rõ chất liệu"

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
    materials: list = None

    @property
    def active(self) -> bool:
        return bool(self.materials) or any(v is not None for v in (self.width_min, self.width_max, self.price_min_cny,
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
        if self.materials:
            parts.append("chất liệu: " + ", ".join(k for k, _, _ in self.materials))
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
        materials=material_terms(c.get("materials")),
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


def evaluate(cond: Conditions, width=None, comps=None, price_cny=None, check_price: bool = True,
             material_vi: str = "", material_zh: str = ""):
    """Trả về (trạng thái, ghi chú)."""
    if not cond.active:
        return NONE, ""
    results = [
        _check(width, cond.width_min, cond.width_max, "ngang", " cm"),
        _check(comps, cond.comp_min, cond.comp_max, "số ngăn", ""),
        check_material(cond.materials, material_vi, material_zh),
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
    return evaluate(cond, w, c, offer.unit_price_cny,
                    material_vi=str(_get(offer.attributes, "chất liệu") or ""), material_zh=offer.title or "")


def check_product(product, cond: Conditions):
    """Kiểm tra sản phẩm trong video (chỉ kích thước, số ngăn – giá nhập kiểm ở nguồn 1688)."""
    w = parse_width(product.features, "")
    c = parse_compartments(product.features, "")
    return evaluate(cond, w, c, None, check_price=False,
                    material_vi=str(_get(product.features, "chất liệu") or ""))
