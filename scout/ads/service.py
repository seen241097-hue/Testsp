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
from .. import license
from ..util import fmt_vn, now_vn
from ..facebook.graph import BASE
from .api import PRESETS, STATUS_VI, AdsAPI, session_transport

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
        d["accounts_at"] = time.time()
        save(d)
    _sess_save()
    return out


# Facebook giới hạn số lần đọc số liệu (lỗi 4 / 17 / 32 / 613 / 80000…): dùng lại số liệu vừa đọc, tạm nghỉ rồi đọc lại
CACHE_S = 5 * 60          # mở lại cùng 1 bảng trong 5 phút → dùng số vừa đọc
FORCE_S = 45              # bấm Làm mới liên tục → tối đa 45 giây mới hỏi Facebook 1 lần
COOL_S = 5 * 60           # bị giới hạn → nghỉ 5 phút; bị tiếp thì nghỉ gấp đôi, tối đa 40 phút
COOL_MAX = 40 * 60
KEEP_S = 3 * 86400        # số liệu lưu trên máy giữ tối đa 3 ngày
_obj_cache: dict[tuple, tuple[float, list]] = {}
_cool: dict[str, float] = {}
_strikes: dict[str, int] = {}
_read_locks: dict[str, threading.Lock] = {}
_disk = {"dir": None}


def is_limit(e: Exception) -> bool:
    c = getattr(e, "code", None)
    return c in (4, 17, 32, 613) or (isinstance(c, int) and 80000 <= c <= 80014) or "request limit" in str(e).lower()


class Limited(RuntimeError):
    pass


def _cool_keys(act: str) -> list[str]:
    uid = _act_owner.get(act)
    return [act] + ([f"fb:{uid}"] if uid else [])


def cool_left(act: str) -> int:
    """Còn phải nghỉ bao nhiêu giây (0 = đọc được)."""
    return max(0, int(max(_cool.get(k, 0) for k in _cool_keys(act)) - time.time()))


def _limited_msg(act: str) -> str:
    return (f"Facebook đang tạm giới hạn số lần đọc số liệu của tài khoản này (gọi quá nhiều trong thời gian ngắn). "
            f"App tự nghỉ và đọc lại sau khoảng {cool_left(act) // 60 + 1} phút")


def _hit_limit(act: str, e: Exception):
    """Lỗi 4/17/32 tính chung cho cả tài khoản Facebook → mọi TKQC của tài khoản đó cùng nghỉ; lỗi khác chỉ nghỉ TKQC này."""
    keys = _cool_keys(act)
    k = keys[-1] if getattr(e, "code", None) in (4, 17, 32) else act
    n = _strikes[k] = _strikes.get(k, 0) + 1
    wait = min(COOL_MAX, COOL_S * 2 ** (n - 1))
    _cool[k] = time.time() + wait
    event(f"Facebook giới hạn đọc số liệu {act} – nghỉ {wait // 60} phút", "LỖI")


def _stamp(t: float) -> str:
    lt = time.localtime(t)
    return time.strftime("%H:%M" if time.strftime("%Y%m%d", lt) == time.strftime("%Y%m%d") else "%H:%M %d/%m", lt)


def _usable(key: tuple, at: float) -> bool:
    """Số "Hôm nay"/"Hôm qua"… đọc từ ngày khác thì không còn đúng nghĩa → bỏ."""
    from datetime import datetime
    if time.time() - at > KEEP_S:
        return False
    if key[0] == "obj" and key[3] != "maximum":
        n = now_vn()
        return datetime.fromtimestamp(at, n.tzinfo).date() == n.date()
    return True


