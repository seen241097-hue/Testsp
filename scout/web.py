"""Giao diện ứng dụng (chỉ dùng thư viện chuẩn) – chạy cục bộ tại http://127.0.0.1:8765"""
from __future__ import annotations

import json
import os
import re

from . import auth as _auth
import subprocess
import time
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__
from . import ai
from .config import apply_economy, load_config, save_env, sync_env, with_overrides
from .history import FILE_NAME as HISTORY_FILE
from .paths import data_dir, ensure_user_files
from .history import History
from .pipeline import RunLog, safe_run, with_retry
from . import adlibrary, applock, edition, pancake_chat_ui, shopee_ui, videosearch
from . import license as lic
from . import updates
from .providers.apify import Cancelled

COND_KEYS = ["width_min_cm", "width_max_cm", "price_unit", "price_min", "price_max", "compartments_min", "compartments_max",
             "materials"]


def COND_FILE() -> Path:  # noqa: N802
    return data_dir() / "dieu_kien.json"


def _saved_conditions(cfg: dict) -> dict:
    try:
        return json.loads(COND_FILE().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return dict(cfg.get("conditions") or {})


FB_BUSY: dict = {}
FB_LOCK = threading.Lock()


def _fb_bg(label: str, fn, *args):
    """Chạy việc Facebook (AI xem video, tải video lên) ở luồng nền."""
    def run():
        try:
            fn(*args)
        except Exception as e:  # noqa: BLE001
            from .facebook import service as fbs
            fbs.poster()._event(f"{label}: {type(e).__name__}: {e}", "LỖI")
        finally:
            with FB_LOCK:
                FB_BUSY.pop(label, None)
    with FB_LOCK:
        if label in FB_BUSY:
            return False
        FB_BUSY[label] = time.time()
    threading.Thread(target=run, daemon=True).start()
    return True


from .agents.openai_client import OpenAIError as OpenAIErrorAlias  # noqa: E402


def _writer_status() -> dict:
    try:
        from .facebook import service as fbs
        w = fbs.poster().writer
        return w.status() if hasattr(w, "status") else {}
    except Exception:  # noqa: BLE001
        return {}


def _busy_msg() -> str:
    with FB_LOCK:
        jobs = sorted(FB_BUSY.items(), key=lambda kv: kv[1])
    if not jobs:
        return "Việc này vừa chạy xong, bấm lại lần nữa."
    now = time.time()
    names = ", ".join(f"“{k}” ({int((now - t) // 60)} phút)" for k, t in jobs[:3])
    return ("App đang chạy " + names + ". Chờ việc đó xong (xem mục Tiến trình) rồi bấm lại "
            "– để tránh đăng trùng, mỗi lúc chỉ chạy 1 đợt.")


def _fb_note(res, label):
    from .facebook import service as fbs
    extra = (f": {res.get('account', '')} · {res.get('pages', '')} Page ({res.get('new_pages', 0)} mới)"
             + (f" · {res['detail']}" if res.get("detail") else "")) if isinstance(res, dict) else ""
    fbs.poster()._event(label + extra)


def _fb_note_text(label, res):
    from .facebook import service as fbs
    fbs.poster()._event(f"{label}: {res.get('monetized', 0)} Page bật kiếm tiền, {res.get('not', 0)} Page không, "
                        f"{res.get('unknown', 0)} Page chưa đọc được (thiếu mã Page – quét lại Page hoặc đánh dấu tay)")


def _safe(fn, *a):
    try:
        fn(*a)
    except Exception as e:  # noqa: BLE001
        from .facebook import service as fbs
        fbs.poster()._event(f"{type(e).__name__}: {e}", "LỖI")


def _fb_payload():
    from .facebook import service as fbs
    from .facebook.store import ST_APPROVED, ST_DONE, ST_ERROR, ST_REVIEW, ST_WRITING
    st = fbs.store()
    pages = st.public_pages()
    names_by_page, names_any = {}, set()
    for entries in st.data["posted"].values():
        for e in entries:
            names_by_page.setdefault(e.get("page_id"), set()).add(e.get("file"))
            names_any.add(e.get("file"))
    for q in st.data["queue"]:
        if q["status"] != "Lỗi":
            names_by_page.setdefault(q["page_id"], set()).add(q["file"])
            names_any.add(q["file"])
    cross = st.data["settings"].get("no_cross_page_dupes", True)
    daily = st.daily_dir() if st.data["settings"].get("daily_on") else None
    for p in pages:
        src, rec, why = st.source_folder(st.data["pages"][p["id"]])
        p.update(fbs.folder_stats(str(src) if src else "", rec,
                                  skip=names_any if cross else names_by_page.get(p["id"], set())))
        p["src_folder"], p["src_note"], p["rights_eff"] = str(src or ""), why, st.rights_ok(p)
        p["messenger"] = f"https://m.me/{p.get('username') or p['id']}"
    from .util import now_vn
    today, month = now_vn().strftime("%Y-%m-%d"), now_vn().strftime("%Y-%m")
    posted = [e for entries in st.data["posted"].values() for e in entries]
    for p in pages:
        p["posted_today"] = sum(1 for e in posted if e.get("page_id") == p["id"] and e.get("at", "").startswith(today))
        p["pending"] = sum(1 for q in st.data["queue"] if q["page_id"] == p["id"] and q["status"] in (ST_REVIEW, ST_APPROVED))
    q = sorted(st.data["queue"], key=lambda x: x.get("created", ""), reverse=True)[:500]
    names = {p["id"]: p.get("name", "") for p in pages}
    pmap = {p["id"]: p for p in pages}
    kpi = {}
    for e in posted:
        who = e.get("poster") or pmap.get(e.get("page_id"), {}).get("poster") or e.get("by") or "(chưa gán)"
        k = kpi.setdefault(who, {"name": who, "today": 0, "month": 0, "total": 0, "pages": set()})
        k["total"] += 1
        k["today"] += e.get("at", "").startswith(today)
        k["month"] += e.get("at", "").startswith(month)
        k["pages"].add(e.get("page_id"))
    kpi_rows = sorted(({**v, "pages": len(v["pages"])} for v in kpi.values()), key=lambda x: -x["month"])
    b = st.data.get("batch") or {}
    bitems = [st.get_item(i) for i in b.get("items", [])]
    bitems = [i for i in bitems if i]
    from .facebook import browser as fbb
    with FB_LOCK:
        busy = sorted(FB_BUSY)
    return {"accounts": st.public_accounts(), "pages": pages,
            "queue": [{**it, "page_name": names.get(it["page_id"], it["page_id"])} for it in q],
            "events": list(reversed(fbs.poster().events[-80:])), "busy": busy, "settings": {k: v for k, v in st.data["settings"].items() if not k.startswith("tg_")},
            "staff": st.data["staff"], "groups": st.data["groups"], "kpi": kpi_rows,
            "daily": {**st.daily_status(), "dir": str(daily or ""), "today": now_vn().strftime("%d-%m-%Y"),
                      "videos": fbs.folder_stats(str(daily), False)["videos"] if daily else 0},
            "batch": {"started": b.get("started", ""), "by": b.get("by", ""), "total": len(bitems), "kind": b.get("kind", "dang"),
                      "items": [i["id"] for i in bitems],
                      "done": sum(1 for i in bitems if i["status"] in (ST_DONE, "Đã hẹn trên Facebook")),
                      "error": sum(1 for i in bitems if i["status"] == ST_ERROR),
                      "running": sum(1 for i in bitems if i["status"] in ("Đang đăng", ST_WRITING)),
                      "waiting": sum(1 for i in bitems if i["status"] in (ST_APPROVED, ST_REVIEW, ST_WRITING))},
            "browser": {"current": fbb.worker().current if fbb._worker else "", "pending": fbb._worker.pending() if fbb._worker else 0,
                        "missing": fbb.available()},
            "gemini": bool(os.environ.get("GEMINI_API_KEY")), "now": time.strftime("%H:%M"),
            "writer": _writer_status(), "pause": fbs.poster().pause_state()}


VSTATE = {"running": False, "msg": "", "logs": [], "error": None, "platforms": {}, "started": 0.0}
VCANCEL = threading.Event()
VLOCK = threading.Lock()


def _video_job(params: dict):
    cfg = with_overrides(load_config(CFG_PATH), days_back=params.get("days_back"),
                         date_from=params.get("date_from") or None, date_to=params.get("date_to") or None)
    a = cfg.setdefault("auto", {})
    try:
        a["videos_per_keyword"] = max(5, min(int(params.get("limit") or 30), 100))
        a["comments_per_video"] = max(0, min(int(params.get("comments") or 0), 50))
    except (TypeError, ValueError):
        pass

    def progress(e):
        with VLOCK:
            if e["type"] == "log":
                VSTATE["logs"].append(e)
    log = RunLog("tim-video", progress, os.environ.get("SCOUT_USER", ""))

    def hook(label, text):
        with VLOCK:
            VSTATE["platforms"][label] = text
    try:
        with VLOCK:
            VSTATE["msg"] = "Đang tìm video trên các nền tảng cùng lúc…"
        plats = set(params.get("platforms") or ["tiktok_vn", "douyin"])
        if params.get("image"):
            from . import imagesearch

            def prog(msg):
                with VLOCK:
                    VSTATE["msg"] = msg
            imagesearch.search(cfg, params["image"], plats, log, with_retry, hint=str(params.get("keyword") or "")[:100],
                               hook=hook, cancel=VCANCEL, progress=prog)
        else:
            videosearch.search(cfg, params["keyword"], plats, log, with_retry, hook=hook, cancel=VCANCEL)
        with VLOCK:
            VSTATE["msg"] = "Đã dừng" if VCANCEL.is_set() else "Xong"
    except Exception as e:  # noqa: BLE001
        with VLOCK:
            VSTATE["error"] = f"{type(e).__name__}: {e}"
    finally:
        with VLOCK:
            VSTATE["running"] = False


def _video_payload():
    res = videosearch.load_cache()
    try:
        hist = History()
    except Exception:  # noqa: BLE001
        hist = None
    with VLOCK:
        st = {k: VSTATE[k] for k in ("running", "msg", "logs", "error", "platforms")}
        st["elapsed"] = int(time.monotonic() - VSTATE["started"]) if VSTATE["running"] else None
    st.update(by_image=bool((res or {}).get("by_image")), image=(res or {}).get("image", ""), desc=(res or {}).get("desc"),
              rank_error=(res or {}).get("rank_error", ""))
    st.update(keyword=(res or {}).get("keyword", ""), zh=(res or {}).get("zh", ""),
              searched_at=(res or {}).get("searched_at", ""), cards=videosearch.cards_from_result(res, hist))
    return st


# ---------------------------------------------------------------- Tìm quảng cáo (Thư viện quảng cáo Facebook)
LSTATE = {"running": False, "msg": "", "error": None, "started": 0.0}
LCANCEL = threading.Event()
LLOCK = threading.Lock()


def _adlib_job(params: dict):
    def hook(_label, text):
        with LLOCK:
            LSTATE["msg"] = text
    msg, err = "", None
    try:
        adlibrary.search(load_config(CFG_PATH), hook=hook, cancel=LCANCEL, **params)
    except Cancelled:
        msg = "Đã dừng – giữ kết quả lần trước"
    except Exception as e:  # noqa: BLE001
        err = str(e) or type(e).__name__
    finally:
        with LLOCK:
            LSTATE.update(running=False, msg=msg, error=err)


def _adlib_payload() -> dict:
    with LLOCK:
        st = {k: LSTATE[k] for k in ("running", "msg", "error")}
        st["elapsed"] = int(time.monotonic() - LSTATE["started"]) if LSTATE["running"] else None
    return dict(adlibrary.load_cache(), serpapi_key=_mask(os.environ.get("SERPAPI_API_KEY")), **st)


# ---------------------------------------------------------------- 2 agent (ChatGPT)
def _agent_run_products(params: dict) -> dict:
    """Agent Tìm kiếm gọi phân tích sản phẩm – dùng chung trạng thái với nút 'Chạy phân tích' để không chạy chồng."""
    if not os.environ.get("APIFY_TOKEN"):
        raise RuntimeError("Chưa có Apify token – vào Cài đặt để nhập")
    with LOCK:
        if STATE["running"]:
            raise RuntimeError("Đang có lượt phân tích khác chạy – thử lại sau")
        STATE.update(running=True, pct=0, msg="Agent Tìm kiếm đang chạy phân tích", logs=[], summary=None, fatal=None)
    cfg = load_config(CFG_PATH)
    _job(dict(params, conditions=_saved_conditions(cfg)))
    with LOCK:
        return {"fatal": STATE["fatal"]} if STATE["fatal"] else (STATE["summary"] or {})


def _agent_run_videos(keyword: str, platforms: list, days_back: int) -> list[dict]:
    if not os.environ.get("APIFY_TOKEN"):
        raise RuntimeError("Chưa có Apify token – vào Cài đặt để nhập")
    with VLOCK:
        if VSTATE["running"]:
            raise RuntimeError("Đang tìm video khác – thử lại sau")
        VSTATE.update(running=True, msg="Agent Tìm kiếm đang tìm video…", logs=[], error=None, platforms={},
                      started=time.monotonic())
    VCANCEL.clear()
    _video_job({"keyword": keyword, "platforms": platforms, "days_back": days_back, "limit": 30})
    with VLOCK:
        if VSTATE["error"]:
            raise RuntimeError(VSTATE["error"])
    return _video_payload()["cards"]


def _agent_history() -> dict:
    try:
        return History().data.get("products", {})
    except Exception:  # noqa: BLE001
        return {}


AGENT_BG: dict = {}


def _agent_bg(agent, fn, *args):
    def run():
        try:
            fn(*args)
        except Exception as e:  # noqa: BLE001
            agent.log(f"{type(e).__name__}: {e}", "LỖI")
            agent.state["chat"].append({"role": "assistant", "content": f"⚠️ {e}", "time": ""})
            agent.save()
    threading.Thread(target=run, daemon=True).start()


def _coerce(default, v):
    if isinstance(default, bool):
        return bool(v)
    if isinstance(default, int):
        try:
            return max(0, int(float(v)))
        except (TypeError, ValueError):
            return None
    if isinstance(default, list):
        return [str(x) for x in v] if isinstance(v, list) else None
    return str(v if v is not None else "")[:600]



STATE = {"running": False, "pct": 0, "msg": "Sẵn sàng", "logs": [], "summary": None, "fatal": None}
LOCK = threading.Lock()
CFG_PATH = None


def _public_summary(s: dict | None):
    if not s:
        return None
    s = {k: v for k, v in s.items() if k != "products_obj"}
    for k in ("errors", "skipped"):
        s[k] = [{**e, "time": str(e["time"])} for e in s.get(k, [])]
    return s


def _mask(v: str | None) -> str:
    return "" if not v else ("••••" + v[-4:] if len(v) > 8 else "••••")


def _sa_file() -> Path | None:
    f = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE")
    if not f:
        return None
    p = Path(f)
    return p if p.is_absolute() else data_dir() / p


def _staff_email() -> str:
    from . import teamkeys
    return teamkeys.staff_email()


def _settings_status():
    from . import teamkeys
    email = teamkeys.sa_email(_sa_file())
    hist = data_dir() / HISTORY_FILE
    n_hist = 0
    if hist.exists():
        try:
            n_hist = len(json.loads(hist.read_text(encoding="utf-8")).get("products", {}))
        except (OSError, json.JSONDecodeError):
            pass
    return {
        "serpapi": _mask(os.environ.get("SERPAPI_API_KEY")), "apify": _mask(os.environ.get("APIFY_TOKEN")), "ai": _mask(os.environ.get("ANTHROPIC_API_KEY")),
        "gemini": _mask(os.environ.get("GEMINI_API_KEY")), "openai": _mask(os.environ.get("OPENAI_API_KEY")),
        "muse": _mask(os.environ.get("META_API_KEY")), "caption_ai": os.environ.get("CAPTION_AI", "auto"), "vercel": _mask(os.environ.get("AI_GATEWAY_API_KEY")),
        "vercel_img": os.environ.get("VERCEL_IMG_MODEL", ""), "vercel_check": os.environ.get("VERCEL_CHECK_MODEL", ""),
        "openai_model": os.environ.get("OPENAI_MODEL", ""),
        "ai_provider": os.environ.get("SCOUT_AI_PROVIDER", "auto"), "ai_active": ai.provider(load_config(CFG_PATH)) or "",
        "sheet_id": os.environ.get("GOOGLE_SHEET_ID", ""), "sa_email": email, "staff_sa_email": _staff_email(),
        "sink": os.environ.get("SCOUT_SINK", ""), "data_dir": str(data_dir()), "history_count": n_hist,
        "version": __version__, "user": os.environ.get("SCOUT_USER", ""),
    }


def _job(params: dict, videos_in=None, comments_in=None):
    def progress(e):
        with LOCK:
            if e["type"] == "step":
                STATE["pct"], STATE["msg"] = e["pct"], e["msg"]
            else:
                STATE["logs"].append(e)

    cfg = with_overrides(load_config(CFG_PATH), mode=params.get("mode"), days_back=params.get("days_back"),
                         keywords=params.get("keywords"), categories=params.get("categories"),
                         platforms=params.get("platforms"), hide_seen=params.get("hide_seen"),
                         date_from=params.get("date_from") or None, date_to=params.get("date_to") or None)
    if params.get("sink"):
        cfg.setdefault("sink", {})["type"] = params["sink"]
    if params.get("economy"):
        apply_economy(cfg)
    # Bình luận: chỉ lấy khi người dùng bật (mỗi bình luận tính phí như 1 video trên Apify)
    cfg.setdefault("auto", {})["comments_per_video"] = 10 if params.get("with_comments") else 0
    try:
        n = int(params.get("max_products") or 0)
    except (TypeError, ValueError):
        n = 0
    if n > 0:
        cfg.setdefault("auto", {})["max_products_per_run"] = min(n, 50)
    if params.get("fill_missing"):
        cfg["run"]["fill_missing"] = True
        cfg["run"]["mode"] = "auto"
    if isinstance(params.get("conditions"), dict):
        cfg["conditions"] = {k: params["conditions"].get(k) for k in COND_KEYS}
        try:
            COND_FILE().write_text(json.dumps(cfg["conditions"], ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    res = safe_run(cfg, progress=progress, videos_in=videos_in, comments_in=comments_in)
    with LOCK:
        STATE["running"] = False
        if "fatal" in res:
            STATE["fatal"], STATE["msg"] = res["fatal"], "Dừng do lỗi nghiêm trọng"
        else:
            STATE["summary"] = _public_summary(res)


def _open_path(p: Path):
    if sys.platform.startswith("win"):
        os.startfile(str(p))  # noqa: S606 – mở thư mục dữ liệu của chính ứng dụng
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p)])


LOCAL_HOSTS = ("127.0.0.1", "localhost")


def _host_ok(host: str | None, port: int) -> bool:
    """Header Host phải là 127.0.0.1 hoặc localhost đúng cổng của app."""
    h = (host or "").strip().lower()
    return h in {f"{n}:{port}" for n in LOCAL_HOSTS}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def parse_request(self) -> bool:
        """Chỉ nhận yêu cầu gửi tới đúng 127.0.0.1 / localhost (chặn trang web lạ trỏ tên miền về máy này)."""
        if not super().parse_request():
            return False
        if not _host_ok(self.headers.get("Host"), self.server.server_address[1]):
            self.close_connection = True
            self._send(403, {"error": "Host không hợp lệ"})
            return False
        return True

    def _bg_reply(self, ok, **extra):
        if ok:
            return self._send(202, {"ok": True, **extra})
        return self._send(409, {"ok": False, "error": _busy_msg(), **extra})

    def _send(self, code, body, ctype="application/json; charset=utf-8", filename: str = ""):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if filename:
            from urllib.parse import quote as _q
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{_q(filename)}")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _gate(self) -> bool:
        """Tài khoản nội bộ: chưa đăng nhập → 401, không có quyền mục này → 403. True = đã trả lời (dừng xử lý)."""
        if not self.path.startswith("/api/") or self.path.startswith(_auth.OPEN_PATHS):
            return False
        a = _auth.auth()
        try:
            if not a.enabled():
                return False
        except Exception:  # noqa: BLE001
            return False
        if not a.user:
            self._send(401, {"error": "Chưa đăng nhập", "auth": "login"})
            return True
        perm = _auth.perm_for(self.path)
        if perm and not a.can(perm):
            self._send(403, {"error": "Tài khoản của bạn chưa được cấp quyền dùng mục này – liên hệ chủ cửa hàng"})
            return True
        return False

    def _outside(self) -> bool:
        """KD-TALLC: chặn mọi đường ngoài phần chat, kể cả khi có ai gọi thẳng. True = đã trả lời."""
        if self.path.startswith("/api/pancake") or self.path == "/api/config":
            sync_env()
        if edition.allows(self.path):
            return False
        self._send(404, {"error": "Mục này chỉ có ở MKT-TALLC"})
        return True

    def _locked(self) -> bool:
        """Bản quá cũ → 426; bản khách chưa có mã kích hoạt còn hạn → 402, cho mọi API. True = đã trả lời."""
        if not self.path.startswith("/api/") or self.path.split("?", 1)[0] in ("/api/license", "/api/license/activate", "/api/ping", "/api/show", "/api/update", "/api/update/check", "/api/update/quit"):
            return False
        if updates.required():
            self._send(426, {"error": "Đã có bản mới – tải bản mới nhất để dùng tiếp", "update": True})
            return True
        if lic.active():
            return False
        self._send(402, {"error": "Cần mã kích hoạt còn hạn để dùng app", "license": True})
        return True

    def _issuer_api(self, act: str, body: dict | None):
        """Tạo mã cho khách – chỉ bản nội bộ, tài khoản chủ."""
        if edition.CUSTOMER:
            return self._send(404, {"error": "not found"})
        if self._not_owner():
            return None
        from . import issuer
        try:
            if body is None:
                return self._send(200, issuer.public())
            if act == "key":
                issuer.create_key()
            elif act == "issue":
                row = issuer.issue(body.get("machine"), body.get("name"), body.get("days"), body.get("note"))
                return self._send(200, {"ok": True, "row": row, **issuer.public()})
            elif act == "backup":
                return self._send(200, {"ok": True, "pem": issuer.backup(str(body.get("password") or "")), **issuer.public()})
            elif act == "restore":
                issuer.restore(str(body.get("pem") or ""), str(body.get("password") or ""))
            else:
                return self._send(404, {"error": "not found"})
            return self._send(200, {"ok": True, **issuer.public()})
        except lic.LicenseError as e:
            return self._send(400, {"error": str(e)})
        except (OSError, ValueError) as e:
            return self._send(500, {"error": f"Không đọc/ghi được danh sách mã: {e}"})

    def _not_owner(self) -> bool:
        """Việc chỉ chủ làm được (xuất cấu hình, khoá dùng chung). Chưa bật tài khoản nội bộ → ai cũng làm được."""
        a = _auth.auth()
        try:
            en = a.enabled()
        except Exception:  # noqa: BLE001
            en = False
        if en and (a.user or {}).get("role") != "owner":
            self._send(403, {"error": "Chỉ tài khoản chủ mới làm được việc này"})
            return True
        return False

    def _auth_api(self, body: dict | None):
        a = _auth.auth()
        act = self.path.split("?", 1)[0][len("/api/auth/"):]
        try:
            if act == "state":
                a.load()
                return self._send(200, a.state())
            if act == "users":
                return self._send(200, {"users": a.list_users()})
            if body is None:
                return self._send(405, {"error": "POST"})
            if act == "login":
                u = a.login(str(body.get("email") or ""), str(body.get("password") or ""), bool(body.get("remember")))
                return self._send(200, {"ok": True, "user": u})
            if act == "logout":
                a.logout()
                return self._send(200, {"ok": True})
            if act == "setup":
                if a.enabled() and not a.user:
                    return self._send(401, {"error": "Chưa đăng nhập"})
                if body.get("password") != body.get("password2"):
                    return self._send(400, {"error": "Hai lần nhập mật khẩu không khớp"})
                u = a.setup_owner(str(body.get("email") or ""), str(body.get("name") or ""), str(body.get("password") or ""))
                os.environ["SCOUT_USER"] = u["name"]
                return self._send(200, {"ok": True, "user": u})
            if act == "password":
                if body.get("new") != body.get("new2"):
                    return self._send(400, {"error": "Hai lần nhập mật khẩu mới không khớp"})
                a.change_password(str(body.get("old") or ""), str(body.get("new") or ""))
                return self._send(200, {"ok": True})
            if act == "users":
                return self._send(200, {"users": a.list_users()})
            if act == "user/save":
                u = a.save_user(str(body.get("email") or ""), str(body.get("name") or ""), list(body.get("perms") or []),
                                bool(body.get("active", True)), str(body.get("password") or ""))
                return self._send(200, {"ok": True, "user": u})
            if act == "user/delete":
                a.delete_user(str(body.get("email") or ""))
                return self._send(200, {"ok": True})
        except (_auth.AuthError, ValueError) as e:
            return self._send(400, {"error": str(e)})
        except Exception as e:  # noqa: BLE001
            return self._send(500, {"error": f"Lỗi tài khoản: {e}"})
        return self._send(404, {"error": "not found"})

    def do_GET(self):
        if self._locked() or self._outside():
            return None
        if self.path == "/api/update":
            return self._send(200, updates.state())
        if self.path == "/api/license":
            return self._send(200, lic.state(True))
        if self.path.startswith("/api/auth/"):
            return self._auth_api(None)
        if self._gate():
            return
        if self.path.startswith(("/api/assistant/", "/api/inbox/")):
            return self._ai_api({})
        if self.path.startswith(("/api/1688/img", "/api/img/file", "/api/img/jobs")):
            from urllib.parse import parse_qs, urlparse
            qs = parse_qs(urlparse(self.path).query)
            dl = (qs.get("dl") or [""])[0] == "1"
            if self.path.startswith("/api/img/jobs"):
                from . import imageedit as ie
                from . import sourcing1688 as _s8
                return self._send(200, {"jobs": ie.studio().public(), "presets": ie.PRESETS, "groups": ie.PRESET_GROUPS, "folder": str(ie.out_dir()),
                                        "root": str(_s8.out_root()), "default_root": str(_s8.default_root()),
                                        "provider": ie.provider(), "provider_label": ie.provider_label()})
            if self.path.startswith("/api/img/file"):
                from . import imageedit as ie
                fp = ie.Studio.safe_path((qs.get("p") or [""])[0])
                if not fp:
                    return self._send(404, {"error": "không thấy ảnh"})
                ct = "image/png" if fp.suffix.lower() == ".png" else "image/jpeg"
                return self._send(200, fp.read_bytes(), ct, fp.name if dl else "")
            from . import sourcing1688 as s1688
            u = (qs.get("u") or [""])[0]
            try:
                data, ct = s1688.Source1688.fetch(u)
            except Exception as e:  # noqa: BLE001
                return self._send(502, {"error": str(e)})
            name = re.sub(r"[^\w.-]", "_", u.rsplit("/", 1)[-1])[:80] or "anh.jpg"
            return self._send(200, data, ct.split(";")[0] or "image/jpeg", name if dl else "")
        if self.path.startswith("/api/fb/view/frame"):
            from urllib.parse import parse_qs, urlparse
            from .facebook.browser import worker as _bw
            acc = (parse_qs(urlparse(self.path).query).get("acc") or [""])[0]
            f = _bw().view_frame(f"fb_{acc}") if acc else {}
            if not f.get("img"):
                return self._send(404, {"error": "chưa có hình"})
            return self._send(200, f["img"], "image/jpeg")
        if self.path.startswith("/api/fb/vfile"):
            return self._video_file()
        if self.path.startswith("/api/fb/shot/"):
            from urllib.parse import unquote
            from .facebook.browser import logs_dir
            name = Path(unquote(self.path.split("/api/fb/shot/", 1)[1])).name
            f = logs_dir() / name
            if name.endswith(".png") and f.is_file():
                return self._send(200, f.read_bytes(), "image/png")
            return self._send(404, {"error": "không còn ảnh"})
        if self.path == "/":
            SEEN["ua"] = self.headers.get("User-Agent", "")
            return self._send(200, page().encode("utf-8"), "text/html; charset=utf-8")
        if self.path == "/api/config":
            cfg = load_config(CFG_PATH)
            run = dict(cfg.get("run", {}))
            if os.environ.get("APIFY_TOKEN") and run.get("mode") == "sample":
                run["mode"] = "auto"
            sink = os.environ.get("SCOUT_SINK") or cfg.get("sink", {}).get("type", "xlsx")
            return self._send(200, {"run": run, "sink": sink, "settings": _settings_status(),
                                    "conditions": _saved_conditions(cfg)})
        if self.path == "/api/status":
            with LOCK:
                return self._send(200, dict(STATE))
        if self.path == "/api/issuer":
            return self._issuer_api("", None)
        if self.path.split("?", 1)[0] in ("/api/shopee", "/api/shopee/export"):
            return self._shopee_get()
        if self.path == "/api/pancake":
            from . import pancake
            return self._send(200, pancake.public())
        if self.path == "/api/pancake/export":
            from . import pancake
            from .util import now_vn
            return self._send(200, pancake.export_xlsx(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                              filename=f"khach_pancake_{now_vn():%Y%m%d_%H%M}.xlsx")
        if self.path == "/api/pancake/product_template":
            from . import pancake_products
            return self._send(200, pancake_products.template(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename="san_pham_cho_AI.xlsx")
        if self.path.startswith("/api/pancake/product_img/"):
            from . import pancake_products
            raw = pancake_products.image(self.path.rsplit("/", 1)[1])
            return self._send(200, raw, "image/jpeg") if raw else self._send(404, {"error": "not found"})
        if self.path == "/api/pancake/quick_export":
            from . import pancake
            return self._send(200, pancake.quick_xlsx(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                              filename="tra_loi_nhanh_pancake.xlsx")
        if self.path == "/api/adlib":
            return self._send(200, _adlib_payload())
        if self.path == "/api/videos":
            return self._send(200, _video_payload())
        if self.path == "/api/fb":
            return self._send(200, _fb_payload())
        if self.path == "/api/fb/plan":
            from .facebook import service as fbs
            pl = fbs.poster().plan
            pl.refresh()
            return self._send(200, pl.summary())
        if self.path == "/api/ping":
            return self._send(200, {"app": edition.app_id(), "version": __version__})
        if self.path == "/api/desktop":
            from . import desktop
            return self._send(200, desktop.public_settings())
        if self.path == "/api/dl":
            from .downloader import downloader
            return self._send(200, downloader().public())
        if self.path.split("?", 1)[0] == "/api/ads/report":
            from .ads import report
            try:
                raw, fn = report.export_xlsx()
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            return self._send(200, raw, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename=fn)
        if self.path == "/api/ads":
            from .ads import service as ads
            from .ads.api import PRESETS
            d = ads.load()
            return self._send(200, {"alerts": d["alerts"], "events": list(reversed(d["events"][-80:])),
                                    "created": list(reversed(d["created"][-30:])), "presets": PRESETS,
                                    "last_check": d.get("last_check", ""), "groups": d.get("groups", []),
                                    "accounts": ads.cached_accounts(), "accounts_at": d.get("accounts_at", 0), "schedules": ads.schedules(),
                                    "cols_default": d.get("cols_default") or []})
        if self.path == "/api/agents":
            from .agents import service as ags
            return self._send(200, {"agents": ags.all_public(), "openai": bool(os.environ.get("OPENAI_API_KEY"))})
        self._send(404, {"error": "not found"})

    def _json(self):
        n = int(self.headers.get("Content-Length", 0))
        if n > (90_000_000 if self.path.startswith(("/api/1688/", "/api/img/", "/api/shopee/", "/api/pancake/chat_product_")) else 2_000_000):
            raise ValueError("Dữ liệu quá lớn")
        return json.loads(self.rfile.read(n) or b"{}")

    def do_POST(self):
        # Header riêng buộc trình duyệt kiểm tra CORS → trang web khác không gửi lệnh vào ứng dụng được
        if self.headers.get("X-Scout") != "1":
            return self._send(403, {"error": "forbidden"})
        try:
            body = self._json()
        except (ValueError, json.JSONDecodeError) as e:
            return self._send(400, {"error": f"Dữ liệu không hợp lệ: {e}"})
        if self._locked() or self._outside():
            return None
        if self.path == "/api/update/check":
            return self._send(200, updates.check())
        if self.path == "/api/update/quit":            # bản mới vừa mở lên, hoặc người dùng bấm "Đóng app cũ"
            from . import desktop
            if not edition.KD:
                from .facebook import service as fbs
            if not edition.KD and fbs.poster().active:
                return self._send(409, {"error": "App đang đăng dở một bài – đợi bài đó xong rồi thử lại"})
            self._send(200, {"ok": True})
            threading.Timer(0.5, desktop.quit_for_update).start()
            return None
        if self.path == "/api/license/activate":
            if not edition.CUSTOMER:
                return self._send(404, {"error": "not found"})
            try:
                return self._send(200, lic.activate(str(body.get("code") or "")))
            except lic.LicenseError as e:
                return self._send(400, {"error": str(e)})
        if self.path.startswith("/api/auth/"):
            return self._auth_api(body)
        if self._gate():
            return
        if self.path.startswith(("/api/assistant/", "/api/inbox/")):
            return self._ai_api(body)
        if self.path == "/api/run":
            with LOCK:
                if STATE["running"]:
                    return self._send(409, {"error": "Đang có lần chạy khác"})
                STATE.update(running=True, pct=0, msg="Đang khởi động", logs=[], summary=None, fatal=None)
            threading.Thread(target=_job, args=(body,), daemon=True).start()
            return self._send(202, {"ok": True})
        if self.path.startswith("/api/issuer/"):
            return self._issuer_api(self.path.rsplit("/", 1)[1], body)
        if self.path == "/api/settings":
            return self._save_settings(body)
        if self.path.startswith("/api/shopee/"):
            from . import shopee
            try:
                return self._send(200, shopee.handle(self.path.rsplit("/", 1)[1], body, load_config(CFG_PATH)))
            except shopee.ShopeeError as e:
                return self._send(400, {"error": str(e)})
            except Exception as e:  # noqa: BLE001 – lỗi AI/mạng/ổ đĩa: báo ra màn hình
                return self._send(500, {"error": f"Không làm được: {str(e)[:300]}"})
        if self.path.startswith("/api/pancake/"):
            return self._pancake_api(self.path.rsplit("/", 1)[1], body)
        if self.path == "/api/adlib/search":
            kws = adlibrary.split_keywords(body.get("keyword"))
            if not kws:
                return self._send(400, {"error": "Nhập từ khóa trước đã"})
            source = "apify" if body.get("source") == "apify" else "serpapi"
            if source == "serpapi" and not os.environ.get("SERPAPI_API_KEY"):
                return self._send(400, {"error": "Chưa có khoá SerpApi – dán vào ô Khoá SerpApi ngay trong mục này (đăng ký miễn phí tại serpapi.com)"})
            if source == "apify" and not os.environ.get("APIFY_TOKEN"):
                return self._send(400, {"error": "Chưa có Apify token – vào Cài đặt để nhập"})
            try:
                limit = max(adlibrary.MIN_LIMIT, min(int(body.get("limit") or 50), adlibrary.MAX_LIMIT))
            except (TypeError, ValueError):
                limit = 50
            params = {"keywords": kws, "limit": limit, "source": source,
                      "country": body.get("country") if body.get("country") in adlibrary.COUNTRIES else "VN",
                      "active": "all" if body.get("active") == "all" else "active",
                      "media": body.get("media") if body.get("media") in ("video", "image") else "all"}
            with LLOCK:
                if LSTATE["running"]:
                    return self._send(409, {"error": "Đang quét quảng cáo, chờ xong đã"})
                LSTATE.update(running=True, msg="đang khởi chạy…", error=None, started=time.monotonic())
                LCANCEL.clear()
            threading.Thread(target=_adlib_job, args=(params,), daemon=True).start()
            return self._send(202, {"ok": True})
        if self.path == "/api/adlib/key":               # nhân viên có quyền "vid" tự gắn khoá, không cần quyền Cài đặt
            from .providers import serpapi
            k = str(body.get("key") or "").strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]{20,128}", k):
                return self._send(400, {"error": "Khoá chưa đủ hoặc sai – ở serpapi.com → Api Key, bấm nút chép (đừng bôi đen dòng bị che) rồi dán lại"})
            try:
                q = serpapi.quota(k)
            except serpapi.BadKey as e:
                return self._send(400, {"error": str(e)})
            save_env({"SERPAPI_API_KEY": k})
            return self._send(200, {"ok": True, "quota": q, "serpapi_key": _mask(k)})
        if self.path == "/api/adlib/cancel":
            LCANCEL.set()
            return self._send(200, {"ok": True})
        if self.path == "/api/videos/search":
            if not str(body.get("keyword", "")).strip() and not body.get("image"):
                return self._send(400, {"error": "Nhập từ khóa hoặc chọn ảnh"})
            if body.get("image") and not os.environ.get("GEMINI_API_KEY"):
                return self._send(400, {"error": "Tìm bằng ảnh cần khóa Gemini (miễn phí) – vào Cài đặt để nhập"})
            if not os.environ.get("APIFY_TOKEN"):
                return self._send(400, {"error": "Chưa có Apify token – vào Cài đặt để nhập"})
            with VLOCK:
                if VSTATE["running"]:
                    return self._send(409, {"error": "Đang tìm video, chờ xong đã"})
                VSTATE.update(running=True, msg="Đang bắt đầu…", logs=[], error=None, platforms={},
                              started=time.monotonic())
            VCANCEL.clear()
            threading.Thread(target=_video_job, args=(body,), daemon=True).start()
            return self._send(202, {"ok": True})
        if self.path.startswith("/api/fb/"):
            return self._fb_post(self.path[len("/api/fb/"):], body)
        if self.path == "/api/show":
            if SHOW_HOOK["fn"]:
                SHOW_HOOK["fn"]()
            return self._send(200, {"ok": bool(SHOW_HOOK["fn"])})
        if self.path == "/api/desktop":
            from . import desktop
            try:
                return self._send(200, desktop.save_settings(body))
            except OSError as e:
                return self._send(400, {"error": f"Không lưu được: {e}"})
        if self.path.startswith("/api/1688/"):
            from . import sourcing1688 as s1688
            act = self.path[len("/api/1688/"):]
            src = s1688.source()
            try:
                if act == "show":
                    src.show()
                    return self._send(200, {"ok": True})
                if act == "search":
                    img, ext = s1688.decode_image(str(body.get("image") or ""))
                    return self._send(200, {"results": src.search_image(img, ext, bool(body.get("visible")))})
                if act == "detail":
                    return self._send(200, src.detail(str(body.get("offer") or ""), bool(body.get("visible"))))
                if act == "translate":
                    return self._send(200, {"vi": s1688.translate_vi(body.get("meta") or {})})
                if act == "download":
                    urls = [u for u in (body.get("urls") or []) if isinstance(u, str)][:150]
                    r = src.download(str(body.get("offer") or ""), urls, body.get("meta") or None, str(body.get("folder") or ""))
                    if body.get("open"):
                        from . import downloader as dlm
                        try:
                            dlm.open_folder(r["folder"])
                        except OSError:
                            pass
                    return self._send(200, r)
            except s1688.Need as e:
                return self._send(409, {"error": str(e), "need": True})
            except Exception as e:  # noqa: BLE001
                return self._send(400, {"error": f"{e}"})
            return self._send(404, {"error": "not found"})
        if self.path.startswith("/api/img/"):
            from . import imageedit as ie
            act = self.path[len("/api/img/"):]
            if act == "edit":
                from . import sourcing1688 as s1688
                try:
                    imgs = []
                    for i, x in enumerate(body.get("images") or []):
                        if isinstance(x, str) and x.startswith("data:"):
                            raw, ext = s1688.decode_image(x)
                        elif isinstance(x, str) and x.startswith("http"):
                            raw, _ = s1688.Source1688.fetch(x)
                        elif isinstance(x, str) and ie.Studio.safe_path(x):
                            raw = ie.Studio.safe_path(x).read_bytes()
                        else:
                            continue
                        imgs.append((f"anh{i}", raw))
                    job = ie.studio().start(imgs, str(body.get("prompt") or ""), str(body.get("size") or "auto"),
                                            str(body.get("quality") or "auto"), int(body.get("n") or 1),
                                            keep=bool(body.get("keep", True)), check=bool(body.get("check", True)),
                                            separate=bool(body.get("separate")))
                except Exception as e:  # noqa: BLE001
                    return self._send(400, {"error": str(e)})
                return self._send(200, job)
            if act == "folder":
                from . import sourcing1688 as _s8
                f = str(body.get("folder") or "")
                if body.get("pick"):
                    from .facebook import service as fbs
                    f = fbs.pick_folder(str(_s8.out_root()))
                    if not f:
                        return self._send(200, {"root": str(_s8.out_root()), "cancel": True})
                try:
                    return self._send(200, {"root": _s8.set_img_folder(f)})
                except OSError as e:
                    return self._send(400, {"error": f"Không dùng được thư mục này: {e}"})
            if act == "retry":
                try:
                    n = ie.studio().retry([str(x) for x in body.get("ids") or []])
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
                return self._send(200, {"ok": True, "retried": n})
            if act == "delete_many":
                return self._send(200, {"ok": True, "deleted": ie.studio().delete_many([str(x) for x in body.get("ids") or []])})
            if act == "delfiles":
                return self._send(200, {"ok": True, "deleted": ie.studio().remove_outputs([str(x) for x in body.get("paths") or []])})
            if act == "copy":
                from .facebook import service as fbs
                paths = [str(x) for x in body.get("paths") or []]
                if not paths:
                    return self._send(400, {"error": "Chưa chọn ảnh nào"})
                f = fbs.pick_folder(str(ie.out_dir()))
                if not f:
                    return self._send(200, {"cancel": True})
                try:
                    return self._send(200, {"copied": ie.Studio.copy_to(paths, f), "folder": f})
                except OSError as e:
                    return self._send(400, {"error": f"Không chép được vào thư mục này: {e}"})
            if act == "delete":
                ie.studio().delete(str(body.get("id") or ""))
                return self._send(200, {"ok": True})
            if act == "open":
                from . import downloader as dlm
                try:
                    dlm.open_folder(str(body.get("path") or ie.out_dir()))
                except OSError:
                    pass
                return self._send(200, {"ok": True})
            return self._send(404, {"error": "not found"})
        if self.path.startswith("/api/dl/"):
            from . import downloader as dlm
            act = self.path[len("/api/dl/"):]
            if act == "start":
                site = body.get("site")
                if site not in dlm.SITES:
                    return self._send(400, {"error": "Chọn TikTok hoặc Douyin"})
                try:
                    jobs = dlm.downloader().add(site, str(body.get("text", "")), str(body.get("folder") or ""),
                                                bool(body.get("sidecar", True)), bool(body.get("redownload")),
                                                bool(body.get("visible")))
                except (ValueError, OSError) as e:
                    return self._send(400, {"error": str(e)})
                return self._send(200, {"ok": True, "added": len(jobs)})
            if act == "clear":
                dlm.downloader().clear()
                return self._send(200, {"ok": True})
            if act == "open":
                try:
                    dlm.open_folder(str(body.get("path") or ""))
                except OSError as e:
                    return self._send(400, {"error": str(e)})
                return self._send(200, {"ok": True})
            return self._send(404, {"error": "not found"})
        if self.path.startswith("/api/ads/"):
            return self._ads_post(self.path[len("/api/ads/"):], body)
        if self.path.startswith("/api/agents/"):
            return self._agent_post(self.path[len("/api/agents/"):], body)
        if self.path == "/api/videos/cancel":
            VCANCEL.set()
            with VLOCK:
                VSTATE["msg"] = "Đang dừng… (huỷ lượt chạy trên Apify)"
            return self._send(200, {"ok": True})
        if self.path == "/api/videos/analyze":
            res = videosearch.load_cache()
            ids = [str(x) for x in body.get("ids") or []]
            if not res or not ids:
                return self._send(400, {"error": "Chưa chọn video nào"})
            vids, cmts = videosearch.selected(res, ids)
            with LOCK:
                if STATE["running"]:
                    return self._send(409, {"error": "Đang có lần chạy khác"})
                STATE.update(running=True, pct=0, msg="Đang khởi động", logs=[], summary=None, fatal=None)
            params = dict(body, mode="auto", keywords=[res.get("keyword", "")])
            threading.Thread(target=_job, args=(params, vids, cmts), daemon=True).start()
            return self._send(202, {"ok": True, "count": len(vids)})
        if self.path == "/api/user":
            name = " ".join(str(body.get("name", "")).split())[:40]
            if not name:
                return self._send(400, {"error": "Nhập tên của bạn"})
            save_env({"SCOUT_USER": name})
            return self._send(200, {"ok": True, "settings": _settings_status()})
        if self.path == "/api/export-config":
            if self._not_owner():
                return
            inc = body.get("include")
            return self._send(200, export_config([str(x) for x in inc] if isinstance(inc, list) else None))
        if self.path.startswith("/api/team/"):
            if self._not_owner():
                return
            from . import teamkeys
            act = self.path[len("/api/team/"):]
            if act == "staff-key":
                try:
                    teamkeys.save_staff_sa(str(body.get("sa_json") or ""))
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
                pr = teamkeys.protect_accounts()
                return self._send(200, {"ok": True, "protect": pr, "check": teamkeys.check(), "settings": _settings_status()})
            if act == "protect":
                return self._send(200, {"protect": teamkeys.protect_accounts(), "check": teamkeys.check()})
            if act == "check":
                return self._send(200, {"check": teamkeys.check()})
            if act == "keys":
                return self._send(200, {"groups": teamkeys.groups_state(), "keys": teamkeys.keys_state()})
            if act == "rotate":
                try:
                    extra = teamkeys.rotate(str(body.get("key") or ""), str(body.get("value") or ""))
                except Exception as e:  # noqa: BLE001 – khoá sai dạng, Telegram từ chối…
                    return self._send(400, {"error": str(e)})
                return self._send(200, {"ok": True, **extra, "keys": teamkeys.keys_state(), "settings": _settings_status()})
            return self._send(404, {"error": "Không có"})
        if self.path == "/api/import-config":
            try:
                import_config(body.get("content", ""))
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            try:
                _auth.auth().load(force=True)            # có Google Sheet rồi → đọc danh sách tài khoản ngay để hiện đăng nhập
            except Exception:  # noqa: BLE001
                pass
            return self._send(200, {"ok": True, "settings": _settings_status()})
        if self.path == "/api/open-folder":
            _open_path(data_dir())
            return self._send(200, {"ok": True})
        if self.path == "/api/history/clear":
            h = data_dir() / HISTORY_FILE
            if h.exists():
                h.replace(h.with_name("lich_su_san_pham.backup.json"))
            return self._send(200, {"ok": True, "settings": _settings_status()})
        self._send(404, {"error": "not found"})

    def _ads_post(self, action: str, body: dict):
        from .ads import service as ads
        try:
            if action == "accounts":
                return self._send(200, {"accounts": ads.accounts()})
            if action == "objects":
                level = body.get("level") if body.get("level") in ("campaigns", "adsets", "ads") else "campaigns"
                rows, stale = ads.objects_ex(body["act"], level, body.get("preset") or "today",
                                             body.get("currency") or "VND", force=bool(body.get("force")))
                return self._send(200, {"rows": rows, "stale": stale, "wait": ads.cool_left(body["act"]) if stale else 0})
            if action == "status":
                return self._send(200, ads.set_status(body["act"], body["id"], bool(body.get("active"))))
            if action == "daily":
                return self._send(200, {"days": ads.daily(body["act"], str(body.get("since")), str(body.get("until")),
                                                          body.get("ids") or None, body.get("level") or "campaigns")})
            if action == "report":                           # gộp theo mã sản phẩm
                from .ads import report
                accs = [{"id": str(a.get("id")), "name": str(a.get("name") or ""), "currency": str(a.get("currency") or "VND")}
                        for a in (body.get("accounts") or [])[:10] if a.get("id")]
                return self._send(200, report.build(accs, str(body.get("since")), str(body.get("until")), str(body.get("metric") or "auto"),
                                                    str(body.get("by") or "code")))
            if action == "status_many":
                res = {}
                for oid in (body.get("ids") or [])[:200]:
                    try:
                        ads.set_status(body["act"], oid, bool(body.get("active")))
                        res[oid] = ""
                    except Exception as e:  # noqa: BLE001
                        res[oid] = str(e)[:200]
                return self._send(200, {"results": res})
            if action == "schedule":
                try:
                    st = _auth.auth().state()
                    who = ((st.get("user") or {}).get("name") or (st.get("user") or {}).get("email") or "") if st.get("enabled") else ""
                except Exception:  # noqa: BLE001
                    who = ""
                ads.add_schedules(body["act"], body.get("items") or [], body.get("op") or "on", str(body.get("at") or ""),
                                  by=who, level=body.get("level") or "campaigns")
                return self._send(200, {"schedules": ads.schedules()})
            if action == "schedule_cancel":
                ads.cancel_schedule([str(x) for x in body.get("sids") or []])
                return self._send(200, {"schedules": ads.schedules()})
            if action == "budget":
                return self._send(200, ads.set_budget(body["act"], body["id"], float(body["amount"]), body.get("currency") or "VND"))
            if action == "videos":
                return self._send(200, {"videos": ads.page_videos(body["page_id"])})
            if action == "create":
                v = body.get("video") or {}
                if not v.get("id"):
                    return self._send(400, {"error": "Chọn video trước"})
                g = body.get("gender")
                res = ads.create_ad(body["act"], body["page_id"], v, name=str(body.get("name") or "QC tin nhắn")[:180],
                                    daily_budget=float(body.get("daily_budget") or 0), currency=body.get("currency") or "VND",
                                    age_min=int(body.get("age_min") or 18), age_max=int(body.get("age_max") or 65),
                                    genders=[1] if g == "male" else ([2] if g == "female" else None),
                                    message=str(body.get("message") or ""), active=bool(body.get("active")))
                return self._send(200, res)
            if action == "alerts":
                with ads._lock:
                    d = ads.load()
                    a = d["alerts"]
                    for k in ("enabled", "auto_pause"):
                        if k in body:
                            a[k] = bool(body[k])
                    for k in ("interval_min", "max_cost_per_message", "no_message_spend", "max_daily_spend"):
                        if k in body:
                            try:
                                a[k] = max(0, float(body[k] or 0))
                            except (TypeError, ValueError):
                                pass
                    if isinstance(body.get("rules"), list):
                        a["rules"] = ads.clean_rules(body["rules"])
                    if isinstance(body.get("accounts"), list):
                        a["accounts"] = [{"id": str(x.get("id")), "name": str(x.get("name", "")),
                                          "currency": str(x.get("currency", "VND"))} for x in body["accounts"]][:50]
                    ads.save(d)
                return self._send(200, {"ok": True, "alerts": a})
            if action == "cols":
                with ads._lock:
                    d = ads.load()
                    d["cols_default"] = [str(c)[:40] for c in (body.get("cols") or [])][:30]
                    ads.save(d)
                return self._send(200, {"ok": True, "cols_default": d["cols_default"]})
            if action == "groups":
                gs = ads.clean_groups(body.get("groups"))
                with ads._lock:
                    d = ads.load()
                    d["groups"] = gs
                    ads.save(d)
                return self._send(200, {"ok": True, "groups": gs})
            if action == "check":
                return self._send(200, {"found": ads.check_alerts()})
            if action == "export":
                where = ads.export_sheet(str(body.get("act_name", "")), body.get("level", "campaigns"),
                                         body.get("preset", "today"), list(body.get("rows") or []), os.environ.get("SCOUT_USER", ""))
                return self._send(200, {"ok": True, "where": where})
        except Exception as e:  # noqa: BLE001
            return self._send(400, {"error": f"{e}"})
        return self._send(404, {"error": "not found"})

    def _agent_post(self, path: str, body: dict):
        from .agents import service as ags
        aid, _, action = path.partition("/")
        try:
            ag = ags.get(aid)
        except KeyError:
            return self._send(404, {"error": "Không có agent này"})
        if action in ("chat", "run"):
            if not ag.llm.available():
                return self._send(400, {"error": "Chưa có khóa OpenAI API – vào Cài đặt để nhập"})
            if ag.running:
                return self._send(409, {"error": f"{ag.name} đang bận ({ag.running})"})
            if action == "chat":
                text = str(body.get("text", "")).strip()[:2000]
                if not text:
                    return self._send(400, {"error": "Nhập nội dung"})
                ag.running = "chuẩn bị"
                _agent_bg(ag, lambda: (setattr(ag, "running", ""), ag.chat(text)))
            else:
                ag.running = "chuẩn bị"
                _agent_bg(ag, lambda: (setattr(ag, "running", ""), ag.run_cycle("Chạy tay")))
            return self._send(202, {"ok": True})
        if action == "settings":
            vals = {}
            for k, d in ag.default_settings.items():
                if k in body:
                    v = _coerce(d, body[k])
                    if v is not None:
                        vals[k] = v
            ag.update_settings(**vals)
            return self._send(200, {"ok": True, "agent": ag.public()})
        if action == "notes/delete":
            try:
                ag.state["notes"].pop(int(body.get("index")))
            except (TypeError, ValueError, IndexError):
                return self._send(400, {"error": "Không có ghi nhớ này"})
            ag.save()
            return self._send(200, {"ok": True, "agent": ag.public()})
        if action == "notes/add":
            t = str(body.get("text", "")).strip()[:300]
            if t:
                ag.state["notes"].append(t)
                ag.save()
            return self._send(200, {"ok": True, "agent": ag.public()})
        if action == "chat/clear":
            ag.state["chat"] = []
            ag.save()
            return self._send(200, {"ok": True, "agent": ag.public()})
        return self._send(404, {"error": "not found"})

    def _fb_post(self, action: str, body: dict):
        from .facebook import service as fbs
        from .facebook.store import ST_APPROVED, ST_REVIEW
        st = fbs.store()
        try:
            if action == "connect":
                return self._send(200, fbs.connect_account(body.get("app_id", ""), body.get("app_secret", ""),
                                                           body.get("token", "")))
            if action == "rescan":
                aid = body["account_id"]
                if st.data["accounts"].get(aid, {}).get("app_id"):
                    return self._send(200, fbs.rescan(aid))
                ok = _fb_bg(f"Quét Page · {st.data['accounts'][aid].get('name')}",
                            lambda: _fb_note(fbs.browser_rescan(aid), "Quét Page xong"))
                return self._bg_reply(ok, background=True)
            if action == "monetize/check":
                ok = _fb_bg("Kiểm tra Page bật kiếm tiền",
                            lambda: _fb_note_text("Kiểm tra kiếm tiền xong", fbs.check_monetization()))
                return self._bg_reply(ok)
            if action == "plan/save":
                return self._send(200, {"ok": True, "plan": (fbs.poster().plan.update(**body), fbs.poster().plan.summary())[1]})
            if action == "plan/add":                         # thêm video mới vào thư mục xoay vòng, bỏ video trùng
                pl = fbs.poster().plan
                res = pl.add_videos(str(body.get("src") or ""), bool(body.get("go")))
                return self._send(200, {"ok": True, **res, "plan": pl.summary()})
            if action == "plan/rights":                      # người dùng xác nhận quyền đăng video cho các Page của lịch
                pl = fbs.poster().plan
                n = pl.confirm_rights()
                return self._send(200, {"ok": True, "pages": n, "plan": pl.summary()})
            if action == "plan/choose":                      # huỷ bài hôm nay / bỏ hẳn video khỏi Page
                pl = fbs.poster().plan
                note = pl.choose(str(body.get("page_id") or ""), str(body.get("fp") or ""), str(body.get("op") or ""))
                return self._send(200, {"ok": True, "note": note, "plan": pl.summary()})
            if action == "plan/caption":
                fbs.poster().plan.set_caption(str(body.get("fp")), str(body.get("caption", "")), idx=int(body.get("idx") or 0))
                return self._send(200, {"ok": True})
            if action == "plan/write":
                ok = _fb_bg("ChatGPT viết mô tả AIDA", fbs.poster().plan.write_all, bool(body.get("force")))
                return self._bg_reply(ok)
            if action == "plan/post_one":
                fp = str(body.get("fp") or "")
                pids = [str(x) for x in body.get("page_ids") or []] or None
                publish = bool(body.get("publish", True))
                pl = fbs.poster().plan

                def job():
                    n = pl.queue_video(fp, pids, approve=publish)
                    if publish and n:
                        fbs.poster().publish_approved()
                ok = _fb_bg("Đợt đăng bài", job)
                return self._bg_reply(ok)
            if action == "plan/run":
                from .util import now_vn as _now
                pl = fbs.poster().plan
                hm = _now().strftime("%H:%M")
                if pl.rotating():
                    n = pl.queue_slot(hm)                     # xoay vòng: mọi bài có giờ đã tới
                else:
                    slots = [t for t in pl.data["times"] if t <= hm] or pl.data["times"][:1]
                    n = sum(pl.queue_slot(t) for t in slots)  # chạy lại an toàn: bỏ qua Page đã đăng/đang chờ
                if n:
                    threading.Thread(target=fbs.poster().publish_approved, daemon=True).start()
                return self._send(200, {"ok": True, "items": n})
            if action == "browser/add":
                ok = _fb_bg("Đăng nhập Facebook bằng trình duyệt", lambda: _fb_note(fbs.browser_add_account(), "Đã thêm tài khoản"))
                return self._bg_reply(ok)
            if action == "browser/relogin":
                aid = body["account_id"]
                ok = _fb_bg(f"Đăng nhập lại · {aid}", lambda: _fb_note(fbs.browser_relogin(aid), "Đã đăng nhập lại"))
                return self._bg_reply(ok)
            if action in ("view/open", "view/close", "view/act", "view/state", "account/check"):
                from .facebook.browser import worker as _bw
                aid = str(body.get("account_id") or "")
                if aid not in st.data["accounts"]:
                    return self._send(400, {"error": "Không thấy tài khoản"})
                w, key = _bw(), f"fb_{aid}"
                if action == "view/open":
                    if w.current and not w.current.startswith(("Thao tác", "Xem trình", "Mở trình duyệt")):
                        return self._send(200, {**w._view_state(key), "open": True})   # đang đăng → xem trực tiếp khung hình
                    return self._send(200, w.view_open(key, body.get("url") or "https://www.facebook.com/"))
                if action == "view/close":
                    w.view_close(key)
                    return self._send(200, {"ok": True})
                if action == "view/state":
                    return self._send(200, w._view_state(key))
                if action == "view/act":
                    if w.current and not w.current.startswith(("Thao tác", "Xem trình")):
                        return self._send(409, {"error": f"Trình duyệt đang bận: {w.current} – xem trực tiếp, chờ xong rồi thao tác"})
                    kw = {k: body[k] for k in ("x", "y", "dy", "text", "key", "url") if k in body}
                    return self._send(200, w.view_act(key, str(body.get("act") or ""), **kw))
                r = w.check_account(key)
                from .util import fmt_vn as _fmt, now_vn as _nv
                with st.lock:
                    st.data["accounts"][aid].update(check_state=r["state"], checked=_fmt(_nv()))
                    st.save()
                return self._send(200, r)
            if action == "items/slots":
                try:
                    r = st.schedule_slots(body.get("ids") or [], str(body.get("day") or ""), list(body.get("times") or []),
                                          bool(body.get("next_day", True)))
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
                if st.data["settings"].get("fb_schedule", True):
                    _fb_bg("Hẹn giờ trên Facebook", fbs.poster().fb_schedule_pending)
                return self._send(200, r)
            if action.startswith("telegram/"):
                from .telegram import TgError
                tg = fbs.telegram()
                sub = action.split("/", 1)[1]
                try:
                    if sub == "token":
                        return self._send(200, tg.set_token(body.get("token", "")))
                    if sub == "connect":
                        return self._send(200, tg.connect())
                    if sub == "unlink":
                        return self._send(200, tg.unlink())
                    if sub == "remove":
                        return self._send(200, tg.remove())
                    if sub == "opts":
                        with st.lock:
                            for k in ("tg_on", "tg_story", "tg_ok", "tg_ads"):
                                if k in body:
                                    st.data["settings"][k] = bool(body[k])
                            st.save()
                        return self._send(200, tg.state())
                    if sub == "avatar":
                        if not tg.set_avatar(force=True):
                            return self._send(400, {"error": "Telegram chưa nhận ảnh: " + (getattr(tg, "avatar_error", "") or "không rõ lý do")
                                                    + " – có thể tự đặt ở @BotFather → /setuserpic"})
                        return self._send(200, {**tg.state(), "msg": "Đã đổi ảnh đại diện bot thành logo app"})
                    if sub == "test":
                        if not tg.linked():
                            return self._send(400, {"error": "Chưa liên kết tài khoản Telegram"})
                        tg.send("🔔 Tin thử từ MKT-TALLC – thông báo bài đăng lỗi sẽ về đây.")
                        return self._send(200, tg.state())
                    tg.start()
                    return self._send(200, tg.state())
                except TgError as e:
                    return self._send(400, {"error": str(e)})
            if action == "items/story_stop":                 # dừng đăng Story của các bài này
                return self._send(200, {"ok": True, **fbs.poster().stop_story([str(i) for i in body.get("ids") or []])})
            if action == "items/story":
                from .util import fmt_vn, now_vn
                ids = [i for i in (body.get("ids") or []) if st.get_item(i)]
                for i in ids:
                    it = st.get_item(i)
                    if it["status"] not in ("Đã đăng", "Đã hẹn trên Facebook"):
                        return self._send(400, {"error": f"Bài {it['file']} chưa đăng nên chưa đăng Story được"})
                    stv = it.get("story") or {}
                    st.update_item(i, story={"st": "wait", "due": stv.get("due") or (it.get("scheduled_at") if it["status"] == "Đã hẹn trên Facebook" else "")
                                             or (it.get("posted_at") or "")[:16]
                                             or fmt_vn(now_vn())[:16], "tries": 0, "force": True})
                _fb_bg("Đăng Story", fbs.poster().story_pending)
                return self._send(200, {"ok": True, "done": len(ids)})
            if action == "items/schedule":
                n = st.set_schedule(body.get("ids") or [], str(body.get("start") or ""), int(body.get("every") or 0))
                if body.get("approve"):
                    st.bulk_items(body.get("ids") or [], "approve")
                    if st.data["settings"].get("fb_schedule", True):
                        _fb_bg("Hẹn giờ trên Facebook", fbs.poster().fb_schedule_pending)
                return self._send(200, {"ok": True, "done": n})
            if action == "browser/show":
                aid = body["account_id"]
                threading.Thread(target=lambda: _safe(fbs.browser_show, aid, body.get("url", "")), daemon=True).start()
                return self._send(202, {"ok": True})
            if action == "bulk":
                allowed = {"group", "owner", "payout", "poster", "method", "post_type", "post_ok_manual", "monetized_manual", "caption_mode", "enabled", "rights_ok", "note",
                           "auto_publish", "extra_text", "hashtags", "style"}
                fields = {k: v for k, v in (body.get("fields") or {}).items() if k in allowed}
                return self._send(200, {"ok": True, "updated": st.bulk_update(list(body.get("page_ids") or []), **fields)})
            if action == "folders":
                root = str(body.get("root") or "").strip()
                if not root:
                    return self._send(400, {"error": "Chọn thư mục gốc trước"})
                return self._send(200, {"ok": True, "created": fbs.make_page_folders(list(body.get("page_ids") or []), root)})
            if action == "group/rename":
                old, new = str(body.get("name", "")).strip(), str(body.get("new", "")).strip()[:60]
                if not new or old not in st.data["groups"]:
                    return self._send(400, {"error": "Tên nhóm không hợp lệ"})
                if new in st.data["groups"]:
                    return self._send(400, {"error": "Đã có nhóm tên này"})
                with st.lock:
                    st.data["groups"][st.data["groups"].index(old)] = new
                    for p in st.data["pages"].values():
                        if p.get("group") == old:
                            p["group"] = new
                    st.save()
                return self._send(200, {"ok": True})
            if action == "group/delete":
                name = str(body.get("name", "")).strip()
                with st.lock:
                    if name in st.data["groups"]:
                        st.data["groups"].remove(name)
                    for p in st.data["pages"].values():
                        if p.get("group") == name:
                            p["group"] = ""          # Page vẫn giữ nguyên, chỉ bỏ khỏi nhóm
                    st.save()
                return self._send(200, {"ok": True})
            if action in ("staff/add", "staff/delete", "group/add", "group/delete"):
                key = "staff" if action.startswith("staff") else "groups"
                name = str(body.get("name", "")).strip()[:60]
                with st.lock:
                    lst = st.data[key]
                    if action.endswith("add") and name and name not in lst:
                        lst.append(name)
                    elif action.endswith("delete") and name in lst:
                        lst.remove(name)
                    st.save()
                return self._send(200, {"ok": True, key: st.data[key]})
            if action == "open-folder":
                pg = st.data["pages"].get(body.get("page_id") or "")
                if not pg:
                    return self._send(400, {"error": "Không thấy Page"})
                folder, _r, why = st.source_folder(pg)
                if folder is None:
                    return self._send(400, {"error": why})
                try:
                    if sys.platform.startswith("win"):
                        os.startfile(str(folder))  # noqa: S606 – mở thư mục video của Page trên máy người dùng
                    else:
                        subprocess.Popen(["xdg-open" if sys.platform.startswith("linux") else "open", str(folder)])  # noqa: S603,S607
                except OSError as e:
                    return self._send(400, {"error": f"Không mở được thư mục: {e}"})
                return self._send(200, {"ok": True, "folder": str(folder)})
            if action == "writer/check":
                w = fbs.poster().writer
                if hasattr(w, "probe"):
                    w.probe()
                return self._send(200, w.status() if hasattr(w, "status") else {})
            if action == "plan/preview":
                ids = [i for i in (body.get("page_ids") or []) if i in st.data["pages"]]
                if not ids:
                    return self._send(400, {"error": "Chọn ít nhất 1 Page"})
                per = max(1, min(int(body.get("per_page") or 1), 50))
                mode = "sched" if body.get("mode") == "sched" else "now"
                times = [str(t) for t in body.get("times") or []]
                if mode == "sched" and (not body.get("day") or not times):
                    return self._send(400, {"error": "Chọn ngày bắt đầu và ít nhất 1 khung giờ"})
                ptype = body.get("post_type") if body.get("post_type") in ("reel", "video") else ""
                return self._send(200, fbs.poster().plan_preview(ids, per, mode, str(body.get("day") or ""), times,
                                                                 "page" if body.get("order") == "page" else "round", ptype))
            if action == "plan/commit":
                items = [x for x in body.get("items") or [] if isinstance(x, dict) and x.get("page_id") in st.data["pages"]]
                if not items:
                    return self._send(400, {"error": "Không có video nào để xếp lịch"})
                with FB_LOCK:
                    running = [k for k in FB_BUSY if k.startswith(("Đợt đăng", "Xếp lịch"))]
                if running:
                    return self._send(409, {"error": "App đang chạy một đợt đăng khác – chờ xong (xem Tiến trình) rồi bấm lại để không đăng trùng."})
                mode = "sched" if body.get("mode") == "sched" else "now"
                ptype = body.get("post_type") if body.get("post_type") in ("reel", "video") else ""
                ok = _fb_bg(f"Xếp lịch {len(items)} Reels" if mode == "sched" else f"Đợt đăng {len(items)} Reels",
                            fbs.poster().plan_commit, items, mode, body.get("caption_mode") or None, ptype,
                            bool(body.get("publish", True)))
                return self._bg_reply(ok)
            if action == "pause":
                try:
                    st_ = _auth.auth().state()
                    who = ((st_.get("user") or {}).get("name") or "") if st_.get("enabled") else os.environ.get("SCOUT_USER", "")
                except Exception:  # noqa: BLE001
                    who = ""
                p = fbs.poster()
                res = p.set_paused(bool(body.get("on")), float(body.get("hours") or 0), str(body.get("reason") or ""), who)
                cancelled = None
                if body.get("on") and body.get("cancel_fb"):
                    ids = [q["id"] for q in st.data["queue"] if q["status"] == "Đã hẹn trên Facebook"]
                    cancelled = p.sched_action(ids, "cancel") if ids else {"done": 0, "notes": []}
                return self._send(200, {**res, "cancelled": cancelled})
            if action == "items/sched":
                op = body.get("op")
                if op not in ("retry", "move", "cancel", "remove"):
                    return self._send(400, {"error": "Thao tác không hợp lệ"})
                ids = [str(i) for i in body.get("ids") or []]
                if not ids:
                    return self._send(400, {"error": "Chưa chọn bài nào"})
                return self._send(200, fbs.poster().sched_action(ids, op, int(body.get("minutes") or 0)))
            if action == "batch":
                ids = [i for i in (body.get("page_ids") or []) if i in st.data["pages"]]
                if not ids:
                    return self._send(400, {"error": "Chọn ít nhất 1 Page"})
                no_rights = [st.data["pages"][i]["name"] for i in ids if not st.rights_ok(st.data["pages"][i])]
                if no_rights:
                    return self._send(400, {"error": "Các Page chưa tick xác nhận quyền đăng video trong thư mục: " + ", ".join(no_rights[:8])})
                per = max(1, min(int(body.get("per_page") or 1), 20))
                ptype = body.get("post_type") if body.get("post_type") in ("reel", "video") else None
                ok = _fb_bg("Đợt đăng bài", fbs.poster().batch, ids, per, body.get("caption_mode") or None,
                            bool(body.get("publish", True)), ptype, str(body.get("schedule_start") or ""),
                            int(body.get("schedule_every") or 0))
                return self._bg_reply(ok)
            if action == "account/delete":
                st.remove_account(body["account_id"])
                return self._send(200, {"ok": True})
            if action == "page":
                pid = body.pop("page_id")
                times = body.get("times")
                if isinstance(times, str):
                    import re
                    body["times"] = sorted({f"{int(h):02d}:{int(m):02d}" for h, m in re.findall(r"(\d{1,2})[:h.](\d{2})", times)
                                            if int(h) < 24 and int(m) < 60})
                if "per_run" in body:
                    body["per_run"] = max(1, min(int(body["per_run"] or 1), 10))
                p = st.update_page(pid, **body)
                return self._send(200, {"ok": True, "page": {k: v for k, v in p.items() if k != "token"}})
            if action == "pick-folder":
                return self._send(200, {"folder": fbs.pick_folder(body.get("initial", ""))})
            if action == "settings":
                with st.lock:
                    S = st.data["settings"]
                    for k in ("no_cross_page_dupes", "trash_posted", "browser_visible", "msg_link", "msg_button", "fb_schedule", "story", "hide_monetized",
                              "daily_on", "daily_rights_ok", "daily_all_pages", "gap_jitter", "shuffle_pages"):
                        if k in body:
                            S[k] = bool(body[k])
                    for k in ("max_per_page_day", "gap_sec", "caption_variants", "sched_gap_s"):
                        if k in body:
                            try:
                                S[k] = max(0, int(body[k]))
                            except (TypeError, ValueError):
                                pass
                    if body.get("caption_spin") in ("rewrite", "variants", "same"):
                        S["caption_spin"] = body["caption_spin"]
                    if "daily_root" in body:
                        import unicodedata
                        r = unicodedata.normalize("NFC", str(body["daily_root"]).strip().strip('"').strip("'"))
                        S["daily_root"] = r.rstrip("\\/") if len(r) > 3 else r
                    if "root_folder" in body:
                        S["root_folder"] = str(body["root_folder"])
                    st.save()
                return self._send(200, {"ok": True})
            if action == "prepare":
                pid, n = body["page_id"], int(body.get("count") or 1)
                if not st.rights_ok(st.data["pages"][pid]):
                    return self._send(400, {"error": "Tick xác nhận quyền đăng video trong thư mục này trước"})
                ok = _fb_bg(f"Tạo bài · {st.data['pages'][pid]['name']}", fbs.poster().prepare, pid, n,
                            body.get("hint", ""))
                return self._bg_reply(ok)
            if action == "item":
                fields = {k: body[k] for k in ("title", "caption") if k in body}
                if body.get("approve"):
                    fields["status"] = ST_APPROVED
                elif body.get("unapprove"):
                    fields["status"] = ST_REVIEW
                return self._send(200, st.update_item(body["id"], **fields))
            if action == "items/bulk":
                return self._send(200, st.bulk_items(body.get("ids") or [], body.get("op", "")))
            if action == "item/delete":
                st.remove_item(body["id"])
                return self._send(200, {"ok": True})
            if action == "item/rewrite":
                ok = _fb_bg(f"Viết lại · {body['id']}", fbs.poster().rewrite, body["id"], body.get("hint", ""))
                return self._bg_reply(ok)
            if action == "publish":
                if body.get("id"):
                    ok = _fb_bg(f"Đăng · {body['id']}", fbs.poster().publish, body["id"])
                else:
                    ok = _fb_bg("Đăng các bài đã duyệt", fbs.poster().publish_approved)
                return self._bg_reply(ok)
        except fbs.GraphError as e:
            return self._send(400, {"error": str(e)})
        except (ValueError, KeyError, PermissionError, FileNotFoundError) as e:
            return self._send(400, {"error": str(e)})
        return self._send(404, {"error": "not found"})

    def _ai_api(self, body: dict):
        """Trợ lý AI + Tin nhắn khách."""
        from urllib.parse import parse_qs, urlparse
        from . import assistant as asm
        from . import inbox as ibm
        path = urlparse(self.path).path
        qs = parse_qs(urlparse(self.path).query)
        who = ""
        try:
            st = _auth.auth().state()
            who = ((st.get("user") or {}).get("email") or "") if st.get("enabled") else ""
        except Exception:  # noqa: BLE001
            pass
        A = asm.assistant()
        try:
            if path == "/api/assistant/threads":
                return self._send(200, {"threads": A.threads(who), "by": A.llm.label(), "shop": A.data.get("shop", "")})
            if path == "/api/assistant/thread":
                t = A.get((qs.get("id") or [""])[0])
                return self._send(200, t or {"id": "", "msgs": []})
            if path == "/api/assistant/ask":
                return self._send(200, A.ask(str(body.get("id") or ""), str(body.get("text") or ""), who))
            if path == "/api/assistant/confirm":
                return self._send(200, A.tools.confirm(str(body.get("action_id") or "")))
            if path == "/api/assistant/delete":
                A.delete(str(body.get("id") or ""))
                return self._send(200, {"ok": True})
            if path == "/api/assistant/shop":
                A.set_shop(str(body.get("text") or ""))
                return self._send(200, {"ok": True})
            I = ibm.inbox()
            if path == "/api/inbox/log":
                return self._send(200, {"log": list(reversed(I.data["log"][-100:]))})
            pid = str(body.get("page_id") or "")
            if path == "/api/inbox/list":
                convs = I.conversations(pid, fresh=bool(body.get("fresh")))
                return self._send(200, {"convs": convs, "cfg": I.page_cfg(pid)})
            if path == "/api/inbox/draft":
                return self._send(200, {"text": I.draft(pid, str(body.get("conv_id") or ""))})
            if path == "/api/inbox/send":
                return self._send(200, I.send(pid, str(body.get("psid") or ""), str(body.get("text") or ""), by=who or "Người dùng"))
            if path == "/api/inbox/page":
                kw = {k: body[k] for k in ("auto", "kb") if k in body}
                return self._send(200, I.set_page(pid, **kw))
        except (asm.AssistantError, ibm.InboxError, OpenAIErrorAlias) as e:
            return self._send(400, {"error": str(e)})
        except Exception as e:  # noqa: BLE001
            return self._send(400, {"error": f"{type(e).__name__}: {str(e)[:300]}"})
        return self._send(404, {"error": "not found"})

    def _video_file(self):
        """Phát video xem trước ở bước 'Xem lại' – chỉ video nằm trong thư mục của Page / thư mục ngày. Hỗ trợ Range."""
        from urllib.parse import parse_qs, urlparse
        from .facebook import service as fbs
        from .facebook.store import VIDEO_EXT
        raw = (parse_qs(urlparse(self.path).query).get("p") or [""])[0]
        try:
            fp = Path(raw).resolve()
        except (OSError, ValueError):
            return self._send(404, {"error": "không thấy video"})
        st = fbs.store()
        roots = []
        for pg in st.data["pages"].values():
            if pg.get("folder"):
                roots.append(pg["folder"])
        if st.daily_root():
            roots.append(st.daily_root())
        ok = fp.suffix.lower() in VIDEO_EXT and fp.is_file()
        if ok:
            ok = False
            for r in roots:
                try:
                    fp.relative_to(Path(r).resolve())
                    ok = True
                    break
                except (ValueError, OSError):
                    continue
        if not ok:
            return self._send(404, {"error": "không thấy video"})
        size = fp.stat().st_size
        start, end = 0, size - 1
        rng = self.headers.get("Range") or ""
        m = re.match(r"bytes=(\d*)-(\d*)", rng)
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:
                start = max(0, size - int(m.group(2)))
            end = min(end, size - 1, start + 4 * 1024 * 1024 - 1)     # mỗi lần tối đa 4 MB
        else:
            end = min(size - 1, 4 * 1024 * 1024 - 1) if size > 8 * 1024 * 1024 else size - 1
        from .facebook.store import video_mime
        self.send_response(206 if (m or end < size - 1) else 200)
        self.send_header("Content-Type", video_mime(fp))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", "private, max-age=300")
        self.end_headers()
        try:
            with open(fp, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(256 * 1024, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _shopee_get(self):
        from urllib.parse import parse_qs, urlparse
        from . import shopee
        from .util import now_vn
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/api/shopee":
            return self._send(200, shopee.public(q.get("part", "")))
        k, day = q.get("kind", ""), f"{now_vn():%Y%m%d_%H%M}"
        xl = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        try:
            if k == "listing":
                return self._send(200, shopee.export_listing(), xl, filename=f"dang_shopee_{day}.xlsx")
            if k == "images":
                return self._send(200, shopee.export_images(), "application/zip", filename=f"anh_shopee_{day}.zip")
            return self._send(200, shopee.export_xlsx(k), xl, filename=f"shopee_{k}_{day}.xlsx")
        except shopee.ShopeeError as e:
            return self._send(400, {"error": str(e)})

    def _pancake_api(self, act, body):
        from . import pancake
        if act.startswith("chat_"):
            from . import pancake_chat
            from .assistant import AssistantError
            by = ""
            try:
                st = _auth.auth().state()
                by = ((st.get("user") or {}).get("email") or "") if st.get("enabled") else ""
            except Exception:  # noqa: BLE001 – chỉ để ghi nhật ký ai gửi
                pass
            if act == "chat_trial_auto" and body.get("on") and self._not_owner():      # cho AI nhắn khách thật: chỉ chủ bật được, ai cũng tắt được
                return None
            try:
                return self._send(200, pancake_chat.api(act, body, by))
            except (pancake.PancakeError, AssistantError, OpenAIErrorAlias) as e:
                return self._send(400, {"error": str(e)})
            except Exception as e:  # noqa: BLE001 – dữ liệu lạ: báo ra màn hình, không kèm chi tiết có khoá
                return self._send(500, {"error": f"Không làm được ({type(e).__name__})"})
        if act == "key":
            names = {}
            try:
                from .facebook import service as fbs
                names = {k: v.get("name") for k, v in fbs.store().data["pages"].items()}
            except Exception:  # noqa: BLE001 – chỉ để hiện tên Page
                pass
            r = pancake.add_tokens(body.get("text"), names)
            return self._send(200 if r["added"] else 400, dict(r, error="\n".join(r["errors"]) or "Dán khoá vào ô trước đã"))
        if act == "clear":
            if pancake.STATE["running"] or pancake.QSTATE["running"]:
                return self._send(409, {"error": "Đang đọc Pancake, chờ xong hoặc bấm Dừng trước đã"})
            pancake.clear_tokens()
            return self._send(200, {"ok": True})
        if act == "start":
            try:
                pancake.start(body)
            except pancake.PancakeError as e:
                return self._send(400, {"error": str(e)})
            return self._send(202, {"ok": True})
        if act == "quick":
            try:
                pancake.quick_start(body.get("pages"))
            except pancake.PancakeError as e:
                return self._send(400, {"error": str(e)})
            return self._send(202, {"ok": True})
        if act == "cancel":
            pancake.CANCEL.set()
            return self._send(200, {"ok": True})
        return self._send(404, {"error": "Không có chức năng này"})

    def _save_settings(self, body):
        values = {
            "SERPAPI_API_KEY": body.get("serpapi"), "APIFY_TOKEN": body.get("apify"), "ANTHROPIC_API_KEY": body.get("ai"),
            "GEMINI_API_KEY": body.get("gemini"), "OPENAI_API_KEY": body.get("openai"),
            "META_API_KEY": body.get("muse"), "CAPTION_AI": body.get("caption_ai"), "AI_GATEWAY_API_KEY": body.get("vercel"),
            "VERCEL_IMG_MODEL": body.get("vercel_img"), "VERCEL_CHECK_MODEL": body.get("vercel_check"), "OPENAI_MODEL": body.get("openai_model"), "SCOUT_AI_PROVIDER": body.get("ai_provider"),
            "GOOGLE_SHEET_ID": _sheet_id(body.get("sheet_id")), "SCOUT_SINK": body.get("sink"),
        }
        sa = body.get("sa_json")
        if sa:
            try:
                info = json.loads(sa)
                assert info.get("client_email") and info.get("private_key")
            except (json.JSONDecodeError, AssertionError, AttributeError):
                return self._send(400, {"error": "File service account không hợp lệ (cần file JSON tải từ Google Cloud)"})
            from . import teamkeys
            old, se, em = teamkeys.main_email(), teamkeys.staff_email(), str(info["client_email"]).lower()
            if se and em == se:
                return self._send(400, {"error": "Đây là khoá Google cho nhân viên – ô này cần khoá Google chính của máy quản lý"})
            if se and old and not old.startswith("(") and em != old:
                return self._send(400, {"error": f"Tab tài khoản đang khoá theo {old} – hãy tạo khoá mới cho chính service account đó"})
            teamkeys.write_sa_text(data_dir() / teamkeys.MAIN_REL, sa)
            values["GOOGLE_SERVICE_ACCOUNT_FILE"] = teamkeys.MAIN_REL
        save_env(values)
        return self._send(200, {"ok": True, "settings": _settings_status()})


SHARED_KEYS = ["APIFY_TOKEN", "SERPAPI_API_KEY", "GEMINI_API_KEY", "CAPTION_AI", "META_API_KEY", "AI_GATEWAY_API_KEY", "VERCEL_IMG_MODEL", "VERCEL_CHECK_MODEL", "OPENAI_API_KEY", "OPENAI_MODEL", "ANTHROPIC_API_KEY", "SCOUT_AI_PROVIDER", "GOOGLE_SHEET_ID", "SCOUT_SINK"]


def export_config(include: list[str] | None = None) -> dict:
    """File cấu hình rút gọn để gửi cho nhân viên: chỉ các nhóm khoá được chọn; không bao giờ kèm khoá Google chính."""
    from . import teamkeys
    return teamkeys.build_export(include)


def _secure_secrets():
    from . import teamkeys
    from .config import secure_env_file
    secure_env_file()
    teamkeys.secure_sa_files()
    from .facebook import service as fbs
    fbs.telegram().token()                      # tự mã hoá mã bot cũ


def import_config(content: str) -> None:
    try:
        data = json.loads(content)
        assert data.get("format") == "productscout-config"
    except (json.JSONDecodeError, AssertionError, AttributeError):
        raise ValueError("File không phải cấu hình MKT-TALLC (cau_hinh_MKT-TALLC.json)")
    values = {k: v for k, v in (data.get("values") or {}).items() if k in SHARED_KEYS}
    sa = data.get("service_account_json") or ""
    if sa:
        from . import teamkeys
        teamkeys.write_sa_text(data_dir() / teamkeys.MAIN_REL, sa)
        values["GOOGLE_SERVICE_ACCOUNT_FILE"] = teamkeys.MAIN_REL
    save_env(values)
    tok = str(data.get("telegram_bot_token") or "").strip()
    if tok:                                         # dùng chung bot của quản lý – máy này liên kết Telegram riêng
        try:
            from .facebook import service as fbs
            tg = fbs.telegram()
            if not tg.relay() and tg.token() != tok:
                tg.set_token(tok)
        except Exception:  # noqa: BLE001
            pass


def _sheet_id(v: str | None) -> str | None:
    """Chấp nhận cả link Google Sheets lẫn ID."""
    if not v:
        return v
    import re
    m = re.search(r"/spreadsheets/d/([a-zA-Z0-9_-]+)", v)
    return m.group(1) if m else v.strip()


def _safe(fn):
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return None


def start_services(cfg_path=None):
    """Chuẩn bị file người dùng + lịch tự đăng + 2 agent (dùng chung cho chế độ trình duyệt và cửa sổ riêng)."""
    global CFG_PATH
    CFG_PATH = cfg_path
    ensure_user_files()
    updates.start()
    _safe(_secure_secrets)                      # bản cũ lưu khoá dạng chữ → mã hoá DPAPI
    import threading as _th
    _th.Thread(target=lambda: _safe(_auth.auth().restore), daemon=True).start()   # nhớ đăng nhập lần trước
    if edition.KD:                              # KD-TALLC chỉ lo chat Pancake: không đăng bài, không Telegram, không quảng cáo
        from . import pancake_trial
        pancake_trial.start_guard()
        return
    try:
        from .facebook import service as fbs
        fbs.poster().start_scheduler()          # lịch tự đăng chạy khi app đang mở
        fbs.telegram().start()                  # thông báo bài lỗi qua Telegram + nút Đăng lại
        from . import inbox as _ib
        _ib.inbox().start()                     # tự trả lời tin nhắn khách (chỉ Page đã bật)
    except Exception as e:  # noqa: BLE001
        print("Không khởi động được lịch tự đăng:", e)
    try:
        from . import pancake_trial
        pancake_trial.start_guard()             # đang bật chạy thử AI trực Page thì chạy tiếp (chỉ gửi ở Page chủ đã bật tự trả lời)
    except Exception as e:  # noqa: BLE001
        print("Không chạy tiếp được phần chạy thử AI:", e)
    try:
        from .ads import service as ads
        ads.start_alerts()
    except Exception as e:  # noqa: BLE001
        print("Không khởi động được cảnh báo quảng cáo:", e)
    try:
        from .agents import service as ags
        ags.init(_agent_run_products, _agent_run_videos, _agent_history,
                 lambda: _saved_conditions(load_config(CFG_PATH)))
    except Exception as e:  # noqa: BLE001
        print("Không khởi động được agent:", e)


def make_server(port=8765):
    for p in range(port, port + 20):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", p), Handler)
            applock.URL["v"] = f"http://127.0.0.1:{p}"
            return srv, applock.URL["v"]
        except OSError:
            continue
    raise SystemExit("Không mở được cổng mạng cục bộ (8765–8784 đều bận)")


def find_running(port=8765, timeout=0.6, ids: tuple = ()) -> str:
    """URL của MKT-TALLC đang chạy sẵn trên máy (để không mở 2 bản), hoặc ''."""
    import urllib.request
    for p in range(port, port + 20):
        url = f"http://127.0.0.1:{p}"
        try:
            with urllib.request.urlopen(url + "/api/ping", timeout=timeout) as r:
                if json.loads(r.read().decode()).get("app") in (ids or edition.known_ids()):
                    return url
        except Exception:  # noqa: BLE001
            continue
    return ""


SHOW_HOOK = {"fn": None}
SEEN: dict = {}                # trình duyệt vừa mở giao diện (để kiểm thử cửa sổ Chrome)       # cửa sổ desktop đăng ký hàm "hiện cửa sổ" ở đây


def serve(cfg_path=None, port=8765, open_browser=True):
    start_services(cfg_path)
    srv, url = make_server(port)
    print("=" * 60)
    print(f"  MKT-TALLC {__version__} đang chạy tại {url}")
    print(f"  Thư mục dữ liệu: {data_dir()}")
    print("  Đóng cửa sổ này để thoát ứng dụng.")
    print("=" * 60)
    if open_browser:
        def _open():
            from .desktop import no_chrome, open_in_chrome
            if open_in_chrome(url, app=False) is None:
                no_chrome()
        threading.Timer(0.8, _open).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


PAGE = r"""<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>MKT-TALLC</title><link rel="icon" type="image/png" href="data:image/png;base64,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">
<style>
:root{--ink:#1d2433;--mute:#667085;--line:#e4e7ec;--bg:#f6f7f9;--acc:#0f766e;--acc2:#e6f4f1;--warn:#b45309;--bad:#b42318}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--ink);background:var(--bg)}
header{padding:16px 28px;border-bottom:1px solid var(--line);background:#fff;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
h1{font-size:18px;margin:0}header p{margin:2px 0 0;color:var(--mute);font-size:13px}
.tabs button{background:none;border:1px solid var(--line);color:var(--ink);width:auto;margin:0 0 0 6px;padding:7px 14px;font-weight:500;font-size:14px}
.tabs button.on{background:var(--acc);color:#fff;border-color:var(--acc)}
main{padding:20px 28px;max-width:1200px;margin:0 auto}.grid{display:grid;grid-template-columns:360px 1fr;gap:20px}@media(max-width:900px){.grid{grid-template-columns:1fr}}
.card{background:#fff;border:1px solid var(--line);border-radius:10px;padding:18px}
label{display:block;font-weight:600;margin:12px 0 4px;font-size:13px}input,textarea,select{width:100%;padding:8px 10px;border:1px solid var(--line);border-radius:7px;font:inherit;background:#fff}
textarea{min-height:90px}.row{display:flex;gap:14px;flex-wrap:wrap}.row label,.chk{font-weight:400;display:flex;gap:7px;align-items:center;margin:6px 0}
.row input,.chk input{width:auto}button{margin-top:16px;width:100%;padding:11px;border:0;border-radius:8px;background:var(--acc);color:#fff;font-weight:600;font-size:15px;cursor:pointer}
button.ghost{background:#fff;color:var(--ink);border:1px solid var(--line);font-weight:500}button:disabled{opacity:.5;cursor:wait}
.bar{height:8px;background:var(--line);border-radius:4px;overflow:hidden;margin:10px 0 6px}.bar i{display:block;height:100%;background:var(--acc);width:0;transition:width .3s}
.pill{display:inline-block;font-size:12px;padding:2px 9px;border-radius:99px;margin:2px 4px 2px 0}.y{background:#d1fadf}.n{background:#fef0c7}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;padding:8px;border-bottom:1px solid var(--line);vertical-align:top}th{font-size:12px;color:var(--mute);font-weight:600}
td.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}.st{font-size:12px;padding:2px 8px;border-radius:99px;white-space:nowrap}
.s-uu{background:#d1fadf}.s-nho{background:#d6e4ff}.s-xm{background:#fef0c7}.s-bo{background:#fee4e2}
.log{font-size:13px;max-height:300px;overflow:auto}.log div{padding:4px 0;border-bottom:1px dashed var(--line)}.LỖI{color:var(--bad)}.BỎ{color:var(--warn)}
.muted{color:var(--mute);font-size:13px}a{color:var(--acc)}h2{font-size:15px;margin:0 0 8px}.note{background:var(--acc2);border-radius:8px;padding:10px 12px;font-size:13px;margin-top:10px}
.hide{display:none!important}
.srow{display:flex;gap:10px}.srow input{flex:1;font-size:16px;padding:10px 12px}
.frow{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;margin-top:12px}.flab{font-size:13px;color:var(--mute)}
.frow .chk{margin:0}select.sm,input.sm{width:auto;padding:6px 8px;font-size:14px}button.sm{font-size:13px}
.chips{display:inline-flex;gap:6px;flex-wrap:wrap}.chips b{font-weight:500;font-size:13px;padding:4px 10px;border-radius:7px;background:#eef2f6;cursor:pointer;user-select:none}
.chips b.on{background:var(--acc);color:#fff}
.vgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(178px,1fr));gap:14px;margin-top:16px}
.vc{border:1px solid var(--line);border-radius:10px;overflow:hidden;background:#fff;display:flex;flex-direction:column}
.vc.sel{outline:2px solid var(--acc)}.vc.done{opacity:.6}
.vth{position:relative;aspect-ratio:9/13;background:#1d2433;display:block}
.vth img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;display:block}.vth .ph{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;color:#98a2b3;font-size:13px}
.vth .hot{position:absolute;top:8px;left:8px;background:#fff1e6;color:#c2410c;font-size:12px;font-weight:600;padding:2px 8px;border-radius:6px}
.vth .pf{position:absolute;bottom:8px;left:8px;background:rgba(0,0,0,.65);color:#fff;font-size:11px;padding:1px 7px;border-radius:5px}
.vth .du{position:absolute;bottom:8px;right:8px;background:rgba(0,0,0,.65);color:#fff;font-size:11px;padding:1px 6px;border-radius:5px}
.vth input{position:absolute;top:8px;right:8px;width:20px;height:20px;accent-color:var(--acc);cursor:pointer}
.lbgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(270px,1fr));gap:14px;margin-top:16px}
.lbc{border:1px solid var(--line);border-radius:12px;overflow:hidden;background:var(--card);display:flex;flex-direction:column}
.lbc .vth{aspect-ratio:4/3}.lbc .vth img,.lbc .vth video{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;background:#1d2433}
.lbb{padding:10px 12px 12px;font-size:13px;display:flex;flex-direction:column;gap:6px;flex:1}
.lbt{white-space:pre-line;display:-webkit-box;-webkit-line-clamp:5;-webkit-box-orient:vertical;overflow:hidden;cursor:pointer;overflow-wrap:anywhere}.lbt.open{display:block}
.lbw{display:flex;flex-wrap:wrap;gap:5px}.lbw span{font-size:11.5px;padding:2px 8px;border-radius:999px;background:var(--line)}
.lba{display:flex;flex-wrap:wrap;gap:6px 12px;margin-top:auto;padding-top:6px;font-size:12.5px}.lba a{color:var(--acc);cursor:pointer}
.vb{padding:8px 10px 10px;font-size:13px}.vcap{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;font-weight:500;min-height:36px}
.vch{color:var(--mute);font-size:12px;margin:2px 0 6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.vst{display:grid;grid-template-columns:auto 1fr;gap:1px 10px;font-size:12px}.vst span:nth-child(odd){color:var(--mute)}.vst span:nth-child(even){font-weight:600;font-variant-numeric:tabular-nums}
.vint{margin-top:5px;font-size:12px;color:#6d28d9;font-weight:500}.vdone{margin-top:5px;font-size:12px;color:var(--warn)}
.fbtabs{display:flex;gap:6px;align-items:center;margin-bottom:14px;flex-wrap:wrap}.fbtabs b{font-weight:500;padding:7px 14px;border-radius:8px;background:#fff;border:1px solid var(--line);cursor:pointer}
.fbtabs b.on{background:var(--acc);color:#fff;border-color:var(--acc)}
.fbform{display:grid;grid-template-columns:150px 1fr;gap:8px 12px;align-items:center;max-width:760px}.fbform label{margin:0}
.fbform button,.fbform #fb_connmsg{grid-column:2}
.pg{border:1px solid var(--line);border-radius:10px;padding:14px;margin-top:12px;display:grid;grid-template-columns:52px 1fr;gap:12px}
.pg img{width:52px;height:52px;border-radius:50%;object-fit:cover;background:#eef2f6}
.pg h3{margin:0;font-size:15px}.pg .row2{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:8px 14px;margin-top:10px}
.pg label{font-size:12px;margin:0 0 3px}.pg input,.pg select,.pg textarea{font-size:14px;padding:6px 8px}
.pg .acts{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;align-items:center}.pg .acts button{width:auto;margin:0;padding:7px 14px;font-size:14px}
.badge{font-size:11px;padding:1px 7px;border-radius:6px;background:#eef2f6;margin-left:6px}.badge.ok{background:#d1fadf}.badge.no{background:#fee4e2}
.qi{border:1px solid var(--line);border-radius:10px;padding:12px;margin-bottom:10px;display:grid;grid-template-columns:1fr 240px;gap:12px}
.qi textarea{min-height:200px;font-size:14px}.qi input{font-size:14px}.qi .qside{font-size:13px}.qi .qside button{width:100%;margin:6px 0 0;padding:7px;font-size:13px}
.st2{display:inline-block;font-size:12px;padding:2px 8px;border-radius:99px;background:#eef2f6}.st2.done{background:#d1fadf}.st2.err{background:#fee4e2}.st2.appr{background:#d6e4ff}.st2.rev{background:#fef0c7}
.vprog{margin-top:12px;border:1px solid var(--line);border-radius:8px;padding:8px 12px;font-size:13px;background:#f8fafc}
.vprog div{display:flex;justify-content:space-between;gap:12px;padding:3px 0}.vprog b{font-weight:600}
.vbar{position:sticky;bottom:0;margin-top:16px;background:#fff;border:1px solid var(--line);border-radius:10px;padding:10px 14px;display:flex;justify-content:space-between;align-items:center;box-shadow:0 -4px 14px rgba(16,24,40,.06)}
.cond{border:1px solid var(--line);border-radius:8px;padding:4px 12px 12px;margin:14px 0 4px}.cond legend{font-weight:600;font-size:13px;padding:0 4px}
.two{display:flex;gap:6px;align-items:center}.two input{flex:1;min-width:0}.steps{margin:6px 0 0;padding-left:18px;font-size:13px;color:var(--mute)}
.ag{display:grid;grid-template-columns:1fr 1fr;gap:16px}@media(max-width:1000px){.ag{grid-template-columns:1fr}}
.agh{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}.agh h2{margin:0}
.msgs{height:340px;overflow:auto;border:1px solid var(--line);border-radius:8px;padding:10px;background:#fafbfc;margin-top:10px}
.m{margin:6px 0;padding:8px 10px;border-radius:9px;white-space:pre-wrap;font-size:14px;max-width:92%}.m.u{background:var(--acc);color:#fff;margin-left:auto}
.m.a{background:#fff;border:1px solid var(--line)}.m small{display:block;opacity:.6;font-size:11px}
.ask{display:flex;gap:8px;margin-top:8px}.ask textarea{min-height:44px;height:44px}.ask button{width:auto;margin:0;padding:0 16px}
.agset{display:grid;grid-template-columns:1fr 1fr;gap:4px 12px}.agset label{margin:8px 0 2px}details summary{cursor:pointer;font-weight:600;font-size:13px;margin-top:12px}
.notes div{display:flex;justify-content:space-between;gap:8px;font-size:13px;padding:4px 0;border-bottom:1px dashed var(--line)}.notes a{cursor:pointer}
/* ---- Giao diện tối, menu trái như ReelHub ---- */
:root{--ink:#e7e9ee;--mute:#8b919c;--line:#2c3036;--bg:#16181b;--card:#1e2024;--card2:#24272c;--acc:#3ecf8e;--acc2:#183a2c;--warn:#f0b35a;--bad:#f87171}
body{background:var(--bg);color:var(--ink);padding-left:232px}
.side{position:fixed;left:0;top:0;bottom:0;width:232px;background:#1b1d20;border-right:1px solid var(--line);display:flex;flex-direction:column;padding:14px 10px;z-index:5}
.brand{font-size:17px;padding:4px 10px 14px;color:#fff}.brand b{color:var(--acc)}.brand .logo{width:26px;height:26px;border-radius:50%;vertical-align:-7px;margin-right:4px}
#nav{flex:1;overflow:auto}.side .sec{font-size:11px;color:var(--mute);margin:14px 10px 4px;text-transform:none}
.side a{display:flex;align-items:center;gap:10px;padding:8px 10px;border-radius:8px;color:#cfd3da;text-decoration:none;font-size:14px;cursor:pointer}
.side a i{font-style:normal;width:18px;text-align:center;opacity:.85}.side a:hover{background:#25282d}.side a.on{background:#2a2e34;color:#fff}
.side .cnt{margin-left:auto;font-size:11px;background:var(--acc);color:#0b2a1c;border-radius:99px;padding:0 7px}.side .cnt:empty{display:none}
.sidefoot{border-top:1px solid var(--line);padding-top:8px}.me{display:flex;gap:10px;align-items:center;margin-top:8px;padding:10px;border:1px solid var(--line);border-radius:10px;background:#202226}
.me .av,.pav{width:30px;height:30px;border-radius:50%;background:#e8833a;color:#fff;display:inline-flex;align-items:center;justify-content:center;font-weight:700;font-size:13px;flex:none;object-fit:cover}
.topbar{display:flex;gap:12px;align-items:center;padding:10px 24px;border-bottom:1px solid var(--line);background:#1b1d20;position:sticky;top:0;z-index:4}
.pillg{background:var(--acc2);color:var(--acc);border:1px solid #23573f;border-radius:99px;padding:3px 12px;font-size:13px;font-weight:600}
.phead{padding:16px 24px 0;display:flex;align-items:center;gap:16px;flex-wrap:wrap}.phead h1{font-size:19px;margin:0;color:#fff}
.subs{display:inline-flex;background:#202226;border:1px solid var(--line);border-radius:9px;padding:3px;gap:2px}.subs:empty{display:none}
.subs b{font-weight:500;font-size:13px;padding:5px 12px;border-radius:7px;cursor:pointer;color:#cfd3da}.subs b.on{background:#33373e;color:#fff}
main{max-width:none;padding:16px 24px}
.card,.accbox{background:var(--card);border-color:var(--line)}input,textarea,select{background:#15171a;color:var(--ink);border-color:#353941}
button.ghost{background:#24272c;color:var(--ink);border-color:#353941}button{color:#08160f}button.ghost{color:var(--ink)}
.note{background:#1d2b24;color:#cfe9dc}.chips b{background:#2a2d33;color:#cfd3da}.chips b.on{background:var(--acc);color:#08160f}
th{color:var(--mute)}td,th{border-color:var(--line)}.y{background:#16422c}.n{background:#4a3a14}
.st2{background:#2c3036;color:#d7dbe0}.st2.done{background:#16422c;color:#7ee2ad}.st2.err{background:#4a1d1d;color:#fca5a5}.st2.appr{background:#1d3150;color:#9cc2ff}.st2.rev{background:#4a3a14;color:#f6d18a}
.s-uu{background:#16422c}.s-nho{background:#1d3150}.s-xm{background:#4a3a14}.s-bo{background:#4a1d1d}
.badge{background:#2c3036}.badge.ok{background:#16422c}.badge.no{background:#4a1d1d}.pg{border-color:var(--line)}.pg img{background:#2c3036}
.vprog{background:#1b1d20}.vbar{background:#1e2024;border-color:var(--line);box-shadow:0 -4px 14px rgba(0,0,0,.4)}.msgs{background:#181a1d}.m.a{background:var(--card2);border-color:var(--line)}
.m.u{color:#08160f}.qi{border-color:var(--line)}.cond{border-color:var(--line)}a{color:var(--acc)}
.tag{display:inline-block;font-size:12px;padding:1px 8px;border-radius:6px;background:#2c3036;color:#cfd3da;margin:1px 4px 1px 0;white-space:nowrap}
.tag.t-ok{background:#16422c;color:#7ee2ad}.tag.t-no{background:#4a1d1d;color:#fca5a5}.tag.t-unk{background:#4a3a14;color:#f6d18a}.tag.t-br{background:#163a4a;color:#8fd3f5}
.tbl{overflow:auto;margin-top:10px;border:1px solid var(--line);border-radius:10px}.tbl table th{background:#202226;position:sticky;top:0}
.tbl tr:hover td{background:#22252a}.selrow td{background:#1b2f25!important}.pcell{display:flex;gap:10px;align-items:center}.pcell small{font-size:11px}
.accbox{border:1px solid var(--line);border-radius:12px;padding:12px;margin-top:12px}.acch{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.acch .acts{margin-left:auto;display:flex;gap:6px}.acch .acts button,.icon{width:auto;margin:0;padding:5px 10px;font-size:13px}
.dot{width:9px;height:9px;border-radius:50%;background:var(--acc)}.bulk{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:12px;padding:8px 10px;background:#202226;border:1px solid var(--line);border-radius:9px}
.li{padding:6px 0;border-bottom:1px dashed var(--line)}.clip{overflow:hidden;text-overflow:ellipsis;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;font-size:13px}
#namebox .card{background:var(--card)}.vcard,.vc{background:var(--card);border-color:var(--line)}
.grp{display:grid;grid-template-columns:300px 1fr;gap:16px}@media(max-width:1000px){.grp{grid-template-columns:1fr}}
.gitem{display:flex;justify-content:space-between;padding:9px 12px;border-radius:8px;cursor:pointer;border:1px solid var(--line);margin-top:6px}.gitem:hover{background:#25282d}.gitem.on{background:var(--acc2);border-color:#23573f}
.glist{max-height:520px;overflow:auto;border:1px solid var(--line);border-radius:9px;margin-top:6px}.grow{display:flex;align-items:center;gap:10px;padding:7px 10px;border-bottom:1px solid var(--line);cursor:pointer;font-size:14px}
.grow>span:not(.pav){flex:1}.grow a{cursor:pointer;color:var(--bad)}.grow input{width:auto;margin:0}.gchip{display:inline-block;padding:4px 12px;border-radius:99px;background:#2a2d33;cursor:pointer;font-weight:500;font-size:13px}
.gchip.on{background:var(--acc);color:#08160f}.gchip small{opacity:.7}a[onclick]{cursor:pointer}
.tiles{display:grid;grid-template-columns:repeat(6,1fr);gap:12px;margin-top:14px}
.dbar{height:10px;background:var(--acc);border-radius:3px;min-width:1px}.dwk td{background:rgba(255,255,255,.025)}
button.danger{background:#b42318!important;color:#fff!important;border-color:#b42318!important}
.simb{position:absolute;left:8px;bottom:34px;background:rgba(0,0,0,.7);color:#fff;font-size:12px;font-weight:700;padding:3px 8px;border-radius:999px}
.simb.hi{background:#1f9d5c}.simb.mid{background:#b7791f}
.alrule{border:1px solid var(--line);border-radius:12px;padding:12px 14px;margin-top:10px}.alrule .agset{grid-template-columns:repeat(3,minmax(0,1fr))}
tr.adtot td{font-weight:700;background:rgba(62,207,142,.08);border-bottom:2px solid var(--line);position:sticky;top:0}
.chips b small{opacity:.75;font-weight:400;margin-left:4px}.chips b .x{margin-left:6px;opacity:.6}.chips b .x:hover{opacity:1}.tile{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.tile small{color:var(--mute);display:block}.tile b{font-size:20px;color:#fff}@media(max-width:1100px){.tiles{grid-template-columns:repeat(3,1fr)}}
.sw{position:relative;display:inline-block;width:38px;height:21px}.sw input{opacity:0;width:0;height:0}.sw i{position:absolute;inset:0;background:#3a3e45;border-radius:99px;cursor:pointer;transition:.2s}
.sw i:before{content:"";position:absolute;width:15px;height:15px;left:3px;top:3px;background:#fff;border-radius:50%;transition:.2s}.sw input:checked+i{background:var(--acc)}.sw input:checked+i:before{transform:translateX(17px)}
input.bud{width:110px;text-align:right}.tag.t-mon{background:#4a3a14;color:#f6d18a}
.vgrid2{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:10px;margin-top:12px;max-height:420px;overflow:auto}
.vpick{display:flex;gap:10px;border:1px solid var(--line);border-radius:10px;padding:8px;cursor:pointer;font-size:13px}.vpick img{width:70px;height:90px;object-fit:cover;border-radius:6px;flex:none}
.vpick.on{border-color:var(--acc);background:var(--acc2)}
.daily{border:1px solid var(--line);border-radius:10px;padding:10px 12px;margin:10px 0;background:#1b1f1c}
.steps{display:flex;flex-wrap:wrap;gap:4px;margin:8px 0 2px}.steps .sp{font-size:11.5px;padding:3px 8px;border-radius:12px;background:#24262b;color:#9aa0a6;border:1px solid #2e3136;white-space:nowrap}
.steps .sp.done{background:#173528;color:#5fd39a;border-color:#245a40}.steps .sp.doing{background:#1d2b44;color:#8ab4ff;border-color:#2c4d82;animation:pl 1.2s infinite}
.steps .sp.error{background:#3a1d1d;color:#ff8a80;border-color:#6b2a2a}.steps .sp.skip{opacity:.55;text-decoration:line-through}
@keyframes pl{50%{opacity:.55}}
.brv{border:1px solid #2e3136;border-radius:12px;margin-top:14px;overflow:hidden;background:#15161a}
.brv .bar2{display:flex;gap:6px;align-items:center;padding:8px;border-bottom:1px solid #2e3136;flex-wrap:wrap}
.brv .bar2 button{width:auto;margin:0;padding:6px 10px}.brv .bar2 input{flex:1;min-width:200px;margin:0}
.brv .scr{position:relative;background:#000;cursor:pointer;outline:none}.brv .scr img{width:100%;display:block;user-select:none}
.brv .ov{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;color:#ccc;background:rgba(0,0,0,.35);pointer-events:none}
.badge{font-size:12px;padding:3px 9px;border-radius:10px;background:#173528;color:#5fd39a}.badge.bad{background:#3a1d1d;color:#ff8a80}.badge.mid{background:#33301a;color:#e8d36b}
.drop{border:2px dashed #3a3d43;border-radius:12px;padding:22px 26px;text-align:center;cursor:pointer;min-width:260px;color:#cfd3d8}
.drop:focus,.drop.over{border-color:var(--acc);outline:none;background:#173528}
.pgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:12px;margin-top:10px}
.pc{border:1px solid #2e3136;border-radius:10px;overflow:hidden;background:#16171b;display:flex;flex-direction:column}
.pc img{width:100%;aspect-ratio:1;object-fit:cover;background:#0d0e10}.pc .b{padding:8px;font-size:13px;display:flex;flex-direction:column;gap:4px;flex:1}
.pc .pr{color:#ff9e7a;font-weight:600}.pc button{margin:0;width:auto;padding:5px 10px}
.igrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px;margin-top:8px}
.ic{position:relative;border:1px solid #2e3136;border-radius:8px;overflow:hidden}.ic img{width:100%;display:block;aspect-ratio:1;object-fit:cover;background:#0d0e10;cursor:zoom-in}
.ic .ia{display:flex;gap:4px;padding:5px;align-items:center}.ic .ia a,.ic .ia button{font-size:12px;padding:3px 7px;margin:0;width:auto}
.ic input[type=checkbox]{position:absolute;top:6px;left:6px;width:18px;height:18px}
.ipg{margin:8px 0;display:block}.ipg .igt{font-size:12.5px;color:#9aa0a6;margin-bottom:5px;font-weight:600}.chips{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.chip{display:inline-block;line-height:1.3;height:auto;border:1px solid #3a3d43;background:#1b1d21;color:#d6d9dd;border-radius:16px;padding:5px 11px;font-size:13px;cursor:pointer;user-select:none;width:auto;margin:0}
.chip:hover{border-color:#5a5e66}.chip.on{background:#173528;border-color:#2f8f5d;color:#7ee2ac}.chip.on::before{content:"✓ "}
.chip .x{margin-left:6px;opacity:.6}
.slotbox{border:1px solid #2e3136;border-radius:10px;padding:10px 12px;margin:6px 0 4px;background:#17181c}
.tslot{display:inline-flex;align-items:center;gap:2px;border:1px solid #3a3d43;border-radius:8px;padding:2px 4px 2px 8px;background:#1b1d21}
.tslot input{width:auto;margin:0;padding:3px 4px;border:0;background:transparent}.tslot b{cursor:pointer;opacity:.6;padding:0 4px}
.thumb{position:relative}.thumb img{height:90px;border-radius:8px;border:1px solid #2e3136}.thumb b{position:absolute;top:-6px;right:-6px;background:#3a1d1d;color:#ff8a80;border-radius:50%;width:20px;height:20px;text-align:center;line-height:20px;cursor:pointer;font-size:12px}
.dlog{margin:6px 0 2px;border-top:1px solid #2a2c31}.dlog .r{display:flex;align-items:center;gap:10px;padding:6px 2px;border-bottom:1px solid #222429;font-size:13.5px}
.dlog .r .ic{width:18px;text-align:center}.dlog .r.done .ic{color:#4cc38a}.dlog .r.error .ic{color:#ff7b72}.dlog .r.doing{font-weight:600}.dlog .r.doing .ic{color:#8ab4ff}
.dlog .r .tm{margin-left:auto;color:#9aa0a6;font-size:12.5px;white-space:nowrap}.dlog .r .dt{color:#9aa0a6;font-size:12px;font-weight:400}
.spin{display:inline-block;animation:sp 1s linear infinite}@keyframes sp{to{transform:rotate(360deg)}}
.nowcard{border:1px solid #2e3136;border-radius:10px;padding:10px 12px;margin:8px 0;background:#17181c}
.nowcard .hd{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.nowcard .cap{color:#9aa0a6;font-size:12.5px;margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#bpanel{position:fixed;right:18px;bottom:18px;width:400px;max-height:70vh;display:flex;flex-direction:column;background:#1b1c20;border:1px solid #33363c;border-radius:14px;box-shadow:0 10px 30px rgba(0,0,0,.45);z-index:900}
#bpanel .bh{display:flex;align-items:center;gap:8px;padding:12px 14px 6px}#bpanel .bl{overflow:auto;padding:0 10px 6px}
#bpanel .bi{padding:9px 4px;border-bottom:1px solid #26282d}#bpanel .bi .f{font-weight:600;font-size:13.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#bpanel .bi .m{color:#9aa0a6;font-size:12px;margin:2px 0 0;padding:0}#bpanel .bi .f{margin:0;padding:0}.dots{display:flex;align-items:center;gap:0;margin-top:6px}.dots i{width:9px;height:9px;border-radius:50%;background:#3a3d43;display:inline-block}
.dots b{height:2px;width:18px;background:#3a3d43;display:inline-block}.dots i.done,.dots b.done{background:#4cc38a}.dots i.doing{background:#8ab4ff;box-shadow:0 0 0 3px rgba(138,180,255,.25)}.dots i.error{background:#ff7b72}
#bpanel .bf{display:flex;gap:8px;padding:8px 12px 12px;border-top:1px solid #26282d}
.aiwrap{display:grid;grid-template-columns:260px 1fr;gap:14px}.aiside{max-height:calc(100vh - 150px);overflow:auto}
.aithread{padding:8px 10px;border-radius:8px;cursor:pointer;display:flex;gap:6px;align-items:center}.aithread:hover{background:#24272c}.aithread.on{background:#1f3a2c}
.aithread span{flex:1;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;font-size:13.5px}.aithread b{opacity:.5;font-weight:400}
.aimain{display:flex;flex-direction:column;min-height:calc(100vh - 150px)}.aimsgs{flex:1;overflow:auto;min-height:300px;max-height:calc(100vh - 330px);padding:6px 2px}
.bub{max-width:82%;padding:9px 13px;border-radius:12px;margin:6px 0;line-height:1.5;font-size:14px;word-wrap:break-word}
.bub.u{margin-left:auto;background:#1f3a2c;border:1px solid #2b5a40}.bub.a{background:#1e2126;border:1px solid #2e3136}.bub.a ul{margin:4px 0 4px 18px;padding:0}
.bub small{display:block;opacity:.55;font-size:11px;margin-top:4px}.bub.typing{opacity:.7}
.aicard{border:1px solid #3b6b4f;background:#13241b;border-radius:12px;padding:10px 13px;margin:6px 0;max-width:86%}
.aicard .l{font-size:12.5px;color:#cfd3d7}.aiin{display:flex;gap:8px}.aiin textarea{margin:0;resize:vertical}
.ibwrap{display:grid;grid-template-columns:320px 1fr;gap:14px;margin-top:14px}.ibside{max-height:560px;overflow:auto;padding:8px}
.ibc{padding:9px 10px;border-radius:8px;cursor:pointer;border-bottom:1px solid #26292e}.ibc:hover{background:#24272c}.ibc.on{background:#1f3a2c}
.ibc .t{font-size:12.5px;color:#9aa0a6;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
@media(max-width:1000px){.aiwrap,.ibwrap{grid-template-columns:1fr}}
.scbar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;background:#1b1d21;border:1px solid #2e3136;border-radius:10px;padding:8px 12px;margin:8px 0}
.rpsteps{display:flex;gap:12px;margin-bottom:12px}.rpstep{flex:1;display:flex;align-items:center;gap:8px;padding:10px 4px;border-bottom:3px solid #2e3136;cursor:pointer;color:#9aa0a6;font-weight:600}
.rpstep i{font-style:normal;width:24px;height:24px;border-radius:50%;display:inline-flex;align-items:center;justify-content:center;background:#2e3136;color:#cfd3d7;font-size:12.5px}
.rpstep.on{border-color:var(--acc);color:#fff}.rpstep.on i,.rpstep.done i{background:var(--acc);color:#06140c}
.rp2grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}@media(max-width:1000px){.rp2grid{grid-template-columns:1fr}}
.seg{display:inline-flex;background:#1b1d21;border:1px solid #2e3136;border-radius:10px;padding:3px;margin-bottom:10px}.seg b{padding:7px 16px;border-radius:8px;cursor:pointer;font-weight:600;color:#9aa0a6}.seg b.on{background:#2b2f35;color:#fff}
#rp_times .tchip{display:inline-flex;align-items:center;gap:6px;background:#173d2a;color:#7fe0a8;border:1px solid #23573b;border-radius:7px;padding:5px 9px;margin:0 6px 6px 0;font-weight:600}
#rp_times .tchip b{cursor:pointer;color:#9fd9b8;font-weight:400}
.ordopt{border:1px solid #2e3136;border-radius:10px;padding:10px 12px;margin-bottom:10px;cursor:pointer}.ordopt.on{border-color:var(--acc);background:#16261d}.ordopt .muted{font-size:12.5px;margin:3px 0 7px}
.ordchips i{font-style:normal;display:inline-block;padding:2px 7px;border-radius:5px;margin-right:4px;font-size:12px;font-weight:700;color:#fff}.oa{background:#0ea5e9}.ob{background:#8b5cf6}.oc{background:#f59e0b}
.rvwarn{background:#3a3220;border:1px solid #5c4a22;color:#f4e3b5;border-radius:9px;padding:9px 12px;margin-bottom:8px;font-size:13px}
.rvpage{border-top:1px solid #2e3136;padding:8px 0}.rvhead{display:flex;align-items:center;gap:8px;cursor:pointer;font-weight:600}.rvhead small{color:#9aa0a6;font-weight:400}
.rvv{display:flex;align-items:center;gap:12px;padding:6px 0 6px 22px}.rvv video{width:54px;height:96px;object-fit:cover;border-radius:6px;background:#111}
.rvv .sq{min-width:26px;text-align:center;font-size:11.5px;color:#9aa0a6}
#swarn{position:fixed;left:50%;transform:translateX(-50%);top:10px;z-index:950;background:#3a1416;border:1px solid #e5484d;color:#ffd7d8;border-radius:10px;padding:9px 14px;font-size:13px;max-width:760px;box-shadow:0 6px 18px rgba(0,0,0,.5)}#swarn b{color:#fff}
#bpill{position:fixed;right:18px;bottom:18px;z-index:900;background:#1b1c20;border:1px solid #33363c;border-radius:22px;padding:9px 16px;font-weight:600;cursor:pointer;box-shadow:0 6px 18px rgba(0,0,0,.4)}
.calstats{display:grid;grid-template-columns:repeat(6,1fr);gap:8px}.calstats div{background:#1d1f23;border-radius:10px;padding:10px 12px}.calstats b{font-size:22px;display:block}
.calstats .g b{color:#4cc38a}.calstats .r b{color:#ff7b72}.calstats .o b{color:#e8a33d}.calstats span{color:#9aa0a6;font-size:12.5px}
table.cal{width:100%;border-collapse:collapse;font-size:13.5px}table.cal th{color:#9aa0a6;text-align:left;font-weight:500;padding:6px 8px;border-bottom:1px solid #2e3136}
table.cal td{padding:7px 8px;border-bottom:1px solid #24262b;vertical-align:middle}.tch{display:inline-block;font-size:12px;padding:2px 7px;border-radius:6px;margin:2px 3px 2px 0;cursor:pointer;border:1px solid transparent}
.tch.hen{background:#173528;color:#6fd8a0}.tch.dang{background:#16304d;color:#8ab4ff}.tch.loi{background:#3a1d1d;color:#ff8a80}.tch.lo{background:#3a2c14;color:#f0b35b}.tch.run{background:#2a2a3a;color:#c9c3ff}.tch.cho{background:#26282d;color:#c4c7cc}
#upov{position:fixed;inset:0;z-index:2200;background:radial-gradient(circle at 30% 20%,#1f2a24,#111214 60%);display:flex;align-items:center;justify-content:center}
#upov .authbox{width:460px;background:#1b1c20;border:1px solid #2e3136;border-radius:16px;padding:28px 30px;box-shadow:0 20px 50px rgba(0,0,0,.5)}
#licov{position:fixed;inset:0;z-index:2100;background:radial-gradient(circle at 30% 20%,#1f2a24,#111214 60%);display:flex;align-items:center;justify-content:center}
#licov .authbox{width:440px;background:#1b1c20;border:1px solid #2e3136;border-radius:16px;padding:28px 30px;box-shadow:0 20px 50px rgba(0,0,0,.5)}
.mcode{font:700 20px/1.2 ui-monospace,Consolas,monospace;letter-spacing:1px;background:#111214;border:1px solid #2e3136;border-radius:10px;padding:12px 14px;flex:1;text-align:center}
#authov{position:fixed;inset:0;z-index:2000;background:radial-gradient(circle at 30% 20%,#1f2a24,#111214 60%);display:flex;align-items:center;justify-content:center}
#authov .authbox{width:380px;background:#1b1c20;border:1px solid #2e3136;border-radius:16px;padding:28px 30px;box-shadow:0 20px 50px rgba(0,0,0,.5)}
table.ut{width:100%;border-collapse:collapse;font-size:13.5px}table.ut th{text-align:left;color:#9aa0a6;font-weight:500;padding:6px 8px;border-bottom:1px solid #2e3136}
table.ut td{padding:8px;border-bottom:1px solid #24262b;vertical-align:top}.pchip{display:inline-block;font-size:11.5px;background:#24262b;border-radius:6px;padding:2px 6px;margin:1px 3px 1px 0}
</style></head><body>
<aside class="side">
 <div class="brand"><img class="logo" src="data:image/png;base64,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" alt=""> MKT-<b>TALLC</b></div>
 <nav id="nav">
  <div class="sec">Quản lý</div>
  <a data-nav="users"><i>👤</i>Tài khoản nhân viên</a><a data-nav="acc"><i>🌐</i>Acc FB</a><a data-nav="pmgr"><i>▦</i>Quản lý Page</a><a data-nav="groups"><i>🗂</i>Nhóm trang</a><a data-nav="staff"><i>👥</i>Nhân sự</a><a data-nav="khach"><i>🔑</i>Bán app cho khách</a>
  <div class="sec">Đăng bài</div>
  <a data-nav="post"><i>➤</i>Post bài</a><a data-nav="prog"><i>〰</i>Tiến trình <span id="nprog" class="cnt"></span></a><a data-nav="review"><i>✎</i>Duyệt nội dung <span id="qcount" class="cnt"></span></a>
  <div class="sec">Quảng cáo</div>
  <a data-nav="ads"><i>📊</i>Trình quản lý QC</a>
  <div class="sec">Sàn</div>
  <a data-nav="shopee"><i>🛒</i>Shopee</a>
  <div class="sec">AI</div>
  <a data-nav="ai"><i>🤖</i>Trợ lý AI</a><a data-nav="inbox"><i>💬</i>Tin nhắn khách <span id="ninbox" class="cnt"></span></a><a data-nav="pkchat"><i>🗨️</i>Chat Pancake</a><a data-nav="pancake"><i>🥞</i>Khách Pancake</a>
  <div class="sec">Video & sản phẩm</div>
  <a data-nav="vid" class="on"><i>🔍</i>Tìm video</a><a data-nav="run"><i>📦</i>Tìm sản phẩm</a>
  <a data-nav="adlib"><i>📣</i>Tìm quảng cáo</a>
  <a data-nav="s1688"><i>🔎</i>Tìm 1688 bằng ảnh</a><a data-nav="imged"><i>🎨</i>Chỉnh ảnh AI Muse <span id="nimg" class="cnt"></span></a>
  <a data-nav="dltt"><i>⬇</i>Tải TikTok <span id="ndltt" class="cnt"></span></a><a data-nav="dldy"><i>⬇</i>Tải Douyin <span id="ndldy" class="cnt"></span></a>
 </nav>
 <div class="sidefoot"><a data-nav="tg"><i>📨</i>Thông báo Telegram</a><a data-nav="set"><i>⚙</i>Cài đặt</a>
  <div class="me"><span class="av" id="meav">?</span><div><b id="who">Chưa đặt tên</b><div class="muted" style="font-size:11px" id="mesub">MKT-TALLC · <span id="chname2" style="color:var(--acc);cursor:pointer">đổi tên</span></div><div class="muted" style="font-size:11px" id="appver"></div>
   <div class="muted hide" style="font-size:11px" id="meauth"><span id="merole"></span> · <span id="mepw" style="color:var(--acc);cursor:pointer">đổi mật khẩu</span> · <span id="meout" style="color:#ff8a80;cursor:pointer">đăng xuất</span></div>
   <div class="hide" style="font-size:11px;margin-top:2px" id="melic"></div></div></div></div>
</aside>
<div class="topbar"><a class="pillg hide" id="uptip" style="cursor:pointer;color:#ffb74d"></a><span class="pillg" id="topstat">Acc FB: đang tải…</span><span class="muted" id="topbusy"></span>
 <button class="ghost sm" id="pausebtn" style="width:auto;margin:0 0 0 auto;padding:6px 14px" title="Tạm dừng mọi việc đăng bài, hẹn lịch, Story (vd khi tài khoản Facebook bị hạn chế)">⏸ Tạm dừng đăng</button>
 <span style="display:none"><button id="t_vid"></button><button id="t_run"></button><button id="t_fb"></button><button id="t_ag"></button><button id="t_set"></button></span></div>
<div class="phead"><h1 id="ptitle">Tìm video</h1><div class="subs" id="psubs"></div></div>
<div id="namebox" class="hide" style="position:fixed;inset:0;background:rgba(16,24,40,.45);display:flex;align-items:center;justify-content:center;z-index:9">
 <div class="card" style="width:380px"><h2>Bạn là ai?</h2><p class="muted">Tên này được ghi vào Google Sheets để phân biệt ai đã tìm sản phẩm nào.</p>
 <input id="uname" placeholder="Ví dụ: Lan" maxlength="40"><button id="usave">Lưu tên</button></div></div>
<main>
<div id="v_vid">
 <section class="card">
  <div class="srow"><input id="vkw" placeholder="Nhập từ khóa tiếng Việt, vd: túi kẹp nách, túi tote canvas…">
   <label class="ghost btnlike" id="vimgbtn" title="Tìm video bằng ảnh sản phẩm (hoặc dán ảnh bằng Ctrl+V)" style="width:auto;margin:0;padding:9px 14px;cursor:pointer;border:1px solid var(--line);border-radius:10px;white-space:nowrap">🖼 Tìm bằng ảnh<input type="file" id="vimg" accept="image/*" class="hide"></label>
   <button id="vgo" style="width:auto;margin:0;padding:9px 22px">Tìm</button>
   <button id="vstop" class="ghost hide" style="width:auto;margin:0;padding:9px 16px">Dừng</button></div>
  <div class="frow">
   <span class="flab">Nền tảng</span><label class="chk"><input type="checkbox" id="vtt" checked> TikTok VN</label><label class="chk"><input type="checkbox" id="vdy" checked> Douyin</label>
   <span class="flab">Đăng trong</span><select id="vdays" class="sm"><option value="7">7 ngày</option><option value="30" selected>30 ngày</option><option value="90">90 ngày</option></select>
   <span class="flab">Số video / nền tảng</span><select id="vlim" class="sm"><option>15</option><option selected>30</option><option>50</option></select>
   <label class="chk" title="Mỗi bình luận Apify tính phí như 1 video: 10 bình luận/video ≈ tốn gấp 11 lần"><input type="checkbox" id="vcmt"> Lấy bình luận hỏi mua (tốn gấp ~11 lần)</label>
   <span class="muted" id="vzh"></span>
  </div>
  <div id="vimgbox" class="hide" style="display:flex;gap:12px;align-items:center;margin-top:10px"></div>
  <div id="vprog" class="vprog hide"></div>
  <div class="muted" id="vmsg" style="margin-top:8px">Mỗi lần tìm dùng tín dụng Apify (nhiều video hơn = tốn hơn). Kết quả lần tìm gần nhất được giữ lại khi mở lại app.</div>
 </section>
 <section class="card" style="margin-top:16px" id="vres">
  <div class="frow" style="margin-top:0"><label class="chk"><input type="checkbox" id="vall"> <b id="vcount">0 video</b></label>
   <input id="vtopn" type="number" min="1" value="10" class="sm" style="width:70px"><button class="ghost sm" id="vtop" style="width:auto;margin:0;padding:6px 12px">Chọn video đầu</button>
   <span class="muted" id="vwhen" style="margin-left:auto"></span></div>
  <div class="frow"><span class="flab">Sắp theo</span><span class="chips" data-g="sort"><b data-v="sim" id="vsortsim" class="hide">Giống ảnh nhất</b><b data-v="views" class="on">View nhiều nhất</b><b data-v="vpd">View/ngày</b><b data-v="new">Mới nhất</b><b data-v="intent">Nhiều người hỏi mua</b></span></div>
  <div class="frow"><span class="flab">View tối thiểu</span><span class="chips" data-g="minv"><b data-v="0" class="on">Tất cả</b><b data-v="10000">≥ 10k</b><b data-v="100000">≥ 100k</b><b data-v="1000000">≥ 1tr</b></span>
   <span class="flab">Nền tảng</span><span class="chips" data-g="plat"><b data-v="" class="on">Tất cả</b><b data-v="tiktok_vn">TikTok</b><b data-v="douyin">Douyin</b></span>
   <label class="chk" style="margin-left:8px"><input type="checkbox" id="vhide"> Ẩn video đã phân tích</label></div>
  <div id="vgrid" class="vgrid"></div>
  <div id="vempty" class="muted" style="padding:30px 0;text-align:center">Chưa có kết quả. Nhập từ khóa và bấm Tìm.</div>
 </section>
 <div class="vbar"><span id="vsel">0 video đã chọn</span><span><button class="ghost" id="vdl" style="width:auto;margin:0 8px 0 0;padding:9px 16px">⬇ Tải video đã chọn (không logo)</button><button id="vana" style="width:auto;margin:0;padding:9px 18px" disabled>Phân tích sản phẩm từ video đã chọn</button></span></div>
</div>
<!--SHOPEE_HTML-->
<!--PKCHAT_HTML-->
<div id="v_pancake" class="hide">
 <section class="card">
  <div class="frow" style="margin-top:0"><b>Khoá Pancake</b><span class="muted" id="pkst" style="font-size:13px"></span>
   <a id="pkedit" style="color:var(--acc);cursor:pointer;font-size:13px">Thêm / đổi khoá</a><a id="pkclr" style="color:var(--acc);cursor:pointer;font-size:13px">Xoá khoá</a></div>
  <div id="pkbox"><textarea id="pkkey" rows="3" autocomplete="off" spellcheck="false" placeholder="Dán khoá vào đây. Nhiều khoá thì mỗi dòng 1 khoá" style="margin-top:8px;-webkit-text-security:disc"></textarea>
   <div class="muted" style="font-size:12.5px;margin-top:6px"><b>Cách nhanh (1 khoá cho mọi Page):</b> pancake.vn → bấm ảnh đại diện → Cài đặt tài khoản → Access token, chép rồi dán vào đây. Khoá này hết hạn sau khoảng 90 ngày.<br><b>Cách khác (mỗi Page 1 khoá):</b> mở Page trên Pancake → Cài đặt → Công cụ → tạo mã Page Access Token. Nếu Page đã có mã đang dùng cho phần mềm khác thì chép mã cũ, đừng tạo lại.<br>Khoá được mã hoá, chỉ lưu trên máy này. App chỉ đọc hội thoại, không gửi tin.</div>
   <button id="pksave" style="width:auto;margin:10px 0 0;padding:8px 16px">Kiểm tra và lưu khoá</button></div>
 </section>
 <section class="card" style="margin-top:16px">
  <div class="frow" style="margin-top:0"><span class="flab">Có thẻ</span><input id="pkinc" value="chưa chốt đơn" style="width:220px;margin:0">
   <span class="flab">Bỏ khách có thẻ</span><input id="pkexc" value="báo huỷ" style="width:220px;margin:0">
   <span class="flab">Khách nhắn lần cuối từ ngày này trở về trước</span><input id="pkday" type="date" style="width:auto;margin:0"><b id="pkdayt" style="font-size:13px"></b></div>
  <div class="muted" style="font-size:12.5px;margin-top:6px">Nhiều thẻ thì cách nhau bằng dấu phẩy. Không phân biệt chữ hoa, dấu; thẻ chỉ cần chứa cụm chữ này.</div>
  <details style="margin-top:8px"><summary id="pkpsum">Page</summary><div style="margin:6px 0;font-size:13px"><a id="pkall" style="color:var(--acc);cursor:pointer">Chọn hết</a> · <a id="pknone" style="color:var(--acc);cursor:pointer">Bỏ hết</a></div><div id="pkpages" style="max-height:220px;overflow:auto"></div></details>
  <div class="frow"><button id="pkgo" style="width:auto;margin:0;padding:9px 22px">Lọc khách</button><button id="pkstop" class="ghost hide" style="width:auto;margin:0;padding:9px 16px">Dừng</button>
   <a id="pkxl" class="hide" href="/api/pancake/export" style="font-size:14px">⬇ Tải Excel (đủ danh sách)</a></div>
  <div id="pkmsg" style="margin-top:8px"></div>
 </section>
 <section class="card" style="margin-top:16px">
  <div class="frow" style="margin-top:0"><b>Câu trả lời nhanh</b><button id="pkqgo" class="sm" style="width:auto;margin:0;padding:8px 16px">Lấy từ Pancake</button>
   <a id="pkqxl" class="hide" href="/api/pancake/quick_export" style="font-size:14px">⬇ Tải Excel</a><span id="pkqst" class="muted" style="font-size:13px"></span></div>
  <div class="muted" style="font-size:12.5px;margin-top:6px">Lấy câu trả lời nhanh và tên thẻ của các Page đang chọn ở trên để dạy AI trực Page. Chỉ đọc, lưu trên máy này.</div>
  <div id="pkqrows" style="margin-top:10px;max-height:420px;overflow:auto"></div>
 </section>
 <section class="card" style="margin-top:16px"><div id="pkrep"></div><div id="pkrows" style="margin-top:12px"></div>
  <div class="note" style="margin-top:12px">Facebook chỉ cho Page nhắn quảng cáo trong 24 giờ kể từ tin cuối của khách. Khách cũ hơn thì dùng quảng cáo tin nhắn, hoặc gọi nếu khách đã để lại số và đồng ý nhận tư vấn. Gửi loạt tin cho khách cũ dễ bị khoá Page.</div></section>
</div>
<div id="v_adlib" class="hide">
 <section class="card">
  <div class="srow"><input id="lbkw" maxlength="300" placeholder="Nhập từ khóa, vd: túi tote canvas (nhiều từ khóa thì cách nhau bằng dấu phẩy, tối đa 5)">
   <button id="lbgo" style="width:auto;margin:0;padding:9px 22px">Quét quảng cáo</button>
   <button id="lbstop" class="ghost hide" style="width:auto;margin:0;padding:9px 16px">Dừng</button></div>
  <div class="frow">
   <span class="flab">Cách quét</span><select id="lbsrc" class="sm"><option value="serpapi">SerpApi – có lượt miễn phí</option><option value="apify">Apify – tốn tín dụng</option></select>
   <span class="flab">Chạy tại</span><select id="lbct" class="sm"><option value="VN">Việt Nam</option><option value="TH">Thái Lan</option><option value="PH">Philippines</option><option value="MY">Malaysia</option><option value="ID">Indonesia</option><option value="US">Mỹ</option><option value="ALL">Mọi nước</option></select>
   <span class="flab">Loại</span><select id="lbmd" class="sm"><option value="all">Video + ảnh</option><option value="video">Chỉ video</option><option value="image">Chỉ ảnh</option></select>
   <span class="flab">Trạng thái</span><select id="lbac" class="sm"><option value="active">Đang chạy</option><option value="all">Cả quảng cáo đã tắt</option></select>
   <span class="flab">Số quảng cáo / từ khóa</span><select id="lblm" class="sm"></select>
   <a id="lbopen" style="color:var(--acc);cursor:pointer;font-size:13px" title="Xem trực tiếp trên trang của Facebook, không tốn tín dụng Apify">Mở Thư viện quảng cáo ↗ (miễn phí)</a>
  </div>
  <div class="frow" id="lbkrow"><span class="flab">Khoá SerpApi</span><span class="muted" id="lbkst" style="font-size:13px"></span>
   <a id="lbkch" class="hide" style="color:var(--acc);cursor:pointer;font-size:13px">Đổi khoá</a>
   <span id="lbkbox" style="display:contents"><input id="lbkey" type="password" autocomplete="off" placeholder="Dán khoá vào đây" style="width:300px;margin:0">
   <button id="lbksave" style="width:auto;margin:0;padding:8px 16px">Lưu khoá</button>
   <a href="https://serpapi.com/manage-api-key" target="_blank" rel="noopener noreferrer" style="font-size:13px">Lấy khoá miễn phí ↗</a></span></div>
  <div class="muted" id="lbmsg" style="margin-top:8px"></div>
 </section>
 <section class="card" style="margin-top:16px">
  <div class="frow" style="margin-top:0"><b id="lbcount">0 quảng cáo</b><span class="muted" id="lbwhen" style="margin-left:auto"></span></div>
  <div class="frow"><span class="flab">Sắp theo</span><span class="chips" data-g="lbsort"><b data-v="score" class="on">Đề xuất</b><b data-v="days">Chạy lâu nhất</b><b data-v="variants">Nhiều bản nhất</b><b data-v="new">Mới nhất</b></span>
   <span class="flab">Đã chạy</span><span class="chips" data-g="lbmin"><b data-v="0" class="on">Tất cả</b><b data-v="7">≥ 7 ngày</b><b data-v="30">≥ 30 ngày</b><b data-v="90">≥ 90 ngày</b></span></div>
  <div class="muted" style="font-size:12px;margin-top:6px">Điểm đề xuất tính từ: khớp từ khóa, số ngày đã chạy, số bản cùng mẫu. Quảng cáo chạy lâu, nhân nhiều bản thường là mẫu đang hiệu quả. Facebook không công bố đơn hàng hay chi tiêu của quảng cáo người khác.</div>
  <div id="lbgrid" class="lbgrid"></div>
  <div id="lbempty" class="muted" style="padding:30px 0;text-align:center"></div>
 </section>
</div>
<div id="v_fb" class="hide">
 <section id="fb_acc" class="card fbsec">
  <div class="frow" style="margin-top:0"><h2 style="margin:0">Tài khoản Facebook</h2>
   <button id="br_add" style="width:auto;margin:0 0 0 auto;padding:8px 16px">＋ Thêm tài khoản Facebook</button></div>
  <div class="muted" style="margin-top:6px">Giống ReelHub: app mở một cửa sổ Google Chrome riêng → <b>bạn tự đăng nhập Facebook</b> trong đó → app đọc các Page tài khoản quản lý và đăng Reels hoặc video bài viết bằng chính trình duyệt đó. Mật khẩu không đi qua app; mỗi tài khoản có hồ sơ trình duyệt riêng trên máy này.</div>
  <div id="brmiss" class="note hide"></div>
  <div id="brview"></div>
  <div id="acclist" style="margin-top:12px" class="muted">Chưa có tài khoản nào.</div>
  <details style="margin-top:16px"><summary><b>Kết nối thêm bằng API chính thức (tùy chọn – đăng video thường, không cần mở trình duyệt)</b></summary>
  <div class="fbform"><label>App ID</label><input id="fb_app" placeholder="vd 1234567890">
   <label>App Secret</label><input id="fb_sec" type="password" autocomplete="off">
   <label>User access token</label><textarea id="fb_tok" placeholder="EAAG…" style="min-height:60px"></textarea>
   <button id="fb_conn" style="width:auto;padding:9px 20px">Kết nối & quét Page</button><div id="fb_connmsg" class="muted"></div></div>
  <details style="margin-top:10px"><summary><b>Hướng dẫn lấy App ID, App Secret và token (làm 1 lần, khoảng 10 phút)</b></summary>
   <ol class="steps">
    <li>Vào <b>developers.facebook.com/apps</b> → <b>Create app</b> → chọn loại cho doanh nghiệp (Business) → đặt tên, ví dụ "MKT-TALLC".</li>
    <li>Trong app: <b>App settings → Basic</b> → copy <b>App ID</b> và <b>App Secret</b> (bấm Show).</li>
    <li>Thêm sản phẩm <b>Facebook Login for Business</b> (hoặc Facebook Login) vào app.</li>
    <li>Mở <b>developers.facebook.com/tools/explorer</b> → chọn đúng app ở góc phải → <b>Get User Access Token</b> → tick <b>pages_show_list, pages_read_engagement, pages_manage_posts</b> → đăng nhập, chọn các Page cần đăng → copy token.</li>
    <li>Dán 3 thông tin vào đây và bấm Kết nối. App tự đổi sang token dài hạn (khoảng 60 ngày); token của từng Page lấy từ đó không tự hết hạn trừ khi bạn đổi mật khẩu/thu hồi quyền.</li>
    <li>Nhân viên muốn dùng tài khoản Facebook của họ: thêm họ vào <b>App roles</b> (Developer/Tester) của app rồi họ làm lại bước 4 bằng tài khoản của họ. App ở chế độ phát triển vẫn đăng được lên Page của chính những người có vai trò trong app.</li>
   </ol>
   <div class="note">App ID/Secret và token được mã hóa bằng tài khoản Windows của bạn và chỉ gửi tới Facebook. Đây là API chính thức nên không cần đăng nhập Facebook trong trình duyệt ẩn và không lo checkpoint vì "đăng nhập lạ".</div>
  </details>
  </details>
 </section>
 <section id="fb_mgr" class="card fbsec hide">
  <div class="frow" style="margin-top:0"><input id="mg_q" placeholder="Tìm theo tên hoặc ID Page…" style="max-width:260px">
   <select id="mg_g" class="sm" style="width:auto"></select><select id="mg_who" class="sm" style="width:auto"></select>
   <span class="muted" id="mg_count" style="margin-left:auto"></span></div>
  <div class="bulk" id="mg_bulk"><b id="mg_sel">0 Page đã chọn</b>
   <select id="bk_field" class="sm" style="width:auto"><option value="group">Gán nhóm</option><option value="poster">Người post</option><option value="owner">Chủ sở hữu</option><option value="payout">Cầm payout</option><option value="post_type">Loại bài</option><option value="method">Cách đăng</option><option value="caption_mode">Nguồn mô tả</option><option value="enabled">Bật/tắt đăng</option><option value="rights_ok">Xác nhận quyền đăng video</option><option value="post_ok_manual">Đánh dấu Page đăng được</option><option value="monetized_manual">Đánh dấu bật kiếm tiền</option></select>
   <select id="bk_val" class="sm" style="width:auto"></select>
   <button class="sm" id="bk_go" style="width:auto;margin:0;padding:6px 14px">Áp dụng</button>
   <button class="ghost sm" id="bk_dirs" style="width:auto;margin:0;padding:6px 14px">📁 Tạo thư mục theo tên Page</button>
   <button class="sm" id="bk_newgrp" style="width:auto;margin:0;padding:6px 14px">＋ Tạo nhóm</button>
   <button class="ghost sm" id="bk_money" style="width:auto;margin:0 0 0 auto;padding:6px 14px">💰 Kiểm tra Page bật kiếm tiền</button></div>
  <div class="tbl"><table><thead><tr><th style="width:28px"><input type="checkbox" id="mg_all"></th><th>Page</th><th>Nhóm</th><th>Đăng bài</th><th>Cách đăng</th><th>Thư mục nguồn</th><th class="num">Hôm nay</th><th>Người post</th><th>Ghi chú</th></tr></thead><tbody id="mg_rows"></tbody></table></div>
 </section>
 <section id="fb_groups" class="fbsec hide">
  <div class="grp">
   <div class="card"><h2>Nhóm trang</h2><div class="muted">Gộp Page theo ngách, theo người phụ trách… để lọc và chọn đăng cả nhóm một lần.</div>
    <div class="ask"><input id="gr_new" placeholder="Tên nhóm mới, vd: Túi nữ"><button id="gr_add">Tạo</button></div>
    <div id="gr_list" style="margin-top:12px"></div></div>
   <div class="card" id="gr_detail"><div class="muted">Chọn một nhóm bên trái để xem và thêm Page.</div></div>
  </div>
 </section>
<section id="fb_pages" class="card fbsec hide">
  <div class="frow" style="margin-top:0"><h2 style="margin:0">Page</h2>
   <span class="muted" style="margin-left:auto">Thư mục nguồn, lịch giờ cố định, cách đăng và nguồn mô tả của từng Page</span></div>
  <div id="pagelist" class="muted" style="margin-top:10px">Chưa có Page. Vào "Tài khoản Facebook" để kết nối.</div>
 </section>
 <section id="fb_queue" class="card fbsec hide">
  <div class="frow" style="margin-top:0"><h2 style="margin:0">Hàng chờ đăng</h2>
   <span class="chips" data-g="qf"><b data-v="" class="on">Tất cả</b><b data-v="Chờ duyệt">Chờ duyệt</b><b data-v="Đã duyệt – chờ đăng">Đã duyệt</b><b data-v="Đã đăng">Đã đăng</b><b data-v="Lỗi">Lỗi</b></span>
   <button id="fb_pubAll" style="width:auto;margin:0 0 0 auto;padding:8px 16px">Đăng tất cả bài đã duyệt</button></div>
   <div id="qbulk" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:10px 0">
    <label class="chk" style="margin:0"><input type="checkbox" id="qb_all"> <span id="qb_lbl">Chọn tất cả</span></label>
    <button class="ghost sm" id="qb_unap" style="width:auto;margin:0">↩ Không duyệt (huỷ đăng) đã chọn</button>
    <button class="ghost sm" id="qb_ap" style="width:auto;margin:0">✓ Duyệt đã chọn</button>
    <button class="ghost sm" id="qb_del" style="width:auto;margin:0">🗑 Xoá khỏi hàng chờ đã chọn</button>
    <button class="ghost sm" id="qb_cancel" style="width:auto;margin:0 0 0 auto">⛔ Huỷ đăng TẤT CẢ bài đã duyệt</button></div>
   <div class="slotbox">
    <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">
     <b>⏰ Khung giờ đăng</b><span class="muted">ngày</span><input type="date" id="qs_day" class="sm" style="width:auto;margin:0">
     <span id="qs_times" style="display:inline-flex;gap:6px;flex-wrap:wrap;align-items:center"></span>
     <button class="ghost sm" id="qs_add" style="width:auto;margin:0;padding:5px 10px">+ Thêm khung giờ</button>
     <select id="qs_tpl" class="sm" style="width:auto;margin:0"><option value="">Mẫu nhanh…</option><option>08:00,11:00,14:00,17:00,20:00</option>
      <option>11:30,12:00,13:00,19:00,20:00</option><option>07:00,12:00,18:00,21:00</option><option>09:00,12:00,15:00,18:00,21:00</option><option>12:00,20:00</option></select></div>
    <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:8px">
     <label class="chk" style="margin:0"><input type="checkbox" id="qs_next" checked> Page nhiều bài hơn số khung → sang <b>ngày hôm sau</b> cùng khung giờ</label>
     <select id="qs_scope" class="sm" style="width:auto;margin:0"></select>
     <button id="qs_go" style="width:auto;margin:0 0 0 auto;padding:8px 16px">Áp dụng khung giờ cho các Page đã chọn</button></div>
    <div class="muted" style="font-size:12.5px;margin-top:6px">Mỗi Page: video thứ 1 → khung 1, video 2 → khung 2… (xếp theo tên video nên mọi Page cùng thứ tự). Bài được duyệt luôn; Bài hẹn ≥ 12 phút (Reels và video bài viết) sẽ được tải lên và đặt lịch thẳng trên Facebook (tắt máy được).</div>
   </div>
  <div id="qlist" style="margin-top:12px"></div>
 </section>
 <section id="fb_staff" class="card fbsec hide">
  <h2 id="st_title">Phân việc theo Page</h2><div class="muted" id="st_hint">Mỗi Page có 3 vai: chủ sở hữu, người cầm payout, người post. Thêm tên nhân sự ở mục "Nhân sự".</div>
  <div id="st_assign"><div class="frow"><input id="st_q" placeholder="Tìm Page…" style="max-width:260px"><select id="st_g" class="sm" style="width:auto"></select></div>
   <div class="tbl"><table><thead><tr><th>Page</th><th>Nhóm</th><th>Tài khoản FB quản lý</th><th>Chủ sở hữu</th><th>Cầm payout</th><th>Người post</th></tr></thead><tbody id="st_rows"></tbody></table></div></div>
  <div id="st_people" class="hide"><div class="ask" style="max-width:420px"><input id="st_new" placeholder="Tên nhân sự, vd: Lan"><button id="st_add">Thêm</button></div><div id="st_list" style="margin-top:12px"></div></div>
  <div id="st_kpi" class="hide"><div class="tbl"><table><thead><tr><th>Nhân sự (người post)</th><th class="num">Hôm nay</th><th class="num">Tháng này</th><th class="num">Tổng</th><th class="num">Số Page</th></tr></thead><tbody id="kpi_rows"></tbody></table></div>
   <div class="muted" style="margin-top:8px">Đếm bài đã đăng thành công theo người được gán "Người post" của Page (chưa gán thì theo người bấm đăng).</div></div>
 </section>
 <section id="fb_post" class="fbsec hide">
  <div class="rpsteps"><div class="rpstep on" id="rp_st1" onclick="rpStep(1)"><i>1</i> Chọn Page</div><div class="rpstep" id="rp_st2" onclick="rpStep(2)"><i>2</i> Lịch đăng &amp; xem lại</div></div>
  <div id="rp_s1">
  <div class="card"><div class="frow" style="margin-top:0"><h2 style="margin:0">Tạo bài đăng (Reels hoặc video bài viết)</h2>
    <span class="muted">Mỗi Page lấy video mới trong thư mục của Page (cũ nhất trước), mô tả theo lựa chọn, đăng lần lượt với giãn cách.</span></div>
   <div class="daily"><label class="chk" style="margin:0"><input type="checkbox" id="dy_on"> <b>📅 Lấy video theo thư mục ngày</b> – mỗi ngày tự vào thư mục con tên <b>ngày-tháng-năm</b> (vd 09-12-2026) trong thư mục tổng</label>
    <div class="frow"><span class="flab">Thư mục tổng</span><input id="dy_root" placeholder="(chưa chọn) – bấm Chọn… hoặc dán đường dẫn rồi bấm Lưu" style="max-width:460px">
     <button class="ghost sm" id="dy_pick" style="width:auto;margin:0;padding:6px 12px">Chọn…</button>
     <button class="sm" id="dy_save" style="width:auto;margin:0;padding:6px 14px">Lưu</button></div>
    <label class="chk"><input type="checkbox" id="dy_all"> Đăng trùng: mỗi Page đăng <b>tất cả</b> video trong thư mục ngày (bỏ tick = chia mỗi video cho 1 Page)</label>
    <label class="chk"><input type="checkbox" id="dy_rights"> Tôi xác nhận có quyền đăng các video trong thư mục này (áp dụng cho mọi Page khi lấy theo thư mục ngày)</label>
    <div id="dy_status" class="muted" style="margin-top:4px"></div>
    <div class="muted" style="font-size:12px">Trong thư mục ngày: có thư mục con trùng tên Page thì Page đó lấy video trong thư mục con; không có thì các Page dùng chung video nằm ngay trong thư mục ngày. Muốn tự đăng hằng ngày theo khung giờ: tab <b>Lịch theo ngày</b>.</div></div>
   <div class="frow" id="rp_rootrow"><span class="flab">Thư mục gốc</span><input id="rp_root" placeholder="vd D:\Video\Page" style="max-width:340px">
    <button class="ghost sm" id="rp_pick" style="width:auto;margin:0;padding:6px 12px">Chọn…</button>
    <span class="muted">Bấm "📁 Tạo thư mục" để mỗi Page đã chọn có thư mục &lt;thư mục gốc&gt;\&lt;Tên Page&gt;, rồi bỏ video vào.</span></div></div>
  <div class="card" style="margin-top:14px">
   <div class="frow" style="margin-top:0"><h2 style="margin:0">Chọn Page (<span id="rp_n">0</span>/<span id="rp_tot">0</span>)</h2>
    <span class="flab" style="margin-left:auto">Số video mỗi Page</span><input id="rp_per" type="number" min="1" max="20" value="1" class="sm" style="width:64px" oninput="F.perTouched=true" title="Đăng trùng theo thư mục ngày: tự đặt = số video trong thư mục hôm nay">
    <span class="flab">Thứ tự Page</span><select id="rp_sort" class="sm" style="width:auto"><option value="new">Nhiều video mới trước</option><option value="few">Ít bài hôm nay trước</option><option value="name">Tên A→Z</option></select></div>
   <div class="frow" id="rp_groups"></div>
   <div class="frow"><input id="rp_q" placeholder="Tìm theo tên hoặc ghi chú" style="max-width:240px"><select id="rp_g" class="sm" style="width:auto"></select><select id="rp_who" class="sm" style="width:auto"></select>
    <button class="ghost sm" id="rp_tickall" style="width:auto;margin:0;padding:6px 12px">Tick Page đang hiện</button>
    <button class="ghost sm" id="rp_ticknew" style="width:auto;margin:0;padding:6px 12px">Chỉ Page có video mới</button>
    <button class="ghost sm" id="rp_none" style="width:auto;margin:0;padding:6px 12px">Bỏ chọn hết</button>
    <label class="chk" style="margin-left:auto"><input type="checkbox" id="rp_hide"> Ẩn Page chưa xác nhận quyền</label><label class="chk" style="margin:0 0 0 10px"><input type="checkbox" id="rp_onlysel"> Ẩn Page chưa tick</label></div>
   <div class="tbl"><table><thead><tr><th style="width:28px"></th><th>Page</th><th>Ghi chú</th><th class="num">Video mới</th><th class="num">Hôm nay</th><th>Cách đăng</th><th>Đăng từ acc</th><th></th></tr></thead><tbody id="rp_rows"></tbody></table></div>
  </div>
  </div>
  <div id="rp_s2" class="hide">
   <div class="rp2grid">
    <div class="card"><h2 style="margin-top:0">Khi nào đăng?</h2>
     <div class="seg" id="rp_mode"><b data-v="now">⚡ Đăng ngay</b><b data-v="sched" class="on">🗓 Hẹn lịch</b></div>
     <div id="rp_schedbox">
      <label>Bắt đầu từ</label><input type="date" id="rp_day" class="sm" style="width:auto">
      <label>Khung giờ (<span id="rp_tn">0</span>)</label>
      <div class="chips" id="rp_times"></div>
      <div class="frow" style="margin-top:6px"><input type="time" id="rp_tadd" class="sm" style="width:auto;margin:0" value="20:00"><button class="ghost sm" id="rp_taddb" style="width:auto;margin:0;padding:6px 12px">＋ Thêm mốc giờ</button></div>
      <div class="muted" style="font-size:12.5px;margin-top:8px">Chỉ 1 khung giờ thì mọi video trong ngày lên cùng khung đó. Từ 2 khung trở lên, mỗi khung 1 video (hết khung thì sang ngày sau).<br>
       Giờ hẹn ≥ 12 phút nữa được đặt trong mục hẹn lịch của Facebook – tới giờ Facebook tự đăng, <b>không cần mở app</b>.</div></div>
     <div id="rp_nowbox" class="muted hide" style="font-size:13px;margin-top:10px">App đăng lần lượt từng bài ngay bây giờ, giãn cách theo cài đặt ở <b>Giới hạn đăng bài</b>. Cần để app mở tới khi đăng xong.</div>
     <h2 style="margin-top:16px">Nội dung <span class="badge" id="rp_writer" style="font-weight:500"></span></h2>
     <div class="frow" style="margin-top:0;display:grid;grid-template-columns:auto 1fr;gap:8px 10px;align-items:center"><span class="flab">Loại bài</span><select id="rp_type" class="sm" style="width:auto"><option value="">Theo cài đặt từng Page</option><option value="reel">Reels</option><option value="video">Video dạng bài viết</option></select><span></span><span class="muted ctanote" style="font-size:12px"></span>
     <span class="flab">Mô tả</span><select id="rp_cap" class="sm" style="width:auto"><option value="">Theo cài đặt từng Page</option><option value="original">Giữ tiêu đề + hashtag gốc</option><option value="ai">AI xem video và viết mô tả (ChatGPT, hết tiền tự chuyển Gemini)</option></select></div></div>
    <div class="card"><h2 style="margin-top:0">Thứ tự app đăng</h2>
     <div class="ordopt on" data-v="round"><b>So le giữa các Page</b><div class="muted">Mỗi Page 1 bài rồi quay vòng. Page nào cũng sớm có bài, không dồn một Page.</div>
      <div class="ordchips"><i class="oa">A1</i><i class="ob">B1</i><i class="oc">C1</i><i class="oa">A2</i><i class="ob">B2</i><i class="oc">C2</i></div></div>
     <div class="ordopt" data-v="page"><b>Hết Page này rồi sang Page khác</b><div class="muted">Đăng xong mọi bài của một Page rồi mới chuyển Page.</div>
      <div class="ordchips"><i class="oa">A1</i><i class="oa">A2</i><i class="ob">B1</i><i class="ob">B2</i><i class="oc">C1</i><i class="oc">C2</i></div></div>
     <div class="muted" style="font-size:12.5px">Thứ tự này là thứ tự app thao tác trên trình duyệt. Xong bài này app làm luôn bài sau, mỗi lúc một bài.</div></div>
   </div>
   <div class="card" style="margin-top:14px"><div class="frow" style="margin-top:0"><h2 style="margin:0">Xem lại: <span id="rp_rvn">0</span> Reels</h2>
     <button class="ghost sm" id="rp_rvall" style="width:auto;margin:0 0 0 auto;padding:6px 12px">Mở / thu gọn tất cả</button></div>
    <div id="rp_review"><div class="muted">Đang tính…</div></div></div>
  </div>
  <div class="vbar"><span id="rp_sum">0 Page · 0 Reels</span><span>
   <button class="ghost hide" id="rp_back" style="width:auto;margin:0 8px 0 0;padding:9px 16px">← Quay lại</button>
   <button class="ghost hide" id="rp_queue" style="width:auto;margin:0 8px 0 0;padding:9px 16px">Chỉ tạo hàng chờ (duyệt trước)</button>
   <button id="rp_next" style="width:auto;margin:0;padding:9px 22px">Tiếp →</button>
   <button class="hide" id="rp_go" style="width:auto;margin:0;padding:9px 22px">Xếp lịch</button></span></div>
 </section>
 <section id="fb_plan" class="fbsec hide">
  <div class="card hide" id="pl_right" style="border-color:#b45309;margin-bottom:14px"></div>
  <div class="card"><div class="frow" style="margin-top:0"><h2 style="margin:0">📅 Lịch đăng theo ngày</h2>
   <label class="chk" style="margin:0 0 0 auto"><input type="checkbox" id="pl_on"> <b>Bật tự đăng mỗi ngày</b></label></div>
   <div class="frow" style="margin-top:8px"><span class="flab">Kiểu lịch</span><select id="pl_mode" style="width:auto">
    <option value="daily">Thư mục theo ngày – mỗi video lên tất cả Page</option>
    <option value="rotate">Xoay vòng – 1 thư mục cố định, mỗi Page vài video/ngày, không trùng nhau</option></select></div>
   <div class="muted pl_daily" style="margin-top:6px">Mỗi ngày app lấy <b>tất cả video</b> trong thư mục ngày-tháng-năm, ChatGPT viết mô tả theo cấu trúc <b>AIDA</b> cho từng video (1 lần/video), rồi đăng <b>mỗi video lên tất cả Page đã chọn</b> (đăng trùng) theo các khung giờ.</div>
   <div class="muted pl_rot hide" style="margin-top:6px">Chọn <b>1 thư mục</b> chứa video (vd 34 video cho 17 Page × 2 bài). Mỗi ngày <b>mỗi Page đăng số video đã đặt</b>, chọn ngẫu nhiên: trong cùng một ngày <b>không bài nào trùng video</b> (khi đủ video), và mỗi Page <b>không đăng lại video cũ</b> cho tới khi đã đăng hết thư mục (rồi bắt đầu vòng mới). <b>Giờ đăng</b>: ngẫu nhiên mỗi ngày, hoặc <b>cố định</b> – mỗi Page luôn đăng đúng giờ của mình, chỉ video thay đổi.</div>
   <div class="frow pl_rot hide" style="margin-top:8px"><span class="flab">Thư mục video</span><input id="pl_rfolder" placeholder="D:\Video\Xoay vòng" style="flex:1;min-width:260px"><button class="ghost" id="pl_rpick" style="width:auto;margin:0;padding:8px 14px">Chọn thư mục</button><button class="ghost" id="pl_add" style="width:auto;margin:0;padding:8px 14px">➕ Thêm video mới</button></div>
   <div id="pl_folder" style="margin-top:8px"></div>
   <div class="agset" style="max-width:900px;margin-top:6px">
    <div class="pl_rot hide"><label>Giờ đăng</label><select id="pl_rtm"><option value="random">Ngẫu nhiên mỗi ngày</option><option value="fixed">Cố định – mỗi Page một giờ riêng</option></select></div>
    <div class="pl_rot hide"><label>Trong khoảng giờ</label><div class="frow" style="margin-top:0"><input id="pl_rfrom" type="time" style="width:auto"> <span>đến</span> <input id="pl_rto" type="time" style="width:auto"></div></div>
    <div class="pl_rot hide"><label>Số video mỗi Page mỗi ngày</label><input id="pl_rper" type="number" min="1" max="5" style="width:90px"></div>
    <div class="pl_daily"><label id="pl_tlab">Khung giờ đăng (video 1 → giờ 1, video 2 → giờ 2…)</label><input id="pl_times" placeholder="08:00, 11:00, 14:00, 17:00, 20:00"></div>
    <div><label>Loại bài</label><select id="pl_type"><option value="">Theo cài đặt từng Page</option><option value="reel">Reels</option><option value="video">Video dạng bài viết</option></select><div class="muted ctanote" style="font-size:12px"></div></div></div>
   <label class="chk pl_rot hide" style="margin:10px 0 0"><input type="checkbox" id="pl_rstop"> <span>Chạy đủ một vòng thì <b>dừng</b>: Page nào đăng hết video của mình thì nghỉ, không đăng lặp lại từ đầu</span></label>
   <label style="margin-top:8px">Đăng lên</label>
   <div class="frow" style="margin-top:4px"><label class="chk" style="margin:0"><input type="checkbox" id="pl_all"> Tất cả Page</label><span class="flab">hoặc các nhóm:</span><span id="pl_groups"></span></div>
   <div id="pl_est" class="note" style="margin-top:10px"></div>
   <div class="frow"><button id="pl_save" style="width:auto;margin:0;padding:9px 20px">Lưu lịch</button>
    <button class="ghost" id="pl_write" style="width:auto;margin:0;padding:9px 16px">✍ ChatGPT viết mô tả AIDA cho video hôm nay</button>
    <button class="ghost" id="pl_rewrite" style="width:auto;margin:0;padding:9px 16px">Viết lại tất cả</button>
    <button class="ghost" id="pl_now" style="width:auto;margin:0 0 0 auto;padding:9px 16px">Đăng ngay khung giờ đã tới</button></div>
  </div>
  <div class="card pl_rot hide" style="margin-top:14px"><div class="frow" style="margin-top:0"><h2 style="margin:0">Hôm nay mỗi Page đăng video nào</h2><button class="ghost sm hide" id="pl_rspread" style="width:auto;margin:0 0 0 auto;padding:6px 12px">Chia đều lại giờ</button></div><div class="muted hide" id="pl_rfixnote" style="margin:4px 0 8px">Giờ cố định của từng Page: bấm vào ô giờ để sửa, app tự lưu. Khi đang bật tự đăng mà giờ mới đã qua trong hôm nay thì hôm nay vẫn theo giờ cũ, từ mai theo giờ mới.</div><div class="muted" style="margin:4px 0 8px"><b>Huỷ hôm nay</b>: Page nghỉ bài đó hôm nay, video quay lại ngày khác. <b>Bỏ hẳn khỏi Page</b>: Page này không bao giờ đăng video đó nữa, vòng chạy tiếp với các video còn lại.</div><div id="pl_rtable" class="muted"></div></div>
  <div class="card" style="margin-top:14px"><h2><span id="pl_vtitle">Video hôm nay</span> <span class="muted" id="pl_vcount"></span></h2><div class="chips" id="pl_vmk" style="margin-bottom:8px"></div><div id="pl_videos" class="muted">Chưa có video.</div></div>
  <div id="pl_list" style="position:fixed;inset:0;z-index:800;background:rgba(0,0,0,.6);display:none;align-items:center;justify-content:center"><div class="card" id="pl_listin" style="width:min(720px,94vw);max-height:88vh;overflow:auto"></div></div>
 </section>
 <section id="fb_sched" class="card fbsec hide">
  <div class="frow" style="margin-top:0"><h2 style="margin:0">Quản lý bài</h2><span class="muted">Xem, lọc và xuất danh sách bài đăng.</span>
   <button class="ghost sm" id="sc_csv" style="width:auto;margin:0 0 0 auto;padding:6px 14px">⬇ Xuất CSV</button></div>
  <div class="frow"><input id="sc_q" placeholder="Tìm nội dung, file…" style="max-width:220px"><select id="sc_st" class="sm" style="width:auto"><option value="">Tất cả trạng thái</option><option>Chờ duyệt</option><option>Đã duyệt – chờ đăng</option><option>Đang đăng</option><option>Đã đăng</option><option>Lỗi</option></select>
   <select id="sc_g" class="sm" style="width:auto"></select><select id="sc_m" class="sm" style="width:auto"><option value="">Tất cả cách đăng</option><option value="browser">Reels (trình duyệt)</option><option value="api">Video (API)</option></select>
   <span class="chips" data-g="scd"><b data-v="" class="on">Tất cả</b><b data-v="0">Hôm nay</b><b data-v="1">Ngày mai</b><b data-v="7">7 ngày tới</b><b data-v="-7">7 ngày qua</b></span><input id="sc_page" placeholder="Lọc theo tên Page…" style="max-width:200px"></div>
  <div class="frow"><select id="sc_t" class="sm" style="width:auto"><option value="">Tất cả loại</option><option value="reel">Reels</option><option value="video">Video bài viết</option></select>
   <select id="sc_sort" class="sm" style="width:auto"><option value="new">Giờ đăng mới nhất</option><option value="old">Giờ đăng cũ nhất</option><option value="page">Theo Page</option></select>
   <span class="flab">Từ</span><input type="date" id="sc_from" class="sm" style="width:auto;margin:0"><span class="flab">đến</span><input type="date" id="sc_to" class="sm" style="width:auto;margin:0"></div>
  <div class="scbar" id="sc_bar"><b id="sc_cnt">Đã chọn 0</b>
   <button class="ghost sm" id="sc_retry" style="width:auto;margin:0;padding:6px 12px">🔁 Thử lại bài lỗi</button>
   <input type="number" id="sc_min" value="60" class="sm" style="width:70px;margin:0" title="Số phút (âm = sớm hơn)">
   <button class="ghost sm" id="sc_move" style="width:auto;margin:0;padding:6px 12px">⏱ Dời lịch (phút)</button>
   <button class="ghost sm" id="sc_cancel" style="width:auto;margin:0;padding:6px 12px;color:#ff8a80">⊘ Huỷ lịch</button>
   <button class="ghost sm" id="sc_del" style="width:auto;margin:0;padding:6px 12px">🗑 Xoá khỏi danh sách</button></div>
  <div class="tbl"><table><thead><tr><th style="width:28px"><input type="checkbox" id="sc_all" title="Chọn tất cả bài đang hiện"></th><th>Giờ đăng</th><th>Page</th><th>Video</th><th>Mô tả</th><th>Trạng thái</th><th>Người</th><th></th></tr></thead><tbody id="sc_rows"></tbody></table></div>
 </section>
 <section id="fb_limits" class="card fbsec hide">
  <h2>Giới hạn đăng bài</h2>
  <div class="agset" style="max-width:720px">
   <div><label>Số bài tối đa mỗi Page mỗi ngày</label><input id="lm_max" type="number" min="0"><div class="muted">0 = không giới hạn. Bài vượt mức tự chuyển sang ngày sau.</div></div>
   <div><label>Giãn cách giữa hai lần đăng (giây) – nên 120–180</label><input id="lm_gap" type="number" min="0"></div>
   <div><label>Nghỉ giữa 2 lần tải video lên Facebook khi hẹn lịch (giây)</label><input id="lm_sgap" type="number" min="10" max="600"><div class="muted">Mặc định 45 giây (±30%). Hay bị Facebook báo "dùng quá nhanh" thì tăng lên 90–120.</div></div>
   <div><label>Cùng 1 video đăng nhiều Page – mô tả</label><select id="lm_spin"><option value="rewrite">AI xem video 1 lần, mỗi Page sau viết lại câu chữ (giữ nguyên thông số + kết cấu)</option><option value="variants">AI viết sẵn vài phiên bản, chia cho các Page</option><option value="same">Mọi Page dùng chung 1 mô tả</option></select><div class="muted">Mặc định: Page đầu dùng bài AI viết khi xem video; Page sau AI chỉ viết lại từ bài đó (rẻ, nhanh), mỗi Page một bản khác nhau.</div></div>
   <div><label>Số phiên bản mô tả (chỉ dùng với cách "viết sẵn vài phiên bản", 1–6)</label><input id="lm_var" type="number" min="1" max="6"><div class="muted">Mỗi Page nhận 1 phiên bản → cùng video nhưng chữ khác nhau giữa các Page.</div></div></div>
  <label class="chk"><input type="checkbox" id="lm_jit"><span> Thời gian chờ ngẫu nhiên quanh mức giãn cách (60%–160%) cho nhịp đăng tự nhiên</span></label>
  <label class="chk"><input type="checkbox" id="lm_shuf"><span> Đảo ngẫu nhiên thứ tự Page mỗi đợt / mỗi khung giờ</span></label>
  <label class="chk"><input type="checkbox" id="lm_trash"><span> Video đã đăng thành công thì chuyển vào Thùng rác</span></label>
  <label class="chk"><input type="checkbox" id="lm_vis"><span> Hiện cửa sổ trình duyệt khi đăng Reels (bỏ tick = chạy ẩn)</span></label>
  <label class="chk"><input type="checkbox" id="lm_msg"><span> Chèn link nhắn tin (m.me/…) vào nội dung bài – <b>nên tắt</b> khi đã có nút Gửi tin nhắn, vì link lặp lại ở nhiều Page dễ bị coi là spam</span></label>
  <label class="chk"><input type="checkbox" id="lm_story"><span> <b>Bắt buộc đăng kèm Story</b>: mỗi video đăng lên Page cũng được đăng lên <b>Story</b> của Page (cùng lúc với bài). Facebook không cho hẹn giờ Story, nên với bài đã hẹn trên Facebook, app tự đăng Story đúng giờ hẹn – <b>cần mở app lúc đó</b> (app tắt thì Story được đăng bù khi mở lại, quá 12 giờ thì bỏ). Story lỗi thì app dừng luôn, không tự thử lại. Story cần video 3–90 giây, dọc 9:16.</span></label>
  <label class="chk"><input type="checkbox" id="lm_fbs"><span> <b>Hẹn giờ thẳng trên Facebook</b>: bài hẹn giờ (Reels và Video dạng bài viết, hẹn ≥ 12 phút nữa) được tải lên ngay và đặt lịch trên Meta – <b>Facebook tự đăng, tắt máy được</b>.</span></label>
  <label class="chk"><input type="checkbox" id="lm_btn"><span> <b>Mọi bài đăng đều có nút Gửi tin nhắn</b> dưới video. Facebook không cho app gắn nút vào Reels, nên khi bật ô này các bài chọn "Reels" cũng được đăng dạng <b>video bài viết</b>. Muốn đăng Reels đúng kiểu thì tắt ô này.</span></label>
  <label class="chk"><input type="checkbox" id="fb_nodup"> Không đăng trùng một video lên nhiều Page</label>
  <label class="chk"><input type="checkbox" id="lm_money"><span> Bỏ Page đang bật kiếm tiền khỏi đăng bài (không hiện ở Tạo bài đăng, lịch và Agent bỏ qua)</span></label>
  <button id="lm_save" style="width:auto;padding:9px 20px">Lưu</button>
  <div class="card" id="tgcard" style="margin-top:16px"><h2>📨 Thông báo Telegram</h2>
   <div class="muted" style="font-size:13px">Báo về Telegram khi <b>bài đăng bị lỗi</b> (và Story lỗi), kèm nút <b>🔁 Đăng lại</b> bấm ngay trên điện thoại.</div>
   <div id="tg_body" class="muted" style="margin-top:10px">Đang tải…</div></div>
 </section>
 <section id="fb_prog" class="fbsec hide">
  <div class="card"><h2>〰 Đợt đăng hôm nay</h2><div class="bar"><i id="pg_bar"></i></div><div id="pg_sum" class="muted"></div></div>
  <div class="card" style="margin-top:14px"><h2>⟳ Đang làm</h2><div id="pg_now" class="muted">Không có bài nào đang đăng.</div></div>
  <div class="ag" style="margin-top:14px"><div class="card"><h2>☰ Hàng chờ</h2><div id="pg_wait" class="muted"></div></div>
   <div class="card"><h2>↺ Vừa xong</h2><div id="pg_done" class="muted"></div></div></div>
 </section>
 <section id="fb_cal" class="card fbsec hide">
  <div class="frow" style="margin-top:0"><h2 style="margin:0">📅 Lịch đăng theo ngày</h2>
   <label class="chk" style="margin:0 0 0 auto"><input type="checkbox" id="cal_att"> Chỉ Page cần chú ý</label></div>
  <div id="cal_days" style="display:flex;gap:6px;flex-wrap:wrap;margin:10px 0"></div>
  <div id="cal_stats" class="calstats"></div>
  <div id="cal_tbl" style="margin-top:10px;overflow-x:auto"></div>
 </section>
 <section id="fb_log" class="card fbsec hide"><h2>Hoạt động</h2><div id="evlist" class="log" style="max-height:none"></div></section>
</div>
<div id="v_run" class="grid hide">
<section class="card">
  <label>Từ khóa (mỗi dòng một từ khóa)</label><textarea id="kw" placeholder="túi xách nữ&#10;túi du lịch"></textarea>
  <label>Ngày đăng video</label><div class="two"><input id="dfrom" type="date"><span>–</span><input id="dto" type="date"></div>
  <div class="muted" style="margin-top:4px">Mặc định 30 ngày gần nhất. <a href="#" id="d7">7 ngày</a> · <a href="#" id="d30">30 ngày</a> · <a href="#" id="d90">90 ngày</a></div>
  <label>Nền tảng</label><div class="row"><label><input type="checkbox" id="p_tt" checked> TikTok VN</label><label><input type="checkbox" id="p_dy" checked> Douyin</label></div>
  <fieldset class="cond"><legend>Điều kiện sản phẩm <span class="muted">(để trống = không giới hạn)</span></legend>
    <label>Chiều ngang túi (cm)</label><div class="two"><input id="c_wmin" type="number" min="0" step="0.5" placeholder="từ"><span>–</span><input id="c_wmax" type="number" min="0" step="0.5" placeholder="đến"></div>
    <label>Giá nhập 1688 (mỗi chiếc)</label><div class="two"><input id="c_pmin" type="number" min="0" step="any" placeholder="từ"><span>–</span><input id="c_pmax" type="number" min="0" step="any" placeholder="đến">
      <select id="c_unit" style="width:70px"><option value="CNY">¥</option><option value="VND">₫</option></select></div>
    <label>Số ngăn</label><div class="two"><input id="c_cmin" type="number" min="0" step="1" placeholder="từ"><span>–</span><input id="c_cmax" type="number" min="0" step="1" placeholder="đến"></div>
    <label>Chất liệu <span class="muted">(chỉ lấy các chất liệu này, cách nhau bằng dấu phẩy)</span></label>
    <input id="c_mat" list="matlist" placeholder="vd: canvas, da PU, nylon">
    <datalist id="matlist"><option value="canvas"><option value="da PU"><option value="da thật"><option value="nylon"><option value="oxford"><option value="polyester"><option value="cotton"><option value="jean"><option value="lông nhung"><option value="cói"><option value="nhựa"><option value="vải"><option value="da"></datalist>
    <div class="muted" style="margin-top:6px">Nguồn 1688 không đạt sẽ không được chọn; sản phẩm không đạt bị loại trước khi tìm 1688 (không tốn phí).</div>
  </fieldset>
  <label class="chk"><input type="checkbox" id="hide" checked> Loại bỏ sản phẩm đã tìm thấy ở lần trước</label>
  <label class="chk"><input type="checkbox" id="eco" checked> Chế độ tiết kiệm (vừa gói Apify miễn phí)</label>
  <div class="muted" id="ecohint" style="margin:-2px 0 0 24px">15 video/từ khóa · tìm nguồn cho 5 sản phẩm tốt nhất</div>
  <label class="chk" title="Mỗi bình luận Apify tính phí như 1 video: 10 bình luận/video ≈ tốn gấp 11 lần"><input type="checkbox" id="wcmt"> Lấy bình luận hỏi mua (tốn gấp ~11 lần)</label>
  <details style="margin-top:6px"><summary class="muted">Tùy chọn khác</summary>
    <label>Nguồn dữ liệu</label><select id="mode"><option value="auto">Tự tìm (Apify + AI)</option><option value="live">File CSV nhập tay (thư mục input)</option><option value="sample">Dữ liệu minh họa (chạy thử)</option></select>
    <label>Số sản phẩm được tìm nguồn 1688 mỗi lần</label><input id="maxp" type="number" min="1" max="50" placeholder="mặc định: 5 khi tiết kiệm, 10 khi không">
    <label>Xuất kết quả ra</label><select id="sink"><option value="google">Google Sheets</option><option value="xlsx">File Excel trong thư mục dữ liệu</option></select>
  </details>
  <div id="ready"></div>
  <button id="go">Chạy phân tích</button>
  <button id="fillbtn" class="ghost" style="margin-top:8px">Tìm nguồn 1688 cho sản phẩm còn thiếu link</button>
  <div class="bar"><i id="bar"></i></div><div class="muted" id="msg">Sẵn sàng</div>
</section>
<section>
  <div class="card"><h2>Kết quả</h2><div id="loc" class="muted">Chưa chạy.</div><div id="seen"></div><div id="res"></div></div>
  <div class="card" style="margin-top:16px"><h2>Tiến độ & nguồn lỗi</h2><div class="log" id="log"></div></div>
</section>
</div>
<div id="v_ads" class="hide">
 <div class="card adwins"><div class="frow" style="margin-top:0;align-items:center">
  <span class="flab">Cửa sổ</span><span class="chips" id="ad_wins"></span>
  <button class="ghost sm" id="ad_wadd" style="width:auto;margin:0;padding:6px 12px">＋ Thêm cửa sổ</button>
  <button class="ghost sm" id="ad_wpop" style="width:auto;margin:0 0 0 auto;padding:6px 12px" title="Mở cửa sổ đang chọn thành 1 cửa sổ Chrome riêng – kéo sang màn hình khác để xem cùng lúc">⧉ Tách ra cửa sổ riêng</button></div></div>
 <div class="card"><div class="frow" style="margin-top:0">
  <span class="flab">Tài khoản quảng cáo</span><select id="ad_act" style="max-width:380px"><option value="">— bấm Kết nối —</option></select>
  <button class="sm" id="ad_conn" style="width:auto;margin:0;padding:7px 14px">Kết nối / tải lại tài khoản</button>
  <span class="chips" data-g="adp"></span>
  <button class="ghost sm" id="ad_ref" style="width:auto;margin:0 0 0 auto;padding:7px 14px">⟳ Làm mới</button>
  <button class="sm" id="ad_rep" style="width:auto;margin:0;padding:7px 14px">📊 Báo cáo KH + chi tiêu</button>
  <button class="ghost sm" id="ad_exp" style="width:auto;margin:0;padding:7px 14px">⬇ Xuất Google Sheets</button></div>
  <div class="muted" id="ad_info" style="margin-top:6px">App dùng phiên đăng nhập Facebook trong Acc FB để đọc Trình quản lý quảng cáo – lần đầu mất khoảng 30 giây.</div></div>
 <section id="ad_list" class="adsec">
  <div class="tiles" id="ad_tiles"></div>
  <div class="card" style="margin-top:14px"><div class="frow" style="margin-top:0;align-items:center">
   <h3 style="margin:0">📅 Số liệu từng ngày</h3>
   <span class="chips" data-g="addr"><b class="on" data-v="this_month">Tháng này</b><b data-v="last_month">Tháng trước</b><b data-v="7">7 ngày</b><b data-v="30">30 ngày</b><b data-v="custom">Chọn ngày</b></span>
   <span id="ad_drc" class="hide"><input type="date" id="ad_d0" style="width:auto;margin:0"> → <input type="date" id="ad_d1" style="width:auto;margin:0"></span>
   <select id="ad_dscope" style="width:auto;margin:0"><option value="auto">Theo mục đang chọn / nhóm / cả tài khoản</option><option value="all">Cả tài khoản</option></select>
   <button class="sm" id="ad_dgo" style="width:auto;margin:0;padding:6px 16px">Xem</button>
   <button class="ghost sm hide" id="ad_dhide" style="width:auto;margin:0 0 0 auto;padding:6px 12px">Thu gọn</button></div>
   <div id="ad_daily" class="muted" style="margin-top:8px">Bấm <b>Xem</b> để xem chi tiêu, tin nhắn, giá mỗi tin nhắn… của từng ngày.</div></div>
  <div class="card" style="margin-top:14px"><div class="frow" style="margin-top:0"><input id="ad_q" placeholder="Tìm theo tên…" style="max-width:260px">
   <label class="chk" style="margin:0"><input type="checkbox" id="ad_live"> Chỉ đang chạy</label><span class="muted" id="ad_cnt" style="margin-left:auto"></span></div>
   <div class="frow" style="align-items:center"><span class="flab">Nhóm</span><span class="chips" id="ad_grps"></span>
    <button class="ghost sm" id="ad_gadd" style="width:auto;margin:0;padding:5px 12px" title="Lưu chữ đang tìm thành 1 nhóm: mọi chiến dịch có tên chứa chữ đó">＋ Lưu nhóm từ ô tìm</button>
    <button class="ghost sm" id="ad_gedit" style="width:auto;margin:0;padding:5px 12px">✎ Sửa nhóm</button>
    <button class="ghost sm" id="ad_colbtn" style="width:auto;margin:0 0 0 auto;padding:5px 12px" title="Chọn chỉ số (cột) hiện cho nhóm đang chọn">⚙ Chỉ số hiển thị</button></div>
   <div id="ad_colbox" class="hide" style="border:1px solid var(--line);border-radius:10px;padding:10px 14px;margin-top:8px"></div>
   <div class="frow hide" id="ad_bulk" style="align-items:center;background:rgba(62,207,142,.08);border-radius:10px;padding:8px 12px">
    <b id="ad_selcnt"></b>
    <button class="sm" style="width:auto;margin:0;padding:6px 12px" onclick="adBulk(true)">▶ Bật ngay</button>
    <button class="ghost sm" style="width:auto;margin:0;padding:6px 12px" onclick="adBulk(false)">⏸ Tắt ngay</button>
    <span class="flab" style="margin-left:10px">Hẹn lúc</span><input type="datetime-local" id="ad_at" style="width:auto;margin:0">
    <button class="sm" style="width:auto;margin:0;padding:6px 12px" onclick="adSched('on')">⏰ Hẹn bật</button>
    <button class="ghost sm" style="width:auto;margin:0;padding:6px 12px" onclick="adSched('off')">⏰ Hẹn tắt</button>
    <button class="sm" id="ad_gpick" style="width:auto;margin:0 0 0 10px;padding:6px 12px" onclick="adGrpPick()">🗂 Đặt tên nhóm</button>
    <button class="ghost sm" id="ad_gout" style="width:auto;margin:0;padding:6px 12px" onclick="adGrpOut()">Bỏ khỏi nhóm</button>
    <button class="ghost sm" style="width:auto;margin:0 0 0 auto;padding:6px 12px" onclick="adSelClear()">Bỏ chọn</button></div>
   <div class="tbl"><table><thead><tr id="ad_head"><th style="width:34px"><input type="checkbox" id="ad_all" title="Chọn tất cả mục đang hiện"></th><th style="width:54px">Bật</th><th>Tên</th><th>Trạng thái</th></tr></thead><tbody id="ad_rows"><tr><td colspan="14" class="muted" style="text-align:center;padding:30px">Chọn tài khoản quảng cáo.</td></tr></tbody></table></div></div>
  <div class="card" id="ad_schcard"><h3 style="margin:0 0 6px">⏰ Lịch hẹn bật / tắt</h3>
   <div class="muted">App bật/tắt đúng giờ trên Facebook và báo về Telegram. <b>Cần để máy + app mở lúc tới giờ</b>; mở lại trễ quá 12 giờ thì app bỏ qua lịch đó.</div>
   <div id="ad_sch" style="margin-top:8px"></div></div>
 </section>
 <section id="ad_new" class="adsec hide"><div class="card">
  <h2>Tạo quảng cáo tin nhắn từ video đã đăng</h2><div class="muted">Chiến dịch Tương tác → tối ưu cuộc trò chuyện Messenger, nút "Gửi tin nhắn". Mặc định tạo ở trạng thái <b>tạm dừng</b> để bạn kiểm tra rồi bật.</div>
  <div class="frow"><span class="flab">Page</span><select id="an_page" style="max-width:380px"></select><button class="sm" id="an_load" style="width:auto;margin:0;padding:7px 14px">Tải video của Page</button></div>
  <div id="an_videos" class="vgrid2"></div>
  <div class="agset" style="max-width:820px;margin-top:10px">
   <div><label>Tên chiến dịch</label><input id="an_name"></div>
   <div><label>Ngân sách mỗi ngày (theo tiền của tài khoản QC)</label><input id="an_budget" type="number" min="0" value="200000"></div>
   <div><label>Tuổi từ</label><input id="an_amin" type="number" value="22"></div><div><label>đến</label><input id="an_amax" type="number" value="55"></div>
   <div><label>Giới tính</label><select id="an_gender"><option value="">Tất cả</option><option value="female">Nữ</option><option value="male">Nam</option></select></div>
   <div><label>Nội dung kèm (khi video chưa có bài viết)</label><input id="an_msg" placeholder="để trống = dùng mô tả video"></div></div>
  <label class="chk"><input type="checkbox" id="an_active"> Bật chạy ngay (bỏ tick = tạo ở trạng thái tạm dừng)</label>
  <button id="an_go" style="width:auto;padding:10px 22px">Tạo quảng cáo</button><div id="an_res" class="muted" style="margin-top:8px"></div>
  <h3 style="margin-top:18px">Đã tạo gần đây</h3><div id="an_created" class="muted"></div></div>
 </section>
 <section id="ad_alert" class="adsec hide"><div class="card">
  <h2>Cảnh báo tự động</h2><div class="muted">App kiểm tra quảng cáo đang chạy hôm nay theo chu kỳ (khi app đang mở), ghi cảnh báo và gửi về Telegram (nếu đã liên kết ở Thông báo Telegram); bật "tự tắt" để app tạm dừng quảng cáo vượt ngưỡng. Phần dưới đây là <b>ngưỡng chung</b> cho mọi quảng cáo.</div>
  <label class="chk"><input type="checkbox" id="al_on"> Bật cảnh báo <span class="muted">(phải tích ô này thì app mới tự kiểm tra theo chu kỳ)</span></label>
  <div id="al_offwarn" class="hide" style="color:#f5c26b;margin:4px 0 8px">⚠ Cảnh báo đang TẮT – app sẽ không tự kiểm tra hay gửi Telegram. Tích "Bật cảnh báo" rồi bấm Lưu.</div>
  <div class="agset" style="max-width:820px">
   <div><label>Kiểm tra mỗi (phút)</label><input id="al_int" type="number" min="10"></div>
   <div><label>Giá mỗi tin nhắn tối đa (0 = bỏ qua)</label><input id="al_cpm" type="number" min="0"></div>
   <div><label>Tiêu bao nhiêu mà chưa có tin nhắn thì báo (0 = bỏ qua)</label><input id="al_nomsg" type="number" min="0"></div>
   <div><label>Tổng chi tiêu tối đa mỗi ngày của 1 tài khoản (0 = bỏ qua)</label><input id="al_day" type="number" min="0"></div></div>
  <label class="chk"><input type="checkbox" id="al_auto"> Tự tắt quảng cáo vượt ngưỡng giá mỗi tin nhắn / tiêu mà chưa có tin nhắn</label>
  <div><b>Tài khoản theo dõi</b> <span class="muted">(bấm Kết nối ở trên để hiện danh sách)</span> <a href="#" onclick="alAll(true);return false">Chọn tất cả</a> · <a href="#" onclick="alAll(false);return false">Bỏ chọn</a></div><div id="al_accs" class="muted" style="margin-top:6px"></div>
  <h3 style="margin-top:18px">Quy tắc riêng cho từng nhóm chiến dịch</h3>
  <div class="muted">Nhóm tạo ở tab <b>Chiến dịch</b> (＋ Lưu nhóm từ ô tìm). Mỗi quy tắc chỉ xét quảng cáo có tên chiến dịch thuộc nhóm, trong các tài khoản đang theo dõi ở trên. Ô để 0 = bỏ qua. Cảnh báo gửi về Telegram nếu đã liên kết (mỗi quảng cáo / lý do 1 lần mỗi ngày, kèm nút ⏸ Tắt).</div>
  <div id="al_rules" style="margin-top:8px"></div>
  <button class="ghost sm" id="al_radd" style="width:auto;margin:6px 0 0;padding:7px 14px">＋ Thêm quy tắc cho nhóm</button>
  <div class="frow"><button id="al_save" style="width:auto;margin:0;padding:9px 20px">Lưu</button><button class="ghost" id="al_now" style="width:auto;margin:0;padding:9px 20px">Kiểm tra ngay</button><span class="muted" id="al_last"></span></div>
  <h3 style="margin-top:18px">Nhật ký quảng cáo</h3><div class="log" id="al_log"></div></div>
 </section>
</div>
<div id="v_dl" class="hide">
 <div class="card">
  <h2 id="dl_title">Tải video TikTok không logo</h2>
  <div class="muted" id="dl_sub"></div>
  <label>Dán link (mỗi dòng một link, dán được nhiều link hoặc cả câu "chia sẻ" từ app)</label>
  <textarea id="dl_links" style="min-height:110px" placeholder="https://www.tiktok.com/@shop/video/123…"></textarea>
  <div class="frow"><span class="flab">Lưu vào</span><input id="dl_folder" style="max-width:420px">
   <button class="ghost sm" id="dl_pick" style="width:auto;margin:0;padding:6px 12px">Chọn…</button>
   <span class="flab">hoặc thư mục của Page</span><select id="dl_page" class="sm" style="max-width:260px"><option value="">—</option></select></div>
  <label class="chk"><input type="checkbox" id="dl_txt" checked> Lưu kèm file .txt chứa mô tả gốc (đăng với "Giữ tiêu đề + hashtag gốc" sẽ dùng mô tả này)</label>
  <label class="chk"><input type="checkbox" id="dl_again"> Tải lại cả video đã tải trước đó</label>
  <label class="chk"><input type="checkbox" id="dl_vis"> Hiện cửa sổ Chrome khi tải (để xem nếu bị lỗi)</label>
  <button id="dl_go" style="width:auto;padding:10px 26px">⬇ Tải xuống</button>
 </div>
 <div class="card" style="margin-top:14px">
  <div class="frow" style="margin-top:0"><h2 style="margin:0">Danh sách tải</h2><span class="muted" id="dl_sum"></span>
   <button class="ghost sm" id="dl_open" style="width:auto;margin:0 0 0 auto;padding:6px 12px">📂 Mở thư mục</button>
   <button class="ghost sm" id="dl_clear" style="width:auto;margin:0;padding:6px 12px">Xóa danh sách đã xong</button></div>
  <div class="tbl"><table><thead><tr><th>Lúc</th><th>Link</th><th>Mô tả</th><th>Trạng thái</th><th class="num">Dung lượng</th><th>File</th></tr></thead><tbody id="dl_rows"></tbody></table></div>
 </div>
</div>
<div id="v_s1688" class="hide">
 <div class="card">
  <h2>Tìm sản phẩm trên 1688 bằng hình ảnh</h2>
  <div class="muted">Dán ảnh (Ctrl+V), kéo thả hoặc chọn file → app mở 1688.com bằng Google Chrome của bạn và tìm sản phẩm giống ảnh. Lần đầu nên bấm <b>Mở cửa sổ 1688</b> để đăng nhập tài khoản 1688 (đăng nhập 1 lần, app nhớ). Nếu 1688 bắt kéo thanh xác minh, app sẽ báo – bạn tự kéo trong cửa sổ 1688 rồi tìm lại.</div>
  <div style="display:flex;gap:14px;flex-wrap:wrap;margin-top:12px;align-items:stretch">
   <div id="s8_drop" class="drop" tabindex="0">📋 Dán ảnh vào đây (Ctrl+V)<br><span class="muted">hoặc kéo thả / bấm để chọn file</span><input type="file" id="s8_file" accept="image/*" style="display:none"></div>
   <img id="s8_prev" class="hide" style="max-height:170px;border-radius:10px;border:1px solid #2e3136">
   <div style="display:flex;flex-direction:column;gap:8px;justify-content:center">
    <button id="s8_go" style="width:auto;padding:10px 24px;margin:0">🔎 Tìm trên 1688</button>
    <button class="ghost" id="s8_show" style="width:auto;margin:0">Mở cửa sổ 1688 (đăng nhập / xác minh)</button>
    <label class="chk" style="margin:0"><input type="checkbox" id="s8_vis"> Hiện cửa sổ Chrome khi tìm</label></div></div>
  <div class="frow"><span class="flab">Hoặc mở thẳng sản phẩm</span><input id="s8_link" placeholder="Dán link detail.1688.com/offer/… hoặc mã sản phẩm" style="max-width:460px">
   <button class="ghost sm" id="s8_open" style="width:auto;margin:0;padding:6px 12px">Xem chi tiết</button></div>
  <div id="s8_msg" class="muted" style="margin-top:8px"></div>
 </div>
 <div class="card hide" id="s8_detail" style="margin-top:14px"></div>
 <div class="card" style="margin-top:14px"><div class="frow" style="margin-top:0"><h2 style="margin:0">Kết quả</h2><span class="muted" id="s8_sum"></span></div>
  <div id="s8_res" class="pgrid"><div class="muted">Chưa tìm.</div></div></div>
</div>
<div id="v_imged" class="hide">
 <div class="card">
  <h2>Chỉnh ảnh bằng AI <span class="badge" id="ie_prov"></span></h2>
  <div class="muted">Thêm 1 hoặc nhiều ảnh, chọn yêu cầu, bấm <b>Chỉnh ảnh</b>. Dùng <b>AI Muse</b> (Meta Muse Image) với khóa AI Muse trong Cài đặt.</div>
  <div class="frow"><span class="flab">📁 Lưu ảnh vào</span><input id="ie_root" style="max-width:460px" readonly>
   <button class="ghost sm imgpick" style="width:auto;margin:0;padding:6px 12px">Chọn thư mục…</button>
   <button class="ghost sm imgopen" style="width:auto;margin:0;padding:6px 12px">📂 Mở</button>
   <span class="muted" style="font-size:12px">Ảnh chỉnh lưu ở thư mục con <b>Anh_da_chinh</b>, ảnh tải từ 1688 ở <b>1688\&lt;mã&gt;</b>.</span></div>
  <div id="ie_warn" class="note hide"></div>
  <div style="display:flex;gap:12px;flex-wrap:wrap;margin-top:12px">
   <div id="ie_drop" class="drop" tabindex="0">📋 Dán ảnh (Ctrl+V)<br><span class="muted">hoặc kéo thả / bấm để chọn nhiều file</span><input type="file" id="ie_file" accept="image/*" multiple style="display:none"></div>
   <div id="ie_imgs" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center"></div></div>
  <label>Yêu cầu chỉnh ảnh <span class="muted" style="font-weight:400">– bấm để chọn nhiều yêu cầu cùng lúc (bấm lại để bỏ). Nhóm có dấu ● chỉ chọn 1.</span></label>
  <div id="ie_presets"></div>
  <label style="margin-top:8px">Yêu cầu thêm của bạn <span class="muted" style="font-weight:400">(tuỳ chọn)</span></label>
  <textarea id="ie_prompt" style="min-height:70px" placeholder="Ví dụ: túi màu be, thêm vài bông hoa nhỏ bên cạnh…"></textarea>
  <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:4px">
   <button class="ghost sm" id="ie_save" style="width:auto;margin:0;padding:5px 10px">⭐ Lưu lựa chọn này thành mẫu của tôi</button>
   <button class="ghost sm" id="ie_clear" style="width:auto;margin:0;padding:5px 10px">Bỏ chọn tất cả</button>
   <span class="muted" id="ie_cnt" style="font-size:12.5px"></span></div>
  <details style="margin-top:6px"><summary class="muted" style="cursor:pointer;font-size:13px">Xem yêu cầu sẽ gửi cho AI</summary><div id="ie_preview" style="white-space:pre-wrap;font-size:12.5px;border:1px solid #2e3136;border-radius:8px;padding:8px;margin-top:4px"></div></details>
  <div class="frow"><span class="flab">Khổ ảnh</span><select id="ie_size" class="sm" style="width:auto"><option value="auto">Tự động</option><option value="1024x1024">Vuông 1:1</option><option value="1024x1536">Dọc 2:3</option><option value="1536x1024">Ngang 3:2</option></select>
<select id="ie_q" class="hide"><option value="auto">auto</option></select>
   <span class="flab">Số ảnh</span><select id="ie_n" class="sm" style="width:auto"><option>1</option><option>2</option><option>3</option><option>4</option></select>
   <button id="ie_go" style="width:auto;margin:0 0 0 auto;padding:10px 24px">🎨 Chỉnh ảnh</button></div>
  <label class="chk"><input type="checkbox" id="ie_keep" checked> <b>Giữ nguyên sản phẩm 100%</b> – chỉ được đổi phông nền, ánh sáng, bối cảnh (màu túi, kiểu dáng, chi tiết, kích thước giữ y hệt)</label>
  <label class="chk"><input type="checkbox" id="ie_check" checked> <b>AI đối chiếu ảnh mới với ảnh gốc</b> – chấm % giống; dưới 90% thì tự chỉnh lại (tối đa 2 lần) và giữ bản giống nhất</label>
  <label class="chk"><input type="checkbox" id="ie_sep" checked> Nhiều ảnh: <b>mỗi ảnh chỉnh riêng</b> với cùng yêu cầu (bỏ tick = gửi chung làm ảnh tham khảo, ví dụ ảnh túi + ảnh bối cảnh mẫu)</label>
 </div>
 <div class="card" style="margin-top:14px"><div class="frow" style="margin-top:0"><h2 style="margin:0">Ảnh đã chỉnh</h2>
  <button class="ghost sm" id="ie_open" style="width:auto;margin:0 0 0 auto;padding:6px 12px">📂 Mở thư mục ảnh</button></div>
  <div class="frow" id="ie_jbar" style="flex-wrap:wrap"><label class="chk" style="margin:0"><input type="checkbox" id="ie_jall"> <b>Chọn tất cả việc</b></label>
   <button class="ghost sm" id="ie_jerr" style="width:auto;margin:0;padding:6px 12px">Chọn các việc lỗi</button>
   <span class="muted" id="ie_jcnt" style="font-size:12.5px"></span>
   <button class="sm" id="ie_jretry" style="width:auto;margin:0;padding:6px 12px">🔁 Thử lại việc đã chọn</button>
   <button class="ghost sm" id="ie_jload" style="width:auto;margin:0;padding:6px 12px" title="Đưa ảnh gốc của các việc đã chọn lên ô chỉnh ảnh để đổi yêu cầu">⬆ Đưa ảnh gốc lên ô chỉnh</button>
   <button class="ghost sm" id="ie_jdel" style="width:auto;margin:0;padding:6px 12px">🗑 Xoá việc đã chọn</button></div>
  <div class="frow" id="ie_selbar"><label class="chk" style="margin:0"><input type="checkbox" id="ie_all"> <b>Chọn tất cả</b></label>
   <span class="muted" id="ie_pcnt" style="font-size:12.5px"></span>
   <button class="ghost sm" id="ie_redo" style="width:auto;margin:0;padding:6px 12px">✎ Chỉnh tiếp ảnh đã chọn</button>
   <button class="ghost sm" id="ie_copy" style="width:auto;margin:0;padding:6px 12px">📁 Lưu ảnh đã chọn vào thư mục…</button>
   <button class="ghost sm" id="ie_delsel" style="width:auto;margin:0;padding:6px 12px">🗑 Xoá ảnh đã chọn</button></div>
  <div id="ie_jobs"><div class="muted">Chưa có.</div></div></div>
</div>
<div id="upov" class="hide"><div class="authbox">
  <div style="font-size:26px;font-weight:700;margin-bottom:6px">Đã có bản mới</div>
  <div class="muted" id="up_sub"></div><div id="up_notes" style="margin:12px 0"></div>
  <button id="up_go" style="padding:11px">1. Tải bản mới</button>
  <button id="up_quit" class="ghost" style="padding:11px;margin-top:8px">2. Tải xong thì đóng app cũ</button>
  <div class="muted" style="font-size:12.5px;margin-top:12px">3. Mở file vừa tải về. Dữ liệu, đăng nhập và lịch đăng vẫn còn nguyên. Trong lúc chưa cập nhật, bài đã hẹn vẫn được đăng khi app còn mở.</div>
  <div id="up_err" class="LỖI" style="margin-top:8px"></div>
</div></div>
<div id="licov" class="hide"><div class="authbox">
  <div style="font-size:26px;font-weight:700;margin-bottom:2px">MKT-<span style="color:var(--acc)">TALLC</span></div>
  <div class="muted" id="lic_sub" style="margin-bottom:16px"></div>
  <label>Bước 1 – Gửi mã máy này cho người bán</label>
  <div style="display:flex;gap:8px;align-items:stretch"><div class="mcode" id="lic_mc"></div><button class="ghost" id="lic_copy" style="width:auto;margin:0;padding:0 16px">Chép</button></div>
  <label style="margin-top:14px">Bước 2 – Dán mã kích hoạt nhận được</label>
  <textarea id="lic_code" rows="4" spellcheck="false" placeholder="MKT1-…" style="font-family:ui-monospace,Consolas,monospace;font-size:12px"></textarea>
  <button id="lic_go" style="margin-top:12px;padding:11px">Kích hoạt</button>
  <button id="lic_close" class="ghost hide" style="margin-top:8px">Đóng</button>
  <div id="lic_err" class="LỖI" style="margin-top:10px;min-height:18px"></div>
</div></div>
<div id="authov" class="hide">
 <div class="authbox">
  <img src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAALQAAAC0CAYAAAA9zQYyAAA8jklEQVR42u19eZwcV3X1Oe+9quoeaaYlWd6IzRJsByyWmMVAMESsgWB2JMySj4QvMQTwBxjbmtHIbnWsZWzjhdjsBGeBABJLQiCQALbBhBBwCMGWSFhtY2y8SeoZabqr6r13vz+qejSSNdPVMz2jGanf79fAD41a09Wnbt177rnnAr3TO73TO73TO73TO3N+2LsEMz8CEAJgI4idINYA2NHhNV0FwXYAp0OwEcLsHXunB+g5Bm4VxCoQO0CsgmAN/FyBT6pQABQAYCcEp0NQgxA9sPcAPVNAtcALeNbgD/lz5yHC0iXLEheupJaVpKzwxDJ6LAOlj8Kyh4QgCIECmAJoUkkTglEh6oqyW8j7A8UHAexirb5nyt9rDTROB7ETgu3wPYD3AH1ooAiItVA4HUQN7mCgSPXYpXD2UbH3pynI6QR/B5BHCvBbAI4B2B8EzGIqC17Z1r/gAThB4pASqAO4F8RdJH5G8n805Mfw6icwu3998I01AfDsphP0AH70AloExHYobAe4He6APxtefrJV8iTl/O858EkgHkvgt0yYg1b2A9EL4DwgAg9CIMVBRQBCEIBSBA0B6INuDAekqTQUcYcHblXEv3vx/xGY4DbWdo0e9GQx23dC1hzF0ZtHXS687aEglpHlFTvmnqaI53nhagCrTMglUBmg4ASpA0TgJqJglkYQBNmFaymYuBXkoBtDaQWlNQGT/z9WkDrco4DvQfEGJ7wx2rT71oPBPV261AP0Ys+JAcUa7P7/b+lKJ+oF4vlSEawOAp7YArC3AitwkAyyzICrDuON2AJ466VDA8IQIJA2Raj43wryVaf9PwYY+14LyBP1wNqjI2of0YDOc0yZ9OWW4Je9wIq8FsALTcBjQQCpILHweSKh8qjLBZ4ytRIfIWGCgIDOPosT/Ajg5zX4WW7aveNoitpHIqAp26AmR6TmhhWP1XBvhGCtCXgKFCCJIHUTaYciF/W1kEkA12FAIgBsUywh34RW1+uG/iKveHAMAGQbNHbsv9F7gF6o3+o2aK7dnxunwwMvJHGugGebiBFSQZxOAH2xg3i66O0BeEUYE2bPGpvKHSD+1ih8nLX67Yd6gvUAvYBSi1aRJ2ugk98ZWKPAtxvNs6AAGwu8wOYgVsBRUwRnUVuA0EAjIFwiY0J8yih1LWu7bzvSIjaPgGIPrMELQDc8cA6IC3SgngQBklh8zhooHuWceytqawWjI8LGkkDh017Ue1sMiWyDXuzFIxczh9xKL9IN/WcrqA0q4NPggSQRhwzBet4YCOY8RKdgaNF/2f/CXN94kuXbXhPalAibSAzgr43gMm6u//JQqVsP0POUJyeDlScrg0u15ouBHMgA5yKtmESd+RYQCWijAGakIHJYFr+qgv1NGi9wHrAeQuRgysE+V59nMrBdInWQV+3Zo65Zee2u0clPvx6g57A9ze1wo+cvXbmkrDeIwtu0YZA0xQNAN7/4SfmnAFBGQSmTx3xmIHSJwIvUIXyAxL0e8gCB+wnsccCYAscBHwP0WRSm8ZSSFi7xQEURyz1wnBI5VsjjBDgmNIha/DI8Wk0UiExw6Krrn1PgtILRJcIn8lMvWB9sqn92MUbrRQHoG6swz8mbIvHwwOs0OaIjPjxtCETgyO6kFq08E1kbWqsWt+uANPbjJH4u4A6I3OrJH0eKv4BO7wH27ZrctJnJuec9xy+plOKVZfBkB3+qQFaJ8PGkPAbgw03E/V1CmwM8b5t3I01pATsMaKAAZ/GF1PqLyiOjP1tM0ZoLvlW9JovKctGKk3xkr1ZGvQYWSKxYEHq2X2bO3zoAKjRQCLKSKI39KMEfKoVvefrvpN7c1rd5968KCZzQgRa6DbsgVfQlbtmp2stTReEsCJ6hiNNUlCUmLhU4n4H7IBXIbG5qCcvUPsVu8X7YbB794GKJ1gsW0NvWQK/NqTi7YeAcklergCckje7kyQI4CBBqaIQZOKzzdwjUDUrkK9qYf2PtwbsPlcNPaKJ3ZKL8vJKTrmiud4KTboqHdPXkwwhwd+XxzuF5IvISAZ8eRIzggTSRVmqiZ8uxe4ELNLQKCZfKPyfjfFvflXvuWOhMCBcoHWdYg733bccuXbEivsoE6s8kFSQOTs0ivWgVQorQQd5wcIn8RihfNoLPolm+mVfeu++AqLsRukgknfPhAkBhFeTgCCnVgVOcUy8RkTUgnmkiAokgsZj1jd96eoUlGmflPmflvGjr6Lb8unAhpiBcqGCO11d+V2n8rQn5+GRcnOQSy9l8MUbBqIhwiQCQGwD1N1r7L7E2uuuACAxgLidSugbwjXCTf0fZUDnDQ17vheeYiCfBAUkiHoTMhsL0AhdqaBrCWlxj9J4LWYNdiCkIFxSLkd/18WD/H+lAfVArLkkSseSEcHJGhU6gYRgRNvajCviMIz4aXjr6/QNAvB1YjFMgE+Nak8C9+52VZf1L8WoonKs1zwTyJtMsgO0FQsKHZWoXy81Jqt7Yd9nuO1sBqAfog76U1uMrXT9wmYnURS4ROD9zBsMLXKCgVYmwsTygiI8mCT5SvizXMbQE/gs0EndJJst0/bKzqfw7tVbPA4E4Fs9ZUJwisGGJxlq5O7V8fd/WPd9cSKDmQtFh3Pu2Y5ceszz+G11Sr0oa4iAzEw+1aLygRNjE7wH5waRprltyRVbgHclKs4MHGQ4Qal088AcEBrVWqyFAnIjjDAVaXuAiQ+0oqUvwlmikfv1CKRa5ELp++y485mFRZL+gI56ZjM8sxWjJJ8OI2lpxAD5qU1w2EZGrMBsBXzvKJjgOVtSl6yuvpsIlOuITfJxJaGdSaIvAU4FBSKaJvzjcPLpJqlCH24qBh7v4aw4tfYwx+p+04SlJc2Zg9gIXGmgGhE/ka87KcDiS5chShTm4eDoaj6yBxrYsvZLzELlK5R0A1uuQK5KmOJHOi27JNCw+LFMnDXl/tKX+jsMNah5OMO+9sPKkUglf1oonzKT4m4jKZWqXyj3wGDab69e3ov/GHZCjLSJ3ooVprKs80oTYajTPgRPEtvNoLdl/2LCPJm3KJwJTfxM2Qg4XrcfDBebkov6nq0h/WRMr4lQ6v5ACZ3TWnk4T+ftA0gu4ZfyexSqqOQzUn24Vcna4sgbEVTrkSXnjaia5dRr0MXAN/9nP/2T0nDXb0NLXyBEL6P1gHjiTEf9Vk5U0lY6ZjFal7aw84Kx/d7R17BPAgZqP3inIiuwEuR1u7wV9J5TLwTUq4GttLHAOXqnOmBARpGEfg7ThPx/8dHTt4bA343w/6uJ1lTN0iK8rcEWSSkcXTXIuNChTu8TfkKb8s/JI/ReyDfpIot8OZxpihwfeAsWrtWJ5RmkgMlDbhnw62Fx/nayBnk9+X80bNbcWrnlh/6k6wD9rckVqxXUIZq+yqlrbhr/80ktHX1Aeqf9CqjBc2yv6ZhXV1sKJgLIG2mwe/bBP8Szn5cdhmWaSbLVohAyScUlNmeckwwMf5XY4VKFlnoIn56tpsveCvhOiUvBto/noOOksZ/YCFwXUHrLPOvmzaPPopxaynmCRpyGGNdg9g5XlSwP5uA7VK5LxzvNqEdhwCU2yTy6LttYH56v5wvloZwMIra3cZEI+LWmIpSr+GBOBDSMa7/wdLsWacGT0+1KFOZQHXe90f+g4HR643ITqwjQW7wVUnYK6TJOO+/PCkdHr5gPUnI9KOhka+GzQp14dj4tV7BDMZRqXyn8m+9Qr+67a/auFph04wt2mwBq8HRp4uwrVdc6KeA8p2jaXzATHGwOdxP6lpZGxL83198c5V80NVTaFSzicjksKIOgIzH00Lpav67p+Na/dNbqYhzcXO70XDw2s1QE/AY/AOfjCoBZ4nY2tjVnRzyht2vXjyU+ARQHoCTAPDrw2LKtPp7FYQfHpkklg/sdf1OuvPe1axHN5EXqnzfdxLgJ+BGk6OPAiFfLz4lHuENQuDKmtlf8xiTkTfQ/um6tegZqjItA2h5Y+Rgf8mE3Fe5kBmJv4vP7f+qtPuxaJVLMxrB60DhML8hGkUoUJRka/mjTwUhDjWkPl41rt/z6hk0SsKfExqbYfy4E8Jwyb6vojaico1UeUtFKf0ppLvYMULSQmioim/6ebv73ntdgGL9Uek7EgQF2DlXMRlK+of0NSvBwKsVJgB6A2aUPSYAnXJkP972QNNjePXMARupqlBUmy50pTUr+bi410R2BO/A23j46uWX0TXI+WW4CR+lwEwUj96zbxa6kgSk0YRRYJeMY2xSmjrojXVc7IQa0WZA7dynGb6/pfGpX1F9NELFDsDhSBCyNqm/ofGmN+n7XM6KQH5oWdU8eD/W8KS/qv06R4jdTKp9PU7wgao0/FXUi62UlUXaN4ToeMnr90pTbqI86JiBSvgoOA2lm5K0nTl7K2a1TWQPfAvPAjdTQy9jdx028IyjSQYjVOK58OympVEg1s5nY4bOtelO7OG63KUoNSSV9tIp7gLFyRClgEohTgIQ0fyyuXXN64S7b12IxFcT4Ce8u5CEojo5vThr8+7OugTU7otCFOh+pd40PLnsW1cLKmO2ZB7JawpTnYf3ZU0v+UxmJRvHnigog6afjXRyOjn+o1TRbp9rDlUPbYgW+aUD0jaRZTT3qBD0Mqm8qPg7H6GfgNbDdSD3ajtf2bvceXj4kat2qjHmlTkYLR2YUl6qThr45GRs+XKkpAD8xTngU6ddOqdcbPX35y0Of/k8RKZ1EUA9lgwD5/STgyemk3GmfsiiR0qLIl7ONQ0XnALG+GchY/DbbUT+uh9ciQn6aDAy/SkfqKS8VKAUJAAFGEkIht7J8YXT72s9kyW5xVIViDxBv6T9FQt8Ij8Oho2Y5QIfVOPgDyvwEYSE9sdIhv3YdLYJJYfSfatHvHQmV/JkkdRsI+risa3LzARWXqdNz/Qzgy+srZdoRnTmzvBAn42HLE9DGKG+JUZ14PhCAMS+pd6O2znbZsd02BwJ7WUbCZ70HVGlxmEVHfkDYqzw8jPjmJ2+fTitBpU1wQqVekQ5XncWv9G7NJPTgbznl8eNmzS0a+aVM4zNCR54Bllr1z4JbZzFcuihvunaWRsb8s8kVL9pSUw5lPx0PLnqC0fB8C7aW93a8g56Zj+c8grJ85G53HzGi707MLppzfRBIyi8tHQpMwvdeBLwFUGDJMY/lxFJ38Ialmq+raBhpAmkOVV8Xrlj1RAHa7E9emPe6lChNt3fMjZ2WTKVGjQGucgE5icUGZT3bJwGtYg5/wGJxrQMu2rOmRrl/+4qiknpXG0jXD8d454EsWKNDDX8jazgSrpo+8IiBOhzxQXTGgNf6aSjYTEKya54SulnHK0aNGR9KGvy0IqQWF0gfCiXhw421VhFiTLYKa+wi9I7uoXtzF6OUKc3K8wAUZpfmV0paxL7dmMqf7OzdtzAJNf2IvNSH7VYA/bAxXnt/NpkXhGxEA34KU5HlSMK8loZIEPijzsacmA68hIah2/nurGUXnwcrzw1A9I4nF96Jz95f5aIIulSSkv0AAbi9Q0zynBisXV56sDd+eNsRqktrLVXIuApwOkXmc8Of2rEAMNtdvcrF8OihR+wKtcRKAg1Aw1Frj3Gmdp2YUnSGD+d/sBeg52CdoylTOyge5de9ObINaW4DGkipUYvF+ramFYJKIC/rU49Njlr2VNfhu6iWKYkUEDCIMuUT2aQVKe7zoNBEflNXjbLr0JazB39hhlFYdMRs1+Hh95Una8Dm2F53nBMyBAdOm3BdG+AupZna/bZ+a2+HSeODcsI9PS2JxuQe0crF4aqlKdclx2AGZ7wIR26FYq9/urLzflKiKCJgko3fEizofAFajM7aj+Adc09oML+fpkMpLTw03F5hWIZVzUs23CqjpuGSpQmVA7TsBmltc5v3M/PFN5+BNxGPi2FzKGvx8F4gb8ygdRv4K25QHtYZup50moNNYxBg+O1k/cCZr8J3UAEUlnuRaOKn2nQDiNS4WQS86dzt3dkFInY77H5aeNPrRvBPriqgc4zi4Ioi43LpsDfRkVZttiDMB/u++wcqT57tArNXgs2J17wPe++t0lGfJ7a+FVwHhBW+dHEy7F6E3ZhchTfTrgrJa6jzc0b47e66mlen5Hq6Fa0vTtfQTQ5XnhBHfmDYfat5DgF4ArakN5arD8blWb8xcmcJYrksbsltr6La5NKFdItAKr5LqkuNazk7dBHR+Z/NPxM6fhdjRRtOlsf98cFn9hnYdQQGI7YBUEYK4Nn8PTimoj8WFZfXseGjgnBYDMW83KiHYCM2r9j4gIn+lI7JdLk2AzsGakqqkqX7N5KA6a0DLGmgSkp7a/1QdqMenichc7J4+qmk6BdpEGqHGRQKwxSZNebZlU/BxMnCBKXNVmohto6OhtyIkLpPqsUuxY35pvOx+A73n+9OGNJUqFKUJB4jwj1rv0Z0InS+BFOINKpMy9aZJuk3Tlah8imu4efTn2Da9mq7VApdq5be15rBtim9Xz5BQaQoflNXDkzhZN980HmvwWANVvqx+uxf8oykWpXWaiCiFM+MNyx+ft9XVrAAtAPPJ3BI9Xy6p9NKNboPZQNmGv2uspEeK6DVylaMkibzPhOxzHlKkniGhbFO8MniPDA88Orsp5vG7XJPhyYMfFFcwOxA4U6KCs68uGoBVu0cbADTtwLN1wN9KLVJk21jdInv5uQCjCOxsXgBSHZAeMryytmu0UCG4HS5dV3llWFJnJ43iLq4E6DzEhCwnHlcQEOycx+5hXhOUf7bn20nibw1DFjGqUbAAwVfkklg3Oz30juwDG8/nqn6lwoaoRRmfnSBNu2jaIEAYUkHP4moIgBJNvNt/L9o69nfy0zaFYDbuJlI9dmmaxld7R+m4LZxrj8NIvbIxNPACbh392rz6BbbMO9fz72BwOZLpHZSyVElEKT4+cctXRdx9a7sBB9NOOQUA+5py+RLtv+ud9AHwi4WAdgoaHo7k2SbiG9Jkoos2uzQhpEpT+QxS+RZEAgd2/ATQgA+UUlHk/4WESLVNkbQdijW4eCiuhn3qEfG4zGgdmxdQMhONq+RcPAk74OZRQ+0BwBGfRVMu1Qqhk+lTJhE4XabxDf8iALfmN4BfVMvru32S4YG3B2V1XbJv5muWDzbydg33f8zmsb+bb+G8NnKLeKgiwvlpB5T7qNN97p1hwcGB7n+WgW+EJfXcSa36aU2IktjfFG0dfc7sIvRBm0lbKcgiOgaATS2XdDX+COCF/bkizMxyWt23nc5o5brir9NaBYkVN5MNsJOzj0znoapSXfJp7Nj3wDzOKioBJCU+B4XnItt1OF3yr7wVAHiKVJccx9q++0TAqSQBprDGdRH6Mks1MxlMhufki/I5A4S59BJpRc/Gusqbwz4+K2nMfqCCBK2Dj/q4It6nN5VGcO48Nls8AWl4fhUNSdqlHQRoPVwYqaVxUz0dwBexHWoq+rhHwS10F/0dEKkuXWkMRlwivltpospoPGdCvjmZR50Ha/AiYHmk/gsB/ksHbN80EQg0oBVWTyYreoBebCcXH6WxGjElHmsdutmlpfeAVtQCuRrza5qjc/B9DToHbIGuoRd5ekuK0QP0YlzcsxYuGV5+lg7Vm9PGzFiNtsaJsbiwTz0rHh543bzpPHbmABbcgGLaIOWtgJBVo0NLjyUzWWoP0Itpt0lu3gJx1ymCc8ipZToPmUedR7422YT4rySRXUG2DUCmawpZBx+EaiBQehUAYO2hsdsD9EI8uXF83Ky8MyirJyZd4M8L6DxOTuJkaD50Hjnvrlir7yHlhzQE2LZw9zCA9nwigAmNUedqu4yIb/+q9m6OrhWCG+Fk3fKH6wDVXHw01wBr6Tze3RgcOGWedB4qexrxe4Xy6FZ3lf6MWantmJnptX/1DMq7VwgSktBdbUL2FxUfzXK4YELnoZHrPOZ4XOum/Ri9JUcO2xaGHhDhY6crDM1UvKcd6n8jS+pCG0sd4HR8tQ8jSNrktnDrnmt769e64LW9fvlLwlBedagplDkLly2PuZJ6RWNw4IVcO/qvc9lBXJ1TdZG4HTbRThFapo/OKmvS4xFSPXYpef/eQ7XszVSCJAf1tDBSTwidTB/HPYASwdjfNF1u0zsFCsEdEKme2Jem4+/znpJ3xObzdwAEYhSulA/jSdieCfPnROdRy98z7L/TJ+P3hgYPSy2mTK/yZhAoODZOGicB+B9UwYn3mTLl2DnxA49ALD5JJUkScVO+UknREOfgv5c/MqUHzxlV/oo1+CQZXx+U+WibipvvySACOknEm7J6XHp7/9u4He6m6hwVo5kMmazdMw7il9CEtHFL9QIfhFRa9EkHSAKmA3QrXSDkZHgoAIbZhqNDv4jApaIp+o7JZjS906FgZy1cc2jF6drgAtsUd9im6jmh87hEho47fjXmsEDMGywU+TlUocLQQwPUeMRU2YA6NP95Yp+Qx8HLtMm6AGIU4EXqMew9+S/ZAzQ699rOLrS9VhtG3meF2mGaPqd1EBNxRSrN+fHzUOrnhf8FAiL+4cVYjmr+tmm8HILlvp1yQCBUAMD7+8O9u48eQWqXC8HtcPHgwBvCsnpu0aU7c10g2qY4Fao3J+sHnjLXOg8RubNwGBRAwBM7ou0SJyuUQjkrKqeBKCFQhAjuYw1W5PCZbS9q8dFgZTk13+vT7omPZnsynQe0CK6eQ4oy80r0cjeKzRnmWTaPP6jemwLQE48+WW50Np3RnugGALkfwJTtyN5p43wEbA5KPCG13REfiUBktuvR9vt5nBUPDbx+TnQeeb1VMrzfZ9FTFVlrICIrJrfQpwZ0y7+Oblk+DyFtHwAESDzQo+xmJj7aN9j/NBPwLd3inAWQ0ICaXfku6LI1fSNy4TH9LUfRbl+LpkXdOljFPKOYDm0ZjzgwYWIzLaBzDpqa/QWrzpbD9Z4eRGcGakN1ndZQ4rsziR5GZOxwkRX5URBQZjPxTkI5CxeU1cmJtoPMveq6yHIIAFjafYCMaxYwaBaBgEtvORfBZCJj2hzaeyzt6IMLRnvw7LwQTB898OdhH5+SdGGtR754hzb2t5a21K/QwkuhUQQibdcY24Z4ZXC+VAdOWV2D6xqNl0NxaRg1ADYLNZEEgEj05BNPDDrQcqhSZzM1bPRg2kEhuAZequWHUeNSF4vvhuqRrf8izxcBzZb655KGvyEsUYvMvH1NgE4gJmQpSfDeudF59CekJJMblm0+ZgDEpjCgPSXs5FdWYNyDamfiozgOrzSRWpZPoXDWZo8RdZL4Lwab61/HxsyPEFDvtqnY/P1ltjqPMFIvT4cHXsi1XS4QH3aHA2CLXAXJiIgAsOZQ8FddmWQR3xMjdTLwOjTwgqjEc7pRCE7ayRKLlovynNLfmK9X8xYfDMpUs4nSE+6mIiKeV91WRdjVQYC7ISL0XdOkHuKOlA6fSz12o7D46BElDV4rkrshzf6NnSlTOSfvL20a+9+WJuSmvGUdRrIxbcp9JpsK8bMZqk0S+KCPq06JK29jDR5d1XlIR9ei3gmgve/0bqY56vDZ6U1fzXfUNHdfFPTxd5Jk9uKjltlj2pD7GiE2SxVqY87t1jJ9umJtdJd4bFAh1WwLRAJ0sXitccneC/pOQJd0Hj/dBU1CF/ntmL1cZQq3qikitMQdfXRK6SiKtNkTSRB0VAjW4Job+k/VIQdtU3yXlHTZThaRjctqo7tuAlRt8qBFvgQzDOt/lTTkljAqvARzSuGSdRBT4nJjzKZu6TxODY83EAaF3LyyRl5yH0J7qJ9WU4Sf8c5SaC49iszJlWtKI1DuxsJG3LmrqHLqfcaw7LswhdLayWIb/kelMNvJsvqgnSwTSzBr8M6rd3s/ezpFText4Z/sGxx46qx0Hq2gubQRCRAVHMICBOlxu+5Pixd/Invzv1r0oleOkvDsTInKWrmUm/btaK26K1IIxsOVNUGJL+6W+IjIF1USF7IGO5UVb6tl3XfZ7m+nVj5hCi7BbGfHrzVVSFw1y8YKAWC8YfoAKfsifqrZhx7HXyKZfNMeGtAtsYhgFP6hXZipXdGx/EgX9+eNC2Mb/r+iaPQKWQON7W3ALK1CcMUAIVc5J9IN8dEETRfLl4LNo//adnVy3rKOkAymsR81xZZgttV5mLI6Kx4eeMNsdR46RD/JUjExHCDE6FTeHOogy9b8GSq78y00LKJ+EuC4I1ncL4AoAs6LF+CtLS+7dsrC1v7tJLG1oKROcilmXwhmvwttKolol9F0p7fZ/VeDx0Zobmn82ntu1iWqLpjAZzoPwYhcNkOdRy6GUyLHBAb0BaUWkJzk2NgO0PmF6TPYlTg41f5OJjxAkWMnLtyRuwdFOyfvC7eMfk+qMO0GgVv7t+MNlTOU4XndmkIRgQ/KVN7KB0ub9v643U6WAwrEKlS0t/6+dFz+Nwowq+Wpk3QeJyV77FDrpkGHayqyJ44/HpogC3jcERDivqlSZnUosQjGZTcgewuIRZiPUR4n1RP7DiUWOSLWFQdQacP/MgyiS4quRphIORzebzR1N6ZQROADDdqm3B9CLm3pqQs7yK4CeS1iL/58KLLjfsOhdB5N8Urj3c0N/aeiU51Hy3TR4+ROxHAUuadYY6V1uffurQN8kO0W1BNwHhDBStjGsQdMvRwhh4QoRXrI21m7f2+rdV1EfNQcqvxZ2MdndEN8NEHTRVTipcaRsQdbeupO9pzINujSyNg/J7H/UjDLApGZ4aOYkCU6vneme1uo5JEdsoe/LgToiUncjyAFcE87TXTu3SthgDCFPXmqSVws5oWYZeo0kU+Utox9pYhPxX4L3CXHGYMtufiIXSpKVTouO4JHjn6k0MasqQpEgCLyHptIU3P2BWKu83hZun7gD7i9OI23PZ84oeC34eELmc04wBO3T0VCqEMVMvk/cnuRxwABB0MI9KlHksh/4vEey/2BuPMLP95bFriJvtxEPKZbFrhsaemUXMC3IG23MWvaAnEbVGlk7Cfe4hpTnn2BKLloSARXyrkIcHp7nYcAXLs9S1EEPL2QixegvRVQyZ1TkRAPeZPV+7t/P+1kEhdeHneE7d72KqRKrX8Pt+69v8jjfcICd2jZ75tQvalbFrjSouma8pVg8+hX29J07YuxTOex3GyxDf8rY2an88iXZLqgrFa5YwbWFDF8nHQzKlLOcYl8z4RUU3UyJTPAgXUyGpbdXVM5DKhppCL/U8hzrOUbST6+kxW2Czw6u6BEkzblq30jY39XKNVoNWU/jAD01023f3tGNJ2VFEZdWISmK7R/exXIdQ+OecGgDjj7QQCAcBBLDkkVpjCFuxMSbhm9JbVYp4jpNP6SzZXxV0j2PlhsBGsyIC1/ks+TtZ/EtQKInC7vPqnMWsZ7LOr2tgZsKvsCj7cX2r0N7N+//cvK+UFZPS5NxKlu6DVyNZ23+HC0afeOwjRdkQJxDXS0dfTvk3F/86wHAQiVJuKjiI+zrvKKfJVxW9Eas7TDlC+r35TE/oYgmvL3yJoqkJ+xBj9Vnq6m8hzbB/UL5/Cg0eC0ZtSESh1EK56YlPaeuuiZDoHTEbVYXMKR+i9uqhZob+dTKI3hyqO0wcXdssAVgdcaKm3Kg2Hoap3QdOhMoPEu58Qptp0YaS8A9RBxsj6n73wndgaE2ujdlA09gQJA+e+O/KFbTMeKy3bXAfyEur0ZtWQgUJrylMVspC6ACyOaZFy+H/y8/j7ZBn2w4Ge6KRTt5WoTckkXLXBFR1Rw/AvW9j7QKU1XKDpug4621H/gEnzMZFE6yddJH2qds2+bS6fig5I6I06XvrRwlF6bFYfh1j032xT/GpSoHkIntux0oX8wncxCTec5BoUfFDajzm7OZy/69rYTC+Kt3A6H7e3b2/stcJe9PCiplyfNrhWCPgypbEN2BtGeD82YpitC41WhQrqLbez3hEsZhSXqsEzzkFdIVdDBFBS9Pm+F+47s0ERtdE6gJgWEfCpHp7GkQn/bdDILNf36XvlurtVg+yXjAoDPlHMRzOXevjlvb6e4MtpS/0GrOVJIfHTF8Us0/NXeSbs1kp0VbgQBfxFrSGZK0xWi8QBw6977fYq3wMqn06Z8Mm7Kp1uvtCGfiZvy90niv63U9N4ZLcYjjHimHe5/EWvwRYRLLf46HNn97y6Vfw5Kk8bGBKI1IZCfl544evt0Mgsz3U5mm8gtImI1YWSST9Ih8+jM9efRycrKKqD+w3ncTNodP4uA2jblJ+Gx/bVta+q6UDTMxEc2HmpeHPapR810//ahGjpRiTppyL9EI2NfnjVNV2R3IEBeProNwLapfi4eHnidjniWGxeHaVZMy8TkkxoG8JVO834abLRWXjwpbfMwUEzx/Va3c6rrYaYzo46eOvaz9IeVnwWGj0kyxmPaJeNBmSZtyAsA/LDdkvGF1t7OH45v43vuauTRWQrsrLYytORx1uB82+yOn3OLpnOTabr54d1FqlCHnEC5Bwa74JIkXwdRxGc6Fh9GfGY6VHkea/VvFKE+W1Gal45+Px4c+GJYVi+Pm+K4f/Dk5hkt3sw/nOFaOIp8O4e9L9KWFJGzFxMf7TPOWSeJvz7YWv9G63MXKQQBIBF9nTEMumaBmwUGZVN8LNq0+9YWHTgvoK7Bcy3cwS/sgmMNlpQTOoi1AgIesqFTabEADA1rzopTABVhbFOsaP+tdthqG1G8wtcLTq8olwqU4tNkXeWReYWrFnx724A2lt/EIhcWVdJNTKEM9r8p7FO/360pFBGI1lC2KbuiyG6cM5oOM1qUSRE8rOgkE7MizgehWp0ML312J7k01kBxU/2/fCpfCEpURgNO5H8jPfZTwfRMT7vtKQjFfiuN/T6joNsUA3Qe1kSMUu1fthjoOwJeGSrv5F2VlnqtjZKuOmGB238Mlbq8yxa4XkdU4rGJtX33TUfTzYVp4pQnm8wRgMfDA0X3vghy/3Cvh2cSpYXqUptIgpCWxNeLWCeoaQuFKhS3jN8jgv9QIYulHR4QUee028m8QJR0Jmn6f4pGRj9TdOPTxgkLXG4Nyjyuixa4Pgyo0nH539v3HvuB6Wg6Qfsbbw7y6xCU4+Cl8M2UK/G8DvDCZLD/GdN1+A4VpaOte37kPD6HJTSK/IepPKGLsByTAe8J9UUoPBdtSKmcshGtcWa8bvnjyd23blsDvXaBrXkTgWgFprGMhaF+hwhYZJXGpP3bv6e0/9Mu798WaCif8KLTrv1ZLNugeYgA0mKPkqGBjwYRn5kmcCJz567f+rrTFArAb1mXsVqFAwcggSYs1DCAswvrUFqKPcUh+4DfVR/LGypt5jhN+98HcMp/iQ1erojAY/ouWN41NM67NwG4YM0ClJMScKZEk+7z67l5950CmHbc+eT922nirtNG0eUrC7ohhgpL1ElTvl4aqX9xKpqu9RRJhpeeFYTqT+GAwMyT578A1hbssD3UF8/rAC9O1g88BbXR/yyyy3Ii1dq85w4A7ziESq/zorCVdpQ3j/7cQ/7dhGzb+SGgfCKg8PX3X3hMP2r5usSFpKTL2tvfCbaOvl+2QaNIe7u1fzuuvCPoU2ekidhu7UJhRtNZaF6AAo734tVmCCRJJU1S8UkyD69U/ExzHA+INlQiWN9pcyhfu21m5W13qJ8h8OlCc1+EshYuKPPE5YF9NQFB9fAuwZk8o64U4Jwk0OqtJGR7kfZ2zn6MDy8/WWupuaZ46dIyeb+fpvt4tGnPf0/VoZRtmUiquX75S8JIPTuNxZMISKj5emE25jSxeG34snjdsidie7FcemI1dwedZ9W+GZZF5FjcF9KmHzNqoms4fRXhACvy/zpSXc2PUYx2ib8s2rT71hurMIXy+5b4yLmrTKQGrJ+9Be7EWrxsKma3tWG11Uo/ZB67AyLboJW4TSKdWhsuiCLc64CaSoYISGviu9unLaBrOX/Yv3XfvRB+SUUE2uhm8+LQR5E6w8YDLyzKQc7tFQWMYZQ2ZGc4PrZZ1hRT0u0XH/W/OCyp13R1/7ZkNJ2z2LL0vff/BtsPLRe4oQrDGnzy3wPnBGX1u2kijlggT73iaZWxTfHUeHVzaMXpWFs8SncV0AcB9aMF129NtPQ9MXTYTWhcbomTjQD/Oa9FXKTAEIDYDsi7UVZQ7/O+e0tzROBNRtP99J5o2XVT0XQCcHXm8llSwo3edsd96XBFaRPSAG5wrqK0KjzdIKD5Wf1baep/FIZkOxfL3C7KB6F6dmOo8rzDGqXJFGXSOv+BcPOeb91YwCgGwMQUSlKqDAVlntrN/dsERGmQGhc9qnZHc0o1XT5gkKYDf2rKPCVN4ed7B3gXaxidNkWMxtrmYP9pWNv9brLqZC8zt8OB+ACyKZZCRRgJKEENALZvP1wX0i91o7IntOF6qUKtLtLeziNmc2jpY5TBRd3cvy0t/UjT3xBsqv/DlDRdPn68a93yCsj1LhHhIh5vyzxi4HTISIEXzcW+luKAzum3UWM+lTblN0GBSWECOo3FhWU+szlUecXauVjeWOy+Cp2Vi3jFg2NF2tuTLXAp+i9Nl/dv5zSda0vT5dG5T8k7gxJPtHYRR+fJbkuxCDXf0Bis/Ha3o7Tq5BGJKvTK2q5RQD6kCnDSeS1GOIgitkoV4fbt82gXlhd9zuOT3wnr1wvAIu3t/eKjgdeFfXxBN/dvt2g6b+X6aFP9v6ak6XKqUIaWHK+Uf7eLRYjFv6k3d1typsSSAi7odpRWM7AGZhC4D9qG36P19IKlid0cqfigzMfEzcp5a7fD3TRPvHQrJy2NjP3kOTXYIqT+fgvcyjKl8F6Xdq8Ia9F0adPXA9pLpqLpJlOFFnowKKll1sHzSNllk3niidL4P1I95mGtmcL5ZzlytRNr++7z4Id0RKLI6DuhbCxeB3KxrF/xW6s3dnF5Y1HTxE5qhRp8kuBSU1YP6+ZjXnKazjtu5Zbxe6ai6Vr5uwxXHgXNt3RxhcWCidLOITURl9g03TRZXz7fETqL0gKGgb3aNmW30tDS3i6MzkFMqCop7DV5DqvmdSKl6P7tGuy+wYGnKoO3dWsKZb+LKVXakJ9F0bL3TTv0mufvqZdLTMhya4mTZMTj4n1ljgJeshGzEA7wwkbLBqKbYqqOzo1VmOfUYJP1AxcHZfUXybhYsn2/PbcJ0HFTXl3aWv98UcnmvK1dWwOF0yFJUvn3MOKZXXQNnRAgxbG8prSl/rmpPntLuBNvqJxhyB/Mr/B57hcuKUXAAD6Vb8eWG/q27vmmSPfksJzxl18FMX7MkjRMf6wUH+YK6ILzNWTwHvc1vHtCf5hbOi2AYdoJJdvQwJ8HfeoDyXj3wZw0/DejkdHV06nNWqsu0vWVvw0ivDSJYQnRi303ggCgApTiA87j8mhz/aOT5bDd+nfMjAXfq6C49sGxeH3lEh3wr5wVX8Quylq4sMwToob6IGt4Ta6k8od7//bGHZC96/tOpOLmbu3fPiDlsuIJvqfQOD/AWOwFgee74yMkQPeHEIQgkr1j5lI0J6V4bi702zNfxA4gTir/EUV8SlJUYyCw2YS4f2u4dfTDUm2vR57LM5FCDfV/IijrN8RdFO57gYvK1GnDXx9uHX3zQkqzDvfTcC4HEmb2i+WPzvHB/meEofo3b9GKbGw3MaI0PInUOTwj2lL/YRHR95xc3PzfbQxVnheF/LpNxaFLwp/c8UcEsjcRc3rf5l13Y2MxO68jKHV+6OMKc5dAqW54o/WNjP27S/HhoFzMwZIEvQWVYkkRn9m1bnkF2+Z/SnxiCuU8RBq4tlsWuAfQdCUq53HZki27ft3ailVYB3wkvjC31YDqmjdaiKG0Kb/WhrqIeTYVVJqINRFPW6L837WovHmdbmlNoSwZuCDo42PTRKzqKk0HlTbkF9HKgasPtem1dxYgoFv7nlmr7/GOb9MGbLuea5JGNmmIDfv40nho4ArWYHHuzArVGeX/NbjG8MCjteH63AK3mx1MUYYUkSG+567GXHnT9U63I/R+O1RTGtnzxbjprw/KNCLFijwSJm2IDcvqgsbgwDv4EaRybvHF8DM+rf3bHu8zIft89yxwM5ouok7G/c3R1tFtc+1N1ztdBjQAIG9n7w3Nu2wsPw8CmqJ7OyRX5UWRunb8ooG1cw3qVpWdDlVeFZbUS5JG9zjnXL8C58RT4YIexBYpoMlsR93K2q7R1Lk3eRFPlbU7CyqwlLPiwxI/0RgceNFcgXpCfHThMf1Cudp1eQLE53OL1sonwi2j3ytiy7uImiOUbdDZ5ipQBBQUeOU/t7gi9KR9GX1b9/6bTzAYlKhRcG+HIug9IB4mCPj5dF3luXMC6lwQlARpNSirh3dVfASIUaBN/FgUmuFp1XSLEMwEhGvhWIMn9rMWbV/5z80HqDlHBZdhpvX4XFBWryqq9Zi8VwTEeGrlFeWto1/rVuOlxTnvXV/53Ujj+/Cgl3y9aLeaKH3U6bi/ONw6uulwN4y6WUC3PFqsVKom8Z98wIX3rFReocT2N+wKgO/cNYr5obnniEHIPslSa913jeFjk6R4ntoCNYlmmvK1pZE9X+wCOCjboPLc+WYT8awui4+8CUBn5Y4H4/LjTlh6bwO1uedd56vxJOchSgcqnwmWqJcnY24vyXGRQk82rw0gTn5tvLwAI2O7igwoL4iU4wAqbyfI2q5R592rnPd1rYsvdyShnIMXQckE8oV4feWPWYOVbdAzfWy1wBwPVf6vKXcXzJNpOiUYOvHKe/cdCTSd5MPEewYry11l4CtBiS9PxnxqFJcGGseFGiunfRmsVMRxuqSOE3AHorExVOf2unA+evaNiwb+ICzxn72DeA9VdPLCS7bIJwjJNPXD4ebRLS2lXycKrWoVaiMAJEuPSZXeqYgVrkPTwSI0XdyU70Qj9bOwZv5MyucUzDXYPYMDpywN+Dkd8AlJI0sdpcgaqWyVpw3LDNKm/Gu4pf4HraJ8Lp1T57TV3OKny5eP/ouN8RYTUpNwRZelK2bT5WkiLojU5nTDwMdwbma6cmMHfmf7LXDVZUGJK7u1f3vSEwXOiyjl37PoozIyLznWYNN1ldVLA35b6/1gbrFS5PQvZDd5YGO5NXBqbe5Rp+baBpjzebc3hwY2RH3q0rQhKVCcvchXhdmwj8bFcnPS4B/1XbnnDqnCoAY3HYhaOWBy8dJnaZpvOSuuiICqUzVd3HCfLG0de+NiVtNNFoglwwNvV4rXKMCkFh2lZyJwYUjtnNyZpOpZfZftvnO+lkipedrdYaUKU9o6uilp+CuDPgZFO4mtu46EScbF6oDPCvvku831y1/CGqxqLbuZTnx0LgI4dd2k5I1dU9Mp0MayNwrN+sVM07Xy5XvfduxSd/GyvwoidZ130GlGa3YG5oDaebnfOvfivst239kymsRi46HRztdjG3S0ZfSCZJ98IFxSvD1+gPajKU4BJ0RGvpRuqGz9frYX0UsV5iEFY+58lK6ovDMoqyckXfaEy3cbKufkvaztvnOqodeFTsnle0tsMtj/tJXHJP+mQrw5aYgT6azOaIHZi+yKU7y4tHXvzvl+YnHe5Zr72YYPhkv41nRcUgECdvaYFwVI0EflEvmuc3h7tKX+gwNopszXQhoblj08gNwGoM9n/uTd86YzoHPyqyCIVgH3jy8mmi4vrnX+9FSpG1inyY1KMUyS4n2DA1KvgNqK7JZYXhRePvq9w8HDq3nWdkvLdTLaWv9z25C/DMoMmO2Rlg60EgShknGxWvPpSuM7yYaBi29bg7Cl0cY90Nn+bX+1ibi0i/u399N0ASke61m7f+9iounydReSN7+e4nzlm0GktjiHME7EzwjMIbUVuV9SvOBwgRmHy8VSBMTaPB1YX9lsSlyfNsV5gVIdmqmIwClCmzLhE/8D77ku2Fz/OgCk65e91IT4Ypp0bwrlAJoulu9GW+q/1/osi6HowzZ4ErJr3fJKv/FDIM43hkGc8fIdd01FYMOIxlm5s9FQL+m/cvdth7NDysP6yMvTj2S4cn4Q8EqbCpyH71Rkn/OiLgxp8l0gnxCNa+DwySDAaUnSZZoOcDRQ3vmzws1j3zlc42MdAfl0SCu/t8PL/ghKqjrko9OGQAQzajJJxjMbm8qtdhQvK7+vfvvhbvdzoRD48eDA60zAjyuyFKczG1IVgQfBMCLTOEuYRbq/Di4bepVPhVvrr1+oNF0rYGBNFpEBIB0eeBHJYR3wLDggScWC0B1H5VYAyWjUr+3dJ+csu3p010K4sQ+7vVSL0otGRj/lrHu+F7krKlF3yoC0WuYEmDTFtYrHLoMko+kS2ec81gsWHk3XWrIzoYwjJB2uPN9uqHzVGPUVbXhW0hSXpFmuPIMUI1vIWqaxTfnIzTfX/3ChgBkLyQm+FanH15UeHgTRJ03Es5LxrAkyE5NCQdeLwAk1nR2XS4Ot9UsWippuwvWptbQSwI2/D3PWsyovI+XtWqnngkASZ5usZjo3KQIbGhoH8d7hPeGW+jX5jkcuFLqSC9GvQc5F4I+rXKUCvsOlAufQbSHRjGk67+Qukwar0PfgPmzMtL6HE8Q3nQ4+Z9JNte/C8sOCKHwtgT82hk8AgDiz4vUzvYYTKUaZxqXyq9TiT8pb69+QbdBYm2mjsXBcEhYe0a9q8AIgHlz2Rzrwf6mNWpY0Z5bvdZXZKFMnTfemaMvY37bMaeaZNyYAhVVZOjHxZ+8+qWzL9dWger1Azg4itQwOyCk4mU0zaTKL5GL5chybc5dc8eDdC1XrzQVL+ucMSP3C/t9ZWuKHVKhW24bAy/xH64mh16bcEkb1Z9wEYHUbDcmsP78AWAuF08GDAQwAcsXxS+xo4/fg+TIB/jAw/G1owCeC1MHlAiI1m3ohFxgZ5yT2govDTfUr5tr56IgE9MF5tQB0GwYGQVa1ZhTH4jjD3HoWG6vYTNwzloyM/Uer+LppI/RqTEyRy0SB2NobzmnUVhvzP90JYg2AHRM/7af0jHb9pzpRv+cFLyDlmcaoh0MDsIIkhQcg4OwncA7k9uW7zsl54ZbRW1qamYXc3udi0Bq0ctV4XeUMHeIaHfDZkkWijlu0M7TzoheJFdVbNNX3UAnu5IX37pvTxtPG8ompjU5R8E8U8CkCPAWC3wlKzJ5OqSDJrNd8Xjirbty4ACQsUTsrDUC2aDU60mKiFsM4GReb4BwAkuFlb1dKqjrgsWlz5o2BTi+UiYgkFlGUuyG8w0F+rslfELhDRO724P3eY0+Jdt9uHzaXJ0sSPOYui7shuAdEBIXweDMajJcCbfqUT/u9NyuVlmMVcLKmPNKBp1DwKA95RGi4BCb/imy2PN5LlupIl0Dc8hoE4MKABhpwqXyl4TjYv3XPj+bC8rYH6APdjoSA7LtoxUlh5C6G4E9NQJVkzkcylxtWBXAK0EYD0NyvqpZ8Q7vNnhqgNAg2IJKCSAF6ESEAQ9CAiACUAZQDM+m98i1LcIB3AusnIjAAKLB74qrJeXKgYRgRPpGfipeq2Tz6qVYQwRzWCkc9oA8ZrQf7n6YCdYlW/MMW1zqXwBZAKBAhZPIgEgkKoBUzoxnFQ1xhmYiI8Pmr9Zjf/6eZ/Lvb4D0UkI2CURHhEnkAlKt1M7iWVzw4thhy5SMK0BN55vaMCcmESP0vplKD2vDZmMS9dqNI6hgs+8ErU15zdm/vYYc5sg80DEPCJVIn5KNNb65ZsmXXrxc6g3FEA/pgy4RWNEk3LHsZgXdpjedAATYW+KyNro+YtWgzSJUgQGigERAulQcpcn2S8v3ly+q3t4C80JokRyWgDyWNzIQ4lecqyjs8eLaJGCARJBYu/8SKOLLB3YrGJEwQZjm6TfwvSfXx2KnrJ0fkyQImLH4/9SPsizwI2PHQ8scZ4/7YC19rQp4ED9hU4D0ssoh9xIC7xVYAUKGBQkDYREDgmwA/rnXwedbu3zsB5B37JaU4chYEHKER6iANsFQry5zzZ3tRbyTw+6bEEtwkcCMH9yJKS/LiTlpcdAvE2U3rbwfUF4zxf8/a6C2TC2pszFR4ODI3Xhzh+WOWY6vJTYHmhv5TDdVLRfBKEZwZRAwhebPC5VRZ5i2xoAB+EICpCG2CnM9xgLXya6X4Ne/cZ02w9EbW7hmfXEAfCTnyUQ/og1mRgx+zsqH/VCd8PsAXieDpJuBxMPmD2woSN/EYRw7yOaXUDkof9r8IakJrzYllfGksTlF2EOoGL/5f6sZ8Z2Vtvylia2XekZZW9AA9RdQ+uGkgWyvL7bg8RQnPciLPpPDxRuO4iZl0D8AJnAecP5A/JgBpAX766yuT/lQeQu9lN4s2CmCr4aKyWypNJQbwcwK3eOLmEO7fsGnv/xzwGbZBYzuA7Ud+NO4BejpwHyKSSbWyDKmc5sgnCvFEAVfR+0cJeGJgGMJM6hS2AD8RU+WgNaoPdc7JWyj7X3ky4VKBF9lD8i6K/MSBt4WK/wktt2Fj/ZcH579ShcFOyNEK4h6g20yj43RwGtVbCbZyYgqeLN49nOTJJB8mIidAsALAMoBLBFIiEUBoct2FB+BFxJJsAtIQ4RiJXRB5kOSvCfm1QO7won8VhvZu1vY+MNUgRK7O80eCZW8P0IcH4Ciaj4qA+H8I71txbHAcnNoDp6SpZLlXHrZsMXBXWlS5lrM1nJCn9gDcA/ScTI7sBCcBHTMB3CFumP3vk0lmp2qf904P0PO/ofYhZSAPcpHqnd7pnd7pnd7pnd7pncV4/j+/wMLxBzqh6wAAAABJRU5ErkJggg==" alt="TA" style="display:block;width:120px;height:120px;margin:0 auto 12px">
  <div style="font-size:26px;font-weight:700;margin-bottom:2px">MKT-<span style="color:var(--acc)">TALLC</span></div>
  <div class="muted" style="margin-bottom:18px">Đăng nhập bằng tài khoản nội bộ do chủ cửa hàng cấp</div>
  <label>Email</label><input id="au_email" type="email" autocomplete="username" placeholder="ten@congty.vn">
  <label>Mật khẩu</label><input id="au_pw" type="password" autocomplete="current-password" placeholder="••••••">
  <label class="chk" style="margin-top:10px"><input type="checkbox" id="au_rem" checked> Ghi nhớ đăng nhập trên máy này (30 ngày)</label>
  <button id="au_go" style="margin-top:14px;padding:11px">Đăng nhập</button>
  <div id="au_err" class="LỖI" style="margin-top:10px;min-height:18px"></div>
  <div class="muted" style="font-size:12px;margin-top:6px">Quên mật khẩu? Liên hệ chủ cửa hàng để đặt lại.</div>
 </div></div>
<div id="pwbox" class="hide" style="position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:960;display:flex;align-items:center;justify-content:center">
 <div class="card" style="width:380px"><h2>Đổi mật khẩu</h2><label>Mật khẩu hiện tại</label><input id="pw_old" type="password">
  <label>Mật khẩu mới (≥ 6 ký tự)</label><input id="pw_new" type="password"><label>Nhập lại mật khẩu mới</label><input id="pw_new2" type="password">
  <div class="frow"><button id="pw_go" style="width:auto">Lưu</button><button class="ghost" style="width:auto" onclick="$('pwbox').classList.add('hide')">Huỷ</button></div><div id="pw_err" class="LỖI"></div></div></div>
<div id="v_ai" class="hide"><div class="aiwrap">
 <div class="card aiside"><button id="ai_new" style="margin:0 0 10px">＋ Cuộc trò chuyện mới</button><div id="ai_threads"></div>
  <details style="margin-top:12px"><summary class="muted" style="cursor:pointer">🏪 Thông tin shop cho AI</summary>
   <textarea id="ai_shop" rows="7" placeholder="Sản phẩm chính, giá, chính sách đổi trả, phí ship, giờ làm việc, số điện thoại… AI dùng để viết content và trả lời khách (không bịa ngoài thông tin này)." style="margin-top:6px"></textarea>
   <button class="ghost sm" id="ai_shopsave" style="width:auto;margin:6px 0 0">Lưu</button></details></div>
 <div class="card aimain"><div class="frow" style="margin-top:0"><h2 style="margin:0">🤖 Trợ lý AI</h2><span class="badge" id="ai_by"></span>
   <span class="muted" style="font-size:12.5px;margin-left:auto">Việc làm thay (xếp lịch, thử lại bài lỗi) chỉ chạy khi anh bấm <b>Xác nhận</b>.</span></div>
  <div id="ai_msgs" class="aimsgs"></div>
  <div class="chips" id="ai_quick" style="margin:8px 0">
   <b data-q="Hôm qua Page nào đăng lỗi? Lỗi gì?">📉 Hôm qua Page nào lỗi?</b>
   <b data-q="Tổng quan đăng bài hôm nay">📊 Tổng quan hôm nay</b>
   <b data-q="Lên lịch 1 video mỗi Page cho nhóm chạy ads vào 19:00 ngày mai">🗓 Lên lịch cho nhóm chạy ads</b>
   <b data-q="Viết 3 caption bán túi xách đeo chéo nữ, giọng trẻ trung, có hook và kêu gọi nhắn tin">✍️ Viết caption</b>
   <b data-q="Viết kịch bản video Reels 30 giây quảng cáo ví nữ mini: chia cảnh, lời thoại, chữ trên video">🎬 Kịch bản Reels</b>
   <b data-q="Tin nhắn khách nào chưa được trả lời trên Page ">💬 Tin nhắn chưa trả lời</b></div>
  <div class="aiin"><textarea id="ai_text" rows="2" placeholder="Hỏi bất cứ điều gì… (Enter để gửi, Shift+Enter xuống dòng)"></textarea><button id="ai_send" style="width:auto;margin:0;padding:0 22px">Gửi</button></div></div>
</div></div>
<div id="v_inbox" class="hide">
 <div class="card"><div class="frow" style="margin-top:0"><h2 style="margin:0">💬 Tin nhắn khách</h2>
   <select id="ib_page" class="sm" style="width:auto;min-width:240px"></select><button class="ghost sm" id="ib_refresh" style="width:auto;margin:0;padding:6px 12px">⟳ Làm mới</button>
   <span id="ib_status" class="muted" style="font-size:12.5px"></span></div>
  <div class="frow"><label class="chk" style="margin:0"><input type="checkbox" id="ib_auto"> <b>Tự trả lời bằng AI</b> cho Page này</label>
   <span class="muted" style="font-size:12.5px">– app kiểm tra mỗi 3 phút khi đang mở; mỗi khách tối đa 3 tin tự động/ngày; chỉ trả lời tin trong 24 giờ. Nên điền <b>Thông tin shop</b> trước khi bật.</span></div>
  <details><summary class="muted" style="cursor:pointer">🏪 Thông tin shop cho Page này (AI dùng khi trả lời khách)</summary>
   <textarea id="ib_kb" rows="5" placeholder="Giá các mẫu, màu có sẵn, phí ship, đổi trả, cách đặt hàng… Để trống = dùng Thông tin shop chung ở Trợ lý AI." style="margin-top:6px"></textarea>
   <button class="ghost sm" id="ib_kbsave" style="width:auto;margin:6px 0 0">Lưu</button></details></div>
 <div class="ibwrap"><div class="card ibside"><div id="ib_convs" class="muted">Chọn Page để xem tin nhắn.</div></div>
  <div class="card ibmain"><div id="ib_head" class="muted">Chọn một cuộc trò chuyện.</div><div id="ib_msgs" class="aimsgs" style="height:360px"></div>
   <textarea id="ib_text" rows="3" placeholder="Nội dung trả lời…"></textarea>
   <div class="frow"><button class="ghost" id="ib_draft" style="width:auto;margin:0;padding:8px 16px">✨ AI soạn trả lời</button>
    <button id="ib_send" style="width:auto;margin:0 0 0 auto;padding:8px 22px">Gửi</button></div>
   <div class="muted" style="font-size:12px">Gửi qua Messenger của Page bằng tài khoản Facebook trong app. Facebook chỉ cho trả lời trong 24 giờ kể từ tin cuối của khách.</div></div></div>
</div>
<div id="v_khach" class="hide">
 <div class="card" id="kh_setup"><h2>Bán app cho khách</h2>
  <p class="muted">Khách cài <b>bản riêng cho khách</b>, gửi mã máy cho bạn. Bạn tạo mã kích hoạt theo số ngày khách mua rồi gửi lại. Hết hạn app của khách tự khoá.</p>
  <p class="muted">Làm một lần: tạo <b>khoá ký</b> trên máy này. Khoá ký là thứ duy nhất tạo được mã, chỉ nằm trên máy này.</p>
  <div class="frow"><button id="kh_mk" style="width:auto;padding:10px 20px">Tạo khoá ký</button><button id="kh_rs" class="ghost" style="width:auto;padding:10px 20px">Khôi phục từ bản sao lưu</button></div></div>
 <div class="card hide" id="kh_rbox" style="margin-top:14px"><h2>Khôi phục khoá ký</h2><label>File sao lưu</label><input type="file" id="kh_rf" accept=".pem"><label>Mật khẩu sao lưu</label><input type="password" id="kh_rp" autocomplete="off" style="max-width:300px"><button id="kh_rgo" style="width:auto;margin-top:10px;padding:9px 20px">Khôi phục</button></div>
 <div id="kh_main" class="hide">
  <div class="note" id="kh_pubbox" style="margin-bottom:14px"><b>Còn 1 bước để có bản cài cho khách:</b> gửi <b>khoá kiểm tra</b> dưới đây cho người làm app để gắn vào bản khách. Khoá này không bí mật.
   <div style="display:flex;gap:8px;margin-top:8px;align-items:center"><code id="kh_pub" style="word-break:break-all"></code><button class="ghost sm" id="kh_pubc" style="width:auto;margin:0">Chép</button></div></div>
  <div class="card"><h2>Tạo mã cho khách</h2>
   <div class="two"><div><label>Tên khách</label><input id="kh_n" maxlength="60" placeholder="vd: Shop Lan Hà Nội"></div><div><label>Mã máy khách gửi</label><input id="kh_m" maxlength="20" placeholder="ABCD-EFGH-JK"></div></div>
   <div class="two"><div><label>Thời hạn</label><select id="kh_d"><option value="3">3 ngày (dùng thử)</option><option value="7">7 ngày</option><option value="30" selected>30 ngày</option><option value="90">90 ngày</option><option value="180">180 ngày</option><option value="365">365 ngày</option></select></div><div><label>Ghi chú (chỉ bạn thấy)</label><input id="kh_o" maxlength="200" placeholder="vd: đã chuyển khoản 22/12"></div></div>
   <button id="kh_go" style="width:auto;margin-top:12px;padding:10px 22px">Tạo mã</button>
   <div class="muted" style="font-size:12.5px;margin-top:8px">Khách còn hạn thì số ngày mới được cộng tiếp vào hạn cũ. Mã đã gửi không thu hồi được, nên bán theo từng tháng.</div>
   <div id="kh_out" class="note hide" style="margin-top:12px"></div></div>
  <div class="card" style="margin-top:14px"><div class="frow" style="margin-top:0"><h2 style="margin:0">Mã đã phát</h2><span class="muted" id="kh_cnt"></span></div><div id="kh_list" style="margin-top:8px"></div></div>
  <div class="card" style="margin-top:14px"><h2>Sao lưu khoá ký</h2><p class="muted">Hỏng máy mà không có bản sao lưu thì <b>không gia hạn được cho khách cũ</b>. Tải file về, cất ở USB hoặc Drive riêng, nhớ kỹ mật khẩu. Đừng gửi file này cho ai. <span id="kh_bk"></span></p>
   <div class="frow"><input type="password" id="kh_bp" autocomplete="new-password" placeholder="Đặt mật khẩu (≥ 8 ký tự)" style="width:240px;margin:0"><input type="password" id="kh_bp2" autocomplete="new-password" placeholder="Nhập lại mật khẩu" style="width:240px;margin:0"><button id="kh_bgo" class="ghost" style="width:auto;margin:0;padding:9px 18px">Tải bản sao lưu</button></div></div>
 </div></div>
<div id="v_users" class="hide">
 <div class="card" id="us_setup">
  <h2>Bật đăng nhập bằng tài khoản nội bộ</h2>
  <div class="muted">Tạo <b>tài khoản chủ</b> (email + mật khẩu của anh). Sau đó app trên mọi máy dùng chung Google Sheet này đều bắt đăng nhập; anh tạo tài khoản cho từng nhân viên và tick mục họ được dùng. Danh sách tài khoản lưu ở tab ẩn <b>_TAI_KHOAN</b> trong Google Sheet của anh (mật khẩu chỉ lưu dạng mã băm).</div>
  <div id="us_nosheet" class="note hide">Máy này chưa nối Google Sheet – vào <b>Cài đặt → Google Sheets</b> nối trước, rồi quay lại đây.</div>
  <div class="two" style="margin-top:10px"><div><label>Email chủ</label><input id="us_oe" type="email"></div><div><label>Tên hiển thị</label><input id="us_on"></div></div>
  <div class="two"><div><label>Mật khẩu (≥ 6 ký tự)</label><input id="us_op" type="password"></div><div><label>Nhập lại mật khẩu</label><input id="us_op2" type="password"></div></div>
  <button id="us_ogo" style="width:auto;margin-top:12px;padding:10px 22px">Tạo tài khoản chủ & bật đăng nhập</button>
 </div>
 <div class="card hide" id="us_main">
  <div class="frow" style="margin-top:0"><h2 style="margin:0">Tài khoản nhân viên</h2><span class="muted" id="us_src"></span>
   <button id="us_add" style="width:auto;margin:0 0 0 auto;padding:8px 16px">+ Thêm nhân viên</button></div>
  <div class="muted" style="font-size:12.5px">Mỗi nhân viên cài app trên máy riêng → vào <b>Cài đặt → Nhập cấu hình</b> (file cấu hình anh xuất ra, có sẵn Google Sheet) → đăng nhập bằng email/mật khẩu anh cấp. Trên máy đó, nhân viên tự đăng nhập Facebook, TikTok/Douyin, 1688 của riêng họ. Khoá / đổi quyền có hiệu lực trong ~2 phút.</div>
  <div id="us_form" class="slotbox hide"></div>
  <div id="us_list" style="margin-top:10px"></div>
 </div>
</div>
<div id="bpanel" class="hide"></div><div id="bpill" class="hide"></div><div id="swarn" class="hide"></div>
<div id="v_ag" class="hide">
 <div class="note" style="margin:0 0 14px" id="agnote"></div>
 <div class="ag" id="aglist"></div>
</div>
<div id="v_set" class="hide"><div class="card" style="margin-bottom:14px;display:flex;align-items:center;gap:12px"><div style="flex:1"><b>📨 Thông báo Telegram</b> <span class="muted" style="font-size:13px">– nhận báo bài đăng lỗi + nút 🔁 Đăng lại trên điện thoại</span></div><button style="width:auto;margin:0" onclick="nav('tg')">Kết nối Telegram</button></div><div class="grid">
<section class="card">
  <h2>Khóa truy cập</h2>
  <label>Apify API token <span class="muted" id="s_apify"></span></label><input id="apify" type="password" placeholder="apify_api_…" autocomplete="off">
  <label>SerpApi API key – tìm quảng cáo Facebook, <b>có gói miễn phí</b> <span class="muted" id="s_serpapi"></span></label><input id="serpapi" type="password" placeholder="Đăng ký tại serpapi.com → Api Key" autocomplete="off">
  <label>Google Gemini API key – AI nhận diện sản phẩm, <b>miễn phí</b> <span class="muted" id="s_gem"></span></label><input id="gem" type="password" placeholder="AIza…" autocomplete="off">
  <label>Vercel AI Gateway – <b>chỉnh ảnh + kiểm tra ảnh</b> (ưu tiên dùng nếu có) <span class="muted" id="s_vercel"></span></label><input id="vercel" type="password" placeholder="Khóa vck_… từ vercel.com → AI Gateway → API Keys" autocomplete="off">
  <div class="frow" style="margin-top:6px"><div style="flex:1"><label style="margin-top:0">Mô hình chỉnh ảnh (Vercel)</label><select id="vercel_img">
   <option value="meta/muse-image-1.0">AI Muse – Muse Image (rẻ nhất, 0,01 USD/ảnh)</option>
   <option value="google/gemini-3.1-flash-image">Google Nano Banana 2 – Gemini 3.1 Flash Image</option>
   <option value="openai/gpt-image-2">OpenAI GPT Image 2</option></select></div>
   <div style="flex:1"><label style="margin-top:0">AI kiểm tra ảnh (Vercel)</label><select id="vercel_check">
   <option value="anthropic/claude-haiku-5.5">Claude Haiku 5.5 (rẻ, nhanh)</option>
   <option value="anthropic/claude-sonnet-5.5">Claude Sonnet 5.5 (soi kỹ hơn)</option>
   <option value="google/gemini-3-flash">Gemini 3 Flash</option></select></div></div>
  <label>AI Muse (Meta Model API) – <b>chỉnh ảnh sản phẩm</b> (dùng khi không có khóa Vercel) <span class="muted" id="s_muse"></span></label><input id="muse" type="password" placeholder="Khóa từ dev.meta.ai" autocomplete="off">
  <label>OpenAI (ChatGPT) API key – bộ não của 2 agent, trả phí theo lượt dùng <span class="muted" id="s_oai"></span></label><input id="oai" type="password" placeholder="sk-…" autocomplete="off">
  <label>AI viết mô tả bài đăng &amp; Trợ lý AI</label><select id="capai"><option value="auto">Tự động – ChatGPT; ChatGPT hết tiền/khóa lỗi thì tự chuyển Gemini</option><option value="gemini">Luôn dùng Gemini (miễn phí, nhanh)</option><option value="openai">Luôn dùng ChatGPT</option></select>
  <label>Mẫu ChatGPT cho agent <span class="muted">(bỏ trống = gpt-5.4-mini, rẻ và đủ dùng)</span></label><input id="oaim" placeholder="gpt-5.4-mini">
  <label>Anthropic (Claude) API key – AI trả lời khách trong Chat Pancake, trả phí theo lượt dùng <span class="muted" id="s_ai"></span></label><input id="ai" type="password" placeholder="sk-ant-…" autocomplete="off">
  <label>AI dùng để nhận diện</label><select id="aiprov"><option value="auto">Tự động (có Claude thì dùng Claude, không thì Gemini)</option><option value="gemini">Luôn dùng Gemini (miễn phí)</option><option value="claude">Luôn dùng Claude</option></select>
  <label>Link hoặc ID Google Sheets</label><input id="sheet" placeholder="https://docs.google.com/spreadsheets/d/…">
  <label>File service account Google (.json)</label><input id="sa" type="file" accept=".json,application/json">
  <div class="muted" id="s_sa"></div>
  <label>Mặc định xuất ra</label><select id="s_sink"><option value="google">Google Sheets</option><option value="xlsx">File Excel</option></select>
  <button id="save">Lưu cài đặt</button><div class="muted" id="saved"></div>
</section>
<section class="card" id="appcard">
  <h2>Ứng dụng</h2>
  <label class="chk"><input type="checkbox" id="ds_tray"> Đóng cửa sổ thì chạy nền ở khay hệ thống (lịch đăng và agent vẫn chạy)</label>
  <label class="chk"><input type="checkbox" id="ds_auto"> Khởi động cùng Windows (chạy ẩn ở khay khi bật máy)</label>
  <div class="muted" id="ds_note" style="margin-top:6px"></div>
</section>
<section class="card">
  <h2>Hướng dẫn nhanh</h2>
  <ol class="steps">
    <li><b>Apify</b>: đăng ký apify.com → Settings → API &amp; Integrations → copy Personal API token.</li>
    <li><b>Vercel AI Gateway (chỉnh ảnh + Claude kiểm tra)</b>: vercel.com → Sign Up (đăng nhập Google/GitHub) → menu <b>AI Gateway</b> → <b>API Keys</b> → <b>Create Key</b> → copy khóa dán vào ô Vercel. Chỉnh ảnh cần nạp <b>AI Gateway Credit</b> (5 USD miễn phí của Vercel không dùng được cho mô hình chỉnh ảnh).</li>
    <li><b>AI Muse (chỉnh ảnh)</b>: dev.meta.ai → đăng nhập tài khoản Meta → API keys → tạo khóa → copy (khoảng 0,01 USD/ảnh). Dán vào ô AI Muse.</li>
    <li><b>Gemini (miễn phí)</b>: aistudio.google.com/apikey → đăng nhập Google → Create API key → copy. Dùng để tách đúng từng mẫu sản phẩm từ video.</li>
    <li><b>Claude (tùy chọn, trả phí)</b>: console.anthropic.com → Billing nạp credit → API Keys → Create key.</li>
    <li><b>Google Sheets</b>: Google Cloud → bật Google Sheets API → tạo Service account → Keys → JSON. Chọn file JSON ở đây, rồi chia sẻ file Sheets cho email service account (quyền Người chỉnh sửa).</li>
  </ol>
  <div class="note">Khóa được lưu trên máy này tại <span id="ddir"></span> (file .env, mã hoá bằng tài khoản Windows – copy sang máy khác cũng không đọc được), không gửi đi đâu ngoài nhà cung cấp tương ứng.</div>
  <h2 style="margin-top:18px">Dùng chung cho nhân viên</h2>
  <p class="muted">Người quản lý bấm <b>Xuất cấu hình</b> → gửi file cho nhân viên qua kênh riêng tư. Nhân viên mở MKT-TALLC → Cài đặt → <b>Nhập cấu hình</b> → nhập tên của mình là dùng được, kết quả đổ chung về một Google Sheets.</p>
  <div class="note" style="background:#fef0c7">File cấu hình chứa các khóa dùng chung (Apify, AI, mã bot Telegram, khoá Google cho nhân viên). Chỉ gửi cho người tin cậy, không đăng lên nhóm chat công khai. Nhân viên nhập xong dùng chung bot Telegram của anh – mỗi người chỉ cần bấm link liên kết Telegram của mình.</div>
  <div id="teamkey" style="margin-top:12px;padding:12px;border:1px solid var(--line);border-radius:10px">
   <b>🔐 Khoá Google cho nhân viên</b>
   <div class="muted" style="margin:4px 0 8px">File cấu hình <b>không</b> kèm khoá Google chính của máy này. Nhân viên dùng một khoá riêng (service account thứ 2): ghi được kết quả vào Sheet nhưng <b>chỉ đọc</b> danh sách tài khoản – app tự khoá tab tài khoản để chỉ máy quản lý sửa được.</div>
   <ol class="steps" style="margin:0 0 8px">
    <li>Google Cloud → IAM &amp; Admin → <b>Service Accounts</b> → <b>Create service account</b> (đặt tên vd "nhan-vien") → Done.</li>
    <li>Bấm vào service account mới → <b>Keys</b> → Add key → Create new key → <b>JSON</b> → tải file về.</li>
    <li>Mở file Google Sheets → <b>Chia sẻ</b> cho email của service account mới, quyền <b>Người chỉnh sửa</b>.</li>
    <li>Chọn file JSON đó ở ô dưới → app tự khoá tab tài khoản và kiểm tra.</li>
   </ol>
   <input id="tk_file" type="file" accept=".json,application/json">
   <div class="muted" id="tk_st" style="margin-top:6px"></div>
   <div class="row"><button class="ghost" id="tk_chk" style="width:auto;padding:8px 14px">Kiểm tra</button>
   <button class="ghost" id="tk_prot" style="width:auto;padding:8px 14px">Khoá tab tài khoản</button></div>
  </div>
  <div id="exopts" class="muted hide" style="margin-top:12px"></div>
  <div class="row"><button class="ghost" id="expc" style="width:auto;padding:8px 14px">Xuất cấu hình</button>
  <label class="ghost" style="margin:16px 0 0;padding:8px 14px;border:1px solid var(--line);border-radius:8px;cursor:pointer;font-weight:500">Nhập cấu hình<input type="file" id="impc" accept=".json" style="display:none"></label>
  <button class="ghost" id="chname" style="width:auto;padding:8px 14px">Đổi tên người dùng</button>
  <button class="ghost" id="rotbtn" style="width:auto;padding:8px 14px">🔄 Đổi khoá</button></div>
  <div class="muted" id="impmsg"></div>
  <div id="rotbox" class="hide" style="margin-top:12px;padding:12px;border:1px solid var(--line);border-radius:10px">
   <b>🔄 Đổi khoá (khi nhân viên nghỉ hoặc lộ file cấu hình)</b>
   <div class="muted" style="margin:4px 0 8px">Nhân viên đã nghỉ vẫn giữ các khoá trong file cấu hình họ nhận. Với mỗi khoá đã giao: huỷ khoá cũ ở trang của nhà cung cấp, tạo khoá mới rồi dán vào đây. Xong thì <b>xuất file cấu hình mới</b> gửi lại cho nhân viên còn làm.</div>
   <div id="rotlist"></div>
  </div>
  <h2 style="margin-top:18px">Lịch sử sản phẩm đã tìm</h2>
  <div class="muted" id="hist"></div>
  <div class="row"><button class="ghost" id="openf" style="width:auto;padding:8px 14px">Mở thư mục dữ liệu</button>
  <button class="ghost" id="clearh" style="width:auto;padding:8px 14px">Xóa lịch sử (tìm lại từ đầu)</button></div>
</section></div></div>
</main>
<script>
const $=id=>document.getElementById(id);
const AUTH={st:null};
(()=>{const _f=window.fetch.bind(window);window.fetch=async(...a)=>{const r=await _f(...a);
  if(r.status===401){try{const j=await r.clone().json();if(j.auth==="login"&&AUTH.st){AUTH.st.need_login=true;AUTH.st.user=null;authApply()}}catch(e){}}return r}})();
const NAVPERM={acc:"fb",pmgr:"fb",groups:"fb",staff:"staff",post:"post",prog:"post",review:"post",ads:"ads",vid:"vid",adlib:"vid",run:"run",s1688:"s1688",imged:"imged",dltt:"dl",dldy:"dl",set:"set",ag:"set",users:"users",khach:"users",tg:"post",ai:"ai",inbox:"inbox",pancake:"inbox",pkchat:"inbox",shopee:"shopee"};
function authCan(key){const st=AUTH.st;if(!st||!st.enabled)return key!=="users"||true;if(!st.user)return false;return (st.user.perms||[]).includes(NAVPERM[key]||"")}
function authFirst(){return [...document.querySelectorAll("[data-nav]")].map(a=>a.dataset.nav).find(k=>authCan(k))}
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const vnd=x=>x==null?"—":Math.round(x).toLocaleString("vi-VN")+" ₫";
const cls={"Ưu tiên test":"s-uu","Test nhỏ":"s-nho","Cần xác minh":"s-xm","Tạm bỏ":"s-bo"};
const post=(u,b)=>fetch(u,{method:"POST",headers:{"Content-Type":"application/json","X-Scout":"1"},body:JSON.stringify(b||{})});
let timer=null,S={};
const iso=d=>new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,10);
function rateNote(d){const r=(d.settings||{}).fb_rate_until||{},t=Date.now()/1000;
  const on=Object.entries(r).filter(([a,u])=>u>t);if(!on.length)return "";
  const nWait=d.queue.filter(x=>x.status.startsWith("Đã duyệt")).length;
  return on.map(([a,u])=>{const acc=(d.accounts||[]).find(x=>x.id===a)||{};const hm=new Date(u*1000).toLocaleTimeString("vi-VN",{hour:"2-digit",minute:"2-digit"});
    return `<div style="color:#f5c26b">⏸ Facebook đang tạm chặn tài khoản <b>${esc(acc.name||a)}</b> vì tải lên quá nhanh – app <b>tạm nghỉ tới ${hm}</b> rồi tự làm tiếp ${nWait} bài đang chờ. Bài nào tới giờ mà chưa hẹn được thì app tự đăng đúng giờ.</div>`}).join("")}
function setRange(n){const t=new Date();$("dto").value=iso(t);$("dfrom").value=iso(new Date(t.getTime()-(n-1)*864e5));return false}
document.addEventListener("click",e=>{const m={d7:7,d30:30,d90:90}[e.target.id];if(m){e.preventDefault();setRange(m)}});
const NAV={
 acc:{t:"Acc FB",v:"fb",subs:[["Tài khoản",["fb_acc"]]]},
 pmgr:{t:"Quản lý Page",v:"fb",subs:[["Danh sách trang",["fb_mgr"]],["Thư mục & lịch",["fb_pages"]],["Nhóm trang",["fb_groups"]]]},
 staff:{t:"Nhân sự",v:"fb",subs:[["Phân việc theo Page",["fb_staff"],"assign"],["Nhân sự",["fb_staff"],"people"],["KPI",["fb_staff"],"kpi"]]},
 post:{t:"Post bài",v:"fb",subs:[["Tạo bài đăng",["fb_post"]],["Lịch theo ngày",["fb_plan"]],["Lịch đăng",["fb_sched"]],["Giới hạn đăng bài",["fb_limits"]]]},
 prog:{t:"Tiến trình",v:"fb",subs:[["Đợt đăng",["fb_prog"]],["Lịch theo ngày",["fb_cal"]],["Hoạt động",["fb_log"]]]},
 review:{t:"Duyệt nội dung",v:"fb",subs:[["Hàng chờ duyệt",["fb_queue"]]]},
 groups:{t:"Nhóm trang",v:"fb",subs:[["Nhóm trang",["fb_groups"]]]},
 ads:{t:"Trình quản lý quảng cáo",v:"ads",subs:[["Chiến dịch",["ad_list"],"campaigns"],["Nhóm quảng cáo",["ad_list"],"adsets"],["Quảng cáo",["ad_list"],"ads"],["Tạo QC từ video",["ad_new"]],["Cảnh báo",["ad_alert"]]]},
 dltt:{t:"Tải video TikTok",v:"dl",site:"tiktok"},dldy:{t:"Tải video Douyin",v:"dl",site:"douyin"},
 vid:{t:"Tìm video",v:"vid"},adlib:{t:"Tìm quảng cáo Facebook theo từ khóa",v:"adlib"},pkchat:{t:"Chat Pancake – tin nhắn mọi Page",v:"pkchat"},pancake:{t:"Khách Pancake – lọc hội thoại theo thẻ",v:"pancake"},run:{t:"Tìm sản phẩm",v:"run"},ag:{t:"Agent",v:"ag"},set:{t:"Cài đặt",v:"set"},
 s1688:{t:"Tìm sản phẩm 1688 bằng hình ảnh",v:"s1688"},users:{t:"Tài khoản nhân viên",v:"users"},khach:{t:"Bán app cho khách",v:"khach"},imged:{t:"Chỉnh ảnh bằng AI Muse",v:"imged"},
 shopee:{t:"Shopee",v:"shopee",subs:[["Soát giá",["sp_price"],"price"],["Đăng sản phẩm",["sp_list"],"list"],["Khuyến mãi",["sp_promo"],"promo"],["Đơn hoàn & đền bù",["sp_returns"],"returns"],["Quảng cáo",["sp_ads"],"ads"],["Lịch video",["sp_video"],"video"],["Trả lời khách",["sp_chat"],"chat"]]},
 ai:{t:"Trợ lý AI",v:"ai"},inbox:{t:"Tin nhắn khách trên Page",v:"inbox"}};
const vis=id=>!$(id).classList.contains("hide")&&!$("v_fb").classList.contains("hide");
let CUR="vid",CURSUB=0;
function nav(key,sub){if(key==="tg"){nav("post",3);document.querySelectorAll(".sidefoot a[data-nav]").forEach(a=>a.classList.toggle("on",a.dataset.nav==="tg"));
  setTimeout(()=>{const c=$("tgcard");if(c){c.scrollIntoView({behavior:"smooth",block:"start"});c.style.outline="2px solid #2aabee";setTimeout(()=>c.style.outline="",2500)}},300);return}
  const n=NAV[key];if(!n)return;CUR=key;CURSUB=sub||0;
  document.querySelectorAll("#nav a,.sidefoot a[data-nav]").forEach(a=>a.classList.toggle("on",a.dataset.nav===key));
  if(AUTH.st&&AUTH.st.enabled&&AUTH.st.user&&!authCan(key)){const f=authFirst();if(f&&f!==key)return nav(f);}
  for(const v of ["vid","adlib","run","set","fb","ag","ads","dl","s1688","imged","users","khach","ai","inbox","pancake","pkchat","shopee"])$("v_"+v).classList.toggle("hide",v!==n.v);
  if(n.v==="adlib")lbLoad();if(n.v==="pancake")pkLoad();if(n.v==="pkchat")pcOpen();if(n.v==="shopee")spOpen(n.subs[CURSUB][2]);if(n.v==="ai")aiLoad();if(n.v==="inbox")ibLoad();
  if(n.v==="users")usersLoad();if(n.v==="khach")khLoad();
  if(n.v==="imged")imgLoad();
  if(n.v==="dl"){DL.site=n.site;dlOpen()}
  $("ptitle").textContent=n.t;
  $("psubs").innerHTML=(n.subs&&n.subs.length>1)?n.subs.map((s,i)=>`<b class="${i===CURSUB?"on":""}" onclick="nav('${key}',${i})">${s[0]}</b>`).join(""):"";
  if(n.v==="fb"){const sec=n.subs[CURSUB];document.querySelectorAll(".fbsec").forEach(x=>x.classList.toggle("hide",!sec[1].includes(x.id)));
    if(sec[2])F.staffMode=sec[2];F.limLoaded=false;if(F.data)renderFb();loadFb()}
  if(n.v==="ag")loadAg();
  if(n.v==="ads"){const sec=n.subs[CURSUB];document.querySelectorAll(".adsec").forEach(x=>x.classList.toggle("hide",!sec[1].includes(x.id)));
    if(sec[2]&&A.level!==sec[2]){A.level=sec[2];A.rows=[];}adsOpen()}
  try{localStorage.setItem("scout_nav",key)}catch(e){}}
function tab(name){nav(name==="fb"?"acc":name)}
document.querySelectorAll("[data-nav]").forEach(a=>a.onclick=e=>{e.preventDefault();nav(a.dataset.nav)});
$("chname2").onclick=e=>{e.preventDefault();$("uname").value=S.user||"";$("namebox").classList.remove("hide")};
function showSettings(s){S=s;
  $("s_apify").textContent=s.apify?`(đã lưu ${s.apify})`:"(chưa có)";$("s_ai").textContent=s.ai?`(đã lưu ${s.ai})`:"(chưa có)";
  $("s_serpapi").textContent=s.serpapi?`(đã lưu ${s.serpapi})`:"(chưa có)";
  $("s_gem").textContent=s.gemini?`(đã lưu ${s.gemini})`:"(chưa có)";$("s_oai").textContent=s.openai?`(đã lưu ${s.openai})`:"(chưa có)";$("s_muse").textContent=s.muse?`(đã lưu ${s.muse})`:"(chưa có)";$("s_vercel").textContent=s.vercel?`(đã lưu ${s.vercel})`:"(chưa có)";$("vercel_img").value=s.vercel_img||"meta/muse-image-1.0";$("vercel_check").value=s.vercel_check||"anthropic/claude-haiku-5.5";$("oaim").value=s.openai_model||"";$("aiprov").value=s.ai_provider||"auto";$("capai").value=s.caption_ai||"auto";
  $("sheet").value=s.sheet_id||"";$("s_sa").innerHTML=s.sa_email?`Đã lưu. Chia sẻ Google Sheets cho: <b>${esc(s.sa_email)}</b>`:"Chưa có file service account.";
  if(s.sink)$("s_sink").value=s.sink;$("ddir").textContent=s.data_dir;
  $("who").textContent=s.user||"Chưa đặt tên";$("meav").textContent=(s.user||"?").trim().slice(0,1).toUpperCase();if(!s.user)$("namebox").classList.remove("hide");else $("namebox").classList.add("hide");
  $("hist").textContent=`Máy này đang nhớ ${s.history_count} sản phẩm đã tìm (khi dùng Google Sheets chung, lịch sử của cả nhóm được đọc thêm từ Sheets mỗi lần chạy). Các sản phẩm này sẽ bị loại khi bật "Loại bỏ sản phẩm đã tìm thấy ở lần trước".`;
  const pill=(ok,t)=>`<span class="pill ${ok?'y':'n'}">${t}</span>`;
  $("ready").innerHTML='<div style="margin-top:10px">'+pill(!!s.apify,"Apify "+(s.apify?"✓":"chưa có"))+pill(!!s.ai_active,"AI nhận diện "+(s.ai_active?`✓ (${s.ai_active==="gemini"?"Gemini miễn phí":"Claude"})`:"chưa có"))+
    pill(!!(s.sa_email&&s.sheet_id),"Google Sheets "+(s.sa_email&&s.sheet_id?"✓":"chưa đủ"))+'</div>';
  if($("tk_st"))tkShow();
  if($("exopts")&&!$("exopts").dataset.l){$("exopts").dataset.l=1;tkKeys()}
}
fetch("/api/config").then(r=>r.json()).then(c=>{
  $("kw").value=(c.run.keywords||[]).join("\n");setRange(c.run.days_back||30);$("mode").value=c.run.mode||"sample";
  $("sink").value=c.sink||"xlsx";$("hide").checked=c.run.hide_seen!==false;showSettings(c.settings);
  const k=c.conditions||{},v=x=>(x&&+x>0)?x:"";$("c_wmin").value=v(k.width_min_cm);$("c_wmax").value=v(k.width_max_cm);
  $("c_pmin").value=v(k.price_min);$("c_pmax").value=v(k.price_max);$("c_unit").value=k.price_unit||"CNY";
  $("c_cmin").value=v(k.compartments_min);$("c_cmax").value=v(k.compartments_max);$("c_mat").value=k.materials||"";
  if(!c.settings.apify&&c.run.mode!=="sample")$("mode").value="sample";
});
$("save").onclick=async()=>{
  const b={apify:$("apify").value,serpapi:$("serpapi").value,ai:$("ai").value,gemini:$("gem").value,muse:$("muse").value,vercel:$("vercel").value,vercel_img:$("vercel_img").value,vercel_check:$("vercel_check").value,openai:$("oai").value,openai_model:$("oaim").value,ai_provider:$("aiprov").value,caption_ai:$("capai").value,sheet_id:$("sheet").value,sink:$("s_sink").value};
  const f=$("sa").files[0];if(f)b.sa_json=await f.text();
  const r=await post("/api/settings",b);const j=await r.json();
  if(!r.ok){$("saved").innerHTML=`<span class="LỖI">${esc(j.error)}</span>`;return}
  $("apify").value="";$("serpapi").value="";$("ai").value="";$("gem").value="";$("oai").value="";$("sa").value="";showSettings(j.settings);$("sink").value=$("s_sink").value;
  if(j.settings.apify)$("mode").value="auto";$("saved").textContent="Đã lưu.";
};
$("openf").onclick=()=>post("/api/open-folder");
$("usave").onclick=async()=>{const r=await post("/api/user",{name:$("uname").value});const j=await r.json();if(!r.ok){alert(j.error);return}showSettings(j.settings)};
$("chname").onclick=()=>{$("uname").value=S.user||"";$("namebox").classList.remove("hide")};
async function tkKeys(){const r=await post("/api/team/keys");if(!r.ok){$("exopts").classList.add("hide");$("rotbtn").classList.add("hide");return null}
  const j=await r.json();$("rotbtn").classList.remove("hide");
  $("exopts").innerHTML="Kèm trong file cấu hình (chỉ chọn khoá nhân viên cần):<br>"+j.groups.map(g=>`<label class="chk" style="display:inline-flex;margin-right:12px"><input type="checkbox" class="exg" value="${g.id}" ${g.default&&g.has?"checked":""} ${g.has?"":"disabled"}> ${esc(g.label)}${g.has?"":" (chưa có)"}</label>`).join("");
  $("exopts").classList.remove("hide");rotRender(j.keys);return j}
const ROTC={given:"#f5c26b",old:"#f5c26b",ok:"#5bd08a",none:"var(--muted)"};
function rotRender(keys){$("rotlist").innerHTML=keys.filter(k=>k.level!=="none").map(k=>`<div style="padding:8px 0;border-top:1px solid var(--line)"><b>${esc(k.label)}</b> – <span style="color:${ROTC[k.level]}">${esc(k.status)}</span>
  <div class="muted">${esc(k.howto)} <a href="${esc(k.link)}" target="_blank">Mở trang</a></div>
  <div class="row" style="align-items:center">${k.kind==="file"?`<input type="file" accept=".json,application/json" id="rv_${k.id}" style="width:auto">`:`<input type="password" autocomplete="off" placeholder="Khoá mới" id="rv_${k.id}" style="max-width:320px">`}
  <button class="ghost" style="width:auto;padding:6px 12px" onclick="rotSave('${k.id}','${k.kind}')">Lưu khoá mới</button><span class="muted" id="rm_${k.id}"></span></div></div>`).join("")}
window.rotSave=async(id,kind)=>{const el=$("rv_"+id);let v="";if(kind==="file"){const f=el.files[0];if(!f)return;v=await f.text()}else v=el.value;if(!v.trim())return;
  $("rm_"+id).textContent="Đang lưu…";const r=await post("/api/team/rotate",{key:id,value:v});const j=await r.json();
  if(!r.ok){$("rm_"+id).innerHTML=`<span class="LỖI">${esc(j.error)}</span>`;return}
  rotRender(j.keys);if(j.settings)showSettings(j.settings);$("rm_"+id).textContent="✓ Đã đổi"+(j.protect&&!j.protect.ok?" – "+j.protect.error:"");tkKeys()};
$("rotbtn").onclick=()=>{$("rotbox").classList.toggle("hide");tkKeys()};
$("expc").onclick=async()=>{const inc=[...document.querySelectorAll(".exg:checked")].map(x=>x.value);
  if($("exopts").classList.contains("hide")){await tkKeys();if(!$("exopts").classList.contains("hide")){$("impmsg").textContent="Chọn khoá cần kèm rồi bấm Xuất cấu hình lần nữa.";return}}
  const r=await post("/api/export-config",{include:inc});const j=await r.json();
  if(!r.ok){$("impmsg").innerHTML=`<span class="LỖI">${esc(j.error)}</span>`;return}
  const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([JSON.stringify(j.config,null,1)],{type:"application/json"}));
  a.download="cau_hinh_MKT-TALLC.json";a.click();$("impmsg").innerHTML="Đã xuất file cau_hinh_MKT-TALLC.json (trong thư mục Tải về)."+(j.warnings||[]).map(w=>`<div class="LỖI">⚠ ${esc(w)}</div>`).join("");};
function tkShow(c,p){const s=[];if(S.staff_sa_email)s.push(`Khoá nhân viên: <b>${esc(S.staff_sa_email)}</b>`);else s.push("Chưa có khoá Google cho nhân viên.");
  if(p&&!p.ok)s.push(`<span class="LỖI">${esc(p.error)}</span>`);
  if(c){if(c.protected)s.push("✓ Tab tài khoản đã khoá – chỉ máy quản lý sửa được");if(c.staff_read)s.push("✓ Khoá nhân viên đọc được Google Sheet");
    (c.problems||[]).forEach(x=>s.push(`<span class="LỖI">⚠ ${esc(x)}</span>`))}
  $("tk_st").innerHTML=s.join("<br>")}
$("tk_file").onchange=async()=>{const f=$("tk_file").files[0];if(!f)return;$("tk_st").textContent="Đang lưu và khoá tab tài khoản…";
  const r=await post("/api/team/staff-key",{sa_json:await f.text()});const j=await r.json();$("tk_file").value="";
  if(!r.ok){$("tk_st").innerHTML=`<span class="LỖI">${esc(j.error)}</span>`;return}showSettings(j.settings);tkShow(j.check,j.protect)};
$("tk_chk").onclick=async()=>{$("tk_st").textContent="Đang kiểm tra…";const r=await post("/api/team/check");const j=await r.json();if(!r.ok){$("tk_st").innerHTML=`<span class="LỖI">${esc(j.error)}</span>`;return}tkShow(j.check)};
$("tk_prot").onclick=async()=>{$("tk_st").textContent="Đang khoá…";const r=await post("/api/team/protect");const j=await r.json();if(!r.ok){$("tk_st").innerHTML=`<span class="LỖI">${esc(j.error)}</span>`;return}tkShow(j.check,j.protect)};
$("impc").onchange=async()=>{const f=$("impc").files[0];if(!f)return;const r=await post("/api/import-config",{content:await f.text()});const j=await r.json();
  $("impc").value="";if(!r.ok){$("impmsg").innerHTML=`<span class="LỖI">${esc(j.error)}</span>`;return}
  showSettings(j.settings);$("mode").value="auto";$("impmsg").textContent="Đã nhập cấu hình.";
  try{const t=await (await post("/api/fb/telegram/state",{})).json();if(t.link)$("impmsg").insertAdjacentHTML("afterend",`<div class="note" style="margin-top:8px">📨 Đã nhận bot Telegram <b>@${esc(t.bot)}</b> của quản lý. Liên kết Telegram của bạn: <a href="${esc(t.link)}" target="_blank">bấm vào đây</a> rồi bấm <b>Start</b> trong Telegram (hoặc vào mục Thông báo Telegram).</div>`)}catch(e){}
  await authInit();if(AUTH.st&&AUTH.st.need_login)$("impmsg").textContent="Đã nhập cấu hình – đăng nhập bằng email/mật khẩu quản lý cấp cho bạn.";
  else if(AUTH.st&&!AUTH.st.enabled)$("impmsg").innerHTML=`Đã nhập cấu hình. <span class="LỖI">Chưa thấy danh sách tài khoản nhân viên trên Google Sheet${AUTH.st.error?": "+esc(AUTH.st.error):""}</span> – nhờ quản lý kiểm tra đã tạo tài khoản cho bạn ở mục Tài khoản nhân viên và file cấu hình có Google Sheet.`};
$("clearh").onclick=async()=>{if(!confirm("Xóa lịch sử? Lần chạy sau sẽ coi mọi sản phẩm là mới (file cũ được giữ lại dạng backup)."))return;
  const j=await (await post("/api/history/clear")).json();showSettings(j.settings)};
$("fillbtn").onclick=()=>{if(!S.apify){alert("Chưa có Apify token – vào Cài đặt để nhập.");return}
  window._fill=true;$("go").onclick().finally(()=>{window._fill=false})};
$("go").onclick=async()=>{
  const lines=id=>$(id).value.split("\n").map(s=>s.trim()).filter(Boolean);
  const plats=[];if($("p_tt").checked)plats.push("tiktok_vn");if($("p_dy").checked)plats.push("douyin");
  if(!S.user){$("namebox").classList.remove("hide");return}
  const kws=lines("kw");if(!kws.length&&$("mode").value==="auto"&&!window._fill){alert("Nhập ít nhất một từ khóa");return}
  if($("mode").value==="auto"&&!S.apify){alert("Chưa có Apify token – vào Cài đặt để nhập, hoặc chọn 'Dữ liệu minh họa' trong Tùy chọn khác.");return}
  if($("dfrom").value&&$("dto").value&&$("dfrom").value>$("dto").value){alert("Ngày đăng video: 'từ ngày' đang sau 'đến ngày'");return}
  const days=$("dfrom").value?Math.max(1,Math.round((Date.now()-new Date($("dfrom").value).getTime())/864e5)+1):30;
  const body={keywords:kws,categories:[],days_back:days,date_from:$("dfrom").value,date_to:$("dto").value,mode:$("mode").value,sink:$("sink").value,platforms:plats,hide_seen:$("hide").checked,economy:$("eco").checked,max_products:$("maxp").value,with_comments:$("wcmt").checked,
    fill_missing:window._fill===true,
    conditions:{width_min_cm:$("c_wmin").value,width_max_cm:$("c_wmax").value,price_unit:$("c_unit").value,price_min:$("c_pmin").value,
      price_max:$("c_pmax").value,compartments_min:$("c_cmin").value,compartments_max:$("c_cmax").value,materials:$("c_mat").value}};
  const bad=[["c_wmin","c_wmax","Chiều ngang"],["c_pmin","c_pmax","Giá nhập"],["c_cmin","c_cmax","Số ngăn"]].find(([a,b])=>$(a).value&&$(b).value&&+$(a).value>+$(b).value);
  if(bad){alert(`${bad[2]}: giá trị "từ" đang lớn hơn "đến"`);return}
  const r=await post("/api/run",body);
  if(!r.ok){alert((await r.json()).error);return}
  $("go").disabled=true;$("fillbtn").disabled=true;$("res").innerHTML="";$("seen").innerHTML="";$("loc").textContent="Đang chạy…";clearInterval(timer);timer=setInterval(poll,800);
};
async function poll(){
  const s=await (await fetch("/api/status")).json();
  $("bar").style.width=s.pct+"%";$("msg").textContent=s.msg;
  $("log").innerHTML=s.logs.map(e=>`<div class="${esc(e.result.split(' ')[0])}"><b>${esc(e.result)}</b> · ${esc(e.source)}${e.added!=null?` · ${e.added}`:""}${e.updated?` · cập nhật ${e.updated}`:""}${e.detail?`<br><span class="muted">${esc(e.detail)}</span>`:""}</div>`).join("");
  if(s.running)return;
  clearInterval(timer);$("go").disabled=false;$("fillbtn").disabled=false;
  if(s.fatal){$("loc").innerHTML=`<span class="LỖI">Lỗi: ${esc(s.fatal)}</span>`;return}
  const m=s.summary;if(!m)return;
  const loc=m.location||"";
  $("loc").innerHTML=(loc.startsWith("http")?`Đã ghi vào <a href="${esc(loc)}" target="_blank" rel="noopener">Google Sheets</a>`:`Đã ghi vào ${esc(loc)}`)+
    ` · ${m.videos} video · ${m.products} sản phẩm mới/cập nhật · ${m.offers} nguồn 1688 · ${m.listings} listing`+(m.errors.length?` · <span class="LỖI">${m.errors.length} nguồn lỗi</span>`:"");
  $("seen").innerHTML=m.seen_detail&&m.seen_detail.length?`<div class="note">Đã loại ${m.seen_detail.length} sản phẩm đã được tìm trước đó: ${m.seen_detail.map(x=>`${esc(x.name)} <span class="muted">(${esc(x.finder||"?")} tìm ${esc((x.first_seen||"").slice(0,10))})</span>`).join(", ")}</div>`:"";
  $("res").innerHTML=m.top.length?`<table><tr><th>Sản phẩm</th><th>Trạng thái</th><th>Điểm</th><th>Giá vốn</th><th>Giá bán DK</th><th>CPA hòa vốn</th></tr>`+
   m.top.map(p=>`<tr><td>${esc(p.name)}<div class="muted">${esc(p.reason)}</div></td><td><span class="st ${cls[p.status]||''}">${esc(p.status)}</span></td><td class="num">${p.score.toFixed(1)}</td><td class="num">${vnd(p.landed)}</td><td class="num">${vnd(p.price)}</td><td class="num">${vnd(p.cpa)}</td></tr>`).join("")+"</table>"
   :`<p class="muted">Không có sản phẩm mới trong lần chạy này.</p>`;
}
poll();
// ---------------- Tab Tìm video ----------------
const V={cards:[],sel:new Set(),sort:"views",minv:0,plat:"",timer:null};
const fmtN=n=>n==null?"—":n>=1e6?(n/1e6).toFixed(n>=1e7?0:1).replace(".",",")+"tr":n>=1e3?Math.round(n/1e3)+"k":String(Math.round(n));
const ago=d=>d==null?"—":d<1?Math.max(1,Math.round(d*24))+" giờ":Math.round(d)+" ngày";
const dur=s=>s?Math.floor(s/60)+":"+String(s%60).padStart(2,"0"):"";
document.querySelectorAll(".chips").forEach(g=>g.addEventListener("click",e=>{const b=e.target.closest("b");if(!b)return;
  g.querySelectorAll("b").forEach(x=>x.classList.toggle("on",x===b));V[g.dataset.g]=g.dataset.g==="minv"?+b.dataset.v:b.dataset.v;renderV()}));
$("vhide").onchange=renderV;
function visible(){let c=V.cards.filter(x=>(x.views||0)>=V.minv&&(!V.plat||x.platform===V.plat)&&!($("vhide").checked&&x.product));
  const key={sim:x=>(x.sim??-1)*1e12+(x.views||0),views:x=>x.views||0,vpd:x=>x.views_per_day||0,new:x=>-(x.age_days??1e9),intent:x=>(x.intent||0)*1e9+(x.views||0)}[V.sort];
  return c.sort((a,b)=>key(b)-key(a))}
function hotCut(){const v=V.cards.map(x=>x.views_per_day||0).sort((a,b)=>b-a);return Math.max(v[Math.floor(v.length/4)]||0,5000)}
function renderV(){const list=visible(),hot=hotCut();
  $("vcount").textContent=`${list.length} / ${V.cards.length} video`;$("vempty").classList.toggle("hide",V.cards.length>0);
  $("vgrid").innerHTML=list.map(x=>{const like=x.views&&x.likes!=null?(x.likes/x.views*100).toFixed(1).replace(".",",")+"%":"—";
   return `<div class="vc ${V.sel.has(x.id)?"sel":""} ${x.product?"done":""}" data-id="${esc(x.id)}">
   <a class="vth" href="${esc(x.url)}" target="_blank" rel="noopener noreferrer" title="Mở video">
    <div class="ph">${x.platform==="douyin"?"Douyin":"TikTok"}</div>${x.cover?`<img src="${esc(x.cover)}" referrerpolicy="no-referrer" loading="lazy" onerror="this.remove()">`:""}
    ${(x.views_per_day||0)>=hot?'<span class="hot">🔥 Tăng nhanh</span>':""}
    ${x.sim!=null?`<span class="simb ${x.sim>=80?"hi":x.sim>=55?"mid":""}" title="${esc(x.sim_why||"")}">Giống ảnh ${x.sim}%</span>`:""}
    <input type="checkbox" ${V.sel.has(x.id)?"checked":""} onclick="event.stopPropagation()" onchange="toggleV('${esc(x.id)}',this.checked)">
    <span class="pf">${x.platform==="douyin"?"Douyin":"TikTok"}</span>${x.duration?`<span class="du">${dur(x.duration)}</span>`:""}</a>
   <div class="vb"><div class="vcap" title="${esc(x.caption)}">${esc(x.caption||"(không có mô tả)")}</div>
    <div class="vch">${esc(x.channel)}</div>
    <div class="vst"><span>View</span><span>${fmtN(x.views)}</span><span>View/ngày</span><span>${fmtN(x.views_per_day)}</span>
     <span>Đăng</span><span>${ago(x.age_days)}</span><span>Like</span><span>${like}</span></div>
    ${x.intent?`<div class="vint" title="${esc(Object.entries(x.intent_detail||{}).map(([k,n])=>k+": "+n).join(", "))}">💬 ${x.intent} bình luận hỏi mua</div>`:""}
    ${x.product?`<div class="vdone">Đã phân tích: ${esc(x.product.name)}${x.product.finder?" ("+esc(x.product.finder)+")":""}</div>`:""}
   </div></div>`}).join("");
  $("vall").checked=list.length>0&&list.every(x=>V.sel.has(x.id));updSel()}
window.toggleV=(id,on)=>{on?V.sel.add(id):V.sel.delete(id);renderV()};
$("vall").onchange=()=>{const l=visible();if($("vall").checked)l.forEach(x=>V.sel.add(x.id));else l.forEach(x=>V.sel.delete(x.id));renderV()};
$("vtop").onclick=()=>{V.sel.clear();visible().slice(0,+$("vtopn").value||10).forEach(x=>V.sel.add(x.id));renderV()};
function updSel(){$("vsel").textContent=`${V.sel.size} video đã chọn`;$("vana").disabled=!V.sel.size;
  $("vana").textContent=V.sel.size?`Phân tích sản phẩm từ ${V.sel.size} video đã chọn`:"Phân tích sản phẩm từ video đã chọn"}
async function loadV(){const r=await (await fetch("/api/videos")).json();
  if(r.cards){const ids=new Set(r.cards.map(c=>c.id));V.cards=r.cards;[...V.sel].forEach(i=>{if(!ids.has(i))V.sel.delete(i)})}
  if(r.keyword&&!$("vkw").value&&!r.by_image)$("vkw").value=r.keyword;
  $("vsortsim").classList.toggle("hide",!r.by_image);
  if(r.by_image&&!r.running&&V.lastImg!==r.searched_at){V.lastImg=r.searched_at;V.sort="sim";document.querySelectorAll('.chips[data-g="sort"] b').forEach(x=>x.classList.toggle("on",x.dataset.v==="sim"))}
  if(!r.by_image&&V.sort==="sim"){V.sort="views";document.querySelectorAll('.chips[data-g="sort"] b').forEach(x=>x.classList.toggle("on",x.dataset.v==="views"))}
  $("vwhen").innerHTML=r.searched_at?(r.by_image?`${r.image?`<img src="${r.image}" style="width:34px;height:34px;object-fit:cover;border-radius:6px;vertical-align:middle;margin-right:6px">`:""}Tìm bằng ảnh: <b>${esc(r.keyword)}</b>${r.desc&&r.desc.vi?` (${esc(r.desc.vi.join(", "))})`:""} lúc ${esc(r.searched_at)}${r.rank_error?` · <span class="LỖI">chưa so được ảnh: ${esc(r.rank_error)}</span>`:""}`:`Tìm "${esc(r.keyword)}" lúc ${esc(r.searched_at)}`):"";$("vzh").textContent=r.zh?`Douyin tìm bằng: ${r.zh}`:"";
  const errs=(r.logs||[]).filter(e=>e.result!=="OK");
  const pl=Object.entries(r.platforms||{});
  $("vprog").classList.toggle("hide",!r.running||!pl.length);
  $("vprog").innerHTML=pl.map(([k,v])=>`<div><b>${esc(k)}</b><span>${esc(v)}</span></div>`).join("");
  $("vstop").classList.toggle("hide",!r.running);
  const el=r.elapsed!=null?` · ${Math.floor(r.elapsed/60)}:${String(r.elapsed%60).padStart(2,"0")}`:"";
  $("vmsg").innerHTML=r.running?`<b>${esc(r.msg)}${el}</b> <span class="muted">– thường 1–5 phút; có thể chuyển sang tab khác trong lúc chờ</span>`:r.error?`<span class="LỖI">Lỗi: ${esc(r.error)}</span>`:
    errs.length?errs.map(e=>`<span class="${esc(e.result.split(" ")[0])}">${esc(e.result)} · ${esc(e.source)}: ${esc(e.detail)}</span>`).join("<br>"):
    "Mỗi lần tìm dùng tín dụng Apify (nhiều video hơn = tốn hơn). Kết quả lần tìm gần nhất được giữ lại khi mở lại app.";
  $("vgo").disabled=!!r.running;$("vgo").textContent=r.running?"Đang tìm…":"Tìm";
  renderV();if(!r.running){clearInterval(V.timer);V.timer=null}}
V.img="";
function vImgShow(){const b=$("vimgbox");if(!V.img){b.classList.add("hide");b.innerHTML="";$("vgo").textContent="Tìm";$("vkw").placeholder="Nhập từ khóa tiếng Việt, vd: túi kẹp nách, túi tote canvas…";return}
  b.classList.remove("hide");b.innerHTML=`<img src="${V.img}" style="width:72px;height:72px;object-fit:cover;border-radius:10px;border:1px solid var(--line)">
   <div><b>Tìm video bằng ảnh này</b><div class="muted">AI nhận diện sản phẩm → tìm video TikTok/Douyin → so ảnh bìa với ảnh của bạn và xếp video giống nhất lên đầu. Ô từ khóa (nếu điền) dùng làm gợi ý.</div></div>
   <button class="ghost sm" style="width:auto;margin:0 0 0 auto;padding:6px 12px" onclick="V.img='';vImgShow()">✕ Bỏ ảnh</button>`;
  $("vgo").textContent="Tìm bằng ảnh";$("vkw").placeholder="(Không bắt buộc) gợi ý thêm, vd: túi đựng giày du lịch"}
function vImgFile(f){if(!f||!f.type.startsWith("image/"))return;if(f.size>12e6){alert("Ảnh quá lớn (tối đa 12MB)");return}
  const r=new FileReader();r.onload=()=>{V.img=r.result;vImgShow()};r.readAsDataURL(f)}
$("vimg").onchange=e=>{vImgFile(e.target.files[0]);e.target.value=""};
document.addEventListener("paste",e=>{if($("v_vid").classList.contains("hide"))return;const it=[...(e.clipboardData||{}).items||[]].find(x=>x.type.startsWith("image/"));
  if(it){e.preventDefault();vImgFile(it.getAsFile())}});
$("v_vid").addEventListener("dragover",e=>{if([...e.dataTransfer.items].some(x=>x.type.startsWith("image/")))e.preventDefault()});
$("v_vid").addEventListener("drop",e=>{const f=[...e.dataTransfer.files].find(x=>x.type.startsWith("image/"));if(f){e.preventDefault();vImgFile(f)}});
$("vgo").onclick=async()=>{const kw=$("vkw").value.trim();if(!kw&&!V.img){alert("Nhập từ khóa hoặc chọn ảnh");return}
  if(!S.user){$("namebox").classList.remove("hide");return}
  const plats=[];if($("vtt").checked)plats.push("tiktok_vn");if($("vdy").checked)plats.push("douyin");if(!plats.length){alert("Chọn ít nhất một nền tảng");return}
  const days=+$("vdays").value,t=new Date();
  const r=await post("/api/videos/search",{keyword:kw,image:V.img||undefined,platforms:plats,days_back:days,limit:+$("vlim").value,comments:$("vcmt").checked?10:0,
    date_from:iso(new Date(t.getTime()-(days-1)*864e5)),date_to:iso(t)});
  if(!r.ok){alert((await r.json()).error);return}
  V.sel.clear();loadV();clearInterval(V.timer);V.timer=setInterval(loadV,2500)};
$("vstop").onclick=async()=>{await post("/api/videos/cancel");loadV()};
$("vkw").addEventListener("keydown",e=>{if(e.key==="Enter")$("vgo").click()});
$("vana").onclick=async()=>{if(!S.user){$("namebox").classList.remove("hide");return}
  const conditions={width_min_cm:$("c_wmin").value,width_max_cm:$("c_wmax").value,price_unit:$("c_unit").value,price_min:$("c_pmin").value,
    price_max:$("c_pmax").value,compartments_min:$("c_cmin").value,compartments_max:$("c_cmax").value,materials:$("c_mat").value};
  const r=await post("/api/videos/analyze",{ids:[...V.sel],sink:$("sink").value,economy:$("eco").checked,hide_seen:false,
    max_products:$("maxp").value||V.sel.size,conditions,platforms:["tiktok_vn","douyin"]});
  const j=await r.json();if(!r.ok){alert(j.error);return}
  tab("run");$("go").disabled=true;$("fillbtn").disabled=true;$("res").innerHTML="";$("seen").innerHTML="";$("loc").textContent=`Đang phân tích ${j.count} video đã chọn…`;
  clearInterval(timer);timer=setInterval(poll,800)};
// ---------------- Tab Tìm quảng cáo ----------------
const LB={r:{},sort:"score",min:0,timer:null,seq:""};
const lbDate=s=>(s||"").split("/").reverse().join("");
function lbRender(){const all=LB.r.ads||[];
  const l=all.filter(a=>!LB.min||(a.days||0)>=LB.min);
  if(LB.sort==="new")l.sort((a,b)=>lbDate(b.start).localeCompare(lbDate(a.start)));else l.sort((a,b)=>(b[LB.sort]||0)-(a[LB.sort]||0));
  $("lbcount").textContent=l.length===all.length?`${all.length} quảng cáo`:`${l.length}/${all.length} quảng cáo`;
  $("lbempty").textContent=l.length?"":all.length?"Không có quảng cáo nào khớp bộ lọc.":LB.r.searched_at?"Không tìm thấy quảng cáo nào. Thử từ khóa ngắn hơn hoặc chọn “Cả quảng cáo đã tắt”.":"Chưa có kết quả. Nhập từ khóa và bấm Quét quảng cáo.";
  $("lbgrid").innerHTML=l.map(a=>`<div class="lbc"><div class="vth"><div class="ph">Không có ảnh xem trước</div>
    ${a.video?`<video controls preload="none" ${a.image?`poster="${esc(a.image)}"`:""} src="${esc(a.video)}"></video>`:a.image?`<img src="${esc(a.image)}" referrerpolicy="no-referrer" loading="lazy" onerror="this.remove()">`:""}
    ${a.score>=70?'<span class="hot">⭐ Nên xem</span>':""}</div>
   <div class="lbb"><div><b>${a.page_url?`<a href="${esc(a.page_url)}" target="_blank" rel="noopener noreferrer" style="color:inherit">${esc(a.page||"(không rõ Page)")}</a>`:esc(a.page||"(không rõ Page)")}</b>
     <div class="muted" style="font-size:12px">${a.active?"Đang chạy":"Đã tắt"}${a.start?` · từ ${esc(a.start)}`:""}${a.days!=null?` · ${a.days} ngày`:""}${a.page_likes?` · Page ${fmtN(a.page_likes)} thích`:""}</div></div>
    <div class="lbw"><span title="Điểm đề xuất trên 100"><b>${a.score}</b>/100</span>${(a.why||[]).map(w=>`<span>${esc(w)}</span>`).join("")}</div>
    ${a.title?`<b>${esc(a.title)}</b>`:""}<div class="lbt" title="Bấm để xem đủ" onclick="this.classList.toggle('open')">${esc(a.text||"(không có lời quảng cáo)")}</div>
    <div class="lba"><a href="${esc(a.url)}" target="_blank" rel="noopener noreferrer">Xem trên Facebook ↗</a>${a.link?`<a href="${esc(a.link)}" target="_blank" rel="noopener noreferrer" title="${esc(a.link)}">${esc(a.cta||"Trang bán")} ↗</a>`:""}${a.text?`<a onclick="lbCopy('${esc(a.id)}',this)">Chép lời</a>`:""}</div></div></div>`).join("")}
window.lbCopy=async(id,el)=>{const a=(LB.r.ads||[]).find(x=>x.id===id);if(!a)return;
  try{await navigator.clipboard.writeText(a.text);el.textContent="Đã chép ✓"}catch(e){el.textContent="Không chép được"}setTimeout(()=>el.textContent="Chép lời",1500)};
function lbKey(edit){const has=!!LB.r.serpapi_key,open=!has||edit;if(edit!=null)LB.kedit=edit;
  $("lbkrow").classList.toggle("hide",$("lbsrc").value!=="serpapi");$("lbkst").textContent=has?`đã lưu ${LB.r.serpapi_key}`:"chưa có";
  $("lbkbox").style.display=(open||LB.kedit)?"contents":"none";$("lbkch").classList.toggle("hide",!has);$("lbkch").textContent=LB.kedit?"Thôi":"Đổi khoá"}
$("lbkch").onclick=()=>{$("lbkey").value="";lbKey(!LB.kedit)};
$("lbksave").onclick=async()=>{const k=$("lbkey").value.trim();if(!k){alert("Dán khoá vào ô trước đã");return}
  $("lbksave").disabled=true;let r,j;try{r=await post("/api/adlib/key",{key:k});j=await r.json()}catch(e){alert("Không lưu được, thử lại");return}finally{$("lbksave").disabled=false}
  if(!r.ok){alert(j.error);return}
  $("lbkey").value="";LB.q=j.quota;LB.kedit=false;await lbLoad();
  alert(j.quota.left!=null?`Đã lưu khoá. Còn ${j.quota.left}${j.quota.total?"/"+j.quota.total:""} lượt tìm.`:"Đã lưu khoá, nhưng chưa hỏi được SerpApi để kiểm tra. Quét thử một từ khóa để biết khoá có đúng không.")};
$("lbkey").addEventListener("keydown",e=>{if(e.key==="Enter"&&!$("lbksave").disabled)$("lbksave").click()});
async function lbLoad(){let r;try{const x=await fetch("/api/adlib");if(!x.ok)return;r=await x.json()}catch(e){return}
  const seq=(r.searched_at||"")+(r.keywords||[]).join()+(r.ads||[]).length;if(LB.q)r.quota=LB.q;LB.r=r;lbKey();
  if(r.keywords&&!$("lbkw").value&&!r.running)$("lbkw").value=r.keywords.join(", ");
  $("lbwhen").textContent=r.searched_at?`Quét "${r.keywords.join(", ")}" lúc ${r.searched_at}`:"";
  $("lbgo").disabled=!!r.running;$("lbgo").textContent=r.running?"Đang quét…":"Quét quảng cáo";$("lbstop").classList.toggle("hide",!r.running);
  $("lbmsg").innerHTML=r.running?`<b>Thư viện quảng cáo: ${esc(r.msg)}</b> – thường 1–5 phút, có thể chuyển sang tab khác trong lúc chờ`:r.error?`<span class="LỖI">Lỗi: ${esc(r.error)}</span>${/hết hạn mức/.test(r.error)?` <a style="color:var(--acc);cursor:pointer" onclick="$('lbopen').click()">Hoặc đổi Cách quét, hay xem trực tiếp trên Thư viện quảng cáo ↗</a>`:""}`:
    (r.msg?esc(r.msg)+". ":"")+(r.note?`<span class="LỖI">${esc(r.note)}</span><br>`:"")+(r.quota&&r.quota.left!=null?`SerpApi còn <b>${r.quota.left}${r.quota.total?"/"+r.quota.total:""}</b> lượt tìm. `:"")+($("lbsrc").value==="apify"?"Mỗi lần quét dùng tín dụng Apify, tính theo số quảng cáo lấy về. App đọc trang công khai của Facebook, không dùng tài khoản Facebook của bạn.":"Mỗi 30 quảng cáo của một từ khóa tốn 1 lượt SerpApi. Không dùng tài khoản Facebook của bạn.");
  if(seq!==LB.seq||!$("lbgrid").innerHTML){LB.seq=seq;lbRender()}
  if(r.running&&!LB.timer)LB.timer=setInterval(lbLoad,2500);if(!r.running){clearInterval(LB.timer);LB.timer=null}}
for(const [g,k] of [["lbsort","sort"],["lbmin","min"]]){const box=document.querySelector(`.chips[data-g="${g}"]`);
  box.addEventListener("click",e=>{const b=e.target.closest("b");if(!b)return;box.querySelectorAll("b").forEach(x=>x.classList.toggle("on",x===b));LB[k]=k==="min"?+b.dataset.v:b.dataset.v;lbRender()})}
$("lbgo").onclick=async()=>{const kw=$("lbkw").value.trim();if(!kw){alert("Nhập từ khóa trước đã");return}
  $("lbgo").disabled=true;LB.q=null;const r=await post("/api/adlib/search",{keyword:kw,source:$("lbsrc").value,country:$("lbct").value,media:$("lbmd").value,active:$("lbac").value,limit:+$("lblm").value});
  if(!r.ok){$("lbgo").disabled=false;alert((await r.json()).error);return}lbLoad()};
/*SHOPEE_JS*/
const pkN=n=>Number(n||0).toLocaleString("vi-VN");
/*PKCHAT_JS*/
const PK={timer:null,edit:false,off:new Set()};
async function pkLoad(){let r;try{const x=await fetch("/api/pancake");if(!x.ok)return;r=await x.json()}catch(e){return}
  PK.r=r;const has=r.saved.length>0;$("pkst").textContent=has?`đã lưu, ${r.saved.length} Page`:"chưa có";
  $("pkbox").classList.toggle("hide",has&&!PK.edit);$("pkedit").classList.toggle("hide",!has);$("pkclr").classList.toggle("hide",!has);$("pkedit").textContent=PK.edit?"Thôi":"Thêm / đổi khoá";
  pkPages();$("pkgo").disabled=r.running;$("pkgo").textContent=r.running?"Đang lọc…":"Lọc khách";$("pkstop").classList.toggle("hide",!r.running);
  $("pkxl").classList.toggle("hide",r.running||!r.total);
  const bad=r.pages.filter(p=>p.error).length,uns=r.pages.reduce((a,p)=>a+p.unsure,0),q=r.query;
  $("pkmsg").innerHTML=r.running?`<b>Đang đọc Pancake…</b> đã đọc ${pkN(r.pages.reduce((a,p)=>a+p.read,0))} hội thoại, lọc được ${pkN(r.pages.reduce((a,p)=>a+p.found,0))} khách`:
    !r.done_at?'<span class="muted">Chưa lọc lần nào.</span>':`${r.stopped?'<span class="LỖI">Đã dừng giữa chừng, danh sách chưa đủ.</span> ':""}<b>${pkN(r.total)} khách</b>, ${pkN(r.with_phone)} khách có số điện thoại · nhắn lần cuối từ ${esc(q.until)} trở về trước`+
    (bad?`<br><span class="LỖI">${bad} Page chưa đọc xong, danh sách còn thiếu. Xem bảng dưới.</span>`:"")+(uns?`<br><span class="muted">${pkN(uns)} hội thoại Pancake không cho biết ngày khách nhắn cuối, app không đưa vào danh sách.</span>`:"")+(r.error?`<br><span class="LỖI">${esc(r.error)}</span>`:"");
  $("pkrep").innerHTML=r.pages.length?`<div class="tbl"><table><tr><th>Page</th><th>Đã đọc</th><th>Lọc được</th><th>Thẻ khớp</th><th>Thẻ loại trừ</th><th>Ghi chú</th></tr>`+r.pages.map(p=>`<tr><td>${esc(p.page)}</td><td>${pkN(p.read)}</td><td><b>${pkN(p.found)}</b></td><td>${esc(p.tags.join(", ")||"–")}</td><td>${esc(p.tags_out.join(", ")||"–")}</td><td>${p.error?`<span class="LỖI">${esc(p.error)}</span>`:esc(p.note)}</td></tr>`).join("")+"</table></div>":"";
  $("pkrows").innerHTML=r.rows.length?(r.total>r.rows.length?`<div class="muted" style="margin-bottom:6px">Hiện ${r.rows.length} khách gần nhất, tải Excel để xem đủ ${pkN(r.total)}.</div>`:"")+`<div class="tbl"><table><tr><th>Khách</th><th>Page</th><th>Số điện thoại</th><th>Nhắn lần cuối</th><th>Thẻ</th><th>Tin cuối</th></tr>`+r.rows.map(x=>`<tr><td><a href="${esc(x.url)}" target="_blank" rel="noopener noreferrer">${esc(x.name)}</a></td><td>${esc(x.page)}</td><td>${esc(x.phones.join(", "))}</td><td>${esc(x.last)}${x.approx?' <span class="muted">(ước tính)</span>':""}<div class="muted">${x.days} ngày trước</div></td><td>${esc(x.tags.join(", "))}</td><td>${esc(x.snippet)}</td></tr>`).join("")+"</table></div>":"";
  pkQuick(r.quick);const busy=r.running||r.quick.running;if(busy&&!PK.timer)PK.timer=setInterval(pkLoad,2000);if(!busy){clearInterval(PK.timer);PK.timer=null}}
function pkQuick(q){$("pkqgo").disabled=q.running;$("pkqgo").textContent=q.running?"Đang lấy…":"Lấy từ Pancake";$("pkqxl").classList.toggle("hide",q.running||!q.at);
  const bad=q.pages.filter(p=>p.error).length,none=q.pages.filter(p=>!p.error&&!p.count).length;
  $("pkqst").innerHTML=q.error?`<span class="LỖI">${esc(q.error)}</span>`:q.at?`${pkN(q.items.length)} câu từ ${q.pages.length} Page · lấy lúc ${esc(q.at)}`+(none?` · ${none} Page không thấy câu nào`:"")+(bad?` · <span class="LỖI">${bad} Page lỗi: ${esc(q.pages.find(p=>p.error).error)}</span>`:""):"";
  const k=q.at+q.items.length;if(PK.qk===k)return;PK.qk=k;
  $("pkqrows").innerHTML=q.items.length?`<div class="tbl"><table><tr><th>Tên / phím tắt</th><th>Nội dung</th><th>Page</th></tr>`+q.items.map(x=>`<tr><td>${esc(x.shortcut||"–")}</td><td style="white-space:pre-wrap">${esc(x.text)}${x.photos?`<div class="muted">🖼 ${x.photos} ảnh</div>`:""}</td><td title="${esc(x.pages.join(", "))}">${x.pages.length>1?x.pages.length+" Page":esc(x.pages[0])}</td></tr>`).join("")+"</table></div>":""}
$("pkqgo").onclick=async()=>{const pages=(PK.r?PK.r.saved:[]).filter(p=>!PK.off.has(p.id)).map(p=>p.id);$("pkqgo").disabled=true;
  const r=await post("/api/pancake/quick",{pages});if(!r.ok){$("pkqgo").disabled=false;alert((await r.json()).error);return}pkLoad()};
function pkPages(){const s=PK.r.saved,k=s.map(p=>p.id).join()+[...PK.off].join();$("pkpsum").textContent=`Page: chọn ${s.filter(p=>!PK.off.has(p.id)).length}/${s.length}`;if(k===PK.k)return;PK.k=k;
  $("pkpages").innerHTML=s.map(p=>`<label class="chk" style="display:block"><input type="checkbox" data-id="${esc(p.id)}" ${PK.off.has(p.id)?"":"checked"}> ${esc(p.name)}</label>`).join("")}
$("pkpages").addEventListener("change",e=>{const i=e.target.dataset.id;if(!i)return;e.target.checked?PK.off.delete(i):PK.off.add(i);pkPages()});
$("pkall").onclick=()=>{PK.off.clear();pkPages()};$("pknone").onclick=()=>{PK.r.saved.forEach(p=>PK.off.add(p.id));pkPages()};
$("pkday").oninput=()=>{const [y,m,d]=$("pkday").value.split("-");$("pkdayt").textContent=y?`= đến hết ngày ${+d} tháng ${+m} năm ${y}`:""};
$("pkedit").onclick=()=>{PK.edit=!PK.edit;$("pkkey").value="";pkLoad()};
$("pkclr").onclick=async()=>{if(!confirm("Xoá khoá Pancake đã lưu trên máy này?"))return;const r=await post("/api/pancake/clear");if(!r.ok){alert((await r.json()).error);return}PK.edit=false;pkLoad()};
$("pksave").onclick=async()=>{const t=$("pkkey").value.trim();if(!t){alert("Dán khoá vào ô trước đã");return}
  $("pksave").disabled=true;$("pksave").textContent="Đang kiểm tra…";let j,ok;try{const r=await post("/api/pancake/key",{text:t});ok=r.ok;j=await r.json()}catch(e){alert("Không lưu được, thử lại");return}finally{$("pksave").disabled=false;$("pksave").textContent="Kiểm tra và lưu khoá"}
  if(!ok){alert(j.error);return}$("pkkey").value="";PK.edit=false;await pkLoad();alert(`Đã lưu, đọc được ${j.added} Page.`+(j.errors.length?"\n\nCòn lỗi:\n"+j.errors.join("\n"):""))};
$("pkgo").onclick=async()=>{const pages=(PK.r?PK.r.saved:[]).filter(p=>!PK.off.has(p.id)).map(p=>p.id);$("pkgo").disabled=true;
  const r=await post("/api/pancake/start",{include:$("pkinc").value,exclude:$("pkexc").value,until:$("pkday").value,pages});if(!r.ok){$("pkgo").disabled=false;alert((await r.json()).error);return}pkLoad()};
$("pkstop").onclick=async()=>{await post("/api/pancake/cancel");$("pkmsg").textContent="Đang dừng…"};
const lbLimits=()=>{const sp=$("lbsrc").value==="serpapi";$("lblm").innerHTML=(sp?[[30,"30 (1 lượt)"],[60,"60 (2 lượt)"],[90,"90 (3 lượt)"]]:[[20,"20"],[50,"50"],[100,"100"]]).map(([v,t])=>`<option value="${v}">${t}</option>`).join("")};
try{$("lbsrc").value=localStorage.getItem("lb_src")==="apify"?"apify":"serpapi"}catch(e){}lbLimits();
$("lbsrc").onchange=()=>{try{localStorage.setItem("lb_src",$("lbsrc").value)}catch(e){}lbLimits();lbLoad()};
$("lbstop").onclick=async()=>{await post("/api/adlib/cancel");$("lbmsg").textContent="Đang dừng…"};
$("lbkw").addEventListener("keydown",e=>{if(e.key==="Enter"&&!$("lbgo").disabled)$("lbgo").click()});
$("lbopen").onclick=()=>{const q=$("lbkw").value.split(/[,;]/)[0].trim();if(!q){alert("Nhập từ khóa trước đã");return}
  window.open("https://www.facebook.com/ads/library/?"+new URLSearchParams({active_status:$("lbac").value,ad_type:"all",country:$("lbct").value,q,search_type:"keyword_unordered",media_type:$("lbmd").value}),"_blank","noopener")};
// ---------------- Tab Facebook ----------------
const F={data:null,sub:"pages",qf:"",timer:null,dirty:new Set(),qsel:new Set()};
document.querySelector('.chips[data-g="qf"]').addEventListener("click",e=>{const b=e.target.closest("b");if(!b)return;F.qf=b.dataset.v;renderFb()});
async function fbpost(a,b){const r=await post("/api/fb/"+a,b||{});const j=await r.json().catch(()=>({}));if(!r.ok){alert(j.error||`Lỗi máy chủ (mã ${r.status}). Xem tab Tiến trình hoặc gửi ảnh này cho người hỗ trợ.`);throw new Error(j.error)}return j}
async function loadFb(){const r=await (await fetch("/api/fb")).json();F.data=r;renderFb();
  clearTimeout(F.timer);F.timer=setTimeout(loadFb,r.busy.length?2500:!$("v_fb").classList.contains("hide")?8000:15000)}
window.errHtml=e=>esc(e).replace(/\(ảnh chụp: ([^)]*?([^\\/)]+\.png))\)/g,(m,full,f)=>`<a href="/api/fb/shot/${encodeURIComponent(f)}" target="_blank" style="color:#7cc4ff">[Xem ảnh lỗi]</a>`);
const stc=s=>s==="Đã đăng"||s==="Đã hẹn trên Facebook"?"done":s==="Lỗi"?"err":s.startsWith("Đã duyệt")?"appr":s==="Chờ duyệt"?"rev":"";
function renderFb(){const d=F.data;if(!d)return;
  $("topbusy").textContent=d.busy.length?"⟳ "+d.busy.join(" · "):(d.browser.current?"⟳ "+d.browser.current:"");
  $("topstat").textContent=`Acc FB: ${d.accounts.length} tài khoản · quản lý ${d.pages.length} Page`;
  $("fb_nodup").checked=d.settings.no_cross_page_dupes!==false;
  document.querySelectorAll(".ctanote").forEach(e=>e.textContent=d.settings.msg_button!==false?"💬 Mọi bài đều có nút Gửi tin nhắn, đăng dạng video bài viết (đổi ở Giới hạn đăng bài)":"Nút Gửi tin nhắn đang tắt: bài Reels sẽ không có nút (bật ở Giới hạn đăng bài)");
  const waiting=d.queue.filter(q=>q.status==="Chờ duyệt").length;$("qcount").textContent=waiting||"";
  const posting=d.queue.filter(q=>q.status==="Đang đăng"||q.status.startsWith("Đã duyệt")).length;$("nprog").textContent=posting||"";
  renderAcc(d);
  if(vis("fb_pages")){const focused=document.activeElement&&document.activeElement.closest(".pg");if(!focused)$("pagelist").innerHTML=d.pages.length?d.pages.map(pageCard).join(""):"Chưa có Page. Vào \"Tài khoản Facebook\" để kết nối."}
  if(vis("fb_queue")){const focused=document.activeElement&&document.activeElement.closest(".qi");if(!focused){
    const q=d.queue.filter(x=>!F.qf||x.status===F.qf);const live=new Set(d.queue.map(x=>x.id));[...F.qsel].forEach(i=>live.has(i)||F.qsel.delete(i));
    const sel=q.filter(x=>F.qsel.has(x.id)).length,can=q.filter(x=>!["Đã đăng","Đang đăng","Đang viết nội dung","Đã hẹn trên Facebook"].includes(x.status)).length;
    qsScopes();$("qb_lbl").textContent=sel?`Đã chọn ${sel}/${can} bài`:`Chọn tất cả (${can} bài)`;$("qb_all").checked=!!can&&sel===can;
    $("qlist").innerHTML=q.length?q.map(qItem).join(""):'<div class="muted">Chưa có bài nào. Ở mục "Page & thư mục", bấm "Tạo bài ngay".</div>'}}
  $("evlist").innerHTML=d.events.map(e=>`<div class="${esc(e.level.split(" ")[0])}"><b>${esc(e.time)}</b> · ${esc(e.text)}</div>`).join("")||'<div class="muted">Chưa có hoạt động.</div>';
  fillSelects(d);if(vis("fb_mgr"))renderMgr(d);if(vis("fb_groups"))renderGroups(d);if(vis("fb_staff"))renderStaff(d);if(vis("fb_post"))renderPost(d);
  if(vis("fb_sched"))renderSched(d);if(vis("fb_plan")){if(!F.planAt||Date.now()-F.planAt>5000){F.planAt=Date.now();loadPlan()}else renderPlan()}if(vis("fb_prog"))renderProg(d);if(vis("fb_cal"))calRender(d);bpRender(d);swRender(d);pauseRender(d);if(vis("fb_limits")&&!F.limLoaded)renderLimits(d);
}
function pageCard(p){const id=esc(p.id);return `<div class="pg" data-id="${id}">${p.picture?`<img src="${esc(p.picture)}" referrerpolicy="no-referrer">`:'<img>'}
 <div><h3>${esc(p.name)} ${p.can_post?'<span class="badge ok">Đăng được</span>':'<span class="badge no">Thiếu quyền đăng</span>'}${p.has_token||p.method==="browser"?"":'<span class="badge no">Mất token</span>'}</h3>
  <div class="muted" style="font-size:12px">ID ${id} · nút nhắn tin: <a href="${esc(p.messenger)}" target="_blank" rel="noopener">${esc(p.messenger)}</a></div>
  <div class="row2">
   <div style="grid-column:1/-1"><label>Thư mục video nguồn (mp4, mov, avi, mkv… mọi đuôi video)</label><div class="two"><input id="pf_${id}" value="${esc(p.folder||"")}" placeholder="vd D:\\Video\\TuiXach">
    <button class="ghost" style="width:auto;margin:0;padding:6px 12px;font-size:13px" onclick="fbPick('${id}')">Chọn…</button></div>
    <div class="muted" style="font-size:12px;margin-top:3px">${p.folder?(p.exists?`${p.videos} video trong thư mục`:"⚠ Không tìm thấy thư mục"):"Chưa chọn thư mục"}
     · <label class="chk" style="display:inline-flex;font-size:12px"><input type="checkbox" id="pr_${id}" ${p.recursive?"checked":""}> lấy cả thư mục con</label></div></div>
   <div><label>Giờ tự đăng mỗi ngày</label><input id="pt_${id}" value="${esc((p.times||[]).join(", "))}" placeholder="vd 09:00, 20:30 (trống = không tự đăng)"></div>
   <div><label>Số video mỗi lần</label><select id="pn_${id}">${[1,2,3,4,5].map(n=>`<option ${+p.per_run===n?"selected":""}>${n}</option>`).join("")}</select></div>
   <div><label>Khi tự đăng</label><select id="pa_${id}"><option value="0" ${p.auto_publish?"":"selected"}>Viết nội dung, chờ tôi duyệt</option><option value="1" ${p.auto_publish?"selected":""}>Đăng luôn không cần duyệt</option></select></div>
   <div><label>Giọng văn / yêu cầu cho AI</label><input id="ps_${id}" value="${esc(p.style||"")}" placeholder="vd: trẻ trung, nhấn mạnh giá rẻ, xưng 'shop'"></div>
   <div><label>Dòng thêm cuối bài</label><input id="pe_${id}" value="${esc(p.extra_text||"")}" placeholder="vd: 🚚 Freeship đơn từ 2 món"></div>
   <div><label>Hashtag cố định</label><input id="ph_${id}" value="${esc(p.hashtags||"")}" placeholder="#tuixachnu #shopABC"></div>
   <div><label>Loại bài</label><select id="py_${id}">${opt("reel","Reels",p.post_type)}${opt("video","Video dạng bài viết",p.post_type)}</select></div>
   <div><label>Cách đăng</label><select id="pm_${id}">${opt("browser","Trình duyệt Google Chrome (như ReelHub)",p.method)}${opt("api","API chính thức",p.method)}</select></div>
   <div><label>Mô tả bài</label><select id="pd_${id}">${opt("original","Giữ tiêu đề + hashtag gốc của video",p.caption_mode)}${opt("ai","AI xem video và viết mô tả (ChatGPT, hết tiền tự chuyển Gemini)",p.caption_mode)}</select></div>
  </div>
  <label class="chk" style="margin-top:10px;font-size:13px"><input type="checkbox" id="pk_${id}" ${p.rights_ok?"checked":""}> Tôi xác nhận có quyền đăng các video trong thư mục này (video tự quay, hoặc được chủ sở hữu cho phép)</label>
  <div class="acts"><button onclick="fbSave('${id}')">Lưu</button>
   <button class="ghost" onclick="fbPrep('${id}')">Tạo bài ngay</button><input id="pc_${id}" type="number" min="1" max="10" value="1" class="sm" style="width:60px"><span class="muted" style="font-size:12px">video · AI ${F.data.gemini?"Gemini xem video và viết nội dung":"chưa có khóa Gemini → nội dung mẫu"}</span></div>
 </div></div>`}
const STEPS=[["chon","Chọn video"],["lich","Lên lịch"],["tai","Tải video lên"],["hen","Hẹn lịch"],["dang","Đăng video"],["xacnhan","Xác nhận đăng xong"],["story","Đăng Story"]];
function stepsHtml(q){const s=q.steps||{};return `<div class="steps">${STEPS.map(([k,l],i)=>{const x=s[k]||{};
  return `<span class="sp ${esc(x.st||"")}" title="${esc((x.note||"")+(x.at?" · "+x.at:""))}">${x.st==="done"?"✓":x.st==="error"?"✕":x.st==="doing"?"⟳":i+1} ${l}</span>`}).join("")}</div>`}
const dtl=v=>v?v.replace(" ","T"):"";
function storyBox(q){const s=q.story||{};if(!s.st)return "";const id=esc(q.id),B=`<button class="ghost sm" style="width:auto;margin:4px 0 0" onclick="fbStoryStop('${id}')">⏹ Dừng Story</button>`;
  const t=s.st==="done"?`<span class="badge">📲 Đã đăng Story${s.at?" · "+esc(s.at.slice(11,16)):""}</span>`
   :s.st==="wait"?`<span class="badge mid">📲 Story đăng lúc ${esc((s.due||"").slice(11,16))} – cần mở app lúc đó</span> ${B}`
   :s.st==="doing"?(s.stopping?`<span class="badge mid">📲 Đang dừng Story…</span>`:`<span class="badge mid">📲 Đang đăng Story…</span> ${B}`)
   :s.st==="skip"?`<span class="badge low" title="${esc(s.err||"")}">📲 Đã bỏ Story</span> <button class="ghost sm" style="width:auto;margin:4px 0 0" onclick="fbStory('${id}')">Đăng lại Story</button>`
   :`<span class="badge low" title="${esc(s.err||"")}">📲 Story lỗi, đã dừng</span> <button class="ghost sm" style="width:auto;margin:4px 0 0" onclick="fbStory('${id}')">Đăng lại Story</button>`;
  return `<div style="margin-top:4px">${t}</div>`}
async function tgLoad(){const b=$("tg_body");if(!b)return;let d;try{d=await fbpost("telegram/state",{})}catch(e){return}tgRender(d)}
function tgRender(d){const b=$("tg_body");let h="";
 const blue="display:inline-block;width:auto;padding:10px 18px;background:#2aabee;color:#fff;border-radius:8px;text-decoration:none;font-weight:600;border:0;margin:0";
 if(d.relay&&!d.linked&&d.link){h=`<div>Bấm <b>Start</b> trong Telegram là xong. Trang này tự cập nhật. <span class="badge mid">Đang chờ</span></div>
  <div style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap"><a href="${esc(d.link)}" target="_blank" rel="noopener" style="${blue}">✈ Mở Telegram</a><a class="btn" href="${esc(d.applink)}" style="display:inline-block;padding:10px 14px;border:1px solid var(--line,#444);border-radius:8px;text-decoration:none">Trang không mở được? Mở app Telegram</a></div>
  <div class="muted" style="margin-top:8px;font-size:12.5px">Dùng điện thoại: tìm bot <b>@${esc(d.bot)}</b> rồi gửi <code>/start ${esc(d.code)}</code>. Mã dùng được 15 phút.</div>
  <button class="ghost sm" style="width:auto;margin-top:8px" onclick="tgConnect()">Lấy mã mới</button>`;setTimeout(()=>{if($("tg_body")&&!$("fb_limits").classList.contains("hide"))tgLoad()},3000)}
 else if(d.relay_ready&&!d.linked&&!d.has_token){h=`<button style="${blue}" onclick="tgConnect()">✈ Kết nối Telegram</button>
  <div class="muted" style="margin-top:8px;font-size:12.5px">Bấm nút, Telegram mở ra, bấm <b>Start</b> là xong.</div>`}
 else if(!d.has_token&&!d.linked){h=`<ol style="margin:4px 0 10px 18px;font-size:13px;line-height:1.7">
  <li>Mở Telegram, tìm <b>@BotFather</b> → gửi <code>/newbot</code> → đặt tên bot (ví dụ <i>MKT TALLC Thông báo</i>) và tên đăng nhập kết thúc bằng <i>bot</i>.</li>
  <li>BotFather gửi lại <b>mã bot</b> (dạng <code>123456789:AAH…</code>) → dán vào ô dưới → <b>Lưu mã bot</b>. Giữ mã này riêng tư, không gửi cho ai.</li>
  <li>Bấm <b>Mở Telegram để liên kết</b> → bấm <b>Start</b> trong Telegram.</li></ol>
  <div style="display:flex;gap:8px"><input id="tg_tok" type="password" placeholder="Dán mã bot từ @BotFather" autocomplete="off" style="margin:0"><button id="tg_save" style="width:auto;margin:0;white-space:nowrap">Lưu mã bot</button></div>`}
 else if(!d.linked){h=(d.relay_ready?`<button style="${blue};margin-bottom:10px" onclick="tgConnect(1)">✈ Chuyển sang kết nối một chạm</button>`:"")+`<div>Bot: <b>@${esc(d.bot)}</b> · <span class="badge mid">Chưa liên kết</span></div>
  <div style="margin-top:8px"><a class="btn" href="${esc(d.link)}" target="_blank" rel="noopener" style="display:inline-block;padding:9px 16px;background:#2aabee;color:#fff;border-radius:8px;text-decoration:none;font-weight:600">✈ Mở Telegram để liên kết</a></div>
  <div class="muted" style="margin-top:8px;font-size:12.5px">Hoặc gửi cho bot: <code>/start ${esc(d.code)}</code> – trang này tự cập nhật khi liên kết xong.</div>
  <div style="margin-top:8px"><button class="ghost sm" style="width:auto" onclick="tgDo('remove')">Đổi mã bot</button></div>`;setTimeout(()=>{if($("tg_body")&&!$("fb_limits").classList.contains("hide"))tgLoad()},4000)}
 else{h=`<div>Bot: <b>@${esc(d.bot)}</b> · <span class="badge">✓ Đã liên kết với ${esc(d.name)}</span></div>
  <label class="chk" style="margin-top:8px"><input type="checkbox" id="tg_on" ${d.on?"checked":""}> Gửi thông báo khi <b>bài đăng bị lỗi</b> (kèm nút 🔁 Đăng lại / Bỏ qua)</label>
  <label class="chk"><input type="checkbox" id="tg_story" ${d.story?"checked":""}> Báo cả khi <b>Story lỗi</b> (kèm nút 🔁 Đăng lại Story)</label>
  <label class="chk"><input type="checkbox" id="tg_ads" ${d.ads!==false?"checked":""}> Báo <b>cảnh báo quảng cáo</b> (Trình quản lý QC → Cảnh báo, kèm nút ⏸ Tắt quảng cáo)</label>
  <div class="muted" style="font-size:12.5px;margin:4px 0 8px">Trên Telegram gõ <code>/loi</code> để xem mọi bài đang lỗi và <b>đăng lại tất cả</b> một lần. Đăng lại thành công sẽ có tin ✅ báo lại.</div>
  <div style="display:flex;gap:8px;flex-wrap:wrap"><button class="ghost sm" style="width:auto" onclick="tgDo('test')">Gửi tin thử</button>${d.relay?"":`<button class="ghost sm" style="width:auto" onclick="tgDo('avatar')">Đặt logo app làm ảnh bot</button>`}
  <button class="ghost sm" style="width:auto" onclick="tgDo('unlink')">Huỷ liên kết</button>${d.relay?"":`<button class="ghost sm" style="width:auto" onclick="tgDo('remove')">Xoá bot</button>${d.relay_ready?`<button class="ghost sm" style="width:auto" onclick="tgConnect(1)">Chuyển sang kết nối một chạm</button>`:""}`}</div>`}
 if(d.error)h+=`<div class="LỖI" style="font-size:12.5px;margin-top:8px">Telegram: ${esc(d.error)}</div>`;
 b.innerHTML=h;
 if($("tg_save"))$("tg_save").onclick=async()=>{const t=$("tg_tok").value.trim();if(!t)return alert("Dán mã bot trước");$("tg_save").disabled=true;
   try{tgRender(await fbpost("telegram/token",{token:t}))}catch(e){$("tg_save").disabled=false}};
 ["tg_on","tg_story","tg_ads"].forEach(k=>{if($(k))$(k).onchange=async()=>tgRender(await fbpost("telegram/opts",{[k]:$(k).checked}))})}
window.tgConnect=async sw=>{if(sw&&!confirm("Chuyển sang bot chung? Máy này sẽ ngừng dùng bot hiện tại, bấm Start ở bot mới là xong."))return;
 let d;try{d=await fbpost("telegram/connect",{})}catch(e){return}tgRender(d);if(d.link)window.open(d.link,"_blank","noopener")};
window.tgDo=async a=>{if(a==="remove"&&!confirm("Xoá bot Telegram khỏi app? (Có thể thêm lại bằng mã bot)"))return;const d=await fbpost("telegram/"+a,{});if(a==="test")alert("Đã gửi tin thử – kiểm tra Telegram");if(a==="avatar")alert(d.msg||"Xong");tgRender(d)};
function pauseRender(d){const p=d.pause||{},btn=$("pausebtn");if(!btn)return;       // chỉ báo ở nút góc trên, chi tiết khi rê chuột
  btn.textContent=p.paused?"⏸ Đang tạm dừng · ▶ Tiếp tục đăng":"⏸ Tạm dừng đăng";btn.classList.toggle("danger",!!p.paused);
  if(!p.paused){btn.title="Tạm dừng mọi việc đăng bài, hẹn lịch, Story (vd khi tài khoản Facebook bị hạn chế)";return}
  const wait=(d.queue||[]).filter(q=>q.status==="Đã duyệt – chờ đăng").length,fb=(d.queue||[]).filter(q=>q.status==="Đã hẹn trên Facebook").length;
  btn.title=`Đang tạm dừng mọi việc đăng${p.reason?" – "+p.reason:""}\nTừ ${p.at||""}${p.by?" ("+p.by+")":""}${p.until?`\nTự tiếp tục lúc ${new Date(p.until*1000).toLocaleString("vi-VN",{hour:"2-digit",minute:"2-digit",day:"2-digit",month:"2-digit"})}`:""}\n${wait} bài đang chờ giữ nguyên.${fb?`\n${fb} bài đã hẹn trên Facebook vẫn sẽ tự lên – vào Lịch đăng chọn và bấm Huỷ lịch nếu muốn dừng.`:""}`}
window.pauseToggle=async()=>{const p=(F.data||{}).pause||{};
  if(p.paused){if(!confirm("Tiếp tục đăng? Các bài chờ tới giờ sẽ được đăng/hẹn lại bình thường (bài đã quá giờ sẽ đăng ngay)."))return;pauseRender({...F.data,...await fbpost("pause",{on:false}).then(r=>({pause:r}))});loadFb();return}
  const fb=((F.data||{}).queue||[]).filter(q=>q.status==="Đã hẹn trên Facebook").length;
  if(!confirm("Tạm dừng MỌI việc đăng (đăng bài, hẹn lịch, Story)? Bài đang chờ được giữ nguyên, bấm 'Tiếp tục đăng' khi tài khoản ổn."))return;
  const reason=prompt("Lý do (không bắt buộc):","Tài khoản Facebook đang bị hạn chế")||"";
  const cancel_fb=fb>0&&confirm(`Có ${fb} bài ĐÃ HẸN trên Facebook – Facebook vẫn tự đăng các bài này dù app tạm dừng.\n\nHuỷ luôn lịch của ${fb} bài này trên Facebook? (OK = huỷ, Cancel = để nguyên)`);
  try{const r=await fbpost("pause",{on:true,reason,cancel_fb});
   if(r.cancelled)alert(`Đã tạm dừng. Huỷ lịch trên Facebook: ${r.cancelled.done}/${fb} bài.`+((r.cancelled.notes||[]).length?"\n\n"+r.cancelled.notes.slice(0,6).join("\n"):""));loadFb()}catch(e){}};
$("pausebtn").onclick=()=>pauseToggle();
function swRender(d){const now=d.now_full||"";const it=(d.queue||[]).filter(q=>q.status==="Đã duyệt – chờ đăng"&&q.fb_sched_fail&&q.scheduled_at);
  const el=$("swarn");if(!it.length||sessionStorage.getItem("sw_x")===String(it.length)){el.classList.add("hide");return}
  const ts=[...new Set(it.map(q=>q.scheduled_at.slice(11,16)+" "+q.scheduled_at.slice(8,10)+"/"+q.scheduled_at.slice(5,7)))].sort();
  el.innerHTML=`⚠ <b>${it.length} bài KHÔNG hẹn được trên Facebook</b> – app phải tự đăng, <b>cần mở máy + app</b> lúc ${esc(ts.slice(0,6).join(", "))}${ts.length>6?"…":""}.
   <span class="muted">Lý do: ${esc(it[0].fb_sched_fail.slice(0,120))}</span> <a href="#" onclick="sessionStorage.setItem('sw_x','${it.length}');$('swarn').classList.add('hide');return false" style="color:#ffd7d8;margin-left:6px">Ẩn</a>`;
  el.classList.remove("hide")}
const calRe=id=>{const m=$("calmodal");if(m&&m.innerHTML)calShow(id)};
window.fbStoryStop=async id=>{const r=await fbpost("items/story_stop",{ids:[id]});await loadFb();calRe(id);
  if(r.stopping)alert("Đang dừng. Phần đang gửi dở sẽ chạy nốt rồi dừng, thường Story sẽ không hiện lên Page. Nếu Facebook đã nhận xong trước đó thì Story vẫn lên.")};
window.fbHold=async id=>{if(!confirm("Dừng bài này? Bài chuyển về 'Chờ duyệt' và không tự đăng nữa."))return;await fbpost("items/bulk",{ids:[id],op:"unapprove"});await loadFb();calRe(id)};
window.fbStory=async id=>{const r=await fbpost("items/story",{ids:[id]});if(r&&r.error)alert(r.error);loadFb()};
function qItem(q){const id=esc(q.id),locked=q.status==="Đã đăng"||q.status==="Đã hẹn trên Facebook"||q.status==="Đang đăng"||q.status==="Đang viết nội dung";
 return `<div class="qi" data-id="${id}"><div>${locked?"":`<label class="chk" style="margin:0 0 6px;font-size:13px"><input type="checkbox" data-qs="${id}" ${F.qsel.has(q.id)?"checked":""}> Chọn bài này</label>`}<input id="qt_${id}" value="${esc(q.title)}" placeholder="Tiêu đề video" ${locked?"disabled":""}>
  <textarea id="qc_${id}" style="margin-top:6px" ${locked?"disabled":""}>${esc(q.caption)}</textarea>
  ${stepsHtml(q)}
  ${locked?"":`<div style="display:flex;gap:6px;align-items:center;margin-top:6px;flex-wrap:wrap"><span class="muted" style="font-size:12.5px">⏰ Hẹn giờ đăng</span>
   <input type="datetime-local" id="qd_${id}" value="${esc(dtl(q.scheduled_at))}" class="sm" style="width:auto;margin:0">
   <button class="ghost sm" style="width:auto;margin:0" onclick="fbSched('${id}')">${q.scheduled_at?"Đổi giờ":"Hẹn giờ & duyệt"}</button>
   ${q.scheduled_at?`<button class="ghost sm" style="width:auto;margin:0" onclick="fbSched('${id}',1)">Bỏ hẹn</button>`:""}</div>`}
  ${q.script?`<details style="margin-top:6px"><summary>🎬 Kịch bản theo cảnh (ChatGPT)</summary><div class="muted" style="white-space:pre-wrap;font-size:13px;margin-top:4px">${esc(q.script)}</div></details>`:""}</div>
  <div class="qside">${q.writer?`<div class="muted" style="font-size:12px">✍ ${esc(q.writer)}</div>`:""}<span class="st2 ${stc(q.status)}">${esc(q.status)}</span><div style="margin-top:6px"><b>${esc(q.page_name)}</b></div>
   <div class="muted" title="${esc(q.path)}">🎬 ${esc(q.file)}</div><div class="muted">Tạo ${esc(q.created)}${q.created_by?" · "+esc(q.created_by):""}</div>
   ${q.scheduled_at&&q.status==="Đã hẹn trên Facebook"?`<div style="margin-top:4px"><span class="badge">📅 Facebook tự đăng lúc ${esc(q.scheduled_at.slice(11))} · ${esc(q.scheduled_at.slice(8,10))}/${esc(q.scheduled_at.slice(5,7))} – tắt máy được</span></div>`:""}${q.scheduled_at&&q.status!=="Đã đăng"&&q.status!=="Đã hẹn trên Facebook"?`<div style="margin-top:4px"><span class="badge mid">⏰ Hẹn ${esc(q.scheduled_at.slice(11))} · ${esc(q.scheduled_at.slice(8,10))}/${esc(q.scheduled_at.slice(5,7))}</span></div>`:""}
   ${q.url?`<div><a href="${esc(q.url)}" target="_blank" rel="noopener">Xem bài đã đăng ↗</a></div>`:""}
   ${storyBox(q)}
   ${q.error?`<div class="${q.status==="Lỗi"?"LỖI":"muted"}" style="font-size:12px;margin-top:4px">${errHtml(q.error)}</div>`:""}
   ${locked?"":`<button onclick="fbItem('${id}',{approve:1})">${q.status.startsWith("Đã duyệt")?"Lưu sửa":"Duyệt"}</button>
   <button class="ghost" onclick="fbPub('${id}')">Đăng ngay</button><button class="ghost" onclick="fbRew('${id}')">ChatGPT viết lại</button>
   <button class="ghost" onclick="fbDel('${id}')">Xóa khỏi hàng chờ</button>`}</div></div>`}
const pv=(id,k)=>$(k+"_"+id);
window.fbSave=async id=>{await fbpost("page",{page_id:id,folder:pv(id,"pf").value.trim(),recursive:pv(id,"pr").checked,times:pv(id,"pt").value,
  per_run:+pv(id,"pn").value,auto_publish:pv(id,"pa").value==="1",style:pv(id,"ps").value,extra_text:pv(id,"pe").value,hashtags:pv(id,"ph").value,method:pv(id,"pm").value,post_type:pv(id,"py").value,caption_mode:pv(id,"pd").value,
  rights_ok:pv(id,"pk").checked});document.activeElement.blur();loadFb()};
window.fbPick=async id=>{const j=await fbpost("pick-folder",{initial:pv(id,"pf").value});if(j.folder)pv(id,"pf").value=j.folder;else alert("Chưa chọn thư mục – có thể dán đường dẫn vào ô.")};
window.fbPrep=async id=>{await fbSave(id);await fbpost("prepare",{page_id:id,count:+pv(id,"pc").value||1});loadFb()};
window.fbItem=async(id,extra)=>{await fbpost("item",{id,title:$("qt_"+id).value,caption:$("qc_"+id).value,...extra});document.activeElement.blur();loadFb()};
window.fbPub=async id=>{if(!confirm("Đăng video này lên Page ngay?"))return;await fbpost("item",{id,title:$("qt_"+id).value,caption:$("qc_"+id).value});await fbpost("publish",{id});loadFb()};
window.fbSched=async(id,clear)=>{const v=clear?"":$("qd_"+id).value;if(!clear&&!v){alert("Chọn ngày giờ đăng trước");return}
  await fbpost("item",{id,title:$("qt_"+id).value,caption:$("qc_"+id).value});await fbpost("items/schedule",{ids:[id],start:v,approve:!clear});loadFb()};
window.fbRew=async id=>{await fbpost("item/rewrite",{id});loadFb()};
window.fbDel=async id=>{if(!confirm("Xóa bài này khỏi hàng chờ? (video trong thư mục vẫn giữ nguyên)"))return;await fbpost("item/delete",{id});loadFb()};
window.fbRescan=async id=>{const j=await fbpost("rescan",{account_id:id});
  alert(j.background?"Đang quét Page bằng Google Chrome (1–3 phút với nhiều Page). Kết quả hiện ngay dưới tên tài khoản và ở Tiến trình → Hoạt động.":`Đã quét: ${j.pages} Page (${j.new_pages} Page mới)`);loadFb()};
window.fbDelAcc=async id=>{if(!confirm("Xóa tài khoản này khỏi app? (cài đặt thư mục của các Page được giữ lại)"))return;await fbpost("account/delete",{account_id:id});loadFb()};
$("qlist").addEventListener("change",e=>{const id=e.target.dataset.qs;if(!id)return;e.target.checked?F.qsel.add(id):F.qsel.delete(id);renderFb()});
const qVisible=()=>F.data.queue.filter(x=>(!F.qf||x.status===F.qf)&&!["Đã đăng","Đang đăng","Đang viết nội dung","Đã hẹn trên Facebook"].includes(x.status));
$("qb_all").onchange=e=>{qVisible().forEach(x=>e.target.checked?F.qsel.add(x.id):F.qsel.delete(x.id));renderFb()};
async function qBulk(op,ids,msg,empty){if(!ids.length){alert(empty||"Chưa chọn bài nào – tick ô 'Chọn bài này' hoặc 'Chọn tất cả'");return}
  if(op==="unapprove"){const pend=ids.filter(i=>(F.data.queue.find(x=>x.id===i)||{}).status==="Chờ duyệt").length;
   if(pend===ids.length){alert(`${pend} bài đã chọn đều đang "Chờ duyệt" – chưa được duyệt nên sẽ KHÔNG bị đăng, không cần huỷ.\nMuốn bỏ hẳn thì bấm "🗑 Xoá khỏi hàng chờ đã chọn".`);return}}
  if(!confirm(msg.replace("{n}",ids.length)))return;const j=await fbpost("items/bulk",{ids,op});ids.forEach(i=>F.qsel.delete(i));
  alert(`Xong ${j.done} bài`+(j.skipped?` · bỏ qua ${j.skipped} bài đang đăng/đã đăng`:""));loadFb()}
$("qb_unap").onclick=()=>qBulk("unapprove",[...F.qsel],"Không duyệt {n} bài đã chọn? Bài chuyển về 'Chờ duyệt' và sẽ KHÔNG được đăng.");
// ---- Khung giờ đăng (áp dụng cho nhiều Page)
const QS={times:(()=>{try{return JSON.parse(localStorage.getItem("mkt_slots")||"null")}catch(e){return null}})()||["08:00","11:00","14:00","17:00","20:00"]};
const qsSave=()=>{try{localStorage.setItem("mkt_slots",JSON.stringify(QS.times))}catch(e){}};
function qsRender(){$("qs_times").innerHTML=QS.times.map((t,i)=>`<span class="tslot"><span class="muted" style="font-size:11px">${i+1}</span><input type="time" value="${t}" onchange="QS.times[${i}]=this.value;qsSave()"><b title="Bỏ khung này" onclick="QS.times.splice(${i},1);qsSave();qsRender()">✕</b></span>`).join("")}
$("qs_add").onclick=()=>{const last=QS.times[QS.times.length-1]||"08:00";const [h,m]=last.split(":").map(Number);QS.times.push(`${String(Math.min(23,h+1)).padStart(2,"0")}:${String(m).padStart(2,"0")}`);qsSave();qsRender()};
$("qs_tpl").onchange=e=>{if(e.target.value){QS.times=e.target.value.split(",");qsSave();qsRender()}e.target.value=""};
(()=>{const d=new Date(Date.now()-new Date().getTimezoneOffset()*60000);$("qs_day").value=d.toISOString().slice(0,10);qsRender()})();
function qsScopes(){const d=F.data;if(!d)return;const cur=$("qs_scope").value;const open=d.queue.filter(x=>!["Đã đăng","Đang đăng","Đang viết nội dung","Đã hẹn trên Facebook"].includes(x.status));
  const byPage={};open.forEach(x=>{(byPage[x.page_id]=byPage[x.page_id]||[]).push(x)});
  const grp={};d.pages.forEach(p=>{if(p.group&&byPage[p.id])(grp[p.group]=grp[p.group]||[]).push(...byPage[p.id])});
  $("qs_scope").innerHTML=`<option value="sel">Áp dụng cho: các bài đã tick (${F.qsel.size})</option><option value="all">Tất cả bài chưa đăng (${open.length} bài · ${Object.keys(byPage).length} Page)</option>`
   +Object.entries(grp).map(([g,a])=>`<option value="g:${esc(g)}">Nhóm ${esc(g)} (${a.length} bài)</option>`).join("");
  if([...$("qs_scope").options].some(o=>o.value===cur))$("qs_scope").value=cur}
$("qs_go").onclick=async()=>{const d=F.data,sc=$("qs_scope").value;const open=d.queue.filter(x=>!["Đã đăng","Đang đăng","Đang viết nội dung","Đã hẹn trên Facebook"].includes(x.status));
  let ids=sc==="sel"?[...F.qsel]:sc==="all"?open.map(x=>x.id):open.filter(x=>(d.pages.find(p=>p.id===x.page_id)||{}).group===sc.slice(2)).map(x=>x.id);
  if(!ids.length){alert("Chưa có bài nào – tick bài hoặc chọn 'Tất cả bài chưa đăng' / một nhóm");return}
  const times=QS.times.filter(Boolean);if(!times.length){alert("Thêm ít nhất 1 khung giờ");return}const day=$("qs_day").value;if(!day){alert("Chọn ngày");return}
  const np=new Set(d.queue.filter(x=>ids.includes(x.id)).map(x=>x.page_id)).size;
  if(!confirm(`Áp dụng ${times.length} khung giờ (${times.join(", ")}) ngày ${day.split("-").reverse().join("/")} cho ${ids.length} bài của ${np} Page?\nMỗi Page: video 1 → ${times[0]}, video 2 → ${times[1]||times[0]}…`))return;
  const r=await post("/api/fb/items/slots",{ids,day,times,next_day:$("qs_next").checked});const j=await r.json().catch(()=>({}));
  if(!r.ok){alert(j.error||"Lỗi");return}ids.forEach(i=>F.qsel.delete(i));
  alert(`Đã hẹn giờ ${j.done} bài cho ${j.pages} Page theo khung ${j.times.join(", ")}`+(j.skipped?`\n${j.skipped} bài dư (nhiều hơn số khung) chưa được hẹn.`:"")+"\nApp sẽ tải lên và đặt lịch trên Facebook ngay (theo dõi ở Tiến trình).");loadFb()};
$("qb_ap").onclick=()=>qBulk("approve",[...F.qsel],"Duyệt {n} bài đã chọn?");
$("qb_del").onclick=()=>qBulk("delete",[...F.qsel],"Xoá {n} bài đã chọn khỏi hàng chờ? (video trong thư mục vẫn giữ nguyên)");
$("qb_cancel").onclick=()=>qBulk("unapprove",F.data.queue.filter(x=>x.status.startsWith("Đã duyệt")).map(x=>x.id),"Huỷ đăng tất cả {n} bài đã duyệt? Các bài chuyển về 'Chờ duyệt'. Bài đang đăng dở (nếu có) vẫn đăng xong.",
  "Không có bài nào đang \"Đã duyệt\" nên không có gì bị đăng – không cần huỷ.\nCác bài \"Chờ duyệt\" chỉ được đăng khi anh bấm Duyệt hoặc Đăng ngay.");
$("fb_pubAll").onclick=async()=>{const n=F.data.queue.filter(q=>q.status.startsWith("Đã duyệt")).length;if(!n){alert("Chưa có bài nào đã duyệt");return}
  if(!confirm(`Đăng ${n} bài đã duyệt lên Page? (mỗi bài cách nhau khoảng 20 giây)`))return;await fbpost("publish",{});loadFb()};
$("fb_nodup").onchange=()=>fbpost("settings",{no_cross_page_dupes:$("fb_nodup").checked});
$("fb_conn").onclick=async()=>{$("fb_connmsg").textContent="Đang kết nối…";
  try{const j=await fbpost("connect",{app_id:$("fb_app").value,app_secret:$("fb_sec").value,token:$("fb_tok").value});
   $("fb_sec").value="";$("fb_tok").value="";
   $("fb_connmsg").innerHTML=`✓ Đã kết nối <b>${esc(j.account)}</b>: ${j.pages} Page (${j.new_pages} mới)`+(j.cannot_post.length?`<br><span class="LỖI">Không có quyền đăng: ${j.cannot_post.map(esc).join(", ")}</span>`:"");loadFb()}
  catch(e){$("fb_connmsg").innerHTML=`<span class="LỖI">${esc(e.message)}</span>`}};
// ---------------- Giống ReelHub: Acc FB, Quản lý Page, Nhân sự, Post bài, Tiến trình
const ini=n=>esc((n||"?").trim().slice(0,1).toUpperCase());
const av=p=>p.picture?`<img class="pav" src="${esc(p.picture)}" referrerpolicy="no-referrer">`:`<span class="pav">${ini(p.name)}</span>`;
const TASKVI={CREATE_CONTENT:"Tạo nội dung",MANAGE:"Quản lý",MODERATE:"Kiểm duyệt",MESSAGING:"Nhắn tin",ADVERTISE:"Quảng cáo",ANALYZE:"Phân tích",VIEW_MONETIZATION_INSIGHTS:"Xem kiếm tiền",PROFILE_PLUS_FULL_CONTROL:"Toàn quyền"};
const canLbl=p=>{const t=(p.tasks||[]).map(x=>TASKVI[x]||x).join(", ");
  if(p.stale)return '<span class="tag t-unk" title="Lần quét gần nhất không còn thấy Page này trong tài khoản">Không còn thấy</span>';
  if(p.post_ok_manual&&p.access==="none")return '<span class="tag t-ok" title="Bạn đã tự xác nhận đăng được">Được</span><br><small class="muted">tự xác nhận</small>';
  if(p.access==="business")return `<span class="tag t-ok" title="Quyền đăng qua doanh nghiệp ${esc(p.business||"")}">Được</span><br><small class="muted">qua DN ${esc(p.business||"")}</small>`;
  if(p.access==="unknown")return '<span class="tag t-unk" title="Facebook không trả về quyền chi tiết của Page này. Vẫn đăng bình thường; nếu thật sự thiếu quyền, lúc đăng sẽ báo lỗi.">Chưa rõ</span><br><small class="muted">vẫn đăng được</small>';
  if(p.access==="none"||!p.can_post)return `<span class="tag t-no" title="Vai trò hiện có: ${esc(t||"không có")} – cần quyền Tạo nội dung">Thiếu quyền</span><br><small class="muted">${esc(t||"không có vai trò")}</small>`;
  return '<span class="tag t-ok">Được</span>'};
const typeLbl=t=>t==="video"?"Video bài viết":"Reels";
const methodLbl=(m,t)=>m==="browser"?`<span class="tag t-br">${typeLbl(t)} · trình duyệt</span>`:`<span class="tag">${typeLbl(t)} · API</span>`;
const opt=(v,l,cur)=>`<option value="${esc(v)}" ${String(cur)===String(v)?"selected":""}>${esc(l)}</option>`;
function staffOpts(d,cur,empty){return opt("",empty||"— chưa gán —",cur||"")+d.staff.map(n=>opt(n,n,cur)).join("")+(cur&&!d.staff.includes(cur)?opt(cur,cur,cur):"")}
function fillSelects(d){
  const g=opt("","Mọi nhóm")+d.groups.map(x=>opt(x,x)).join("")+opt("__none","(chưa có nhóm)");
  const w=opt("","Mọi người quản lý")+d.staff.map(x=>opt(x,x)).join("");
  for(const id of ["mg_g","rp_g","st_g","sc_g"]){const el=$(id);const v=el.value;el.innerHTML=g;el.value=v}
  for(const id of ["mg_who","rp_who"]){const el=$(id);const v=el.value;el.innerHTML=w;el.value=v}
  const f=$("bk_field").value,bv=$("bk_val"),old=bv.value;
  bv.innerHTML=f==="group"?opt("","(bỏ nhóm)")+d.groups.map(x=>opt(x,x)).join(""):
   ["poster","owner","payout"].includes(f)?staffOpts(d,""):
   f==="method"?opt("browser","Trình duyệt (Google Chrome)")+opt("api","API chính thức"):
   f==="post_type"?opt("reel","Reels")+opt("video","Video dạng bài viết"):
   f==="caption_mode"?opt("original","Giữ tiêu đề + hashtag gốc")+opt("ai","AI xem video và viết mô tả"):
   f==="post_ok_manual"?opt("1","Đăng được (app báo sai)")+opt("0","Theo kết quả quét"):
   f==="monetized_manual"?opt("1","Đang bật kiếm tiền")+opt("0","Không bật kiếm tiền")+opt("auto","Theo kết quả kiểm tra"):
   opt("1","Bật")+opt("0","Tắt");if([...bv.options].some(o=>o.value===old))bv.value=old;}
function pageFilter(d,q,g,who){q=(q||"").toLowerCase();
  return d.pages.filter(p=>(!q||(p.name+" "+p.id+" "+(p.note||"")).toLowerCase().includes(q))&&(!g||(g==="__none"?!p.group:p.group===g))&&
   (!who||[p.owner,p.payout,p.poster].includes(who)))}
// Acc FB
function renderAcc(d){
  $("brmiss").classList.toggle("hide",!d.browser.missing);$("brmiss").textContent=d.browser.missing||"";
  if(!d.accounts.length){$("acclist").innerHTML='<div class="muted">Chưa có tài khoản nào. Bấm "＋ Thêm tài khoản Facebook" rồi đăng nhập trong cửa sổ trình duyệt vừa mở.</div>';return}
  $("acclist").innerHTML=d.accounts.map(a=>{const pages=d.pages.filter(p=>p.browser_account===a.id||p.account_id===a.id);
   return `<div class="accbox"><div class="acch"><span class="dot"></span><span class="pav">${ini(a.name)}</span><b>${esc(a.name)}</b>
   <span class="muted">UID ${esc(a.id)}</span>${a.browser?'<span class="tag t-br">Trình duyệt</span>':""}${a.api?'<span class="tag">API</span>':""}
   <span class="muted">· quản lý <b>${a.pages}</b> Page · ${esc(a.updated||"")}</span>
   ${a.last_scan?`<div class="muted" style="flex-basis:100%;font-size:12px;margin-left:46px">Lần quét gần nhất: ${esc(a.last_scan)}</div>`:""}
   ${a.check_state?`<span class="badge ${a.check_state==="ok"?"":"bad"}" title="Kiểm tra lúc ${esc(a.checked||"")}">${a.check_state==="ok"?"Đã đăng nhập":a.check_state==="checkpoint"?"Bị checkpoint":"Đã đăng xuất"}</span>`:""}
   <span class="acts">${a.browser?`<button class="sm" onclick="brOpen('${esc(a.id)}')">🖥 Trình duyệt trong app</button><button class="ghost sm" onclick="brCheck('${esc(a.id)}')">Kiểm tra lại tài khoản</button><button class="ghost sm" onclick="brShow('${esc(a.id)}')">Mở cửa sổ Chrome</button><button class="ghost sm" onclick="brRelogin('${esc(a.id)}')">Đăng nhập lại</button>`:""}
   <button class="ghost sm" onclick="fbRescan('${esc(a.id)}')">Quét lại Page</button><button class="ghost sm" onclick="fbDelAcc('${esc(a.id)}')">Xóa</button></span></div>
   <div class="tbl"><table><thead><tr><th>Page</th><th>Nhóm</th><th>Đăng bài</th><th>Cách đăng</th><th>Lần quét</th></tr></thead><tbody>${pages.slice(0,300).map(p=>`<tr>
    <td><div class="pcell">${av(p)}<span>${esc(p.name)}<br><small class="muted">ID ${esc(p.id)}</small></span></div></td><td>${esc(p.group||"—")}</td>
    <td>${canLbl(p)}</td><td>${methodLbl(p.method,p.post_type)}</td><td class="muted">${esc(p.scanned||"")}</td></tr>`).join("")}</tbody></table></div></div>`}).join("");}
// ---------------- Trình duyệt trong app (xem & thao tác Chrome của từng tài khoản)
F.bv={acc:"",timer:null,stimer:null,keys:"",ktimer:null,wheel:0,wtimer:null};
const bvPost=async(a,b)=>{const r=await post("/api/fb/view/"+a,{account_id:F.bv.acc,...b});const j=await r.json().catch(()=>({}));if(!r.ok)bvNote(j.error||"Lỗi");return j};
const bvNote=t=>{const o=$("bv_ov");if(o){o.style.display=t?"flex":"none";o.textContent=t||""}};
function bvState(j){if(!j||!$("bv_badge"))return;const b=$("bv_badge");b.className="badge"+(j.logged_in?"":" bad");b.textContent=j.logged_in?"Đã đăng nhập":"Chưa đăng nhập";
  if(document.activeElement!==$("bv_url"))$("bv_url").value=j.url||"";
  $("bv_busy").textContent=j.busy&&!/^(Thao tác|Xem trình)/.test(j.busy)?"⟳ "+j.busy+" – đang xem trực tiếp, tạm khoá thao tác":""}
function bvFrame(){if(!F.bv.acc)return;const img=$("bv_img");if(!img)return;
  const n=new Image();n.onload=()=>{img.src=n.src;bvNote("");F.bv.timer=setTimeout(bvFrame,700)};n.onerror=()=>{F.bv.timer=setTimeout(bvFrame,1500)};
  n.src=`/api/fb/view/frame?acc=${encodeURIComponent(F.bv.acc)}&t=${Date.now()}`}
async function bvPoll(){if(!F.bv.acc)return;try{bvState(await bvPost("state",{}))}catch(e){}F.bv.stimer=setTimeout(bvPoll,2500)}
window.brOpen=async acc=>{if(!acc){alert("Page này chưa gắn tài khoản trình duyệt");return}
  if(F.bv.acc&&F.bv.acc!==acc)await bvClose(true);nav("acc");F.bv.acc=acc;const a=F.data.accounts.find(x=>x.id===acc)||{};
  $("brview").innerHTML=`<div class="brv"><div class="bar2"><b>🖥 ${esc(a.name||acc)}</b><span id="bv_badge" class="badge mid">Đang mở…</span>
   <button class="ghost sm" title="Lùi" onclick="bvAct('back')">←</button><button class="ghost sm" title="Tới" onclick="bvAct('forward')">→</button>
   <button class="ghost sm" title="Tải lại" onclick="bvAct('reload')">⟳</button><button class="ghost sm" title="Trang chủ Facebook" onclick="bvAct('home')">⌂</button>
   <input id="bv_url" placeholder="Địa chỉ trang – Enter để mở" onkeydown="if(event.key==='Enter')bvAct('goto',{url:this.value})">
   <button class="ghost sm" onclick="brCheck(F.bv.acc)">Kiểm tra lại tài khoản</button><button class="ghost sm" onclick="bvAct('reload')">Làm mới</button>
   <button class="ghost sm" onclick="bvAct('goto',{url:'https://business.facebook.com/latest/home'})">Business Suite</button>
   <button class="ghost sm" onclick="brRelogin(F.bv.acc)">Đăng nhập lại</button><button class="ghost sm" onclick="bvClose()">Ẩn trình duyệt</button></div>
   <div id="bv_busy" class="muted" style="padding:4px 10px;font-size:12.5px"></div>
   <div class="scr" id="bv_scr" tabindex="0"><img id="bv_img" draggable="false" alt=""><div class="ov" id="bv_ov">Đang mở Google Chrome của tài khoản…</div></div>
   <div class="muted" style="padding:6px 10px;font-size:12px">Bấm vào hình để click · lăn chuột để cuộn · bấm vào hình rồi gõ phím để nhập chữ (Enter, Xoá, Tab, mũi tên đều dùng được).
   Chrome chạy ẩn với đúng tài khoản này; khi app đang đăng bài, khung này hiện trực tiếp từng bước đăng. Đăng nhập/mã 2FA: bấm <b>Đăng nhập lại</b> (mở cửa sổ Chrome thật).</div></div>`;
  const scr=$("bv_scr"),img=$("bv_img");
  const xy=e=>{const r=img.getBoundingClientRect();return{x:(e.clientX-r.left)/r.width*(img.naturalWidth||1366),y:(e.clientY-r.top)/r.height*(img.naturalHeight||960)}};
  scr.onclick=e=>{scr.focus();bvFlushKeys();bvAct("click",xy(e),true)};
  scr.onwheel=e=>{e.preventDefault();F.bv.wheel+=e.deltaY;clearTimeout(F.bv.wtimer);const p=xy(e);
    F.bv.wtimer=setTimeout(()=>{const dy=F.bv.wheel;F.bv.wheel=0;bvAct("scroll",{...p,dy},true)},120)};
  scr.onkeydown=e=>{if(e.ctrlKey||e.metaKey||e.altKey)return;e.preventDefault();
    if(e.key.length===1){F.bv.keys+=e.key;clearTimeout(F.bv.ktimer);F.bv.ktimer=setTimeout(bvFlushKeys,350);return}
    const map={Enter:"Enter",Backspace:"Backspace",Tab:"Tab",Escape:"Escape",Delete:"Delete",ArrowUp:"ArrowUp",ArrowDown:"ArrowDown",ArrowLeft:"ArrowLeft",ArrowRight:"ArrowRight",PageDown:"PageDown",PageUp:"PageUp",Home:"Home",End:"End"};
    if(map[e.key]){bvFlushKeys();bvAct("key",{key:map[e.key]},true)}};
  try{bvState(await bvPost("open",{}))}catch(e){}clearTimeout(F.bv.timer);clearTimeout(F.bv.stimer);bvFrame();bvPoll()};
function bvFlushKeys(){if(!F.bv.keys)return;const t=F.bv.keys;F.bv.keys="";bvAct("type",{text:t},true)}
window.bvAct=async(act,extra,quiet)=>{if(!quiet)bvNote("Đang tải…");const j=await bvPost("act",{act,...(extra||{})});bvState(j);if(!quiet)setTimeout(()=>bvNote(""),400)};
window.bvClose=async keep=>{const acc=F.bv.acc;F.bv.acc="";clearTimeout(F.bv.timer);clearTimeout(F.bv.stimer);$("brview").innerHTML="";
  if(acc)await post("/api/fb/view/close",{account_id:acc})};
window.brCheck=async acc=>{const r=await post("/api/fb/account/check",{account_id:acc});const j=await r.json().catch(()=>({}));
  if(!r.ok){alert(j.error||"Không kiểm tra được");return}
  alert(j.state==="ok"?"✅ Tài khoản vẫn đăng nhập bình thường.":j.state==="checkpoint"?"⚠ Facebook đang yêu cầu xác minh (checkpoint). Bấm 'Mở cửa sổ Chrome' để xử lý.":"⚠ Tài khoản đã bị đăng xuất. Bấm 'Đăng nhập lại'.");loadFb()};
window.brShow=async id=>{await fbpost("browser/show",{account_id:id});alert("Đã mở trang trong TAB MỚI của cửa sổ Chrome của tài khoản này (mỗi tài khoản chỉ 1 cửa sổ). Việc đăng bài vẫn chạy bình thường – mỗi bài mở 1 tab mới trong chính cửa sổ đó, xong tự đóng tab.")};
window.brRelogin=async id=>{await fbpost("browser/relogin",{account_id:id});alert("Đã mở cửa sổ đăng nhập. Đăng nhập đúng tài khoản này, app tự nhận khi xong.");loadFb()};
$("br_add").onclick=async()=>{await fbpost("browser/add",{});alert("Đã mở cửa sổ Google Chrome. Hãy đăng nhập Facebook trong cửa sổ đó (có thể cần mã 2FA). App tự nhận và quét Page khi bạn đăng nhập xong – không cần đóng cửa sổ.");loadFb()};
// Quản lý Page
F.sel=new Set();
function renderMgr(d){const rows=pageFilter(d,$("mg_q").value,$("mg_g").value,$("mg_who").value);
  $("mg_count").textContent=`${rows.length} / ${d.pages.length} Page`;$("mg_sel").textContent=`${F.sel.size} Page đã chọn`;
  if(document.activeElement&&document.activeElement.closest("#mg_rows"))return;
  $("mg_rows").innerHTML=rows.map(p=>`<tr><td><input type="checkbox" data-pid="${esc(p.id)}" ${F.sel.has(p.id)?"checked":""}></td>
   <td><div class="pcell">${av(p)}<span>${esc(p.name)}<br><small class="muted">ID ${esc(p.id)}${p.account_name?" · "+esc(p.account_name):""}</small></span></div></td>
   <td>${esc(p.group||"—")}</td><td>${canLbl(p)}${p.enabled?"":'<span class="tag">Tắt</span>'}${monTag(p)?"<br>"+monTag(p):""}</td>
   <td>${methodLbl(p.method,p.post_type)}<br><small class="muted">${p.caption_mode==="original"?"Mô tả gốc":"ChatGPT viết kịch bản"}</small></td>
   <td class="muted" style="max-width:260px;word-break:break-all">${p.src_folder?esc(p.src_note?"📅 "+p.src_note:p.src_folder)+`<br><small>${p.new} mới / ${p.videos} video</small>`:esc(p.src_note||"(chưa có)")}${p.rights_eff?"":'<br><small class="BỎ">chưa xác nhận quyền</small>'}</td>
   <td class="num">${p.posted_today}</td><td>${esc(p.poster||"—")}</td>
   <td><input class="sm" style="width:150px" value="${esc(p.note||"")}" onchange="fbpost('bulk',{page_ids:['${esc(p.id)}'],fields:{note:this.value}})" placeholder="ghi chú"></td></tr>`).join("")||'<tr><td colspan="9" class="muted">Không có Page phù hợp.</td></tr>';}
$("mg_rows").addEventListener("change",e=>{const id=e.target.dataset.pid;if(!id)return;e.target.checked?F.sel.add(id):F.sel.delete(id);$("mg_sel").textContent=`${F.sel.size} Page đã chọn`});
$("mg_all").onchange=()=>{const rows=pageFilter(F.data,$("mg_q").value,$("mg_g").value,$("mg_who").value);rows.forEach(p=>$("mg_all").checked?F.sel.add(p.id):F.sel.delete(p.id));renderMgr(F.data)};
for(const id of ["mg_q","mg_g","mg_who"])$(id).addEventListener("input",()=>renderMgr(F.data));
$("bk_field").onchange=()=>fillSelects(F.data);
$("bk_go").onclick=async()=>{if(!F.sel.size){alert("Tick chọn Page trước");return}const f=$("bk_field").value;let v=$("bk_val").value;
  if(f==="enabled"||f==="rights_ok"||f==="post_ok_manual")v=v==="1";
  if(f==="monetized_manual")v=v==="auto"?"auto":v==="1";
  if(f==="rights_ok"&&v&&!confirm(`Xác nhận bạn có quyền đăng các video trong thư mục của ${F.sel.size} Page này (video tự quay hoặc được chủ sở hữu cho phép)?`))return;
  const j=await fbpost("bulk",{page_ids:[...F.sel],fields:{[f]:v}});loadFb();alert(`Đã cập nhật ${j.updated} Page`)};
$("bk_dirs").onclick=async()=>{if(!F.sel.size){alert("Tick chọn Page trước");return}
  let root=$("rp_root").value||F.data.settings.root_folder||"";if(!root){const j=await fbpost("pick-folder",{});root=j.folder}
  if(!root)return;const j=await fbpost("folders",{page_ids:[...F.sel],root});alert(`Đã tạo/gán ${j.created} thư mục trong ${root}`);loadFb()};
F.grp="";F.gsel=new Set();
function renderGroups(d,force){
  if(F.grp&&!d.groups.includes(F.grp))F.grp="";
  const none=d.pages.filter(p=>!p.group).length;
  $("gr_list").innerHTML=d.groups.map(g=>`<div class="gitem ${g===F.grp?"on":""}" onclick="F.grp='${esc(g)}';F.gsel.clear();renderGroups(F.data,1)"><b>${esc(g)}</b><span class="muted">${d.pages.filter(p=>p.group===g).length} Page</span></div>`).join("")
   +`<div class="muted" style="margin-top:10px">${none} Page chưa thuộc nhóm nào</div>`;
  if(!F.grp){$("gr_detail").innerHTML='<div class="muted">'+(d.groups.length?"Chọn một nhóm bên trái để xem và thêm Page.":"Tạo nhóm đầu tiên ở bên trái.")+'</div>';return}
  if(!force&&document.activeElement&&document.activeElement.closest("#gr_detail"))return;   // đang thao tác → không vẽ lại khi tự làm mới
  const inG=d.pages.filter(p=>p.group===F.grp),q=($("gr_q")||{}).value||"",onlyFree=($("gr_free")||{}).checked;
  const cand=d.pages.filter(p=>p.group!==F.grp&&(!onlyFree||!p.group)&&(!q||(p.name+" "+p.id).toLowerCase().includes(q.toLowerCase())));
  F.gcand=cand.map(p=>p.id);
  $("gr_detail").innerHTML=`<div class="frow" style="margin-top:0"><h2 style="margin:0">${esc(F.grp)}</h2><span class="muted">${inG.length} Page</span>
    <button class="ghost sm" style="width:auto;margin:0 0 0 auto;padding:5px 12px" onclick="grRename()">Đổi tên</button>
    <button class="ghost sm" style="width:auto;margin:0;padding:5px 12px" onclick="grDel()">Xóa nhóm</button></div>
   <div class="ag" style="margin-top:12px">
    <div><b>Page trong nhóm</b><div class="glist">${inG.map(p=>`<div class="grow">${av(p)}<span>${esc(p.name)}</span><a onclick="grSet(['${esc(p.id)}'],'')" title="Bỏ khỏi nhóm">✕</a></div>`).join("")||'<div class="muted" style="padding:10px">Chưa có Page nào.</div>'}</div></div>
    <div><b>Thêm Page vào nhóm</b>
     <div class="frow" style="margin-top:6px"><input id="gr_q" placeholder="Tìm Page…" value="${esc(q)}" oninput="renderGroups(F.data,1)" style="max-width:220px">
      <label class="chk" style="margin:0"><input type="checkbox" id="gr_free" ${onlyFree?"checked":""} onchange="renderGroups(F.data,1)"> Chỉ Page chưa có nhóm</label></div>
     <div class="frow" style="margin-top:6px"><a onclick="F.gcand.forEach(i=>F.gsel.add(i));renderGroups(F.data,1)">Chọn tất cả (${cand.length})</a>
      <a onclick="F.gsel.clear();renderGroups(F.data,1)">Bỏ chọn</a>
      <button class="sm" style="width:auto;margin:0 0 0 auto;padding:6px 14px" onclick="grSet(F.gcand.filter(i=>F.gsel.has(i)),F.grp)">Thêm ${cand.filter(p=>F.gsel.has(p.id)).length} Page vào nhóm</button></div>
     <div class="glist">${cand.slice(0,400).map(p=>`<label class="grow">${`<input type="checkbox" ${F.gsel.has(p.id)?"checked":""} onchange="this.checked?F.gsel.add('${esc(p.id)}'):F.gsel.delete('${esc(p.id)}');renderGroups(F.data,1)">`}${av(p)}<span>${esc(p.name)}${p.group?`<br><small class="muted">đang ở nhóm ${esc(p.group)}</small>`:""}</span></label>`).join("")||'<div class="muted" style="padding:10px">Không còn Page phù hợp.</div>'}</div></div>
   </div>`;
  const gq=$("gr_q");if((document.activeElement===document.body||!document.activeElement)&&q){gq.focus();gq.setSelectionRange(q.length,q.length)}}
window.grSet=async(ids,g)=>{if(!ids.length){alert("Chọn Page trước");return}await fbpost("bulk",{page_ids:ids,fields:{group:g}});F.gsel.clear();await loadFb()};
window.grRename=async()=>{const n=prompt("Tên mới cho nhóm",F.grp);if(!n||n===F.grp)return;await fbpost("group/rename",{name:F.grp,new:n});F.grp=n;loadFb()};
window.grDel=async()=>{if(!confirm(`Xóa nhóm "${F.grp}"? Các Page trong nhóm vẫn giữ nguyên, chỉ không còn thuộc nhóm.`))return;await fbpost("group/delete",{name:F.grp});F.grp="";loadFb()};
$("gr_add").onclick=async()=>{const n=$("gr_new").value.trim();if(!n)return;await fbpost("group/add",{name:n});$("gr_new").value="";F.grp=n;loadFb()};
// Nhân sự
function renderStaff(d){const m=F.staffMode||"assign";
  $("st_assign").classList.toggle("hide",m!=="assign");$("st_people").classList.toggle("hide",m!=="people");$("st_kpi").classList.toggle("hide",m!=="kpi");
  $("st_title").textContent={assign:"Phân việc theo Page",people:"Nhân sự",kpi:"KPI theo người post"}[m];
  if(m==="assign"&&!(document.activeElement&&document.activeElement.closest("#st_rows"))){
   const rows=pageFilter(d,$("st_q").value,$("st_g").value,"");
   $("st_rows").innerHTML=rows.map(p=>`<tr><td><div class="pcell">${av(p)}<span>${esc(p.name)}<br><small class="muted">${esc(p.id)}</small></span></div></td><td>${esc(p.group||"—")}</td><td>${esc(p.account_name||"—")}</td>
    ${["owner","payout","poster"].map(k=>`<td><select class="sm" onchange="fbpost('bulk',{page_ids:['${esc(p.id)}'],fields:{${k}:this.value}}).then(loadFb)">${staffOpts(d,p[k])}</select></td>`).join("")}</tr>`).join("")}
  if(m==="people")$("st_list").innerHTML=d.staff.map(n=>`<div class="frow" style="margin-top:6px"><span class="pav">${ini(n)}</span><b>${esc(n)}</b>
    <span class="muted">chủ sở hữu ${d.pages.filter(p=>p.owner===n).length} · cầm payout ${d.pages.filter(p=>p.payout===n).length} · người post ${d.pages.filter(p=>p.poster===n).length} Page</span>
    <a href="#" onclick="if(confirm('Xóa ${esc(n)} khỏi danh sách?'))fbpost('staff/delete',{name:'${esc(n)}'}).then(loadFb);return false">xóa</a></div>`).join("")||'<div class="muted">Chưa có nhân sự.</div>';
  if(m==="kpi")$("kpi_rows").innerHTML=d.kpi.map(k=>`<tr><td><b>${esc(k.name)}</b></td><td class="num">${k.today}</td><td class="num">${k.month}</td><td class="num">${k.total}</td><td class="num">${k.pages}</td></tr>`).join("")||'<tr><td colspan="5" class="muted">Chưa có bài đăng nào.</td></tr>';}
for(const id of ["st_q","st_g"])$(id).addEventListener("input",()=>renderStaff(F.data));
$("st_add").onclick=async()=>{const n=$("st_new").value.trim();if(!n)return;await fbpost("staff/add",{name:n});$("st_new").value="";loadFb()};
// Post bài – Tạo Reels
F.rp=new Set();
function rpRows(d){let rows=pageFilter(d,$("rp_q").value,$("rp_g").value,$("rp_who").value);if($("rp_hide").checked)rows=rows.filter(p=>p.rights_eff);
  if(d.settings.hide_monetized!==false)rows=rows.filter(p=>!isMon(p));
  if($("rp_onlysel")&&$("rp_onlysel").checked)rows=rows.filter(p=>F.rp.has(p.id));
  const so=$("rp_sort")?$("rp_sort").value:"new";rows=[...rows];
  if(so==="new")rows.sort((a,b)=>(b.new||0)-(a.new||0)||a.name.localeCompare(b.name));
  else if(so==="few")rows.sort((a,b)=>(a.posted_today||0)-(b.posted_today||0)||(b.new||0)-(a.new||0));
  else rows.sort((a,b)=>a.name.localeCompare(b.name));
  return rows}
function renderDaily(d){const S=d.settings;if(document.activeElement&&document.activeElement.closest(".daily"))return;
  $("dy_on").checked=!!S.daily_on;if(!S.daily_root&&S.root_folder)S.daily_root=S.root_folder;$("dy_all").checked=S.daily_all_pages!==false;$("dy_root").value=S.daily_root||"";$("dy_rights").checked=!!S.daily_rights_ok;
  $("rp_rootrow").style.opacity=S.daily_on?.45:1;
  const ds=d.daily||{};
  if(S.daily_on&&S.daily_all_pages!==false&&ds.videos&&!F.perTouched)$("rp_per").value=Math.min(20,ds.videos);
  $("dy_status").innerHTML=!S.daily_on?"Đang tắt – mỗi Page lấy video trong thư mục riêng của Page.":
   ds.state==="no_root"?'<span class="LỖI">⚠ Chưa chọn thư mục tổng – bấm <b>Chọn…</b> (hoặc dán đường dẫn vào ô rồi bấm <b>Lưu</b>).</span>':
   ds.state==="root_missing"?`<span class="LỖI">⚠ Không tìm thấy thư mục tổng <b>${esc(ds.root)}</b> trên máy – kiểm tra lại đường dẫn hoặc bấm Chọn….</span>`:
   d.daily.dir?`✅ Hôm nay <b>${esc(d.daily.today)}</b> → <b>${esc(d.daily.dir)}</b> (${d.daily.videos} video nằm ngay trong thư mục ngày)`+((ds.matches||[]).length>1?`<br><span class="muted">Có ${ds.matches.length} thư mục cùng ngày (${ds.matches.map(esc).join(", ")}) – app dùng thư mục có nhiều video nhất. Nên chỉ giữ 1 thư mục mỗi ngày.</span>`:""):
   `<span class="LỖI">⚠ Chưa có thư mục ${esc(d.daily.today)} trong thư mục tổng – tạo thư mục tên ${esc(d.daily.today)} rồi bỏ video vào.</span>`}
async function dySave(){await fbpost("settings",{daily_all_pages:$("dy_all").checked,daily_on:$("dy_on").checked,daily_root:$("dy_root").value.trim(),daily_rights_ok:$("dy_rights").checked});
  document.activeElement.blur();await loadFb()}
$("dy_on").onchange=dySave;$("dy_rights").onchange=()=>{if($("dy_rights").checked&&!confirm("Xác nhận bạn có quyền đăng các video trong thư mục ngày (video tự quay hoặc được chủ sở hữu cho phép)?")){$("dy_rights").checked=false;return}dySave()};
$("dy_save").onclick=dySave;$("dy_all").onchange=dySave;
$("dy_pick").onclick=async()=>{const j=await fbpost("pick-folder",{initial:$("dy_root").value});if(j.folder){$("dy_root").value=j.folder;dySave()}};
function renderPost(d){renderDaily(d);
  $("rp_groups").innerHTML=d.groups.length?'<span class="flab">Chọn nhanh cả nhóm:</span>'+d.groups.map(g=>{const ids=d.pages.filter(p=>p.group===g).map(p=>p.id);const all=ids.length&&ids.every(i=>F.rp.has(i));
    return `<b class="gchip ${all?"on":""}" onclick="rpGroup('${esc(g)}')">${esc(g)} <small>${ids.length}</small></b>`}).join(""):'<span class="muted">Mẹo: tạo nhóm ở Quản lý Page → Nhóm trang để chọn đăng cả nhóm một lần.</span>';
  if(!$("rp_root").value&&d.settings.root_folder)$("rp_root").value=d.settings.root_folder;
  const rows=rpRows(d),per=Math.max(1,+$("rp_per").value||1),cap=+d.settings.max_per_page_day||0;
  const nmon=d.settings.hide_monetized!==false?d.pages.filter(isMon).length:0;
  $("rp_tot").textContent=d.pages.length-nmon+(nmon?` · đã bỏ ${nmon} Page bật kiếm tiền`:"");
  d.pages.filter(isMon).forEach(p=>d.settings.hide_monetized!==false&&F.rp.delete(p.id));$("rp_n").textContent=F.rp.size;
  const sel=d.pages.filter(p=>F.rp.has(p.id));const reels=sel.reduce((s,p)=>s+Math.min(per,p.new||0,cap?Math.max(0,cap-p.posted_today):99),0);
  F.rpReels=reels;if(!F.rpStep||F.rpStep===1)$("rp_sum").textContent=`${sel.length} Page · khoảng ${reels} Reels`;
  if(document.activeElement&&document.activeElement.closest("#rp_rows"))return;
  $("rp_rows").innerHTML=rows.map(p=>{const acc=p.method==="browser"?(F.data.accounts.find(a=>a.id===p.browser_account)||{}).name:(F.data.accounts.find(a=>a.id===p.account_id)||{}).name;
   return `<tr class="${F.rp.has(p.id)?"selrow":""}"><td><input type="checkbox" data-rp="${esc(p.id)}" ${F.rp.has(p.id)?"checked":""}></td>
   <td><div class="pcell">${av(p)}<span>${esc(p.name)}<br><small class="muted" style="word-break:break-all">${esc(p.src_note&&!p.src_folder?p.src_note:(d.settings.daily_on?"📅 "+p.src_note:(p.folder||"(chưa có thư mục)")))}</small></span></div></td>
   <td class="muted">${esc(p.note||"—")}</td><td class="num">${p.exists?`<b>${p.new}</b>`:"—"}<br><small class="muted">${p.exists?(p.new?"":"Hết video"):(d.settings.daily_on?"chưa có thư mục ngày":"chưa có thư mục")}</small></td>
   <td class="num">${p.posted_today}${cap?" / "+cap:""}</td><td>${methodLbl(p.method,p.post_type)}${p.rights_eff?"":'<br><small class="BỎ">chưa xác nhận quyền</small>'}</td>
   <td>${esc(acc||"—")}<br><small class="muted">${p.method==="browser"?(p.browser_account?"chỉ acc này quản lý":"⚠ chưa có acc trình duyệt"):""}</small></td>
   <td style="white-space:nowrap"><button class="ghost sm icon" title="Xem trước các video sẽ đăng" onclick="rpPeek('${esc(p.id)}')">▷</button><button class="ghost sm icon" title="Chỉ đăng Page này → sang bước lịch đăng" onclick="rpOnly('${esc(p.id)}')">➤</button><button class="ghost sm icon" title="Mở thư mục video" onclick="rpOpen('${esc(p.id)}')">📂</button><button class="ghost sm icon" title="Chọn thư mục khác" onclick="rpPick('${esc(p.id)}')">🗂</button></td></tr>`}).join("")||'<tr><td colspan="8" class="muted">Chưa có Page. Vào Acc FB để thêm tài khoản.</td></tr>';}
$("rp_rows").addEventListener("change",e=>{const id=e.target.dataset.rp;if(!id)return;e.target.checked?F.rp.add(id):F.rp.delete(id);renderPost(F.data)});
for(const id of ["rp_q","rp_g","rp_who","rp_hide","rp_per","rp_sort","rp_onlysel"])$(id).addEventListener("input",()=>renderPost(F.data));
$("rp_tickall").onclick=()=>{rpRows(F.data).forEach(p=>F.rp.add(p.id));renderPost(F.data)};
$("rp_ticknew").onclick=()=>{F.rp=new Set(rpRows(F.data).filter(p=>p.new>0&&p.rights_eff).map(p=>p.id));renderPost(F.data)};
$("rp_none").onclick=()=>{F.rp.clear();renderPost(F.data)};
window.rpGroup=g=>{const ids=F.data.pages.filter(p=>p.group===g).map(p=>p.id);const all=ids.every(i=>F.rp.has(i));ids.forEach(i=>all?F.rp.delete(i):F.rp.add(i));renderPost(F.data)};
$("rp_pick").onclick=async()=>{const j=await fbpost("pick-folder",{initial:$("rp_root").value});if(j.folder){$("rp_root").value=j.folder;fbpost("settings",{root_folder:j.folder})}};
window.rpPick=async id=>{const p=F.data.pages.find(x=>x.id===id);const j=await fbpost("pick-folder",{initial:p.folder||$("rp_root").value});if(j.folder){await fbpost("page",{page_id:id,folder:j.folder});loadFb()}};
// ---- Tạo Reels 2 bước (như ReelHub): 1 Chọn Page → 2 Lịch đăng & xem lại
F.rpStep=1;F.rpMode="sched";F.rpOrder="round";F.rpPlan=null;F.rpOpen=new Set();
const rpTimesGet=()=>{try{const v=JSON.parse(localStorage.getItem("mkt_rp_times")||"null");if(Array.isArray(v)&&v.length)return v}catch(e){}return ["11:30","12:00","13:00","19:00","20:00"]};
const rpTimesSet=v=>{try{localStorage.setItem("mkt_rp_times",JSON.stringify(v))}catch(e){}};
F.rpTimes=rpTimesGet();
const rpToday=()=>new Date(Date.now()-new Date().getTimezoneOffset()*60000).toISOString().slice(0,10);
function rpTimesRender(){F.rpTimes=[...new Set(F.rpTimes)].sort();$("rp_tn").textContent=F.rpTimes.length;
  $("rp_times").innerHTML=F.rpTimes.map(t=>`<span class="tchip">${esc(t)}<b title="Bỏ khung giờ" onclick="rpTDel('${t}')">✕</b></span>`).join("")||'<span class="muted">Chưa có khung giờ – thêm ít nhất 1.</span>'}
window.rpTDel=t=>{F.rpTimes=F.rpTimes.filter(x=>x!==t);rpTimesSet(F.rpTimes);rpTimesRender();rpPreview()};
$("rp_taddb").onclick=()=>{const t=$("rp_tadd").value;if(!/^\d{2}:\d{2}$/.test(t))return;F.rpTimes.push(t);rpTimesSet(F.rpTimes);rpTimesRender();rpPreview()};
$("rp_mode").onclick=e=>{const b=e.target.closest("b[data-v]");if(!b)return;F.rpMode=b.dataset.v;rpModeUI();rpPreview()};
function rpModeUI(){document.querySelectorAll("#rp_mode b").forEach(x=>x.classList.toggle("on",x.dataset.v===F.rpMode));
  $("rp_schedbox").classList.toggle("hide",F.rpMode!=="sched");$("rp_nowbox").classList.toggle("hide",F.rpMode==="sched")}
document.querySelectorAll(".ordopt").forEach(o=>o.onclick=()=>{F.rpOrder=o.dataset.v;document.querySelectorAll(".ordopt").forEach(x=>x.classList.toggle("on",x===o));rpPreview()});
$("rp_day").onchange=()=>rpPreview();$("rp_type").onchange=()=>rpPreview();
window.rpStep=async n=>{if(n===2&&!F.rp.size){alert("Chọn ít nhất 1 Page");return}
  F.rpStep=n;$("rp_s1").classList.toggle("hide",n!==1);$("rp_s2").classList.toggle("hide",n!==2);
  $("rp_st1").classList.toggle("on",n===1);$("rp_st1").classList.toggle("done",n===2);$("rp_st2").classList.toggle("on",n===2);
  $("rp_next").classList.toggle("hide",n!==1);["rp_back","rp_queue","rp_go"].forEach(id=>$(id).classList.toggle("hide",n!==2));
  if(n===2){if(!$("rp_day").value||$("rp_day").value<rpToday()){const now=new Date(),hm=String(now.getHours()).padStart(2,"0")+":"+String(now.getMinutes()+15).padStart(2,"0");
     const later=F.rpTimes.some(t=>t>hm);$("rp_day").value=later?rpToday():new Date(Date.now()+864e5-now.getTimezoneOffset()*60000).toISOString().slice(0,10)}
    rpTimesRender();rpModeUI();rpPreview();
    fbpost("writer/check",{}).then(w=>{if(w&&F.data){F.data.writer=w;rpWriterUI()}}).catch(()=>{})}
  else renderPost(F.data);window.scrollTo({top:0})};
$("rp_next").onclick=()=>rpStep(2);$("rp_back").onclick=()=>rpStep(1);
async function rpPreview(){if(F.rpStep!==2)return;const seq=(F.rpSeq=(F.rpSeq||0)+1);
  $("rp_go").disabled=true;$("rp_queue").disabled=true;
  if(F.rpMode==="sched"&&!F.rpTimes.length){$("rp_review").innerHTML='<div class="rvwarn">Thêm ít nhất 1 khung giờ để xếp lịch.</div>';$("rp_rvn").textContent=0;return}
  $("rp_review").innerHTML='<div class="muted">Đang tính…</div>';
  let d;try{d=await fbpost("plan/preview",{page_ids:[...F.rp],per_page:Math.max(1,+$("rp_per").value||1),mode:F.rpMode,day:$("rp_day").value,times:F.rpTimes,order:F.rpOrder,post_type:$("rp_type").value})}catch(e){return}
  if(seq!==F.rpSeq||!d||d.error)return;F.rpPlan=d;rpReview()}
function rpWriterUI(){const w=(F.data&&F.data.writer)||{};const el=$("rp_writer");if(!el)return;
  el.textContent=w.writer?("AI viết mô tả: "+w.writer+(w.gpt_dead?" (ChatGPT hết tiền – đang dùng Gemini)":"")):"Chưa có khóa AI viết mô tả";el.className="badge"+(w.writer?(w.gpt_dead?" mid":""):" bad");el.title=w.why||""}
function rpReview(){rpWriterUI();const d=F.rpPlan;if(!d)return;const fv=p=>"/api/fb/vfile?p="+encodeURIComponent(p);
  $("rp_rvn").textContent=d.total;const np=d.pages.filter(p=>p.videos.length).length;
  $("rp_sum").textContent=`${np} Page · ${d.total} Reels`;
  $("rp_go").textContent=F.rpMode==="sched"?`🗓 Xếp lịch ${d.total} Reels`:`⚡ Đăng ngay ${d.total} Reels`;
  $("rp_go").disabled=!d.total;$("rp_queue").disabled=!d.total;
  const meth=p=>p.method==="browser"?"Trình duyệt":"API",kind=k=>k==="video"?"Video bài viết":"Reels";
  $("rp_review").innerHTML=(d.warnings||[]).map(w=>`<div class="rvwarn">${esc(w)}</div>`).join("")+
   d.pages.map(p=>{const open=F.rpOpen.has(p.page_id),first=p.videos[0];
    return `<div class="rvpage"><div class="rvhead" onclick="rpTog('${esc(p.page_id)}')"><span>${open?"▾":"▸"}</span>${esc(p.name)}
     <small>${p.videos.length} ${kind(p.kind)}${first&&first.at?" · "+esc(first.at.slice(11,16)+" "+first.at.slice(8,10)+"/"+first.at.slice(5,7)):""}</small>
     <span class="badge">${meth(p)}</span>${p.videos.length?"":'<span class="badge bad">không có video</span>'}</div>
     ${open?p.videos.map(v=>`<div class="rvv"><span class="sq" title="Thứ tự app đăng">#${v.seq||""}</span><video src="${fv(v.path)}#t=1" preload="metadata" muted playsinline onmouseenter="this.play()" onmouseleave="this.pause()"></video>
      <div style="flex:1"><div>${esc(v.file)}</div><div class="muted" style="font-size:12.5px">${v.at?esc(v.at.slice(11,16)+" · "+v.at.slice(8,10)+"/"+v.at.slice(5,7)+"/"+v.at.slice(0,4)):"Đăng ngay – theo thứ tự #"+(v.seq||"")}${v.note?` · <span class="BỎ">${esc(v.note)}</span>`:""}</div></div></div>`).join(""):""}</div>`}).join("")||'<div class="muted">Không có Page nào.</div>'}
window.rpTog=id=>{F.rpOpen.has(id)?F.rpOpen.delete(id):F.rpOpen.add(id);rpReview()};
$("rp_rvall").onclick=()=>{const all=(F.rpPlan?.pages||[]).map(p=>p.page_id);const open=all.every(i=>F.rpOpen.has(i));F.rpOpen=new Set(open?[]:all);rpReview()};
async function rpCommit(publish){const d=F.rpPlan;if(!d||!d.total)return;
  const items=d.pages.flatMap(p=>p.videos.map(v=>({page_id:v.page_id,path:v.path,at:v.at,seq:v.seq})));
  const past=items.filter(v=>v.at&&v.at<new Date(Date.now()-new Date().getTimezoneOffset()*60000).toISOString().slice(0,16).replace("T"," ")).length;
  const msg=!publish?`Tạo ${items.length} bài vào hàng chờ (chưa đăng) để duyệt trước?`:
   F.rpMode==="sched"?`Xếp lịch ${items.length} Reels trên ${d.pages.filter(p=>p.videos.length).length} Page?`+(past?`\n⚠ ${past} bài có giờ đã qua – sẽ đăng ngay.`:""):
   `Đăng ngay ${items.length} Reels lần lượt (${F.rpOrder==="page"?"hết Page này rồi sang Page khác":"so le giữa các Page"})?`;
  if(!confirm(msg))return;
  const bs=[$("rp_go"),$("rp_queue")];bs.forEach(b=>b.disabled=true);
  try{const r=await fbpost("plan/commit",{items,mode:F.rpMode,caption_mode:$("rp_cap").value,post_type:$("rp_type").value,publish});
    if(r&&r.error)return;F.rp.clear();rpStep(1);nav(publish?"prog":"review")}
  finally{bs.forEach(b=>b.disabled=false)}}
$("rp_go").onclick=()=>rpCommit(true);$("rp_queue").onclick=()=>rpCommit(false);
window.rpOnly=id=>{F.rp=new Set([id]);rpStep(2)};
window.rpOpen=async id=>{const r=await fbpost("open-folder",{page_id:id});if(r&&r.error)alert(r.error)};
window.rpPeek=async id=>{const d=await fbpost("plan/preview",{page_ids:[id],per_page:Math.max(1,+$("rp_per").value||1),mode:"now",order:"round"});if(!d||d.error)return;
  const p=d.pages[0]||{videos:[]};const fv=x=>"/api/fb/vfile?p="+encodeURIComponent(x);
  calShowHtml(`<h2 style="margin-top:0">${esc(p.name||"")} – ${p.videos.length} video sẽ đăng tiếp</h2>${(d.warnings||[]).map(w=>`<div class="rvwarn">${esc(w)}</div>`).join("")}
   <div style="display:flex;flex-wrap:wrap;gap:10px">${p.videos.map(v=>`<div style="width:150px"><video src="${fv(v.path)}#t=1" controls preload="metadata" style="width:150px;height:266px;object-fit:cover;border-radius:8px;background:#111"></video><div style="font-size:12px;word-break:break-all">${esc(v.file)}</div></div>`).join("")||'<span class="muted">Không có video mới.</span>'}</div>`)};
// Lịch đăng
F.scd="";
document.querySelector('.chips[data-g="scd"]').addEventListener("click",e=>{const b=e.target.closest("b");if(!b)return;F.scd=b.dataset.v;
  b.parentNode.querySelectorAll("b").forEach(x=>x.classList.toggle("on",x===b));renderSched(F.data)});
F.scSel=new Set();
const schedWhen=x=>x.scheduled_at||x.posted_at||x.created||"";
function schedRows(d){const q=$("sc_q").value.toLowerCase(),st=$("sc_st").value,g=$("sc_g").value,m=$("sc_m").value,pq=$("sc_page").value.toLowerCase(),ty=$("sc_t").value;
  const pm=Object.fromEntries(d.pages.map(p=>[p.id,p]));
  const day=n=>iso(new Date(Date.now()+n*864e5)).slice(0,10);let from=$("sc_from").value,to=$("sc_to").value;
  if(F.scd==="0"){from=to=day(0)}else if(F.scd==="1"){from=to=day(1)}else if(F.scd==="7"){from=day(0);to=day(7)}else if(F.scd==="-7"){from=day(-7);to=day(0)}
  let rows=d.queue.filter(x=>{const p=pm[x.page_id]||{};const w=schedWhen(x).slice(0,10);
   return (!q||((x.caption||"")+" "+x.file).toLowerCase().includes(q))&&(!st||x.status===st)&&(!g||(g==="__none"?!p.group:p.group===g))&&
    (!m||(p.method||"api")===m)&&(!pq||(x.page_name||"").toLowerCase().includes(pq))&&(!ty||(x.post_type||"reel")===ty)&&(!from||w>=from)&&(!to||w<=to)});
  const so=$("sc_sort").value;rows.sort((a,b)=>so==="page"?(a.page_name||"").localeCompare(b.page_name||"")||schedWhen(a).localeCompare(schedWhen(b)):so==="old"?schedWhen(a).localeCompare(schedWhen(b)):schedWhen(b).localeCompare(schedWhen(a)));
  return rows}
function scBarUI(rows){for(const id of [...F.scSel])if(!F.data.queue.some(x=>x.id===id))F.scSel.delete(id);
  const n=F.scSel.size;$("sc_cnt").textContent=`Đã chọn ${n}`;["sc_retry","sc_move","sc_cancel","sc_del"].forEach(id=>$(id).disabled=!n);
  const vis=rows.map(x=>x.id);$("sc_all").checked=vis.length>0&&vis.every(i=>F.scSel.has(i));$("sc_all").indeterminate=!$("sc_all").checked&&vis.some(i=>F.scSel.has(i))}
function renderSched(d){const rows=schedRows(d);F.scRows=rows;
  $("sc_rows").innerHTML=rows.map(x=>`<tr class="${F.scSel.has(x.id)?"selrow":""}"><td><input type="checkbox" class="scc" data-id="${esc(x.id)}" ${F.scSel.has(x.id)?"checked":""}></td>
   <td class="muted" style="white-space:nowrap">${esc(schedWhen(x))}${x.scheduled_at&&x.status!=="Đã đăng"?'<br><small>⏰ giờ hẹn</small>':""}</td><td>${esc(x.page_name)}</td><td title="${esc(x.path)}">${esc(x.file)}<br><small class="muted">${typeLbl(x.post_type)}</small></td>
   <td style="max-width:320px"><div class="clip">${esc((x.caption||"").slice(0,160))}</div></td><td><span class="st2 ${stc(x.status)}">${esc(x.status)}</span>${x.error?`<br><small class="${x.status==="Lỗi"?"LỖI":"muted"}">${errHtml(x.error.slice(0,600))}</small>`:""}</td>
   <td>${esc(x.created_by||"")}</td><td style="white-space:nowrap">${x.url?`<a href="${esc(x.url)}" target="_blank" rel="noopener">Mở ↗</a> `:""}${["Đã duyệt – chờ đăng","Đã hẹn trên Facebook"].includes(x.status)&&x.scheduled_at?`<button class="ghost sm icon" title="Huỷ lịch bài này" onclick="scDo('cancel',['${esc(x.id)}'])">⊘</button>`:""}${x.status==="Lỗi"?`<button class="ghost sm icon" title="Thử lại" onclick="scDo('retry',['${esc(x.id)}'])">🔁</button>`:""}</td></tr>`).join("")||'<tr><td colspan="8" class="muted" style="text-align:center;padding:30px">Chưa có bài phù hợp. Vào Post bài → Tạo bài đăng để bắt đầu.</td></tr>';
  scBarUI(rows)}
for(const id of ["sc_q","sc_st","sc_g","sc_m","sc_page","sc_t","sc_sort","sc_from","sc_to"])$(id).addEventListener("input",()=>{if(id==="sc_from"||id==="sc_to"){F.scd="";document.querySelectorAll('[data-g=scd] b').forEach(b=>b.classList.toggle("on",b.dataset.v===""))}renderSched(F.data)});
$("sc_rows").addEventListener("change",e=>{if(!e.target.classList.contains("scc"))return;const id=e.target.dataset.id;e.target.checked?F.scSel.add(id):F.scSel.delete(id);e.target.closest("tr").classList.toggle("selrow",e.target.checked);scBarUI(F.scRows||[])});
$("sc_all").onchange=()=>{(F.scRows||[]).forEach(x=>$("sc_all").checked?F.scSel.add(x.id):F.scSel.delete(x.id));renderSched(F.data)};
window.scDo=async(op,ids)=>{ids=ids||[...F.scSel];if(!ids.length)return;const qs=ids.map(i=>F.data.queue.find(x=>x.id===i)).filter(Boolean);
  const fb=qs.filter(x=>x.status==="Đã hẹn trên Facebook").length,mins=+$("sc_min").value||0;
  const msg={retry:`Thử lại ${qs.filter(x=>x.status==="Lỗi").length} bài lỗi trong số đã chọn?`,
   move:`Dời lịch ${qs.length} bài ${mins>0?"muộn hơn":"sớm hơn"} ${Math.abs(mins)} phút?`+(fb?`\n${fb} bài đã hẹn trên Facebook sẽ được đổi giờ ngay trên Facebook.`:""),
   cancel:`Huỷ lịch ${qs.length} bài?`+(fb?`\n⚠ ${fb} bài đã hẹn trên Facebook sẽ bị XOÁ khỏi lịch hẹn của Facebook (không khôi phục được). Bài về trạng thái Chờ duyệt, video dùng lại được.`:"\nBài về trạng thái Chờ duyệt."),
   remove:`Xoá ${qs.length} bài khỏi danh sách của app?`+(fb?`\n⚠ ${fb} bài đã hẹn trên Facebook vẫn được Facebook đăng (muốn dừng thì dùng Huỷ lịch).`:"")}[op];
  if(op==="move"&&!mins){alert("Nhập số phút cần dời");return}
  if(!confirm(msg))return;
  const r=await fbpost("items/sched",{ids,op,minutes:mins});if(r&&r.error)return;
  alert(`Xong ${r.done} bài.`+((r.notes||[]).length?"\n\n"+r.notes.slice(0,8).join("\n"):""));if(op==="remove"||op==="cancel")ids.forEach(i=>F.scSel.delete(i));loadFb()};
$("sc_retry").onclick=()=>scDo("retry");$("sc_move").onclick=()=>scDo("move");$("sc_cancel").onclick=()=>scDo("cancel");$("sc_del").onclick=()=>scDo("remove");

$("sc_csv").onclick=()=>{const rows=schedRows(F.data);const head=["Giờ đăng","Page","File","Trạng thái","Người","Link","Lỗi","Mô tả"];
  const c=v=>'"'+String(v??"").replace(/"/g,'""')+'"';
  const csv="﻿"+[head.map(c).join(","),...rows.map(x=>[schedWhen(x),x.page_name,x.file,x.status,x.created_by,x.url,x.error,x.caption].map(c).join(","))].join("\r\n");
  const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([csv],{type:"text/csv"}));a.download="lich_dang.csv";a.click()};
// Giới hạn
function renderLimits(d){F.limLoaded=true;tgLoad();const s=d.settings;$("lm_max").value=s.max_per_page_day;$("lm_gap").value=s.gap_sec;
  $("lm_trash").checked=!!s.trash_posted;$("lm_var").value=s.caption_variants||4;$("lm_spin").value=s.caption_spin||"rewrite";$("lm_sgap").value=s.sched_gap_s||45;$("lm_jit").checked=s.gap_jitter!==false;$("lm_shuf").checked=s.shuffle_pages!==false;$("lm_money").checked=s.hide_monetized!==false;$("lm_vis").checked=!!s.browser_visible;$("lm_msg").checked=!!s.msg_link;$("lm_btn").checked=s.msg_button!==false;$("lm_fbs").checked=s.fb_schedule!==false;$("lm_story").checked=s.story!==false}
$("lm_save").onclick=async()=>{await fbpost("settings",{max_per_page_day:$("lm_max").value,gap_sec:$("lm_gap").value,trash_posted:$("lm_trash").checked,
  browser_visible:$("lm_vis").checked,msg_link:$("lm_msg").checked,msg_button:$("lm_btn").checked,fb_schedule:$("lm_fbs").checked,story:$("lm_story").checked,caption_variants:Math.min(6,Math.max(1,+$("lm_var").value||1)),caption_spin:$("lm_spin").value,sched_gap_s:Math.min(600,Math.max(10,+$("lm_sgap").value||45)),gap_jitter:$("lm_jit").checked,shuffle_pages:$("lm_shuf").checked,hide_monetized:$("lm_money").checked,no_cross_page_dupes:$("fb_nodup").checked});alert("Đã lưu");F.limLoaded=false;loadFb()};
// Tiến trình


// ---------------- Bắt buộc cập nhật
const UP={};
async function upInit(){let j;try{j=await (await fetch("/api/update")).json()}catch(e){return}
  if(UP.version&&UP.version!==j.version){location.reload();return}
  const was=UP.required;Object.assign(UP,j);$("upov").classList.toggle("hide",!j.required);if(was&&!j.required)location.reload();
  $("appver").textContent=`Phiên bản ${j.version}`;
  $("up_sub").textContent=`Bản đang dùng ${j.version}. Bản mới nhất ${j.latest}${j.date?" ("+j.date+")":""}. Cần cập nhật để dùng tiếp.`;
  $("up_notes").innerHTML=j.notes.length?`<ul style="margin:0;padding-left:18px">${j.notes.map(n=>`<li>${esc(n)}</li>`).join("")}</ul>`:"";
  $("uptip").classList.toggle("hide",!j.available||j.required);$("uptip").textContent=`⬆ Có bản mới ${j.latest}`}
$("up_go").onclick=$("uptip").onclick=()=>window.open(UP.url||UP.site,"_blank","noopener");
$("up_quit").onclick=async()=>{$("up_err").textContent="";if(!confirm("Đã tải xong bản mới chưa? App cũ sẽ đóng lại."))return;
  try{const r=await post("/api/update/quit",{});if(!r.ok)$("up_err").textContent=(await r.json()).error}catch(e){}};
setInterval(upInit,120000);
// ---------------- Mã kích hoạt (bản khách)
const LIC={};
const copyT=async(t,el)=>{const o=el.textContent;try{await navigator.clipboard.writeText(t);el.textContent="Đã chép ✓"}catch(e){el.textContent="Không chép được"}setTimeout(()=>el.textContent=o,1500)};
async function licInit(){let j;try{j=await (await fetch("/api/license")).json()}catch(e){return}const was=LIC.active;Object.assign(LIC,j);if(!j.customer)return;
  $("lic_mc").textContent=j.machine;
  $("lic_sub").textContent=j.active?`Còn ${j.days_left} ngày, đến ${j.expires}. Nhập mã mới để gia hạn.`:({expired:`Mã đã hết hạn ngày ${j.expires}. Liên hệ người bán để gia hạn – dữ liệu của bạn vẫn còn nguyên.`,machine:"Mã đang lưu thuộc về máy khác – máy này cần mã mới."}[j.reason]||"Nhập mã kích hoạt để bắt đầu dùng app.");
  if(!j.active){$("licov").classList.remove("hide");$("lic_close").classList.add("hide")}else if(was===false)location.reload();
  const m=$("melic");m.classList.toggle("hide",!j.active);m.innerHTML=`<span style="color:${j.days_left<=5?"#ffb74d":"var(--acc)"}">● còn ${j.days_left} ngày</span> · <span id="lic_open" style="color:var(--acc);cursor:pointer">gia hạn</span>`;
  $("lic_open").onclick=()=>{$("lic_err").textContent="";$("lic_close").classList.remove("hide");$("licov").classList.remove("hide")};
  const k=document.querySelector('[data-nav="khach"]');if(k)k.classList.add("hide")}
$("lic_close").onclick=()=>$("licov").classList.add("hide");
$("lic_copy").onclick=()=>copyT($("lic_mc").textContent,$("lic_copy"));
$("lic_go").onclick=async()=>{$("lic_err").textContent="";$("lic_go").disabled=true;try{const r=await post("/api/license/activate",{code:$("lic_code").value});const j=await r.json();
  if(!r.ok){$("lic_err").textContent=j.error;return}alert(`Đã kích hoạt. Còn ${j.days_left} ngày, đến ${j.expires}.`);location.reload()}catch(e){$("lic_err").textContent="Không kết nối được app – mở lại app"}finally{$("lic_go").disabled=false}};
setInterval(()=>{if(LIC.customer)licInit()},300000);
// ---------------- Bán app cho khách (máy người bán)
let KH={rows:[]};
function khShow(j){KH=j;$("kh_setup").classList.toggle("hide",!!j.pub);$("kh_main").classList.toggle("hide",!j.pub);if(j.pub)$("kh_rbox").classList.add("hide");
  $("kh_pub").textContent=j.pub;$("kh_pubbox").classList.toggle("hide",!!j.embedded);$("kh_bk").innerHTML=j.backup?`Lần sao lưu gần nhất: ${esc(j.backup)}.`:'<b class="LỖI">Chưa sao lưu lần nào.</b>';
  const cur=j.rows.filter(r=>r.latest);$("kh_cnt").textContent=`· ${cur.filter(r=>r.days_left>0).length} khách còn hạn, ${cur.filter(r=>r.days_left<=0).length} hết hạn`;
  $("kh_list").innerHTML=j.rows.length?`<table class="ut"><tr><th>Khách</th><th>Mã máy</th><th>Tạo lúc</th><th>Hết hạn</th><th></th></tr>${j.rows.map((r,i)=>`<tr style="${r.latest?"":"opacity:.5"}"><td><b>${esc(r.name)}</b><div class="muted">${esc(r.note)}</div></td><td>${esc(r.machine)}</td><td class="muted">${esc(r.time)}<div>${r.days} ngày</div></td>
   <td>${r.expires.split("-").reverse().join("/")} ${!r.latest?'<div class="muted">đã thay bằng mã mới</div>':r.days_left>0?`<div><span class="badge">còn ${r.days_left} ngày</span></div>`:'<div><span class="badge bad">Hết hạn</span></div>'}</td>
   <td style="white-space:nowrap">${r.latest?`<button class="ghost sm" style="width:auto;margin:0" onclick="copyT(KH.rows[${i}].code,this)">Chép mã</button> <button class="ghost sm" style="width:auto;margin:0" onclick="khRenew(${i})">Gia hạn</button>`:""}</td></tr>`).join("")}</table>`:'<div class="muted">Chưa phát mã nào.</div>'}
async function khLoad(){const r=await fetch("/api/issuer");const j=await r.json();if(!r.ok){if(r.status!==402&&r.status!==404)alert(j.error);return}khShow(j)}
async function khPost(act,b){const r=await post("/api/issuer/"+act,b);const j=await r.json();if(!r.ok){alert(j.error);return null}khShow(j);return j}
window.khRenew=i=>{const r=KH.rows[i];$("kh_n").value=r.name;$("kh_m").value=r.machine;$("kh_o").value="";$("kh_n").scrollIntoView({behavior:"smooth",block:"center"})};
$("kh_mk").onclick=()=>khPost("key",{});$("kh_rs").onclick=()=>$("kh_rbox").classList.toggle("hide");
$("kh_rgo").onclick=async()=>{const f=$("kh_rf").files[0];if(!f){alert("Chọn file sao lưu trước đã");return}if(await khPost("restore",{pem:await f.text(),password:$("kh_rp").value}))alert("Đã khôi phục khoá ký.");$("kh_rp").value=""};
$("kh_pubc").onclick=()=>copyT(KH.pub,$("kh_pubc"));
$("kh_go").onclick=async()=>{$("kh_go").disabled=true;try{const j=await khPost("issue",{name:$("kh_n").value,machine:$("kh_m").value,days:$("kh_d").value,note:$("kh_o").value});if(!j)return;const r=j.row,o=$("kh_out");
  o.classList.remove("hide");o.innerHTML=`<b>Mã cho ${esc(r.name)}</b> – ${r.extended?"cộng tiếp hạn cũ, ":""}dùng đến ${r.expires.split("-").reverse().join("/")} (còn ${r.days_left} ngày)<textarea readonly rows="4" style="font-family:ui-monospace,Consolas,monospace;font-size:12px;margin-top:8px">${esc(r.code)}</textarea><button id="kh_oc" style="width:auto;margin-top:8px;padding:8px 18px">Chép mã gửi khách</button>`;
  $("kh_oc").onclick=()=>copyT(r.code,$("kh_oc"));$("kh_n").value=$("kh_m").value=$("kh_o").value=""}finally{$("kh_go").disabled=false}};
$("kh_bgo").onclick=async()=>{if($("kh_bp").value!==$("kh_bp2").value){alert("Hai lần nhập mật khẩu không khớp");return}const j=await khPost("backup",{password:$("kh_bp").value});if(!j)return;$("kh_bp").value=$("kh_bp2").value="";
  const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([j.pem]));a.download="MKT-TALLC-sao-luu-khoa-ky.pem";a.click()};
// ---------------- Tài khoản nội bộ
async function authInit(){try{AUTH.st=await (await fetch("/api/auth/state")).json()}catch(e){return}authApply()}
function authApply(){const st=AUTH.st;if(!st)return;const on=st.enabled,u=st.user;
  $("authov").classList.toggle("hide",!st.need_login);if(st.need_login)setTimeout(()=>$("au_email").focus(),50);
  document.querySelectorAll("[data-nav]").forEach(a=>{const k=a.dataset.nav;a.classList.toggle("hide",!!(on&&u&&!authCan(k))||((k==="users"||k==="khach")&&on&&u&&u.role!=="owner")||(k==="khach"&&LIC.customer))});
  document.querySelectorAll(".side .sec").forEach(h=>{let n=h.nextElementSibling,any=false;while(n&&!n.classList.contains("sec")){if(n.matches("[data-nav]")&&!n.classList.contains("hide"))any=true;n=n.nextElementSibling}h.classList.toggle("hide",!any)});
  $("mesub").classList.toggle("hide",!!(on&&u));$("meauth").classList.toggle("hide",!(on&&u));
  if(on&&u){$("who").textContent=u.name||u.email;$("meav").textContent=(u.name||u.email)[0].toUpperCase();$("merole").textContent=u.role==="owner"?"Chủ":"Nhân viên"}
  if(on&&u&&!authCan(CUR)){const f=authFirst();if(f)nav(f)}}
$("au_go").onclick=async()=>{$("au_err").textContent="";const r=await post("/api/auth/login",{email:$("au_email").value,password:$("au_pw").value,remember:$("au_rem").checked});
  const j=await r.json().catch(()=>({}));if(!r.ok){$("au_err").textContent=j.error||"Không đăng nhập được";return}location.reload()};
$("au_pw").onkeydown=e=>{if(e.key==="Enter")$("au_go").click()};$("au_email").onkeydown=e=>{if(e.key==="Enter")$("au_pw").focus()};
$("meout").onclick=async()=>{if(!confirm("Đăng xuất khỏi app trên máy này?"))return;await post("/api/auth/logout",{});location.reload()};
$("mepw").onclick=()=>{["pw_old","pw_new","pw_new2"].forEach(i=>$(i).value="");$("pw_err").textContent="";$("pwbox").classList.remove("hide")};
$("pw_go").onclick=async()=>{const r=await post("/api/auth/password",{old:$("pw_old").value,new:$("pw_new").value,new2:$("pw_new2").value});const j=await r.json().catch(()=>({}));
  if(!r.ok){$("pw_err").textContent=j.error||"Lỗi";return}$("pwbox").classList.add("hide");alert("Đã đổi mật khẩu. Lần sau đăng nhập bằng mật khẩu mới.")};
const US={users:[]};
async function usersLoad(){const st=AUTH.st||{};$("us_setup").classList.toggle("hide",!!st.enabled);$("us_main").classList.toggle("hide",!st.enabled);
  $("us_nosheet").classList.toggle("hide",!!st.sheet);if(!st.enabled)return;
  const r=await fetch("/api/auth/users");const j=await r.json().catch(()=>({}));if(!r.ok){$("us_list").innerHTML=`<div class="LỖI">${esc(j.error||"Lỗi")}</div>`;return}
  US.users=j.users;$("us_src").textContent=st.source==="sheet"?"· lưu trên Google Sheet":"· đang dùng bản sao trên máy (chưa đọc được Google Sheet)";
  const F_=Object.fromEntries((st.features||[]).map(([k,l])=>[k,l.split(":")[0].split("·")[0].trim()]));
  $("us_list").innerHTML=`<table class="ut"><tr><th>Nhân viên</th><th>Quyền</th><th>Trạng thái</th><th>Đăng nhập gần nhất</th><th></th></tr>${US.users.map((u,i)=>`<tr>
   <td><b>${esc(u.name)}</b><div class="muted">${esc(u.email)}</div></td>
   <td>${u.role==="owner"?'<span class="badge">Chủ – toàn quyền</span>':(u.perms.map(p=>`<span class="pchip">${esc(F_[p]||p)}</span>`).join("")||'<span class="muted">chưa cấp quyền</span>')}</td>
   <td>${u.active?'<span class="badge">Hoạt động</span>':'<span class="badge bad">Đã khoá</span>'}</td><td class="muted">${esc(u.last_login||"—")}</td>
   <td style="white-space:nowrap">${u.role==="owner"?`<button class="ghost sm" style="width:auto;margin:0" data-ui="${i}" onclick="usEdit(+this.dataset.ui)">Sửa tên/mật khẩu</button>`:
    `<button class="ghost sm" style="width:auto;margin:0" data-ui="${i}" onclick="usEdit(+this.dataset.ui)">Sửa quyền</button> <button class="ghost sm" style="width:auto;margin:0" data-ui="${i}" onclick="usToggle(+this.dataset.ui)">${u.active?"Khoá":"Mở khoá"}</button> <button class="ghost sm" style="width:auto;margin:0;color:#ff8a80" data-ui="${i}" onclick="usDel(+this.dataset.ui)">Xoá</button>`}</td></tr>`).join("")}</table>`}
window.usEdit=i=>{const u=i==null?null:US.users[i],st=AUTH.st,owner=u&&u.role==="owner";const f=$("us_form");f.classList.remove("hide");
  f.innerHTML=`<b>${u?"Sửa tài khoản "+esc(u.email):"Thêm nhân viên"}</b>
   <div class="two"><div><label>Email đăng nhập</label><input id="uf_e" type="email" value="${esc(u?u.email:"")}" ${u?"disabled":""}></div><div><label>Tên hiển thị</label><input id="uf_n" value="${esc(u?u.name:"")}"></div></div>
   <label>${u?"Đặt mật khẩu mới (bỏ trống = giữ nguyên)":"Mật khẩu (≥ 6 ký tự)"}</label><input id="uf_p" type="text" placeholder="${u?"giữ nguyên":"vd: Shop@2026"}" style="max-width:300px">
   ${owner?"":`<label>Được dùng các mục</label><div style="display:grid;grid-template-columns:1fr 1fr;gap:2px 16px">${(st.features||[]).map(([k,l])=>`<label class="chk" style="margin:2px 0"><input type="checkbox" class="uf_pm" value="${k}" ${u&&u.perms.includes(k)?"checked":""}> ${esc(l)}</label>`).join("")}</div>
   <div style="margin-top:4px"><a href="#" onclick="document.querySelectorAll('.uf_pm').forEach(c=>c.checked=true);return false">Chọn tất cả</a> · <a href="#" onclick="document.querySelectorAll('.uf_pm').forEach(c=>c.checked=false);return false">Bỏ hết</a></div>`}
   <div class="frow"><button id="uf_go" style="width:auto">Lưu</button><button class="ghost" style="width:auto" onclick="$('us_form').classList.add('hide')">Huỷ</button><span id="uf_err" class="LỖI"></span></div>`;
  $("uf_go").onclick=async()=>{const perms=[...document.querySelectorAll(".uf_pm:checked")].map(c=>c.value);
   const r=await post("/api/auth/user/save",{email:$("uf_e").value,name:$("uf_n").value,password:$("uf_p").value,perms:owner?[]:perms,active:u?u.active:true});
   const j=await r.json().catch(()=>({}));if(!r.ok){$("uf_err").textContent=j.error||"Lỗi";return}
   f.classList.add("hide");if(!u)alert(`Đã tạo tài khoản ${j.user.email}. Gửi cho nhân viên email + mật khẩu này (gửi riêng, đừng đăng nhóm chung).`);usersLoad()};
  f.scrollIntoView({behavior:"smooth"})};
$("us_add").onclick=()=>usEdit(null);
window.usToggle=async i=>{const u=US.users[i];if(!confirm(`${u.active?"Khoá":"Mở khoá"} tài khoản ${u.email}?`))return;
  await post("/api/auth/user/save",{email:u.email,name:u.name,perms:u.perms,active:!u.active});usersLoad()};
window.usDel=async i=>{const u=US.users[i];if(!confirm(`Xoá hẳn tài khoản ${u.email}?`))return;await post("/api/auth/user/delete",{email:u.email});usersLoad()};
$("us_ogo").onclick=async()=>{const r=await post("/api/auth/setup",{email:$("us_oe").value,name:$("us_on").value,password:$("us_op").value,password2:$("us_op2").value});
  const j=await r.json().catch(()=>({}));if(!r.ok){alert(j.error||"Lỗi");return}alert("Đã bật đăng nhập. Anh đang đăng nhập bằng tài khoản chủ – giờ thêm tài khoản cho nhân viên.");await authInit();usersLoad()};
upInit().then(licInit).then(authInit);
// ---------- Nhật ký bước chi tiết (kiểu ReelHub)
const hms=t=>{const d=new Date(t*1000);return d.toTimeString().slice(0,8)};
const durS=s=>s<60?`${Math.round(s)}s`:`${Math.floor(s/60)}m${String(Math.round(s%60)).padStart(2,"0")}s`;
function logHtml(x){const L=x.log||[];if(!L.length)return stepsHtml(x);
  return `<div class="dlog">${L.map((e,i)=>{if(e.st==="doing"&&(i<L.length-1||e.k==="story"&&(x.story||{}).st!=="doing"))e={...e,st:"skip"};const ic=e.st==="done"?"✓":e.st==="error"?"✕":e.st==="doing"?'<span class="spin">⟳</span>':e.st==="skip"?"–":"○";
    const d=e.e&&e.s?e.e-e.s:0;const tm=e.st==="doing"?`<span class="live" data-s="${e.s}">đang chạy · ${durS(Date.now()/1000-e.s)}</span>`:e.st==="done"&&d>=5?durS(d):e.e?hms(e.e):e.s?hms(e.s):"";
    return `<div class="r ${e.st}"><span class="ic">${ic}</span><span>${esc(e.l)}${e.d?` <span class="dt">· ${esc(e.d)}</span>`:""}</span><span class="tm">${tm}</span></div>`}).join("")}</div>`}
setInterval(()=>document.querySelectorAll(".live[data-s]").forEach(el=>{el.textContent="đang chạy · "+durS(Date.now()/1000-(+el.dataset.s))}),1000);
// ---------- Bảng nổi "Đang đăng x/N"
const BP={closed:false,doneAt:0,key:""};
const dotState=(x,k)=>((x.steps||{})[k]||{}).st||"";
const storyTag=x=>{const s=(x.story||{}).st;return s==="done"?" · S✓":s==="fail"||s==="error"?" · S⚠":s==="wait"?" · S⏰":s==="skip"?" · bỏ S":""};
function bpRender(d){const b=d.batch||{},ids=b.items||[];const P=$("bpanel"),pill=$("bpill");
  const items=ids.map(i=>d.queue.find(q=>q.id===i)).filter(Boolean);const tot=items.length;
  const fin=x=>["Đã đăng","Đã hẹn trên Facebook","Lỗi","Chờ duyệt"].includes(x.status);
  const done=items.filter(x=>x.status==="Đã đăng"||x.status==="Đã hẹn trên Facebook").length,err=items.filter(x=>x.status==="Lỗi").length;
  const active=items.some(x=>x.status==="Đang đăng"||x.status==="Đang viết nội dung")||(d.busy||[]).some(j=>/Đợt đăng|Hẹn giờ|Đăng các bài/.test(j));
  const key=(b.started||"")+tot;if(key!==BP.key){BP.key=key;BP.closed=false}
  if(!tot||(!active&&items.every(fin)&&Date.now()-BP.doneAt>120000&&BP.doneAt)){P.classList.add("hide");pill.classList.add("hide");return}
  if(!active&&items.every(fin)&&!BP.doneAt)BP.doneAt=Date.now();if(active)BP.doneAt=0;
  const verb=b.kind==="hen"?"Đang hẹn lịch":"Đang đăng",title=active?`${verb} ${done}/${tot}`:`✓ Xong ${done}/${tot}${err?` · ${err} lỗi`:""}`;
  pill.innerHTML=`${active?'<span class="spin">⟳</span> ':""}${title}`;
  if(BP.closed){P.classList.add("hide");pill.classList.remove("hide");return}
  pill.classList.add("hide");P.classList.remove("hide");
  const wait=items.filter(x=>x.status.startsWith("Đã duyệt"));
  P.innerHTML=`<div class="bh">${active?'<span class="spin">⟳</span>':""}<b>${title}</b><button class="ghost sm" style="width:auto;margin:0 0 0 auto;padding:2px 9px" onclick="BP.closed=true;bpRender(F.data)" title="Thu gọn">✕</button></div>
   <div class="muted" style="font-size:12px;padding:0 14px 6px">Có thể thu gọn bảng này hoặc đóng cửa sổ xuống khay, việc đăng vẫn chạy nền.</div>
   <div class="bar" style="margin:0 14px 8px"><i style="width:${tot?Math.round((done+err)/tot*100):0}%"></i></div>
   <div class="bl">${items.map(x=>{const st=x.status==="Đang đăng"?((x.log||[]).slice(-1)[0]||{}).l||"Đang đăng":x.status==="Đang viết nội dung"?"Viết mô tả":x.status==="Đã hẹn trên Facebook"?"Đã hẹn":x.status==="Đã đăng"?"Xong":x.status==="Lỗi"?"Lỗi":x.status==="Chờ duyệt"?"Đã dừng":"Chờ";
     const ks=STEPS.map(s=>s[0]);return `<div class="bi"><div class="f" title="${esc(x.file)}">${esc(x.title||x.file)}</div>
     <div class="m">${esc(x.page_name)}${x.scheduled_at?" · "+esc(x.scheduled_at.slice(8,10)+"/"+x.scheduled_at.slice(5,7)+" "+x.scheduled_at.slice(11)):""}</div>
     <div class="dots">${ks.map((k,i)=>{const c=dotState(x,k);return (i?`<b class="${c==="done"||c==="doing"||c==="wait"?"done":""}"></b>`:"")+`<i class="${c==="wait"?"done":c}" title="${STEPS[i][1]}"></i>`}).join("")}
      <span style="margin-left:auto;font-size:12px;color:${x.status==="Lỗi"?"#ff7b72":x.status==="Đang đăng"?"#8ab4ff":"#9aa0a6"}">${esc(st)}</span></div></div>`}).join("")}</div>
   <div class="bf">${wait.length?`<button class="ghost" style="width:auto;margin:0 0 0 auto" onclick="bpStop()">⏹ Dừng (${wait.length})</button>`:`<button class="ghost" style="width:auto;margin:0 0 0 auto" onclick="BP.closed=true;bpRender(F.data)">Đóng</button>`}</div>`}
$("bpill").onclick=()=>{BP.closed=false;bpRender(F.data)};
setTimeout(()=>{if(!F.data)loadFb()},1500);
window.bpStop=async()=>{const d=F.data,ids=(d.batch.items||[]).filter(i=>{const x=d.queue.find(q=>q.id===i);return x&&x.status.startsWith("Đã duyệt")});
  if(!ids.length)return;if(!confirm(`Dừng ${ids.length} bài chưa đăng trong đợt này? Các bài chuyển về "Chờ duyệt" (bài đang tải dở vẫn làm nốt).`))return;
  await fbpost("items/bulk",{ids,op:"unapprove"});loadFb()};
// ---------- Lịch đăng theo ngày
const CAL={day:0};
function calRender(d){const base=new Date();base.setHours(0,0,0,0);const dn=["CN","T2","T3","T4","T5","T6","T7"];
  const days=[-1,0,1,2,3].map(o=>{const x=new Date(base.getTime()+o*864e5);const iso=new Date(x.getTime()-x.getTimezoneOffset()*6e4).toISOString().slice(0,10);
    return {o,iso,lab:(o===-1?"Hôm qua ":o===0?"Hôm nay ":o===1?"Mai ":"")+dn[x.getDay()]+" "+iso.slice(8,10)+"-"+iso.slice(5,7)}});
  $("cal_days").innerHTML=days.map(x=>`<button class="${x.o===CAL.day?"":"ghost"} sm" style="width:auto;margin:0" onclick="CAL.day=${x.o};calRender(F.data)">${x.lab}</button>`).join("");
  const D=days.find(x=>x.o===CAL.day).iso,nowS=new Date(Date.now()-new Date().getTimezoneOffset()*6e4).toISOString().slice(0,16).replace("T"," ");
  const dayOf=x=>(x.scheduled_at||x.posted_at||"").slice(0,10);
  const pagesWith=new Set(d.queue.map(x=>x.page_id)),inGroup=new Set(d.pages.filter(p=>p.group).map(p=>p.id));
  const pages=d.pages.filter(p=>pagesWith.has(p.id)||inGroup.has(p.id));
  const items=d.queue.filter(x=>dayOf(x)===D);
  const cls=x=>x.status==="Đã đăng"?"dang":x.status==="Lỗi"?"loi":x.status==="Đang đăng"?"run":x.status==="Đã hẹn trên Facebook"?"hen":
    (x.status.startsWith("Đã duyệt")&&x.scheduled_at&&x.scheduled_at<nowS)?"lo":x.status.startsWith("Đã duyệt")?"hen":"cho";
  let st={pages:pages.length,dang:0,hen:0,loi:0,lo:0,empty:0};const rows=[];
  for(const p of pages){const its=items.filter(x=>x.page_id===p.id).sort((a,b)=>(a.scheduled_at||a.posted_at||"").localeCompare(b.scheduled_at||b.posted_at||""));
    const c={dang:0,hen:0,loi:0,lo:0,run:0,cho:0};its.forEach(x=>c[cls(x)]++);st.dang+=c.dang;st.hen+=c.hen;st.loi+=c.loi;st.lo+=c.lo;if(!its.length)st.empty++;
    const need=!its.length||c.loi||c.lo;if($("cal_att").checked&&!need)continue;
    const sum=!its.length?'<span style="color:#e8a33d">chưa hẹn bài nào</span>':`<span style="color:${c.loi||c.lo?"#ff8a80":"inherit"}">${c.dang?`đã đăng ${c.dang}`:"chưa đăng"}${c.hen?` · hẹn ${c.hen}`:""}${c.loi?` · lỗi ${c.loi}`:""}${c.lo?` · lỡ ${c.lo}`:""}</span>`;
    rows.push(`<tr><td><b>${esc(p.name)}</b></td><td class="muted">${sum}</td><td>${its.map(x=>`<span class="tch ${cls(x)}" title="${esc(x.file+" · "+x.status)}" onclick="calShow('${x.id}')">${esc((x.scheduled_at||x.posted_at||"").slice(11,16)||"—")}${cls(x)==="loi"?" lỗi":cls(x)==="lo"?" lỡ":""}${storyTag(x)}</span>`).join("")}</td></tr>`)}
  $("cal_stats").innerHTML=`<div><b>${st.pages}</b><span>Page</span></div><div><b>${st.dang}</b><span>đã đăng</span></div><div class="g"><b>${st.hen}</b><span>đã hẹn</span></div>
   <div class="r"><b>${st.loi}</b><span>lỗi</span></div><div><b>${st.lo}</b><span>giờ bị lỡ</span></div><div class="o"><b>${st.empty}</b><span>Page chưa có bài</span></div>`;
  $("cal_tbl").innerHTML=rows.length?`<table class="cal"><tr><th>Page</th><th>Trong ngày</th><th>Từng giờ (bấm để xem video)</th></tr>${rows.join("")}</table>`:'<div class="muted" style="padding:14px">Không có Page nào.</div>'}
$("cal_att").onchange=()=>calRender(F.data);
// ---- Trợ lý AI
const AI={tid:"",busy:false};
function mdl(t){let h=esc(t||"").replace(/\*\*(.+?)\*\*/g,"<b>$1</b>").replace(/(^|[^*])\*([^*\n]+)\*/g,"$1<i>$2</i>").replace(/^#{1,4}\s*(.+)$/gm,"<b>$1</b>");
  const lines=h.split("\n");let out="",inl=false;
  for(const l of lines){const m=l.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)$/);
    if(m){if(!inl){out+="<ul>";inl=true}out+="<li>"+m[1]+"</li>"}else{if(inl){out+="</ul>";inl=false}out+=l+"<br>"}}
  if(inl)out+="</ul>";return out.replace(/(<br>)+$/,"")}
function aiCard(c){return `<div class="aicard"><b>📋 Đề xuất: ${esc(c.title)}</b><div class="l">${(c.lines||[]).map(esc).join("<br>")}</div>
  ${(c.warnings||[]).map(w=>`<div class="rvwarn" style="margin:6px 0 0">${esc(w)}</div>`).join("")}
  <div class="frow"><button class="sm" style="width:auto;margin:0;padding:6px 16px" onclick="aiConfirm('${esc(c.id)}',this)">✅ Xác nhận</button><span class="muted" style="font-size:12px">Kiểm tra kỹ rồi bấm Xác nhận – chưa bấm thì chưa có gì chạy.</span></div></div>`}
function aiMsg(m){if(m.role==="card")return aiCard(m.card);
  return `<div class="bub ${m.role==="user"?"u":"a"}">${m.role==="user"?esc(m.text).replace(/\n/g,"<br>"):mdl(m.text)}${m.role!=="user"&&m.by?`<small>${esc(m.by)}</small>`:""}</div>`}
function aiScroll(){const b=$("ai_msgs");b.scrollTop=b.scrollHeight}
async function aiLoad(){const d=await (await fetch("/api/assistant/threads")).json();$("ai_by").textContent=d.by?"AI: "+d.by:"Chưa có khóa AI";$("ai_by").className="badge"+(d.by?"":" bad");
  if(document.activeElement!==$("ai_shop"))$("ai_shop").value=d.shop||"";
  $("ai_threads").innerHTML=d.threads.map(t=>`<div class="aithread ${t.id===AI.tid?"on":""}" onclick="aiOpen('${t.id}')"><span title="${esc(t.title)}">${esc(t.title)}</span><b onclick="event.stopPropagation();aiDel('${t.id}')" title="Xoá">✕</b></div>`).join("")||'<div class="muted" style="font-size:13px">Chưa có cuộc trò chuyện.</div>';
  if(!AI.tid&&!$("ai_msgs").innerHTML)$("ai_msgs").innerHTML=`<div class="bub a">Xin chào! Mình là trợ lý AI của MKT-TALLC. Mình có thể:<ul><li>Trả lời câu hỏi chung, tư vấn bán hàng, quảng cáo</li><li>Viết caption, kịch bản Reels, nội dung quảng cáo</li><li>Tra dữ liệu đăng bài: Page nào lỗi, bài nào đã hẹn… và đề xuất xếp lịch</li><li>Xem tin nhắn khách chưa trả lời</li></ul>Chọn gợi ý bên dưới hoặc gõ câu hỏi.</div>`}
window.aiOpen=async id=>{AI.tid=id;const d=await (await fetch("/api/assistant/thread?id="+encodeURIComponent(id))).json();$("ai_msgs").innerHTML=(d.msgs||[]).map(aiMsg).join("");aiScroll();aiLoad()};
window.aiDel=async id=>{if(!confirm("Xoá cuộc trò chuyện này?"))return;await post("/api/assistant/delete",{id});if(AI.tid===id){AI.tid="";$("ai_msgs").innerHTML=""}aiLoad()};
$("ai_new").onclick=()=>{AI.tid="";$("ai_msgs").innerHTML="";aiLoad();$("ai_text").focus()};
async function aiAsk(text){text=(text||"").trim();if(!text||AI.busy)return;AI.busy=true;$("ai_send").disabled=true;
  $("ai_msgs").insertAdjacentHTML("beforeend",aiMsg({role:"user",text})+`<div class="bub a typing" id="ai_typing">⏳ Đang suy nghĩ…</div>`);aiScroll();$("ai_text").value="";
  try{const r=await post("/api/assistant/ask",{id:AI.tid,text});const j=await r.json().catch(()=>({}));$("ai_typing")?.remove();
    if(!r.ok){$("ai_msgs").insertAdjacentHTML("beforeend",`<div class="bub a"><span class="LỖI">${esc(j.error||"Lỗi")}</span></div>`);return}
    AI.tid=j.id;$("ai_msgs").insertAdjacentHTML("beforeend",(j.new||[]).filter(m=>m.role!=="user").map(aiMsg).join("")||`<div class="bub a muted">(AI không trả lời)</div>`);aiLoad()}
  finally{AI.busy=false;$("ai_send").disabled=false;$("ai_typing")?.remove();aiScroll()}}
$("ai_send").onclick=()=>aiAsk($("ai_text").value);
$("ai_text").addEventListener("keydown",e=>{if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();aiAsk($("ai_text").value)}});
$("ai_quick").onclick=e=>{const b=e.target.closest("b[data-q]");if(!b)return;const q=b.dataset.q;if(q.endsWith(" ")){$("ai_text").value=q;$("ai_text").focus()}else aiAsk(q)};
window.aiConfirm=async(id,btn)=>{if(!confirm("Chạy đề xuất này?"))return;btn.disabled=true;const r=await post("/api/assistant/confirm",{action_id:id});const j=await r.json().catch(()=>({}));
  btn.textContent=r.ok?"✓ "+(j.msg||"Đã chạy"):"Lỗi";if(!r.ok)alert(j.error||"Lỗi")};
$("ai_shopsave").onclick=async()=>{await post("/api/assistant/shop",{text:$("ai_shop").value});alert("Đã lưu thông tin shop")};
// ---- Tin nhắn khách
const IB={pid:"",convs:[],cid:""};
const ibTime=t=>{if(!t)return"";const d=new Date(t);return isNaN(d)?t:d.toLocaleString("vi-VN",{hour:"2-digit",minute:"2-digit",day:"2-digit",month:"2-digit"})};
function ibPages(){const ps=(F.data?.pages||[]).filter(p=>p.method==="browser"&&p.browser_account);
  const cur=$("ib_page").value||IB.pid;$("ib_page").innerHTML='<option value="">– Chọn Page –</option>'+ps.map(p=>`<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("");
  if(cur)$("ib_page").value=cur}
async function ibLoad(){if(!F.data)await loadFb();ibPages();if($("ib_page").value)ibList(false)}
async function ibList(fresh){IB.pid=$("ib_page").value;if(!IB.pid){$("ib_convs").innerHTML='<span class="muted">Chọn Page để xem tin nhắn.</span>';return}
  $("ib_status").textContent="Đang tải tin nhắn từ Facebook…";
  const r=await post("/api/inbox/list",{page_id:IB.pid,fresh});const j=await r.json().catch(()=>({}));
  if(!r.ok){$("ib_status").innerHTML=`<span class="LỖI">${esc(j.error||"Lỗi")}</span>`;return}
  IB.convs=j.convs||[];$("ib_auto").checked=!!j.cfg.auto;if(document.activeElement!==$("ib_kb"))$("ib_kb").value=j.cfg.kb||"";
  const todo=IB.convs.filter(c=>c.messages.length&&!c.messages[c.messages.length-1].from_page).length;
  $("ib_status").textContent=`${IB.convs.length} cuộc trò chuyện · ${todo} chưa trả lời`;$("ninbox").textContent=todo||"";
  $("ib_convs").innerHTML=IB.convs.map(c=>{const last=c.messages[c.messages.length-1]||{};const need=last.text!==undefined&&!last.from_page;
    return `<div class="ibc ${c.id===IB.cid?"on":""}" onclick="ibOpen('${esc(c.id)}')"><div style="display:flex;gap:6px"><b style="flex:1">${esc(c.name)}</b><span class="muted" style="font-size:11.5px">${esc(ibTime(c.updated))}</span></div>
     <div class="t">${last.from_page?"Shop: ":""}${esc(last.text||"(ảnh / tệp)")}</div>${need?'<span class="badge mid" style="font-size:11px">chưa trả lời</span>':""}</div>`}).join("")||'<span class="muted">Chưa có tin nhắn.</span>';
  if(IB.cid)ibOpen(IB.cid,true)}
window.ibOpen=(id,keep)=>{IB.cid=id;const c=IB.convs.find(x=>x.id===id);if(!c)return;
  $("ib_head").innerHTML=`<b>${esc(c.name)}</b> <span class="muted" style="font-size:12px">· cập nhật ${esc(ibTime(c.updated))}</span>`;
  $("ib_msgs").innerHTML=c.messages.map(m=>`<div class="bub ${m.from_page?"u":"a"}">${esc(m.text||"(ảnh / tệp đính kèm)").replace(/\n/g,"<br>")}<small>${m.from_page?"Shop":"Khách"} · ${esc(ibTime(m.at))}</small></div>`).join("");
  const b=$("ib_msgs");b.scrollTop=b.scrollHeight;if(!keep)$("ib_text").value="";
  document.querySelectorAll(".ibc").forEach(x=>x.classList.toggle("on",x.getAttribute("onclick").includes(id)))};
$("ib_page").onchange=()=>{IB.cid="";ibList(false)};$("ib_refresh").onclick=()=>ibList(true);
$("ib_draft").onclick=async()=>{if(!IB.cid)return alert("Chọn một cuộc trò chuyện");$("ib_draft").disabled=true;$("ib_draft").textContent="✨ Đang soạn…";
  try{const r=await post("/api/inbox/draft",{page_id:IB.pid,conv_id:IB.cid});const j=await r.json().catch(()=>({}));if(!r.ok)return alert(j.error||"Lỗi");$("ib_text").value=j.text||""}
  finally{$("ib_draft").disabled=false;$("ib_draft").textContent="✨ AI soạn trả lời"}};
$("ib_send").onclick=async()=>{const c=IB.convs.find(x=>x.id===IB.cid);const text=$("ib_text").value.trim();if(!c||!text)return alert("Chọn cuộc trò chuyện và nhập nội dung");
  if(!confirm(`Gửi tin nhắn này cho ${c.name}?\n\n${text}`))return;$("ib_send").disabled=true;
  try{const r=await post("/api/inbox/send",{page_id:IB.pid,psid:c.psid,text});const j=await r.json().catch(()=>({}));if(!r.ok)return alert(j.error||"Lỗi");$("ib_text").value="";ibList(true)}
  finally{$("ib_send").disabled=false}};
$("ib_auto").onchange=async()=>{if(!IB.pid){$("ib_auto").checked=false;return}
  if($("ib_auto").checked&&!confirm("Bật tự trả lời bằng AI cho Page này?\n\nKhi app đang mở, mỗi 3 phút AI sẽ tự trả lời tin nhắn khách chưa được trả lời (trong 24 giờ, tối đa 3 tin/khách/ngày), kể cả tin đang chờ hiện tại. AI không bịa giá – nên điền Thông tin shop trước.")){$("ib_auto").checked=false;return}
  await post("/api/inbox/page",{page_id:IB.pid,auto:$("ib_auto").checked})};
$("ib_kbsave").onclick=async()=>{if(!IB.pid)return alert("Chọn Page");await post("/api/inbox/page",{page_id:IB.pid,kb:$("ib_kb").value});alert("Đã lưu")};

window.calShowHtml=html=>{let m=$("calmodal");if(!m){m=document.createElement("div");m.id="calmodal";document.body.appendChild(m)}
  m.innerHTML=`<div style="position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:950;display:flex;align-items:center;justify-content:center" onclick="if(event.target===this)this.parentElement.innerHTML=''">
   <div class="card" style="width:760px;max-height:85vh;overflow:auto;position:relative"><button class="ghost sm" style="width:auto;margin:0;position:absolute;right:12px;top:12px" onclick="$('calmodal').innerHTML=''">✕</button>${html}</div></div>`};
window.calShow=id=>{const x=F.data.queue.find(q=>q.id===id);if(!x)return;let m=$("calmodal");if(!m){m=document.createElement("div");m.id="calmodal";document.body.appendChild(m)}
  m.innerHTML=`<div style="position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:950;display:flex;align-items:center;justify-content:center" onclick="if(event.target===this)this.parentElement.innerHTML=''">
   <div class="card" style="width:560px;max-height:85vh;overflow:auto"><div class="frow" style="margin-top:0"><h2 style="margin:0">${esc(x.file)}</h2><button class="ghost sm" style="width:auto;margin:0 0 0 auto" onclick="$('calmodal').innerHTML=''">✕</button></div>
   <div class="muted">${esc(x.page_name)} · <span class="st2 ${stc(x.status)}">${esc(x.status)}</span>${x.scheduled_at?" · hẹn "+esc(x.scheduled_at):""}${x.url?` · <a href="${esc(x.url)}" target="_blank" rel="noopener">Xem bài ↗</a>`:""}</div>
   <div style="font-weight:600;margin-top:8px">${esc(x.title||"")}</div><div style="white-space:pre-wrap;font-size:13px;margin-top:4px;max-height:160px;overflow:auto">${esc(x.caption||"")}</div>
   ${storyBox(x)}${x.status.startsWith("Đã duyệt")?`<button class="ghost sm" style="width:auto;margin:6px 0 0" onclick="fbHold('${esc(x.id)}')">⏹ Dừng bài này</button>`:""}
   ${stepsHtml(x)}${logHtml(x)}${x.error?`<div class="LỖI" style="font-size:12.5px">${errHtml(x.error.slice(0,400))}</div>`:""}</div></div>`};
function renderProg(d){const b=d.batch,tot=b.total||0;$("pg_bar").style.width=tot?Math.round((b.done+b.error)/tot*100)+"%":"0";
  $("pg_sum").innerHTML=tot?`<b>${b.done+b.error}/${tot} bài</b> · <span style="color:var(--acc)">${b.done} đã đăng</span> · <span class="LỖI">${b.error} lỗi</span> · ${b.waiting} đang chờ · bắt đầu ${esc(b.started)}${b.by?" bởi "+esc(b.by):""}`:"Chưa có đợt đăng nào. Vào Post bài → Tạo bài đăng.";
  const now=d.queue.filter(x=>x.status==="Đang đăng"||x.status==="Đang viết nội dung");
  const bset=d.batch.items||[];
  $("pg_now").innerHTML=(now.map(x=>{const pg=d.pages.find(p=>p.id===x.page_id)||{},acc=d.accounts.find(a=>a.id===pg.browser_account)||{};
    const idx=bset.indexOf(x.id);const kind=x.post_type||pg.post_type||"reel";
    return `<div class="nowcard"><div class="hd"><span class="spin">⟳</span><b>Đang làm${acc.name?" ("+esc(acc.name)+")":""}: ${idx>=0?`bài ${idx+1}/${bset.length}`:""} · ${esc(x.page_name)}</b>
     <span class="badge" style="margin-left:auto">${pg.method==="api"?"API":"Trình duyệt"} · ${kind==="reel"?"Reels":"Bài viết"}${x.scheduled_at?" · Hẹn "+esc(x.scheduled_at.slice(11)):""}</span></div>
     <div class="cap">"${esc((x.title||x.caption||"").slice(0,90))}" · ${esc(x.file)}</div>${logHtml(x)}
     ${x.status==="Đang đăng"&&pg.browser_account?`<button class="ghost sm" style="width:auto;margin-top:6px" onclick="brOpen('${esc(pg.browser_account)}')">🖥 Xem trực tiếp trong trình duyệt</button>`:""}</div>`}).join(""))
    ||(d.busy.length?`<div class="muted">⟳ ${esc(d.busy.join(" · "))}</div>`:rateNote(d)||"Không có bài nào đang đăng.");
  const wait=d.queue.filter(x=>x.status.startsWith("Đã duyệt"));
  wait.sort((a,b)=>(a.scheduled_at||"").localeCompare(b.scheduled_at||""));
  $("pg_wait").innerHTML=wait.slice(0,30).map(x=>`<div class="li"><b>${esc(x.page_name)}</b> · ${esc(x.file)}${x.scheduled_at?` <span class="badge mid">⏰ ${esc(x.scheduled_at.slice(11))} ${esc(x.scheduled_at.slice(8,10))}/${esc(x.scheduled_at.slice(5,7))}</span>`:` <span class="muted">· chờ lượt</span>`}</div>`).join("")||'<div style="text-align:center;padding:20px">Hàng chờ trống</div>';
  const done=d.queue.filter(x=>x.status==="Đã đăng"||x.status==="Lỗi"||x.status==="Đã hẹn trên Facebook").sort((a,b)=>(b.posted_at||b.created).localeCompare(a.posted_at||a.created));
  $("pg_done").innerHTML=done.slice(0,20).map(x=>`<div class="li"><span class="st2 ${stc(x.status)}">${esc(x.status)}</span> <b>${esc(x.page_name)}</b> · ${esc(x.file)} ${x.url?`<a href="${esc(x.url)}" target="_blank" rel="noopener">↗</a>`:""}${stepsHtml(x)}${x.error?`<small class="LỖI">${errHtml(x.error.slice(0,400))}</small>`:""}</div>`).join("")||'<div style="text-align:center;padding:20px">Chưa có bài nào xong</div>';}


// ---------------- Tìm 1688 bằng ảnh
const S8={img:"",res:[],det:null};
const toData=f=>new Promise((ok,bad)=>{const r=new FileReader();r.onload=()=>ok(r.result);r.onerror=bad;r.readAsDataURL(f)});
async function shrink(dataUrl,max=1600){return new Promise(ok=>{const im=new Image();im.onload=()=>{const k=Math.min(1,max/Math.max(im.width,im.height));
  if(k>=1&&dataUrl.length<4e6){ok(dataUrl);return}const c=document.createElement("canvas");c.width=Math.round(im.width*k);c.height=Math.round(im.height*k);
  c.getContext("2d").drawImage(im,0,0,c.width,c.height);ok(c.toDataURL("image/jpeg",.9))};im.onerror=()=>ok(dataUrl);im.src=dataUrl})}
function dropZone(zone,file,onFiles){zone.onclick=()=>file.click();file.onchange=()=>onFiles([...file.files]);
  zone.addEventListener("dragover",e=>{e.preventDefault();zone.classList.add("over")});zone.addEventListener("dragleave",()=>zone.classList.remove("over"));
  zone.addEventListener("drop",e=>{e.preventDefault();zone.classList.remove("over");onFiles([...e.dataTransfer.files].filter(f=>f.type.startsWith("image/")))})}
document.addEventListener("paste",e=>{const files=[...(e.clipboardData||{}).items||[]].filter(i=>i.type.startsWith("image/")).map(i=>i.getAsFile());if(!files.length)return;
  if(!$("v_s1688").classList.contains("hide")){e.preventDefault();s8Set(files[0])}else if(!$("v_imged").classList.contains("hide")){e.preventDefault();ieAdd(files)}});
async function s8Set(f){S8.img=await shrink(await toData(f));$("s8_prev").src=S8.img;$("s8_prev").classList.remove("hide");$("s8_msg").textContent="Đã có ảnh – bấm Tìm trên 1688."}
dropZone($("s8_drop"),$("s8_file"),fs=>fs[0]&&s8Set(fs[0]));
const s8img=u=>u?"/api/1688/img?u="+encodeURIComponent(u):"";
async function s8post(a,b){const r=await post("/api/1688/"+a,b);const j=await r.json().catch(()=>({}));if(!r.ok){const e=new Error(j.error||"Lỗi");e.need=j.need;throw e}return j}
$("s8_show").onclick=async()=>{await s8post("show",{});alert("Đã mở Google Chrome (cửa sổ thường) ở trang đăng nhập 1688.\n1. Đăng nhập tài khoản 1688 (quét mã QR bằng app 1688/Taobao hoặc mật khẩu).\n2. Đăng nhập xong thì ĐÓNG cửa sổ Chrome đó.\n3. Quay lại đây bấm Tìm – app dùng lại đăng nhập này.")};
$("s8_go").onclick=async()=>{if(!S8.img){alert("Dán hoặc chọn ảnh trước");return}const b=$("s8_go");b.disabled=true;
  $("s8_msg").innerHTML="⟳ Đang tìm trên 1688 (20–60 giây)…";$("s8_res").innerHTML='<div class="muted">Đang tìm…</div>';
  try{const j=await s8post("search",{image:S8.img,visible:$("s8_vis").checked});S8.res=j.results;s8Render();$("s8_msg").textContent=`Tìm thấy ${j.results.length} sản phẩm.`}
  catch(e){$("s8_msg").innerHTML=`<span class="LỖI">${esc(e.message)}</span>`+(e.need?' <button class="ghost sm" style="width:auto" onclick="$(\'s8_show\').click()">Mở cửa sổ 1688</button>':"");$("s8_res").innerHTML=""}
  finally{b.disabled=false}};
function s8Render(){$("s8_sum").textContent=S8.res.length?`${S8.res.length} sản phẩm`:"";
  $("s8_res").innerHTML=S8.res.map((r,i)=>`<div class="pc"><img src="${esc(s8img(r.image))}" loading="lazy" onerror="this.style.opacity=.2"><div class="b">
   <div style="font-weight:600;max-height:3.6em;overflow:hidden">${esc(r.title||"(không có tiêu đề)")}</div><div class="pr">${r.price?"¥"+esc(r.price):""}</div>
   <div class="muted" style="font-size:12px">${esc(r.shop||"")}${r.sold?" · "+esc(r.sold):""}${r.moq?" · "+esc(r.moq):""}</div>
   <div style="display:flex;gap:6px;margin-top:auto"><button onclick="s8Detail('${esc(r.offer_id)}')">Xem chi tiết & ảnh</button><a class="ghost" href="${esc(r.url)}" target="_blank" rel="noopener" style="padding:5px 8px">1688 ↗</a></div></div></div>`).join("")||'<div class="muted">Không có kết quả.</div>'}
$("s8_open").onclick=()=>{const v=$("s8_link").value.trim();if(v)s8Detail(v)};
window.s8Detail=async oid=>{const box=$("s8_detail");box.classList.remove("hide");box.innerHTML='<div class="muted">⟳ Đang mở trang sản phẩm trên 1688 và lấy mô tả + ảnh (20–60 giây)…</div>';box.scrollIntoView({behavior:"smooth"});
  try{S8.det=await s8post("detail",{offer:oid,visible:$("s8_vis").checked});s8DetRender()}catch(e){box.innerHTML=`<span class="LỖI">${esc(e.message)}</span>`+(e.need?' <button class="ghost sm" style="width:auto" onclick="$(\'s8_show\').click()">Mở cửa sổ 1688</button>':"")}};
function s8DetRender(){const d=S8.det,all=[...d.main_images.map(u=>[u,"Ảnh chính"]),...d.desc_images.map(u=>[u,"Ảnh mô tả"])];
  $("s8_detail").innerHTML=`<div class="frow" style="margin-top:0;align-items:flex-start"><div style="flex:1"><h2 style="margin:0 0 4px">${esc(d.title||"Sản phẩm "+d.offer_id)}</h2>
   <div class="muted">${esc(d.shop||"")} · <a href="${esc(d.url)}" target="_blank" rel="noopener">Mở trên 1688 ↗</a></div>${d.price?`<div class="pr" style="color:#ff9e7a;margin-top:4px">${esc(d.price)}</div>`:""}</div>
   <button class="ghost" style="width:auto;margin:0" onclick="$('s8_detail').classList.add('hide')">Đóng</button></div>
   <details open style="margin-top:8px"><summary><b>Mô tả & thuộc tính</b></summary>${d.attrs.length?`<ul style="margin:6px 0;columns:2;font-size:13px">${d.attrs.map(a=>`<li>${esc(a)}</li>`).join("")}</ul>`:""}
    ${d.desc?`<div style="white-space:pre-wrap;font-size:13px;max-height:220px;overflow:auto;border:1px solid #2e3136;border-radius:8px;padding:8px">${esc(d.desc)}</div>`:'<div class="muted">Shop không ghi mô tả chữ (mô tả nằm trong ảnh bên dưới).</div>'}
    <div style="margin-top:8px"><button class="ghost sm" style="width:auto" id="s8_tr">🌐 Dịch sang tiếng Việt (Gemini)</button></div><div id="s8_vi" style="white-space:pre-wrap;font-size:13px;margin-top:6px">${esc(d.vi||"")}</div></details>
   <div class="frow"><b>${all.length} ảnh</b> <span class="muted">(${d.main_images.length} ảnh chính · ${d.desc_images.length} ảnh mô tả)</span>
    <label class="chk" style="margin:0"><input type="checkbox" id="s8_all" checked> Chọn tất cả</label>
    <button class="ghost" style="width:auto;margin:0 0 0 auto" id="s8_ai">🎨 Chuyển ảnh đã chọn sang chỉnh ảnh AI Muse</button>
    <button style="width:auto;margin:0" id="s8_dl">⬇ Tải ảnh đã chọn về máy</button></div>
   <div class="frow" style="margin-top:4px"><span class="flab">📁 Lưu vào</span><input class="s8root" style="max-width:420px" readonly value="${esc(S8.root||"")}">
    <button class="ghost sm imgpick" style="width:auto;margin:0;padding:6px 12px">Chọn thư mục…</button><button class="ghost sm imgopen" style="width:auto;margin:0;padding:6px 12px">📂 Mở</button></div>
   <div class="igrid">${all.map(([u,k],i)=>`<div class="ic"><input type="checkbox" class="s8c" data-u="${esc(u)}" checked><img src="${esc(s8img(u))}" loading="lazy" onclick="window.open(this.src)" title="${k}">
    <div class="ia"><span class="muted" style="font-size:11px">${i+1}·${k}</span><a class="ghost" href="${esc(s8img(u))}&dl=1" title="Tải ảnh này">⬇</a><button class="ghost" onclick="ieFromUrl('${esc(u)}')" title="Chỉnh ảnh này bằng AI Muse">🎨</button></div></div>`).join("")}</div>`;
  $("s8_ai").onclick=()=>{const urls=[...document.querySelectorAll(".s8c:checked")].map(c=>c.dataset.u);if(!urls.length){alert("Chưa chọn ảnh nào");return}
    IE.imgs=urls.slice(0,30);nav("imged");$("ie_sep").checked=true;$("ie_prompt").focus()};
  imgRootUI();
  $("s8_all").onchange=e=>document.querySelectorAll(".s8c").forEach(c=>c.checked=e.target.checked);
  $("s8_tr").onclick=async()=>{$("s8_vi").textContent="⟳ Gemini đang dịch…";try{const j=await s8post("translate",{meta:d});d.vi=j.vi;$("s8_vi").textContent=j.vi}catch(e){$("s8_vi").textContent="Lỗi: "+e.message}};
  $("s8_dl").onclick=async()=>{const urls=[...document.querySelectorAll(".s8c:checked")].map(c=>c.dataset.u);if(!urls.length){alert("Chưa chọn ảnh nào");return}
    $("s8_dl").disabled=true;$("s8_dl").textContent="⟳ Đang tải…";
    try{const j=await s8post("download",{offer:d.offer_id,urls,meta:d,open:true});alert(`Đã tải ${j.saved}/${urls.length} ảnh + file mo_ta.txt vào:\n${j.folder}`+(j.errors.length?`\nLỗi: ${j.errors.join("; ")}`:""))}
    catch(e){alert(e.message)}finally{$("s8_dl").disabled=false;$("s8_dl").textContent="⬇ Tải ảnh đã chọn về máy"}}}
// ---------------- Chỉnh ảnh ChatGPT
const IE={imgs:[],timer:null,presets:[]};
async function ieAdd(files){for(const f of files.slice(0,30-IE.imgs.length))IE.imgs.push(await shrink(await toData(f),2048));ieThumbs()}
window.ieFromUrl=u=>{IE.imgs.push(u);nav("imged");ieThumbs()};
window.ieFromFile=p=>{IE.imgs=[p];ieThumbs();window.scrollTo({top:0,behavior:"smooth"})};
function ieThumbs(){$("ie_imgs").innerHTML=IE.imgs.map((s,i)=>`<div class="thumb"><img src="${esc(s.startsWith("http")?s8img(s):s.startsWith("data:")?s:"/api/img/file?p="+encodeURIComponent(s))}"><b onclick="IE.imgs.splice(${i},1);ieThumbs()">✕</b></div>`).join("")+(IE.imgs.length>1?`<button class="ghost sm" style="width:auto;margin:0;padding:5px 10px" onclick="IE.imgs=[];ieThumbs()">Bỏ hết ${IE.imgs.length} ảnh</button>`:"")||'<span class="muted">Chưa có ảnh</span>'}
dropZone($("ie_drop"),$("ie_file"),fs=>ieAdd(fs));
async function imgRootUI(){try{const d=await (await fetch("/api/img/jobs")).json();S8.root=d.root;
  document.querySelectorAll(".s8root,#ie_root").forEach(i=>i.value=d.root)}catch(e){}}
document.addEventListener("click",async e=>{if(e.target.classList.contains("imgpick")){const r=await post("/api/img/folder",{pick:true});const j=await r.json();
  if(!r.ok){alert(j.error||"Lỗi");return}if(j.cancel)return;S8.root=j.root;document.querySelectorAll(".s8root,#ie_root").forEach(i=>i.value=j.root)}
  if(e.target.classList.contains("imgopen"))post("/api/img/open",{path:S8.root||""})});
async function imgLoad(){const d=await (await fetch("/api/img/jobs")).json();IE.presets=d.presets;S8.root=d.root;$("ie_root").value=d.root;
  $("ie_prov").textContent=d.provider?(d.provider_label||d.provider):"Chưa có khóa chỉnh ảnh";
  $("ie_prov").className="badge"+(d.provider?"":" bad");
  $("ie_warn").classList.toggle("hide",!!d.provider);$("ie_warn").innerHTML="Chưa có khóa chỉnh ảnh – vào <b>Cài đặt</b> nhập khóa <b>Vercel AI Gateway</b> (vercel.com → AI Gateway → API Keys, cần nạp AI Gateway Credit) hoặc khóa AI Muse.";
  IE.groups=d.groups||[];if(!IE.sel)IE.sel=new Set();ieChips();
  ieThumbs();
  const fu=p=>"/api/img/file?p="+encodeURIComponent(p);
  $("ie_jobs").innerHTML=d.jobs.map(j=>`<div style="border-top:1px solid #2e3136;padding:10px 0"><div class="frow" style="margin:0"><input type="checkbox" class="iej" data-j="${esc(j.id)}" ${IE.jpick.has(j.id)?"checked":""} ${j.status==="Đang chỉnh"?"disabled":""} style="width:18px;height:18px;margin:0" title="Chọn việc này"><span class="st2 ${j.status==="Xong"?"done":j.status==="Lỗi"?"err":"appr"}">${esc(j.status)}</span>
    <span class="muted">${esc(j.created)}${j.model?" · "+esc(j.model):""}</span><span style="flex:1;font-size:13px">${esc(j.prompt.slice(0,160))}</span>
    ${j.status==="Lỗi"?`<button class="sm" style="width:auto;margin:0" onclick="ieRetry(['${j.id}'])">🔁 Thử lại</button>`:""}<button class="ghost sm" style="width:auto;margin:0" onclick="imgDel('${j.id}')">Xoá</button></div>
    ${j.error?`<div class="LỖI" style="font-size:13px">${esc(j.error)}</div>`:""}
    <div class="igrid">${j.sources.map(p=>`<div class="ic" style="opacity:.6"><img src="${fu(p)}" title="Ảnh gốc"><div class="ia"><span class="muted" style="font-size:11px">Ảnh gốc</span></div></div>`).join("")}
     ${j.status==="Đang chỉnh"?`<div class="ic" style="display:flex;align-items:center;justify-content:center;min-height:150px;padding:8px;text-align:center">⟳ ${esc(j.note||"AI đang chỉnh…")}</div>`:""}
     ${j.outputs.map((p,k)=>{const c=(j.checks||[])[k];return `<div class="ic"><input type="checkbox" class="iec" data-p="${esc(p)}" ${IE.pick.has(p)?"checked":""}><img src="${fu(p)}" onclick="window.open(this.src)">
      ${c&&c.score!=null?`<div style="padding:4px 6px;font-size:12px" title="${esc((c.differences||[]).join("; "))}"><span class="badge ${c.ok?"":"bad"}">${c.ok?"✓":"⚠"} Giống gốc ${c.score}%</span>${c.retries?` <span class="muted">· chỉnh lại ${c.retries} lần</span>`:""}${!c.ok&&c.differences.length?`<div class="LỖI" style="font-size:11.5px">${esc(c.differences.join("; "))}</div>`:""}</div>`:""}
      <div class="ia"><a class="ghost" href="${fu(p)}&dl=1">⬇ Tải</a><button class="ghost" onclick="ieFromFile('${esc(p.replace(/\\/g,"\\\\"))}')">✎ Chỉnh tiếp</button></div></div>`}).join("")}</div></div>`).join("")||'<div class="muted">Chưa có.</div>';
  IE.jobs=d.jobs;for(const id of [...IE.jpick])if(!d.jobs.some(j=>j.id===id&&j.status!=="Đang chỉnh"))IE.jpick.delete(id);ieJPickUI();
  IE.outs=d.jobs.flatMap(j=>j.outputs);for(const p of [...IE.pick])if(!IE.outs.includes(p))IE.pick.delete(p);iePickUI();
  const run=d.jobs.filter(j=>j.status==="Đang chỉnh").length;$("nimg").textContent=run||"";
  clearTimeout(IE.timer);if(run)IE.timer=setTimeout(imgLoad,4000)}

// ---- Mẫu yêu cầu chọn nhiều
const ieMine=()=>{try{return JSON.parse(localStorage.getItem("mkt_img_mine")||"[]")}catch(e){return[]}};
const ieMineSave=v=>{try{localStorage.setItem("mkt_img_mine",JSON.stringify(v))}catch(e){}};
function ieAllGroups(){const m=ieMine();return [...(m.length?[{g:"⭐ Mẫu của tôi",one:false,mine:true,items:m}]:[]),...(IE.groups||[])]}
function ieChips(){const G=ieAllGroups();$("ie_presets").innerHTML=G.map((g,gi)=>`<div class="ipg"><div class="igt">${g.one?"● ":""}${esc(g.g)}${g.one?' <span style="font-weight:400">(chọn 1)</span>':""}</div><div class="chips">${
  g.items.map((it,ii)=>{const k=g.g+"|"+it.l;return `<span class="chip ${IE.sel.has(k)?"on":""}" title="${esc(it.t)}" onclick="ieTog(${gi},${ii})">${esc(it.l)}${g.mine?`<span class="x" title="Xoá mẫu" onclick="event.stopPropagation();ieDelMine(${ii})">✕</span>`:""}</span>`}).join("")}</div></div>`).join("");ieCompose()}
window.ieTog=(gi,ii)=>{const g=ieAllGroups()[gi],it=g.items[ii],k=g.g+"|"+it.l;
  if(IE.sel.has(k))IE.sel.delete(k);else{if(g.one)g.items.forEach(x=>IE.sel.delete(g.g+"|"+x.l));IE.sel.add(k);if(it.size)$("ie_size").value=it.size}ieChips()};
window.ieDelMine=ii=>{const m=ieMine();const it=m.splice(ii,1)[0];ieMineSave(m);if(it)IE.sel.delete("⭐ Mẫu của tôi|"+it.l);ieChips()};
function ieCompose(){const parts=[];for(const g of ieAllGroups())for(const it of g.items)if(IE.sel.has(g.g+"|"+it.l))parts.push(it.t);
  const extra=$("ie_prompt").value.trim();if(extra)parts.push(extra);
  const txt=parts.length>1?"Thực hiện đồng thời các yêu cầu sau:\n"+parts.map((t,i)=>`${i+1}. ${t}`).join("\n"):(parts[0]||"");
  $("ie_preview").textContent=txt||"(chưa có yêu cầu)";$("ie_cnt").textContent=IE.sel.size?`Đã chọn ${IE.sel.size} yêu cầu`:"";return txt}
$("ie_prompt").addEventListener("input",ieCompose);
$("ie_clear").onclick=()=>{IE.sel.clear();ieChips()};
$("ie_save").onclick=()=>{const t=ieCompose();if(!t){alert("Chọn hoặc gõ yêu cầu trước");return}
  const l=prompt("Đặt tên cho mẫu này (ví dụ: Ảnh chính Shopee nền trắng):");if(!l)return;const m=ieMine().filter(x=>x.l!==l);m.push({l:l.slice(0,40),t});ieMineSave(m);ieChips()};
IE.pick=new Set();IE.outs=[];IE.jpick=new Set();IE.jobs=[];
function ieJPickUI(){const ok=IE.jobs.filter(j=>j.status!=="Đang chỉnh"),n=IE.jpick.size,t=ok.length,ne=ok.filter(j=>j.status==="Lỗi").length;
  $("ie_jbar").classList.toggle("hide",!IE.jobs.length);$("ie_jall").checked=t>0&&n===t;$("ie_jall").indeterminate=n>0&&n<t;
  $("ie_jcnt").textContent=`Đã chọn ${n}/${t} việc`;$("ie_jerr").textContent=`Chọn các việc lỗi (${ne})`;$("ie_jerr").disabled=!ne;
  ["ie_jretry","ie_jload","ie_jdel"].forEach(id=>$(id).disabled=!n)}
$("ie_jobs").addEventListener("change",e=>{if(!e.target.classList.contains("iej"))return;const id=e.target.dataset.j;e.target.checked?IE.jpick.add(id):IE.jpick.delete(id);ieJPickUI()});
const ieJSet=ids=>{IE.jpick=new Set(ids);document.querySelectorAll(".iej").forEach(c=>c.checked=IE.jpick.has(c.dataset.j));ieJPickUI()};
$("ie_jall").onchange=()=>ieJSet($("ie_jall").checked?IE.jobs.filter(j=>j.status!=="Đang chỉnh").map(j=>j.id):[]);
$("ie_jerr").onclick=()=>ieJSet(IE.jobs.filter(j=>j.status==="Lỗi").map(j=>j.id));
window.ieRetry=async ids=>{const r=await post("/api/img/retry",{ids});const j=await r.json().catch(()=>({}));
  if(!r.ok){alert(j.error||"Lỗi");return}if(!j.retried)alert("Không có việc nào thử lại được (đang chỉnh hoặc mất ảnh gốc)");
  ids.forEach(i=>IE.jpick.delete(i));imgLoad()};
$("ie_jretry").onclick=()=>IE.jpick.size&&ieRetry([...IE.jpick]);
$("ie_jload").onclick=()=>{const src=IE.jobs.filter(j=>IE.jpick.has(j.id)).flatMap(j=>j.sources);if(!src.length)return;
  IE.imgs=[...new Set(src)].slice(0,30);if(IE.imgs.length>1)$("ie_sep").checked=true;ieThumbs();window.scrollTo({top:0,behavior:"smooth"});$("ie_prompt").focus()};
$("ie_jdel").onclick=async()=>{const n=IE.jpick.size;if(!n||!confirm(`Xoá ${n} việc đã chọn khỏi danh sách? (Ảnh đã chỉnh vẫn còn trong thư mục)`))return;
  await post("/api/img/delete_many",{ids:[...IE.jpick]});IE.jpick.clear();imgLoad()};

function iePickUI(){const n=IE.pick.size,t=IE.outs.length;$("ie_selbar").classList.toggle("hide",!t);
  $("ie_all").checked=t>0&&n===t;$("ie_all").indeterminate=n>0&&n<t;$("ie_pcnt").textContent=t?`Đã chọn ${n}/${t} ảnh`:"";
  ["ie_redo","ie_copy","ie_delsel"].forEach(id=>$(id).disabled=!n)}
$("ie_jobs").addEventListener("change",e=>{if(!e.target.classList.contains("iec"))return;const p=e.target.dataset.p;e.target.checked?IE.pick.add(p):IE.pick.delete(p);iePickUI()});
$("ie_all").onchange=()=>{IE.pick=new Set($("ie_all").checked?IE.outs:[]);document.querySelectorAll(".iec").forEach(c=>c.checked=IE.pick.has(c.dataset.p));iePickUI()};
$("ie_redo").onclick=()=>{if(!IE.pick.size)return;IE.imgs=[...IE.pick].slice(0,30);$("ie_sep").checked=true;ieThumbs();window.scrollTo({top:0,behavior:"smooth"});$("ie_prompt").focus()};
$("ie_copy").onclick=async()=>{const r=await post("/api/img/copy",{paths:[...IE.pick]});const j=await r.json().catch(()=>({}));
  if(!r.ok){alert(j.error||"Lỗi");return}if(!j.cancel)alert(`Đã lưu ${j.copied} ảnh vào ${j.folder}`)};
$("ie_delsel").onclick=async()=>{const n=IE.pick.size;if(!n||!confirm(`Xoá ${n} ảnh đã chọn khỏi máy? Không khôi phục được.`))return;
  await post("/api/img/delfiles",{paths:[...IE.pick]});IE.pick.clear();imgLoad()};
window.imgDel=async id=>{await post("/api/img/delete",{id});imgLoad()};
$("ie_open").onclick=()=>post("/api/img/open",{});
$("ie_go").onclick=async()=>{if(!IE.imgs.length){alert("Thêm ít nhất 1 ảnh");return}const p=ieCompose();if(!p){alert("Chọn ít nhất 1 yêu cầu hoặc gõ yêu cầu");return}
  const r=await post("/api/img/edit",{images:IE.imgs,prompt:p,size:$("ie_size").value,quality:$("ie_q").value,n:+$("ie_n").value,
    keep:$("ie_keep").checked,check:$("ie_check").checked,separate:$("ie_sep").checked});const j=await r.json().catch(()=>({}));
  if(!r.ok){alert(j.error||"Lỗi");return}imgLoad()};
// ---------------- Chỉ dùng trên Google Chrome
(function(){const ua=navigator.userAgent;const chrome=/Chrome\//.test(ua)&&!/Edg\/|OPR\/|coc_coc|CocCoc|YaBrowser|SamsungBrowser|Vivaldi/i.test(ua)&&(!navigator.brave);
  if(!chrome){const d=document.createElement("div");d.id="onlychrome";
   d.innerHTML='<div class="card" style="max-width:520px;text-align:center"><h2>MKT-TALLC chỉ dùng trên Google Chrome</h2><p class="muted">Trình duyệt này không được hỗ trợ. Hãy mở MKT-TALLC bằng cách bấm đúp <b>MKT-TALLC.exe</b> (app tự mở bằng Chrome), hoặc copy địa chỉ <b>'+location.href+'</b> sang Google Chrome.</p><p><a href="https://www.google.com/chrome/" target="_blank" rel="noopener">Tải Google Chrome</a></p></div>';
   d.style.cssText="position:fixed;inset:0;z-index:999;background:rgba(10,11,13,.96);display:flex;align-items:center;justify-content:center;padding:20px";
   document.body.appendChild(d)}})();
// ---------------- Ứng dụng (cửa sổ riêng, khay hệ thống)
async function loadDesk(){try{const d=await (await fetch("/api/desktop")).json();$("ds_tray").checked=d.tray_on_close;$("ds_auto").checked=d.autostart;
  $("ds_auto").disabled=!d.windows;$("ds_note").textContent=d.desktop?"MKT-TALLC chạy trong cửa sổ ứng dụng của Google Chrome. Thoát hẳn: chuột phải biểu tượng MKT-TALLC ở khay → Thoát hẳn.":"Đang mở trong tab Google Chrome. Bấm đúp MKT-TALLC.exe để mở dạng cửa sổ ứng dụng."}catch(e){}}
for(const id of ["ds_tray","ds_auto"])$(id).onchange=async()=>{const r=await post("/api/desktop",{tray_on_close:$("ds_tray").checked,autostart:$("ds_auto").checked});
  if(!r.ok)alert((await r.json()).error||"Lỗi");loadDesk()};
loadDesk();
// ---------------- Page bật kiếm tiền + tạo nhóm nhanh
const isMon=p=>p.monetized_manual==null?!!p.monetized:!!p.monetized_manual;
const monTag=p=>isMon(p)?`<span class="tag t-mon" title="${p.monetized_manual!=null?"Đánh dấu tay":"Có thu nhập nội dung trong 90 ngày"}">💰 Bật kiếm tiền</span>`:"";
$("bk_money").onclick=async()=>{if(!confirm("Kiểm tra toàn bộ Page xem Page nào đang bật kiếm tiền (có thu nhập nội dung 90 ngày gần nhất)? Mất 1–3 phút."))return;
  await fbpost("monetize/check",{});alert("Đang kiểm tra. Kết quả hiện ở Tiến trình → Hoạt động; Page bật kiếm tiền có nhãn 💰.");loadFb()};
$("bk_newgrp").onclick=async()=>{const n=(prompt(F.sel.size?`Tên nhóm mới (sẽ thêm ${F.sel.size} Page đang chọn vào nhóm):`:"Tên nhóm mới:")||"").trim();if(!n)return;
  await fbpost("group/add",{name:n});if(F.sel.size)await fbpost("bulk",{page_ids:[...F.sel],fields:{group:n}});await loadFb();alert(`Đã tạo nhóm "${n}"`+(F.sel.size?` và thêm ${F.sel.size} Page`:""))};
// ---------------- Trình quản lý quảng cáo
const A={accounts:[],act:"",preset:"today",level:"campaigns",rows:[],info:null,busy:false,w:0,grp:"",groups:[],cache:{},gedit:false};
(()=>{const m=(location.hash||"").match(/^#ads-w(\d)/);if(m){A.w=Math.min(4,+m[1]);A.popped=true}})();
const winKey=i=>"ads_win_"+i;
function winGet(i){try{return JSON.parse(localStorage.getItem(winKey(i))||"null")||{}}catch(e){return {}}}
function winPut(i,o){try{localStorage.setItem(winKey(i),JSON.stringify(o))}catch(e){}}
function winN(){let n=1;try{n=+localStorage.getItem("ads_win_n")||1}catch(e){}return Math.min(5,Math.max(1,n,A.w+1))}
function winSetN(n){try{localStorage.setItem("ads_win_n",String(n))}catch(e){}}
function winSave(){winPut(A.w,{act:A.act,preset:A.preset,q:$("ad_q").value,live:$("ad_live").checked,grp:A.grp})}
function winApply(){const o=winGet(A.w);
  if(o.act&&A.accounts.some(a=>a.id===o.act))A.act=o.act;
  else if(A.accounts.length){const used=[...Array(winN()).keys()].filter(i=>i!==A.w).map(i=>winGet(i).act);
    A.act=(A.accounts.find(a=>a.account_status===1&&!used.includes(a.id))||A.accounts.find(a=>!used.includes(a.id))||A.accounts[0]).id}
  if(o.preset)A.preset=o.preset;$("ad_q").value=o.q||"";$("ad_live").checked=!!o.live;A.grp=o.grp||"";
  if($("ad_act").options.length)$("ad_act").value=A.act;
  document.querySelectorAll('.chips[data-g="adp"] b').forEach(x=>x.classList.toggle("on",x.dataset.v===A.preset))}
function renderWins(){const n=winN();
  $("ad_wins").innerHTML=[...Array(n).keys()].map(i=>{const o=i===A.w?{act:A.act}:winGet(i);const a=A.accounts.find(x=>x.id===o.act);
    return `<b class="${i===A.w?"on":""}" onclick="adWin(${i})" title="${esc(a?a.name:"")}">${i+1}. ${esc(a?a.name.slice(0,22):"Chưa chọn TK")}${n>1&&i===n-1?`<span class="x" onclick="event.stopPropagation();adWinClose(${i})" title="Đóng cửa sổ này">✕</span>`:""}</b>`}).join("");
  $("ad_wadd").disabled=n>=5;$("ad_wadd").textContent=n>=5?"Tối đa 5 cửa sổ":"＋ Thêm cửa sổ"}
window.adWin=i=>{if(i===A.w)return;winSave();A.sel.clear();A.cache[A.w]={k:A.act+"|"+A.preset+"|"+A.level,rows:A.rows};A.w=i;winApply();renderWins();
  const c=A.cache[i];if(c&&c.k===A.act+"|"+A.preset+"|"+A.level){A.rows=c.rows;adsInfo();renderAds()}else{A.rows=[];adsLoad()}};
window.adWinClose=i=>{const n=winN();if(n<=1)return;try{localStorage.removeItem(winKey(i))}catch(e){}delete A.cache[i];winSetN(n-1);if(A.w>=n-1)adWin(n-2);renderWins()};
$("ad_wadd").onclick=()=>{const n=winN();if(n>=5)return;winSetN(n+1);winPut(n,{});adWin(n)};
$("ad_wpop").onclick=()=>{winSave();window.open(location.origin+"/#ads-w"+A.w,"mktads"+A.w,"popup=yes,width=1440,height=900")};
function grpMatch(r,g){if((g.ids||[]).includes(r.campaign_id||r.id))return true;const t=(r.name+" "+(r.campaign_name||"")).toLowerCase();return g.kw.some(k=>t.includes(k.toLowerCase()))}
function renderGrps(c){const live=$("ad_live").checked,base=A.rows.filter(r=>!live||r.effective_status==="ACTIVE");
  const sp=rs=>money(rs.reduce((s,r)=>s+(+r.spend||0),0),c);
  $("ad_grps").innerHTML=`<b class="${A.grp?"":"on"}" onclick="adGrp('')">Tất cả<small>${sp(base)}</small></b>`+A.groups.map((g,i)=>{const rs=base.filter(r=>grpMatch(r,g));
    return `<b class="${A.grp===g.name?"on":""}" onclick="adGrp(${i})" title="${esc(grpDesc(g))}">${esc(g.name)}<small>${rs.length} · ${sp(rs)}</small>${A.gedit?`<span class="x" onclick="event.stopPropagation();adGrpEdit(${i})" title="Sửa">✎</span><span class="x" onclick="event.stopPropagation();adGrpDel(${i})" title="Xoá nhóm">✕</span>`:""}</b>`}).join("")}
window.adGrp=i=>{A.grp=i===""?"":(A.groups[i]||{}).name||"";winSave();renderAds()};
const grpDesc=g=>[(g.ids||[]).length?`${g.ids.length} camp đã chọn`:"",g.kw.length?"tên chứa: "+g.kw.join(", "):""].filter(Boolean).join(" · ");
window.adGrpPick=async()=>{const ids=[...A.sel];if(!ids.length)return;
  const name=(prompt(`Tên nhóm cho ${ids.length} camp đang chọn (gõ tên nhóm đã có để thêm vào nhóm đó):`,A.grp||"")||"").trim().slice(0,60);if(!name)return;
  const had=A.groups.find(g=>g.name.toLowerCase()===name.toLowerCase());
  const gs=A.groups.map(g=>({...g,ids:(g.ids||[]).filter(x=>!ids.includes(x)).concat(g===had?ids:[])})).filter(g=>g.kw.length||g.ids.length);
  if(!had)gs.push({name,kw:[],ids});
  try{await adGrpSave(gs);adSelClear();alert(`Đã đưa ${ids.length} camp vào nhóm "${had?had.name:name}". Bấm 📊 Báo cáo để xuất số liệu theo nhóm.`)}catch(e){alert(e.message)}};
window.adGrpOut=async()=>{const g=A.groups.find(x=>x.name===A.grp),ids=[...A.sel];if(!g)return;const n=(g.ids||[]).filter(x=>ids.includes(x)).length;
  if(!n){alert(`Các camp này vào nhóm "${g.name}" do tên có chứa: ${g.kw.join(", ")}. Muốn bỏ thì bấm ✎ Sửa nhóm để đổi chữ.`);return}
  const last=!g.kw.length&&n===g.ids.length;if(!confirm(`Bỏ ${n} camp khỏi nhóm "${g.name}"?${last?" Nhóm sẽ trống nên cũng bị xoá.":""} (Không đụng tới camp trên Facebook)`))return;
  try{await adGrpSave(A.groups.map(x=>x===g?{...x,ids:x.ids.filter(i=>!ids.includes(i))}:x).filter(x=>x.kw.length||(x.ids||[]).length));adSelClear()}catch(e){alert(e.message)}};
async function adGrpSave(gs){const j=await adpost("groups",{groups:gs});A.groups=j.groups;if(A.grp&&!A.groups.some(g=>g.name===A.grp))A.grp="";renderAds()}
$("ad_gadd").onclick=async()=>{const q=$("ad_q").value.trim();
  const kw=prompt("Chữ có trong tên chiến dịch (nhiều chữ cách nhau bằng dấu phẩy):",q);if(!kw||!kw.trim())return;
  const name=prompt("Tên nhóm:",kw.split(",")[0].trim());if(!name||!name.trim())return;
  const gs=A.groups.filter(g=>g.name!==name.trim()).concat([{name:name.trim(),kw:kw.split(",").map(x=>x.trim()).filter(Boolean)}]);
  try{await adGrpSave(gs);A.grp=name.trim();$("ad_q").value="";winSave();renderAds()}catch(e){alert(e.message)}};
$("ad_gedit").onclick=()=>{A.gedit=!A.gedit;$("ad_gedit").textContent=A.gedit?"✓ Xong":"✎ Sửa nhóm";renderAds()};
window.adGrpEdit=async i=>{const g=A.groups[i];const kw=prompt(`Chữ có trong tên chiến dịch của nhóm "${g.name}" (cách nhau bằng dấu phẩy${(g.ids||[]).length?"; để trống nếu chỉ dùng camp đã tick chọn":""}):`,g.kw.join(", "));if(kw==null)return;
  const name=prompt("Tên nhóm:",g.name);if(!name||!name.trim()||!kw.trim()&&!(g.ids||[]).length)return;const gs=A.groups.slice();gs[i]={...g,name:name.trim(),kw:kw.split(",").map(x=>x.trim()).filter(Boolean)};
  if(A.grp===g.name)A.grp=name.trim();try{await adGrpSave(gs)}catch(e){alert(e.message)}};
window.adGrpDel=async i=>{const g=A.groups[i];if(!confirm(`Xoá nhóm "${g.name}"? (Chỉ xoá nhóm theo dõi trong app, không đụng tới chiến dịch)`))return;
  try{await adGrpSave(A.groups.filter((_,j)=>j!==i))}catch(e){alert(e.message)}};
const money=(v,c)=>v==null||v===""?"—":Number(v).toLocaleString("vi-VN",{maximumFractionDigits:c==="VND"||!c?0:2});
function curAcc(){return A.accounts.find(a=>a.id===A.act)||{}}
async function adpost(a,b){const r=await post("/api/ads/"+a,b||{});const j=await r.json().catch(()=>({}));if(!r.ok)throw new Error(j.error||"Lỗi");return j}
async function adsOpen(){if(!$("ad_act").options.length||!A.presetsDone){const d=await (await fetch("/api/ads")).json();A.cfg=d;A.groups=d.groups||[];A.sch=d.schedules||[];setTimeout(renderSch,0);
   document.querySelector('.chips[data-g="adp"]').innerHTML=Object.entries(d.presets).map(([k,v])=>`<b data-v="${k}" class="${k===A.preset?"on":""}">${v}</b>`).join("");A.presetsDone=1;renderAlerts();winApply()}
  if(!A.accounts.length&&A.cfg&&(A.cfg.accounts||[]).length){adsSetAccounts(A.cfg.accounts);if(!A.busy&&Date.now()/1000-(A.cfg.accounts_at||0)>6*3600)adsConnect(true)}
  renderWins();if(!A.accounts.length&&!A.busy)adsConnect();else if(A.act)adsLoad();renderNew()}
function adsSetAccounts(list){A.accounts=list;
   $("ad_act").innerHTML=A.accounts.map(a=>`<option value="${esc(a.id)}">${esc(a.name)} · ${esc(a.currency)} · ${esc(a.status_vi)}${a.fb_account?" · "+esc(a.fb_account):""}</option>`).join("")||'<option value="">Không có tài khoản quảng cáo</option>';
   if(!A.act||!A.accounts.some(a=>a.id===A.act))A.act=(A.accounts.find(a=>a.account_status===1)||A.accounts[0]||{}).id||"";winApply();$("ad_act").value=A.act;renderWins()}
async function adsConnect(quiet){A.busy=true;if(!quiet)$("ad_info").textContent="Đang kết nối Trình quản lý quảng cáo bằng phiên đăng nhập Facebook… (lần đầu khoảng 30 giây)";
  try{const j=await adpost("accounts");const had=A.act;adsSetAccounts(j.accounts);
   if(!quiet)$("ad_info").textContent=`${A.accounts.length} tài khoản quảng cáo.`;renderAlerts();if(A.act&&(!quiet||A.act!==had))adsLoad()}
  catch(e){if(!quiet)$("ad_info").innerHTML=`<span class="LỖI">${esc(e.message)}</span>`}finally{A.busy=false}}
const COLS=[
 {k:"budget",l:"Ngân sách ngày"},
 {k:"spend",l:"Chi tiêu",m:1,f:"m",t:"sum"},
 {k:"impressions",l:"Hiển thị",f:"n",t:"sum"},
 {k:"reach",l:"Người tiếp cận",f:"n",t:"sum"},
 {k:"frequency",l:"Tần suất",f:"x",t:r=>r.reach?r.impressions/r.reach:null},
 {k:"cpm",l:"CPM",f:"m",t:r=>r.impressions?r.spend/r.impressions*1000:null},
 {k:"ctr",l:"CTR",f:"p",t:r=>r.impressions?r.clicks/r.impressions*100:null},
 {k:"clicks",l:"Nhấp",f:"n",t:"sum"},
 {k:"cpc",l:"CPC",f:"m",t:r=>r.clicks?r.spend/r.clicks:null},
 {k:"link_clicks",l:"Nhấp vào liên kết",f:"n",t:"sum"},
 {k:"outbound_clicks",l:"Lượt click ra ngoài",f:"n",t:"sum"},
 {k:"cost_per_outbound",l:"Giá/click ra ngoài",f:"m",t:r=>r.outbound_clicks?r.spend/r.outbound_clicks:null},
 {k:"messages",l:"Tin nhắn",f:"n",b:1,t:"sum"},
 {k:"cost_per_message",l:"Giá/tin nhắn",f:"m",t:r=>r.messages?r.spend/r.messages:null},
 {k:"registrations",l:"Hoàn tất đăng ký",f:"n",b:1,t:"sum"},
 {k:"cost_per_registration",l:"Giá/đăng ký",f:"m",t:r=>r.registrations?r.spend/r.registrations:null},
 {k:"purchases",l:"Lượt mua",f:"n",b:1,t:"sum"},
 {k:"cost_per_purchase",l:"Giá/lượt mua",f:"m",t:r=>r.purchases?r.spend/r.purchases:null},
 {k:"purchase_value",l:"Doanh thu (giá trị mua)",f:"m",t:"sum"},
 {k:"roas",l:"ROAS",f:"x",t:r=>r.spend&&r.purchase_value?r.purchase_value/r.spend:null}];
const COLS_ALWAYS=["spend","cpc","frequency"];
const COLS_DEF=["budget","spend","impressions","frequency","cpm","ctr","clicks","cpc","messages","cost_per_message","purchases","cost_per_purchase"];
function curCols(){const g=A.groups.find(x=>x.name===A.grp);const base=(g&&g.cols&&g.cols.length?g.cols:((A.cfg||{}).cols_default||[]).length?A.cfg.cols_default:COLS_DEF);
  const set=new Set([...base,...COLS_ALWAYS]);return COLS.filter(c=>set.has(c.k))}
function fmtCol(c,v,cur){if(v==null||v===""||(typeof v==="number"&&!isFinite(v)))return "—";
  if(c.f==="m")return money(v,cur);if(c.f==="p")return (+v||0).toFixed(2)+"%";if(c.f==="x")return v?(+v).toFixed(2):"—";return money(v)}
function totOf(rows){const T={};for(const c of COLS)if(c.t==="sum")T[c.k]=rows.reduce((s,r)=>s+(+r[c.k]||0),0);
  for(const c of COLS)if(typeof c.t==="function")T[c.k]=c.t(T);return T}
function renderColBox(){const g=A.groups.find(x=>x.name===A.grp);const on=new Set(curCols().map(c=>c.k));
  $("ad_colbox").innerHTML=`<div class="muted" style="margin-bottom:6px">Chỉ số hiện cho <b>${g?"nhóm "+esc(g.name):"Tất cả (mặc định)"}</b>. Chi tiêu, CPC và Tần suất luôn hiện. Mỗi nhóm nhớ bộ chỉ số riêng – vd nhóm tin nhắn: Tin nhắn + Lượt mua; nhóm doanh số: Click ra ngoài + Hoàn tất đăng ký.</div>
   <div style="display:flex;flex-wrap:wrap;gap:4px 16px">${COLS.map(c=>`<label class="chk" style="margin:0"><input type="checkbox" class="ad_colck" value="${c.k}" ${on.has(c.k)?"checked":""} ${COLS_ALWAYS.includes(c.k)?"disabled":""}> ${esc(c.l)}</label>`).join("")}</div>
   <div class="frow"><button class="sm" style="width:auto;margin:0;padding:6px 16px" onclick="adColSave()">Lưu</button>${g&&g.cols?`<button class="ghost sm" style="width:auto;margin:0;padding:6px 12px" onclick="adColSave(true)">Dùng lại mặc định</button>`:""}<button class="ghost sm" style="width:auto;margin:0;padding:6px 12px" onclick="$('ad_colbox').classList.add('hide')">Đóng</button></div>`}
$("ad_colbtn").onclick=()=>{const b=$("ad_colbox");b.classList.toggle("hide");if(!b.classList.contains("hide"))renderColBox()};
window.adColSave=async reset=>{const cols=reset?[]:[...document.querySelectorAll(".ad_colck:checked")].map(x=>x.value);const g=A.groups.find(x=>x.name===A.grp);
  try{if(g){await adGrpSave(A.groups.map(x=>x.name===g.name?{...x,cols}:x))}else{const j=await adpost("cols",{cols});A.cfg=A.cfg||{};A.cfg.cols_default=j.cols_default;renderAds()}
   $("ad_colbox").classList.add("hide")}catch(e){alert(e.message)}};
function adsInfo(){const a=curAcc();$("ad_info").textContent=`${a.name||A.act} · ${a.status_vi||""} · đã tiêu từ trước tới nay ${money((+a.amount_spent||0)/(a.currency==="VND"?1:100),a.currency)} ${a.currency||""}`}
async function adsLoad(auto){if(!A.act||CUR!=="ads"||NAV.ads.subs[CURSUB][0].startsWith("Tạo")||NAV.ads.subs[CURSUB][0]==="Cảnh báo")return;
  if(A.selKey!==A.act+"|"+A.level){A.sel.clear();A.selKey=A.act+"|"+A.level}
  clearTimeout(A.retry);const a=curAcc(),w=A.w,act=A.act,again=()=>{clearTimeout(A.retry);A.retry=setTimeout(()=>{if(A.act===act&&A.w===w&&!document.querySelector("#ad_rows input.bud:focus"))adsLoad(true);else if(A.act===act)again()},60000)};
  if(auto!==true)$("ad_rows").innerHTML='<tr><td colspan="14" class="muted" style="text-align:center;padding:24px">Đang tải…</td></tr>';
  adsInfo();
  try{const j=await adpost("objects",{act:A.act,level:A.level,preset:A.preset,currency:a.currency,force:!!A.force});A.force=false;
   if(j.stale)setTimeout(()=>{$("ad_info").innerHTML+=` · <span style="color:#f5c26b">⏸ Facebook đang giới hạn số lần đọc – đang hiện số lúc ${esc(j.stale)}, app tự đọc lại sau khoảng ${Math.floor((j.wait||0)/60)+1} phút</span>`},0);if(j.stale)again();
   A.cache[w]={k:act+"|"+A.preset+"|"+A.level,rows:j.rows};if(w!==A.w||act!==A.act)return;A.rows=j.rows;renderAds()}
  catch(e){A.force=false;if(w!==A.w||act!==A.act)return;if(e.message.includes("tạm giới hạn"))again();
   A.rows=[];renderAds();$("ad_rows").innerHTML=`<tr><td colspan="14" class="LỖI">${esc(e.message)}</td></tr>`}}
function renderAds(){const a=curAcc(),c=a.currency||"VND",q=$("ad_q").value.toLowerCase(),live=$("ad_live").checked;
  const g=A.groups.find(x=>x.name===A.grp);renderGrps(c);
  const rows=A.rows.filter(r=>(!q||(r.name+" "+r.campaign_name+" "+r.adset_name).toLowerCase().includes(q))&&(!live||r.effective_status==="ACTIVE")&&(!g||grpMatch(r,g)));
  const S=k=>rows.reduce((s,r)=>s+(+r[k]||0),0);const sp=S("spend"),msg=S("messages"),imp=S("impressions"),pur=S("purchases"),clk=S("clicks"),bud=S("daily_budget");
  const TT=totOf(rows),tc=curCols().filter(x=>x.k!=="budget"&&x.k!=="spend").sort((a,b)=>COLS_ALWAYS.includes(a.k)-COLS_ALWAYS.includes(b.k)).slice(0,5);
  $("ad_tiles").innerHTML=[["Chi tiêu",money(sp,c)+" "+c],...tc.map(x=>[x.l,fmtCol(x,TT[x.k],c)])].map(([k,v])=>`<div class="tile"><small>${k}</small><b>${v}</b></div>`).join("");
  $("ad_cnt").textContent=`${rows.length} mục`;
  const lvl=A.level,budgetable=lvl!=="ads";const CC=curCols(),T=totOf(rows),NC=4+CC.length;A.ncol=NC;
  const ck=$("ad_all").checked;
  $("ad_head").innerHTML=`<th style="width:34px"><input type="checkbox" id="ad_all" title="Chọn tất cả mục đang hiện"></th><th style="width:54px">Bật</th><th>Tên</th><th>Trạng thái</th>`+CC.map(x=>`<th class="num">${esc(x.l)}</th>`).join("");
  $("ad_all").checked=ck;$("ad_all").onchange=adAllChange;
  const cell=(x,r)=>x.k==="budget"?`<td class="num">${budgetable&&r.daily_budget!=null?`<input class="sm bud" value="${r.daily_budget}" onkeydown="if(event.key==='Enter')adBudget('${r.id}',this)" onchange="adBudget('${r.id}',this)" title="Sửa rồi Enter để lưu">`:(r.lifetime_budget?money(r.lifetime_budget,c)+"<br><small class='muted'>trọn đời</small>":"—")}</td>`
    :`<td class="num">${x.b?"<b>":""}${fmtCol(x,r[x.k],c)}${x.b?"</b>":""}</td>`;
  const tot=rows.length?`<tr class="adtot"><td></td><td></td><td>Tổng ${rows.length} mục${g?` · nhóm ${esc(g.name)}`:""}</td><td></td>`+CC.map(x=>`<td class="num">${x.k==="budget"?(bud?money(bud,c):"—"):fmtCol(x,T[x.k],c)}</td>`).join("")+`</tr>`:"";
  A.shown=rows.map(r=>r.id);adSelBar();
  const schOf=id=>(A.sch||[]).filter(x=>x.st==="wait"&&x.obj===id).map(x=>`<span class="st2" style="margin-left:6px" title="Hẹn bởi ${esc(x.by||"")}">⏰ ${x.op==="on"?"Bật":"Tắt"} ${esc(x.at.slice(11))} ${esc(x.at.slice(8,10))}/${esc(x.at.slice(5,7))}</span>`).join("");
  $("ad_rows").innerHTML=tot+rows.map(r=>`<tr><td><input type="checkbox" class="ad_sel" value="${esc(r.id)}" ${A.sel.has(r.id)?"checked":""} onchange="adSel('${r.id}',this.checked)"></td><td><label class="sw"><input type="checkbox" ${r.status==="ACTIVE"?"checked":""} onchange="adToggle('${r.id}',this)"><i></i></label></td>
   <td><div class="pcell">${r.thumbnail?`<img class="pav" src="${esc(r.thumbnail)}" referrerpolicy="no-referrer">`:""}<span>${esc(r.name)}<br><small class="muted">${esc([r.campaign_name,r.adset_name].filter(Boolean).join(" › ")||r.objective||"")} · ${esc(r.id)}</small></span></div></td>
   <td><span class="st2 ${r.effective_status==="ACTIVE"?"done":(r.effective_status==="DISAPPROVED"||r.effective_status==="WITH_ISSUES"?"err":"")}">${esc(r.status_vi)}</span>${schOf(r.id)}</td>
   ${CC.map(x=>cell(x,r)).join("")}</tr>`).join("")
   ||`<tr><td colspan="${NC}" class="muted" style="text-align:center;padding:30px">Không có mục nào trong khoảng thời gian này.</td></tr>`;}
A.dr="this_month";
document.querySelector('.chips[data-g="addr"]').addEventListener("click",e=>{const b=e.target.closest("b");if(!b)return;A.dr=b.dataset.v;
  b.parentNode.querySelectorAll("b").forEach(x=>x.classList.toggle("on",x===b));$("ad_drc").classList.toggle("hide",A.dr!=="custom");if(A.dr!=="custom")adDaily()});
const ymd=d=>`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`;
function drange(){const t=new Date();t.setHours(0,0,0,0);
  if(A.dr==="this_month")return [ymd(new Date(t.getFullYear(),t.getMonth(),1)),ymd(t)];
  if(A.dr==="last_month")return [ymd(new Date(t.getFullYear(),t.getMonth()-1,1)),ymd(new Date(t.getFullYear(),t.getMonth(),0))];
  if(A.dr==="custom")return [$("ad_d0").value,$("ad_d1").value];
  const n=+A.dr;return [ymd(new Date(t.getTime()-(n-1)*864e5)),ymd(t)]}
async function adDaily(){if(!A.act)return;const [since,until]=drange();if(!since||!until){alert("Chọn ngày bắt đầu và kết thúc");return}
  let ids=null,label="cả tài khoản";
  if($("ad_dscope").value==="auto"){const g=A.groups.find(x=>x.name===A.grp);
    if(A.sel.size){ids=[...A.sel];label=`${ids.length} mục đang tích chọn`}
    else if(g){ids=A.rows.filter(r=>grpMatch(r,g)).map(r=>r.id);label=`nhóm ${g.name} (${ids.length} mục)`;if(!ids.length){$("ad_daily").innerHTML=`<span class="muted">Nhóm ${esc(g.name)} không có mục nào ở danh sách hiện tại.</span>`;return}}}
  const c=curAcc().currency||"VND";$("ad_daily").innerHTML='<span class="muted">Đang tải số liệu từng ngày…</span>';
  try{const j=await adpost("daily",{act:A.act,since,until,ids,level:A.level});const D=j.days;
   const S=k=>D.reduce((s,r)=>s+(+r[k]||0),0),sp=S("spend"),imp=S("impressions"),clk=S("clicks"),msg=S("messages"),pur=S("purchases");
   const mx=Math.max(1,...D.map(r=>+r.spend||0));const WD=["CN","T2","T3","T4","T5","T6","T7"];
   const dd=x=>{const d=new Date(x+"T00:00:00");return `${WD[d.getDay()]} ${x.slice(8,10)}/${x.slice(5,7)}`};
   const DC=curCols().filter(x=>x.k!=="budget"),DT=totOf(D);
   const dv=(x,r)=>x.k==="reach"||x.k==="frequency"?(x.k==="frequency"?(r.frequency?(+r.frequency).toFixed(2):"—"):money(r.reach)):(r.impressions||x.t==="sum"?fmtCol(x,r[x.k],c):"—");
   $("ad_daily").classList.remove("muted");$("ad_dhide").classList.remove("hide");
   $("ad_daily").innerHTML=`<div class="muted" style="margin-bottom:6px">${esc(since.split("-").reverse().join("/"))} → ${esc(until.split("-").reverse().join("/"))} · ${esc(label)}</div>
   <div class="tbl"><table><thead><tr><th>Ngày</th><th style="width:18%"></th>${DC.map(x=>`<th class="num">${esc(x.l)}</th>`).join("")}</tr></thead><tbody>
   <tr class="adtot"><td>Tổng ${D.length} ngày</td><td class="muted">TB ${money(sp/Math.max(1,D.length),c)}/ngày</td>${DC.map(x=>`<td class="num">${x.k==="reach"||x.k==="frequency"?"—":fmtCol(x,DT[x.k],c)}</td>`).join("")}</tr>
   ${D.slice().reverse().map(r=>{const w=new Date(r.date+"T00:00:00").getDay();return `<tr class="${w===0||w===6?"dwk":""}"><td>${dd(r.date)}</td><td><div class="dbar" style="width:${(+r.spend||0)/mx*100}%"></div></td>
    ${DC.map(x=>`<td class="num">${x.b?"<b>":""}${dv(x,r)}${x.b?"</b>":""}</td>`).join("")}</tr>`}).join("")}</tbody></table></div>`}
  catch(e){$("ad_daily").innerHTML=`<span class="LỖI">${esc(e.message)}</span>`}}
$("ad_dgo").onclick=adDaily;
// ---- Báo cáo theo mã sản phẩm: Mã · Số KH tiềm năng · Số tiền đã chi
const repAccs=all=>{const ids=all?[...new Set([...Array(winN()).keys()].map(i=>i===A.w?A.act:winGet(i).act).filter(Boolean))]:[A.act];
  return ids.map(i=>A.accounts.find(a=>a.id===i)).filter(Boolean).map(a=>({id:a.id,name:a.name,currency:a.currency}))};
$("ad_rep").onclick=()=>{if(!A.act){alert("Chọn tài khoản quảng cáo trước");return}let m=$("ad_repm");if(!m){m=document.createElement("div");m.id="ad_repm";document.body.appendChild(m)}
  const n=repAccs(true).length,t=ymd(new Date());m.innerHTML=`<div style="position:fixed;inset:0;background:rgba(0,0,0,.6);z-index:900;display:flex;align-items:center;justify-content:center"><div class="card" style="width:min(900px,95vw);max-height:90vh;overflow:auto">
   <div class="frow" style="margin-top:0"><h2 style="margin:0">📊 Báo cáo KH tiềm năng + chi tiêu</h2><button class="ghost sm" id="rp2_x" style="width:auto;margin:0 0 0 auto;padding:6px 14px">Đóng</button></div>
   <div class="frow"><span class="chips" id="rp2_q"><b data-r="0" class="on">Hôm nay</b><b data-r="1">Hôm qua</b><b data-r="7">7 ngày</b><b data-r="m">Tháng này</b></span>
    <input type="date" id="rp2_a" value="${t}" style="width:auto;margin:0"> → <input type="date" id="rp2_b" value="${t}" style="width:auto;margin:0"></div>
   <div class="frow"><span class="flab">Mỗi dòng là</span><select id="rp2_by" style="width:auto;margin:0"><option value="group" ${A.groups.length?"selected":""}>Nhóm tự đặt (${A.groups.length})</option><option value="code" ${A.groups.length?"":"selected"}>Mã sản phẩm trong tên camp</option></select></div>
   <div class="frow"><span class="flab">Tài khoản</span><select id="rp2_acc" style="width:auto;margin:0;max-width:330px"><option value="">${esc(curAcc().name||A.act)}</option>${n>1?`<option value="all">Gộp ${n} tài khoản ở các cửa sổ</option>`:""}</select>
    <span class="flab">KH tiềm năng là</span><select id="rp2_m" style="width:auto;margin:0"><option value="auto">Tự động (tin nhắn, landing page thì lượt nhấp ra trang đích)</option><option value="messages">Tin nhắn</option><option value="clicks">Lượt nhấp ra trang đích</option><option value="leads">Đăng ký / để lại thông tin</option><option value="purchases">Lượt mua</option></select></div>
   <div class="frow"><button id="rp2_go" style="width:auto;margin:0;padding:8px 20px">Xem báo cáo</button><button class="ghost" id="rp2_xl" style="width:auto;margin:0;padding:8px 16px" disabled>⬇ Tải Excel</button><button class="ghost" id="rp2_cp" style="width:auto;margin:0;padding:8px 16px" disabled>📋 Chép để dán vào Google Sheets</button></div>
   <div id="rp2_out" class="muted" style="margin-top:10px">Chọn ngày rồi bấm Xem báo cáo. Số liệu lấy đúng lúc bấm.</div></div></div>`;
  let D=null;const lock=()=>{D=null;$("rp2_xl").disabled=$("rp2_cp").disabled=true};
  $("rp2_x").onclick=()=>m.innerHTML="";
  $("rp2_q").onclick=e=>{const b=e.target.closest("b");if(!b)return;$("rp2_q").querySelectorAll("b").forEach(x=>x.classList.toggle("on",x===b));const d=new Date(),k=b.dataset.r,z=new Date(d);
   if(k==="1"){d.setDate(d.getDate()-1);z.setDate(z.getDate()-1)}else if(k==="7")d.setDate(d.getDate()-6);else if(k==="m")d.setDate(1);$("rp2_a").value=ymd(d);$("rp2_b").value=ymd(z);lock()};
  $("rp2_a").onchange=$("rp2_b").onchange=()=>{$("rp2_q").querySelectorAll("b").forEach(x=>x.classList.remove("on"));lock()};$("rp2_acc").onchange=$("rp2_m").onchange=$("rp2_by").onchange=lock;
  $("rp2_go").onclick=async()=>{const a=$("rp2_a").value,b=$("rp2_b").value;if(!a||!b){alert("Chọn ngày trước");return}lock();$("rp2_go").disabled=true;$("rp2_out").textContent="Đang lấy số liệu từ Facebook…";
   try{const r=await adpost("report",{accounts:repAccs($("rp2_acc").value==="all"),since:a,until:b,metric:$("rp2_m").value,by:$("rp2_by").value});if(!$("rp2_out"))return;const X=[["messages","Tin nhắn"],["clicks","Nhấp ra trang đích"],["regs","Đăng ký"],["purchases","Lượt mua"]],c=r.currency,bad=r.rows.filter(x=>!x.ok).length;
    $("rp2_out").innerHTML=(r.stale.length?`<div class="LỖI">⏸ Facebook đang giới hạn số lần đọc, đây là số cũ: ${r.stale.map(esc).join(" · ")}</div>`:"")+`<div style="margin-bottom:6px">Lấy lúc ${esc(r.at)}</div>`+(r.rows.length?`<div class="tbl"><table><thead><tr><th>${r.by==="group"?"Nhóm":"Mã sản phẩm"}</th><th class="num">Số KH tiềm năng</th><th class="num">Số tiền đã chi (${esc(c)})</th>${X.map(k=>`<th class="num muted">${k[1]}</th>`).join("")}</tr></thead><tbody>${r.rows.map(x=>`<tr><td>${esc(x.code)}${x.ok?"":' <span class="tag">chưa rõ mã</span>'}</td><td class="num">${money(x.leads)}</td><td class="num">${money(x.spend,c)}</td>${X.map(k=>`<td class="num muted">${money(x[k[0]])}</td>`).join("")}</tr>`).join("")}<tr class="adtot"><td>Tổng</td><td class="num">${money(r.total.leads)}</td><td class="num">${money(r.total.spend,c)}</td>${X.map(k=>`<td class="num">${money(r.total[k[0]])}</td>`).join("")}</tr></tbody></table></div>${bad?`<div style="margin-top:6px">${bad} dòng "chưa rõ mã" là chiến dịch không có mã sản phẩm trong tên.</div>`:""}`:(r.rest.camps?"Các nhóm không có chi tiêu trong khoảng ngày này.":"Không có chi tiêu trong khoảng ngày này."))+(r.rest.camps?`<div style="margin-top:6px">Còn <b>${r.rest.camps} camp chưa vào nhóm</b> (${money(r.rest.leads)} KH, đã chi ${money(r.rest.spend,c)}), không tính trong bảng và file.</div>`:"");
    if(r.rows.length){D=r;$("rp2_xl").disabled=$("rp2_cp").disabled=false}}
   catch(e){if($("rp2_out"))$("rp2_out").innerHTML=`<span class="LỖI">${esc(e.message)}</span>`}finally{if($("rp2_go"))$("rp2_go").disabled=false}};
  $("rp2_xl").onclick=()=>{location.href="/api/ads/report"};
  $("rp2_cp").onclick=async()=>{if(!D)return;const f=x=>D.currency==="VND"?Math.round(x):Math.round(x*100)/100;const cl=x=>{x=String(x).replace(/[\t\r\n]+/g," ");return /^[=+@-]/.test(x)?"'"+x:x};
   const t=[(D.by==="group"?"Nhóm":"Mã sản phẩm")+"\tSố KH tiềm năng\tSố $ đã chi tiêu",...D.rows.map(x=>cl(x.code)+"\t"+x.leads+"\t"+f(x.spend))].join("\n");
   try{await navigator.clipboard.writeText(t)}catch(e){const q=document.createElement("textarea");q.value=t;document.body.appendChild(q);q.select();document.execCommand("copy");q.remove()}
   $("rp2_cp").textContent="✓ Đã chép, mở Google Sheets bấm Ctrl+V";setTimeout(()=>{if($("rp2_cp"))$("rp2_cp").textContent="📋 Chép để dán vào Google Sheets"},4000)};
  $("rp2_go").click()};
$("ad_dhide").onclick=()=>{$("ad_daily").innerHTML='Bấm <b>Xem</b> để xem lại số liệu từng ngày.';$("ad_daily").classList.add("muted");$("ad_dhide").classList.add("hide")};
A.sel=new Set();A.sch=[];
function adSelBar(){const n=A.sel.size;$("ad_bulk").classList.toggle("hide",!n);$("ad_selcnt").textContent=`Đã chọn ${n} mục`;
  $("ad_gpick").classList.toggle("hide",A.level!=="campaigns");$("ad_gout").classList.toggle("hide",A.level!=="campaigns"||!A.grp);
  const sh=A.shown||[];$("ad_all").checked=sh.length>0&&sh.every(id=>A.sel.has(id));$("ad_all").indeterminate=!$("ad_all").checked&&sh.some(id=>A.sel.has(id))}
window.adSel=(id,on)=>{on?A.sel.add(id):A.sel.delete(id);adSelBar()};
window.adSelClear=()=>{A.sel.clear();document.querySelectorAll(".ad_sel").forEach(x=>x.checked=false);adSelBar()};
function adAllChange(){const on=$("ad_all").checked;(A.shown||[]).forEach(id=>on?A.sel.add(id):A.sel.delete(id));document.querySelectorAll(".ad_sel").forEach(x=>x.checked=on);adSelBar()}
$("ad_all").onchange=adAllChange;
const selItems=()=>A.rows.filter(r=>A.sel.has(r.id)).map(r=>({id:r.id,name:r.name}));
window.adBulk=async on=>{const it=selItems();if(!it.length)return;
  if(!confirm(`${on?"BẬT":"TẮT"} ngay ${it.length} mục trên Facebook?\n\n`+it.slice(0,12).map(x=>"• "+x.name).join("\n")+(it.length>12?`\n… và ${it.length-12} mục khác`:"")))return;
  try{const j=await adpost("status_many",{act:A.act,ids:it.map(x=>x.id),active:on});const bad=Object.entries(j.results).filter(([k,v])=>v);
   it.forEach(x=>{if(!j.results[x.id]){const r=A.rows.find(y=>y.id===x.id);if(r){r.status=on?"ACTIVE":"PAUSED";r.effective_status=on?"ACTIVE":"PAUSED";r.status_vi=on?"Đang chạy":"Tạm dừng"}}});
   renderAds();alert(bad.length?`Xong ${it.length-bad.length}/${it.length}. Lỗi:\n`+bad.map(([k,v])=>k+": "+v).join("\n"):`Đã ${on?"bật":"tắt"} ${it.length} mục`)}catch(e){alert(e.message)}};
window.adSched=async op=>{const it=selItems();const at=$("ad_at").value;if(!it.length)return;if(!at){alert("Chọn ngày giờ hẹn trước (ô Hẹn lúc)");$("ad_at").focus();return}
  const t=at.replace("T"," ");if(!confirm(`Hẹn ${op==="on"?"BẬT":"TẮT"} ${it.length} mục lúc ${t.slice(11)} ngày ${t.slice(8,10)}/${t.slice(5,7)}/${t.slice(0,4)}?\n\nLưu ý: máy + app phải đang mở lúc đó.`))return;
  try{const j=await adpost("schedule",{act:A.act,items:it,op,at,level:A.level});A.sch=j.schedules;adSelClear();renderAds();renderSch()}catch(e){alert(e.message)}};
function renderSch(){const L=A.sch||[];const nm=act=>((A.accounts.find(a=>a.id===act)||{}).name||act);
  const ST={wait:"Chờ",done:"Xong",error:"Lỗi",skip:"Bỏ qua",cancel:"Đã huỷ"};
  $("ad_sch").innerHTML=L.length?`<div class="tbl"><table><thead><tr><th>Giờ hẹn</th><th>Việc</th><th>Mục</th><th>Tài khoản QC</th><th>Người hẹn</th><th>Kết quả</th><th></th></tr></thead><tbody>${L.slice(0,80).map(x=>`<tr>
   <td>${esc(x.at.slice(11))} ${esc(x.at.slice(8,10))}/${esc(x.at.slice(5,7))}</td><td><b>${x.op==="on"?"▶ Bật":"⏸ Tắt"}</b></td><td>${esc(x.name)}</td><td class="muted">${esc(nm(x.act))}</td><td class="muted">${esc(x.by||"")}</td>
   <td><span class="st2 ${x.st==="done"?"done":x.st==="error"?"err":""}">${ST[x.st]||x.st}</span>${x.note?`<br><small class="muted">${esc(x.note)}</small>`:""}</td>
   <td>${x.st==="wait"?`<button class="ghost sm" style="width:auto;margin:0;padding:4px 10px" onclick="adSchCancel('${x.sid}')">Huỷ</button>`:""}</td></tr>`).join("")}</tbody></table></div>`:'<div class="muted">Chưa có lịch hẹn. Tích chọn chiến dịch ở bảng trên → chọn giờ → ⏰ Hẹn bật / Hẹn tắt.</div>'}
window.adSchCancel=async sid=>{if(!confirm("Huỷ lịch hẹn này?"))return;try{const j=await adpost("schedule_cancel",{sids:[sid]});A.sch=j.schedules;renderSch();renderAds()}catch(e){alert(e.message)}};
setInterval(async()=>{if(!$("v_ads")||$("v_ads").classList.contains("hide")||!(A.sch||[]).some(x=>x.st==="wait"))return;
  try{const d=await (await fetch("/api/ads")).json();A.sch=d.schedules||[];renderSch();renderAds()}catch(e){}},60000);
window.adToggle=async(id,el)=>{const on=el.checked;if(!confirm(`${on?"BẬT":"TẮT"} mục này trên Facebook?`)){el.checked=!on;return}
  try{await adpost("status",{act:A.act,id,active:on});const r=A.rows.find(x=>x.id===id);if(r){r.status=on?"ACTIVE":"PAUSED"}}catch(e){el.checked=!on;alert(e.message)}};
window.adBudget=async(id,el)=>{const r=A.rows.find(x=>x.id===id);const v=+el.value;if(!r||!v||v===r.daily_budget)return;const c=curAcc().currency||"VND";
  if(!confirm(`Đổi ngân sách ngày từ ${money(r.daily_budget,c)} thành ${money(v,c)} ${c}?`)){el.value=r.daily_budget;return}
  try{await adpost("budget",{act:A.act,id,amount:v,currency:c});r.daily_budget=v;el.style.borderColor="var(--acc)"}catch(e){el.value=r.daily_budget;alert(e.message)}};
document.querySelector('.chips[data-g="adp"]').addEventListener("click",e=>{const b=e.target.closest("b");if(!b)return;A.preset=b.dataset.v;
  b.parentNode.querySelectorAll("b").forEach(x=>x.classList.toggle("on",x===b));winSave();adsLoad()});
$("ad_act").onchange=()=>{A.act=$("ad_act").value;winSave();renderWins();adsLoad()};$("ad_conn").onclick=adsConnect;$("ad_ref").onclick=()=>{A.force=true;adsLoad()};
for(const id of ["ad_q","ad_live"])$(id).addEventListener("input",()=>{winSave();renderAds()});
$("ad_exp").onclick=async()=>{if(!A.rows.length){alert("Chưa có số liệu để xuất");return}
  try{const j=await adpost("export",{act_name:curAcc().name||A.act,level:A.level,preset:A.preset,rows:A.rows});alert("Đã ghi vào tab QUẢNG CÁO ("+(j.where.includes("Google")?"Google Sheets":"Excel")+")")}catch(e){alert(e.message)}};
// Tạo QC từ video
A.video=null;
function renderNew(){const pages=(F.data&&F.data.pages)||[];const sel=$("an_page"),v=sel.value;
  sel.innerHTML=pages.map(p=>`<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("")||'<option value="">Chưa có Page – vào Acc FB</option>';if(v)sel.value=v;
  const cr=(A.cfg&&A.cfg.created)||[];$("an_created").innerHTML=cr.map(x=>`<div>${esc(x.time)} · <b>${esc(x.name||"")}</b> · ${esc(x.act)} · ${x.status==="ACTIVE"?"đang chạy":"tạm dừng"}</div>`).join("")||"Chưa có.";
  if(!F.data)fetch("/api/fb").then(r=>r.json()).then(r=>{F.data=r;renderNew()})}
$("an_load").onclick=async()=>{const pid=$("an_page").value;if(!pid)return;$("an_videos").innerHTML='<div class="muted">Đang tải video…</div>';
  try{const j=await adpost("videos",{page_id:pid});A.vids=j.videos;A.video=null;
   $("an_videos").innerHTML=j.videos.map((v,i)=>`<div class="vpick" onclick="anPick(${i})" id="vp_${i}">${v.picture?`<img src="${esc(v.picture)}" referrerpolicy="no-referrer">`:""}<div><b>${esc(v.title||"(không tiêu đề)")}</b><br><small class="muted">${esc(v.created)}</small> ${v.url?`<a href="${esc(v.url)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">xem ↗</a>`:""}</div></div>`).join("")||'<div class="muted">Page chưa có video.</div>'}
  catch(e){$("an_videos").innerHTML=`<div class="LỖI">${esc(e.message)}</div>`}};
window.anPick=i=>{A.video=A.vids[i];document.querySelectorAll(".vpick").forEach((x,j)=>x.classList.toggle("on",j===i));
  if(!$("an_name").value)$("an_name").value=`TN – ${$("an_page").selectedOptions[0].text.slice(0,40)} – ${(A.video.title||"video").slice(0,30)}`};
$("an_go").onclick=async()=>{if(!A.act){alert("Chọn tài khoản quảng cáo ở trên (bấm Kết nối)");return}if(!A.video){alert("Chọn một video");return}
  const c=curAcc().currency||"VND",b=+$("an_budget").value,on=$("an_active").checked;if(!b){alert("Nhập ngân sách");return}
  if(!confirm(`Tạo chiến dịch tin nhắn "${$("an_name").value}" trên ${curAcc().name}\nNgân sách ${money(b,c)} ${c}/ngày · ${on?"CHẠY NGAY (bắt đầu tiêu tiền)":"tạo ở trạng thái tạm dừng"}?`))return;
  $("an_res").textContent="Đang tạo…";
  try{const j=await adpost("create",{act:A.act,page_id:$("an_page").value,video:A.video,name:$("an_name").value,daily_budget:b,currency:c,
    age_min:$("an_amin").value,age_max:$("an_amax").value,gender:$("an_gender").value,message:$("an_msg").value,active:on});
   $("an_res").innerHTML=`✅ Đã tạo: chiến dịch ${esc(j.campaign_id)}, quảng cáo ${esc(j.ad_id)} (${j.status==="ACTIVE"?"đang chạy":"tạm dừng – bật ở tab Chiến dịch"})`;
   A.cfg=await (await fetch("/api/ads")).json();renderNew()}catch(e){$("an_res").innerHTML=`<span class="LỖI">${esc(e.message)}</span>`}};
// Cảnh báo
function renderAlerts(){const a=(A.cfg||{}).alerts;if(!a)return;$("al_on").checked=a.enabled;$("al_int").value=a.interval_min;$("al_cpm").value=a.max_cost_per_message;
  $("al_nomsg").value=a.no_message_spend;$("al_day").value=a.max_daily_spend;$("al_auto").checked=a.auto_pause;
  const watch=new Set((a.accounts||[]).map(x=>x.id));const list=A.accounts.length?A.accounts:(a.accounts||[]);
  $("al_accs").innerHTML=list.map(x=>`<label class="chk" style="margin:2px 14px 2px 0;display:inline-flex"><input type="checkbox" class="al_acc" value="${esc(x.id)}" data-name="${esc(x.name)}" data-cur="${esc(x.currency||"VND")}" ${watch.has(x.id)?"checked":""}> ${esc(x.name)}</label>`).join("")||"Chưa có.";
  A.rules=(a.rules||[]).map(r=>({...r}));renderRules();
  $("al_offwarn").classList.toggle("hide",!!a.enabled||!((a.rules||[]).length||a.max_cost_per_message||a.no_message_spend||a.max_daily_spend));
  if(!a.enabled&&!(a.accounts||[]).length)$("al_offwarn").classList.add("hide");
  $("al_last").textContent=A.cfg.last_check?"Lần kiểm tra gần nhất: "+A.cfg.last_check:"";
  $("al_log").innerHTML=(A.cfg.events||[]).map(e=>`<div class="${esc(e.level.split(" ")[0])}">${esc(e.time)} · ${esc(e.text)}</div>`).join("")||'<div class="muted">Chưa có.</div>'}
const RF=[["max_cost_per_message","Giá mỗi tin nhắn tối đa"],["no_message_spend","Tiêu bao nhiêu mà chưa có tin nhắn"],
  ["max_cost_per_purchase","Giá mỗi lượt mua tối đa"],["no_purchase_spend","Tiêu bao nhiêu mà chưa có lượt mua"],
  ["max_cost_per_registration","Giá mỗi lượt hoàn tất đăng ký tối đa"],["no_registration_spend","Tiêu bao nhiêu mà chưa có lượt hoàn tất đăng ký"],
  ["max_ad_spend","Chi tiêu tối đa 1 quảng cáo / ngày"],
  ["max_spend_day","Tổng chi tiêu cả nhóm / ngày"],["max_cpm","CPM tối đa"],["min_ctr","CTR tối thiểu (%)"]];
function renderRules(){const gs=A.groups.length?A.groups:((A.cfg||{}).groups||[]);
  $("al_rules").innerHTML=(A.rules||[]).map((r,i)=>`<div class="alrule"><div class="frow" style="margin-top:0;align-items:center">
   <label class="chk" style="margin:0"><input type="checkbox" ${r.on!==false?"checked":""} onchange="alR(${i},'on',this.checked)"> Bật</label>
   <span class="flab">Nhóm</span><select onchange="alR(${i},'group',this.value)" style="max-width:240px">${gs.map(g=>`<option value="${esc(g.name)}" ${g.name===r.group?"selected":""}>${esc(g.name)} (${esc(grpDesc(g))})</option>`).join("")||'<option value="">Chưa có nhóm – tạo ở tab Chiến dịch</option>'}</select>
   <button class="ghost sm" style="width:auto;margin:0 0 0 auto;padding:5px 12px" onclick="alRdel(${i})">✕ Xoá quy tắc</button></div>
   <div class="agset">${RF.map(([k,l])=>`<div><label>${l}</label><input type="number" min="0" step="any" value="${+r[k]||0}" onchange="alR(${i},'${k}',this.value)"></div>`).join("")}</div>
   <label class="chk"><input type="checkbox" ${r.auto_pause?"checked":""} onchange="alR(${i},'auto_pause',this.checked)"> Tự tắt quảng cáo vượt ngưỡng (vượt tổng chi tiêu nhóm thì tắt cả nhóm)</label>
   <label class="chk"><input type="checkbox" ${r.telegram!==false?"checked":""} onchange="alR(${i},'telegram',this.checked)"> Gửi cảnh báo về Telegram</label></div>`).join("")
   ||'<div class="muted">Chưa có quy tắc riêng.</div>'}
window.alR=(i,k,v)=>{const r=A.rules[i];if(!r)return;r[k]=(k==="group"||typeof v==="boolean")?v:+v||0;if(k==="group")r.name="Nhóm "+v};
window.alRdel=i=>{A.rules.splice(i,1);renderRules()};
window.alAll=on=>document.querySelectorAll(".al_acc").forEach(x=>x.checked=on);
$("al_radd").onclick=()=>{const gs=A.groups.length?A.groups:((A.cfg||{}).groups||[]);if(!gs.length){alert("Chưa có nhóm chiến dịch. Vào tab Chiến dịch → gõ chữ trong tên chiến dịch vào ô tìm → ＋ Lưu nhóm từ ô tìm.");return}
  A.rules=A.rules||[];A.rules.push({on:true,group:gs[0].name,name:"Nhóm "+gs[0].name,telegram:true,auto_pause:false});renderRules()};
$("al_save").onclick=async()=>{const accs=[...document.querySelectorAll(".al_acc:checked")].map(x=>({id:x.value,name:x.dataset.name,currency:x.dataset.cur}));
  if(!$("al_on").checked&&((A.rules||[]).length||+$("al_cpm").value||+$("al_nomsg").value||+$("al_day").value)&&confirm("Ô \"Bật cảnh báo\" đang tắt nên app sẽ KHÔNG tự kiểm tra. Bật luôn?"))$("al_on").checked=true;
  if($("al_on").checked&&!accs.length){alert("Chưa tích tài khoản QC nào để theo dõi");return}
  try{await adpost("alerts",{enabled:$("al_on").checked,interval_min:$("al_int").value,max_cost_per_message:$("al_cpm").value,no_message_spend:$("al_nomsg").value,
   max_daily_spend:$("al_day").value,auto_pause:$("al_auto").checked,accounts:accs,rules:A.rules||[]});A.cfg=await (await fetch("/api/ads")).json();renderAlerts();alert("Đã lưu")}catch(e){alert(e.message)}};
$("al_now").onclick=async()=>{$("al_last").textContent="Đang kiểm tra…";try{const j=await adpost("check");A.cfg=await (await fetch("/api/ads")).json();renderAlerts();
  alert(j.found.length?j.found.join("\n"):"Không có quảng cáo nào vượt ngưỡng")}catch(e){alert(e.message)}};

// ---------------- Tải video TikTok / Douyin không logo
const DL={site:"tiktok",data:null,timer:null,folders:{}};
const DLINFO={tiktok:["Tải video TikTok không logo","App tự mở snaptik.vn bằng Google Chrome (chạy ẩn), dán link, bấm Tải xuống và lưu video MP4 không logo."],
 douyin:["Tải video Douyin không logo","App tự mở fdown.vn bằng Google Chrome (chạy ẩn), dán link, bấm Tải xuống và lưu video MP4 không logo."]};
const kb=n=>n>1048576?(n/1048576).toFixed(1)+" MB":n?Math.round(n/1024)+" KB":"";
async function dlLoad(){const d=await (await fetch("/api/dl")).json();DL.data=d;dlRender();
  clearTimeout(DL.timer);if(d.running||!$("v_dl").classList.contains("hide"))DL.timer=setTimeout(dlLoad,d.running?1500:6000)}
function dlOpen(){$("dl_title").textContent=DLINFO[DL.site][0];$("dl_sub").textContent=DLINFO[DL.site][1];
  $("dl_links").placeholder=DL.site==="tiktok"?"https://www.tiktok.com/@shop/video/123…\nhttps://vt.tiktok.com/…":"https://www.douyin.com/video/123…\nhttps://v.douyin.com/…";
  try{DL.folders=JSON.parse(localStorage.getItem("dl_folders")||"{}")}catch(e){}
  const pages=(F.data&&F.data.pages)||[];$("dl_page").innerHTML='<option value="">—</option>'+pages.filter(p=>p.folder).map(p=>`<option value="${esc(p.folder)}">${esc(p.name)}</option>`).join("");
  if(!F.data)fetch("/api/fb").then(r=>r.json()).then(r=>{F.data=r;dlOpen()});
  dlLoad().then(()=>{$("dl_folder").value=DL.folders[DL.site]||DL.data.defaults[DL.site]})}
function dlRender(){const d=DL.data;if(!d)return;const jobs=d.jobs.filter(j=>j.site===DL.site);
  for(const s of ["tiktok","douyin"]){const n=d.jobs.filter(j=>j.site===s&&(j.status==="Chờ"||j.status==="Đang tải")).length;$(s==="tiktok"?"ndltt":"ndldy").textContent=n||""}
  const c=k=>jobs.filter(j=>j.status===k).length;$("dl_sum").textContent=jobs.length?`${c("Xong")} xong · ${c("Đang tải")+c("Chờ")} đang chờ · ${c("Lỗi")} lỗi · ${c("Đã tải trước đó")} đã tải trước đó`:"";
  $("dl_rows").innerHTML=jobs.map(j=>`<tr><td class="muted" style="white-space:nowrap">${esc(j.created.slice(11))}</td><td style="max-width:240px;word-break:break-all"><a href="${esc(j.url)}" target="_blank" rel="noopener">${esc(j.url.replace(/^https?:\/\//,"").slice(0,60))}</a></td>
   <td style="max-width:300px"><div class="clip">${esc(j.title||"")}</div></td>
   <td><span class="st2 ${j.status==="Xong"||j.status==="Đã tải trước đó"?"done":j.status==="Lỗi"?"err":j.status==="Đang tải"?"appr":""}">${esc(j.status)}</span>${j.error?`<br><small class="LỖI">${esc(j.error)}</small>`:""}</td>
   <td class="num">${kb(j.size)}</td><td class="muted" style="max-width:260px;word-break:break-all">${esc(j.file?j.file.split(/[\\/]/).pop():"")}</td></tr>`).join("")
   ||'<tr><td colspan="6" class="muted" style="text-align:center;padding:24px">Chưa có video nào. Dán link ở trên rồi bấm Tải xuống.</td></tr>'}
$("dl_page").onchange=()=>{if($("dl_page").value)$("dl_folder").value=$("dl_page").value};
$("dl_pick").onclick=async()=>{const j=await fbpost("pick-folder",{initial:$("dl_folder").value});if(j.folder)$("dl_folder").value=j.folder};
$("dl_go").onclick=async()=>{const t=$("dl_links").value.trim();if(!t){alert("Dán link trước");return}
  DL.folders[DL.site]=$("dl_folder").value;try{localStorage.setItem("dl_folders",JSON.stringify(DL.folders))}catch(e){}
  const r=await post("/api/dl/start",{site:DL.site,text:t,folder:$("dl_folder").value,sidecar:$("dl_txt").checked,redownload:$("dl_again").checked,visible:$("dl_vis").checked});
  const j=await r.json();if(!r.ok){alert(j.error);return}$("dl_links").value="";dlLoad()};
$("dl_clear").onclick=async()=>{await post("/api/dl/clear",{});dlLoad()};
$("dl_open").onclick=()=>post("/api/dl/open",{path:$("dl_folder").value});
$("vdl").onclick=async()=>{const sel=V.cards.filter(x=>V.sel.has(x.id));if(!sel.length){alert("Tick chọn video trước");return}
  let n=0;for(const site of ["tiktok","douyin"]){const links=sel.filter(x=>(x.platform||"").startsWith(site==="tiktok"?"tiktok":"douyin")).map(x=>x.url).filter(Boolean);
   if(!links.length)continue;let fd={};try{fd=JSON.parse(localStorage.getItem("dl_folders")||"{}")}catch(e){}
   const r=await post("/api/dl/start",{site,text:links.join("\n"),folder:fd[site]||"",sidecar:true});if(r.ok)n+=links.length}
  alert(`Đã đưa ${n} video vào danh sách tải. Xem tiến độ ở mục Tải TikTok / Tải Douyin.`)};

// ---------------- Lịch đăng theo ngày (AIDA, đăng trùng mọi Page)
F.plan=null;
async function loadPlan(){const r=await (await fetch("/api/fb/plan")).json();F.plan=r;renderPlan()}
function renderPlan(){const P=F.plan,d=F.data;if(!P||!d)return;const S=d.settings;
  const busy=document.activeElement&&document.activeElement.closest("#fb_plan");
  if(!busy&&!F.plDirty){$("pl_on").checked=P.enabled;$("pl_times").value=P.times.join(", ");$("pl_type").value=P.post_type||"";$("pl_all").checked=P.targets.all;$("pl_mode").value=P.mode||"daily";$("pl_rfolder").value=P.rot_folder||"";$("pl_rfrom").value=P.rot_from||"08:00";$("pl_rto").value=P.rot_to||"21:00";$("pl_rper").value=P.rot_per_page||1;$("pl_rtm").value=P.rot_time_mode||"random";$("pl_rstop").checked=!!P.rot_stop}
  const ROT=(F.plDirty?$("pl_mode").value:P.mode)==="rotate";
  document.querySelectorAll(".pl_rot").forEach(x=>x.classList.toggle("hide",!ROT));document.querySelectorAll(".pl_daily").forEach(x=>x.classList.toggle("hide",ROT));
  $("pl_vtitle").textContent=ROT?"Video trong thư mục xoay vòng":"Video hôm nay";
  $("pl_write").textContent=ROT?"✍ ChatGPT viết mô tả AIDA cho các video":"✍ ChatGPT viết mô tả AIDA cho video hôm nay";
  if(!F.plDirty)$("pl_groups").innerHTML=d.groups.map(g=>`<label class="chk" style="display:inline-flex;margin:0 12px 0 0"><input type="checkbox" class="pl_g" value="${esc(g)}" ${P.targets.groups.includes(g)?"checked":""}> ${esc(g)} (${d.pages.filter(p=>p.group===g).length})</label>`).join("")||'<span class="muted">chưa có nhóm</span>';
  if(ROT){$("pl_folder").innerHTML=!P.rot_folder?`<span class="LỖI">⚠ Chưa chọn thư mục video xoay vòng.</span>`:P.folder?`✅ Thư mục: <b>${esc(P.folder)}</b>`:`<span class="LỖI">⚠ Không mở được thư mục ${esc(P.rot_folder)}</span>`;
   if((P.dups||[]).length)$("pl_folder").innerHTML+=`<details style="margin-top:4px"><summary>⚠ ${P.dups.length} file trùng video có sẵn, app chỉ dùng 1 bản (xoá bớt cũng được)</summary><div class="muted">${P.dups.map(x=>`${esc(x.file)} = ${esc(x.same)}`).join("<br>")}</div></details>`;
   const FIX=P.rot_time_mode==="fixed",nv=P.videos.length,k=P.rot_per_page||1,need=P.rot_need||P.pages*k;
   $("pl_est").innerHTML=`<b>${nv} video · ${P.pages} Page × ${k} video = ${need} bài/ngày</b>${P.posts_per_day<need?` (hôm nay ${P.posts_per_day} bài)`:""}, ${FIX?"mỗi Page một giờ cố định,":"giờ đăng ngẫu nhiên"} từ ${esc(P.rot_from)} đến ${esc(P.rot_to)}`+(k>1?` (lượt 1 ở đầu khoảng giờ, lượt ${k} ở cuối)`:"")+`.`+
    (nv>=need?`<br>✅ Đủ ${need} video – trong ngày <b>không bài nào trùng video</b>.`:nv?`<br><span class="LỖI">⚠ Cần ${need} video để trong ngày không bài nào trùng (đang có ${nv}).</span> `+(nv>=P.pages?`Hiện mỗi video có thể được đăng ở ${Math.ceil(need/nv)} lượt khác nhau trong ngày (cách nhau nhiều giờ, khác Page).`:`Mỗi lượt ${P.pages-nv} Page sẽ nghỉ.`):"")+
    (nv?`<br>Mỗi Page đăng hết ${nv} video sau khoảng ${Math.ceil(nv/k)} ngày, ${P.rot_stop?"rồi <b>dừng</b>":"rồi bắt đầu vòng mới"}.`:"")+
    (P.rot_stop&&(P.rotation||[]).length&&P.rotation.every(r=>r.full)?`<br>✅ <b>Tất cả Page đã đăng đủ vòng, lịch đã dừng.</b> Muốn chạy tiếp: thêm video mới vào thư mục, hoặc bỏ tick "Chạy đủ một vòng thì dừng".`:"")+
    (P.cap&&P.cap<k?`<br><span class="LỖI">⚠ Giới hạn hiện là ${P.cap} bài/Page/ngày &lt; ${k} – tăng ở tab Giới hạn đăng bài.</span>`:"");
   $("pl_rspread").classList.toggle("hide",!FIX);$("pl_rfixnote").classList.toggle("hide",!FIX);
   if(!(document.activeElement&&document.activeElement.matches("#pl_rtable input")))$("pl_rtable").innerHTML=(P.rotation||[]).length?`<div class="tbl"><table><tr><th>Page</th>${FIX?"<th>Giờ cố định</th>":""}<th>Video hôm nay (giờ đăng)</th><th>Vòng này đã đăng</th></tr>`+P.rotation.map(r=>`<tr><td>${esc(r.page)}</td>${FIX?`<td>${r.fixed.map(f=>`<input type="time" class="pl_fx" data-k="${esc(f.key)}" data-v="${esc(f.time)}" value="${esc(f.time)}" style="width:auto;margin:2px 0;display:block">`).join("")}</td>`:""}<td>${r.items.map(it=>`<div>🕒 <b>${esc(it.time)}</b> · ${esc(it.file)}${it.ban&&it.off?' <span class="tag">đã bỏ hẳn khỏi Page</span>':it.off?` <span class="tag">đã huỷ hôm nay</span> ${plB(r,it,"unskip","Đăng lại hôm nay")} ${plB(r,it,"ban","Bỏ hẳn khỏi Page")}`:(it.skip?` <span class="LỖI">✗ bỏ qua: ${esc(it.skip)}</span>`:it.queued?' <span class="muted">✓ đã vào hàng đăng</span>':"")+(it.ban?"":` ${plB(r,it,"skip","Huỷ hôm nay")} ${plB(r,it,"ban","Bỏ hẳn khỏi Page")}`)}</div>`).join("")}${r.items.length<r.need?'<div class="muted">'+(P.rot_stop&&r.full?"✅ đã đăng đủ vòng, dừng":"nghỉ "+(r.need-r.items.length)+" bài (thiếu video)")+'</div>':""}</td><td>${esc(r.round)}${r.ban.length?` <span class="muted">· bỏ ${r.ban.length}</span>`:""}<br><button class="ghost sm" style="width:auto;margin:4px 0 0;padding:4px 10px" data-plist="${esc(r.page_id)}">Danh sách video</button></td></tr>`).join("")+"</table></div>":"Chưa có Page hoặc video.";}
  else $("pl_folder").innerHTML=!S.daily_on||!(S.daily_root||S.root_folder)?`<span class="LỖI">⚠ Chưa bật "Lấy video theo thư mục ngày" – vào tab Tạo bài đăng, chọn thư mục tổng và tick xác nhận quyền.</span>`:
   P.folder?`✅ Thư mục hôm nay: <b>${esc(P.folder)}</b>`:`<span class="LỖI">⚠ Chưa có thư mục ${esc(P.date||d.daily.today)} trong thư mục tổng.</span>`;
  const mins=Math.round(P.posts_per_day*1.5),hrs=(mins/60).toFixed(1);
  if(!ROT)$("pl_est").innerHTML=`<b>${P.videos.length} video × ${P.pages} Page = ${P.posts_per_day} bài/ngày</b> · đăng lần lượt bằng trình duyệt mất khoảng <b>${hrs} giờ</b> (~1,5 phút/bài, máy phải mở app).`+
   (P.cap&&P.videos.length>P.cap?`<br><span class="LỖI">⚠ Giới hạn hiện là ${P.cap} bài/Page/ngày &lt; ${P.videos.length} video – tăng ở tab Giới hạn đăng bài.</span>`:"")+
   (+S.gap_sec<60?`<br>💡 Giãn cách đang là ${S.gap_sec} giây – nên tăng lên 120–180 giây ở tab Giới hạn đăng bài để bớt giống spam.`:"")+
   (P.pages>40?`<br>⚠ Đăng cùng một video lên rất nhiều Page dễ bị Facebook coi là spam (giảm tiếp cận, hạn chế Page). Nên chia nhóm Page và giãn khung giờ.`:"");
  $("pl_vcount").textContent=P.videos.length?`(${P.videos.length} video · ${P.date})`:"";
  if(busy&&document.activeElement.closest("#pl_videos"))return;
  const NR=P.no_rights||[];$("pl_right").classList.toggle("hide",!NR.length);
  if(NR.length)$("pl_right").innerHTML=`<b>⚠ ${NR.length} Page chưa xác nhận quyền dùng video, app sẽ KHÔNG đăng lên các Page này</b><div class="muted" style="margin:6px 0 10px">${NR.slice(0,20).map(esc).join(" · ")}${NR.length>20?` … và ${NR.length-20} Page nữa`:""}</div><button id="pl_rightok" style="width:auto;padding:8px 18px">Tôi có quyền đăng các video này</button>`;
  const MK={new:["🆕 Mới",0],run:["🔄 Đang chạy",0],full:["✅ Đã đăng đủ",0]};if(ROT)P.videos.forEach(v=>MK[v.mark]&&MK[v.mark][1]++);
  if(!ROT)F.pmk="";$("pl_vmk").innerHTML=ROT?[["",["Tất cả",P.videos.length]],...Object.entries(MK)].map(([k,[t,n]])=>`<b data-mk="${k}" class="${k===(F.pmk||"")?"on":""}">${t} ${n}</b>`).join(""):"";
  $("pl_videos").innerHTML=P.videos.map((v,i)=>`<div class="qi${F.pmk&&v.mark!==F.pmk?" hide":""}"><div><div class="frow" style="margin-top:0"><b>${i+1}. ${esc(v.file)}</b><span class="tag">${ROT?(MK[v.mark]||[""])[0]:"🕒 "+esc(v.slot)}</span>
     <span class="muted">${esc(v.writer||"")}</span></div>
    <textarea id="plc_${i}" style="margin-top:6px;min-height:170px" placeholder="${P.writing?"AI đang viết…":"Chưa có mô tả – bấm ✍ ChatGPT viết mô tả AIDA"}">${esc(v.caption||"")}</textarea>
    ${v.hashtags&&v.hashtags.length?`<div class="muted" style="font-size:13px">${esc(v.hashtags.join(" "))}</div>`:""}
    ${v.error?`<div class="LỖI" style="font-size:12px">${esc(v.error)}</div>`:""}
    ${(v.variants||[]).length?`<details><summary>✍ ${v.variants.length} phiên bản mô tả khác – mỗi Page nhận 1 bản (kể cả bản chính)</summary>${v.variants.map((t,k)=>`<textarea id="plv_${i}_${k}" style="margin-top:6px;min-height:120px">${esc(t)}</textarea><button class="ghost sm" style="width:auto;padding:5px 12px" onclick="plSaveV(${i},'${v.fp}',${k})">Lưu phiên bản ${k+2}</button>`).join("")}</details>`:""}
    ${v.script?`<details><summary>🎬 Kịch bản theo cảnh</summary><div class="muted" style="white-space:pre-wrap;font-size:13px">${esc(v.script)}</div></details>`:""}</div>
    <div class="qside"><div>Đã đăng <b>${v.posted}</b>/${P.pages} Page</div><div class="muted">${v.waiting} đang chờ · ${v.errors} lỗi</div>
     <button onclick="plSave(${i},'${v.fp}')">Lưu mô tả</button>
     ${ROT?"":`<button class="ghost" onclick="plOne('${v.fp}','${esc(v.file)}',1)">▶ Đăng video này ngay</button>
     <button class="ghost" onclick="plOne('${v.fp}','${esc(v.file)}',0)">Chỉ tạo hàng chờ (duyệt trước)</button>`}</div></div>`).join("")||'<div class="muted">Chưa có video trong thư mục.</div>';}
window.plSaveV=async(i,fp,k)=>{await fbpost("plan/caption",{fp,caption:$(`plv_${i}_${k}`).value,idx:k+1});document.activeElement.blur();loadPlan()};
window.plOne=async(fp,file,pub)=>{await plSaveCfg();const P=F.plan;
  if(!confirm(pub?`Đăng ngay ${file} lên ${P.pages} Page đã chọn trong lịch? (bỏ qua Page đã đăng video này; ChatGPT viết mô tả nếu chưa có)`:`Tạo ${P.pages} bài ${file} vào Duyệt nội dung để anh duyệt trước?`))return;
  await fbpost("plan/post_one",{fp,publish:!!pub});alert(pub?"Đang đăng – theo dõi ở Tiến trình.":"Đang tạo bài – xem ở Duyệt nội dung.");nav(pub?"prog":"review")};
window.plSave=async(i,fp)=>{await fbpost("plan/caption",{fp,caption:$("plc_"+i).value});document.activeElement.blur();loadPlan()};
async function plSaveCfg(){const groups=[...document.querySelectorAll(".pl_g:checked")].map(x=>x.value);
  const r=await fbpost("plan/save",{enabled:$("pl_on").checked,times:$("pl_times").value,post_type:$("pl_type").value,targets:{all:$("pl_all").checked,groups,page_ids:[]},mode:$("pl_mode").value,rot_folder:$("pl_rfolder").value,rot_from:$("pl_rfrom").value,rot_to:$("pl_rto").value,rot_per_page:+$("pl_rper").value||1,rot_time_mode:$("pl_rtm").value,rot_stop:$("pl_rstop").checked});
  F.plDirty=false;document.activeElement.blur();F.plan=r.plan;renderPlan()}
$("fb_plan").addEventListener("change",e=>{if(e.target.matches(".pl_g,#pl_all,#pl_times,#pl_type,#pl_mode,#pl_rfolder,#pl_rfrom,#pl_rto,#pl_rper,#pl_rtm,#pl_rstop"))F.plDirty=true;if(e.target.id==="pl_mode")renderPlan()});
$("pl_rtable").addEventListener("focusout",async e=>{const i=e.target;if(!i.matches(".pl_fx"))return;if(!i.value){i.value=i.dataset.v;return}
  if(i.value===i.dataset.v)return;i.dataset.v=i.value;const r=await fbpost("plan/save",{rot_fixed:{[i.dataset.k]:i.value}});F.plan=r.plan;renderPlan()});
$("pl_rtable").addEventListener("keydown",e=>{if(e.key==="Enter"&&e.target.matches(".pl_fx"))e.target.blur()});
const plB=(r,it,op,t)=>`<button class="ghost sm" style="width:auto;margin:2px 0 0 4px;padding:3px 9px;font-size:12px" data-plop="${op}" data-p="${esc(r.page_id)}" data-fp="${esc(it.fp)}">${t}</button>`;
function plList(pid){const P=F.plan,r=(P.rotation||[]).find(x=>x.page_id===pid),b=$("pl_list");if(!r){b.style.display="none";return}
  b.dataset.p=pid;b.style.display="flex";const today=new Map(r.items.map(i=>[i.fp,i])),bn=new Set(r.ban.map(x=>x.fp));
  $("pl_listin").innerHTML=`<div class="frow" style="margin-top:0"><h2 style="margin:0">${esc(r.page)}</h2><button class="ghost sm" id="pl_listx" style="width:auto;margin:0 0 0 auto;padding:6px 14px">Đóng</button></div>
   <div class="muted" style="margin:6px 0 10px">Vòng này đã đăng ${esc(r.round)} video. Video "bỏ hẳn" sẽ không bao giờ được xoay vòng đăng lên Page này, các Page khác vẫn đăng bình thường.</div>
   <div class="tbl"><table><tr><th>Video</th><th>Trạng thái</th><th></th></tr>`+[...P.videos.filter(v=>!bn.has(v.fp)),...r.ban].map(v=>{const t=today.get(v.fp),x=bn.has(v.fp);
    return `<tr><td>${esc(v.file)}</td><td>${x?'<span class="LỖI">đã bỏ hẳn</span>':t&&t.off?"đã huỷ hôm nay, đăng ngày khác":t&&t.queued&&!t.skip?"hôm nay, đã vào hàng đăng":t?`hôm nay ${esc(t.time)}`:r.done.includes(v.fp)?"✓ đã đăng vòng này":"chưa đăng"}</td><td>${x?plB(r,v,"unban","Cho đăng lại"):plB(r,v,"ban","Bỏ hẳn khỏi Page")}</td></tr>`}).join("")+"</table></div>"}
$("fb_plan").addEventListener("click",async e=>{const L=e.target.closest("[data-plist]"),b=e.target.closest("[data-plop]");
  if(L){plList(L.dataset.plist);return}
  if(e.target.id==="pl_list"||e.target.id==="pl_listx"){$("pl_list").style.display="none";return}
  if(e.target.id==="pl_rightok"){const P=F.plan;if(!confirm(`Xác nhận bạn có quyền đăng các video trong lịch này lên ${P.no_rights.length} Page (video tự quay, hoặc được chủ sở hữu cho phép)?${P.enabled?"\n\nBài hôm nay đã quá giờ sẽ được đăng ngay, lần lượt theo giãn cách.":""}`))return;
    e.target.disabled=true;try{F.plan=(await fbpost("plan/rights")).plan;document.activeElement.blur();renderPlan()}catch(x){e.target.disabled=false}return}
  const mk=e.target.closest("[data-mk]");if(mk){F.pmk=mk.dataset.mk;renderPlan();return}
  if(!b)return;const {p,fp,plop:op}=b.dataset,r=F.plan.rotation.find(x=>x.page_id===p),it=r.items.find(x=>x.fp===fp),file=(it||[...F.plan.videos,...r.ban].find(x=>x.fp===fp)||{}).file||"";
  if(op==="ban"&&!confirm(`Bỏ hẳn "${file}" khỏi Page ${r.page}?\nXoay vòng sẽ không đăng video này lên Page này nữa${it&&!it.off?", kể cả hôm nay (nếu bài chưa đăng)":""}. Các Page khác vẫn đăng bình thường.`))return;
  const n=new Date(),hm=String(n.getHours()).padStart(2,"0")+":"+String(n.getMinutes()).padStart(2,"0");
  if(op==="unskip"&&F.plan.enabled&&it&&it.time<=hm&&!confirm(`Giờ đăng ${it.time} đã qua, bài sẽ được đăng ngay. Tiếp tục?`))return;
  b.disabled=true;try{const j=await fbpost("plan/choose",{page_id:p,fp,op});F.plan=j.plan;document.activeElement.blur();renderPlan();if($("pl_list").style.display!=="none")plList(p);if(j.note)alert(j.note)}catch(x){b.disabled=false}});
async function plAdd(src,go){const j=await fbpost("plan/add",{src,go}),b=$("pl_list"),L=(t,a,f)=>a.length?`<details ${t.startsWith("🆕")?"open":""} style="margin-top:8px"><summary><b>${t}: ${a.length}</b></summary><div class="muted" style="margin-top:4px">${a.map(f||(x=>esc(x.file))).join("<br>")}</div></details>`:"";
  F.plan=j.plan;renderPlan();b.dataset.p="";b.style.display="flex";
  $("pl_listin").innerHTML=`<div class="frow" style="margin-top:0"><h2 style="margin:0">${go?`Đã thêm ${j.copied} video mới`:"Kiểm tra video trước khi thêm"}</h2><button class="ghost sm" id="pl_listx" style="width:auto;margin:0 0 0 auto;padding:6px 14px">Đóng</button></div>
   <div class="muted" style="margin-top:6px">${esc(j.src)}</div>`+L("🆕 "+(go?"Video vừa thêm":"Video mới, sẽ chép vào"),j.new)+L("⛔ Đã có trong thư mục xoay vòng, không chép",j.have,x=>esc(x.file)+(x.file!==x.same?` = ${esc(x.same)}`:""))+L("⛔ Đã đăng ở đợt trước, không chép",j.old)+L("⚠ Trùng tên nhưng khác nội dung, không chép (đổi tên file rồi thêm lại nếu đúng là video khác)",j.name)+
   (j.new.length+j.have.length+j.old.length+j.name.length?"":'<div style="margin-top:8px">Thư mục này không có video.</div>')+
   (go?`<div style="margin-top:12px">Lịch hôm nay giữ nguyên, video mới được xếp từ ngày mai.${j.rot_stop?"":' <span class="LỖI">Ô "Chạy đủ một vòng thì dừng" đang tắt: hết video mới, Page sẽ đăng lặp lại video cũ.</span>'}</div>`:j.new.length?`<button id="pl_addgo" style="width:auto;margin-top:14px;padding:9px 20px">Chép ${j.new.length} video mới vào thư mục</button>`:'<div style="margin-top:12px">Không có video mới để thêm.</div>');
  if($("pl_addgo"))$("pl_addgo").onclick=async()=>{const g=$("pl_addgo");g.disabled=true;g.textContent="Đang chép…";try{await plAdd(src,true)}catch(e){g.disabled=false;g.textContent="Thử lại"}}}
$("pl_add").onclick=async()=>{if(F.plDirty)await plSaveCfg();const j=await fbpost("pick-folder",{});if(j.folder)plAdd(j.folder,false).catch(()=>{})};
$("pl_rspread").onclick=async()=>{if(!confirm("Chia lại giờ đều cho tất cả Page trong khoảng giờ đã đặt? Các giờ bạn tự sửa sẽ bị thay."))return;
  if(F.plDirty)await plSaveCfg();const r=await fbpost("plan/save",{rot_fixed_reset:true});F.plan=r.plan;renderPlan()};
$("pl_rpick").onclick=async()=>{const j=await fbpost("pick-folder",{initial:$("pl_rfolder").value});if(j.folder){$("pl_rfolder").value=j.folder;F.plDirty=true;await plSaveCfg()}};
$("pl_save").onclick=async()=>{await plSaveCfg();alert("Đã lưu lịch đăng theo ngày")};
$("pl_on").onchange=async()=>{const rot=$("pl_mode").value==="rotate";if($("pl_on").checked&&!confirm(rot?"Bật tự đăng xoay vòng: mỗi ngày mỗi Page đã chọn sẽ tự đăng số video đã đặt (không trùng nhau) "+($("pl_rtm").value==="fixed"?"đúng giờ cố định của Page đó":"vào giờ ngẫu nhiên trong khoảng giờ đã chọn")+" – xem bảng bên dưới. Các bài đã quá giờ hôm nay sẽ được đăng bù ngay. Tiếp tục?":"Bật tự đăng mỗi ngày: đến mỗi khung giờ app sẽ đăng video tương ứng lên TẤT CẢ Page đã chọn. Tiếp tục?")){$("pl_on").checked=false;return}plSaveCfg()};
$("pl_write").onclick=async()=>{await plSaveCfg();await fbpost("plan/write",{});alert("ChatGPT đang xem và viết mô tả AIDA cho từng video – kết quả hiện dần bên dưới.");setTimeout(loadPlan,3000)};
$("pl_rewrite").onclick=async()=>{if(!confirm("Cho ChatGPT viết lại mô tả cho tất cả video hôm nay?"))return;await fbpost("plan/write",{force:true});setTimeout(loadPlan,3000)};
$("pl_now").onclick=async()=>{if(!confirm($("pl_mode").value==="rotate"?"Đưa ngay các bài xoay vòng hôm nay đã tới giờ vào hàng đăng?":"Đưa ngay các video của những khung giờ đã tới vào hàng đăng cho tất cả Page đã chọn?"))return;
  const j=await fbpost("plan/run",{});alert(`Đã đưa ${j.items} bài vào hàng chờ đăng. Theo dõi ở Tiến trình.`);loadPlan()};
// ---------------- Agent
const AG={data:null,timer:null,draft:{}};
async function agpost(id,a,b){const r=await post(`/api/agents/${id}/${a}`,b||{});const j=await r.json().catch(()=>({}));if(!r.ok){alert(j.error||"Lỗi");throw new Error(j.error)}return j}
async function loadAg(){const r=await (await fetch("/api/agents")).json();AG.data=r;renderAg();
  clearTimeout(AG.timer);if(!$("v_ag").classList.contains("hide"))AG.timer=setTimeout(loadAg,r.agents.some(a=>a.running)?2500:8000)}
function agField(a,k,label,type,extra){const v=a.settings[k];const id=`ags_${a.id}_${k}`;
  if(type==="bool")return `<label class="chk"><input type="checkbox" id="${id}" ${v?"checked":""}> ${label}</label>`;
  return `<div><label>${label}</label><input id="${id}" ${type==="num"?'type="number" min="0"':''} value="${esc(v==null?"":String(v))}" ${extra||""}></div>`}
const AGF={dang_video:[["enabled","Bật tự động hoàn toàn","bool"],["allow_publish","Được tự đăng (bỏ tick = chỉ chuẩn bị + duyệt)","bool"],
  ["interval_min","Kiểm tra mỗi (phút)","num"],["max_posts_per_page_day","Tối đa bài/Page/ngày","num"],["active_from","Hoạt động từ","txt"],["active_to","đến","txt"],["min_gap_min","Giãn cách giữa 2 bài cùng Page (phút)","num"]],
 tim_kiem:[["enabled","Bật tự động hoàn toàn","bool"],["fill_missing","Tự bổ sung link 1688 còn thiếu","bool"],["topics","Chủ đề / ngách (cách nhau dấu phẩy)","txt",'placeholder="túi xách nữ, balo, ví"'],["times","Giờ chạy mỗi ngày","txt",'placeholder="08:00, 14:00"'],
  ["max_runs_per_day","Tối đa lượt tìm/ngày","num"],["keywords_per_run","Từ khóa/lượt","num"],["max_products","Sản phẩm/lượt","num"],["days_back","Video trong (ngày)","num"]]};
const AGHINT={dang_video:"Ví dụ: “Kiểm tra các Page và đăng bài còn thiếu hôm nay”, “Gắn thư mục D:\\Video\\Tui cho Page Túi Xinh”, “Từ nay viết giọng trẻ trung, xưng shop – hãy nhớ”",
 tim_kiem:"Ví dụ: “Tìm sản phẩm túi đeo chéo nữ mini”, “Hôm nay có sản phẩm nào đáng test?”, “Ngách của shop là túi xách và balo – hãy nhớ”"};
function renderAg(){const d=AG.data;if(!d)return;
  $("agnote").innerHTML=d.openai?`2 agent dùng <b>ChatGPT</b> để tự suy nghĩ và điều khiển MKT-TALLC. Bật <b>tự động hoàn toàn</b> để agent tự chạy theo lịch khi app đang mở; mỗi chu kỳ ghi báo cáo vào tab <b>AGENT</b> trên Google Sheets.`
   :`<b>Chưa có khóa OpenAI API.</b> Vào <a href="#" onclick="tab('set');return false">Cài đặt</a> → ô “OpenAI (ChatGPT) API key”. Khóa lấy tại platform.openai.com/api-keys (gói ChatGPT Plus không dùng được cho API).`;
  for(const a of d.agents){const ta=$("agin_"+a.id);if(ta)AG.draft[a.id]=ta.value}
  const focus=document.activeElement&&document.activeElement.id;
  const keep={};document.querySelectorAll("#aglist input,#aglist textarea").forEach(e=>{if(e.id&&e.type!=="checkbox")keep[e.id]=e.value;else if(e.id)keep[e.id]=e.checked});
  const opened=[...document.querySelectorAll("#aglist details")].map(x=>x.open);
  $("aglist").innerHTML=d.agents.map(a=>`<section class="card">
   <div class="agh"><h2>${a.id==="dang_video"?"📤":"🔎"} ${esc(a.name)}</h2>
    <span>${a.running?`<span class="st2 appr">Đang ${esc(a.running)}…</span>`:a.settings.enabled?'<span class="st2 done">Tự động: BẬT</span>':'<span class="st2">Tự động: tắt</span>'}</span></div>
   <div class="muted">Chu kỳ gần nhất: ${esc(a.last_cycle||"chưa chạy")} · mẫu ${esc(a.model)}</div>
   <div class="msgs" id="msgs_${a.id}">${a.chat.length?a.chat.map(m=>`<div class="m ${m.role==="user"?"u":"a"}">${esc(m.content)}<small>${esc(m.time||"")}</small></div>`).join(""):`<div class="muted">${AGHINT[a.id]}</div>`}</div>
   <div class="ask"><textarea id="agin_${a.id}" placeholder="Ra lệnh cho agent…" onkeydown="if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();agSend('${a.id}')}">${esc(AG.draft[a.id]||"")}</textarea><button onclick="agSend('${a.id}')" ${a.running?"disabled":""}>Gửi</button></div>
   <div class="frow"><button class="ghost sm" style="width:auto;margin:0;padding:6px 12px" onclick="agRun('${a.id}')" ${a.running?"disabled":""}>Chạy 1 chu kỳ ngay</button>
    <button class="ghost sm" style="width:auto;margin:0;padding:6px 12px" onclick="agpost('${a.id}','chat/clear').then(loadAg)">Xóa hội thoại</button></div>
   <details><summary>Cài đặt & giới hạn</summary><div class="agset">${AGF[a.id].map(f=>agField(a,...f)).join("")}</div>
    <button class="sm" style="width:auto;padding:7px 16px" onclick="agSave('${a.id}')">Lưu cài đặt agent</button></details>
   <details><summary>Ghi nhớ của agent (${a.notes.length})</summary><div class="notes">${a.notes.map((n,i)=>`<div><span>${i+1}. ${esc(n)}</span><a onclick="agpost('${a.id}','notes/delete',{index:${i}}).then(loadAg)">xóa</a></div>`).join("")||'<div class="muted">Chưa có. Dặn agent “hãy nhớ …” trong khung chat, hoặc thêm ở đây.</div>'}</div>
    <div class="ask"><input id="agn_${a.id}" placeholder="Thêm quy tắc, ví dụ: Không đăng Page X vào Chủ nhật"><button class="ghost" onclick="agNote('${a.id}')">Thêm</button></div></details>
   <details><summary>Nhật ký hoạt động</summary><div class="log">${a.activity.map(e=>`<div class="${e.level.split(" ")[0]}">${esc(e.time)} – ${esc(e.text)}</div>`).join("")||'<div class="muted">Chưa có</div>'}</div></details>
  </section>`).join("");
  for(const a of d.agents){const m=$("msgs_"+a.id);if(m)m.scrollTop=m.scrollHeight}
  document.querySelectorAll("#aglist details").forEach((x,i)=>{if(opened[i]){x.open=true;x.querySelectorAll("input,textarea").forEach(e=>{if(e.id in keep){if(e.type==="checkbox")e.checked=keep[e.id];else e.value=keep[e.id]}})}});
  if(focus&&$(focus))$(focus).focus();}
async function agSend(id){const t=$("agin_"+id).value.trim();if(!t)return;await agpost(id,"chat",{text:t});AG.draft[id]="";$("agin_"+id).value="";loadAg()}
async function agRun(id){await agpost(id,"run");loadAg()}
async function agNote(id){const t=$("agn_"+id).value.trim();if(!t)return;await agpost(id,"notes/add",{text:t});loadAg()}
async function agSave(id){const a=AG.data.agents.find(x=>x.id===id);const b={};
  for(const [k,,type] of AGF[id]){const el=$(`ags_${id}_${k}`);b[k]=type==="bool"?el.checked:el.value}
  await agpost(id,"settings",b);loadAg();alert("Đã lưu cài đặt "+a.name)}

loadV();fetch("/api/videos").then(r=>r.json()).then(r=>{if(r.running)V.timer=setInterval(loadV,2500)});
nav(A.popped?"ads":(()=>{try{return localStorage.getItem("scout_nav")}catch(e){return ""}})()||"vid");
if(CUR!=="acc"&&NAV[CUR].v!=="fb")fetch("/api/fb").then(r=>r.json()).then(r=>{F.data=r;renderFb()});
</script></body></html>"""
PAGE = PAGE.replace("<!--SHOPEE_HTML-->", shopee_ui.HTML).replace("/*SHOPEE_JS*/", shopee_ui.JS)
PAGE = PAGE.replace("<!--PKCHAT_HTML-->", pancake_chat_ui.HTML).replace("/*PKCHAT_JS*/", pancake_chat_ui.JS)


# ------------------------------------------------------------ KD-TALLC: cùng trang, chỉ hiện phần chat
KD_NAV = ("pkchat", "pancake", "set")
KD_KEEP = ("gem", "ai", "sheet", "sa", "save")         # ô cài đặt cần cho phần chat
KD_HEAD = """<style>[data-nav]:not([data-nav=pkchat]):not([data-nav=pancake]):not([data-nav=set]),.side .sec,#topstat,#topbusy,#pausebtn,#v_set>.card:first-child,.kdno{display:none!important}</style>
<script>const KD=%s;(()=>{const _f=window.fetch.bind(window),ok=%s;window.fetch=(u,o)=>{const p=String(u&&u.url||u);return p==="/"||ok.some(x=>p.startsWith(x))?_f(u,o):new Promise(()=>{})}})();
document.addEventListener("DOMContentLoaded",()=>{authFirst=()=>KD.find(k=>authCan(k));const go=nav;nav=(k,s)=>go(KD.includes(k)?k:"pkchat",s);nav("pkchat");
 const keep=%s,$=i=> document.getElementById(i),c=$("save").closest("section");
 c.querySelectorAll("input,select").forEach(e=>{if(!keep.includes(e.id)){const f=e.closest(".frow");(f||e).classList.add("kdno");const l=(f||e).previousElementSibling;if(e.previousElementSibling&&e.previousElementSibling.tagName==="LABEL")e.previousElementSibling.classList.add("kdno")}});
 document.querySelectorAll("#v_set .steps,#teamkey,#expc,#exopts,#rotbtn,#rotbox,#clearh,#hist,#v_set .note[style]").forEach(e=>e.classList.add("kdno"));
 document.querySelectorAll("#v_set h2").forEach(h=>{if(/Hướng dẫn nhanh|Lịch sử sản phẩm/.test(h.textContent))h.classList.add("kdno")});
});</script>"""


def page() -> str:
    if not edition.KD:
        return PAGE
    head = KD_HEAD % tuple(json.dumps(list(x)) for x in (KD_NAV, edition.KD_PATHS, KD_KEEP))
    return (PAGE.replace("</head>", head + "</head>", 1).replace("MKT-<", "KD-<").replace("cau_hinh_MKT-TALLC", "cau_hinh_#").replace("MKT-TALLC", "KD-TALLC")
            .replace("cau_hinh_#", "cau_hinh_MKT-TALLC").replace("(lịch đăng và agent vẫn chạy)", "(AI vẫn trả lời khách)"))
