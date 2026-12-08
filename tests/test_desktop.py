"""Bản ứng dụng: cài đặt khay/khởi động cùng Windows, nhận ra bản đang chạy, lệnh hiện cửa sổ."""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout import desktop, web  # noqa: E402


class TestDesktop(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["PRODUCT_SCOUT_DATA"] = str(self.tmp)

    def tearDown(self):
        os.environ.pop("PRODUCT_SCOUT_DATA", None)
        web.SHOW_HOOK["fn"] = None

    def test_settings_roundtrip(self):
        self.assertEqual(desktop.load_settings(), {"tray_on_close": True, "autostart": False})
        s = desktop.save_settings({"tray_on_close": False, "junk": 1})
        self.assertFalse(s["tray_on_close"])
        self.assertFalse(desktop.load_settings()["tray_on_close"])
        self.assertIn("--tray", desktop._exe_command())

    def test_chrome_only(self):
        from scout.facebook.browser import BrowserWorker
        os.environ.pop("SCOUT_BROWSER_CHANNEL", None)
        self.assertEqual(BrowserWorker().channel, "chrome")          # đăng Facebook chỉ bằng Google Chrome
        fake = self.tmp / "chrome.exe"
        fake.write_text("x")
        os.environ["SCOUT_CHROME"] = str(fake)
        try:
            self.assertEqual(desktop.find_chrome(), str(fake))
            args = desktop.chrome_args(str(fake), "http://127.0.0.1:8765")
            self.assertIn("--app=http://127.0.0.1:8765", args)
            self.assertTrue(any(a.startswith("--user-data-dir=") and "chrome_app" in a for a in args))
        finally:
            os.environ.pop("SCOUT_CHROME", None)

    @unittest.skipUnless(os.name == "nt", "chỉ Windows có registry")
    def test_autostart_registry(self):
        try:
            desktop.save_settings({"autostart": True})
            self.assertTrue(desktop.autostart_enabled())
        finally:
            desktop.save_settings({"autostart": False})
        self.assertFalse(desktop.autostart_enabled())

    def test_single_instance_ping_and_show(self):
        srv, url = web.make_server(8930)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            self.assertEqual(web.find_running(8930, timeout=2), url)
            shown = []
            web.SHOW_HOOK["fn"] = lambda: shown.append(1)
            req = urllib.request.Request(url + "/api/show", data=b"{}", method="POST", headers={"X-Scout": "1"})
            self.assertTrue(json.loads(urllib.request.urlopen(req, timeout=5).read())["ok"])
            self.assertEqual(shown, [1])
            d = json.loads(urllib.request.urlopen(url + "/api/desktop", timeout=5).read())
            self.assertIn("tray_on_close", d)
            req = urllib.request.Request(url + "/api/show", data=b"{}", method="POST")      # thiếu header → từ chối
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(req, timeout=5)
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
