"""Lớp nối giữa giao diện và phần Facebook: kết nối tài khoản, quét Page, chọn thư mục, ghi bảng tính."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from ..config import load_config
from ..sheets.backends import make_backend
from ..sheets.merge import merge_table
from ..sheets.schema import POSTS
from .content import GeminiVideo
from .graph import REQUIRED_PERMS, Graph, GraphError
from .poster import Poster
from .store import VIDEO_EXT, Store

_store: Store | None = None
_poster: Poster | None = None
_sheet_lock = threading.Lock()


def store() -> Store:
    global _store
    if _store is None:
        _store = Store()
    return _store


def sheet_logger(row: dict, cfg_path=None):
    append_row(POSTS, row, cfg_path)


def append_row(tab, row: dict, cfg_path=None):
    """Thêm 1 dòng vào một tab dạng nhật ký (ĐĂNG BÀI, AGENT) của bảng tính chung; chưa có Google → Excel."""
    with _sheet_lock:
        cfg = load_config(cfg_path)
        if os.environ.get("SCOUT_SINK"):
            cfg.setdefault("sink", {})["type"] = os.environ["SCOUT_SINK"]
        try:
            backend = make_backend(cfg)
        except Exception:  # noqa: BLE001 – chưa cấu hình Google → ghi Excel
            backend = make_backend(cfg, override="xlsx")
        h, rows = backend.read(tab.name)
        headers, new_rows, _ = merge_table(tab, h, rows, [row])
        backend.write(tab, headers, new_rows)
        backend.finalize()


def poster() -> Poster:
    global _poster
    if _poster is None:
        _poster = Poster(store(), sheet_logger=sheet_logger)
    _poster.user = os.environ.get("SCOUT_USER", "")
    _poster.writer = GeminiVideo() if os.environ.get("GEMINI_API_KEY") else None
    return _poster


def connect_account(app_id: str, app_secret: str, token: str, graph: Graph | None = None) -> dict:
    g = graph or Graph()
    app_id, app_secret, token = app_id.strip(), app_secret.strip(), token.strip()
    if not (app_id and app_secret and token):
        raise ValueError("Cần đủ App ID, App Secret và User access token")
    long = g.exchange_long_lived(app_id, app_secret, token)
    user_token = long.get("access_token") or token
    expires_at = int(time.time()) + int(long["expires_in"]) if long.get("expires_in") else None
    me = g.me(user_token)
    perms = g.permissions(user_token)
    missing = [p for p in REQUIRED_PERMS if p not in perms]
    if missing:
        raise ValueError("Token thiếu quyền: " + ", ".join(missing) + " – lấy lại token và tick đủ các quyền này")
    pages = g.pages(user_token)
    st = store()
    st.upsert_account(me, app_id, app_secret, user_token, expires_at, os.environ.get("SCOUT_USER", ""))
    added, total = st.set_pages(me["id"], pages)
    return {"account": me.get("name"), "pages": total, "new_pages": added,
            "cannot_post": [p["name"] for p in pages if "CREATE_CONTENT" not in (p.get("tasks") or [])]}


def rescan(acc_id: str, graph: Graph | None = None) -> dict:
    g = graph or Graph()
    st = store()
    _, _, user_token = st.account_secrets(acc_id)
    pages = g.pages(user_token)
    added, total = st.set_pages(acc_id, pages)
    return {"pages": total, "new_pages": added}


def folder_stats(folder: str, recursive: bool = False) -> dict:
    p = Path(folder or "")
    if not folder or not p.is_dir():
        return {"exists": False, "videos": 0}
    files = p.rglob("*") if recursive else p.iterdir()
    n = sum(1 for f in files if f.is_file() and f.suffix.lower() in VIDEO_EXT)
    return {"exists": True, "videos": n}


def pick_folder(initial: str = "") -> str:
    """Mở hộp thoại chọn thư mục trên máy (Windows). Trả về '' nếu huỷ / không mở được."""
    try:
        import tkinter as tk
        from tkinter import filedialog
    except ImportError:
        return ""
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        return filedialog.askdirectory(initialdir=initial or str(Path.home()), title="Chọn thư mục video nguồn") or ""
    finally:
        root.destroy()


__all__ = ["store", "poster", "connect_account", "rescan", "folder_stats", "pick_folder", "GraphError"]
