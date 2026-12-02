"""Tiện ích chung: ID cố định, thời gian, chuẩn hóa văn bản."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
except Exception:  # Windows không có sẵn CSDL múi giờ (thiếu gói tzdata) – VN không đổi giờ theo mùa
    VN_TZ = timezone(timedelta(hours=7), "Asia/Ho_Chi_Minh")


def now_vn() -> datetime:
    return datetime.now(VN_TZ)


def fmt_vn(dt: datetime | None) -> str:
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=VN_TZ)
    return dt.astimezone(VN_TZ).strftime("%Y-%m-%d %H:%M")


def parse_dt(value) -> datetime | None:
    """Chấp nhận ISO (có/không giờ), epoch giây, 'dd/mm/yyyy'. Không có múi giờ → hiểu là giờ VN."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=VN_TZ)
    s = str(value).strip()
    if re.fullmatch(r"\d{9,11}", s):
        return datetime.fromtimestamp(int(s), tz=timezone.utc).astimezone(VN_TZ)
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+(\d{1,2}):(\d{2})(?::\d{2})?)?", s)
    if m:
        d, mo, y, hh, mm = m.groups()
        return datetime(int(y), int(mo), int(d), int(hh or 0), int(mm or 0), tzinfo=VN_TZ)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=VN_TZ)


def short_hash(*parts: str, n: int = 10) -> str:
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:n]


def strip_accents(s: str) -> str:
    s = s.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def norm(s) -> str:
    """Chuẩn hóa để so khớp: chữ thường, bỏ dấu, gọn khoảng trắng."""
    if s is None:
        return ""
    s = strip_accents(str(s)).lower()
    s = re.sub(r"[^\w一-鿿]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_code(s) -> str:
    return re.sub(r"[^a-z0-9]", "", strip_accents(str(s or "")).lower())


def to_float(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("₫", "").replace("¥", "").replace("đ", "").strip()
    if s == "" or s.lower() in {"na", "n/a", "none", "-", "?"}:
        return None
    mult = 1.0
    low = s.lower()
    for suf, m in (("tr", 1e6), ("triệu", 1e6), ("w", 1e4), ("万", 1e4), ("k", 1e3)):
        if low.endswith(suf):
            mult, s = m, s[: -len(suf)].strip()
            break
    # "1.234.567" hoặc "1,234" → bỏ dấu ngăn cách nghìn
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", s):
        s = re.sub(r"[.,]", "", s)
    s = s.replace(",", ".")
    try:
        return float(s) * mult
    except ValueError:
        return None


def to_int(v) -> int | None:
    f = to_float(v)
    return None if f is None else int(round(f))


def to_bool(v) -> bool:
    return str(v).strip().lower() in {"1", "true", "yes", "y", "có", "co", "x", "đã", "da"}


def parse_kv(s: str | None) -> dict[str, str]:
    """'kiểu=kẹp nách; khóa=khóa kéo' → {'kiểu': 'kẹp nách', 'khóa': 'khóa kéo'} (khóa/giá trị đã chuẩn hóa)."""
    """Giữ dấu tiếng Việt để hiển thị; dùng nkv() khi cần so khớp."""
    out: dict[str, str] = {}
    if not s:
        return out
    for part in re.split(r"[;\n|]", str(s)):
        if "=" in part:
            k, v = part.split("=", 1)
            k = re.sub(r"\s+", " ", unicodedata.normalize("NFC", k)).strip().lower()
            v = re.sub(r"\s+", " ", unicodedata.normalize("NFC", v)).strip().lower()
            if k and v:
                out[k] = v
    return out


def nkv(d: dict) -> dict[str, str]:
    """Bản chuẩn hóa (bỏ dấu) của dict đặc điểm để so khớp."""
    return {norm(k): norm(v) for k, v in d.items()}


def quantile(values: list[float], q: str) -> float | None:
    """Phân vị nội suy tuyến tính. q: 'p25' | 'median' | 'p75'."""
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    p = {"p25": 0.25, "median": 0.5, "p75": 0.75}[q]
    pos = (len(vals) - 1) * p
    lo = int(pos)
    hi = min(lo + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)
