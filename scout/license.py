"""Mã kích hoạt cho bản bán cho khách (không cần máy chủ).

* Mỗi máy có một "mã máy" (băm từ mã Windows + ổ đĩa). Người bán tạo mã cho đúng máy đó, số ngày dùng nằm trong mã.
* Mã được ký Ed25519: app chỉ chứa khoá KIỂM TRA (PUBLIC_KEYS, không bí mật). Khoá KÝ chỉ nằm trên máy người bán
  (issuer.py) – không bao giờ đưa khoá ký vào mã nguồn.
* Bản nội bộ (edition.CUSTOMER = False) không cần mã.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import struct
import sys
import threading
import time
import uuid
from datetime import date, timedelta

from . import edition, secretstore
from .paths import data_dir
from .util import now_vn

# Khoá kiểm tra của người bán (hex 64 ký tự, lấy ở mục "Bán app cho khách"). Trống = chưa đóng gói bản khách được.
PUBLIC_KEYS: tuple[str, ...] = ("64fe71cb3ccdddd6f7b9fb38baa1c39ca8eb60f8527c092495e61e945d11d8a5",)

PREFIX = "MKT"
VERSION = 1
HEAD = struct.Struct(">B5sHH4s")          # phiên bản, mã máy, ngày cấp, ngày hết hạn (tính từ EPOCH), số mã
EPOCH = date(2025, 1, 1)
MAX_NAME = 60                             # byte
FILE = "kich_hoat.json"
_lock = threading.RLock()
_cache: dict = {"at": 0.0, "st": None}


class LicenseError(ValueError):
    pass


def _b32(b: bytes) -> str:
    return base64.b32encode(b).decode().rstrip("=")


def _unb32(s: str) -> bytes:
    return base64.b32decode(s + "=" * (-len(s) % 8))


def today() -> date:
    return now_vn().date()


# ---------------------------------------------------------------- mã máy
def _machine_seed() -> str:
    if sys.platform.startswith("win"):
        import ctypes
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            guid = str(winreg.QueryValueEx(k, "MachineGuid")[0])
        serial = ctypes.c_uint32(0)
        root = (os.environ.get("SystemDrive") or "C:") + "\\"
        ctypes.windll.kernel32.GetVolumeInformationW(root, None, 0, ctypes.byref(serial), None, None, None, 0)
        return f"{guid.lower()}|{serial.value}"
    try:
        with open("/etc/machine-id", encoding="ascii") as f:
            return f.read().strip() or str(uuid.getnode())
    except OSError:
        return str(uuid.getnode())


def machine_bytes() -> bytes:
    try:
        seed = _machine_seed()
    except OSError:                       # không đọc được mã Windows → dùng địa chỉ card mạng
        seed = str(uuid.getnode())
    return hashlib.sha256(("mkt-tallc|" + seed).encode()).digest()[:5]


def machine_code(raw: bytes | None = None) -> str:
    """8 ký tự mã máy + 2 ký tự kiểm tra gõ sai, vd ABCD-EFGH-JK."""
    raw = raw or machine_bytes()
    s = _b32(raw) + _b32(hashlib.sha256(b"chk" + raw).digest())[:2]
    return f"{s[:4]}-{s[4:8]}-{s[8:]}"


def parse_machine(code: str) -> bytes:
    s = re.sub(r"[^A-Z2-7]", "", str(code or "").upper())
    if len(s) != 10:
        raise LicenseError("Mã máy phải có 10 ký tự, dạng ABCD-EFGH-JK")
    raw = _unb32(s[:8])
    if machine_code(raw).replace("-", "") != s:
        raise LicenseError("Mã máy bị gõ sai – nhờ khách bấm nút Chép rồi gửi lại")
    return raw


# ---------------------------------------------------------------- mã kích hoạt
def encode(machine: bytes, issued: date, expires: date, serial: bytes, name: str, sign) -> str:
    nm = (name or "").strip().encode("utf-8")[:MAX_NAME].decode("utf-8", "ignore").encode("utf-8")
    body = HEAD.pack(VERSION, machine, (issued - EPOCH).days, (expires - EPOCH).days, serial) + nm
    return f"{PREFIX}{VERSION}-{_b32(body + sign(body))}"


def decode(code: str, keys: tuple[str, ...] | None = None) -> dict:
    """Kiểm tra chữ ký rồi đọc nội dung mã (chưa xét mã máy và hạn dùng)."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    bad = LicenseError("Mã kích hoạt không đúng hoặc chép thiếu – chép lại cả đoạn người bán gửi")
    m = re.search(rf"{PREFIX}{VERSION}-([A-Z2-7]+)", re.sub(r"\s+", "", str(code or "")).upper())
    if not m:
        raise bad
    try:
        raw = _unb32(m.group(1))
    except ValueError:
        raise bad from None
    if len(raw) < HEAD.size + 64:
        raise bad
    body, sig = raw[:-64], raw[-64:]
    for k in PUBLIC_KEYS if keys is None else keys:
        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(k)).verify(sig, body)
            break
        except InvalidSignature:
            continue
    else:
        raise bad
    ver, mach, iss, exp, serial = HEAD.unpack(body[:HEAD.size])
    if ver != VERSION:
        raise LicenseError("Mã này dành cho bản app khác – cập nhật app rồi thử lại")
    return {"machine": mach, "issued": EPOCH + timedelta(days=iss), "expires": EPOCH + timedelta(days=exp),
            "serial": serial.hex(), "name": body[HEAD.size:].decode("utf-8", "replace")}


