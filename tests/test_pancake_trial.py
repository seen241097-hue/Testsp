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
        w = mock.patch.object(pt, "_warm", lambda pages: None)                                   # chạy nền, thử riêng
        self.warm = pt._warm
        w.start()
        self.addCleanup(w.stop)
        pk.add_tokens(ACC)
        env = mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-x"})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(pt.reset)
        self.asked, self.out = [], {"action": "bot", "why": "bot đã báo giá"}

        def post(body, timeout=0):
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
        self.out = {"action": "reply", "why": "khách chốt", "reply": "Dạ chị cho em địa chỉ ạ", "tag": "chot"}
        with mock.patch.object(pt, "SETTLE_S", 0):
            r = self.tick()
        x = r["rows"][0]
        self.assertEqual((x["act"], x["text"], x["tag"], x["staff"], r["turns"]), ("reply", "Dạ chị cho em địa chỉ ạ", "", True, 2))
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
        with mock.patch.multiple(pt, SETTLE_S=0, FAST_S=0):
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

    def photos(self, bind=None):
        """Page có câu TDC01 kèm 2 ảnh + 1 video, câu TDC02 kèm 1 ảnh; giả lập chỗ nạp ảnh."""
        ph = lambda n: {"id": f"id{n}", "url": f"https://cdn/{n}.jpg", "image_data": {"width": 800, "height": 600}}  # noqa: E731
        self.api.settings["P1"]["quick_replies"] += [
            {"shortcut": "TDC01", "messages": [{"message": "Túi TDC01 💥 [HOT] giá 269k miễn ship", "photos": [ph(1), ph(2), {"id": "v", "url": "https://cdn/v.mp4"}]}]},
            {"shortcut": "TDC02", "messages": [{"message": "Túi TDC02 199k", "photos": [ph(3)]}]}]
        pc.META.clear()
        pt.data()["auto"] = ["P1"]
        pt.SEEN["P1", "c1"] = time.time() - 52
        self.binds, real = [], self.api.urlopen

        def urlopen(req, timeout=0):
            if "/contents/facebook" in req.full_url:
                self.assertIn("is_reusable=true", req.full_url)
                body = json.loads(req.data)
                self.binds.append(body)
                n = len(json.loads(body.get("content_ids") or body["urls"]))
                return self.api._r(bind(body) if bind else {"success": True, "fb_ids": [f"fb{i}" for i in range(n)]})
            if req.get_method() == "POST" and "json" in req.get_header("Content-type"):
                self.api.posts.append(("P1", "c1", "json", json.loads(req.data)))
                return self.api._r({"success": True})
            return real(req, timeout)
        p = mock.patch("urllib.request.urlopen", urlopen)
        p.start()
        self.addCleanup(p.stop)

    def test_quick_reply_with_photos(self):
        self.photos()
        x = self.turn("xin giá TDC01", reply="Dạ 269k ạ", quick="tdc01")
        text, pic = (p[3] for p in self.api.posts)
        self.assertEqual((text["message"], x["whole"], x["pics"], x["hold"], x["pic_err"]), ("Túi TDC01 💥 [HOT] giá 269k miễn ship", True, 2, "", ""))
        self.assertEqual(pic, {"action": "reply_inbox", "message": "", "content_ids": ["id1", "id2"], "attachment_ids": ["fb0", "fb1"], "content_urls": ["https://cdn/1.jpg", "https://cdn/2.jpg"],
                               "dimensions": [{"width": 800, "height": 600}] * 2, "send_by_platform": "web"})
        self.assertEqual(self.binds, [{"content_ids": '["id1", "id2"]'}])
        self.assertIn("[TDC01] (kèm 2 ảnh)", self.asked[-1]["messages"][0]["content"])
        # câu + ảnh AI vừa gửi hiện trong đoạn chat: không bị coi là nhân viên; câu nhanh đã gửi thì không gửi lại nguyên câu
        self.say(SHOP, text["message"])
        self.api.msgs.append({"id": "pic", "from": SHOP, "message": "", "inserted_at": self.api.msgs[-1]["inserted_at"], "attachments": [{"type": "photo", "url": "https://cdn/1.jpg"}]})
        x = self.turn("mẫu TDC02 có màu gì", reply="Dạ em gửi mình hình ạ", quick="TDC01", photos="TDC02")
        self.assertEqual((x["staff"], x["whole"], x["pics"], x["hold"]), (False, False, 1, ""))
        one = self.api.posts[-1]
        self.assertEqual((one[2], one[3]["attachment_id"], one[3]["content_id"], one[3]["width"]), ("messages", "fb0", "id3", "800"))
        self.assertEqual(self.turn("ok", reply="Dạ vâng ạ", quick="coc", photos="khong co")["pics"], 0)              # câu có tài khoản, câu không tồn tại: không dùng

    def test_photo_errors(self):
        self.photos(lambda body: {"success": False, "message": "ảnh hỏng"})
        x = self.turn("cho xem hình TDC01", reply="Dạ em gửi hình ạ", photos="TDC01")
        self.assertIn("Không nạp được ảnh", x["hold"])                                                              # hứa gửi hình mà không có hình → giữ lại
        self.assertEqual((self.api.posts, [list(b) for b in self.binds]), ([], [["content_ids"], ["urls"]]))
        x = self.turn("giá TDC01", reply="Dạ ạ", quick="TDC01")
        self.assertEqual((len(self.api.posts), bool(x["sent"]), "ảnh hỏng" in x["pic_err"]), (1, True, True))       # nguyên câu vẫn gửi, báo thiếu ảnh
        self.assertEqual(len(pt.public({"kind": "need"})["rows"]), 2)

    def test_tags(self):
        self.api.tags["P1"] = [{"id": 1, "text": "Chưa chốt đơn"}, {"id": 4, "text": "ĐơnchưalênData"}, {"id": 5, "text": "Báo hủy"}, {"id": 6, "text": "Page Tí"}, {"id": 7, "text": "Tèo"}]
        pc.META.clear()
        c = pc._conv("P1", "c1")
        c["tags"] = []
        full = {"phone": "0912345678", "address": "xã A, huyện B, tỉnh C", "address_ok": True, "color": "đen", "qty": "1"}
        tags = lambda: [p[3].get("tag_id") for p in self.api.posts if p[2] == "toggle_tag"]  # noqa: E731
        pt.SEEN["P1", "c1"] = time.time() - 52
        x = self.turn("lấy 1 túi", reply="Dạ ạ", tag="chot")
        self.assertEqual((x["tag"], x["tagged"], self.api.posts), ("Chưa chốt đơn", False, []))                     # chạy thử: chỉ gợi ý
        pt.data()["auto"] = ["P1"]
        x = self.turn("lấy 1 túi", reply="Dạ ạ", tag="don")                                                        # chưa đủ thông tin thì chưa phải đơn
        self.assertEqual((x["tag"], x["tagged"], x["tag_err"], tags()), ("Chưa chốt đơn", True, "", ["1"]))
        self.assertEqual(self.turn("đen nhé", reply="Dạ ok ạ", tag="chot")["tag"], "")                              # có rồi thì thôi
        x = self.turn("0912345678 xã A huyện B tỉnh C", reply="Dạ em lên đơn ạ", tag="don", order=full)
        self.assertEqual((x["tag"], x["tagged"], x["order"], tags()), ("ĐơnchưalênData", True, True, ["1", "4"]))
        c["tags"] = ["4"]
        self.assertEqual(self.turn("shop ơi", reply="Dạ em đây ạ", tag="chot")["tag"], "")                          # đã có đơn, không gắn lại Chưa chốt đơn
        # việc khó → tên MKT; chưa rõ thẻ nào thì báo, không gắn bừa
        x = self.turn("tôi muốn khiếu nại", action="human", lock=True, tag="Báo hủy")
        self.assertEqual((x["tagged"], "Tên MKT" in x["tag_err"], len(tags())), (False, True, 2))
        r = pc.api("chat_trial_tags", {"names": "tí, Tèo", "pages": ["P1"]})["pages"][0]
        self.assertEqual((r["chot"], r["don"], r["mkt"]), ("Chưa chốt đơn", "ĐơnchưalênData", ""))                  # 2 người thì phải chọn
        self.assertEqual(pc.api("chat_trial_tags", {"mkt": {"P1": "Page Tí"}, "pages": ["P1"]})["pages"][0]["mkt"], "Page Tí")
        self.assertEqual(self.turn("sao chưa xử lý", action="human", lock=True)["tag"], "Page Tí")
        self.assertEqual(tags()[-1], "6")
        self.assertEqual(pc.api("chat_trial_tags", {"mkt": {"P1": ""}, "names": "tí", "pages": ["P1"]})["pages"][0]["mkt"], "Page Tí")
        self.assertNotIn("Báo hủy", self.asked[-1]["messages"][0]["content"].split("ĐOẠN CHAT")[0])
        c["tags"] = []
        self.assertEqual(self.turn("có màu gì", action="human", lock=False)["tag"], "Chưa chốt đơn")                # cần người tư vấn

    def test_bot_answers_late(self):
        """Chờ ngắn nên có lúc Botcake trả lời sau khi AI đã đọc: không gửi chồng, xem lại."""
        pt.data()["auto"] = ["P1"]
        pt.SEEN["P1", "c1"] = time.time() - 52
        real, n = pc.messages, []

        def late(pid, cid):
            n.append(1)
            if len(n) == 2:
                self.say(BOT, "Dạ túi 259k ạ")
            return real(pid, cid)
        with mock.patch.object(pc, "messages", late):
            x = self.turn("giá", reply="Dạ 259k ạ")
            self.assertIn("Bot vừa trả lời", x["hold"])
            self.assertEqual(self.api.posts, [])
            self.out = {"action": "bot", "why": "bot trả lời rồi"}
            with mock.patch.multiple(pt, FAST_S=0):
                rows = self.tick()["rows"]
        self.assertEqual((len(rows), rows[0]["act"], self.api.posts), (1, "bot", []))

    def test_thinks_only_when_needed(self):
        for text, hard in (("Khách: giá sao shop", False), ("Khách: có màu đen không", False), ("Khách: mình muốn huỷ đơn", True), ("Khách: 0912345678", True), ("Khách: (gửi ảnh/tệp)", True),
                           ("Khách: túi bị rách rồi", True), ("Khách: lấy sỉ bao nhiêu", True), ("Shop: đổi trả 7 ngày", False)):
            self.assertEqual(pc._hard([text]), hard, text)
        self.tick()
        self.assertEqual(self.asked[-1]["thinking"], {"type": "disabled"})
        self.turn("tôi muốn khiếu nại", action="human")
        self.assertNotIn("thinking", self.asked[-1])

    def test_loop_does_not_wait_for_slow_customer(self):
        import threading
        gate, done = threading.Event(), []
        self.api.convs["P1"].append(conv(2, [], ago(60 * S), customers=[{"id": "K2"}], last_customer_interactive_at=ago(60 * S)))
        pc.refresh(force=True)
        self.assertTrue(wait(lambda: "c2" in pc.CONVS["P1"]))

        def judge(pid, cid):
            if cid == "c1":
                gate.wait(10)
            done.append(cid)
            pt.SEEN[pid, cid] = time.time()
        with mock.patch.object(pt, "judge", judge), mock.patch.object(pt, "TICK_S", .02), mock.patch.object(pc, "refresh", lambda **k: True):
            pt.data()["on"] = True
            pt._launch()
            pt.STATE["since"] = time.time() - 600
            pt.STATE["on_at"] = 0
            self.assertTrue(wait(lambda: done == ["c2"]))
            gate.set()
            self.assertTrue(wait(lambda: sorted(done) == ["c1", "c2"]))                          # mỗi khách đúng 1 lần
            pt.stop()

    def test_keeps_customer_while_staff_checks(self):
        """Khách đòi mua màu mà tài liệu không ghi: AI nhắn giữ khách 1 lần, vẫn báo cần người."""
        pt.data()["auto"] = ["P1"]
        pt.SEEN["P1", "c1"] = time.time() - 52
        msg = "Dạ em kiểm tra màu đen rồi báo mình ạ, mình cho em xin SĐT và địa chỉ nhé"
        x = self.turn("cho anh 1 túi màu đen", action="human", lock=False, reply=msg, tag="chot")
        self.assertEqual((x["act"], x["keep"], bool(x["sent"]), [p[3]["message"] for p in self.api.posts if p[2] == "messages"]), ("human", True, True, [msg]))
        self.assertEqual(pt.public({"kind": "need"})["total"], 1)                                                   # nhân viên vẫn phải vào
        self.say(SHOP, msg)
        self.assertIn("Đã nhắn giữ khách", self.turn("có không shop", action="human", lock=False, reply="Dạ em đang kiểm tra ạ")["hold"])
        self.assertTrue(self.turn("ship mấy ngày", reply="Dạ shop giao toàn quốc ạ")["sent"])                        # hỏi câu khác vẫn trả lời
        n = len(self.api.posts)
        for out in ({"lock": True, "reply": "Dạ em kiểm tra ạ"}, {"lock": False, "reply": "Dạ màu đen 199k ạ"}, {"lock": False, "reply": "Dạ chuyển khoản giúp em ạ"}, {"reply": "Dạ em xem lại ạ"}):
            x = self.turn("đen", action="human", **out)
            self.assertEqual((x["keep"], x["sent"]), (False, ""), out)                                               # việc khó, có giá, có tiền: không tự nhắn
        self.assertEqual(len([p for p in self.api.posts[n:] if p[2] == "messages"]), 0)

    def test_closing_rules(self):
        """Quy định 29/12/2026: địa chỉ 2 cấp là đủ; chốt bằng đúng 1 câu; giá + phí ship không bị coi là giá lạ."""
        self.api.settings["P1"]["quick_replies"] += [{"shortcut": "GIÁ", "message": "1 túi 339k + 20k ship, 2 túi 659k miễn ship"}, {"shortcut": "chotdon1", "message": "Lên đơn 1 túi TDC05 màu nâu 339k"}]
        pc.META.clear()
        pt.data()["auto"] = ["P1"]
        pt.SEEN["P1", "c1"] = time.time() - 52
        say = "Shop xin phép lên đơn cho mình ạ. Anh/Chị mua 1 túi TDC05 màu đen. Tổng thanh toán khi nhận hàng là 359k nhé ạ ✅"
        full = {"phone": "0912345678", "address": "phường An Khánh, TP.HCM", "address_ok": True, "color": "đen", "qty": "1"}
        x = self.turn("0912345678 phường An Khánh TP.HCM, 1 túi đen", reply=say, quick="chotdon1", tag="don", order=full)
        self.assertEqual((x["hold"], x["whole"], x["order"], [p[3]["message"] for p in self.api.posts if p[2] == "messages"]), ("", False, True, [say]))
        rules = self.asked[-1]["system"][0]["text"]
        self.assertIn("chỉ cần 2 cấp", rules)
        self.assertNotIn("3 cấp", rules)
        self.assertIn("360k", self.turn("tổng bao nhiêu", reply="Dạ 360k ạ")["hold"])                               # số khác thì vẫn giữ lại

    def test_missing_info_does_not_lock_customer(self):
        pt.data()["auto"] = ["P1"]
        pt.SEEN["P1", "c1"] = time.time() - 52
        self.turn("có màu gì", action="human", lock=False)
        self.assertEqual(self.turn("ship mấy ngày", reply="Dạ shop giao toàn quốc ạ")["hold"], "")
        self.turn("tôi muốn huỷ", action="human", lock=True)
        self.assertIn("đang chờ nhân viên", self.turn("alo", reply="Dạ ạ")["hold"])

    def test_errors_do_not_burn_money(self):
        self.out = http(401, "invalid x-api-key")
        self.assertIn("Khoá Claude sai", self.tick()["error"])
        self.tick()
        self.assertEqual(len(self.asked), 1)                                                     # khoá sai thì nghỉ, không hỏi dồn dập
        pt.STATE["until"] = 0
        self.out = {"action": "reply", "reply": ""}
        self.tick()
        self.tick()
        self.assertEqual(len(self.asked), 2)                                                     # vừa lỗi thì chờ một lúc mới thử lại
        for _ in range(6):
            pt.LATER.clear()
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

    def test_resume_right_after_app_opens(self):
        """Lỗi thật 29/12/2026: mở app thì khoá Claude chưa nạp từ .env nên AI không chạy dù đang bật."""
        from scout import config
        pt.data().update(on=True, auto=["P1"])
        pt._save()
        config.env_path().write_text("ANTHROPIC_API_KEY=sk-ant-file\n", encoding="utf-8")
        with mock.patch.object(pc, "refresh", lambda **k: True), mock.patch.dict(os.environ):
            os.environ.pop("ANTHROPIC_API_KEY")
            pt.reset()
            pt.resume()
            self.assertTrue(pt.STATE["running"])
            r = pt.public({})
            self.assertEqual((r["running"], r["auto_ids"]), (True, ["P1"]))
            pt.STOP.set()                                                                        # vòng chạy chết giữa chừng → mở mục này là chạy lại
            self.assertTrue(wait(lambda: not pt.STATE["running"]))
            self.assertTrue(pt.public({})["running"])
            self.assertFalse(pt.stop()["running"])
            self.assertFalse(pt.public({})["running"])

    def test_claude_client(self):
        slept = []
        seq = [http(529, "Overloaded"), TimeoutError(), {"content": [{"type": "text", "text": " ok "}], "stop_reason": "end_turn", "usage": {}}]

        def post(body, timeout=0):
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

    def test_long_answers_are_asked_again(self):
        """Lỗi thật 29/12/2026: học xong 692 xấp thì bước cuối bị cắt giữa chừng → tự hỏi lại, cho nghĩ ít hơn."""
        got = []

        def post(body, timeout=0):
            got.append((body["output_config"]["effort"], "thinking" in body, timeout))
            return {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn" if "thinking" in body else "max_tokens", "usage": {}}
        with mock.patch.object(claude, "_post", post):
            self.assertEqual(pl.ask_ai("s", "p", effort="medium"), "ok")
            self.assertEqual(got, [("medium", False, 400), ("low", False, 400), ("low", True, 400)])
            got.clear()
            snap = {"notes": [f"g{i}" for i in range(80)], "batches": ["x"] * 80, "held": [], "stats": "", "pairs": [], "convs": 1, "ai": 1, "sig": "s", "t": time.time()}
            pl._finish(snap, "Lan")
        self.assertEqual((pl.load()["book"], len(snap["merged"])), ("ok", 3))                    # 80 → 14 → 3, lưu từng vòng

    def test_learning_uses_claude(self):
        self.out = "ghi"
        self.assertEqual(json.loads(pl.ask_ai("s", "p")), "ghi")
        self.assertEqual(self.asked[0]["messages"][0]["content"], "p")


if __name__ == "__main__":
    unittest.main()
