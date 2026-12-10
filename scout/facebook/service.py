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
from .content import GeminiVideo  # noqa: F401
from .gpt_video import AutoWriter
from .graph import BASE, Graph, GraphError
from ..util import fmt_vn, now_vn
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


def append_rows(tab, rows: list[dict], cfg_path=None):
    """Ghi nhiều dòng một lần (cập nhật dòng trùng 'ID dòng')."""
    with _sheet_lock:
        cfg = load_config(cfg_path)
        if os.environ.get("SCOUT_SINK"):
            cfg.setdefault("sink", {})["type"] = os.environ["SCOUT_SINK"]
        try:
            backend = make_backend(cfg)
        except Exception:  # noqa: BLE001
            backend = make_backend(cfg, override="xlsx")
        h, old = backend.read(tab.name)
        headers, new_rows, _ = merge_table(tab, h, old, rows)
        backend.write(tab, headers, new_rows)
        return type(backend).__name__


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


_tg = None


def telegram():
    """Bot Telegram báo bài lỗi + nút Đăng lại (1 bot / máy)."""
    global _tg
    if _tg is None:
        from ..telegram import Telegram
        _tg = Telegram(store(), poster)
        store().hooks.append(_tg.notify)
    return _tg


def poster() -> Poster:
    global _poster
    if _poster is None:
        _poster = Poster(store(), sheet_logger=sheet_logger)
    _poster.user = os.environ.get("SCOUT_USER", "")
    if not isinstance(getattr(_poster, "writer", None), AutoWriter):
        _poster.writer = AutoWriter()        # ChatGPT xem video viết kịch bản (có khóa OpenAI), không thì Gemini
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
    acc = st.data["accounts"][acc_id]
    if not acc.get("app_id"):
        return browser_rescan(acc_id)
    _, _, user_token = st.account_secrets(acc_id)
    pages = g.pages(user_token)
    added, total = st.set_pages(acc_id, pages)
    return {"pages": total, "new_pages": added}


def folder_stats(folder: str, recursive: bool = False, skip: set | None = None) -> dict:
    """Số video (mọi định dạng) trong thư mục; 'new' = chưa đăng/chưa vào hàng chờ (ước tính nhanh theo tên file)."""
    p = Path(folder or "")
    if not folder or not p.is_dir():
        return {"exists": False, "videos": 0, "new": 0}
    try:
        files = [f.name for f in (p.rglob("*") if recursive else p.iterdir())
                 if f.is_file() and f.suffix.lower() in VIDEO_EXT and "_da_dang" not in f.parts]
    except OSError:
        return {"exists": False, "videos": 0, "new": 0}
    skip = skip or set()
    return {"exists": True, "videos": len(files), "new": sum(1 for n in files if n not in skip)}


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


# ---------------------------------------------------------------- tài khoản đăng bằng trình duyệt (như ReelHub)
def browser_add_account(worker=None) -> dict:
    """Mở cửa sổ Google Chrome riêng để bạn tự đăng nhập Facebook, rồi quét Page tài khoản đó quản lý."""
    import shutil
    from .browser import profiles_dir
    from .browser import worker as get_worker
    w = worker or get_worker()
    tmp = f"new_{int(time.time())}"
    info = w.login(tmp)
    uid = info["uid"]
    if hasattr(w, "close_profile"):
        w.close_profile(tmp)            # đóng Chrome của hồ sơ tạm trước khi đổi tên thư mục
        w.close_profile(f"fb_{uid}")
    src, dst = profiles_dir() / tmp, profiles_dir() / f"fb_{uid}"
    if dst.exists():
        shutil.rmtree(dst, ignore_errors=True)
    if src.exists():
        src.rename(dst)
    store().upsert_browser_account(uid, info.get("name", ""), os.environ.get("SCOUT_USER", ""))
    res = browser_rescan(uid, w)
    name = store().data["accounts"].get(uid, {}).get("name") or info.get("name") or uid
    return {"account": name, **res}


def browser_relogin(acc_id: str, worker=None) -> dict:
    from .browser import worker as get_worker
    w = worker or get_worker()
    info = w.login(f"fb_{acc_id}")
    if info["uid"] != acc_id:
        raise ValueError(f"Đã đăng nhập tài khoản khác (UID {info['uid']}) – hãy đăng nhập đúng tài khoản {acc_id}")
    store().upsert_browser_account(acc_id, info.get("name", ""))
    return {"account": info.get("name")}


