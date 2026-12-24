"""Lưu tài khoản Facebook, Page, thư mục nguồn, hàng chờ đăng và lịch sử đã đăng (facebook.json).

Token và App Secret được mã hóa bằng DPAPI trên Windows (xem secretstore.py).
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
import uuid
from pathlib import Path

from ..paths import data_dir
from ..secretstore import protect, unprotect
from ..util import fmt_vn, now_vn

FILE_NAME = "facebook.json"
# Mọi định dạng video Facebook cho đăng (so sánh không phân biệt hoa/thường: .MOV = .mov)
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".wmv", ".flv", ".webm", ".3gp", ".3g2", ".mpeg", ".mpg",
             ".mpe", ".mpeg4", ".ts", ".mts", ".m2ts", ".vob", ".ogv", ".ogm", ".asf", ".dv", ".f4v", ".mod", ".tod",
             ".divx", ".qt", ".nsv", ".dat"}
VIDEO_MIME = {".mov": "video/quicktime", ".qt": "video/quicktime", ".avi": "video/x-msvideo", ".mkv": "video/x-matroska",
              ".wmv": "video/x-ms-wmv", ".asf": "video/x-ms-asf", ".flv": "video/x-flv", ".f4v": "video/x-f4v",
              ".webm": "video/webm", ".3gp": "video/3gpp", ".3g2": "video/3gpp2", ".mpeg": "video/mpeg", ".mpg": "video/mpeg",
              ".mpe": "video/mpeg", ".ts": "video/mp2t", ".mts": "video/mp2t", ".m2ts": "video/mp2t", ".ogv": "video/ogg",
              ".ogm": "video/ogg", ".vob": "video/mpeg", ".dat": "video/mpeg"}


def video_mime(path) -> str:
    return VIDEO_MIME.get(Path(path).suffix.lower(), "video/mp4")

ST_WRITING, ST_REVIEW, ST_APPROVED, ST_POSTING, ST_DONE, ST_ERROR = (
    "Đang viết nội dung", "Chờ duyệt", "Đã duyệt – chờ đăng", "Đang đăng", "Đã đăng", "Lỗi")
ST_FBSCHED = "Đã hẹn trên Facebook"     # video đã tải lên, Facebook tự đăng đúng giờ (tắt máy được)

DEFAULT_PAGE_SETTINGS = {
    "folder": "", "recursive": False, "rights_ok": False, "enabled": True,
    "times": [], "per_run": 1, "auto_publish": False, "style": "", "extra_text": "", "hashtags": "",
    # giống ReelHub: nhóm trang, ghi chú, 3 vai phụ trách, cách đăng, nguồn mô tả
    "group": "", "note": "", "owner": "", "payout": "", "poster": "",
    "method": "api",            # "api" (Graph API, video thường) | "browser" (trình duyệt, Reels)
    "caption_mode": "ai",       # "ai" (Gemini xem video viết) | "original" (giữ tiêu đề + hashtag gốc của video)
    "post_type": "reel",        # "reel" (Reels) | "video" (video dạng bài viết)
}
DATE_DIR_RE = re.compile(r"(?<!\d)(\d{1,2})[-._ ](\d{1,2})[-._ ](\d{4}|\d{2})(?!\d)")
DEFAULT_SETTINGS = {"caption_variants": 4, "gap_jitter": True, "shuffle_pages": True, "daily_all_pages": True, "daily_on": False, "daily_root": "", "daily_rights_ok": False, "hide_monetized": True, "no_cross_page_dupes": True, "max_per_page_day": 5, "gap_sec": 30, "trash_posted": False,
                    "browser_visible": False, "msg_link": False, "msg_button": True, "fb_schedule": True, "story": True}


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
        self.hooks: list = []                   # gọi khi bài lỗi / Story lỗi / đăng lại thành công (thông báo Telegram)
        self.data = {"accounts": {}, "pages": {}, "queue": [], "posted": {}, "settings": dict(DEFAULT_SETTINGS),
                     "last_runs": {}, "staff": [], "groups": [], "batch": {}}
        if self.path.exists():
            try:
                self.data.update(json.loads(self.path.read_text(encoding="utf-8")))
            except (json.JSONDecodeError, OSError):
                self.path.replace(self.path.with_suffix(".hong.json"))
        self.data["settings"] = {**DEFAULT_SETTINGS, **self.data.get("settings", {})}
        if not self.data["settings"].get("msg_link_off_v115"):     # v1.3.115: bỏ link m.me trong bài, dùng nút Gửi tin nhắn
            self.data["settings"].update(msg_link=False, msg_link_off_v115=True)
        for k, v in (("staff", []), ("groups", []), ("batch", {})):
            self.data.setdefault(k, v)
        for p in self.data["pages"].values():
            if "access" not in p:                    # dữ liệu quét bằng bản cũ: chưa biết quyền chi tiết
                p["access"] = "direct" if p.get("can_post") else "unknown"
                p["can_post"] = True
            elif p["access"] == "none" and not p.get("tasks") and not p.get("business"):
                # bản 1.3.25 báo nhầm "Thiếu quyền" cho Page cá nhân khi Facebook không trả danh sách quyền
                p["access"], p["can_post"] = "direct", True
            if "post_type" not in p:                 # Page cũ đăng qua API trước đây là video thường
                p["post_type"] = "video" if p.get("method", "api") == "api" else "reel"
            for k, v in DEFAULT_PAGE_SETTINGS.items():
                p.setdefault(k, copy.deepcopy(v))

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

    def upsert_browser_account(self, uid: str, name: str, added_by: str = "") -> dict:
        """Tài khoản đăng bằng trình duyệt (đăng nhập trong hồ sơ trình duyệt riêng, không lưu mật khẩu)."""
        with self.lock:
            acc = self.data["accounts"].setdefault(uid, {"id": uid})
            acc.update(id=uid, name=name or acc.get("name") or uid, type=acc.get("type") if acc.get("app_id") else "browser",
                       browser=True, browser_key=f"fb_{uid}", updated=fmt_vn(now_vn()),
                       added_by=added_by or acc.get("added_by", ""))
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
                if p.get("browser_account") == acc_id:
                    p["browser_account"] = ""
            self.save()

    # ---- Page
    def set_pages(self, acc_id: str, pages: list[dict]) -> tuple[int, int]:
        added = 0
        with self.lock:
            for pg in pages:
                cur = self.data["pages"].get(pg["id"])
                if cur is None:
                    cur = {**copy.deepcopy(DEFAULT_PAGE_SETTINGS), "id": pg["id"], "post_type": "video"}
                    self.data["pages"][pg["id"]] = cur
                    added += 1
                raw = pg.get("tasks")
                tasks = set(raw or [])
                via_biz = pg.get("business", "") or cur.get("business", "")
                if tasks & {"CREATE_CONTENT", "MANAGE"} or (not tasks and pg.get("source") == "me"):
                    # Mã truy cập của Business Suite không trả "tasks"; Page có trong /me/accounts nghĩa là
                    # tài khoản có vai trò trực tiếp (như ReelHub vẫn đăng được) → coi là đăng được.
                    access = "direct"
                elif via_biz:
                    access = "business"         # quyền đến từ vai trò trong doanh nghiệp
                elif not tasks:
                    access = "unknown"          # Facebook không trả về quyền chi tiết → chưa biết, vẫn cho đăng thử
                else:
                    access = "none"             # có vai trò nhưng không có quyền tạo nội dung (vd chỉ Quảng cáo/Phân tích)
                cur.update(name=pg.get("name", ""), account_id=acc_id, token=protect(pg.get("access_token", "")),
                           username=pg.get("username", ""), link=pg.get("link", ""), category=pg.get("category", ""),
                           picture=((pg.get("picture") or {}).get("data") or {}).get("url", ""),
                           tasks=sorted(tasks), access=access,
                           can_post=access != "none" or bool(cur.get("post_ok_manual")),
                           business=via_biz, scanned=fmt_vn(now_vn()))
            self.save()
        return added, len(pages)

    def set_browser_pages(self, acc_id: str, pages: list[dict], prune: bool = False) -> tuple[int, int]:
        """Page quét bằng trình duyệt: mặc định đăng Reels bằng trình duyệt của tài khoản này.
        prune=True (quét đầy đủ qua Business Suite): bỏ Page cũ của tài khoản này không còn thấy (vd bản ghi trùng
        do lần quét cũ đọc từ facebook.com với mã hồ sơ khác) nếu Page đó chưa có thư mục/bài đăng."""
        before = set(self.data["pages"])
        if prune:
            seen = {pg["id"] for pg in pages}
            with self.lock:
                busy = {q["page_id"] for q in self.data["queue"]}
                for pid, p in list(self.data["pages"].items()):
                    if pid in seen or p.get("browser_account") != acc_id:
                        continue
                    other_acc = p.get("account_id") and p.get("account_id") != acc_id
                    if other_acc:
                        p["browser_account"] = ""
                    elif not p.get("folder") and pid not in busy:
                        del self.data["pages"][pid]
                    else:
                        p["stale"] = True
                self.save()
        with self.lock:
            added, total = 0, 0
            for pg in pages:
                cur = self.data["pages"].get(pg["id"])
                token = pg.get("access_token") or (unprotect(cur.get("token")) if cur and cur.get("token") else "")
                total += 1
                self.set_pages(cur.get("account_id") if cur and cur.get("account_id") and
                               self.data["accounts"].get(cur.get("account_id"), {}).get("app_id") else acc_id,
                               [{**pg, "access_token": token}])
                p = self.data["pages"][pg["id"]]
                p["browser_account"] = acc_id
                p.pop("stale", None)
                if pg["id"] not in before:
                    p["method"], p["post_type"] = "browser", "reel"
                    added += 1
            self.save()
        return added, total

    def bulk_update(self, page_ids: list[str], **settings) -> int:
        n = 0
        with self.lock:
            for pid in page_ids:
                if pid in self.data["pages"]:
                    p = self.data["pages"][pid]
                    for k, v in settings.items():
                        if k in DEFAULT_PAGE_SETTINGS:
                            p[k] = v
                        elif k == "monetized_manual":    # đánh dấu tay Page bật kiếm tiền (None = theo kiểm tra)
                            p[k] = None if v in (None, "", "auto") else bool(v)
                        elif k == "post_ok_manual":      # người dùng tự xác nhận "đăng được" khi app báo sai
                            p[k] = bool(v)
                            p["can_post"] = bool(v) or p.get("access", "direct") != "none"
                    n += 1
            self.save()
        return n

    def excluded(self, page_id: str) -> str:
        """Lý do không đăng lên Page này (Page bật kiếm tiền khi đang bật 'bỏ Page kiếm tiền'), hoặc ''."""
        p = self.data["pages"].get(page_id) or {}
        m = p.get("monetized_manual")
        on = bool(p.get("monetized")) if m is None else bool(m)
        return "Page đang bật kiếm tiền (đã bỏ khỏi đăng bài)" if on and self.data["settings"].get("hide_monetized", True) else ""

    def posted_on_day(self, page_id: str, day: str) -> list[dict]:
        return [e for entries in self.data["posted"].values() for e in entries
                if e.get("page_id") == page_id and str(e.get("at", "")).startswith(day)]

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
            acc = self.data["accounts"].get(p.get("browser_account") or p.get("account_id") or "", {})
            d["account_name"] = acc.get("name", "")
            out.append(d)
        return sorted(out, key=lambda x: (not x.get("can_post"), x.get("name", "")))

    def public_accounts(self) -> list[dict]:
        out = []
        for a in self.data["accounts"].values():
            d = {k: v for k, v in a.items() if k not in ("app_secret", "user_token")}
            d["pages"] = sum(1 for p in self.data["pages"].values()
                             if a["id"] in (p.get("account_id"), p.get("browser_account")))
            d["api"] = bool(a.get("app_id"))
            out.append(d)
        return out

    # ---- video trong thư mục nguồn
    # ------------------------------------------------------------ thư mục theo ngày (ngày-tháng-năm)
    def daily_root(self) -> str:
        """Thư mục tổng; chưa chọn thì dùng 'Thư mục gốc' ở Tạo bài đăng (thường người dùng đã chọn ở đó)."""
        S = self.data["settings"]
        return str(S.get("daily_root") or S.get("root_folder") or "")

    def daily_dir(self, day=None) -> Path | None:
        """Thư mục con của thư mục tổng có tên là ngày hôm nay, vd 09-12-2026 / 9-12-2026 / 09.12.2026 / 09_12_26."""
        root_s = self.daily_root()
        root = Path(root_s)
        if not root_s or not root.is_dir():
            return None
        day = day or now_vn()
        found = []
        try:
            for d in root.iterdir():
                m = DATE_DIR_RE.search(d.name) if d.is_dir() else None
                if not m:
                    continue
                dd, mm, yy = int(m.group(1)), int(m.group(2)), int(m.group(3))
                yy = yy + 2000 if yy < 100 else yy
                if (dd, mm, yy) == (day.day, day.month, day.year):
                    found.append(d)
        except OSError:
            return None
        if not found:
            return None

        def score(d: Path):
            try:
                n = sum(1 for f in d.iterdir() if f.is_file() and f.suffix.lower() in VIDEO_EXT)
            except OSError:
                n = 0
            return (-n, d.name != f"{day:%d-%m-%Y}", d.name)   # nhiều video nhất, ưu tiên tên dd-mm-yyyy
        return sorted(found, key=score)[0]

    def daily_status(self, day=None) -> dict:
        """Giải thích cho giao diện: thư mục tổng có không, thư mục ngày nào khớp."""
        S = self.data["settings"]
        day = day or now_vn()
        root = self.daily_root()
        if not root:
            return {"state": "no_root", "today": f"{day:%d-%m-%Y}"}
        if not Path(root).is_dir():
            return {"state": "root_missing", "root": root, "today": f"{day:%d-%m-%Y}"}
        d = self.daily_dir(day)
        same = []
        try:
            for x in Path(root).iterdir():
                m = DATE_DIR_RE.search(x.name) if x.is_dir() else None
                if m and (int(m.group(1)), int(m.group(2))) == (day.day, day.month):
                    same.append(x.name)
        except OSError:
            pass
        return {"state": "ok" if d else "no_today", "root": root, "dir": str(d or ""), "today": f"{day:%d-%m-%Y}",
                "matches": same}

    def source_folder(self, page: dict, day=None) -> tuple[Path | None, bool, str]:
        """(thư mục lấy video, quét thư mục con?, ghi chú). Bật thư mục ngày: ưu tiên thư mục con trùng tên Page
        trong thư mục ngày, không có thì dùng chung các video nằm ngay trong thư mục ngày."""
        S = self.data["settings"]
        if S.get("daily_on"):
            d = self.daily_dir(day)
            if d is None:
                day = day or now_vn()
                return None, False, (f"Chưa có thư mục ngày {day:%d-%m-%Y} trong {self.daily_root() or '(chưa chọn thư mục tổng)'}")
            key = re.sub(r"\s+", " ", (page.get("name") or "")).strip().casefold()
            for sub in d.iterdir():
                if sub.is_dir() and re.sub(r"\s+", " ", sub.name).strip().casefold() == key:
                    return sub, True, f"thư mục ngày {d.name}\\{sub.name}"
            return d, False, f"thư mục ngày {d.name} (dùng chung)"
        f = Path(page.get("folder") or "")
        if not page.get("folder") or not f.is_dir():
            return None, False, f"Thư mục nguồn của Page '{page.get('name')}' không tồn tại: {page.get('folder') or '(chưa chọn)'}"
        return f, bool(page.get("recursive")), ""

    def rights_ok(self, page: dict) -> bool:
        S = self.data["settings"]
        return bool(page.get("rights_ok") or (S.get("daily_on") and S.get("daily_rights_ok")))

    def candidate_videos(self, page_id: str, limit: int) -> list[tuple[Path, str]]:
        """Video chưa đăng lên Page này (và chưa đăng ở Page khác nếu bật 'không trùng giữa các Page')."""
        return self.video_stats(page_id, limit)["usable"]

    def video_stats(self, page_id: str, limit: int = 10 ** 6, exclude_fps: set | None = None) -> dict:
        """Thống kê video trong thư mục nguồn của Page – dùng cho bước 'Xem lại' (vì sao Page thiếu video).
        usable: [(path, fp)] tối đa `limit`; total/posted/scheduled/error/other_page/used_in_plan: số video theo lý do."""
        p = self.data["pages"][page_id]
        folder, recursive, why = self.source_folder(p)
        out = {"usable": [], "total": 0, "posted": 0, "scheduled": 0, "error": 0, "other_page": 0, "used_in_plan": 0,
               "folder": str(folder or ""), "why": why if folder is None else "", "left": 0}
        if folder is None:
            return out
        try:
            files = list(folder.rglob("*") if recursive else folder.iterdir())
        except OSError as e:
            out["why"] = f"Không đọc được thư mục {folder}: {e}"
            return out
        vids = sorted((f for f in files if f.is_file() and f.suffix.lower() in VIDEO_EXT), key=lambda f: f.stat().st_mtime)
        cross = self.data["settings"].get("no_cross_page_dupes", True)
        if self.data["settings"].get("daily_on") and self.data["settings"].get("daily_all_pages"):
            cross = False                     # đăng trùng: mỗi Page đăng tất cả video trong thư mục ngày
        mine_q = {q["fingerprint"]: q["status"] for q in self.data["queue"] if q["page_id"] == page_id}
        pending_any = {q["fingerprint"] for q in self.data["queue"] if q["status"] != ST_ERROR}
        exclude_fps = exclude_fps or set()
        for f in vids:
            try:
                fp = fingerprint(f)
            except OSError:
                continue
            out["total"] += 1
            posted = self.data["posted"].get(fp, [])
            st = mine_q.get(fp)
            if any(x["page_id"] == page_id for x in posted) or st in (ST_DONE, ST_FBSCHED):
                out["posted" if st != ST_FBSCHED else "scheduled"] += 1
            elif st == ST_ERROR:
                out["error"] += 1             # nằm ở bài đăng lỗi: bấm Thử lại hoặc xoá bài lỗi để dùng lại
            elif st:
                out["scheduled"] += 1         # đang ở hàng chờ / có bài hẹn
            elif cross and (posted or fp in pending_any):
                out["other_page"] += 1
            elif fp in exclude_fps:
                out["used_in_plan"] += 1
            else:
                out["left"] += 1
                if len(out["usable"]) < limit:
                    out["usable"].append((f, fp))
        return out

    # ---- hàng chờ
    def add_queue(self, page_id: str, path: Path, fp: str, by: str = "", post_type: str = "") -> dict:
        item = {"id": uuid.uuid4().hex[:12], "page_id": page_id, "path": str(path), "file": Path(path).name,
                "post_type": post_type or self.data["pages"].get(page_id, {}).get("post_type") or "reel",
                "fingerprint": fp, "status": ST_WRITING, "title": "", "caption": "", "error": "",
                "created": fmt_vn(now_vn()), "created_by": by, "posted_at": "", "video_id": "", "url": "",
                "scheduled_at": "", "steps": {"chon": {"st": "done", "note": f"Lấy {Path(path).name} từ {Path(path).parent.name}",
                                                       "at": fmt_vn(now_vn())}}}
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
            before, story_before = q.get("status"), (q.get("story") or {}).get("st")
            q.update(fields)
            self.save()
            ev = None
            if "status" in fields and fields["status"] == ST_ERROR and before != ST_ERROR:
                ev = "err"
            elif "story" in fields and (fields["story"] or {}).get("st") == "fail" and story_before != "fail":
                ev = "story"
            elif "status" in fields and fields["status"] in (ST_DONE, ST_FBSCHED) and q.get("tg_retry"):
                q.pop("tg_retry", None)
                ev = "ok"
            if ev:
                for h in list(self.hooks):
                    try:
                        h(ev, q)
                    except Exception:  # noqa: BLE001 – thông báo lỗi không được làm hỏng việc đăng
                        pass
            return q

    def set_step(self, item_id: str, key: str, st: str, note: str = "", sub: str | None = None):
        """Bước đăng: chon · lich · tai · hen · dang · xacnhan · story – st: done / doing / wait / skip / error.
        Đồng thời ghi NHẬT KÝ CHI TIẾT (q["log"]): mỗi bước con có giờ bắt đầu/kết thúc → hiện như ReelHub
        (✓ Mở trình soạn · ✓ Tải video lên 28s · ⟳ Chờ Facebook xác nhận · đang chạy 30s)."""
        import time as _t
        with self.lock:
            q = self.get_item(item_id)
            if q is None:
                return
            q.setdefault("steps", {})[key] = {"st": st, "note": note[:200], "at": fmt_vn(now_vn())}
            label = (sub or note or key)[:80]
            log = q.setdefault("log", [])
            now = round(_t.time(), 1)
            open_ = next((e for e in reversed(log) if e.get("st") == "doing"), None)

            def close(e, how="done", detail=None):
                e["st"], e["e"] = how, now
                if detail:
                    e["d"] = detail[:200]
            if st == "doing":
                if open_ is not None and open_["l"] == label:
                    if note and note != label:
                        open_["d"] = note[:200]           # cập nhật chi tiết (vd % tải lên)
                else:
                    if open_ is not None:
                        close(open_)
                    log.append({"l": label, "s": now, "st": "doing", "k": key, **({"d": note[:200]} if note and note != label else {})})
            elif st == "done":
                if open_ is not None and (open_["l"] == label or sub is None and open_.get("k") == key):
                    close(open_, "done", note if note and note != open_["l"] else None)
                else:
                    if open_ is not None:
                        close(open_)
                    log.append({"l": label, "s": now, "e": now, "st": "done", "k": key})
            elif st == "error":
                if open_ is not None:
                    close(open_, "error", note)
                else:
                    log.append({"l": label, "s": now, "e": now, "st": "error", "k": key, "d": note[:200]})
            elif st == "skip" and open_ is not None and open_.get("k") == key:
                close(open_, "skip", note)                 # đang làm dở thì bỏ → đóng lại, không để đồng hồ chạy mãi
            else:                                          # wait / skip
                log.append({"l": label, "s": now, "st": st, "k": key})
            del log[:-40]
            self.save()

    def set_schedule(self, ids, start: str = "", every_min: int = 0) -> int:
        """Hẹn giờ đăng cho các bài: bài thứ i đăng lúc start + i × every_min phút. start rỗng = bỏ hẹn (đăng ngay)."""
        from datetime import datetime, timedelta
        base = None
        if start:
            base = datetime.strptime(start.replace("T", " ")[:16], "%Y-%m-%d %H:%M")
        n = 0
        with self.lock:
            for i, q in enumerate([q for q in self.data["queue"] if q["id"] in set(ids)]):
                if q["status"] in (ST_POSTING, ST_DONE, ST_FBSCHED):
                    continue
                when = (base + timedelta(minutes=i * max(0, int(every_min or 0)))).strftime("%Y-%m-%d %H:%M") if base else ""
                q["scheduled_at"] = when
                q.pop("fb_sched_fail", None)
                q.setdefault("steps", {})["lich"] = {
                    "st": "done", "note": f"Hẹn đăng lúc {when[11:]} ngày {when[8:10]}/{when[5:7]}" if when else "Đăng ngay khi tới lượt",
                    "at": fmt_vn(now_vn())}
                n += 1
            self.save()
        return n

    def schedule_slots(self, ids, day: str, times: list[str], next_day: bool = True) -> dict:
        """Xếp giờ theo KHUNG GIỜ cho từng Page: trong mỗi Page, bài thứ 1 → khung 1, bài 2 → khung 2…
        (xếp theo tên video để mọi Page cùng thứ tự). Nhiều bài hơn số khung: sang ngày hôm sau cùng các khung
        (next_day) hoặc bỏ qua bài dư."""
        from datetime import datetime, timedelta
        hm = sorted({t.strip()[:5] for t in times if re.fullmatch(r"\s*\d{1,2}:\d{2}\s*", t or "")},
                    key=lambda t: (int(t.split(":")[0]), t))
        hm = [f"{int(t.split(':')[0]):02d}:{t.split(':')[1]}" for t in hm]
        if not hm:
            raise ValueError("Chưa có khung giờ nào (dạng 08:00)")
        base = datetime.strptime((day or "")[:10], "%Y-%m-%d")
        want = set(ids or [])
        n, skipped, pages = 0, 0, {}
        with self.lock:
            for q in self.data["queue"]:
                if q["id"] in want and q["status"] not in (ST_POSTING, ST_DONE, ST_FBSCHED, ST_WRITING):
                    pages.setdefault(q["page_id"], []).append(q)
            for pid, items in pages.items():
                items.sort(key=lambda q: (q.get("file", "").lower(), q.get("created", "")))
                for k, q in enumerate(items):
                    d, slot = divmod(k, len(hm))
                    if d and not next_day:
                        skipped += 1
                        continue
                    when = f"{(base + timedelta(days=d)):%Y-%m-%d} {hm[slot]}"
                    q["scheduled_at"] = when
                    q.pop("fb_sched_fail", None)
                    q["status"] = ST_APPROVED
                    q.setdefault("steps", {})["lich"] = {"st": "done", "note": f"Khung {slot + 1}/{len(hm)}: {hm[slot]} ngày "
                                                         f"{when[8:10]}/{when[5:7]}", "at": fmt_vn(now_vn())}
                    n += 1
            self.save()
        return {"ok": True, "done": n, "pages": len(pages), "skipped": skipped, "times": hm}

    def remove_item(self, item_id: str):
        with self.lock:
            self.data["queue"] = [q for q in self.data["queue"] if q["id"] != item_id or q["status"] == ST_POSTING]
            self.save()

    def bulk_items(self, ids, op: str) -> dict:
        """Xử lý hàng loạt bài trong hàng chờ: approve / unapprove / delete. Bỏ qua bài đang đăng hoặc đã đăng."""
        ids, n, skipped = set(ids or []), 0, 0
        with self.lock:
            keep = []
            for q in self.data["queue"]:
                if q["id"] not in ids:
                    keep.append(q)
                    continue
                if q["status"] in (ST_POSTING, ST_DONE, ST_WRITING, ST_FBSCHED):
                    skipped += 1
                    keep.append(q)
                    continue
                n += 1
                if op == "delete":
                    continue
                if op == "approve":
                    q["status"] = ST_APPROVED
                elif op == "unapprove":
                    q["status"] = ST_REVIEW
                keep.append(q)
            if op not in ("approve", "unapprove", "delete"):
                raise ValueError("Thao tác không hợp lệ")
            self.data["queue"] = keep
            self.save()
        return {"ok": True, "done": n, "skipped": skipped}

    def mark_posted(self, item: dict, video_id: str, url: str, by: str = "", status: str = ST_DONE):
        with self.lock:
            page = self.data["pages"].get(item["page_id"], {})
            self.data["posted"].setdefault(item["fingerprint"], []).append(
                {"page_id": item["page_id"], "at": fmt_vn(now_vn()), "video_id": video_id, "file": item["file"], "by": by,
                 "poster": page.get("poster", ""), "owner": page.get("owner", ""), "method": page.get("method", "api")})
            self.update_item(item["id"], status=status, posted_at=fmt_vn(now_vn()), video_id=video_id, url=url, error="")
