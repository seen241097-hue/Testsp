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
    """Đọc file khoá Google (tự giải mã DPAPI; file bản cũ dạng chữ vẫn đọc được)."""
    from .secretstore import unprotect
    if not path or not path.exists():
        return ""
    try:
        return unprotect(path.read_text(encoding="utf-8").strip())
    except Exception:  # noqa: BLE001 – không đọc/giải mã được (vd file copy từ máy khác)
        return ""


def write_sa_text(path: Path, text: str) -> None:
    """Lưu file khoá Google đã mã hoá DPAPI (chỉ tài khoản Windows này trên máy này đọc được)."""
    from .secretstore import protect
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(protect(text), encoding="utf-8")
    os.replace(tmp, path)


def secure_sa_files() -> int:
    """Mã hoá các file khoá Google còn lưu dạng chữ (bản cũ). Trả về số file đã mã hoá."""
    from .secretstore import PREFIX_DPAPI, PREFIX_PLAIN
    n = 0
    for p in {main_sa_path(), staff_sa_path()} - {None}:
        try:
            raw = p.read_text(encoding="utf-8").strip() if p.exists() else ""
        except OSError:
            continue
        if raw and not raw.startswith((PREFIX_DPAPI, PREFIX_PLAIN)):
            write_sa_text(p, raw)
            n += 1
    return n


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


# ================================================================ file cấu hình rút gọn + đổi khoá
# Cài đặt chung không bí mật – luôn kèm trong file cấu hình.
PREF_KEYS = ["CAPTION_AI", "VERCEL_IMG_MODEL", "VERCEL_CHECK_MODEL", "OPENAI_MODEL", "SCOUT_AI_PROVIDER"]

# Nhóm khoá chọn được khi xuất (mặc định chỉ Google Sheet).
GROUPS = [
    ("sheet", "Google Sheet (link + khoá Google cho nhân viên)", ["GOOGLE_SHEET_ID", "SCOUT_SINK"]),
    ("gemini", "Gemini (AI miễn phí)", ["GEMINI_API_KEY"]),
    ("apify", "Apify (tìm video/sản phẩm)", ["APIFY_TOKEN"]),
    ("serpapi", "SerpApi (tìm quảng cáo Facebook)", ["SERPAPI_API_KEY"]),
    ("openai", "OpenAI – ChatGPT", ["OPENAI_API_KEY"]),
    ("anthropic", "Anthropic – Claude", ["ANTHROPIC_API_KEY"]),
    ("vercel", "Vercel AI Gateway (chỉnh ảnh)", ["AI_GATEWAY_API_KEY"]),
    ("muse", "AI Muse (chỉnh ảnh)", ["META_API_KEY"]),
    ("telegram", "Bot Telegram", []),
]
DEFAULT_GROUPS = ["sheet"]

# Khoá đổi được: id → (tên, kiểu ô nhập, cách huỷ khoá cũ / tạo khoá mới, link)
KEYS = [
    ("main_sa", "Khoá Google chính (máy quản lý)", "file",
     "Google Cloud → Service Accounts → bấm service account chính → Keys → xoá khoá cũ → Add key → JSON. "
     "Tạo khoá mới cho CHÍNH service account đó (giữ nguyên email).", "https://console.cloud.google.com/iam-admin/serviceaccounts"),
    ("staff_sa", "Khoá Google cho nhân viên", "file",
     "Google Cloud → Service Accounts → bấm service account nhân viên → Keys → xoá khoá cũ → Add key → JSON.",
     "https://console.cloud.google.com/iam-admin/serviceaccounts"),
    ("APIFY_TOKEN", "Apify", "text", "Apify → Settings → API & Integrations → tạo token mới, xoá token cũ.",
     "https://console.apify.com/settings/integrations"),
    ("SERPAPI_API_KEY", "SerpApi", "text", "serpapi.com → Api Key → tạo khoá mới, xoá khoá cũ.",
     "https://serpapi.com/manage-api-key"),
    ("GEMINI_API_KEY", "Gemini", "text", "Google AI Studio → API keys → xoá khoá cũ → Create API key.",
     "https://aistudio.google.com/apikey"),
    ("OPENAI_API_KEY", "OpenAI – ChatGPT", "text", "OpenAI → API keys → Revoke khoá cũ → Create new secret key.",
     "https://platform.openai.com/api-keys"),
    ("ANTHROPIC_API_KEY", "Anthropic – Claude", "text", "Anthropic Console → API Keys → xoá khoá cũ → Create key.",
     "https://console.anthropic.com/settings/keys"),
    ("AI_GATEWAY_API_KEY", "Vercel AI Gateway", "text", "Vercel → AI Gateway → API Keys → xoá khoá cũ → Create Key.",
     "https://vercel.com/dashboard"),
    ("META_API_KEY", "AI Muse", "text", "dev.meta.ai → API keys → xoá khoá cũ → tạo khoá mới.", "https://dev.meta.ai"),
    ("telegram", "Bot Telegram", "text",
     "Telegram → @BotFather → gửi /revoke → chọn bot → nhận mã bot mới (bot và liên kết của máy này giữ nguyên).",
     "https://t.me/BotFather"),
]
KEY_IDS = [k[0] for k in KEYS]
LOG_FILE = "export_log.json"


def _fp(value: str) -> str:
    import hashlib
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()[:16] if value else ""


def _sa_fp(path: Path | None) -> str:
    t = read_sa_text(path)
    if not t:
        return ""
    try:
        info = json.loads(t)
        return _fp(str(info.get("private_key_id") or info.get("private_key") or ""))
    except (json.JSONDecodeError, AttributeError):
        return ""