def _cached_read(key: tuple, act: str, fn, force: bool = False):
    """Trả về (dữ liệu, giờ đọc nếu là số cũ do đang bị giới hạn | '')."""
    with _lock:
        lk = _read_locks.setdefault(act, threading.Lock())
    with lk:                                          # nhiều cửa sổ/cảnh báo cùng hỏi 1 tài khoản → lần lượt, dùng chung kết quả
        hit = _obj_cache.get(key)
        if hit and not _usable(key, hit[0]):
            hit = None
        if hit and time.time() - hit[0] < (FORCE_S if force else CACHE_S):
            return hit[1], ""
        if cool_left(act):
            if hit:
                return hit[1], _stamp(hit[0])
            raise Limited(_limited_msg(act))
        try:
            data = fn()
        except Exception as e:  # noqa: BLE001
            if not is_limit(e):
                raise
            _hit_limit(act, e)
            if hit:
                return hit[1], _stamp(hit[0])
            raise Limited(_limited_msg(act)) from e
        for k in _cool_keys(act):
            _strikes.pop(k, None)
        with _lock:
            _obj_cache[key] = (time.time(), data)
            if len(_obj_cache) > 300:
                for k in sorted(_obj_cache, key=lambda k: _obj_cache[k][0])[:100]:
                    _obj_cache.pop(k, None)
        return data, ""


def _disk_load():
    """Nạp số liệu lần trước (mở lại app hay lên bản mới vẫn có số để xem, đỡ phải hỏi Facebook)."""
    p = data_dir() / "ads_cache.json"
    if _disk["dir"] == p:
        return
    _disk["dir"] = p
    try:
        rows = json.loads(p.read_text(encoding="utf-8"))
        with _lock:
            for key, at, data in rows:
                if _usable(tuple(key), at):
                    _obj_cache.setdefault(tuple(key), (at, data))
    except (OSError, ValueError, TypeError, IndexError):
        pass


def _disk_save():
    with _lock:
        rows = sorted(((list(k), at, data) for k, (at, data) in _obj_cache.items() if k[0] == "obj"), key=lambda x: -x[1])[:40]
        try:
            p = data_dir() / "ads_cache.json"
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            tmp.replace(p)
        except (OSError, TypeError):
            pass


def _patch_cached(obj_id: str, **kw):
    """Vừa đổi trên Facebook → sửa luôn trong số liệu đang giữ, khỏi đọc lại."""
    with _lock:
        for key, (_, data) in _obj_cache.items():
            if key[0] == "obj":
                for r in data:
                    if r.get("id") == obj_id:
                        r.update(kw)


def objects(act: str, level: str, preset: str, currency: str) -> list[dict]:
    return objects_ex(act, level, preset, currency)[0]


def objects_ex(act: str, level: str, preset: str, currency: str, force: bool = False):
    _disk_load()
    key = ("obj", act, level, preset)
    before = _obj_cache.get(key)
    res = _cached_read(key, act, lambda: _call(owner(act), lambda a: a.objects(act, level, preset, currency)), force)
    if _obj_cache.get(key) is not before:
        _disk_save()
    return res


def daily(act: str, since: str, until: str, ids=None, level: str = "campaigns") -> list[dict]:
    """Từng ngày trong khoảng; ngày không chi tiêu vẫn có dòng (số 0)."""
    from datetime import date, timedelta
    d0, d1 = date.fromisoformat(since), date.fromisoformat(until)
    if d1 < d0:
        d0, d1 = d1, d0
    if (d1 - d0).days > 92:
        raise ValueError("Chọn tối đa 93 ngày")
    data, _ = _cached_read(("day", act, d0.isoformat(), d1.isoformat(), tuple(ids or ()), level), act,
                           lambda: _call(owner(act), lambda a: a.daily(act, d0.isoformat(), d1.isoformat(), ids, level)))
    rows = {r["date"]: r for r in data}
    from .api import parse_insights
    out, d = [], d0
    while d <= d1:
        out.append(rows.get(d.isoformat()) or {"date": d.isoformat(), **parse_insights({})})
        d += timedelta(days=1)
    return out


def ad_rows(act: str, since: str, until: str):
    """(số liệu từng quảng cáo trong khoảng ngày, giờ đọc nếu là số cũ do Facebook đang giới hạn)."""
    return _cached_read(("rep", act, since, until), act, lambda: _call(owner(act), lambda a: a.ad_rows(act, since, until)), True)


def set_status(act: str, obj_id: str, active: bool) -> dict:
    res = _call(owner(act), lambda a: a.set_status(obj_id, active))
    st = "ACTIVE" if active else "PAUSED"
    _patch_cached(obj_id, status=st, effective_status=st, status_vi=STATUS_VI[st])
    event(f"{'Bật' if active else 'Tắt'} {obj_id} ({act})")
    return res