def browser_rescan(acc_id: str, worker=None) -> dict:
    from .browser import worker as get_worker
    w = worker or get_worker()
    pages = w.scan_pages(f"fb_{acc_id}")
    info = getattr(w, "last_scan", {}) or {}
    st = store()
    if info.get("name"):
        st.upsert_browser_account(acc_id, info["name"])
    added, total = st.set_browser_pages(acc_id, pages, prune=info.get("method") == "token")
    if info.get("method") == "token":
        how = f"cá nhân {info['personal']} + doanh nghiệp {info['business']}"
        if info.get("businesses"):
            how += " (" + "; ".join(info["businesses"][:6]) + ")"
    else:
        how = ("không lấy được quyền đọc qua Business Suite – chỉ đọc được danh sách hiện trên facebook.com, "
               "có thể thiếu Page thuộc doanh nghiệp. Bấm 'Hiện trình duyệt', mở business.facebook.com một lần rồi quét lại")
    acc_pages = [p for p in st.data["pages"].values() if p.get("browser_account") == acc_id]
    cnt = {k: sum(1 for p in acc_pages if p.get("access") == k) for k in ("direct", "business", "unknown", "none")}
    how += (f" · quyền đăng: trực tiếp {cnt['direct']}, qua doanh nghiệp {cnt['business']}, chưa rõ {cnt['unknown']}"
            f", thiếu quyền {cnt['none']}")
    if info.get("errors"):
        how += " · lỗi đọc: " + "; ".join(dict.fromkeys(info["errors"]))[:300]
    with st.lock:
        from ..util import fmt_vn, now_vn
        st.data["accounts"][acc_id]["last_scan"] = f"{fmt_vn(now_vn())} · {total} Page · {how}"
        st.save()
    return {"pages": total, "new_pages": added, "cannot_post": [], "detail": how}


def browser_show(acc_id: str, url: str = "", worker=None):
    from .browser import HOME_URL
    from .browser import worker as get_worker
    (worker or get_worker()).show(f"fb_{acc_id}", url or HOME_URL)


# ---------------------------------------------------------------- Page bật kiếm tiền
def _earned(data: list) -> bool:
    for m in data or []:
        for v in m.get("values") or []:
            val = v.get("value")
            if isinstance(val, dict):
                val = val.get("microAmount") or val.get("amount") or sum(x for x in val.values() if isinstance(x, (int, float)))
            try:
                if float(val or 0) > 0:
                    return True
            except (TypeError, ValueError):
                continue
    return False


def check_monetization(graph: Graph | None = None, progress=None) -> dict:
    """Đánh dấu Page đang bật kiếm tiền: Page có thu nhập nội dung (content_monetization_earnings) trong 90 ngày.
    Page không đọc được (thiếu mã Page) giữ nguyên; đánh dấu tay luôn được ưu tiên."""
    g = graph or Graph()
    st = store()
    yes = no = unknown = 0
    pages = list(st.data["pages"].values())
    for i, p in enumerate(pages):
        if progress:
            progress(i, len(pages))
        tok = st.page_token(p["id"]) if p.get("token") else ""
        if not tok:
            unknown += 1
            continue
        try:
            d = g.t("GET", f"{BASE}/{p['id']}/insights", params={
                "metric": "content_monetization_earnings", "period": "day", "date_preset": "last_90d", "access_token": tok})
            on = _earned(d.get("data"))
        except GraphError:
            on = False                    # Facebook báo chỉ số không có → Page chưa bật kiếm tiền
        with st.lock:
            p["monetized"] = on
            p["monetized_checked"] = fmt_vn(now_vn())
        yes, no = yes + on, no + (not on)
    with st.lock:
        st.data["settings"]["monetize_checked"] = fmt_vn(now_vn())
        st.save()
    return {"monetized": yes, "not": no, "unknown": unknown}


def is_monetized(p: dict) -> bool:
    m = p.get("monetized_manual")
    return bool(p.get("monetized")) if m is None else bool(m)


def safe_name(name: str) -> str:
    import re
    n = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name or "").strip().rstrip(".")
    return re.sub(r"\s{2,}", " ", n)[:80] or "Page"


def make_page_folders(page_ids: list[str], root: str) -> int:
    """Như ReelHub: mỗi Page một thư mục <thư mục gốc>\\<Tên Page>, tự tạo nếu chưa có."""
    st = store()
    rootp = Path(root)
    rootp.mkdir(parents=True, exist_ok=True)
    n = 0
    for pid in page_ids:
        p = st.data["pages"].get(pid)
        if not p:
            continue
        d = rootp / safe_name(p.get("name") or pid)
        d.mkdir(exist_ok=True)
        st.update_page(pid, folder=str(d))
        n += 1
    with st.lock:
        st.data["settings"]["root_folder"] = str(rootp)
        st.save()
    return n


__all__ = ["store", "poster", "connect_account", "rescan", "folder_stats", "pick_folder", "GraphError"]
