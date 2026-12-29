"""KD-TALLC: app riêng cho chat, chạy cùng máy với MKT-TALLC mà chỉ 1 app trả lời khách."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scout import applock, edition, web  # noqa: E402

RUN = """
import sys
sys.path.insert(0, {root!r})
from scout import edition
edition.KD = {kd}
from scout import pancake_trial as pt, web
pt.GUARD_S, pt.YIELD_S = .3, 3
pt.tick = lambda pool=None: None
web.start_services()
srv, url = web.make_server({port})
print(url, flush=True)
srv.serve_forever()
"""


def call(url, path, body=None):
    req = urllib.request.Request(url + path, data=None if body is None else json.dumps(body).encode(), headers={"X-Scout": "1", "Content-Type": "application/json"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def wait(fn, sec=25):
    end = time.time() + sec
    while time.time() < end:
        try:
            v = fn()
            if v:
                return v
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(.2)
    return None


class TestKD(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.dir.cleanup)

    def app(self, kd, port):
        env = {**os.environ, "PRODUCT_SCOUT_DATA": self.dir.name, "SCOUT_NO_UPDATE_CHECK": "1", "PYTHONIOENCODING": "utf-8"}
        env.pop("ANTHROPIC_API_KEY", None)
        log = open(Path(self.dir.name) / f"log{port}.txt", "w", encoding="utf-8")
        p = subprocess.Popen([sys.executable, "-c", RUN.format(root=str(ROOT), kd=kd, port=port)], env=env, stdout=log, stderr=log)
        self.addCleanup(log.close)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        url = f"http://127.0.0.1:{port}"
        self.assertTrue(wait(lambda: call(url, "/api/ping")["app"] == ("KD-TALLC" if kd else "MKT-TALLC")), "app không mở được")
        return p, url

    def test_two_apps_one_ai(self):
        d = Path(self.dir.name)
        (d / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-gia\n", encoding="utf-8")
        (d / "pancake_chay_thu.json").write_text(json.dumps({"on": True, "pages": ["P1"], "auto": ["P1"], "cap": 50, "rows": [], "days": {}, "usd": 0, "turns": 0, "mine": {}}), encoding="utf-8")
        st = lambda u: call(u, "/api/pancake/chat_trial_state", {})  # noqa: E731
        _, main = self.app(False, 8861)
        self.assertTrue(wait(lambda: (lambda r: r["running"] and r["host"] == "MKT-TALLC")(st(main))))
        kd_p, kd = self.app(True, 8871)
        self.assertTrue(wait(lambda: st(kd)["host"] == "KD-TALLC" and st(kd)["running"]))        # KD-TALLC mở lên thì nhận việc
        r = st(main)
        self.assertEqual((r["host"], r["running"], r["auto_ids"]), ("KD-TALLC", True, ["P1"]))   # app tổng xem đúng tình trạng bên KD
        self.assertEqual(call(main, "/api/pancake/chat_trial_stop", {})["running"], False)       # tắt ở app tổng là tắt thật
        r = st(kd)
        self.assertFalse(r["running"], r)
        self.assertFalse(json.loads((d / "pancake_chay_thu.json").read_text(encoding="utf-8"))["on"])
        # bật lại, rồi KD-TALLC tắt đột ngột → app tổng làm tiếp
        x = json.loads((d / "pancake_chay_thu.json").read_text(encoding="utf-8"))
        time.sleep(1)
        (d / "pancake_chay_thu.json").write_text(json.dumps({**x, "on": True, "auto": ["P1"]}), encoding="utf-8")
        self.assertTrue(wait(lambda: st(kd)["running"] and st(main)["host"] == "KD-TALLC", 45))
        kd_p.kill()
        kd_p.wait()
        self.assertTrue(wait(lambda: (lambda r: r["running"] and r["host"] == "MKT-TALLC")(st(main)), 45))
        for path in ("/api/fb", "/api/ads"):
            self.assertIsInstance(call(main, path), dict)                                        # app tổng vẫn đủ chức năng

    def test_kd_only_has_chat(self):
        with mock.patch.object(edition, "KD", True):
            self.assertEqual((edition.app_id(), edition.data_folder(), edition.known_ids()), ("KD-TALLC", "ProductScout", ("KD-TALLC",)))
            for p in ("/", "/api/pancake", "/api/pancake/chat_list", "/api/auth/state", "/api/settings"):
                self.assertTrue(edition.allows(p), p)
            for p in ("/api/fb", "/api/fb/pause", "/api/ads", "/api/inbox/state", "/api/agents", "/api/run", "/api/export-config", "/api/team/keys", "/api/history/clear"):
                self.assertFalse(edition.allows(p), p)
            page = web.page()
            self.assertIn("<title>KD-TALLC</title>", page)
            self.assertIn("cau_hinh_MKT-TALLC", page)
        self.assertEqual((web.page(), edition.app_id()), (web.PAGE, "MKT-TALLC"))

    def test_kd_starts_no_other_service(self):
        """Hai app cùng máy mà cùng chạy lịch đăng thì bài bị đăng đúp."""
        from scout import pancake_trial as pt
        from scout.facebook import service as fbs
        with mock.patch.object(edition, "KD", True), mock.patch.object(pt, "start_guard") as guard, mock.patch.object(fbs, "poster") as poster, \
                mock.patch.object(web.updates, "start"), mock.patch.object(web, "ensure_user_files"), mock.patch.object(web, "_safe"):
            web.start_services()
        guard.assert_called_once()
        poster.assert_not_called()

    def test_old_main_app_blocks_ai(self):
        from scout import pancake_trial as pt
        with mock.patch.object(edition, "KD", True), mock.patch.object(web.updates, "is_dev", lambda: False), mock.patch("scout.__version__", "1.3.157"), \
                mock.patch.object(web, "find_running", lambda **k: "http://127.0.0.1:1"):
            for v, old in (("1.3.156", True), ("1.3.157", False)):
                with mock.patch("urllib.request.urlopen", lambda *a, **k: __import__("io").BytesIO(json.dumps({"version": v}).encode())):
                    self.assertEqual(bool(pt._old_main()), old, v)

    def test_lock(self):
        with mock.patch.object(applock, "data_dir", lambda: Path(self.dir.name)):
            a, b = applock.AppLock("x"), applock.AppLock("x")
            self.assertTrue(a.acquire() and a.acquire())
            self.assertFalse(b.acquire())
            self.assertEqual(b.peer()["app"], "MKT-TALLC")
            self.assertIsNone(a.peer())
            a.release()
            self.assertIsNone(b.peer())
            self.assertTrue(b.acquire())
            b.release()


if __name__ == "__main__":
    unittest.main()
