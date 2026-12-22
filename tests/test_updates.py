"""Bắt buộc cập nhật: so số bản, khoá API, mất mạng, dữ liệu sai, đóng app cũ."""
import io
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from scout import desktop, edition, updates, web

REAL_OPEN = urllib.request.urlopen
URL = "https://github.com/seen241097-hue/mkt-tallc/releases/latest/download/MKT-TALLC-Khach.exe"


class UpdateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.man, self.asked = {"latest": "1.3.120", "min": "1.3.118", "notes": ["Mới"], "url": URL}, []
        for p in (mock.patch.dict(os.environ, PRODUCT_SCOUT_DATA=self.tmp), mock.patch.object(updates, "_mem", {"d": None}),
                  mock.patch("urllib.request.urlopen", self.opener)):
            p.start()
            self.addCleanup(p.stop)

    def opener(self, req, *a, **k):
        u = req if isinstance(req, str) else req.full_url
        if u.startswith("http://127.0.0.1"):
            return REAL_OPEN(req, *a, **k)
        self.asked.append(u)
        if self.man is None:
            raise urllib.error.URLError("mất mạng")
        return io.BytesIO(json.dumps(self.man).encode())

    def ver(self, v):
        p = mock.patch.object(updates, "__version__", v)
        p.start()
        self.addCleanup(p.stop)

    def test_required_available_and_current(self):
        for v, avail, req in (("1.3.99", True, True), ("1.3.117", True, True), ("1.3.118", True, False), ("1.3.120", False, False),
                              ("1.3.121", False, False), ("1.3.0", False, False)):
            with mock.patch.object(updates, "__version__", v):
                st = updates.check()
                self.assertEqual((st["available"], st["required"]), (avail, req), v)

    def test_offline(self):
        self.ver("1.3.100")
        man, self.man = self.man, None
        self.assertFalse(updates.check()["required"])            # chưa từng đọc được → vẫn dùng bình thường
        self.assertEqual(len(self.asked), 2)                      # thử cả 2 địa chỉ
        self.man = man
        self.assertTrue(updates.check()["required"])
        self.man, updates._mem["d"] = None, None
        self.assertTrue(updates.check()["required"])              # rút mạng, mở lại app cũng không bỏ qua được

    def test_bad_manifest(self):
        self.ver("1.3.100")
        for bad in ([], {"latest": "abc"}, {"min": "9.9.9"}, {"latest": "1.3.90", "min": "1.3.999"}):
            self.man = bad
            self.assertFalse(updates.check()["required"], bad)
        for u in ("javascript:alert(1)", "https://evil.example/x.exe", "https://github.com/khac/x.exe", "http://github.com/seen241097-hue/x"):
            self.man = {"latest": "1.3.120", "min": "1.3.120", "url": u}
            self.assertEqual(updates.check()["url"], updates.SITE + "/")

    def test_editions_read_own_file(self):
        self.assertEqual(updates.manifest_name(), "noi-bo.json")
        with mock.patch.object(edition, "CUSTOMER", True):
            self.assertEqual(updates.manifest_name(), "khach.json")

    def test_api_locked_but_scheduler_runs_and_quit(self):
        self.ver("1.3.100")
        srv, _ = web.make_server(port=0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def call(path, body=None):
            req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}{path}", data=None if body is None else json.dumps(body).encode(),
                                         headers={"X-Scout": "1"})
            try:
                with REAL_OPEN(req, timeout=10) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())
        self.assertEqual(call("/api/config")[0], 200)
        self.assertTrue(call("/api/update/check", {})[1]["required"])
        for p, b in (("/api/config", None), ("/api/fb", None), ("/api/auth/state", None), ("/api/settings", {})):
            self.assertEqual(call(p, b)[0], 426, p)
        self.assertEqual(call("/api/update")[1]["url"], URL)
        self.assertEqual(call("/api/ping")[0], 200)
        fake, done = mock.Mock(), threading.Event()
        with mock.patch("scout.facebook.service.poster", return_value=fake), mock.patch.object(desktop, "quit_for_update", done.set):
            fake.active = {"x"}
            self.assertEqual(call("/api/update/quit", {})[0], 409)  # đang đăng dở → không đóng
            self.assertFalse(done.wait(0.8))
            fake.active = set()
            self.assertEqual(call("/api/update/quit", {})[0], 200)
            self.assertTrue(done.wait(5))

    def test_new_build_replaces_only_older_running_one(self):
        calls = []

        def op(req, timeout=0):
            u = req if isinstance(req, str) else req.full_url
            calls.append(u)
            if u.endswith("/api/ping"):
                return io.BytesIO(json.dumps({"app": "MKT-TALLC", "version": self.old}).encode())
            if self.code:
                raise urllib.error.HTTPError(u, self.code, "x", {}, io.BytesIO(b"{}"))
            return io.BytesIO(b"{}")
        import scout
        self.code = 0
        with mock.patch("urllib.request.urlopen", op), mock.patch.object(scout, "__version__", "1.3.120"), mock.patch.object(updates, "__version__", "1.3.120"), \
                mock.patch.object(web, "find_running", return_value=""), mock.patch.object(desktop, "message") as msg:
            self.old = "1.3.118"
            self.assertTrue(desktop._replace_older("http://127.0.0.1:8765"))
            for self.old in ("1.3.120", "1.3.121", ""):
                self.assertFalse(desktop._replace_older("http://127.0.0.1:8765"))
            self.old, self.code = "1.3.0", 404                    # bản ≤ 1.3.116 chưa biết tự đóng → chỉ cách thoát
            self.assertFalse(desktop._replace_older("http://127.0.0.1:8765"))
            self.assertIn("Thoát hẳn", msg.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
