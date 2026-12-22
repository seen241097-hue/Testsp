"""Tạo mã kích hoạt cho khách – chỉ dùng trên máy người bán (bản nội bộ, tài khoản chủ).

Khoá ký nằm ở khoa_ky.json (mã hoá DPAPI). Mất khoá này thì không gia hạn được cho khách cũ → có sao lưu bằng mật khẩu.
"""
from __future__ import annotations

import json
import secrets
import threading
from datetime import timedelta

from . import license as lic
from . import secretstore
from .paths import data_dir
from .util import fmt_vn, now_vn

KEY_FILE = "khoa_ky.json"
LIST_FILE = "ma_khach.json"
MAX_DAYS = 3660
_lock = threading.RLock()


def _read(name: str, default):
    p = data_dir() / name
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))        # file hỏng → báo lỗi, không ghi đè


def _write(name: str, d) -> None:
    p = data_dir() / name
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def _pub_hex(priv) -> str:
    from cryptography.hazmat.primitives import serialization as s
    return priv.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw).hex()


def _priv():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    d = _read(KEY_FILE, {})
    if not d.get("priv"):
        raise lic.LicenseError("Chưa có khoá ký – bấm Tạo khoá ký trước")
    try:
        return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(secretstore.unprotect(d["priv"])))
    except (OSError, ValueError):
        raise lic.LicenseError("Không mở được khoá ký trên máy này – dùng Khôi phục từ bản sao lưu") from None


def _store(priv) -> str:
    from cryptography.hazmat.primitives import serialization as s
    raw = priv.private_bytes(s.Encoding.Raw, s.PrivateFormat.Raw, s.NoEncryption()).hex()
    pub = _pub_hex(priv)
    _write(KEY_FILE, {"pub": pub, "priv": secretstore.protect(raw), "created": fmt_vn(now_vn()), "backup": ""})
    return pub


def create_key() -> str:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    with _lock:
        if _read(KEY_FILE, {}).get("priv"):
            raise lic.LicenseError("Máy này đã có khoá ký rồi")
        return _store(Ed25519PrivateKey.generate())


def backup(password: str) -> str:
    from cryptography.hazmat.primitives import serialization as s
    if len(password or "") < 8:
        raise lic.LicenseError("Mật khẩu sao lưu cần ít nhất 8 ký tự")
    with _lock:
        pem = _priv().private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.BestAvailableEncryption(password.encode("utf-8"))).decode()
        _write(KEY_FILE, {**_read(KEY_FILE, {}), "backup": fmt_vn(now_vn())})
        return pem


def restore(pem: str, password: str) -> str:
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    try:
        priv = s.load_pem_private_key((pem or "").encode("utf-8"), (password or "").encode("utf-8"))
    except (ValueError, TypeError):
        raise lic.LicenseError("Sai mật khẩu hoặc file sao lưu không đúng") from None
    if not isinstance(priv, Ed25519PrivateKey):
        raise lic.LicenseError("File này không phải bản sao lưu khoá ký")
    with _lock:
        cur = _read(KEY_FILE, {})
        if cur.get("pub") and cur["pub"] != _pub_hex(priv):
            raise lic.LicenseError("Máy này đang có khoá ký khác – không ghi đè để tránh mất khoá")
        return _store(priv)


def _rows() -> list[dict]:
    return list(_read(LIST_FILE, []))


def public() -> dict:
    with _lock:
        k = _read(KEY_FILE, {})
        t = lic.today()
        rows, seen = [], set()
        for r in reversed(_rows()):
            left = (lic._day(r["expires"]) - t).days
            rows.append({**r, "days_left": left, "latest": r["machine"] not in seen})
            seen.add(r["machine"])
        return {"pub": k.get("pub", ""), "backup": k.get("backup", ""), "embedded": k.get("pub", "") in lic.PUBLIC_KEYS, "rows": rows}


def issue(machine: str, name: str, days, note: str = "") -> dict:
    """Khách còn hạn → cộng tiếp vào hạn cũ, không mất ngày."""
    raw = lic.parse_machine(machine)
    try:
        days = int(days)
    except (TypeError, ValueError):
        raise lic.LicenseError("Số ngày không đúng") from None
    if not 1 <= days <= MAX_DAYS:
        raise lic.LicenseError(f"Số ngày từ 1 đến {MAX_DAYS}")
    name = " ".join(str(name or "").split())
    if not name:
        raise lic.LicenseError("Nhập tên khách")
    with _lock:
        priv, rows, t = _priv(), _rows(), lic.today()
        mc = lic.machine_code(raw)
        start = max([t] + [lic._day(r["expires"]) for r in rows if r["machine"] == mc])
        exp, serial = start + timedelta(days=days), secrets.token_bytes(4)
        code = lic.encode(raw, t, exp, serial, name, priv.sign)
        lic.decode(code, (_pub_hex(priv),))                  # tự kiểm tra trước khi đưa cho khách
        row = {"id": serial.hex(), "time": fmt_vn(now_vn()), "machine": mc, "name": name[:60], "days": days,
               "expires": exp.isoformat(), "note": str(note or "").strip()[:200], "code": code}
        _write(LIST_FILE, rows + [row])
        return {**row, "days_left": (exp - t).days, "extended": start > t}
