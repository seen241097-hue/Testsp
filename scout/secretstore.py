"""Mã hóa khóa/token lưu trên máy.

Windows: dùng DPAPI (CryptProtectData) – chỉ chính tài khoản Windows đó trên chính máy đó giải mã được,
nên copy file dữ liệu sang máy khác cũng không đọc được token Facebook.
Hệ điều hành khác: lưu dạng mã base64 (không phải mã hóa thật) và ghi rõ tiền tố "plain:".
"""
from __future__ import annotations

import base64
import sys

PREFIX_DPAPI = "dpapi:"
PREFIX_PLAIN = "plain:"


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = BLOB()
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(blob_in), None, None, None, None, 0x01, ctypes.byref(blob_out))  # UI_FORBIDDEN
    if not ok:
        raise OSError("DPAPI không mã hóa/giải mã được")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def protect(text: str | None) -> str:
    if not text:
        return ""
    raw = text.encode("utf-8")
    if sys.platform.startswith("win"):
        try:
            return PREFIX_DPAPI + base64.b64encode(_dpapi(raw, True)).decode()
        except OSError:
            pass
    return PREFIX_PLAIN + base64.b64encode(raw).decode()


def unprotect(value: str | None) -> str:
    if not value:
        return ""
    if value.startswith(PREFIX_DPAPI):
        return _dpapi(base64.b64decode(value[len(PREFIX_DPAPI):]), False).decode("utf-8")
    if value.startswith(PREFIX_PLAIN):
        return base64.b64decode(value[len(PREFIX_PLAIN):]).decode("utf-8")
    return value
