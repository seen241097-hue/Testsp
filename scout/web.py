"""Giao diện ứng dụng (chỉ dùng thư viện chuẩn) – chạy cục bộ tại http://127.0.0.1:8765"""
from __future__ import annotations

import json
import os
import subprocess
import time
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__
from . import ai
from .config import apply_economy, load_config, save_env, with_overrides
from .history import FILE_NAME as HISTORY_FILE
from .paths import data_dir, ensure_user_files
from .history import History
from .pipeline import RunLog, safe_run, with_retry
from . import videosearch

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


def _fb_payload():
    from .facebook import service as fbs
    st = fbs.store()
    pages = st.public_pages()
    for p in pages:
        p.update(fbs.folder_stats(p.get("folder"), p.get("recursive")))
        p["messenger"] = f"https://m.me/{p.get('username') or p['id']}"
    q = sorted(st.data["queue"], key=lambda x: x.get("created", ""), reverse=True)[:150]
    names = {p["id"]: p.get("name", "") for p in pages}
    with FB_LOCK:
        busy = sorted(FB_BUSY)
    return {"accounts": st.public_accounts(), "pages": pages,
            "queue": [{**it, "page_name": names.get(it["page_id"], it["page_id"])} for it in q],
            "events": list(reversed(fbs.poster().events[-60:])), "busy": busy, "settings": st.data["settings"],
            "gemini": bool(os.environ.get("GEMINI_API_KEY")), "now": time.strftime("%H:%M")}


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
        videosearch.search(cfg, params["keyword"], set(params.get("platforms") or ["tiktok_vn", "douyin"]),
                           log, with_retry, hook=hook, cancel=VCANCEL)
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
    st.update(keyword=(res or {}).get("keyword", ""), zh=(res or {}).get("zh", ""),
              searched_at=(res or {}).get("searched_at", ""), cards=videosearch.cards_from_result(res, hist))
    return st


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