# ---------------------------------------------------------------- hẹn giờ bật/tắt
SCHED_LATE_H = 12        # app mở muộn quá 12 giờ so với giờ hẹn → bỏ, không bật/tắt nữa


def add_schedules(act: str, items: list[dict], op: str, at: str, by: str = "", level: str = "campaigns") -> list[dict]:
    """Hẹn bật ('on') hoặc tắt ('off') nhiều mục lúc `at` (YYYY-MM-DD HH:MM, giờ Việt Nam). App phải đang mở lúc đó."""
    import uuid
    from datetime import datetime
    if op not in ("on", "off"):
        raise ValueError("Thao tác không hợp lệ")
    try:
        t = datetime.strptime(at.replace("T", " ")[:16], "%Y-%m-%d %H:%M")
    except ValueError as e:
        raise ValueError("Ngày giờ hẹn không hợp lệ") from e
    if t.strftime("%Y-%m-%d %H:%M") <= now_vn().strftime("%Y-%m-%d %H:%M"):
        raise ValueError("Giờ hẹn phải ở tương lai")
    if not items:
        raise ValueError("Chưa chọn mục nào")
    out = []
    with _lock:
        d = load()
        lst = d.setdefault("schedules", [])
        for it in items[:200]:
            oid = str(it.get("id") or "")
            if not oid:
                continue
            for x in lst:                                  # 1 mục chỉ giữ 1 lịch chờ cùng loại
                if x["obj"] == oid and x["op"] == op and x["st"] == "wait":
                    x["st"], x["note"] = "cancel", "Thay bằng lịch mới"
            sc = {"sid": uuid.uuid4().hex[:10], "act": act, "obj": oid, "name": str(it.get("name") or oid)[:200],
                  "level": level, "op": op, "at": t.strftime("%Y-%m-%d %H:%M"), "st": "wait", "note": "", "by": by,
                  "created": fmt_vn(now_vn())}
            lst.append(sc)
            out.append(sc)
        d["schedules"] = lst[-500:]
        save(d)
    event(f"Hẹn {'BẬT' if op == 'on' else 'TẮT'} {len(out)} mục lúc {t:%H:%M %d/%m}" + (f" ({by})" if by else ""))
    return out


def cancel_schedule(sids: list[str]) -> int:
    n = 0
    with _lock:
        d = load()
        for x in d.get("schedules") or []:
            if x["sid"] in sids and x["st"] == "wait":
                x["st"], x["note"] = "cancel", "Đã huỷ"
                n += 1
        save(d)
    return n


def schedules(limit: int = 200) -> list[dict]:
    lst = load().get("schedules") or []
    wait = [x for x in lst if x["st"] == "wait"]
    rest = [x for x in lst if x["st"] != "wait"][-max(0, limit - len(wait)):]
    return sorted(wait, key=lambda x: x["at"]) + rest[::-1]


def run_schedules(now=None) -> int:
    """Tới giờ hẹn → bật/tắt trên Facebook; báo Telegram kết quả."""
    from datetime import datetime, timedelta
    import html as _h
    now = now or now_vn()
    hm = now.strftime("%Y-%m-%d %H:%M")
    due = [x for x in load().get("schedules") or [] if x["st"] == "wait" and x["at"] <= hm]
    done = 0
    for x in due:
        late = now.replace(tzinfo=None) - datetime.strptime(x["at"], "%Y-%m-%d %H:%M") > timedelta(hours=SCHED_LATE_H)
        st, note = "done", ""
        if late:
            st, note = "skip", f"App tắt lúc tới giờ, mở lại trễ hơn {SCHED_LATE_H} giờ nên không {('bật' if x['op'] == 'on' else 'tắt')} nữa"
        else:
            try:
                set_status(x["act"], x["obj"], x["op"] == "on")
                done += 1
            except Exception as e:  # noqa: BLE001
                st, note = "error", str(e)[:300]
        with _lock:
            d = load()
            for y in d.get("schedules") or []:
                if y["sid"] == x["sid"]:
                    y.update(st=st, note=note, ran=fmt_vn(now))
            save(d)
        verb = "Bật" if x["op"] == "on" else "Tắt"
        icon = {"done": "✅", "error": "❌", "skip": "⏭"}[st]
        event(f"Hẹn giờ: {verb} {x['name']} – " + ({"done": "xong", "error": f"lỗi: {note}", "skip": note}[st]),
              "LỖI" if st == "error" else "")
        _send_tg(f"{icon} <b>Hẹn giờ {verb.lower()} quảng cáo</b>\n🎯 {_h.escape(x['name'])}\n⏰ {x['at'][11:]} {x['at'][8:10]}/{x['at'][5:7]}"
                 + (f"\n❗ {_h.escape(note)}" if note else ""))
    return done


