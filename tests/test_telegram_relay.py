"""Kết nối Telegram một chạm qua trạm: app ↔ trạm giả (cùng giao thức với site/tram)."""
import http.server
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from scout import telegram as tgm
from scout import updates
from scout.facebook import service
from scout.facebook.store import Store


class Relay(http.server.BaseHTTPRequestHandler):
    chat, ups, calls, keys, down = "", [], [], set(), False

    def log_message(self, *a):
        pass

    def do_POST(self):
        R = Relay
        b = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        act = self.path.rsplit("/", 1)[1]
        R.keys.add(self.headers.get("Authorization"))
        code, out = 200, {}
        if R.down:
            code, out = 503, {"error": "Chưa dán mã bot"}
        elif act == "link":
            out = {"linked": False, "bot": "tram_bot", "code": "abc123"}
        elif act == "poll":
            end = time.time() + 0.5
            while time.time() < end and not R.ups and bool(R.chat) == bool(b.get("linked")):
                time.sleep(0.02)
            R.ups = [u for u in R.ups if u["id"] > b["ack"]]
            out = {"linked": bool(R.chat), "chat": R.chat, "name": "Lan", "updates": R.ups}
        elif act == "unlink":
            R.chat = ""
        elif act == "api":
            R.calls.append((b["method"], b["params"]))
            out = {"ok": True, "result": {"message_id": 1}}
        raw = json.dumps(out).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def wait(cond, t=10):
    end = time.time() + t
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.03)
    return False


class RelayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Relay)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        Relay.chat, Relay.ups, Relay.calls, Relay.keys, Relay.down = "", [], [], set(), False
        p = mock.patch.dict(os.environ, PRODUCT_SCOUT_DATA=self.tmp, SCOUT_TG_RELAY=f"http://127.0.0.1:{srv.server_port}")
        p.start()
        self.addCleanup(p.stop)
        self.st = Store(Path(self.tmp) / "facebook.json")
        self.tg = tgm.Telegram(self.st, lambda: None)
        self.addCleanup(lambda: setattr(self.tg, "_poll_gen", -1))

    def test_one_tap_flow(self):
        self.assertTrue(self.tg.state()["relay_ready"])
        s = self.tg.connect()
        self.assertEqual((s["link"], s["linked"]), ("https://t.me/tram_bot?start=abc123", False))
        self.assertIn("start=abc123", s["applink"])
        Relay.chat = "555"                                        # người dùng bấm Start
        self.assertTrue(wait(self.tg.linked))
        self.assertEqual(self.tg.state()["name"], "Lan")
        self.tg.notify("text", {"text": "chào"})
        self.assertTrue(wait(lambda: any(m == "sendMessage" and p["text"] == "chào" for m, p in Relay.calls)))
        Relay.ups.append({"id": 7, "u": {"message": {"chat": {"id": 555}, "text": "/loi"}}})
        self.assertTrue(wait(lambda: any("Không có bài nào đang lỗi" in p.get("text", "") for _, p in Relay.calls)))
        self.assertTrue(wait(lambda: not Relay.ups))              # đã báo nhận, không xử lý lại
        self.assertEqual(sum("Không có bài" in p.get("text", "") for _, p in Relay.calls), 1)
        self.assertEqual(len(Relay.keys), 1)                      # 1 máy = 1 khoá
        self.assertEqual(self.tg.token(), "")                     # máy không có mã bot để xuất ra
        Relay.chat = ""                                           # gõ /huy trên Telegram
        self.assertTrue(wait(lambda: not self.tg.linked()))
        self.assertIn("ngừng kết nối", self.tg.state()["error"])

    def test_relay_down_keeps_own_bot(self):
        tok = "123456789:AAH" + "x" * 32
        self.tg._save(tg_token=tgm._protect(tok), tg_bot="cu_bot", tg_chat="555")
        Relay.down = True
        with self.assertRaises(tgm.TgError) as c:
            self.tg.connect()
        self.assertIn("Chưa dán mã bot", str(c.exception))
        self.assertTrue(self.tg.linked())
        self.assertEqual(self.tg.token(), tok)

    def test_unlink(self):
        self.tg.connect()
        Relay.chat = "555"
        self.assertTrue(wait(self.tg.linked))
        s = self.tg.unlink()
        self.assertEqual((s["linked"], s["relay"], Relay.chat), (False, False, ""))

    def test_relay_address_from_site_is_checked(self):
        os.environ.pop("SCOUT_TG_RELAY")
        for u, ok in (("https://mkt-tallc-tram.abc.workers.dev", True), ("https://evil.example", False), ("http://a.b.workers.dev", False),
                      ("https://a.b.workers.dev.evil.example", False), ("https://a.b.workers.dev/x", False)):
            with mock.patch.object(updates, "_mem", {"d": updates._valid({"latest": "1.3.1", "tg_relay": u})}):
                self.assertEqual(updates.tg_relay(), u if ok else "", u)


if __name__ == "__main__":
    unittest.main()
