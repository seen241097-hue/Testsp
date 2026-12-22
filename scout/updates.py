"""Kiểm tra bản mới trên trang tải app (GitHub Pages) và bắt buộc cập nhật.

* Trang tải có 2 file: khach.json (bản khách), noi-bo.json (bản nội bộ): {"latest", "min", "date", "notes": [...], "url"}.
  App cũ hơn "min" → khoá màn hình cho tới khi tải bản mới. "latest" mới hơn mà không bắt buộc → chỉ nhắc.
* Đang khoá thì lịch đăng bài chạy nền vẫn chạy, để không lỡ bài đã hẹn.
* Không vào được trang tải → dùng kết quả lần đọc gần nhất; chưa từng đọc được → app chạy bình thường.
* App không tự tải hay tự chạy file nào: chỉ mở link cho người dùng tải.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request

from . import __version__, edition
from .paths import data_dir

REPO = "seen241097-hue/mkt-tallc"
SITE = f"https://{REPO.split('/')[0]}.github.io/{REPO.split('/')[1]}"
BASES = (SITE, f"https://raw.githubusercontent.com/{REPO}/main")
URL_OK = re.compile(r"https://(?:github\.com/seen241097-hue/|seen241097-hue\.github\.io/|drive\.google\.com/)[^\s\"'<>]*")
RELAY_OK = re.compile(r"https://[a-z0-9-]+\.[a-z0-9-]+\.workers\.dev")
EVERY = 1800
CACHE = "cap_nhat.json"
_lock = threading.Lock()
_mem: dict = {"d": None}


def manifest_name() -> str:
    return "khach.json" if edition.CUSTOMER else "noi-bo.json"


def parse(v) -> tuple[int, ...] | None:
    s = str(v or "").strip().lstrip("v")
    return tuple(int(x) for x in s.split(".")) if re.fullmatch(r"\d{1,6}(?:\.\d{1,6}){1,3}", s) else None


def is_dev() -> bool:
    """Chạy từ mã nguồn (1.3.0) – máy đóng gói mới ghi số bản thật."""
    return __version__ == "1.3.0"


def _valid(d) -> dict:
    """Chỉ nhận dữ liệu đúng dạng; "min" không được lớn hơn "latest" (kẻo khoá cả bản mới nhất)."""
    if not isinstance(d, dict):
        return {}
    latest, mn = parse(d.get("latest")), parse(d.get("min"))
    if not latest:
        return {}
    url = str(d.get("url") or "")
    notes = d.get("notes") if isinstance(d.get("notes"), list) else []
    return {"latest": str(d["latest"]), "min": str(d["min"]) if mn and mn <= latest else "", "date": str(d.get("date") or "")[:20],
            "notes": [str(n)[:300] for n in notes[:8]], "url": url if URL_OK.fullmatch(url) else SITE + "/",
            "tg_relay": str(d.get("tg_relay") or "") if RELAY_OK.fullmatch(str(d.get("tg_relay") or "")) else ""}


def _cached() -> dict:
    if _mem["d"] is None:
        try:
            _mem["d"] = _valid(json.loads((data_dir() / CACHE).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            _mem["d"] = {}
    return _mem["d"]


def check() -> dict:
    """Đọc trang tải. Lỗi mạng → giữ kết quả cũ."""
    for base in BASES:
        try:
            req = urllib.request.Request(f"{base}/{manifest_name()}?t={int(time.time())}", headers={"User-Agent": "MKT-TALLC"})
            with urllib.request.urlopen(req, timeout=10) as r:
                d = _valid(json.loads(r.read(65536).decode("utf-8")))
        except (OSError, ValueError):
            continue
        if d:
            with _lock:
                _mem["d"] = d
                try:
                    (data_dir() / CACHE).write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
                except OSError:
                    pass
            break
    return state()


def state() -> dict:
    d, me = _cached(), parse(__version__) or (0,)
    out = {"version": __version__, "latest": d.get("latest", ""), "date": d.get("date", ""), "notes": d.get("notes", []),
           "url": d.get("url", ""), "site": SITE + "/", "available": False, "required": False}
    if d and not is_dev():
        out["available"] = me < parse(d["latest"])
        out["required"] = bool(d["min"]) and me < parse(d["min"])
    return out


def tg_relay() -> str:
    """Địa chỉ trạm Telegram (site/tram) ghi trên trang tải; "" = chưa có trạm."""
    return os.environ.get("SCOUT_TG_RELAY") or _cached().get("tg_relay", "")


def required() -> bool:
    return state()["required"]


def start():
    if is_dev() or os.environ.get("SCOUT_NO_UPDATE_CHECK"):
        return

    def loop():
        while True:
            try:
                check()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(EVERY)
    threading.Thread(target=loop, daemon=True, name="update-check").start()