def set_budget(act: str, obj_id: str, amount: float, currency: str) -> dict:
    if amount <= 0:
        raise ValueError("Ngân sách phải lớn hơn 0")
    res = _call(owner(act), lambda a: a.set_daily_budget(obj_id, amount, currency))
    _patch_cached(obj_id, daily_budget=float(amount))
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
RULE_KEYS = ("max_cost_per_message", "no_message_spend", "max_cost_per_purchase", "no_purchase_spend",
             "max_cost_per_registration", "no_registration_spend", "max_spend_day", "max_ad_spend", "min_ctr", "max_cpm", "min_impr")


def _num(v) -> float:
    try:
        return max(0.0, float(v or 0))
    except (TypeError, ValueError):
        return 0.0


def clean_rules(rules) -> list[dict]:
    out = []
    for r in (rules or [])[:40]:
        r = r or {}
        x = {"name": str(r.get("name") or "").strip()[:60], "group": str(r.get("group") or "").strip()[:60],
             "accounts": [str(a) for a in (r.get("accounts") or [])][:60], "on": bool(r.get("on", True)),
             "auto_pause": bool(r.get("auto_pause")), "telegram": bool(r.get("telegram", True))}
        for k in RULE_KEYS:
            x[k] = _num(r.get(k))
        x["name"] = x["name"] or (f"Nhóm {x['group']}" if x["group"] else "Quy tắc")
        out.append(x)
    return out


def clean_groups(groups) -> list[dict]:
    """Nhóm chiến dịch: ids = chiến dịch người dùng tick chọn (mỗi chiến dịch chỉ thuộc 1 nhóm tick), kw = tên có chứa chữ."""
    out, used = [], set()
    for g in (groups or [])[:60]:
        g = g or {}
        name = str(g.get("name", "")).strip()[:60]
        kw = [str(k).strip()[:80] for k in (g.get("kw") or []) if str(k).strip()][:20]
        ids = [i for i in dict.fromkeys(str(x)[:40] for x in (g.get("ids") or []) if str(x).strip()) if i not in used][:500]
        cols = [str(c)[:40] for c in (g.get("cols") or [])][:30]
        if name and (kw or ids) and name not in {x["name"] for x in out}:
            used.update(ids)
            out.append({"name": name, "kw": kw, **({"ids": ids} if ids else {}), **({"cols": cols} if cols else {})})
    return out


def in_group(row: dict, g: dict) -> bool:
    ids = g.get("ids") or []
    return str(row.get("campaign_id") or row.get("id") or "") in ids or _match(row, g.get("kw") or [])


def _match(row: dict, kws: list[str]) -> bool:
    t = (str(row.get("name", "")) + " " + str(row.get("campaign_name", ""))).lower()
    return any(k.lower() in t for k in kws)


def _send_tg(text: str, buttons=None):
    try:
        tg = fbs.telegram()
        if tg.linked() and tg.S.get("tg_ads", True):
            tg.notify("raw", {"text": text, "buttons": buttons or []})
    except Exception:  # noqa: BLE001
        pass


