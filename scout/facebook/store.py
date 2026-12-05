"""Lưu tài khoản Facebook, Page, thư mục nguồn, hàng chờ đăng và lịch sử đã đăng (facebook.json).

Token và App Secret được mã hóa bằng DPAPI trên Windows (xem secretstore.py).
"""
from __future__ import annotations

import copy
import hashlib
import json
import threading
import uuid
from pathlib import Path

from ..paths import data_dir
from ..secretstore import protect, unprotect
from ..util import fmt_vn, now_vn

FILE_NAME = "facebook.json"
VIDEO_EXT = {".mp4"}            # Facebook Video API nhận video/mp4

ST_WRITING, ST_REVIEW, ST_APPROVED, ST_POSTING, ST_DONE, ST_ERROR = (
    "Đang viết nội dung", "Chờ duyệt", "Đã duyệt – chờ đăng", "Đang đăng", "Đã đăng", "Lỗi")

DEFAULT_PAGE_SETTINGS = {
    "folder": "", "recursive": False, "rights_ok": False, "enabled": True,
    "times": [], "per_run": 1, "auto_publish": False, "style": "", "extra_text": "", "hashtags": "",
}


def fingerprint(path: str | Path) -> str:
    """Dấu vân tay video (kích thước + 1MB đầu + 1MB cuối) – đổi tên file vẫn nhận ra là cùng video."""
    p = Path(path)
    size = p.stat().st_size
    h = hashlib.sha1(str(size).encode())
    with open(p, "rb") as f:
        h.update(f.read(1 << 20))
        if size > 2 << 20:
            f.seek(-(1 << 20), 2)
            h.update(f.read(1 << 20))
    return h.hexdigest()[:20]


