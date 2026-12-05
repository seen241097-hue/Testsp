"""ProductScout dạng ứng dụng máy tính (giống ReelHub): cửa sổ riêng, không cần mở trình duyệt.

* Cửa sổ dùng WebView2 (Microsoft Edge) có sẵn trên Windows 10/11, qua thư viện pywebview.
* Biểu tượng ở khay hệ thống (góc phải thanh tác vụ): đóng cửa sổ thì app vẫn chạy nền để lịch đăng và agent
  tiếp tục làm việc; bấm biểu tượng để mở lại, chuột phải → Thoát để tắt hẳn.
* Khởi động cùng Windows (tùy chọn): chạy ẩn ở khay khi bật máy.
* Chỉ chạy 1 bản: mở app lần nữa thì cửa sổ cũ hiện lên.
* Máy thiếu WebView2 → tự quay về mở giao diện trong trình duyệt như trước.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path

from .paths import data_dir

APP_NAME = "ProductScout"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
DEFAULTS = {"tray_on_close": True, "autostart": False}


# ------------------------------------------------------------------ cài đặt ứng dụng
def _settings_path() -> Path:
    return data_dir() / "desktop.json"


def load_settings() -> dict:
    try:
        return {**DEFAULTS, **json.loads(_settings_path().read_text(encoding="utf-8"))}
    except (OSError, json.JSONDecodeError):
        return dict(DEFAULTS)


def public_settings() -> dict:
    s = load_settings()
    s["autostart"] = autostart_enabled() if os.name == "nt" else s["autostart"]
    s["desktop"] = bool(STATE.get("window"))
    s["windows"] = os.name == "nt"
    return s


def save_settings(body: dict) -> dict:
    s = load_settings()
    for k in DEFAULTS:
        if k in body:
            s[k] = bool(body[k])
    if "autostart" in body and os.name == "nt":
        set_autostart(bool(body["autostart"]))
    _settings_path().write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
    return public_settings()


def _exe_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --tray'
    return f'"{sys.executable}" "{Path(sys.argv[0]).resolve()}" --tray'


def autostart_enabled() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except OSError:
        return False


def set_autostart(on: bool):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, _exe_command())
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except OSError:
                pass


# ------------------------------------------------------------------ nhật ký (bản cửa sổ không có màn hình đen)
def _log_to_file():
    if sys.stdout is None or sys.stderr is None or getattr(sys, "frozen", False):
        try:
            f = open(data_dir() / "app.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
            sys.stdout = sys.stderr = f
            print(f"\n==== {time.strftime('%Y-%m-%d %H:%M:%S')} khởi động ====")
        except OSError:
            pass


def message(text: str, title: str = APP_NAME):
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, title, 0x40)
            return
        except Exception:  # noqa: BLE001
            pass
    print(text)


# ------------------------------------------------------------------ cửa sổ + khay hệ thống
STATE: dict = {"window": None, "tray": None, "quitting": False}


def _icon_image():
    from PIL import Image, ImageDraw
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    ico = base / "assets" / "icon.ico"
    try:
        return Image.open(ico)
    except Exception:  # noqa: BLE001
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((4, 4, 60, 60), fill=(62, 207, 142, 255))
        d.ellipse((20, 20, 44, 44), fill=(22, 24, 27, 255))
        return img


def show_window():
    w = STATE.get("window")
    if not w:
        return
    try:
        w.show()
        w.restore()
        w.on_top = True
        w.on_top = False
    except Exception:  # noqa: BLE001
        pass


def quit_app():
    STATE["quitting"] = True
    tray = STATE.get("tray")
    if tray:
        try:
            tray.stop()
        except Exception:  # noqa: BLE001
            pass
    w = STATE.get("window")
    if w:
        try:
            w.destroy()
        except Exception:  # noqa: BLE001
            pass
    os._exit(0)


def _start_tray() -> bool:
    try:
        import pystray
    except Exception:  # noqa: BLE001
        return False
    menu = pystray.Menu(pystray.MenuItem("Mở ProductScout", lambda *_: show_window(), default=True),
                        pystray.MenuItem("Thoát hẳn", lambda *_: quit_app()))
    tray = pystray.Icon(APP_NAME, _icon_image(), "ProductScout – đang chạy", menu)
    STATE["tray"] = tray
    tray.run_detached()
    return True


def _on_closing():
    """Bấm X: nếu bật 'chạy nền ở khay' thì chỉ ẩn cửa sổ."""
    if STATE["quitting"]:
        return True
    if load_settings().get("tray_on_close") and STATE.get("tray"):
        threading.Thread(target=lambda: STATE["window"].hide(), daemon=True).start()
        if not STATE.get("hint_shown"):
            STATE["hint_shown"] = True
            try:
                STATE["tray"].notify("ProductScout vẫn chạy nền để đăng bài theo lịch. Bấm biểu tượng ở khay để mở lại.",
                                     "ProductScout")
            except Exception:  # noqa: BLE001
                pass
        return False
    quit_app()
    return True


def run(hidden: bool = False, port: int = 8765) -> int:
    from . import web
    _log_to_file()
    running = web.find_running(port)
    if running:                                  # đã có 1 bản đang chạy → bảo nó hiện cửa sổ rồi thoát
        try:
            import urllib.request
            req = urllib.request.Request(running + "/api/show", data=b"{}", method="POST",
                                         headers={"X-Scout": "1", "Content-Type": "application/json"})
            ok = json.loads(urllib.request.urlopen(req, timeout=3).read().decode()).get("ok")
            if not ok and not hidden:
                webbrowser.open(running)
        except Exception:  # noqa: BLE001
            webbrowser.open(running)
        return 0

    web.start_services()
    srv, url = web.make_server(port)
    threading.Thread(target=srv.serve_forever, daemon=True, name="http").start()
    print(f"ProductScout chạy tại {url} · dữ liệu: {data_dir()}")

    try:
        import webview
    except Exception as e:  # noqa: BLE001
        print("Không có pywebview → mở trong trình duyệt:", e)
        return _browser_fallback(url, hidden)

    smoke = float(os.environ.get("SCOUT_SMOKE_SECONDS") or 0)
    try:
        storage = data_dir() / "webview"
        storage.mkdir(exist_ok=True)
        try:
            webview.settings["ALLOW_DOWNLOADS"] = True
            webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        except Exception:  # noqa: BLE001
            pass
        has_tray = _start_tray() if not smoke else False
        w = webview.create_window("ProductScout", url, width=1440, height=900, min_size=(1000, 640),
                                  hidden=hidden and has_tray, background_color="#16181B", text_select=True)
        STATE["window"] = w
        web.SHOW_HOOK["fn"] = show_window
        w.events.closing += _on_closing

        def after_start():
            if smoke:
                time.sleep(smoke)
                try:
                    title = w.evaluate_js("document.getElementById('ptitle') && document.getElementById('ptitle').textContent")
                except Exception as e:  # noqa: BLE001
                    title = f"lỗi: {e}"
                (data_dir() / "smoke_ok.txt").write_text(f"webview:{title}", encoding="utf-8")
                quit_app()
        webview.start(after_start, private_mode=False, storage_path=str(storage), gui="edgechromium" if os.name == "nt" else None)
    except Exception:  # noqa: BLE001
        print("Không mở được cửa sổ (WebView2):\n" + traceback.format_exc())
        if smoke:
            (data_dir() / "smoke_ok.txt").write_text("browser-fallback", encoding="utf-8")
            return 1
        return _browser_fallback(url, hidden)
    return 0


def _browser_fallback(url: str, hidden: bool) -> int:
    if not hidden:
        webbrowser.open(url)
    has_tray = _start_tray()
    if not has_tray and not hidden:
        message("ProductScout đang mở trong trình duyệt. Máy thiếu Microsoft Edge WebView2 nên chưa mở được cửa sổ riêng – "
                "cài 'WebView2 Runtime' từ trang Microsoft để dùng dạng ứng dụng.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        return 0
