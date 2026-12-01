"""Khóa ghi đơn giản trên bảng tính chung (tab ẩn "_KHOA").

Khi nhiều nhân viên bấm "Chạy phân tích" gần như cùng lúc, mỗi người đọc → gộp → ghi lại cả tab.
Khóa này bắt người đến sau chờ người trước ghi xong (thường vài giây đến 1 phút) để không ai
ghi đè mất dòng của người kia. Khóa quá hạn (máy tắt giữa chừng) tự hết hiệu lực.
"""
from __future__ import annotations

import time

from .schema import Col, Tab

LOCK_TAB = Tab("_KHOA", "Khóa", (Col("Khóa"), Col("Người"), Col("Lần chạy"), Col("Thời điểm (epoch)", "num")))
HEADERS = [c.name for c in LOCK_TAB.cols]


def _current(backend):
    h, rows = backend.read(LOCK_TAB.name)
    if not h or not rows:
        return None
    d = dict(zip(h, rows[0]))
    if not d.get("Lần chạy"):
        return None
    try:
        d["ts"] = float(d.get("Thời điểm (epoch)") or 0)
    except (TypeError, ValueError):
        d["ts"] = 0.0
    return d


def acquire(backend, user: str, run_id: str, on_wait=None, wait_max: float = 240, stale: float = 600,
            poll: float = 8, sleep=time.sleep, clock=time.time) -> str:
    """Trả về '' nếu lấy được khóa bình thường, hoặc thông báo nếu phải bỏ qua khóa."""
    start = clock()
    note = ""
    while True:
        cur = _current(backend)
        if not cur or cur["Lần chạy"] == run_id or clock() - cur["ts"] > stale:
            break
        if clock() - start > wait_max:
            note = f"Đã chờ {int(wait_max)} giây nhưng {cur.get('Người') or 'người khác'} vẫn đang ghi – ghi tiếp"
            break
        if on_wait:
            on_wait(f"Đang chờ {cur.get('Người') or 'người khác'} ghi xong bảng tính…")
        sleep(poll)
    backend.write(LOCK_TAB, HEADERS, [["ghi", user, run_id, clock()]])
    return note


def release(backend, run_id: str) -> None:
    try:
        cur = _current(backend)
        if cur and cur["Lần chạy"] == run_id:
            backend.write(LOCK_TAB, HEADERS, [["", "", "", ""]])
    except Exception:  # noqa: BLE001 – khóa tự hết hạn nếu không xóa được
        pass
