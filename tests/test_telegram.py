"""Thông báo Telegram: liên kết bằng /start <mã>, báo bài lỗi kèm nút Đăng lại, bấm nút → đăng lại → báo ✅."""
import http.server
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scout import telegram as tgm  # noqa: E402
from scout.facebook import service  # noqa: E402
from scout.facebook.poster import Poster  # noqa: E402
from scout.facebook.store import ST_APPROVED, ST_DONE, ST_ERROR, Store  # noqa: E402
from tests.test_facebook import FakeWriter, make_video  # noqa: E402
from tests.test_reels import PAGES, UID, FakeBrowser  # noqa: E402

TOKEN = "123456789:AAH" + "x" * 32
ME, OTHER = 555, 999


class FakeTg(http.server.BaseHTTPRequestHandler):
    sent: list = []
    updates: list = []
    answers: list = []
    edits: list = []
    lock = threading.Lock()

    def log_message(self, *a):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        f = {k: v[0] for k, v in parse_qs(raw).items()}
        tok, _, meth = self.path[len("/bot"):].partition("/")
        if tok != TOKEN:
            return self._out(401, {"ok": False, "description": "Unauthorized"})
        if meth == "getMe":
            return self._out(200, {"ok": True, "result": {"username": "mkt_tallc_bot"}})
        if meth == "getUpdates":
            off = int(f.get("offset") or 0)
            end = time.time() + 1
            while time.time() < end:
                with FakeTg.lock:
                    ups = [u for u in FakeTg.updates if u["update_id"] >= off]
                if ups:
                    return self._out(200, {"ok": True, "result": ups})
                time.sleep(0.05)
            return self._out(200, {"ok": True, "result": []})
        if meth == "sendMessage":
            FakeTg.sent.append({"chat": f["chat_id"], "text": f["text"],
                                "kb": json.loads(f["reply_markup"])["inline_keyboard"] if "reply_markup" in f else []})
        elif meth == "answerCallbackQuery":
            FakeTg.answers.append(f["text"])
        elif meth == "editMessageText":
            FakeTg.edits.append(f["text"])
        return self._out(200, {"ok": True, "result": {}})

    def _out(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


def push(upd):
    with FakeTg.lock:
        upd["update_id"] = len(FakeTg.updates) + 1
        FakeTg.updates.append(upd)


def wait(cond, t=10):
    end = time.time() + t
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


class TestTelegram(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeTg)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.old = tgm.API
        tgm.API = f"http://127.0.0.1:{cls.srv.server_port}"
        os.environ["SCOUT_TG_POLL"] = "1"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        tgm.API = cls.old

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["PRODUCT_SCOUT_DATA"] = str(self.tmp)
        service._store, service._poster, service._tg = Store(self.tmp / "facebook.json"), None, None
        self.st = service.store()
        self.st.upsert_browser_account(UID, "Anh Lê", "Lan")
        self.st.set_browser_pages(UID, PAGES)
        FakeTg.sent, FakeTg.updates, FakeTg.answers, FakeTg.edits = [], [], [], []

    def tearDown(self):
        if service._tg:
            service._tg._poll_gen += 1                      # dừng vòng nhận tin
        os.environ.pop("PRODUCT_SCOUT_DATA", None)
        service._store, service._poster, service._tg = None, None, None

    def test_link_notify_retry(self):
        d = self.tmp / "v"
        d.mkdir()
        make_video(d, "a.mp4", b"a" * 5000)
        self.st.bulk_update(["501"], rights_ok=True, folder=str(d), post_type="reel")
        self.st.data["settings"].update(gap_sec=0, msg_link=False, story=False)
        fb = FakeBrowser(fail_on={"a.mp4"})
        poster = Poster(self.st, writer=FakeWriter(), user="Lan", sleep=lambda s: None, browser=fb)
        service._poster = poster
        tg = service.telegram()
        with self.assertRaises(tgm.TgError):
            tg.set_token("sai-ma")
        with self.assertRaises(tgm.TgError):                  # đúng dạng nhưng Telegram báo sai mã
            tg.set_token("123456789:BBH" + "y" * 32)
        s = tg.set_token(TOKEN)
        self.assertEqual(s["bot"], "mkt_tallc_bot")
        self.assertFalse(s["linked"])
        self.assertEqual(s["link"], f"https://t.me/mkt_tallc_bot?start={s['code']}")
        # người lạ gửi mã sai → không liên kết
        push({"message": {"chat": {"id": OTHER}, "from": {"first_name": "Lạ"}, "text": "/start 000"}})
        time.sleep(1.5)                                       # mã của máy khác dùng chung bot → máy này im lặng
        self.assertFalse(FakeTg.sent)
        self.assertFalse(tg.linked())
        push({"message": {"chat": {"id": ME}, "from": {"first_name": "Xuân", "last_name": "Anh"}, "text": f"/start {s['code']}"}})
        self.assertTrue(wait(tg.linked))
        self.assertEqual(tg.state()["name"], "Xuân Anh")
        # Bài đăng lỗi → tin Telegram kèm nút Đăng lại
        poster.batch(["501"], 1, caption_mode="original", publish=True)
        it = next(q for q in self.st.data["queue"])
        self.assertEqual(it["status"], ST_ERROR)
        self.assertTrue(wait(lambda: any("Bài đăng lỗi" in m["text"] for m in FakeTg.sent)))
        m = next(m for m in FakeTg.sent if "Bài đăng lỗi" in m["text"])
        self.assertEqual(m["chat"], str(ME))
        self.assertIn("AUDI SHOP", m["text"])
        self.assertIn("a.mp4", m["text"])
        self.assertEqual(m["kb"][0][0]["callback_data"], f"r:{it['id']}")
        # người lạ bấm nút → bị từ chối, bài không đổi
        push({"callback_query": {"id": "c0", "from": {"id": OTHER}, "data": f"r:{it['id']}",
                                 "message": {"chat": {"id": OTHER}, "message_id": 1, "text": "x"}}})
        time.sleep(1.5)
        self.assertFalse(FakeTg.answers)                      # nút của máy/người khác → bỏ qua
        self.assertEqual(self.st.get_item(it["id"])["status"], ST_ERROR)
        # mình bấm 🔁 Đăng lại → đăng lại thành công → tin ✅
        fb.fail_on = set()
        push({"callback_query": {"id": "c1", "from": {"id": ME}, "data": f"r:{it['id']}",
                                 "message": {"chat": {"id": ME}, "message_id": 2, "text": m["text"]}}})
        self.assertTrue(wait(lambda: self.st.get_item(it["id"])["status"] == ST_DONE))
        self.assertTrue(wait(lambda: any("Đã đăng lại thành công" in x["text"] for x in FakeTg.sent)))
        self.assertTrue(wait(lambda: any("Đang đăng lại" in a for a in FakeTg.answers)))
        self.assertTrue(wait(lambda: any("Đang đăng lại" in e for e in FakeTg.edits)))
        self.assertEqual(len(fb.posts), 1)
        # bấm lại lần nữa → không đăng trùng
        push({"callback_query": {"id": "c2", "from": {"id": ME}, "data": f"r:{it['id']}",
                                 "message": {"chat": {"id": ME}, "message_id": 2, "text": "x"}}})
        self.assertTrue(wait(lambda: any("Không đăng lại được" in a for a in FakeTg.answers)))
        self.assertEqual(len(fb.posts), 1)
        # /loi khi không còn bài lỗi
        push({"message": {"chat": {"id": ME}, "text": "/loi"}})
        self.assertTrue(wait(lambda: "Không có bài nào đang lỗi" in FakeTg.sent[-1]["text"]))
        # tắt thông báo → không gửi
        self.st.data["settings"]["tg_on"] = False
        n = len(FakeTg.sent)
        self.st.update_item(it["id"], status=ST_ERROR, error="x")
        time.sleep(0.5)
        self.assertEqual(len(FakeTg.sent), n)
        # đăng lại tất cả bài lỗi từ /loi
        self.st.data["settings"]["tg_on"] = True
        push({"callback_query": {"id": "c3", "from": {"id": ME}, "data": "R:all",
                                 "message": {"chat": {"id": ME}, "message_id": 3, "text": "x"}}})
        self.assertTrue(wait(lambda: self.st.get_item(it["id"])["status"] == ST_DONE))
        self.assertTrue(wait(lambda: any("1 bài" in a for a in FakeTg.answers)))

    def test_story_fail_notice(self):
        tg = service.telegram()
        tg.set_token(TOKEN)
        tg._save(tg_chat=str(ME), tg_name="X")
        q = {"id": "q1", "page_id": "501", "file": "b.mp4", "status": ST_DONE, "path": "/x/b.mp4", "fingerprint": "f",
             "story": {"st": "error"}}
        self.st.data["queue"].append(q)
        self.st.update_item("q1", story={"st": "fail", "err": "Video quá dài"})
        self.assertTrue(wait(lambda: any("Story lỗi" in m["text"] for m in FakeTg.sent)))
        m = next(m for m in FakeTg.sent if "Story lỗi" in m["text"])
        self.assertIn("quá dài", m["text"])
        self.assertEqual(m["kb"][0][0]["callback_data"], "s:q1")


if __name__ == "__main__":
    unittest.main()


class TestSharedBot(TestTelegram):
    test_link_notify_retry = None                          # đã chạy ở lớp cha
    def test_two_machines_share_one_bot(self):
        """Máy chủ + máy nhân viên dùng chung 1 bot: mỗi máy liên kết Telegram riêng bằng mã của máy đó."""
        a = service.telegram()
        st2 = Store(self.tmp / "staff.json")
        b = tgm.Telegram(st2, lambda: None)
        sa, sb = a.set_token(TOKEN), b.set_token(TOKEN)
        try:
            self.assertNotEqual(sa["code"], sb["code"])
            push({"message": {"chat": {"id": OTHER}, "from": {"first_name": "Dũng"}, "text": f"/start {sb['code']}"}})
            push({"message": {"chat": {"id": ME}, "from": {"first_name": "Chủ"}, "text": f"/start {sa['code']}"}})
            self.assertTrue(wait(lambda: a.linked() and b.linked()))
            self.assertEqual((a.S["tg_chat"], b.S["tg_chat"]), (str(ME), str(OTHER)))
            linked_msgs = lambda: sorted(m["chat"] for m in FakeTg.sent if "Đã liên kết" in m["text"])  # noqa: E731
            wait(lambda: linked_msgs() == sorted([str(ME), str(OTHER)]))      # tin xác nhận gửi sau khi lưu liên kết
            self.assertEqual(linked_msgs(), sorted([str(ME), str(OTHER)]))
        finally:
            b._poll_gen += 1
