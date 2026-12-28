"""Chạy thử AI trực Page: chỉ ghi lại, không gửi; Claude Haiku được gọi đúng cách và tính tiền đúng."""
import io
import json
import os
import sys
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from scout import claude, pancake as pk, pancake_chat as pc, pancake_learn as pl, pancake_trial as pt  # noqa: E402
from scout.assistant import AssistantError  # noqa: E402
from test_pancake import ACC, Base, conv, wait  # noqa: E402
from test_pancake_chat import CUS, SHOP, FakeChat, ago  # noqa: E402

BOT = {"id": "P1", "admin_name": "Botcake"}
S = 1 / 3600


def http(code, msg):
    return urllib.error.HTTPError("https://api", code, "x", {}, io.BytesIO(json.dumps({"error": {"message": msg}}).encode()))


class TestTrial(Base):
    def setUp(self):
        super().setUp()
        self.api = FakeChat()
        self.api.convs = {"P1": [conv(1, [1], ago(60 * S), customers=[{"id": "K1"}], last_customer_interactive_at=ago(60 * S))], "P2": []}
        self.api.msgs = [{"id": "1", "from": CUS, "message": "giá sao shop", "inserted_at": ago(60 * S)},
                         {"id": "2", "from": BOT, "message": "Dạ túi 259k ạ", "inserted_at": ago(55 * S)}]
        pc.reset()
        pt.reset()
        pk.add_tokens(ACC)
        env = mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-x"})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(pt.reset)
        self.asked, self.out = [], {"action": "bot", "why": "bot đã báo giá"}

        def post(body):
            self.asked.append(body)
            if isinstance(self.out, Exception):
                raise self.out
            return {"content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": json.dumps(self.out, ensure_ascii=False)}], "stop_reason": "end_turn",
                    "usage": {"input_tokens": 10000, "output_tokens": 600, "cache_read_input_tokens": 5000}}
        p = mock.patch.object(claude, "_post", post)
        p.start()
        self.addCleanup(p.stop)
        pc.refresh(force=True)
        self.assertTrue(wait(lambda: not pc.STATE["running"] and pc.STATE["at"]))
        pt.STATE["since"] = time.time() - 600
        pt.data().update(pages=["P1"])

    def tick(self):
        pt.STOP.clear()
        with mock.patch.object(pc, "refresh", lambda **k: True):
            pt.tick()
        return pt.public({})

    def test_decisions_are_logged_never_sent(self):
        r = self.tick()
        self.assertEqual([(x["act"], x["text"], x["why"], x["staff"]) for x in r["rows"]], [("bot", "", "bot đã báo giá", False)])
        self.assertIn("Khách: giá sao shop\nBot: Dạ túi 259k ạ", self.asked[0]["messages"][0]["content"])
        self.assertEqual((self.asked[0]["model"], self.asked[0]["output_config"], self.asked[0]["system"][0]["cache_control"]),
                         ("claude-haiku-5-5", {"effort": "low"}, {"type": "ephemeral"}))
        self.assertNotIn("259k", self.asked[0]["system"][0]["text"])                             # phần nhớ sẵn phải giống nhau ở mọi Page
        self.assertAlmostEqual(pt.data()["usd"], (10000 * .1 + 5000 * .01 + 600 * .5) / 1e6)
        self.tick()
        self.assertEqual(len(self.asked), 1)                                                     # 1 lượt khách nhắn chỉ hỏi AI 1 lần
        # nhân viên trả lời → lấy câu thật để so
        self.api.msgs.append({"id": "3", "from": SHOP, "message": "Dạ chị lấy màu gì, gọi em 0912345678", "inserted_at": ago(5 * S)})
        pc._conv("P1", "c1")["at"] = time.time()
        self.assertEqual(self.tick()["rows"][0]["real"], "Dạ chị lấy màu gì, gọi em [SĐT]")
        # khách nhắn tiếp → lượt mới, có báo nhân viên đang chat
        self.api.msgs.append({"id": "4", "from": CUS, "message": "màu đen, 0988777666", "inserted_at": ago(1 * S)})
        pc._conv("P1", "c1")["last_cus"] = time.time() - 40
        self.tick()
        self.assertEqual(len(self.asked), 1)                                                     # khách vừa nhắn, chờ thêm
        self.out = {"action": "reply", "why": "khách chốt", "reply": "Dạ chị cho em địa chỉ ạ", "tag": "vip"}
        with mock.patch.object(pt, "SETTLE_S", 0):
            r = self.tick()
        x = r["rows"][0]
        self.assertEqual((x["act"], x["text"], x["tag"], x["staff"], r["turns"]), ("reply", "Dạ chị cho em địa chỉ ạ", "VIP", True, 2))
        self.assertNotIn("0988", pt._file().read_text(encoding="utf-8"))
        self.assertEqual([len(pt.public({"kind": k})["rows"]) for k in ("reply", "bot", "human", "todo")], [1, 1, 0, 2])
        pt.mark(x["id"], "ok")
        r = pt.public({"kind": "todo"})
        self.assertEqual((r["ok"], r["bad"], len(r["rows"])), (1, 0, 1))
        self.assertEqual(self.api.posts, [])                                                     # không gửi, không gắn thẻ

    def test_risky_answers_go_to_people(self):
        for out, act in (({"action": "human", "why": "khách huỷ đơn", "reply": "abc"}, "human"), ({"action": "reply", "reply": "Chị chuyển khoản STK 123 ạ"}, "human"),
                         ({"action": "bot", "reply": "thừa"}, "bot"), ({"reply": "Dạ còn ạ"}, "reply")):
            self.out = out
            pt.SEEN.clear()
            x = self.tick()["rows"][0]
            self.assertEqual((x["act"], bool(x["text"])), (act, act == "reply"))

    def say(self, who, text):
        """Mỗi câu cách nhau 2 giây (Pancake chỉ ghi giờ tới giây)."""
        self.n = getattr(self, "n", 0) + 1
        self.api.msgs.append({"id": f"x{self.n}", "from": who, "message": text, "inserted_at": ago((50 - 2 * self.n) * S)})

    def turn(self, text, **out):
        """Khách nhắn thêm 1 câu, AI trả lời theo out → dòng mới nhất."""
        self.out = {"action": "reply", "why": "x", **out}
        self.say(CUS, text)
        pc._conv("P1", "c1")["last_cus"] = time.time() - 49 + 2 * self.n
        with mock.patch.object(pt, "SETTLE_S", 0):
            return self.tick()["rows"][0]

    def test_auto_reply(self):
        sent = lambda: [p[3]["message"] for p in self.api.posts]  # noqa: E731
        with self.assertRaisesRegex(pk.PancakeError, "chưa học"):
            pt.auto({"on": True, "pages": ["P1"]})
        book = mock.patch.object(pl, "load", lambda: {"book": "xưng em", "pairs": []})
        book.start()
        self.addCleanup(book.stop)
        for pages in ([], ["la"], None):                                                         # không chọn Page thì không hiểu ngầm là mọi Page
            with self.assertRaisesRegex(pk.PancakeError, "Chọn Page"):
                pt.auto({"on": True, "pages": pages})
        pt.STATE["running"] = True
        self.assertEqual(len(pc.api("chat_trial_auto", {"on": True, "pages": ["P1"]})["auto"]), 1)
        c = pc._conv("P1", "c1")
        c["wait"] = False
        self.tick()
        self.assertEqual((self.asked, sent()), ([], []))                                         # khách cũ đã có người trả lời thì thôi
        c["wait"], c["last_cus"] = True, time.time() - pt.BACK_S - 60
        self.tick()
        self.assertEqual(self.asked, [])                                                         # chờ quá lâu rồi cũng thôi
        # vừa xem lúc chạy thử, nhắn 34 giây trước khi bật → vẫn được trả lời
        self.out = {"action": "reply", "reply": "Dạ em chào chị ạ"}
        pt.SEEN["P1", "c1"] = c["last_cus"] = time.time() - 59
        self.tick()
        self.assertEqual(self.asked, [])
        pt.auto({"on": True, "pages": ["P1"]})
        r = self.tick()
        self.assertEqual((len(r["rows"]), len(sent()), r["sent"]), (1, 1, 1))
        pt.auto({"on": False})
        pt.auto({"on": True, "pages": ["P1"]})                                                   # tắt bật lại không gửi lần 2
        c["wait"] = True
        self.tick()
        self.assertEqual(len(sent()), 1)
        self.api.posts.clear()
        pt.data()["mine"].clear()
        pt.STATE["on_at"] = 0                                                                    # các câu giả bên dưới ghi giờ lùi lại vài chục giây
        pt.SEEN["P1", "c1"] = time.time() - 52

        x = self.turn("còn màu đen không", reply="Dạ còn ạ, chị lấy mấy túi?")
        self.assertEqual((sent(), bool(x["sent"]), x["hold"]), (["Dạ còn ạ, chị lấy mấy túi?"], True, ""))
        self.assertIn("GỬI THẲNG", self.asked[-1]["system"][0]["text"])
        self.assertTrue(pc.log()[-1]["ai"])
        self.tick()
        self.assertEqual(len(sent()), 1)
        # tin của AI hiện dưới tên chủ khoá: không bị coi là nhân viên
        self.say(SHOP, "<div>Dạ còn ạ, chị lấy mấy túi?</div>")
        x = self.turn("1 túi", reply="Dạ chị cho em xin SĐT và địa chỉ ạ")
        self.assertEqual((len(sent()), x["staff"], x["real"]), (2, False, ""))
        # giữ lại, không gửi
        for reply, why in (("Dạ túi 199k ạ", "số tiền"), ("Dạ gọi [SĐT] ạ", "ký hiệu"), ("Dạ xem https://x.vn", "link")):
            self.assertIn(why, self.turn("hỏi", reply=reply)["hold"])
        x = self.turn("tôi muốn huỷ đơn", action="human", reply="")
        self.assertEqual((x["act"], x["sent"]), ("human", ""))
        self.assertIn("đang chờ nhân viên", self.turn("sao chưa ai trả lời", reply="Dạ em đây ạ")["hold"])
        self.assertGreaterEqual(pt.public({"kind": "need"})["counts"]["need"], 5)
        # nhân viên vào chat → AI đứng ngoài
        self.say(SHOP, "Em xử lý cho mình rồi ạ")
        self.assertIn("Nhân viên vừa chat", self.turn("ok em", reply="Dạ vâng ạ")["hold"])
        self.assertEqual(len(sent()), 2)

    def test_auto_reply_brakes(self):
        pt.data()["auto"] = ["P1"]
        pt.SEEN["P1", "c1"] = time.time() - 52
        real, n = pc.messages, []

        def late(pid, cid):                                                                      # khách nhắn thêm trong lúc AI đang nghĩ
            n.append(1)
            if len(n) == 2:
                self.say(CUS, "à thôi")
            return real(pid, cid)
        with mock.patch.object(pc, "messages", late):
            self.assertIn("lượt sau", self.turn("a", reply="Dạ vâng ạ")["hold"])
        self.assertEqual(self.api.posts, [])
        pt.data()["mine"] = {"P1|c1": [["x", time.time()]] * pt.MAX_DAY}
        self.assertIn("15 tin", self.turn("b", reply="Dạ vâng ạ")["hold"])
        pt.data()["mine"] = {}
        self.api.post_fail = TimeoutError()
        for i in range(pt.MAX_FAIL):
            self.assertIn("Gửi lỗi", self.turn(f"c{i}", reply=f"Dạ {i} ạ")["hold"])
        r = pt.public({})
        self.assertEqual((len(self.api.posts), r["auto"]), (pt.MAX_FAIL, []))                    # mỗi lượt gửi đúng 1 lần, lỗi 3 lần thì tự tắt
        self.assertIn("tự tắt", r["off"])
        self.turn("d", reply="Dạ ạ")
        self.assertEqual(len(self.api.posts), pt.MAX_FAIL)
        self.assertEqual(pt.STATE["busy"], 0)
        pt.data()["auto"] = ["P1"]
        self.assertEqual(pt.stop()["auto"], [])                                                  # dừng hết thì lần sau chạy thử không tự gửi

    def test_errors_do_not_burn_money(self):
        self.out = http(401, "invalid x-api-key")
        self.assertIn("Khoá Claude sai", self.tick()["error"])
        self.tick()
        self.assertEqual(len(self.asked), 1)                                                     # khoá sai thì nghỉ, không hỏi dồn dập
        pt.STATE["until"] = 0
        self.out = {"action": "reply", "reply": ""}
        for _ in range(6):
            self.tick()
        self.assertEqual((len(self.asked), pt.public({})["turns"]), (4, 0))                      # 1 đoạn lỗi 3 lần thì bỏ qua
        pt.SEEN.clear()
        pt.data()["days"] = {f"{pt.now_vn():%Y-%m-%d}": 101_000 / pt.VND}
        self.assertIn("hết mức 100.000đ", self.tick()["error"])
        self.assertEqual(len(self.asked), 4)

    def test_start_stop_resume(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}), self.assertRaisesRegex(pk.PancakeError, "Chưa có khoá Claude"):
            pt.start({})
        with mock.patch.object(pt, "TICK_S", .05):
            r = pt.start({"pages": ["P1", "la"], "cap": "200"})
            self.assertEqual((r["running"], r["pages"], r["cap"]), (True, 1, 200))
            with self.assertRaisesRegex(pk.PancakeError, "Đang chạy"):
                pt.start({})
            time.sleep(.3)
            self.assertEqual(self.asked, [])                                                     # tin có trước lúc bấm chạy thì không tính
            pt.reset()                                                                           # tắt app
            pt.resume()
            self.assertTrue(pt.public({})["running"])
            self.assertFalse(pc.api("chat_trial_stop", {})["running"])
            pt.reset()
            pt.resume()
            self.assertFalse(pt.public({})["running"])

    def test_claude_client(self):
        slept = []
        seq = [http(529, "Overloaded"), TimeoutError(), {"content": [{"type": "text", "text": " ok "}], "stop_reason": "end_turn", "usage": {}}]

        def post(body):
            x = seq.pop(0)
            if isinstance(x, Exception):
                raise x
            return x
        with mock.patch.object(claude, "_post", post):
            self.assertEqual(claude.turn("s", "p", sleep=slept.append)["text"], "ok")
            self.assertEqual(slept, [3, 6])
            for e, msg in ((http(400, "Your credit balance is too low"), "hết tiền"), (http(400, "bad field"), "bad field"), ({"content": [], "stop_reason": "refusal"}, "từ chối")):
                seq[:] = [e]
                with self.assertRaisesRegex(AssistantError, msg):
                    claude.turn("s", "p")
        self.assertAlmostEqual(claude.cost({"input_tokens": 200_000, "output_tokens": 0}), .1)

    def test_learning_uses_claude(self):
        self.out = "ghi"
        self.assertEqual(json.loads(pl.ask_ai("s", "p")), "ghi")
        self.assertEqual(self.asked[0]["messages"][0]["content"], "p")


if __name__ == "__main__":
    unittest.main()