def _settings_status():
    sa = _sa_file()
    email = ""
    if sa and sa.exists():
        try:
            email = json.loads(sa.read_text(encoding="utf-8")).get("client_email", "")
        except (OSError, json.JSONDecodeError):
            email = "(file không hợp lệ)"
    hist = data_dir() / HISTORY_FILE
    n_hist = 0
    if hist.exists():
        try:
            n_hist = len(json.loads(hist.read_text(encoding="utf-8")).get("products", {}))
        except (OSError, json.JSONDecodeError):
            pass
    return {
        "apify": _mask(os.environ.get("APIFY_TOKEN")), "ai": _mask(os.environ.get("ANTHROPIC_API_KEY")),
        "gemini": _mask(os.environ.get("GEMINI_API_KEY")), "openai": _mask(os.environ.get("OPENAI_API_KEY")),
        "openai_model": os.environ.get("OPENAI_MODEL", ""),
        "ai_provider": os.environ.get("SCOUT_AI_PROVIDER", "auto"), "ai_active": ai.provider(load_config(CFG_PATH)) or "",
        "sheet_id": os.environ.get("GOOGLE_SHEET_ID", ""), "sa_email": email,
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


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/":
            return self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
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
        if self.path == "/api/videos":
            return self._send(200, _video_payload())
        if self.path == "/api/fb":
            return self._send(200, _fb_payload())
        if self.path == "/api/agents":
            from .agents import service as ags
            return self._send(200, {"agents": ags.all_public(), "openai": bool(os.environ.get("OPENAI_API_KEY"))})
        self._send(404, {"error": "not found"})

    def _json(self):
        n = int(self.headers.get("Content-Length", 0))
        if n > 2_000_000:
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
        if self.path == "/api/run":
            with LOCK:
                if STATE["running"]:
                    return self._send(409, {"error": "Đang có lần chạy khác"})
                STATE.update(running=True, pct=0, msg="Đang khởi động", logs=[], summary=None, fatal=None)
            threading.Thread(target=_job, args=(body,), daemon=True).start()
            return self._send(202, {"ok": True})
        if self.path == "/api/settings":
            return self._save_settings(body)
        if self.path == "/api/videos/search":
            if not str(body.get("keyword", "")).strip():
                return self._send(400, {"error": "Nhập từ khóa"})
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
            return self._send(200, export_config())
        if self.path == "/api/import-config":
            try:
                import_config(body.get("content", ""))
            except ValueError as e:
                return self._send(400, {"error": str(e)})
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
                return self._send(200, fbs.rescan(body["account_id"]))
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
                    st.data["settings"]["no_cross_page_dupes"] = bool(body.get("no_cross_page_dupes", True))
                    st.save()
                return self._send(200, {"ok": True})
            if action == "prepare":
                pid, n = body["page_id"], int(body.get("count") or 1)
                if not st.data["pages"][pid].get("rights_ok"):
                    return self._send(400, {"error": "Tick xác nhận quyền đăng video trong thư mục này trước"})
                ok = _fb_bg(f"Tạo bài · {st.data['pages'][pid]['name']}", fbs.poster().prepare, pid, n,
                            body.get("hint", ""))
                return self._send(202 if ok else 409, {"ok": ok})
            if action == "item":
                fields = {k: body[k] for k in ("title", "caption") if k in body}
                if body.get("approve"):
                    fields["status"] = ST_APPROVED
                elif body.get("unapprove"):
                    fields["status"] = ST_REVIEW
                return self._send(200, st.update_item(body["id"], **fields))
            if action == "item/delete":
                st.remove_item(body["id"])
                return self._send(200, {"ok": True})
            if action == "item/rewrite":
                ok = _fb_bg(f"Viết lại · {body['id']}", fbs.poster().rewrite, body["id"], body.get("hint", ""))
                return self._send(202 if ok else 409, {"ok": ok})
            if action == "publish":
                if body.get("id"):
                    ok = _fb_bg(f"Đăng · {body['id']}", fbs.poster().publish, body["id"])
                else:
                    ok = _fb_bg("Đăng các bài đã duyệt", fbs.poster().publish_approved)
                return self._send(202 if ok else 409, {"ok": ok})
        except fbs.GraphError as e:
            return self._send(400, {"error": str(e)})
        except (ValueError, KeyError, PermissionError, FileNotFoundError) as e:
            return self._send(400, {"error": str(e)})
        return self._send(404, {"error": "not found"})

    def _save_settings(self, body):
        values = {
            "APIFY_TOKEN": body.get("apify"), "ANTHROPIC_API_KEY": body.get("ai"),
            "GEMINI_API_KEY": body.get("gemini"), "OPENAI_API_KEY": body.get("openai"),
            "OPENAI_MODEL": body.get("openai_model"), "SCOUT_AI_PROVIDER": body.get("ai_provider"),
            "GOOGLE_SHEET_ID": _sheet_id(body.get("sheet_id")), "SCOUT_SINK": body.get("sink"),
        }
        sa = body.get("sa_json")
        if sa:
            try:
                info = json.loads(sa)
                assert info.get("client_email") and info.get("private_key")
            except (json.JSONDecodeError, AssertionError, AttributeError):
                return self._send(400, {"error": "File service account không hợp lệ (cần file JSON tải từ Google Cloud)"})
            d = data_dir() / "secrets"
            d.mkdir(exist_ok=True)
            (d / "service_account.json").write_text(sa, encoding="utf-8")
            values["GOOGLE_SERVICE_ACCOUNT_FILE"] = "secrets/service_account.json"
        save_env(values)
        return self._send(200, {"ok": True, "settings": _settings_status()})


SHARED_KEYS = ["APIFY_TOKEN", "GEMINI_API_KEY", "OPENAI_API_KEY", "OPENAI_MODEL", "ANTHROPIC_API_KEY", "SCOUT_AI_PROVIDER", "GOOGLE_SHEET_ID", "SCOUT_SINK"]


def export_config() -> dict:
    """Gói cấu hình chung (không gồm tên người dùng) để gửi cho nhân viên."""
    sa = _sa_file()
    return {
        "format": "productscout-config", "version": 1, "created_by": os.environ.get("SCOUT_USER", ""),
        "values": {k: os.environ.get(k, "") for k in SHARED_KEYS if os.environ.get(k)},
        "service_account_json": sa.read_text(encoding="utf-8") if sa and sa.exists() else "",
    }


def import_config(content: str) -> None:
    try:
        data = json.loads(content)
        assert data.get("format") == "productscout-config"
    except (json.JSONDecodeError, AssertionError, AttributeError):
        raise ValueError("File không phải cấu hình ProductScout (cau_hinh_ProductScout.json)")
    values = {k: v for k, v in (data.get("values") or {}).items() if k in SHARED_KEYS}
    sa = data.get("service_account_json") or ""
    if sa:
        d = data_dir() / "secrets"
        d.mkdir(exist_ok=True)
        (d / "service_account.json").write_text(sa, encoding="utf-8")
        values["GOOGLE_SERVICE_ACCOUNT_FILE"] = "secrets/service_account.json"
    save_env(values)


def _sheet_id(v: str | None) -> str | None:
    """Chấp nhận cả link Google Sheets lẫn ID."""
    if not v:
        return v
    import re
    m = re.search(r"/spreadsheets/d/([a-zA-Z0-9_-]+)", v)
    return m.group(1) if m else v.strip()


def serve(cfg_path=None, port=8765, open_browser=True):
    global CFG_PATH
    CFG_PATH = cfg_path
    ensure_user_files()
    try:
        from .facebook import service as fbs
        fbs.poster().start_scheduler()          # lịch tự đăng chạy khi app đang mở
    except Exception as e:  # noqa: BLE001
        print("Không khởi động được lịch tự đăng:", e)
    try:
        from .agents import service as ags
        ags.init(_agent_run_products, _agent_run_videos, _agent_history,
                 lambda: _saved_conditions(load_config(CFG_PATH)))
    except Exception as e:  # noqa: BLE001
        print("Không khởi động được agent:", e)
    for p in range(port, port + 20):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", p), Handler)
            break
        except OSError:
            continue
    else:
        raise SystemExit("Không mở được cổng mạng cục bộ (8765–8784 đều bận)")
    url = f"http://127.0.0.1:{p}"
    print("=" * 60)
    print(f"  Product Scout {__version__} đang chạy tại {url}")
    print(f"  Thư mục dữ liệu: {data_dir()}")
    print("  Đóng cửa sổ này để thoát ứng dụng.")
    print("=" * 60)
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


PAGE = r"""<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Product Scout – Tìm sản phẩm đáng test</title>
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
.qi textarea{min-height:200px;font-size:14px}.qi input{font-size:14px}.qi .side{font-size:13px}.qi .side button{width:100%;margin:6px 0 0;padding:7px;font-size:13px}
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
</style></head><body>
<header><div><h1>Product Scout</h1><p>TikTok VN / Douyin → 1688 → Shopee → Google Sheets</p></div>
<div class="tabs"><span class="muted" id="who" style="margin-right:8px"></span><button id="t_vid" class="on">Tìm video</button><button id="t_run">Tìm sản phẩm</button><button id="t_fb">Facebook</button><button id="t_ag">Agent</button><button id="t_set">Cài đặt</button></div></header>
<div id="namebox" class="hide" style="position:fixed;inset:0;background:rgba(16,24,40,.45);display:flex;align-items:center;justify-content:center;z-index:9">
 <div class="card" style="width:380px"><h2>Bạn là ai?</h2><p class="muted">Tên này được ghi vào Google Sheets để phân biệt ai đã tìm sản phẩm nào.</p>
 <input id="uname" placeholder="Ví dụ: Lan" maxlength="40"><button id="usave">Lưu tên</button></div></div>
<main>
<div id="v_vid">
 <section class="card">
  <div class="srow"><input id="vkw" placeholder="Nhập từ khóa tiếng Việt, vd: túi kẹp nách, túi tote canvas…">
   <button id="vgo" style="width:auto;margin:0;padding:9px 22px">Tìm</button>
   <button id="vstop" class="ghost hide" style="width:auto;margin:0;padding:9px 16px">Dừng</button></div>
  <div class="frow">
   <span class="flab">Nền tảng</span><label class="chk"><input type="checkbox" id="vtt" checked> TikTok VN</label><label class="chk"><input type="checkbox" id="vdy" checked> Douyin</label>
   <span class="flab">Đăng trong</span><select id="vdays" class="sm"><option value="7">7 ngày</option><option value="30" selected>30 ngày</option><option value="90">90 ngày</option></select>
   <span class="flab">Số video / nền tảng</span><select id="vlim" class="sm"><option>15</option><option selected>30</option><option>50</option></select>
   <label class="chk" title="Mỗi bình luận Apify tính phí như 1 video: 10 bình luận/video ≈ tốn gấp 11 lần"><input type="checkbox" id="vcmt"> Lấy bình luận hỏi mua (tốn gấp ~11 lần)</label>
   <span class="muted" id="vzh"></span>
  </div>
  <div id="vprog" class="vprog hide"></div>
  <div class="muted" id="vmsg" style="margin-top:8px">Mỗi lần tìm dùng tín dụng Apify (nhiều video hơn = tốn hơn). Kết quả lần tìm gần nhất được giữ lại khi mở lại app.</div>
 </section>
 <section class="card" style="margin-top:16px" id="vres">
  <div class="frow" style="margin-top:0"><label class="chk"><input type="checkbox" id="vall"> <b id="vcount">0 video</b></label>
   <input id="vtopn" type="number" min="1" value="10" class="sm" style="width:70px"><button class="ghost sm" id="vtop" style="width:auto;margin:0;padding:6px 12px">Chọn video đầu</button>
   <span class="muted" id="vwhen" style="margin-left:auto"></span></div>
  <div class="frow"><span class="flab">Sắp theo</span><span class="chips" data-g="sort"><b data-v="views" class="on">View nhiều nhất</b><b data-v="vpd">View/ngày</b><b data-v="new">Mới nhất</b><b data-v="intent">Nhiều người hỏi mua</b></span></div>
  <div class="frow"><span class="flab">View tối thiểu</span><span class="chips" data-g="minv"><b data-v="0" class="on">Tất cả</b><b data-v="10000">≥ 10k</b><b data-v="100000">≥ 100k</b><b data-v="1000000">≥ 1tr</b></span>
   <span class="flab">Nền tảng</span><span class="chips" data-g="plat"><b data-v="" class="on">Tất cả</b><b data-v="tiktok_vn">TikTok</b><b data-v="douyin">Douyin</b></span>
   <label class="chk" style="margin-left:8px"><input type="checkbox" id="vhide"> Ẩn video đã phân tích</label></div>
  <div id="vgrid" class="vgrid"></div>
  <div id="vempty" class="muted" style="padding:30px 0;text-align:center">Chưa có kết quả. Nhập từ khóa và bấm Tìm.</div>
 </section>
 <div class="vbar"><span id="vsel">0 video đã chọn</span><button id="vana" style="width:auto;margin:0;padding:9px 18px" disabled>Phân tích sản phẩm từ video đã chọn</button></div>
</div>
<div id="v_fb" class="hide">
 <div class="fbtabs"><b data-s="pages" class="on">Page & thư mục</b><b data-s="queue">Hàng chờ đăng <span id="qcount"></span></b><b data-s="acc">Tài khoản Facebook</b><b data-s="log">Hoạt động</b>
  <span class="muted" id="fbbusy" style="margin-left:auto"></span></div>
 <section id="fb_acc" class="card hide">
  <h2>Tài khoản Facebook đã kết nối</h2><div id="acclist" class="muted">Chưa có tài khoản nào.</div>
  <h2 style="margin-top:18px">Thêm / cập nhật tài khoản</h2>
  <div class="fbform"><label>App ID</label><input id="fb_app" placeholder="vd 1234567890">
   <label>App Secret</label><input id="fb_sec" type="password" autocomplete="off">
   <label>User access token</label><textarea id="fb_tok" placeholder="EAAG…" style="min-height:60px"></textarea>
   <button id="fb_conn" style="width:auto;padding:9px 20px">Kết nối & quét Page</button><div id="fb_connmsg" class="muted"></div></div>
  <details style="margin-top:14px"><summary><b>Hướng dẫn lấy App ID, App Secret và token (làm 1 lần, khoảng 10 phút)</b></summary>
   <ol class="steps">
    <li>Vào <b>developers.facebook.com/apps</b> → <b>Create app</b> → chọn loại cho doanh nghiệp (Business) → đặt tên, ví dụ "ProductScout".</li>
    <li>Trong app: <b>App settings → Basic</b> → copy <b>App ID</b> và <b>App Secret</b> (bấm Show).</li>
    <li>Thêm sản phẩm <b>Facebook Login for Business</b> (hoặc Facebook Login) vào app.</li>
    <li>Mở <b>developers.facebook.com/tools/explorer</b> → chọn đúng app ở góc phải → <b>Get User Access Token</b> → tick <b>pages_show_list, pages_read_engagement, pages_manage_posts</b> → đăng nhập, chọn các Page cần đăng → copy token.</li>
    <li>Dán 3 thông tin vào đây và bấm Kết nối. App tự đổi sang token dài hạn (khoảng 60 ngày); token của từng Page lấy từ đó không tự hết hạn trừ khi bạn đổi mật khẩu/thu hồi quyền.</li>
    <li>Nhân viên muốn dùng tài khoản Facebook của họ: thêm họ vào <b>App roles</b> (Developer/Tester) của app rồi họ làm lại bước 4 bằng tài khoản của họ. App ở chế độ phát triển vẫn đăng được lên Page của chính những người có vai trò trong app.</li>
   </ol>
   <div class="note">App ID/Secret và token được mã hóa bằng tài khoản Windows của bạn và chỉ gửi tới Facebook. Đây là API chính thức nên không cần đăng nhập Facebook trong trình duyệt ẩn và không lo checkpoint vì "đăng nhập lạ".</div>
  </details>
 </section>
 <section id="fb_pages" class="card">
  <div class="frow" style="margin-top:0"><h2 style="margin:0">Page</h2>
   <label class="chk" style="margin-left:auto"><input type="checkbox" id="fb_nodup"> Không đăng trùng một video lên nhiều Page</label></div>
  <div id="pagelist" class="muted" style="margin-top:10px">Chưa có Page. Vào "Tài khoản Facebook" để kết nối.</div>
 </section>
 <section id="fb_queue" class="card hide">
  <div class="frow" style="margin-top:0"><h2 style="margin:0">Hàng chờ đăng</h2>
   <span class="chips" data-g="qf"><b data-v="" class="on">Tất cả</b><b data-v="Chờ duyệt">Chờ duyệt</b><b data-v="Đã duyệt – chờ đăng">Đã duyệt</b><b data-v="Đã đăng">Đã đăng</b><b data-v="Lỗi">Lỗi</b></span>
   <button id="fb_pubAll" style="width:auto;margin:0 0 0 auto;padding:8px 16px">Đăng tất cả bài đã duyệt</button></div>
  <div id="qlist" style="margin-top:12px"></div>
 </section>
 <section id="fb_log" class="card hide"><h2>Hoạt động</h2><div id="evlist" class="log" style="max-height:none"></div></section>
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
<div id="v_ag" class="hide">
 <div class="note" style="margin:0 0 14px" id="agnote"></div>
 <div class="ag" id="aglist"></div>
</div>
<div id="v_set" class="hide"><div class="grid">
<section class="card">
  <h2>Khóa truy cập</h2>
  <label>Apify API token <span class="muted" id="s_apify"></span></label><input id="apify" type="password" placeholder="apify_api_…" autocomplete="off">
  <label>Google Gemini API key – AI nhận diện sản phẩm, <b>miễn phí</b> <span class="muted" id="s_gem"></span></label><input id="gem" type="password" placeholder="AIza…" autocomplete="off">
  <label>OpenAI (ChatGPT) API key – bộ não của 2 agent, trả phí theo lượt dùng <span class="muted" id="s_oai"></span></label><input id="oai" type="password" placeholder="sk-…" autocomplete="off">
  <label>Mẫu ChatGPT cho agent <span class="muted">(bỏ trống = gpt-5.4-mini, rẻ và đủ dùng)</span></label><input id="oaim" placeholder="gpt-5.4-mini">
  <label>Anthropic (Claude) API key – AI trả phí, không bắt buộc <span class="muted" id="s_ai"></span></label><input id="ai" type="password" placeholder="sk-ant-…" autocomplete="off">
  <label>AI dùng để nhận diện</label><select id="aiprov"><option value="auto">Tự động (có Claude thì dùng Claude, không thì Gemini)</option><option value="gemini">Luôn dùng Gemini (miễn phí)</option><option value="claude">Luôn dùng Claude</option></select>
  <label>Link hoặc ID Google Sheets</label><input id="sheet" placeholder="https://docs.google.com/spreadsheets/d/…">
  <label>File service account Google (.json)</label><input id="sa" type="file" accept=".json,application/json">
  <div class="muted" id="s_sa"></div>
  <label>Mặc định xuất ra</label><select id="s_sink"><option value="google">Google Sheets</option><option value="xlsx">File Excel</option></select>
  <button id="save">Lưu cài đặt</button><div class="muted" id="saved"></div>
</section>
<section class="card">
  <h2>Hướng dẫn nhanh</h2>
  <ol class="steps">
    <li><b>Apify</b>: đăng ký apify.com → Settings → API &amp; Integrations → copy Personal API token.</li>
    <li><b>Gemini (miễn phí)</b>: aistudio.google.com/apikey → đăng nhập Google → Create API key → copy. Dùng để tách đúng từng mẫu sản phẩm từ video.</li>
    <li><b>Claude (tùy chọn, trả phí)</b>: console.anthropic.com → Billing nạp credit → API Keys → Create key.</li>
    <li><b>Google Sheets</b>: Google Cloud → bật Google Sheets API → tạo Service account → Keys → JSON. Chọn file JSON ở đây, rồi chia sẻ file Sheets cho email service account (quyền Người chỉnh sửa).</li>
  </ol>
  <div class="note">Khóa được lưu trên máy này tại <span id="ddir"></span> (file .env), không gửi đi đâu ngoài nhà cung cấp tương ứng.</div>
  <h2 style="margin-top:18px">Dùng chung cho nhân viên</h2>
  <p class="muted">Người quản lý bấm <b>Xuất cấu hình</b> → gửi file cho nhân viên qua kênh riêng tư. Nhân viên mở ProductScout → Cài đặt → <b>Nhập cấu hình</b> → nhập tên của mình là dùng được, kết quả đổ chung về một Google Sheets.</p>
  <div class="note" style="background:#fef0c7">File cấu hình chứa toàn bộ khóa (Apify, AI, Google). Chỉ gửi cho người tin cậy, không đăng lên nhóm chat công khai.</div>
  <div class="row"><button class="ghost" id="expc" style="width:auto;padding:8px 14px">Xuất cấu hình</button>
  <label class="ghost" style="margin:16px 0 0;padding:8px 14px;border:1px solid var(--line);border-radius:8px;cursor:pointer;font-weight:500">Nhập cấu hình<input type="file" id="impc" accept=".json" style="display:none"></label>
  <button class="ghost" id="chname" style="width:auto;padding:8px 14px">Đổi tên người dùng</button></div>
  <div class="muted" id="impmsg"></div>
  <h2 style="margin-top:18px">Lịch sử sản phẩm đã tìm</h2>
  <div class="muted" id="hist"></div>
  <div class="row"><button class="ghost" id="openf" style="width:auto;padding:8px 14px">Mở thư mục dữ liệu</button>
  <button class="ghost" id="clearh" style="width:auto;padding:8px 14px">Xóa lịch sử (tìm lại từ đầu)</button></div>
</section></div></div>
</main>
<script>
const $=id=>document.getElementById(id);
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const vnd=x=>x==null?"—":Math.round(x).toLocaleString("vi-VN")+" ₫";
const cls={"Ưu tiên test":"s-uu","Test nhỏ":"s-nho","Cần xác minh":"s-xm","Tạm bỏ":"s-bo"};
const post=(u,b)=>fetch(u,{method:"POST",headers:{"Content-Type":"application/json","X-Scout":"1"},body:JSON.stringify(b||{})});
let timer=null,S={};
const iso=d=>new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,10);
function setRange(n){const t=new Date();$("dto").value=iso(t);$("dfrom").value=iso(new Date(t.getTime()-(n-1)*864e5));return false}
document.addEventListener("click",e=>{const m={d7:7,d30:30,d90:90}[e.target.id];if(m){e.preventDefault();setRange(m)}});
function tab(name){if(name==="fb")loadFb();if(name==="ag")loadAg();for(const n of ["vid","run","set","fb","ag"]){$("v_"+n).classList.toggle("hide",n!==name);$("t_"+n).classList.toggle("on",n===name)}}
$("t_vid").onclick=()=>tab("vid");$("t_ag").onclick=()=>tab("ag");$("t_fb").onclick=()=>tab("fb");$("t_run").onclick=()=>tab("run");$("t_set").onclick=()=>tab("set");
function showSettings(s){S=s;
  $("s_apify").textContent=s.apify?`(đã lưu ${s.apify})`:"(chưa có)";$("s_ai").textContent=s.ai?`(đã lưu ${s.ai})`:"(chưa có)";
  $("s_gem").textContent=s.gemini?`(đã lưu ${s.gemini})`:"(chưa có)";$("s_oai").textContent=s.openai?`(đã lưu ${s.openai})`:"(chưa có)";$("oaim").value=s.openai_model||"";$("aiprov").value=s.ai_provider||"auto";
  $("sheet").value=s.sheet_id||"";$("s_sa").innerHTML=s.sa_email?`Đã lưu. Chia sẻ Google Sheets cho: <b>${esc(s.sa_email)}</b>`:"Chưa có file service account.";
  if(s.sink)$("s_sink").value=s.sink;$("ddir").textContent=s.data_dir;
  $("who").innerHTML=s.user?`Người dùng: <b>${esc(s.user)}</b>`:"";if(!s.user)$("namebox").classList.remove("hide");else $("namebox").classList.add("hide");
  $("hist").textContent=`Máy này đang nhớ ${s.history_count} sản phẩm đã tìm (khi dùng Google Sheets chung, lịch sử của cả nhóm được đọc thêm từ Sheets mỗi lần chạy). Các sản phẩm này sẽ bị loại khi bật "Loại bỏ sản phẩm đã tìm thấy ở lần trước".`;
  const pill=(ok,t)=>`<span class="pill ${ok?'y':'n'}">${t}</span>`;
  $("ready").innerHTML='<div style="margin-top:10px">'+pill(!!s.apify,"Apify "+(s.apify?"✓":"chưa có"))+pill(!!s.ai_active,"AI nhận diện "+(s.ai_active?`✓ (${s.ai_active==="gemini"?"Gemini miễn phí":"Claude"})`:"chưa có"))+
    pill(!!(s.sa_email&&s.sheet_id),"Google Sheets "+(s.sa_email&&s.sheet_id?"✓":"chưa đủ"))+'</div>';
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
  const b={apify:$("apify").value,ai:$("ai").value,gemini:$("gem").value,openai:$("oai").value,openai_model:$("oaim").value,ai_provider:$("aiprov").value,sheet_id:$("sheet").value,sink:$("s_sink").value};
  const f=$("sa").files[0];if(f)b.sa_json=await f.text();
  const r=await post("/api/settings",b);const j=await r.json();
  if(!r.ok){$("saved").innerHTML=`<span class="LỖI">${esc(j.error)}</span>`;return}
  $("apify").value="";$("ai").value="";$("gem").value="";$("oai").value="";$("sa").value="";showSettings(j.settings);$("sink").value=$("s_sink").value;
  if(j.settings.apify)$("mode").value="auto";$("saved").textContent="Đã lưu.";
};
$("openf").onclick=()=>post("/api/open-folder");
$("usave").onclick=async()=>{const r=await post("/api/user",{name:$("uname").value});const j=await r.json();if(!r.ok){alert(j.error);return}showSettings(j.settings)};
$("chname").onclick=()=>{$("uname").value=S.user||"";$("namebox").classList.remove("hide")};
$("expc").onclick=async()=>{const j=await (await post("/api/export-config")).json();
  const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([JSON.stringify(j,null,1)],{type:"application/json"}));
  a.download="cau_hinh_ProductScout.json";a.click();$("impmsg").textContent="Đã xuất file cau_hinh_ProductScout.json (trong thư mục Tải về).";};
$("impc").onchange=async()=>{const f=$("impc").files[0];if(!f)return;const r=await post("/api/import-config",{content:await f.text()});const j=await r.json();
  $("impc").value="";if(!r.ok){$("impmsg").innerHTML=`<span class="LỖI">${esc(j.error)}</span>`;return}
  showSettings(j.settings);$("mode").value="auto";$("impmsg").textContent="Đã nhập cấu hình. Kiểm tra tên người dùng của bạn ở góc trên.";};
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
  const key={views:x=>x.views||0,vpd:x=>x.views_per_day||0,new:x=>-(x.age_days??1e9),intent:x=>(x.intent||0)*1e9+(x.views||0)}[V.sort];
  return c.sort((a,b)=>key(b)-key(a))}
function hotCut(){const v=V.cards.map(x=>x.views_per_day||0).sort((a,b)=>b-a);return Math.max(v[Math.floor(v.length/4)]||0,5000)}
function renderV(){const list=visible(),hot=hotCut();
  $("vcount").textContent=`${list.length} / ${V.cards.length} video`;$("vempty").classList.toggle("hide",V.cards.length>0);
  $("vgrid").innerHTML=list.map(x=>{const like=x.views&&x.likes!=null?(x.likes/x.views*100).toFixed(1).replace(".",",")+"%":"—";
   return `<div class="vc ${V.sel.has(x.id)?"sel":""} ${x.product?"done":""}" data-id="${esc(x.id)}">
   <a class="vth" href="${esc(x.url)}" target="_blank" rel="noopener noreferrer" title="Mở video">
    <div class="ph">${x.platform==="douyin"?"Douyin":"TikTok"}</div>${x.cover?`<img src="${esc(x.cover)}" referrerpolicy="no-referrer" loading="lazy" onerror="this.remove()">`:""}
    ${(x.views_per_day||0)>=hot?'<span class="hot">🔥 Tăng nhanh</span>':""}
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
  if(r.keyword&&!$("vkw").value)$("vkw").value=r.keyword;
  $("vwhen").textContent=r.searched_at?`Tìm "${r.keyword}" lúc ${r.searched_at}`:"";$("vzh").textContent=r.zh?`Douyin tìm bằng: ${r.zh}`:"";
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
$("vgo").onclick=async()=>{const kw=$("vkw").value.trim();if(!kw){alert("Nhập từ khóa");return}
  if(!S.user){$("namebox").classList.remove("hide");return}
  const plats=[];if($("vtt").checked)plats.push("tiktok_vn");if($("vdy").checked)plats.push("douyin");if(!plats.length){alert("Chọn ít nhất một nền tảng");return}
  const days=+$("vdays").value,t=new Date();
  const r=await post("/api/videos/search",{keyword:kw,platforms:plats,days_back:days,limit:+$("vlim").value,comments:$("vcmt").checked?10:0,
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
// ---------------- Tab Facebook ----------------
const F={data:null,sub:"pages",qf:"",timer:null,dirty:new Set()};
document.querySelectorAll(".fbtabs b").forEach(b=>b.onclick=()=>{F.sub=b.dataset.s;document.querySelectorAll(".fbtabs b").forEach(x=>x.classList.toggle("on",x===b));
  for(const n of ["pages","queue","acc","log"])$("fb_"+n).classList.toggle("hide",n!==F.sub);renderFb()});
document.querySelector('.chips[data-g="qf"]').addEventListener("click",e=>{const b=e.target.closest("b");if(!b)return;F.qf=b.dataset.v;renderFb()});
async function fbpost(a,b){const r=await post("/api/fb/"+a,b||{});const j=await r.json().catch(()=>({}));if(!r.ok){alert(j.error||"Lỗi");throw new Error(j.error)}return j}
async function loadFb(){const r=await (await fetch("/api/fb")).json();F.data=r;renderFb();
  clearTimeout(F.timer);if(!$("v_fb").classList.contains("hide"))F.timer=setTimeout(loadFb,r.busy.length?2500:8000)}
const stc=s=>s==="Đã đăng"?"done":s==="Lỗi"?"err":s.startsWith("Đã duyệt")?"appr":s==="Chờ duyệt"?"rev":"";
function renderFb(){const d=F.data;if(!d)return;
  $("fbbusy").textContent=d.busy.length?"Đang chạy: "+d.busy.join(" · "):"";
  $("fb_nodup").checked=d.settings.no_cross_page_dupes!==false;
  const waiting=d.queue.filter(q=>q.status==="Chờ duyệt").length;$("qcount").textContent=waiting?`(${waiting})`:"";
  $("acclist").innerHTML=d.accounts.length?d.accounts.map(a=>`<div class="frow" style="margin-top:6px">${a.picture?`<img src="${esc(a.picture)}" referrerpolicy="no-referrer" style="width:32px;height:32px;border-radius:50%">`:""}
    <b>${esc(a.name)}</b><span class="muted">UID ${esc(a.id)} · token hết hạn: ${a.expires_at?new Date(a.expires_at*1000).toLocaleDateString("vi-VN"):"không rõ"} · cập nhật ${esc(a.updated||"")}</span>
    <button class="ghost sm" style="width:auto;margin:0;padding:5px 12px" onclick="fbRescan('${esc(a.id)}')">Quét lại Page</button>
    <button class="ghost sm" style="width:auto;margin:0;padding:5px 12px" onclick="fbDelAcc('${esc(a.id)}')">Xóa</button></div>`).join(""):"Chưa có tài khoản nào.";
  if(F.sub==="pages"){const focused=document.activeElement&&document.activeElement.closest(".pg");if(!focused)$("pagelist").innerHTML=d.pages.length?d.pages.map(pageCard).join(""):"Chưa có Page. Vào \"Tài khoản Facebook\" để kết nối."}
  if(F.sub==="queue"){const focused=document.activeElement&&document.activeElement.closest(".qi");if(!focused){
    const q=d.queue.filter(x=>!F.qf||x.status===F.qf);$("qlist").innerHTML=q.length?q.map(qItem).join(""):'<div class="muted">Chưa có bài nào. Ở mục "Page & thư mục", bấm "Tạo bài ngay".</div>'}}
  $("evlist").innerHTML=d.events.map(e=>`<div class="${esc(e.level.split(" ")[0])}"><b>${esc(e.time)}</b> · ${esc(e.text)}</div>`).join("")||'<div class="muted">Chưa có hoạt động.</div>';
}
function pageCard(p){const id=esc(p.id);return `<div class="pg" data-id="${id}">${p.picture?`<img src="${esc(p.picture)}" referrerpolicy="no-referrer">`:'<img>'}
 <div><h3>${esc(p.name)} ${p.can_post?'<span class="badge ok">Đăng được</span>':'<span class="badge no">Thiếu quyền đăng</span>'}${p.has_token?"":'<span class="badge no">Mất token</span>'}</h3>
  <div class="muted" style="font-size:12px">ID ${id} · nút nhắn tin: <a href="${esc(p.messenger)}" target="_blank" rel="noopener">${esc(p.messenger)}</a></div>
  <div class="row2">
   <div style="grid-column:1/-1"><label>Thư mục video nguồn (.mp4)</label><div class="two"><input id="pf_${id}" value="${esc(p.folder||"")}" placeholder="vd D:\\Video\\TuiXach">
    <button class="ghost" style="width:auto;margin:0;padding:6px 12px;font-size:13px" onclick="fbPick('${id}')">Chọn…</button></div>
    <div class="muted" style="font-size:12px;margin-top:3px">${p.folder?(p.exists?`${p.videos} video .mp4 trong thư mục`:"⚠ Không tìm thấy thư mục"):"Chưa chọn thư mục"}
     · <label class="chk" style="display:inline-flex;font-size:12px"><input type="checkbox" id="pr_${id}" ${p.recursive?"checked":""}> lấy cả thư mục con</label></div></div>
   <div><label>Giờ tự đăng mỗi ngày</label><input id="pt_${id}" value="${esc((p.times||[]).join(", "))}" placeholder="vd 09:00, 20:30 (trống = không tự đăng)"></div>
   <div><label>Số video mỗi lần</label><select id="pn_${id}">${[1,2,3,4,5].map(n=>`<option ${+p.per_run===n?"selected":""}>${n}</option>`).join("")}</select></div>
   <div><label>Khi tự đăng</label><select id="pa_${id}"><option value="0" ${p.auto_publish?"":"selected"}>Viết nội dung, chờ tôi duyệt</option><option value="1" ${p.auto_publish?"selected":""}>Đăng luôn không cần duyệt</option></select></div>
   <div><label>Giọng văn / yêu cầu cho AI</label><input id="ps_${id}" value="${esc(p.style||"")}" placeholder="vd: trẻ trung, nhấn mạnh giá rẻ, xưng 'shop'"></div>
   <div><label>Dòng thêm cuối bài</label><input id="pe_${id}" value="${esc(p.extra_text||"")}" placeholder="vd: 🚚 Freeship đơn từ 2 món"></div>
   <div><label>Hashtag cố định</label><input id="ph_${id}" value="${esc(p.hashtags||"")}" placeholder="#tuixachnu #shopABC"></div>
  </div>
  <label class="chk" style="margin-top:10px;font-size:13px"><input type="checkbox" id="pk_${id}" ${p.rights_ok?"checked":""}> Tôi xác nhận có quyền đăng các video trong thư mục này (video tự quay, hoặc được chủ sở hữu cho phép)</label>
  <div class="acts"><button onclick="fbSave('${id}')">Lưu</button>
   <button class="ghost" onclick="fbPrep('${id}')">Tạo bài ngay</button><input id="pc_${id}" type="number" min="1" max="10" value="1" class="sm" style="width:60px"><span class="muted" style="font-size:12px">video · AI ${F.data.gemini?"Gemini xem video và viết nội dung":"chưa có khóa Gemini → nội dung mẫu"}</span></div>
 </div></div>`}
function qItem(q){const id=esc(q.id),locked=q.status==="Đã đăng"||q.status==="Đang đăng"||q.status==="Đang viết nội dung";
 return `<div class="qi" data-id="${id}"><div><input id="qt_${id}" value="${esc(q.title)}" placeholder="Tiêu đề video" ${locked?"disabled":""}>
  <textarea id="qc_${id}" style="margin-top:6px" ${locked?"disabled":""}>${esc(q.caption)}</textarea></div>
  <div class="side"><span class="st2 ${stc(q.status)}">${esc(q.status)}</span><div style="margin-top:6px"><b>${esc(q.page_name)}</b></div>
   <div class="muted" title="${esc(q.path)}">🎬 ${esc(q.file)}</div><div class="muted">Tạo ${esc(q.created)}${q.created_by?" · "+esc(q.created_by):""}</div>
   ${q.url?`<div><a href="${esc(q.url)}" target="_blank" rel="noopener">Xem bài đã đăng ↗</a></div>`:""}
   ${q.error?`<div class="${q.status==="Lỗi"?"LỖI":"muted"}" style="font-size:12px;margin-top:4px">${esc(q.error)}</div>`:""}
   ${locked?"":`<button onclick="fbItem('${id}',{approve:1})">${q.status.startsWith("Đã duyệt")?"Lưu sửa":"Duyệt"}</button>
   <button class="ghost" onclick="fbPub('${id}')">Đăng ngay</button><button class="ghost" onclick="fbRew('${id}')">AI viết lại</button>
   <button class="ghost" onclick="fbDel('${id}')">Xóa khỏi hàng chờ</button>`}</div></div>`}
const pv=(id,k)=>$(k+"_"+id);
window.fbSave=async id=>{await fbpost("page",{page_id:id,folder:pv(id,"pf").value.trim(),recursive:pv(id,"pr").checked,times:pv(id,"pt").value,
  per_run:+pv(id,"pn").value,auto_publish:pv(id,"pa").value==="1",style:pv(id,"ps").value,extra_text:pv(id,"pe").value,hashtags:pv(id,"ph").value,
  rights_ok:pv(id,"pk").checked});document.activeElement.blur();loadFb()};
window.fbPick=async id=>{const j=await fbpost("pick-folder",{initial:pv(id,"pf").value});if(j.folder)pv(id,"pf").value=j.folder;else alert("Chưa chọn thư mục – có thể dán đường dẫn vào ô.")};
window.fbPrep=async id=>{await fbSave(id);await fbpost("prepare",{page_id:id,count:+pv(id,"pc").value||1});loadFb()};
window.fbItem=async(id,extra)=>{await fbpost("item",{id,title:$("qt_"+id).value,caption:$("qc_"+id).value,...extra});document.activeElement.blur();loadFb()};
window.fbPub=async id=>{if(!confirm("Đăng video này lên Page ngay?"))return;await fbpost("item",{id,title:$("qt_"+id).value,caption:$("qc_"+id).value});await fbpost("publish",{id});loadFb()};
window.fbRew=async id=>{await fbpost("item/rewrite",{id});loadFb()};
window.fbDel=async id=>{if(!confirm("Xóa bài này khỏi hàng chờ? (video trong thư mục vẫn giữ nguyên)"))return;await fbpost("item/delete",{id});loadFb()};
window.fbRescan=async id=>{const j=await fbpost("rescan",{account_id:id});alert(`Đã quét: ${j.pages} Page (${j.new_pages} Page mới)`);loadFb()};
window.fbDelAcc=async id=>{if(!confirm("Xóa tài khoản này khỏi app? (cài đặt thư mục của các Page được giữ lại)"))return;await fbpost("account/delete",{account_id:id});loadFb()};
$("fb_pubAll").onclick=async()=>{const n=F.data.queue.filter(q=>q.status.startsWith("Đã duyệt")).length;if(!n){alert("Chưa có bài nào đã duyệt");return}
  if(!confirm(`Đăng ${n} bài đã duyệt lên Page? (mỗi bài cách nhau khoảng 20 giây)`))return;await fbpost("publish",{});loadFb()};
$("fb_nodup").onchange=()=>fbpost("settings",{no_cross_page_dupes:$("fb_nodup").checked});
$("fb_conn").onclick=async()=>{$("fb_connmsg").textContent="Đang kết nối…";
  try{const j=await fbpost("connect",{app_id:$("fb_app").value,app_secret:$("fb_sec").value,token:$("fb_tok").value});
   $("fb_sec").value="";$("fb_tok").value="";
   $("fb_connmsg").innerHTML=`✓ Đã kết nối <b>${esc(j.account)}</b>: ${j.pages} Page (${j.new_pages} mới)`+(j.cannot_post.length?`<br><span class="LỖI">Không có quyền đăng: ${j.cannot_post.map(esc).join(", ")}</span>`:"");loadFb()}
  catch(e){$("fb_connmsg").innerHTML=`<span class="LỖI">${esc(e.message)}</span>`}};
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
  $("agnote").innerHTML=d.openai?`2 agent dùng <b>ChatGPT</b> để tự suy nghĩ và điều khiển ProductScout. Bật <b>tự động hoàn toàn</b> để agent tự chạy theo lịch khi app đang mở; mỗi chu kỳ ghi báo cáo vào tab <b>AGENT</b> trên Google Sheets.`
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
</script></body></html>"""