# ---------------------------------------------------------------- trạng thái trên máy khách
def _load() -> dict:
    try:
        d = json.loads(secretstore.unprotect((data_dir() / FILE).read_text(encoding="ascii")))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    (data_dir() / FILE).write_text(secretstore.protect(json.dumps(d)), encoding="ascii")


def _day(s) -> date | None:
    try:
        return date.fromisoformat(str(s))
    except ValueError:
        return None


def _evaluate() -> dict:
    out = {"customer": True, "active": False, "machine": machine_code(), "name": "", "expires": "", "days_left": 0, "reason": "none"}
    d = _load()
    if not d.get("code"):
        return out
    try:
        c = decode(d["code"])
    except LicenseError:
        return {**out, "reason": "bad"}
    if c["machine"] != machine_bytes():
        return {**out, "reason": "machine"}
    # vặn lùi đồng hồ không kéo dài được hạn: lấy ngày muộn nhất app từng thấy
    seen = max(filter(None, (today(), c["issued"], _day(d.get("seen")))))
    if d.get("seen") != seen.isoformat():
        try:
            _save({**d, "seen": seen.isoformat()})
        except OSError:
            pass
    left = (c["expires"] - seen).days
    return {**out, "active": left > 0, "name": c["name"], "expires": c["expires"].strftime("%d/%m/%Y"),
            "days_left": max(0, left), "reason": "" if left > 0 else "expired"}


def state(fresh: bool = False) -> dict:
    if not edition.CUSTOMER:
        return {"customer": False, "active": True}
    with _lock:
        if fresh or _cache["st"] is None or time.monotonic() - _cache["at"] > 60:
            _cache.update(st=_evaluate(), at=time.monotonic())
        return dict(_cache["st"])


def active() -> bool:
    """Bản nội bộ: luôn đúng. Bản khách: có mã còn hạn cho đúng máy này."""
    return not edition.CUSTOMER or bool(state()["active"])


def activate(code: str) -> dict:
    with _lock:
        c = decode(code)
        if c["machine"] != machine_bytes():
            raise LicenseError(f"Mã này dành cho máy khác. Mã máy này là {machine_code()} – gửi lại cho người bán")
        if (c["expires"] - max(today(), c["issued"])).days <= 0:
            raise LicenseError(f"Mã này đã hết hạn từ {c['expires']:%d/%m/%Y} – liên hệ người bán để gia hạn")
        old = _load()
        try:
            cur = decode(old["code"]) if old.get("code") else None
        except LicenseError:
            cur = None
        same = bool(cur and cur["serial"] == c["serial"])
        if cur and not same and state(True)["active"] and cur["expires"] > c["expires"]:
            raise LicenseError("Mã này hết hạn sớm hơn mã đang dùng – không cần nhập")
        # mã mới → tính lại từ hôm nay (đồng hồ từng bị chỉnh nhầm sang tương lai cũng dùng lại được)
        _save({"code": code.strip(), "seen": old.get("seen") if same else today().isoformat()})
        st = state(True)
        if not st["active"]:
            raise LicenseError("Mã này đã hết hạn trên máy này – liên hệ người bán để gia hạn")
        return st