def check_alerts(now=None) -> list[str]:
    """Quét QC đang chạy hôm nay theo ngưỡng chung + quy tắc riêng từng nhóm chiến dịch.
    Bật 'tự tắt' thì tạm dừng QC vượt ngưỡng. Cảnh báo mới (mỗi QC/lý do 1 lần mỗi ngày) gửi về Telegram."""
    import html as _h
    d = load()
    a = d["alerts"]
    groups = {g["name"]: g for g in d.get("groups") or []}
    rules = [r for r in clean_rules(a.get("rules")) if r["on"]]
    general = {"name": "Chung", "group": "", "accounts": [], "auto_pause": a.get("auto_pause"), "telegram": True,
               "max_cost_per_message": a.get("max_cost_per_message") or 0, "no_message_spend": a.get("no_message_spend") or 0,
               "max_spend_day": 0, "max_ad_spend": 0, "min_ctr": 0, "max_cpm": 0, "min_impr": 0}
    today = (now or now_vn()).strftime("%Y-%m-%d")
    sent = {k: v for k, v in (d.get("alert_sent") or {}).items() if v == today}
    found, tg_out = [], []
    data = {}                                        # act → (uid, rows)
    for act in a.get("accounts") or []:
        try:
            uid = owner(act["id"])
            rows, old = objects_ex(act["id"], "ads", "today", act.get("currency", "VND"))
            if old:
                continue                                  # số cũ do bị giới hạn: không cảnh báo/tự tắt theo số cũ
            data[act["id"]] = (uid, rows, act)
        except Limited:
            continue                                      # đang bị giới hạn, lượt sau xét
        except Exception as e:  # noqa: BLE001
            event(f"Cảnh báo QC: không đọc được {act.get('name')}: {e}", "LỖI")
            continue
        time.sleep(1.5)                                   # giãn các lần đọc giữa nhiều tài khoản
        total = sum(r["spend"] for r in rows)
        if a.get("max_daily_spend") and total > a["max_daily_spend"]:
            m = f"{act.get('name')}: đã tiêu {total:,.0f} hôm nay, vượt {a['max_daily_spend']:,.0f}"
            found.append(m)
            if f"acct|{act['id']}" not in sent:
                sent[f"acct|{act['id']}"] = today
                tg_out.append((f"💸 <b>Tài khoản QC tiêu vượt ngưỡng</b>\n🏦 {_h.escape(act.get('name') or '')}\n"
                               f"Đã tiêu <b>{total:,.0f}</b> hôm nay (ngưỡng {a['max_daily_spend']:,.0f})", []))

    def pause(uid, act_id, r):
        try:
            _call(uid, lambda api: api.set_status(r["id"], False))
            return " → ĐÃ TỰ TẮT"
        except Exception as e:  # noqa: BLE001
            return f" → tắt không được: {e}"

    for rule in [general, *rules]:
        grp = groups.get(rule["group"]) if rule["group"] else None
        if rule["group"] and not grp:
            continue                                  # nhóm đã bị xoá
        scope = [x for x in data if not rule["accounts"] or x in rule["accounts"]]
        tag = "" if rule is general else f"[{rule['name']}] "
        gtotal, glist = 0.0, []
        for act_id in scope:
            uid, rows, act = data[act_id]
            for r in rows:
                if grp is not None and not in_group(r, grp):
                    continue
                gtotal += r["spend"]
                if r["effective_status"] != "ACTIVE":
                    continue
                glist.append((uid, act_id, r))
                why, kind = "", ""
                cpmsg = rule["max_cost_per_message"]
                if cpmsg and r["messages"] and r["cost_per_message"] > cpmsg:
                    why, kind = f"giá mỗi tin nhắn {r['cost_per_message']:,.0f} > {cpmsg:,.0f}", "cpmsg"
                elif rule["no_message_spend"] and not r["messages"] and r["spend"] >= rule["no_message_spend"]:
                    why, kind = f"đã tiêu {r['spend']:,.0f} mà chưa có tin nhắn", "nomsg"
                elif rule.get("max_cost_per_purchase") and r.get("purchases") and (r.get("cost_per_purchase") or 0) > rule["max_cost_per_purchase"]:
                    why, kind = f"giá mỗi lượt mua {r['cost_per_purchase']:,.0f} > {rule['max_cost_per_purchase']:,.0f}", "cppur"
                elif rule.get("no_purchase_spend") and not r.get("purchases") and r["spend"] >= rule["no_purchase_spend"]:
                    why, kind = f"đã tiêu {r['spend']:,.0f} mà chưa có lượt mua", "nopur"
                elif rule.get("max_cost_per_registration") and r.get("registrations") \
                        and (r.get("cost_per_registration") or 0) > rule["max_cost_per_registration"]:
                    why, kind = (f"giá mỗi lượt hoàn tất đăng ký {r['cost_per_registration']:,.0f} > "
                                 f"{rule['max_cost_per_registration']:,.0f}"), "cpreg"
                elif rule.get("no_registration_spend") and not r.get("registrations") and r["spend"] >= rule["no_registration_spend"]:
                    why, kind = f"đã tiêu {r['spend']:,.0f} mà chưa có lượt hoàn tất đăng ký", "noreg"
                elif rule["max_ad_spend"] and r["spend"] > rule["max_ad_spend"]:
                    why, kind = f"1 quảng cáo đã tiêu {r['spend']:,.0f} > {rule['max_ad_spend']:,.0f} hôm nay", "adspend"
                elif rule["max_cpm"] and r.get("impressions", 0) >= 1000 and (r.get("cpm") or 0) > rule["max_cpm"]:
                    why, kind = f"CPM {r['cpm']:,.0f} > {rule['max_cpm']:,.0f}", "cpm"
                elif rule["min_ctr"] and r.get("impressions", 0) >= max(1000, rule["min_impr"]) \
                        and (r.get("ctr") or 0) < rule["min_ctr"]:
                    why, kind = f"CTR {float(r.get('ctr') or 0):.2f}% < {rule['min_ctr']:.2f}%", "ctr"
                if not why:
                    continue
                key = f"{rule['name']}|{r['id']}|{kind}"
                if key in sent and rule["auto_pause"]:
                    continue                          # đã xử lý hôm nay
                msg = f"{tag}{act.get('name')} · {r['name']}: {why}"
                if rule["auto_pause"]:
                    msg += pause(uid, act_id, r)
                found.append(msg)
                if key not in sent:
                    sent[key] = today
                    if rule["telegram"]:
                        btn = [] if "ĐÃ TỰ TẮT" in msg else [[{"text": "⏸ Tắt quảng cáo này", "callback_data": f"ap:{act_id}|{r['id']}"[:64]}]]
                        tg_out.append(((f"⚠️ <b>Cảnh báo QC</b>{' · ' + _h.escape(rule['name']) if tag else ''}\n"
                                        f"🏦 {_h.escape(act.get('name') or '')}\n📣 {_h.escape(r.get('campaign_name') or '')}"
                                        f"\n🎯 {_h.escape(r['name'])}\n❗ {_h.escape(why)}"
                                        + ("\n⏸ <b>Đã tự tắt</b>" if "ĐÃ TỰ TẮT" in msg else "")), btn))
        if rule is not general and rule["max_spend_day"] and gtotal > rule["max_spend_day"]:
            msg = f"{tag}cả nhóm đã tiêu {gtotal:,.0f} hôm nay, vượt {rule['max_spend_day']:,.0f}"
            key = f"{rule['name']}|group|spend"
            if rule["auto_pause"] and key not in sent:
                n = sum(1 for uid, act_id, r in glist if "ĐÃ TỰ TẮT" in pause(uid, act_id, r))
                msg += f" → ĐÃ TỰ TẮT {n} quảng cáo đang chạy của nhóm"
            found.append(msg)
            if key not in sent:
                sent[key] = today
                if rule["telegram"]:
                    tg_out.append((f"💸 <b>Nhóm {_h.escape(rule['name'])} tiêu vượt ngưỡng</b>\n❗ {_h.escape(msg[len(tag):])}", []))
    for m in found:
        event(m, "CẢNH BÁO")
    for text, btn in tg_out[:30]:
        _send_tg(text, btn)
    if len(tg_out) > 30:
        _send_tg(f"… và {len(tg_out) - 30} cảnh báo khác – xem trong app (Trình quản lý QC → Cảnh báo)")
    with _lock:
        d = load()
        d["last_check"] = fmt_vn(now_vn())
        d["alert_sent"] = sent
        save(d)
    return found


def start_alerts():
    def loop():
        last = 0.0
        while True:
            time.sleep(30)
            if not license.active():
                continue
            try:
                run_schedules()
            except Exception as e:  # noqa: BLE001
                event(f"Hẹn giờ bật/tắt QC lỗi: {e}", "LỖI")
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
