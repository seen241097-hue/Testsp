"""Tài khoản nội bộ: chủ (owner) tạo tài khoản email + mật khẩu cho nhân viên và cấp quyền theo từng mục.

* Danh sách tài khoản lưu chung trên Google Sheet của chủ (tab "_TAI_KHOAN") → mọi máy dùng chung 1 danh sách,
  chủ khoá / đổi quyền ở máy mình là máy nhân viên nhận ngay (tự làm mới mỗi 2 phút).
* Mật khẩu KHÔNG lưu dạng chữ: chỉ lưu muối + mã băm PBKDF2-SHA256 (200.000 vòng).
* Mỗi máy có bản sao danh sách (users_cache.json) để vẫn đăng nhập được khi mất mạng.
* "Ghi nhớ đăng nhập" 30 ngày: lưu email + chữ ký (từ mã băm mật khẩu + khoá riêng của máy) – đổi mật khẩu là hết hiệu lực.
* Chưa tạo tài khoản chủ → app chạy như cũ (không cần đăng nhập).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

from .util import fmt_vn, now_vn

ROUNDS = 200_000
REFRESH_SEC = 120
REMEMBER_DAYS = 30
TAB_NAME = "_TAI_KHOAN"
HEADERS = ["Email", "Tên", "Vai trò", "Quyền", "Hoạt động", "Muối", "Mã băm", "Tạo lúc", "Cập nhật", "Đăng nhập gần nhất"]
KEYS = ["email", "name", "role", "perms", "active", "salt", "hash", "created", "updated", "last_login"]

# Mục chức năng có thể cấp quyền (khoá → tên hiển thị). Chủ luôn có mọi quyền + "users" (quản lý tài khoản).
FEATURES = [
    ("post", "Đăng bài: Post bài · Tiến trình · Duyệt nội dung"),
    ("fb", "Acc FB · Quản lý Page · Nhóm trang · Trình duyệt trong app"),
    ("staff", "Nhân sự"),
    ("ads", "Trình quản lý quảng cáo"),
    ("vid", "Tìm video · Tìm quảng cáo Facebook"),
    ("run", "Tìm sản phẩm"),
    ("s1688", "Tìm 1688 bằng ảnh"),
    ("imged", "Chỉnh ảnh AI"),
    ("ai", "Trợ lý AI (hỏi đáp, viết content, tra dữ liệu)"),
    ("inbox", "Tin nhắn khách trên Page · Khách Pancake"),
    ("shopee", "Shopee (giá nhập, lãi lỗ, đăng sản phẩm, đơn hoàn, quảng cáo Shopee)"),
    ("dl", "Tải TikTok / Douyin"),
    ("set", "Cài đặt (khóa API, Google Sheet…)"),
]
FEATURE_KEYS = [k for k, _ in FEATURES]
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def hash_pw(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), ROUNDS).hex()


def _check_pw(pw: str) -> None:
    if len(pw or "") < 6:
        raise ValueError("Mật khẩu tối thiểu 6 ký tự")


def _norm(email: str) -> str:
    return (email or "").strip().lower()


class AuthError(Exception):
    pass


class Auth:
    def __init__(self, backend_factory=None, data_dir=None, clock=time.time):
        self._factory = backend_factory
        self._dir = data_dir
        self.clock = clock
        self.lock = threading.RLock()
        self.users: list[dict] = []
        self.loaded_at = 0.0
        self.source = ""               # "sheet" / "cache" / ""
        self.user_email = ""
        self.error = ""

    # ------------------------------------------------------------ lưu trữ
    def _path(self, name):
        from pathlib import Path
        if self._dir is not None:
            return Path(self._dir) / name
        from .paths import data_dir
        return data_dir() / name

    def _backend(self):
        if self._factory is not None:
            return self._factory()
        if os.environ.get("SCOUT_AUTH_MEMORY"):          # chỉ dùng khi kiểm thử giao diện
            global _MEM
            if _MEM is None:
                from .sheets.backends import MemoryBackend
                _MEM = MemoryBackend()
            return _MEM
        if not os.environ.get("GOOGLE_SHEET_ID"):
            return None
        try:
            from .sheets.backends import GoogleSheetsBackend
            return GoogleSheetsBackend()
        except Exception as e:  # noqa: BLE001
            self.error = str(e)
            return None

    @staticmethod
    def _tab():
        from .sheets.schema import Col, Tab
        return Tab(TAB_NAME, "Tài khoản", tuple(Col(h) for h in HEADERS))

    def _read_cache(self) -> list[dict]:
        try:
            return json.loads(self._path("users_cache.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def _write_cache(self):
        try:
            self._path("users_cache.json").write_text(json.dumps(self.users, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def load(self, force: bool = False) -> list[dict]:
        with self.lock:
            if not force and self.loaded_at and self.clock() - self.loaded_at < REFRESH_SEC:
                return self.users
            b = self._backend()
            if b is not None:
                try:
                    h, rows = b.read(TAB_NAME)
                    idx = {name: i for i, name in enumerate(h or [])}
                    users = []
                    for r in rows or []:
                        d = {k: str(r[idx[hd]]).strip() if hd in idx and idx[hd] < len(r) and r[idx[hd]] is not None else ""
                             for k, hd in zip(KEYS, HEADERS)}
                        for k in ("salt", "hash"):
                            d[k] = d[k][1:] if d[k].startswith("x") else d[k]
                        d["active"] = "1" if d["active"] in ("1", "1.0", "TRUE", "True", "true") else "0"
                        if EMAIL_RE.match(d["email"] or ""):
                            d["email"] = _norm(d["email"])
                            users.append(d)
                    self.users, self.source, self.error = users, "sheet", ""
                    self._write_cache()
                    self.loaded_at = self.clock()
                    self._recheck_session()
                    return self.users
                except Exception as e:  # noqa: BLE001
                    self.error = f"Không đọc được danh sách tài khoản trên Google Sheet: {e}"
            self.users, self.source = self._read_cache(), "cache"
            self.loaded_at = self.clock()
            self._recheck_session()
            return self.users

    def _save(self):
        b = self._backend()
        if b is None and self._factory is None and not os.environ.get("GOOGLE_SHEET_ID") and not os.environ.get("SCOUT_AUTH_MEMORY"):
            raise AuthError("Cần nối Google Sheet (Cài đặt → Google Sheets) để dùng tài khoản nội bộ cho nhiều máy")
        if b is None:
            raise AuthError(self.error or "Không kết nối được Google Sheet")
        # muối/mã băm ghi kèm tiền tố "x" để Google Sheets không hiểu nhầm thành số (vd "12e45…")
        b.write(self._tab(), HEADERS, [[("x" + u.get(k, "")) if k in ("salt", "hash") and u.get(k) else u.get(k, "")
                                        for k in KEYS] for u in self.users])
        self._write_cache()
        self.loaded_at = self.clock()

    # ------------------------------------------------------------ trạng thái
    def enabled(self) -> bool:
        return any(u.get("role") == "owner" for u in self.load())

    def _find(self, email: str) -> dict | None:
        e = _norm(email)
        return next((u for u in self.users if u["email"] == e), None)

    @property
    def user(self) -> dict | None:
        return self._find(self.user_email) if self.user_email else None

    def _recheck_session(self):
        u = self._find(self.user_email) if self.user_email else None
        if self.user_email and (u is None or u.get("active") not in ("1", "true", "True")):
            self.user_email = ""                                  # bị khoá / xoá → đăng xuất ngay
            self._forget()

    @staticmethod
    def perms_of(u: dict | None) -> list[str]:
        if not u:
            return []
        if u.get("role") == "owner":
            return FEATURE_KEYS + ["users"]
        return [p for p in (u.get("perms") or "").split(",") if p in FEATURE_KEYS]

    def can(self, feature: str) -> bool:
        if not self.enabled():
            return True
        return feature in self.perms_of(self.user)

    def public_user(self, u: dict | None) -> dict | None:
        if not u:
            return None
        return {"email": u["email"], "name": u.get("name", ""), "role": u.get("role", "staff"), "perms": self.perms_of(u),
                "active": u.get("active") in ("1", "true", "True"), "created": u.get("created", ""),
                "last_login": u.get("last_login", "")}

    def state(self) -> dict:
        en = self.enabled()
        return {"enabled": en, "user": self.public_user(self.user), "features": FEATURES, "source": self.source,
                "error": self.error, "sheet": bool(os.environ.get("GOOGLE_SHEET_ID") or os.environ.get("SCOUT_AUTH_MEMORY")) or self._factory is not None,
                "need_login": en and not self.user}

    # ------------------------------------------------------------ đăng nhập
    def setup_owner(self, email: str, name: str, password: str) -> dict:
        with self.lock:
            self.load(force=True)
            if self.enabled():
                raise AuthError("Đã có tài khoản chủ – hãy đăng nhập")
            if not EMAIL_RE.match(_norm(email)):
                raise ValueError("Email không hợp lệ")
            _check_pw(password)
            u = self._new(email, name or email.split("@")[0], password, "owner", ",".join(FEATURE_KEYS))
            self.users = [x for x in self.users if x["email"] != u["email"]] + [u]
            self._save()
            self.user_email = u["email"]
            return self.public_user(u)

    def _new(self, email, name, password, role, perms) -> dict:
        salt = secrets.token_hex(16)
        ts = fmt_vn(now_vn())
        return {"email": _norm(email), "name": (name or "").strip()[:60], "role": role, "perms": perms, "active": "1",
                "salt": salt, "hash": hash_pw(password, salt), "created": ts, "updated": ts, "last_login": ""}

    def login(self, email: str, password: str, remember: bool = False) -> dict:
        with self.lock:
            self.load(force=True)
            u = self._find(email)
            if not u or not u.get("salt") or not hmac.compare_digest(hash_pw(password or "", u["salt"]), u.get("hash", "")):
                raise AuthError("Sai email hoặc mật khẩu")
            if u.get("active") not in ("1", "true", "True"):
                raise AuthError("Tài khoản đã bị khoá – liên hệ chủ cửa hàng")
            self.user_email = u["email"]
            u["last_login"] = fmt_vn(now_vn())
            try:
                self._save()
            except Exception:  # noqa: BLE001 – ghi giờ đăng nhập không được thì bỏ qua
                pass
            if remember:
                self._remember(u)
            else:
                self._forget()
            os.environ["SCOUT_USER"] = u.get("name") or u["email"]
            return self.public_user(u)

    def logout(self):
        with self.lock:
            self.user_email = ""
            self._forget()

    def _secret(self) -> bytes:
        p = self._path(".auth_secret")
        try:
            return bytes.fromhex(p.read_text().strip())
        except (OSError, ValueError):
            k = secrets.token_bytes(32)
            try:
                p.write_text(k.hex())
            except OSError:
                pass
            return k

    def _sig(self, u: dict, exp: float) -> str:
        return hmac.new(self._secret(), f"{u['email']}|{u.get('hash')}|{int(exp)}".encode(), hashlib.sha256).hexdigest()

    def _remember(self, u: dict):
        exp = self.clock() + REMEMBER_DAYS * 86400
        try:
            self._path("session.json").write_text(json.dumps({"email": u["email"], "exp": int(exp), "sig": self._sig(u, exp)}))
        except OSError:
            pass

    def _forget(self):
        try:
            self._path("session.json").unlink()
        except OSError:
            pass

    def restore(self) -> bool:
        """Mở app: tự đăng nhập lại nếu lần trước chọn 'Ghi nhớ' (và mật khẩu chưa đổi, tài khoản chưa bị khoá)."""
        try:
            d = json.loads(self._path("session.json").read_text())
        except (OSError, ValueError):
            return False
        with self.lock:
            self.load(force=True)
            u = self._find(d.get("email", ""))
            if (u and u.get("active") in ("1", "true", "True") and float(d.get("exp", 0)) > self.clock()
                    and hmac.compare_digest(self._sig(u, float(d["exp"])), d.get("sig", ""))):
                self.user_email = u["email"]
                os.environ["SCOUT_USER"] = u.get("name") or u["email"]
                return True
            self._forget()
            return False

    # ------------------------------------------------------------ quản lý (chủ)
    def _need_owner(self):
        u = self.user
        if not u or u.get("role") != "owner":
            raise AuthError("Chỉ tài khoản chủ mới quản lý được tài khoản")

    def list_users(self) -> list[dict]:
        self._need_owner()
        return [self.public_user(u) for u in self.load(force=True)]

    def save_user(self, email: str, name: str = "", perms: list[str] | None = None, active: bool = True,
                  password: str = "") -> dict:
        with self.lock:
            self._need_owner()
            self.load(force=True)
            email = _norm(email)
            if not EMAIL_RE.match(email):
                raise ValueError("Email không hợp lệ")
            perms_s = ",".join(p for p in (perms or []) if p in FEATURE_KEYS)
            u = self._find(email)
            if u is None:
                _check_pw(password)
                u = self._new(email, name or email.split("@")[0], password, "staff", perms_s)
                self.users.append(u)
            else:
                if u.get("role") == "owner" and email == self.user_email and not active:
                    raise AuthError("Không tự khoá tài khoản chủ")
                if name:
                    u["name"] = name.strip()[:60]
                if u.get("role") != "owner":
                    u["perms"] = perms_s
                    u["active"] = "1" if active else "0"
                if password:
                    _check_pw(password)
                    u["salt"] = secrets.token_hex(16)
                    u["hash"] = hash_pw(password, u["salt"])
                u["updated"] = fmt_vn(now_vn())
            self._save()
            return self.public_user(u)

    def delete_user(self, email: str):
        with self.lock:
            self._need_owner()
            self.load(force=True)
            u = self._find(email)
            if u is None:
                return
            if u.get("role") == "owner":
                raise AuthError("Không xoá được tài khoản chủ")
            self.users = [x for x in self.users if x is not u]
            self._save()

    def change_password(self, old: str, new: str):
        with self.lock:
            u = self.user
            if not u:
                raise AuthError("Chưa đăng nhập")
            self.load(force=True)
            u = self.user
            if not hmac.compare_digest(hash_pw(old or "", u["salt"]), u["hash"]):
                raise AuthError("Mật khẩu hiện tại không đúng")
            _check_pw(new)
            old_vals = {k: u.get(k) for k in ("salt", "hash", "updated")}
            u["salt"] = secrets.token_hex(16)
            u["hash"] = hash_pw(new, u["salt"])
            u["updated"] = fmt_vn(now_vn())
            try:
                self._save()
            except Exception as e:  # noqa: BLE001
                u.update(old_vals)
                if u.get("role") != "owner":      # tab tài khoản bị khoá → máy nhân viên chỉ đọc
                    raise AuthError("Máy nhân viên không sửa được danh sách tài khoản – nhờ chủ đổi mật khẩu cho bạn "
                                    "ở mục Tài khoản nhân viên") from e
                raise
            self._forget()


# ------------------------------------------------------------ quyền theo đường dẫn API
FB_ACTION_PERM = {
    "fb": ("browser/", "view/", "account/", "accounts", "page", "group", "rescan", "monetize/", "pick-folder", "folders",
           "notes/"),
    "staff": ("staff",),
}


def perm_for(path: str) -> str | None:
    """Mục quyền cần cho 1 đường dẫn API (None = ai đã đăng nhập cũng dùng được)."""
    p = path.split("?", 1)[0]
    if p.startswith("/api/fb/"):
        act = p[len("/api/fb/"):]
        if act.startswith(("shot/", "view/frame")):
            return "fb" if act.startswith("view/") else None
        for perm, prefixes in FB_ACTION_PERM.items():
            if act.startswith(prefixes):
                return perm
        return "post"
    table = [("/api/fb", "post"), ("/api/ads", "ads"), ("/api/videos", "vid"), ("/api/adlib", "vid"), ("/api/run", "run"),
             ("/api/history", "run"), ("/api/1688", "s1688"), ("/api/img", "imged"), ("/api/dl", "dl"),
             ("/api/settings", "set"), ("/api/export-config", "set"), ("/api/import-config", "set"), ("/api/team", "set"),
             ("/api/agents", "set"), ("/api/assistant", "ai"), ("/api/inbox", "inbox"), ("/api/pancake", "inbox"), ("/api/shopee", "shopee")]
    for pre, perm in table:
        if p == pre or p.startswith(pre + "/") or p.startswith(pre + "?"):
            return perm
    return None


OPEN_PATHS = ("/api/auth/", "/api/ping", "/api/show", "/api/desktop")

_auth: Auth | None = None
_MEM = None


def auth() -> Auth:
    global _auth
    if _auth is None:
        _auth = Auth()
    return _auth
