"""Giao diện ứng dụng (chỉ dùng thư viện chuẩn) – chạy cục bộ tại http://127.0.0.1:8765"""
from __future__ import annotations

import json
import os
import subprocess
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
from .pipeline import safe_run

COND_KEYS = ["width_min_cm", "width_max_cm", "price_unit", "price_min", "price_max", "compartments_min", "compartments_max",
             "materials"]


def COND_FILE() -> Path:  # noqa: N802
    return data_dir() / "dieu_kien.json"


def _saved_conditions(cfg: dict) -> dict:
    try:
        return json.loads(COND_FILE().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return dict(cfg.get("conditions") or {})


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
        "gemini": _mask(os.environ.get("GEMINI_API_KEY")),
        "ai_provider": os.environ.get("SCOUT_AI_PROVIDER", "auto"), "ai_active": ai.provider(load_config(CFG_PATH)) or "",
        "sheet_id": os.environ.get("GOOGLE_SHEET_ID", ""), "sa_email": email,
        "sink": os.environ.get("SCOUT_SINK", ""), "data_dir": str(data_dir()), "history_count": n_hist,
        "version": __version__, "user": os.environ.get("SCOUT_USER", ""),
    }


def _job(params: dict):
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
    res = safe_run(cfg, progress=progress)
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

    def _save_settings(self, body):
        values = {
            "APIFY_TOKEN": body.get("apify"), "ANTHROPIC_API_KEY": body.get("ai"),
            "GEMINI_API_KEY": body.get("gemini"), "SCOUT_AI_PROVIDER": body.get("ai_provider"),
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


SHARED_KEYS = ["APIFY_TOKEN", "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "SCOUT_AI_PROVIDER", "GOOGLE_SHEET_ID", "SCOUT_SINK"]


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
.cond{border:1px solid var(--line);border-radius:8px;padding:4px 12px 12px;margin:14px 0 4px}.cond legend{font-weight:600;font-size:13px;padding:0 4px}
.two{display:flex;gap:6px;align-items:center}.two input{flex:1;min-width:0}.steps{margin:6px 0 0;padding-left:18px;font-size:13px;color:var(--mute)}
</style></head><body>
<header><div><h1>Product Scout</h1><p>TikTok VN / Douyin → 1688 → Shopee → Google Sheets</p></div>
<div class="tabs"><span class="muted" id="who" style="margin-right:8px"></span><button id="t_run" class="on">Tìm sản phẩm</button><button id="t_set">Cài đặt</button></div></header>
<div id="namebox" class="hide" style="position:fixed;inset:0;background:rgba(16,24,40,.45);display:flex;align-items:center;justify-content:center;z-index:9">
 <div class="card" style="width:380px"><h2>Bạn là ai?</h2><p class="muted">Tên này được ghi vào Google Sheets để phân biệt ai đã tìm sản phẩm nào.</p>
 <input id="uname" placeholder="Ví dụ: Lan" maxlength="40"><button id="usave">Lưu tên</button></div></div>
<main>
<div id="v_run" class="grid">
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
  <div class="muted" id="ecohint" style="margin:-2px 0 0 24px">15 video/từ khóa · 10 bình luận/video · tìm nguồn cho 5 sản phẩm tốt nhất</div>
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
<div id="v_set" class="hide"><div class="grid">
<section class="card">
  <h2>Khóa truy cập</h2>
  <label>Apify API token <span class="muted" id="s_apify"></span></label><input id="apify" type="password" placeholder="apify_api_…" autocomplete="off">
  <label>Google Gemini API key – AI nhận diện sản phẩm, <b>miễn phí</b> <span class="muted" id="s_gem"></span></label><input id="gem" type="password" placeholder="AIza…" autocomplete="off">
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
function tab(r){$("v_run").classList.toggle("hide",!r);$("v_set").classList.toggle("hide",r);$("t_run").classList.toggle("on",r);$("t_set").classList.toggle("on",!r)}
$("t_run").onclick=()=>tab(true);$("t_set").onclick=()=>tab(false);
function showSettings(s){S=s;
  $("s_apify").textContent=s.apify?`(đã lưu ${s.apify})`:"(chưa có)";$("s_ai").textContent=s.ai?`(đã lưu ${s.ai})`:"(chưa có)";
  $("s_gem").textContent=s.gemini?`(đã lưu ${s.gemini})`:"(chưa có)";$("aiprov").value=s.ai_provider||"auto";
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
  const b={apify:$("apify").value,ai:$("ai").value,gemini:$("gem").value,ai_provider:$("aiprov").value,sheet_id:$("sheet").value,sink:$("s_sink").value};
  const f=$("sa").files[0];if(f)b.sa_json=await f.text();
  const r=await post("/api/settings",b);const j=await r.json();
  if(!r.ok){$("saved").innerHTML=`<span class="LỖI">${esc(j.error)}</span>`;return}
  $("apify").value="";$("ai").value="";$("gem").value="";$("sa").value="";showSettings(j.settings);$("sink").value=$("s_sink").value;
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
  const body={keywords:kws,categories:[],days_back:days,date_from:$("dfrom").value,date_to:$("dto").value,mode:$("mode").value,sink:$("sink").value,platforms:plats,hide_seen:$("hide").checked,economy:$("eco").checked,max_products:$("maxp").value,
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
</script></body></html>"""