class Store:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else data_dir() / FILE_NAME
        self.lock = threading.RLock()
        self.data = {"accounts": {}, "pages": {}, "queue": [], "posted": {}, "settings": {"no_cross_page_dupes": True},
                     "last_runs": {}}
        if self.path.exists():
            try:
                self.data.update(json.loads(self.path.read_text(encoding="utf-8")))
            except (json.JSONDecodeError, OSError):
                self.path.replace(self.path.with_suffix(".hong.json"))

    def save(self):
        with self.lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)

    # ---- tài khoản
    def upsert_account(self, me: dict, app_id: str, app_secret: str, user_token: str, expires_at: int | None,
                       added_by: str = "") -> dict:
        with self.lock:
            acc = self.data["accounts"].setdefault(me["id"], {})
            acc.update(id=me["id"], name=me.get("name", ""), picture=((me.get("picture") or {}).get("data") or {}).get("url", ""),
                       app_id=app_id, app_secret=protect(app_secret), user_token=protect(user_token),
                       expires_at=expires_at, updated=fmt_vn(now_vn()), added_by=added_by or acc.get("added_by", ""))
            self.save()
            return acc

    def account_secrets(self, acc_id: str) -> tuple[str, str, str]:
        a = self.data["accounts"][acc_id]
        return a["app_id"], unprotect(a.get("app_secret")), unprotect(a.get("user_token"))

    def remove_account(self, acc_id: str):
        with self.lock:
            self.data["accounts"].pop(acc_id, None)
            for pid, p in list(self.data["pages"].items()):
                if p.get("account_id") == acc_id:
                    p["account_id"], p["token"] = "", ""      # giữ cài đặt thư mục, chỉ bỏ token
            self.save()

    # ---- Page
    def set_pages(self, acc_id: str, pages: list[dict]) -> tuple[int, int]:
        added = 0
        with self.lock:
            for pg in pages:
                cur = self.data["pages"].get(pg["id"])
                if cur is None:
                    cur = {**copy.deepcopy(DEFAULT_PAGE_SETTINGS), "id": pg["id"]}
                    self.data["pages"][pg["id"]] = cur
                    added += 1
                cur.update(name=pg.get("name", ""), account_id=acc_id, token=protect(pg.get("access_token", "")),
                           username=pg.get("username", ""), link=pg.get("link", ""), category=pg.get("category", ""),
                           picture=((pg.get("picture") or {}).get("data") or {}).get("url", ""),
                           can_post="CREATE_CONTENT" in (pg.get("tasks") or []), scanned=fmt_vn(now_vn()))
            self.save()
        return added, len(pages)

    def page_token(self, page_id: str) -> str:
        return unprotect(self.data["pages"][page_id].get("token"))

    def update_page(self, page_id: str, **settings):
        with self.lock:
            p = self.data["pages"][page_id]
            for k, v in settings.items():
                if k in DEFAULT_PAGE_SETTINGS:
                    p[k] = v
            self.save()
            return p

    def public_pages(self) -> list[dict]:
        out = []
        for p in self.data["pages"].values():
            d = {k: v for k, v in p.items() if k != "token"}
            d["has_token"] = bool(p.get("token"))
            out.append(d)
        return sorted(out, key=lambda x: (not x.get("can_post"), x.get("name", "")))

    def public_accounts(self) -> list[dict]:
        return [{k: v for k, v in a.items() if k not in ("app_secret", "user_token")}
                for a in self.data["accounts"].values()]

    # ---- video trong thư mục nguồn
    def candidate_videos(self, page_id: str, limit: int) -> list[tuple[Path, str]]:
        """Video chưa đăng lên Page này (và chưa đăng ở Page khác nếu bật 'không trùng giữa các Page')."""
        p = self.data["pages"][page_id]
        folder = Path(p.get("folder") or "")
        if not p.get("folder") or not folder.is_dir():
            raise FileNotFoundError(f"Thư mục nguồn của Page '{p.get('name')}' không tồn tại: {p.get('folder') or '(chưa chọn)'}")
        files = folder.rglob("*") if p.get("recursive") else folder.iterdir()
        vids = sorted((f for f in files if f.is_file() and f.suffix.lower() in VIDEO_EXT), key=lambda f: f.stat().st_mtime)
        cross = self.data["settings"].get("no_cross_page_dupes", True)
        pending = {(q["page_id"], q["fingerprint"]) for q in self.data["queue"] if q["status"] != ST_ERROR}
        pending_any = {q["fingerprint"] for q in self.data["queue"] if q["status"] != ST_ERROR}
        out = []
        for f in vids:
            try:
                fp = fingerprint(f)
            except OSError:
                continue
            posted = self.data["posted"].get(fp, [])
            if any(x["page_id"] == page_id for x in posted) or (page_id, fp) in pending:
                continue
            if cross and (posted or fp in pending_any):
                continue
            out.append((f, fp))
            if len(out) >= limit:
                break
        return out

    # ---- hàng chờ
    def add_queue(self, page_id: str, path: Path, fp: str, by: str = "") -> dict:
        item = {"id": uuid.uuid4().hex[:12], "page_id": page_id, "path": str(path), "file": Path(path).name,
                "fingerprint": fp, "status": ST_WRITING, "title": "", "caption": "", "error": "",
                "created": fmt_vn(now_vn()), "created_by": by, "posted_at": "", "video_id": "", "url": ""}
        with self.lock:
            self.data["queue"].append(item)
            self.save()
        return item

    def get_item(self, item_id: str) -> dict | None:
        return next((q for q in self.data["queue"] if q["id"] == item_id), None)

    def update_item(self, item_id: str, **fields) -> dict:
        with self.lock:
            q = self.get_item(item_id)
            if q is None:
                raise KeyError(item_id)
            q.update(fields)
            self.save()
            return q

    def remove_item(self, item_id: str):
        with self.lock:
            self.data["queue"] = [q for q in self.data["queue"] if q["id"] != item_id or q["status"] == ST_POSTING]
            self.save()

    def mark_posted(self, item: dict, video_id: str, url: str, by: str = ""):
        with self.lock:
            self.data["posted"].setdefault(item["fingerprint"], []).append(
                {"page_id": item["page_id"], "at": fmt_vn(now_vn()), "video_id": video_id, "file": item["file"], "by": by})
            self.update_item(item["id"], status=ST_DONE, posted_at=fmt_vn(now_vn()), video_id=video_id, url=url, error="")
