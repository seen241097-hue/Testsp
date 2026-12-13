"""Trình quản lý quảng cáo trong MKT-TALLC: kết nối, đọc số liệu, bật/tắt, ngân sách, tạo QC từ video, cảnh báo.

Quyền truy cập lấy từ phiên đăng nhập Facebook của từng tài khoản trong Acc FB (Chrome riêng của app), hoặc
từ token API nếu tài khoản kết nối bằng App ID/Secret. Mã được lưu mã hoá (DPAPI của Windows – chỉ đúng tài khoản Windows
trên máy này mở được) để mở app lại không phải kết nối lại; Facebook báo mã hết hạn thì app tự lấy mã mới.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from ..facebook import service as fbs
from ..facebook.graph import GraphError
from ..paths import data_dir
from ..util import fmt_vn, now_vn
from ..facebook.graph import BASE
from .api import PRESETS, AdsAPI, session_transport

DEFAULT_ALERTS = {"enabled": False, "interval_min": 30, "max_cost_per_message": 0, "no_message_spend": 0,
                  "max_daily_spend": 0, "auto_pause": False, "accounts": []}

_lock = threading.RLock()
_tokens: dict[str, tuple[dict, float]] = {}      # uid → ({token, cookie, ua, graph}, thời điểm lấy)
_act_owner: dict[str, str] = {}                  # act_… → uid tài khoản Facebook dùng để đọc
_api_factory = AdsAPI                            # thay được khi kiểm thử
_token_getter = None                             # hàm(uid) → mã; mặc định lấy bằng trình duyệt


def _path() -> Path:
    return data_dir() / "ads.json"


def load() -> dict:
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        d = {}
    d["alerts"] = {**DEFAULT_ALERTS, **d.get("alerts", {})}
    d.setdefault("events", [])
    d.setdefault("created", [])
    return d


def save(d: dict):
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(_path())


def event(text: str, level: str = "OK"):
    with _lock:
        d = load()
        d["events"] = (d["events"] + [{"time": fmt_vn(now_vn()), "level": level, "text": text[:500]}])[-200:]
        save(d)


# ---------------------------------------------------------------- quyền truy cập
SESSION_DAYS = 7          # dùng lại mã đã lưu tối đa 7 ngày (hết hạn sớm hơn thì Facebook báo lỗi 190 → lấy mã mới)


def _sess_path() -> Path:
    return data_dir() / "ads_session.json"


def _sess_load():
    """Nạp mã đã lưu (mã hoá) + danh sách TKQC lần trước vào bộ nhớ – 1 lần khi app mở."""
    from ..secretstore import unprotect as reveal
    try:
        d = json.loads(_sess_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    with _lock:
        for uid, (enc, at) in (d.get("tokens") or {}).items():
            if uid in _tokens or time.time() - at > SESSION_DAYS * 86400:
                continue
            try:
                tok = json.loads(reveal(enc) or "{}")
            except Exception:  # noqa: BLE001
                continue
            if tok.get("token"):
                _tokens[uid] = (tok, at)
        for act, uid in (d.get("owners") or {}).items():
            _act_owner.setdefault(act, uid)


def _sess_save():
    from ..secretstore import protect
    with _lock:
        d = {"tokens": {uid: [protect(json.dumps(t)), at] for uid, (t, at) in _tokens.items()},
             "owners": dict(_act_owner)}
    try:
        tmp = _sess_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        tmp.replace(_sess_path())
    except OSError:
        pass


_sess_loaded = False


def _ensure_sess():
    global _sess_loaded
    if not _sess_loaded:
        _sess_loaded = True
        _sess_load()


def cached_accounts() -> list[dict]:
    """Danh sách TKQC lần kết nối trước (hiện ngay khi mở app, không chờ trình duyệt)."""
    _ensure_sess()
    return list(load().get("accounts_cache") or [])


def _token_for(uid: str, fresh: bool = False) -> dict:
    _ensure_sess()
    with _lock:
        cached = _tokens.get(uid)
        if cached and not fresh and time.time() - cached[1] < SESSION_DAYS * 86400:
            return cached[0]
    acc = fbs.store().data["accounts"].get(uid, {})
    tok = ""
    if _token_getter:
        tok = _token_getter(uid)
    elif acc.get("browser"):
        from ..facebook.browser import worker
        tok = worker().ads_token(f"fb_{uid}")
    elif acc.get("app_id"):
        tok = {"token": fbs.store().account_secrets(uid)[2]}
    if isinstance(tok, str):
        tok = {"token": tok}
    if not tok or not tok.get("token"):
        raise RuntimeError("Tài khoản này chưa có quyền đọc quảng cáo")
    with _lock:
        _tokens[uid] = (tok, time.time())
    _sess_save()
    return tok


def api_for(uid: str) -> AdsAPI:
    s = _token_for(uid)
    if _api_factory is not AdsAPI:
        return _api_factory(s["token"])
    if s.get("cookie"):
        return AdsAPI(s["token"], session_transport(s["cookie"], s.get("ua", "")), s.get("graph") or BASE)
    return AdsAPI(s["token"])


def _call(uid: str, fn):
    """Gọi API; mã hết hạn (lỗi 190) → lấy mã mới 1 lần rồi gọi lại."""
    try:
        return fn(api_for(uid))
    except GraphError as e:
        if e.code not in (1, 2, 190, 102):           # mã hết hạn/phiên đổi → lấy lại quyền 1 lần
            raise
        _token_for(uid, fresh=True)
        try:
            return fn(api_for(uid))
        except GraphError as e2:
            raise GraphError(f"{e2} – mở Trình quản lý quảng cáo một lần bằng 'Hiện trình duyệt' ở Acc FB "
                             f"(đăng nhập/xác minh nếu Facebook hỏi) rồi bấm Kết nối lại", e2.code) from e2


def owner(act: str) -> str:
    _ensure_sess()
    uid = _act_owner.get(act)
    if not uid:
        accounts()
        uid = _act_owner.get(act)
    if not uid:
        raise KeyError(f"Không thấy tài khoản quảng cáo {act}")
    return uid


# ---------------------------------------------------------------- đọc
def accounts() -> list[dict]:
    out, errors = [], []
    for acc in fbs.store().data["accounts"].values():
        try:
            rows = _call(acc["id"], lambda a: a.ad_accounts())
        except Exception as e:  # noqa: BLE001
            errors.append(f"{acc.get('name')}: {e}")
            continue
        for r in rows:
            if r["id"] in _act_owner and any(x["id"] == r["id"] for x in out):
                continue
            _act_owner[r["id"]] = acc["id"]
            out.append({**r, "fb_account": acc.get("name"), "fb_uid": acc["id"]})
    if errors and not out:
        raise RuntimeError("; ".join(errors))
    with _lock:
        d = load()
        d["accounts_cache"] = out
        save(d)
    _sess_save()
    return out


def objects(act: str, level: str, preset: str, currency: str) -> list[dict]:
    return _call(owner(act), lambda a: a.objects(act, level, preset, currency))


def set_status(act: str, obj_id: str, active: bool) -> dict:
    res = _call(owner(act), lambda a: a.set_status(obj_id, active))
    event(f"{'Bật' if active else 'Tắt'} {obj_id} ({act})")
    return res


def set_budget(act: str, obj_id: str, amount: float, currency: str) -> dict:
    if amount <= 0:
        raise ValueError("Ngân sách phải lớn hơn 0")
    res = _call(owner(act), lambda a: a.set_daily_budget(obj_id, amount, currency))
    event(f"Đổi ngân sách ngày {obj_id} → {amount:,.0f} {currency}")
    return res


def page_videos(page_id: str) -> list[dict]:
    st = fbs.store()
    page = st.data["pages"].get(page_id) or {}
    uid = page.get("browser_account") or page.get("account_id")
    ptok = st.page_token(page_id) if page.get("token") else ""
    return _call(uid, lambda a: a.page_videos(page_id, ptok))


def create_ad(act: str, page_id: str, video: dict, **kw) -> dict:
    res = _call(owner(act), lambda a: a.create_message_ad(act, page_id, video, **kw))
    with _lock:
        d = load()
        d["created"] = (d["created"] + [{"time": fmt_vn(now_vn()), "act": act, "page_id": page_id,
                                         "video": video.get("id"), "name": kw.get("name"), **res}])[-200:]
        save(d)
    event(f"Tạo QC tin nhắn '{kw.get('name')}' ({act}) – {'đang chạy' if res['status'] == 'ACTIVE' else 'tạm dừng chờ bật'}")
    return res


def export_sheet(act_name: str, level: str, preset: str, rows: list[dict], user: str = "") -> str:
    from ..sheets.schema import ADS
    lv = {"campaigns": "Chiến dịch", "adsets": "Nhóm QC", "ads": "Quảng cáo"}[level]
    day = now_vn().strftime("%Y-%m-%d")
    recs = [{"ID dòng": f"{day}|{preset}|{level}|{r['id']}", "Ngày xuất": fmt_vn(now_vn()), "Người xuất": user,
             "Khoảng thời gian": PRESETS.get(preset, preset), "Tài khoản QC": act_name, "Cấp": lv, "Tên": r["name"],
             "Trạng thái": r.get("status_vi"), "Ngân sách ngày": r.get("daily_budget"), "Chi tiêu": r.get("spend"),
             "Hiển thị": r.get("impressions"), "CPM": r.get("cpm"), "CTR (%)": round(r.get("ctr") or 0, 2),
             "Lượt nhấp": r.get("clicks"), "Tin nhắn": r.get("messages"), "Giá mỗi tin nhắn": r.get("cost_per_message"),
             "Đơn mua": r.get("purchases"), "Giá mỗi đơn": r.get("cost_per_purchase"), "ID": r["id"]} for r in rows]
    return fbs.append_rows(ADS, recs)


# ---------------------------------------------------------------- cảnh báo tự động
def check_alerts(now=None) -> list[str]:
    """Quét QC đang chạy hôm nay theo ngưỡng; bật 'tự tắt' thì tạm dừng QC vượt ngưỡng."""
    d = load()
    a = d["alerts"]
    found = []
    for act in a.get("accounts") or []:
        try:
            uid = owner(act["id"])
            rows = _call(uid, lambda api: api.objects(act["id"], "ads", "today", act.get("currency", "VND")))
        except Exception as e:  # noqa: BLE001
            event(f"Cảnh báo QC: không đọc được {act.get('name')}: {e}", "LỖI")
            continue
        total = sum(r["spend"] for r in rows)
        if a.get("max_daily_spend") and total > a["max_daily_spend"]:
            found.append(f"{act.get('name')}: đã tiêu {total:,.0f} hôm nay, vượt {a['max_daily_spend']:,.0f}")
        for r in rows:
            if r["effective_status"] != "ACTIVE":
                continue
            why = ""
            cpm_msg = a.get("max_cost_per_message") or 0
            if cpm_msg and r["messages"] and r["cost_per_message"] > cpm_msg:
                why = f"giá mỗi tin nhắn {r['cost_per_message']:,.0f} > {cpm_msg:,.0f}"
            elif a.get("no_message_spend") and not r["messages"] and r["spend"] >= a["no_message_spend"]:
                why = f"đã tiêu {r['spend']:,.0f} mà chưa có tin nhắn"
            if not why:
                continue
            msg = f"{act.get('name')} · {r['name']}: {why}"
            if a.get("auto_pause"):
                try:
                    _call(uid, lambda api: api.set_status(r["id"], False))
                    msg += " → ĐÃ TỰ TẮT"
                except Exception as e:  # noqa: BLE001
                    msg += f" → tắt không được: {e}"
            found.append(msg)
    for m in found:
        event(m, "CẢNH BÁO")
    with _lock:
        d = load()
        d["last_check"] = fmt_vn(now_vn())
        save(d)
    return found


def start_alerts():
    def loop():
        last = 0.0
        while True:
            time.sleep(60)
            a = load()["alerts"]
            if not a.get("enabled") or not a.get("accounts"):
                continue
            if time.time() - last < max(10, int(a.get("interval_min") or 30)) * 60:
                continue
            last = time.time()
            try:
                check_alerts()
            except Exception as e:  # noqa: BLE001
                event(f"Cảnh báo QC lỗi: {e}", "LỖI")
    threading.Thread(target=loop, daemon=True, name="ads-alerts").start()