def tg_token() -> str:
    try:
        from .facebook import service as fbs
        return fbs.telegram().token()
    except Exception:  # noqa: BLE001
        return ""


def current_fps() -> dict:
    """Dấu vân tay (băm, không lộ khoá) của các khoá đang dùng trên máy này."""
    out = {"main_sa": _sa_fp(main_sa_path()), "staff_sa": _sa_fp(staff_sa_path()), "telegram": _fp(tg_token())}
    for k in KEY_IDS:
        if k not in out:
            out[k] = _fp(os.environ.get(k, ""))
    return out


def _log() -> dict:
    try:
        d = json.loads((data_dir() / LOG_FILE).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_log(d: dict) -> None:
    try:
        (data_dir() / LOG_FILE).write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def _now() -> str:
    from .util import fmt_vn, now_vn
    return fmt_vn(now_vn())


def build_export(include: list[str] | None = None) -> dict:
    """File cấu hình rút gọn: chỉ các nhóm khoá được chọn. Không bao giờ kèm khoá Google chính."""
    ids = [g[0] for g in GROUPS]
    inc = [g for g in (include if include is not None else DEFAULT_GROUPS) if g in ids]
    keys = {g: ks for g, _, ks in GROUPS}
    values = {k: os.environ[k] for k in PREF_KEYS if os.environ.get(k)}
    for g in inc:
        for k in keys[g]:
            if os.environ.get(k):
                values[k] = os.environ[k]
    staff_sa = read_sa_text(staff_sa_path()) if "sheet" in inc else ""
    tok = tg_token() if "telegram" in inc else ""
    warnings = []
    if "sheet" in inc and not staff_sa and os.environ.get("GOOGLE_SHEET_ID"):
        warnings.append("File chưa có khoá Google cho nhân viên → máy nhân viên sẽ không đọc/ghi được Google Sheet. "
                        "Thêm khoá ở mục \"Khoá Google cho nhân viên\" rồi xuất lại.")
    cfg = {"format": "productscout-config", "version": 2, "created_by": os.environ.get("SCOUT_USER", ""),
           "values": values, "service_account_json": staff_sa, "telegram_bot_token": tok}
    # ghi lại đã giao khoá nào (chỉ lưu dấu vân tay) để biết cần đổi khoá nào khi nhân viên nghỉ
    fps = current_fps()
    given = {k: fps[k] for k in KEY_IDS if fps.get(k) and (
        (k == "staff_sa" and staff_sa) or (k == "telegram" and tok) or (k in values))}
    lg = _log()
    lg.setdefault("exports", []).append({"time": _now(), "by": os.environ.get("SCOUT_USER", ""), "keys": given})
    lg["exports"] = lg["exports"][-200:]
    _save_log(lg)
    return {"config": cfg, "warnings": warnings}


def groups_state() -> list[dict]:
    have = {"sheet": bool(os.environ.get("GOOGLE_SHEET_ID")), "telegram": bool(tg_token())}
    for g, _, ks in GROUPS:
        have.setdefault(g, any(os.environ.get(k) for k in ks))
    return [{"id": g, "label": label, "has": have[g], "default": g in DEFAULT_GROUPS} for g, label, _ in GROUPS]


def keys_state() -> list[dict]:
    fps, lg = current_fps(), _log()
    rotated = lg.get("rotated", {})
    out = []
    for kid, label, kind, howto, link in KEYS:
        fp = fps.get(kid, "")
        hits = [e for e in lg.get("exports", []) if fp and e.get("keys", {}).get(kid) == fp]
        if not fp:
            status, level = "Chưa có khoá này", "none"
        elif hits:
            status, level = f"Đã giao trong {len(hits)} file cấu hình (lần cuối {hits[-1]['time']})", "given"
        elif not rotated.get(kid):
            status, level = "Chưa đổi lần nào – file cấu hình xuất ở bản cũ (trước 1.3.100) có chứa khoá này", "old"
        else:
            status, level = f"Đã đổi lúc {rotated[kid]} – chưa giao cho ai", "ok"
        out.append({"id": kid, "label": label, "kind": kind, "howto": howto, "link": link, "status": status,
                    "level": level})
    return out


def rotate(kid: str, value: str) -> dict:
    """Thay khoá cũ bằng khoá mới trên máy quản lý. Trả về {"protect": …} nếu có khoá lại tab tài khoản."""
    from .config import save_env
    value = (value or "").strip()
    if kid not in KEY_IDS:
        raise ValueError("Không rõ khoá cần đổi")
    if not value:
        raise ValueError("Nhập khoá mới")
    extra = {}
    if kid == "main_sa":
        info = parse_sa(value)
        old = main_email()
        em = str(info["client_email"]).lower()
        if old and not old.startswith("(") and em != old:
            raise ValueError(f"Hãy tạo khoá mới cho chính service account cũ ({old}) – tab tài khoản đang khoá theo email này")
        if em == staff_email():
            raise ValueError("Đây là khoá của service account nhân viên, không phải khoá chính")
        write_sa_text(data_dir() / MAIN_REL, value)
        save_env({MAIN_ENV: MAIN_REL})
    elif kid == "staff_sa":
        save_staff_sa(value)
        extra["protect"] = protect_accounts()
    elif kid == "telegram":
        from .facebook import service as fbs
        fbs.telegram().rotate_token(value)
    else:
        if _fp(value) == _fp(os.environ.get(kid, "")):
            raise ValueError("Khoá mới giống hệt khoá cũ")
        save_env({kid: value})
    lg = _log()
    lg.setdefault("rotated", {})[kid] = _now()
    _save_log(lg)
    return extra
