"""Đồng bộ bản AI đã học giữa các máy qua Google Sheet chung của nhóm.

- Chủ app bấm "Chia sẻ cho cả nhóm" mới đẩy lên; máy khác tự lấy về khi mở Chat Pancake (10 phút xem 1 lần).
- 2 tab ẩn: _CACH_CHAT (nội dung nén, chia khúc) ghi TRƯỚC, _CACH_CHAT_TT (dấu vân tay, ai, lúc nào) ghi SAU →
  máy khác đọc trúng lúc đang ghi thì vân tay lệch, giữ bản cũ và lát sau thử lại.
- Không gửi khoá nào lên Sheet. Nội dung từ Sheet luôn kiểm tra lại dạng dữ liệu trước khi dùng.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
import time
import zlib

from . import pancake as pk, pancake_learn as pl
from .util import fmt_vn, now_vn

DATA_TAB, META_TAB = "_CACH_CHAT", "_CACH_CHAT_TT"
CHECK_S = 600
CELL = 45000                 # Google Sheet cho tối đa 50.000 ký tự/ô
MAX_SEND = 1_800_000         # ký tự sau khi nén; nhiều hơn thì bớt đều kho câu trả lời
MAX_RAW = 60_000_000
LOCK = threading.RLock()
STATE = {"checked": 0.0, "busy": False, "error": "", "remote": None}


def _backend():
    from .sheets.backends import GoogleSheetsBackend
    if not os.environ.get("GOOGLE_SHEET_ID"):
        raise pk.PancakeError("Máy này chưa nối Google Sheet chung – vào Cài đặt → Nhập cấu hình")
    try:
        return GoogleSheetsBackend()
    except Exception as e:  # noqa: BLE001
        raise pk.PancakeError(f"Không mở được Google Sheet chung ({type(e).__name__})") from None


def is_owner() -> bool:
    from . import auth
    a = auth.auth()
    return not a.enabled() or (a.user or {}).get("role") == "owner"


def _tab(name: str, *cols: str):
    from .sheets.schema import Col, Tab
    return Tab(name, "Cách chat", tuple(Col(c) for c in cols))


def _pack(d: dict) -> tuple[str, int]:
    pairs = d["pairs"]
    while True:
        raw = json.dumps({"book": d["book"], "pairs": pairs, "at": d["at"], "convs": d["convs"]}, ensure_ascii=False).encode()
        text = base64.b64encode(zlib.compress(raw, 9)).decode()
        if len(text) <= MAX_SEND or len(pairs) < 100:
            return text, len(pairs)
        n = max(50, int(len(pairs) * MAX_SEND / len(text) * .95))
        pairs = [pairs[i * len(pairs) // n] for i in range(n)]


def _unpack(text: str) -> dict:
    z = zlib.decompressobj()
    d = json.loads(z.decompress(base64.b64decode(text), MAX_RAW).decode("utf-8"))
    pairs = [{k: str(p.get(k) or "")[:1000] for k in ("q", "a", "quick", "pid")} for p in d["pairs"][:pl.MAX_PAIRS] if isinstance(p, dict)]
    return {"book": str(d["book"])[:pl.BOOK_MAX], "pairs": pairs, "at": str(d["at"])[:40], "convs": int(d["convs"])}


def push(by: str = "", backend=None) -> dict:
    """Đẩy bản học trên máy này cho cả nhóm (thay bản chung cũ)."""
    if not is_owner():
        raise pk.PancakeError("Chỉ tài khoản chủ mới chia sẻ được bản học cho cả nhóm")
    if pl.STATE["running"]:
        raise pk.PancakeError("Đang học, chờ xong rồi chia sẻ")
    d = pl.load()
    if not d["book"]:
        raise pk.PancakeError("Máy này chưa có bản cách chat để chia sẻ")
    text, n = _pack(d)
    sha = hashlib.sha256(text.encode()).hexdigest()
    meta = {"sha": sha, "at": fmt_vn(now_vn()), "by": by, "convs": d["convs"], "pairs": n}
    b = backend or _backend()
    try:                                                         # "x" đứng đầu để Sheet không hiểu nhầm khúc cuối là số/công thức
        b.write(_tab(DATA_TAB, "khuc", "noi_dung"), ["khuc", "noi_dung"], [[i, "x" + text[o:o + CELL]] for i, o in enumerate(range(0, len(text), CELL))])
        b.write(_tab(META_TAB, "thong_tin"), ["thong_tin"], [[json.dumps(meta, ensure_ascii=False)]])
    except Exception as e:  # noqa: BLE001
        raise pk.PancakeError(f"Chưa đưa được lên Google Sheet ({type(e).__name__}). Kiểm tra mạng rồi bấm lại") from None
    try:
        b.finalize()                                             # ẩn 2 tab cho gọn
    except Exception:  # noqa: BLE001 – chỉ là trình bày
        pass
    pl._save({**pl.load(), "shared": meta, "edited": False})
    with LOCK:
        STATE.update(remote=meta, error="", checked=time.time())
    return pl.public()


def _read_meta(b) -> dict | None:
    _, rows = b.read(META_TAB)
    if not rows or not rows[0]:
        return None
    m = json.loads(str(rows[0][0]))
    return {"sha": str(m["sha"]), "at": str(m["at"])[:40], "by": str(m.get("by") or "")[:80], "convs": int(m["convs"]), "pairs": int(m["pairs"])}


def pull(force: bool = False, backend=None) -> bool:
    """Lấy bản chung nếu có bản mới. True = đã thay bản trên máy này (bản cũ để dành ở pancake_cach_chat_cu.json)."""
    b = backend or _backend()
    m = _read_meta(b)
    with LOCK:
        STATE["remote"] = m
    d = pl.load()
    if not m or pl.STATE["running"] or ((d.get("shared") or {}).get("sha") == m["sha"] and not (force and d.get("edited"))):
        return False
    own = bool(d["book"]) and (not d.get("shared") or d.get("edited"))
    if own and not force and is_owner():                         # máy chủ vừa học/sửa bản mới, chưa chia sẻ → không đè
        return False
    _, rows = b.read(DATA_TAB)
    text = "".join(str(r[1])[1:] for r in sorted((r for r in rows if len(r) > 1), key=lambda r: int(r[0])))
    if hashlib.sha256(text.encode()).hexdigest() != m["sha"]:
        raise pk.PancakeError("Bản chung đang được cập nhật, lát nữa app tự lấy lại")
    new = _unpack(text)
    with pl.LOCK:
        if pl.STATE["running"]:
            return False
        if own:
            f = pl._file()
            f.with_name("pancake_cach_chat_cu.json").write_bytes(f.read_bytes())
        pl._save({"names": d["names"], "tests": [], **new, "shared": m, "edited": False})
    return True


def check(force: bool = False, wait: bool = False):
    """Xem bản chung ở luồng nền; lỗi thì ghi lại, không làm phiền việc chat."""
    with LOCK:
        if STATE["busy"] or (not force and time.time() - STATE["checked"] < CHECK_S):
            return
        if not os.environ.get("GOOGLE_SHEET_ID"):
            return
        STATE.update(busy=True, checked=time.time())

    def run():
        err = ""
        try:
            pull(force)
        except pk.PancakeError as e:
            err = str(e)
        except Exception as e:  # noqa: BLE001
            err = f"Chưa xem được bản chung ({type(e).__name__})"
        finally:
            with LOCK:
                STATE.update(busy=False, error=err)
    if wait:
        return run()
    threading.Thread(target=run, daemon=True, name="pancake-share").start()


def public(d: dict) -> dict:
    with LOCK:
        st = {"error": STATE["error"], "remote": STATE["remote"]}
    mine = (d.get("shared") or {}).get("sha")
    return {**st, "owner": is_owner(), "sheet": bool(os.environ.get("GOOGLE_SHEET_ID")), "using": d.get("shared") if mine and not d.get("edited") else None,
            "behind": bool(st["remote"]) and (st["remote"]["sha"] != mine or bool(d.get("edited")))}
