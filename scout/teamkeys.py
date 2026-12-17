"""Khoá dùng chung cho nhân viên.

* Máy quản lý giữ **khoá Google chính** (service account chính) – được sửa mọi tab, kể cả tab tài khoản "_TAI_KHOAN".
* Nhân viên nhận **khoá Google cho nhân viên** (service account thứ 2) qua file "Xuất cấu hình". Tab tài khoản được khoá
  bằng tính năng "Bảo vệ trang tính" của Google: chỉ khoá chính (và chủ file Google Sheet) được sửa → máy nhân viên chỉ
  đọc được danh sách tài khoản, không tự nâng quyền được, kể cả khi lấy khoá ra dùng ngoài app.
* File cấu hình xuất ra không bao giờ chứa khoá Google chính.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .paths import data_dir

MAIN_ENV = "GOOGLE_SERVICE_ACCOUNT_FILE"
STAFF_ENV = "GOOGLE_STAFF_SA_FILE"
MAIN_REL = "secrets/service_account.json"
STAFF_REL = "secrets/service_account_staff.json"


def _abs(rel: str | None) -> Path | None:
    if not rel:
        return None
    p = Path(rel)
    return p if p.is_absolute() else data_dir() / p


def main_sa_path() -> Path | None:
    return _abs(os.environ.get(MAIN_ENV))


def staff_sa_path() -> Path | None:
    return _abs(os.environ.get(STAFF_ENV))


def parse_sa(text: str) -> dict:
    """Kiểm tra nội dung file JSON service account; trả về dict."""
    try:
        info = json.loads(text)
        assert isinstance(info, dict) and info.get("client_email") and info.get("private_key")
    except (json.JSONDecodeError, AssertionError, TypeError):
        raise ValueError("File service account không hợp lệ (cần file JSON tải từ Google Cloud)")
    return info


def read_sa_text(path: Path | None) -> str:
    if not path or not path.exists():
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def write_sa_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def sa_email(path: Path | None) -> str:
    t = read_sa_text(path)
    if not t:
        return ""
    try:
        return str(json.loads(t).get("client_email", "")).lower()
    except (json.JSONDecodeError, AttributeError):
        return "(file không hợp lệ)"


def main_email() -> str:
    return sa_email(main_sa_path())


def staff_email() -> str:
    return sa_email(staff_sa_path())


def save_staff_sa(text: str) -> str:
    """Lưu khoá Google cho nhân viên (máy quản lý). Trả về email của khoá."""
    from .config import save_env
    info = parse_sa(text)
    em = str(info["client_email"]).lower()
    if em and em == main_email():
        raise ValueError("Khoá cho nhân viên phải là một service account KHÁC khoá Google chính của máy này "
                         "(tạo thêm service account thứ 2 trong Google Cloud)")
    write_sa_text(data_dir() / STAFF_REL, text)
    save_env({STAFF_ENV: STAFF_REL})
    return em


def protect_accounts(backend=None) -> dict:
    """Khoá tab tài khoản: chỉ khoá Google chính được sửa. Gọi trên máy quản lý."""
    from .auth import TAB_NAME
    me = main_email()
    if not me or me.startswith("("):
        return {"ok": False, "error": "Máy này chưa có khoá Google chính (Cài đặt → File service account)"}
    try:
        if backend is None:
            from .sheets.backends import GoogleSheetsBackend
            backend = GoogleSheetsBackend()
        backend.protect_tab(TAB_NAME, [me])
        ed = backend.tab_editors(TAB_NAME)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"Không khoá được tab tài khoản trên Google Sheet: {e}"}
    se = staff_email()
    if ed is None or me not in ed or (se and se in ed):
        return {"ok": False, "error": "Google Sheet chưa ghi nhận khoá tab tài khoản – thử lại sau ít phút"}
    return {"ok": True}


def check(main_backend=None, staff_backend=None) -> dict:
    """Kiểm tra: khoá nhân viên đọc được Sheet chưa, tab tài khoản đã khoá đúng chưa."""
    from .auth import TAB_NAME
    out = {"main_email": main_email(), "staff_email": staff_email(), "protected": False, "staff_read": False,
           "problems": []}
    if not out["staff_email"]:
        out["problems"].append("Chưa có khoá Google cho nhân viên")
        return out
    try:
        if main_backend is None:
            from .sheets.backends import GoogleSheetsBackend
            main_backend = GoogleSheetsBackend()
        ed = main_backend.tab_editors(TAB_NAME)
        out["protected"] = bool(ed) and out["main_email"] in ed and out["staff_email"] not in ed
        if not out["protected"]:
            out["problems"].append("Tab tài khoản chưa được khoá (bấm Khoá tab tài khoản)")
    except Exception as e:  # noqa: BLE001
        out["problems"].append(f"Không đọc được Google Sheet bằng khoá chính: {e}")
    try:
        if staff_backend is None:
            from .sheets.backends import GoogleSheetsBackend
            staff_backend = GoogleSheetsBackend(creds_file=str(staff_sa_path()))
        staff_backend.read(TAB_NAME)
        out["staff_read"] = True
    except Exception as e:  # noqa: BLE001
        out["problems"].append(f"Khoá nhân viên chưa mở được Google Sheet – chia sẻ file Sheet cho "
                               f"{out['staff_email']} (quyền Người chỉnh sửa). Chi tiết: {e}")
    return out
