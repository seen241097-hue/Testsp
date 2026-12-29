"""MKT-TALLC dạng ứng dụng máy tính, CHỈ dùng Google Chrome.

* Giao diện mở trong cửa sổ ứng dụng của Chrome (chế độ --app: không thanh địa chỉ, không tab, trông như app riêng),
  dùng hồ sơ Chrome riêng của MKT-TALLC nên không lẫn với Chrome bạn đang dùng.
* Đăng nhập/đăng Reels Facebook cũng chạy bằng Google Chrome (xem facebook/browser.py).
* Biểu tượng ở khay hệ thống (góc phải thanh tác vụ): đóng cửa sổ thì app vẫn chạy nền để lịch đăng và agent
  tiếp tục làm việc; bấm biểu tượng để mở lại, chuột phải → Thoát để tắt hẳn.
* Khởi động cùng Windows (tùy chọn): chạy ẩn ở khay khi bật máy.
* Chỉ chạy 1 bản: mở app lần nữa thì cửa sổ cũ hiện lên.
* Máy chưa cài Google Chrome → báo cách cài (google.com/chrome).
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
import shutil
import subprocess
from pathlib import Path

from . import edition
from .paths import data_dir

APP_NAME = edition.app_id()
OLD_NAMES = ("ProductScout",) if APP_NAME == "MKT-TALLC" else ()   # tên cũ – dọn khỏi mục khởi động cùng Windows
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
            for name in (APP_NAME, *OLD_NAMES):
                try:
                    winreg.QueryValueEx(k, name)
                    return True
                except OSError:
                    continue
            return False
    except OSError:
        return False


def set_autostart(on: bool):
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:   # tạo khóa nếu máy chưa có
        for name in OLD_NAMES:
            try:
                winreg.DeleteValue(k, name)
            except OSError:
                pass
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
            f = open(data_dir() / ("app_kd.log" if edition.KD else "app.log"), "a", encoding="utf-8", buffering=1)  # noqa: SIM115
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


# ------------------------------------------------------------------ Google Chrome
CHROME_URL = "https://www.google.com/chrome/"


def find_chrome() -> str:
    """Đường dẫn chrome.exe (hoặc google-chrome trên máy khác), '' nếu chưa cài."""
    env = os.environ.get("SCOUT_CHROME", "")
    if env and Path(env).exists():
        return env
    if os.name == "nt":
        try:
            import winreg
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe") as k:
                        v = winreg.QueryValue(k, None)
                        if v and Path(v).exists():
                            return v
                except OSError:
                    continue
        except ImportError:
            pass
        for base in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA")):
            if base:
                c = Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"
                if c.exists():
                    return str(c)
        return ""
    for name in ("google-chrome", "google-chrome-stable", "chrome"):
        c = shutil.which(name)
        if c:
            return c
    mac = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    return mac if Path(mac).exists() else ""


def chrome_args(chrome: str, url: str, app: bool = True) -> list[str]:
    prof = data_dir() / ("chrome_app_kd" if edition.KD else "chrome_app")      # 2 app mở cùng lúc: chung hồ sơ Chrome thì đóng cửa sổ này tắt luôn app kia
    prof.mkdir(parents=True, exist_ok=True)
    args = [chrome, f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check", "--window-size=1440,900"]
    args += [f"--app={url}"] if app else [url]
    if os.environ.get("SCOUT_CHROME_EXTRA"):
        args += os.environ["SCOUT_CHROME_EXTRA"].split()
    return args


def open_in_chrome(url: str, app: bool = True):
    """Mở URL bằng Google Chrome; trả về tiến trình hoặc None nếu máy chưa có Chrome."""
    chrome = find_chrome()
    if not chrome:
        return None
    flags = 0x08000000 if os.name == "nt" else 0          # CREATE_NO_WINDOW
    return subprocess.Popen(chrome_args(chrome, url, app), creationflags=flags,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ------------------------------------------------------------------ cửa sổ + khay hệ thống
STATE: dict = {"window": None, "tray": None, "quitting": False, "url": "", "proc": None}


def _icon_image():
    from PIL import Image, ImageDraw
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    try:
        return Image.open(base / "assets" / ("icon_kd.ico" if edition.KD else "icon.ico"))
    except Exception:  # noqa: BLE001
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((4, 4, 60, 60), fill=(62, 207, 142, 255))
        d.ellipse((20, 20, 44, 44), fill=(22, 24, 27, 255))
        return img


def show_window():
    """Mở (lại) cửa sổ MKT-TALLC trong Chrome."""
    proc = STATE.get("proc")
    p = open_in_chrome(STATE["url"])
    if p is None:
        no_chrome()
        return
    if proc is None or proc.poll() is not None:      # cửa sổ cũ đã đóng → theo dõi cửa sổ mới
        STATE["proc"] = p
        STATE["window"] = True
        threading.Thread(target=_watch, args=(p,), daemon=True).start()


def no_chrome():
    message(f"{APP_NAME} chỉ chạy trên Google Chrome nhưng máy này chưa cài Chrome.\n\n"
            f"Tải và cài tại {CHROME_URL} rồi mở lại {APP_NAME}.")
    try:
        os.startfile(CHROME_URL) if os.name == "nt" else None  # noqa: S606
    except OSError:
        pass


def quit_for_update():
    """Đóng cửa sổ Chrome của app rồi thoát, nhường chỗ cho bản mới."""
    STATE["quitting"] = True
    proc = STATE.get("proc")
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            pass
    quit_app()


def _replace_older(url: str) -> bool:
    """Bản đang chạy cũ hơn bản này → bảo nó đóng để bản này chạy thay. False = giữ bản đang chạy."""
    import urllib.error
    import urllib.request

    from . import __version__, updates
    try:
        with urllib.request.urlopen(url + "/api/ping", timeout=3) as r:
            old = str(json.loads(r.read().decode()).get("version") or "")
        if updates.is_dev() or not updates.parse(old) or updates.parse(old) >= updates.parse(__version__):
            return False
        req = urllib.request.Request(url + "/api/update/quit", data=b"{}", method="POST",
                                     headers={"X-Scout": "1", "Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5).read()
    except urllib.error.HTTPError as e:
        message("App cũ đang đăng dở một bài. Đợi bài đó đăng xong rồi mở lại file này." if e.code == 409 else
                f"Bản {APP_NAME} cũ đang chạy. Bấm chuột phải vào biểu tượng {APP_NAME} ở góc phải dưới màn hình, chọn "
                "\"Thoát hẳn\", rồi mở lại file này.")
        return False
    except (OSError, ValueError):
        return False
    from . import web
    for _ in range(40):
        time.sleep(0.5)
        if not web.find_running(int(url.rsplit(":", 1)[1])):
            return True
    return False


def quit_app():
    STATE["quitting"] = True
    tray = STATE.get("tray")
    if tray:
        try:
            tray.stop()
        except Exception:  # noqa: BLE001
            pass
    os._exit(0)


def _watch(proc):
    """Cửa sổ Chrome của app đóng → chạy nền ở khay (nếu bật) hoặc thoát."""
    proc.wait()
    if STATE["quitting"] or STATE.get("proc") is not proc:
        return
    STATE["window"] = None
    if load_settings().get("tray_on_close") and STATE.get("tray"):
        if not STATE.get("hint_shown"):
            STATE["hint_shown"] = True
            try:
                STATE["tray"].notify(f"{APP_NAME} vẫn chạy nền để {'AI trả lời khách' if edition.KD else 'đăng bài theo lịch'}. Bấm biểu tượng ở khay để mở lại.",
                                     APP_NAME)
            except Exception:  # noqa: BLE001
                pass
        return
    quit_app()


def _make_tray():
    try:
        import pystray
    except Exception:  # noqa: BLE001
        return None
    menu = pystray.Menu(pystray.MenuItem(f"Mở {APP_NAME}", lambda *_: show_window(), default=True),
                        pystray.MenuItem("Thoát hẳn", lambda *_: quit_app()))
    tray = pystray.Icon(APP_NAME, _icon_image(), f"{APP_NAME} – đang chạy", menu)
    STATE["tray"] = tray
    return tray


def run(hidden: bool = False, port: int = 8765) -> int:
    from . import web
    _log_to_file()
    running = web.find_running(port)
    if running and _replace_older(running):
        running = ""
    if running:                                  # đã có 1 bản đang chạy → bảo nó mở cửa sổ rồi thoát
        try:
            import urllib.request
            req = urllib.request.Request(running + "/api/show", data=b"{}", method="POST",
                                         headers={"X-Scout": "1", "Content-Type": "application/json"})
            ok = json.loads(urllib.request.urlopen(req, timeout=3).read().decode()).get("ok")
            if not ok and not hidden:
                open_in_chrome(running) or no_chrome()
        except Exception:  # noqa: BLE001
            open_in_chrome(running) or no_chrome()
        return 0

    if not find_chrome():
        no_chrome()
        return 1
    web.start_services()
    srv, url = web.make_server(port)
    STATE["url"] = url
    threading.Thread(target=srv.serve_forever, daemon=True, name="http").start()
    web.SHOW_HOOK["fn"] = show_window
    print(f"{APP_NAME} chạy tại {url} · dữ liệu: {data_dir()} · Chrome: {find_chrome()}")

    smoke = float(os.environ.get("SCOUT_SMOKE_SECONDS") or 0)
    if smoke:                                    # kiểm thử tự động: mở cửa sổ Chrome, xem trang có tải không
        show_window()
        time.sleep(smoke)
        ua = web.SEEN.get("ua", "")
        (data_dir() / "smoke_ok.txt").write_text(("chrome:" if "Chrome" in ua else "fail:") + ua, encoding="utf-8")
        try:
            STATE["proc"].kill()
        except Exception:  # noqa: BLE001
            pass
        os._exit(0)

    if not hidden:
        show_window()
    tray = _make_tray()
    if tray is None:                             # không có khay → app sống theo cửa sổ Chrome
        while STATE.get("proc") and STATE["proc"].poll() is None:
            time.sleep(1)
        return 0
    tray.run()                                   # vòng lặp khay ở luồng chính; Thoát hẳn → quit_app()
    return 0
