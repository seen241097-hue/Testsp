"""Chat Pancake: gộp mọi Page, đọc/gửi tin, gắn thẻ, AI chỉ soạn."""
import json
import os
import sys
import time
import unittest
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from scout import pancake as pk, pancake_chat as pc, pancake_learn as pl, web  # noqa: E402
from test_pancake import ACC, Base, FakePancake, conv, jwt, wait  # noqa: E402


def ago(h):
    return (datetime.now(timezone.utc) - timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%S.000000")


CUS, SHOP = {"id": "u", "name": "Khách"}, {"id": "P1", "name": "Shop", "admin_name": "Lan"}


class FakeChat(FakePancake):
    def __init__(self):
        super().__init__()
        self.convs = {"P1": [conv(1, [1], ago(1), customers=[{"id": "K1"}], last_sent_by=CUS, unread_count=2, ad_ids=["9"]),
                             conv(2, [], ago(30), customers=[{"id": "K2"}], last_sent_by=SHOP)],
                      "P2": [conv(20, [7], ago(2), customers=[{"id": "K3"}], last_sent_by=CUS, recent_phone_numbers=[])]}
        self.settings = {p: {"quick_replies": [{"shortcut": "baogiakhach", "messages": [{"message": f"Túi của {p} 259k"}]},
                                               {"shortcut": "chao", "message": "Túi đựng giày Hàn Quốc"}, {"shortcut": "coc", "message": "STK : 123 VP Bank"},
                                               {"shortcut": "TDC05", "message": "Túi TDC05 169k"}], "quick_reply_types": [{"id": 1, "text": "Nhóm mẫu"}]} for p in ("P1", "P2")}
        self.msgs = [{"id": "m2", "from": SHOP, "message": "<div>Dạ 259k<br>ạ</div>", "inserted_at": ago(1.5)},
                     {"id": "m1", "from": CUS, "original_message": "giá sao shop", "inserted_at": ago(2)},
                     {"id": "m3", "from": CUS, "original_message": "đắt thế", "inserted_at": ago(1),
                      "attachments": [{"type": "photo", "url": "https://cdn/x.jpg"}, {"type": "photo", "url": "javascript:alert(1)"}]}]
        self.posts, self.post_fail, self.hist = [], None, {}

    def urlopen(self, req, timeout=0):
        u = urllib.parse.urlparse(req.full_url)
        q = dict(urllib.parse.parse_qsl(u.query))
        parts = u.path.split("/")
        if "conversations" in parts and parts[-1] != "conversations":
            ok = q.get("access_token") == ACC or q.get("page_access_token") == jwt(parts[-4])
            if not ok:
                return self._r({"success": False, "error_code": 102})
            if req.get_method() == "POST":
                form = "json" not in req.get_header("Content-type")
                self.posts.append((parts[-4], parts[-2], parts[-1], dict(urllib.parse.parse_qsl(req.data.decode())) if form else json.loads(req.data)))
                if form == ("page_access_token" in q) or parts[-1] == ("tags" if form else "toggle_tag") or form != (u.netloc == "pancake.vn"):
                    raise urllib.error.HTTPError("https://pages.fm/", 404, "x", {}, None)              # đúng như máy thật đã báo với khoá tài khoản
                if self.post_fail:
                    raise self.post_fail
                return self._r({"success": True})
            if q.get("access_token") and parts[-1] == "messages" and not q.get("customer_id"):
                return self._r({"success": False, "message": "Thiếu mã khách hàng"})
            if parts[-1] == "tags_update_histories":
                return self._r(self.hist)
            return self._r({"messages": self.msgs if not q.get("current_count") else []})
        return super().urlopen(req, timeout)


class TestChat(Base):
    def setUp(self):
        super().setUp()
        self.api = FakeChat()
        pc.reset()
        pk.add_tokens(ACC)

    def load(self, **body):
        pc.listing({})
        self.assertTrue(wait(lambda: not pc.STATE["running"] and pc.STATE["at"]))
        return pc.listing(body)

    def test_list_merges_pages_and_filters(self):
        r = self.load()
        self.assertEqual([c["cid"] for c in r["convs"]], ["c1", "c20", "c2"])                  # mới nhất trước, lẫn cả 2 Page
        self.assertEqual(r["counts"], {"all": 3, "wait": 2, "unread": 1, "phone": 2})
        self.assertEqual((r["convs"][0]["tags"][0]["name"], r["convs"][0]["ad"], r["convs"][2]["late"]), ("Chưa chốt đơn", True, True))
        self.assertNotIn("customer_id", r["convs"][0])
        self.assertEqual([c["cid"] for c in self.load(kind="wait")["convs"]], ["c1", "c20"])
        self.assertEqual([c["cid"] for c in self.load(pages=["P2"])["convs"]], ["c20"])
        self.assertEqual([c["cid"] for c in self.load(tag="chưa chốt đơn")["convs"]], ["c1", "c20"])   # mã thẻ khác nhau, cùng tên
        self.assertEqual([c["cid"] for c in self.load(q="khach 2")["convs"]], ["c20", "c2"])
        self.assertEqual(self.api.posts, [])

    def test_one_broken_page_does_not_hide_others(self):
        self.api.fail = {"P2": 404}
        r = self.load()
        self.assertEqual(([c["cid"] for c in r["convs"]], r["errors"]), (["c1", "c2"], [{"page": "Page P2", "error": "Pancake báo lỗi 404"}]))

    def test_open_thread(self):
        self.load()
        d = pc.thread("P1", "c1")
        self.assertEqual([(m["me"], m["text"]) for m in d["msgs"]], [(False, "giá sao shop"), (True, "Dạ 259k\nạ"), (False, "đắt thế")])
        self.assertEqual([a["url"] for a in d["msgs"][2]["att"]], ["https://cdn/x.jpg"])
        self.assertEqual((d["quote"], len(d["quick"])), ("Túi của P1 259k", 4))                  # nhóm mẫu không bị tính là câu trả lời
        with self.assertRaisesRegex(pk.PancakeError, "Không thấy"):
            pc.thread("P1", "la")

    def test_send_once_and_log(self):
        self.load()
        for text, err in (("", "Chưa có"), ("x" * 2001, "dài quá"), ("Chào #{FULL_NAME}", "ký hiệu")):
            with self.assertRaisesRegex(pk.PancakeError, err):
                pc.send("P1", "c1", text)
        with self.assertRaisesRegex(pk.PancakeError, "24 giờ"):
            pc.send("P1", "c2", "alo")
        self.assertEqual(self.api.posts, [])
        pc.send("P1", "c1", " Dạ còn ạ ", by="lan", ai=True)
        with self.assertRaisesRegex(pk.PancakeError, "vừa gửi"):
            pc.send("P1", "c1", "Dạ còn ạ")
        self.assertEqual(self.api.posts, [("P1", "c1", "messages", {"action": "reply_inbox", "message": "Dạ còn ạ", "send_by_platform": "web"})])
        self.assertEqual([(x["text"], x["by"], x["ai"]) for x in pc.log()], [("Dạ còn ạ", "lan", True)])
        self.assertFalse(pc._conv("P1", "c1")["wait"])

    def test_send_failures_never_retry(self):
        self.load()
        self.api.post_fail = TimeoutError("x")
        with self.assertRaisesRegex(pk.PancakeError, "chưa rõ khách đã nhận") as cm:
            pc.send("P1", "c1", "a")
        self.assertNotIn(ACC, str(cm.exception))
        with self.assertRaisesRegex(pk.PancakeError, "vừa gửi"):                                 # chưa rõ đã gửi → chặn bấm lại ngay
            pc.send("P1", "c1", "a")
        self.api.post_fail = urllib.error.HTTPError("https://pages.fm/?access_token=" + ACC, 400, "x", {}, None)
        for _ in range(2):                                                                       # chắc chắn chưa gửi → được bấm lại
            with self.assertRaisesRegex(pk.PancakeError, "lỗi 400"):
                pc.send("P1", "c1", "b")
        self.assertEqual(len(self.api.posts), 3)
        self.assertEqual(pc.log(), [])

    def test_tags(self):
        self.load()
        r = pc.set_tag("P1", "c1", "3", True)
        self.assertEqual([t["name"] for t in r["conv"]["tags"]], ["Chưa chốt đơn", "VIP"])
        self.assertEqual([t["name"] for t in pc.set_tag("P1", "c1", "1", False)["conv"]["tags"]], ["VIP"])
        self.assertEqual([(p[2], p[3]["tag_id"], p[3]["value"], p[3]["tag[text]"], p[3]["tag[id]"]) for p in self.api.posts],
                         [("toggle_tag", "3", "1", "VIP", "3"), ("toggle_tag", "1", "0", "Chưa chốt đơn", "1")])
        with self.assertRaisesRegex(pk.PancakeError, "không có thẻ"):
            pc.set_tag("P1", "c1", "99", True)

    def test_page_token_works_too(self):
        pk.clear_tokens()
        pk.add_tokens(jwt("P1"))
        self.assertEqual([c["cid"] for c in self.load()["convs"]], ["c1", "c2"])
        self.assertEqual(len(pc.messages("P1", "c1")), 3)
        pc.set_tag("P1", "c1", "3", True)
        pc.send("P1", "c1", "a")
        self.assertEqual([p[2:] for p in self.api.posts], [("tags", {"action": "add", "tag_id": "3"}), ("messages", {"action": "reply_inbox", "message": "a"})])

    def test_page_groups(self):
        self.load()
        with self.assertRaisesRegex(pk.PancakeError, "tên nhóm"):
            pc.save_group(" ", ["P1"])
        with self.assertRaisesRegex(pk.PancakeError, "Chưa chọn Page"):
            pc.save_group("A", ["la"])
        pc.save_group("Túi da", ["P1", "P1", "la"])
        pc.save_group("tui da", ["P2", "P1"])                                                    # trùng tên → thay
        self.assertEqual(self.load()["groups"], [{"name": "tui da", "pages": ["P2", "P1"]}])
        r = self.load(pages=["P1", "la"])
        self.assertEqual(({c["pid"] for c in r["convs"]}, [(p["id"], p["wait"]) for p in r["pages"]]), ({"P1"}, [("P1", 1), ("P2", 1)]))
        self.assertEqual(pc.save_group("Tui da", None, remove=True), {"groups": []})

    def test_only_selected_pages_are_read(self):
        with mock.patch.object(pc, "_read_page") as rd:
            pc.listing({"pages": ["P2"]})
            self.assertTrue(wait(lambda: not pc.STATE["running"]))
        self.assertEqual([c.args[0] for c in rd.call_args_list], ["P2"])

    def ai(self, answer):
        seen = []

        class LLM:
            def provider(self):
                return "openai"

            def turn(self, system, msgs, tools):
                seen.append(msgs[0]["text"])
                r = answer(msgs[0]["text"]) if callable(answer) else answer
                return {"text": r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)}
        p = mock.patch("scout.assistant.assistant", lambda: mock.Mock(llm=LLM()))
        p.start()
        self.addCleanup(p.stop)
        return seen

    def test_ai_only_drafts(self):
        self.load()
        box = {}
        seen = self.ai(lambda _: box["r"])
        box["r"] = {"reply": "Dạ túi 259k, 2 túi 518k ạ", "tag": "chot", "order": {"phone": "0911111111", "address": "Hà Nội", "address_ok": False, "color": "đen", "qty": 2}}
        d = pc.draft("P1", "c1")
        self.assertEqual((d["text"], d["handoff"], d["warn"], d["tag"]), ("Dạ túi 259k, 2 túi 518k ạ", "", "", None))
        self.assertEqual(d["order"]["missing"], ["số điện thoại", "địa chỉ có xã/phường, tỉnh/thành"])         # số AI tự bịa, khách chưa nhắn → không nhận
        box["r"] = {"reply": "Dạ túi 199k ạ", "tag": "vip"}
        d = pc.draft("P1", "c1")
        self.assertEqual((d["tag"], "199k" in d["warn"]), (None, True))                          # thẻ ngoài quy định; giá lạ → nhắc
        box["r"] = {"reply": "x", "handoff": "khách muốn huỷ đơn"}
        self.assertEqual((pc.draft("P1", "c1")["text"], pc.draft("P1", "c1")["handoff"]), ("", "khách muốn huỷ đơn"))
        box["r"] = {"reply": "Anh chuyển khoản vào STK 123 ạ"}
        self.assertEqual(pc.draft("P1", "c1")["text"], "")
        box["r"] = '{"reply": "dở'
        with self.assertRaisesRegex(pk.PancakeError, "soạn lại"):
            pc.draft("P1", "c1")
        n = len(seen)
        self.api.settings = {}
        pc.META.clear()
        self.assertIn("chưa có câu trả lời nhanh", pc.draft("P1", "c1")["handoff"])
        self.assertEqual(len(seen), n)
        self.assertIn("Túi của P1 259k", seen[0])
        self.assertIn("Khách: đắt thế", seen[0])
        self.assertNotIn("VP Bank", seen[0])                                                     # không đưa tài khoản ngân hàng cho AI
        self.assertNotIn("đựng giày", seen[0])                                                   # câu chào ghi nhầm sản phẩm
        self.assertEqual(self.api.posts, [])                                                     # không tự gửi gì

    # ---- học từ nhân viên
    def shop(self, n=12):
        lan = {"id": "P1", "name": "Shop", "admin_name": "Lan Trần"}
        self.api.convs = {"P1": [conv(i, [1], ago(i / 10 + .1), customers=[{"id": f"K{i}"}]) for i in range(1, n + 1)], "P2": []}
        self.api.msgs = [
            {"id": "1", "from": CUS, "message": "túi có chống nước không shop", "inserted_at": ago(3)},
            {"id": "2", "from": {"id": "P1", "admin_name": "Botcake"}, "message": "Chào bạn", "inserted_at": ago(2.9)},
            {"id": "3", "from": lan, "message": "Dạ túi chống nước nhẹ, chị yên tâm dùng đi mưa nhỏ ạ", "inserted_at": ago(2.8)},
            {"id": "4", "from": CUS, "message": "0912 345 678\nthôn 2 xã Hoà Bình huyện A tỉnh B", "inserted_at": ago(2)},
            {"id": "5", "from": lan, "message": "Dạ em chốt 1 túi đen 259k cho chị nhé", "inserted_at": ago(1)}]
        self.api.hist = {"success": True, "data": [{"action": "add", "user_name": "Lan Trần", "tag_id": 3, "inserted_at": ago(.9)},
                                                   {"action": "add", "user_name": "Người khác", "tag_id": 1, "inserted_at": ago(.8)}]}

    def learn(self, **b):
        pl.start({"names": "Trần Lan", **b})
        self.assertTrue(wait(lambda: not pl.STATE["running"]))
        return pl.public()

    def test_learn_from_staff(self):
        self.shop()
        seen = self.ai(lambda t: "ghi chép" if t.startswith("Dưới đây") else "## Giọng nói chuyện\n- ngắn" if t.startswith("Gộp") else {"reply": "Dạ có ạ"})
        r = self.learn(limit=20)
        self.assertEqual((r["error"], r["convs"], r["book"]), ("", 12, "## Giọng nói chuyện\n- ngắn"))
        self.assertEqual(r["people"], [{"name": "Lan Trần", "convs": 12, "learn": True}])        # khớp cả khi viết ngược họ tên
        self.assertEqual((len(r["tests"]), r["tests"][0]["ai"], r["pairs"]), (2, "Dạ có ạ", 2))
        note = seen[0]
        self.assertIn("Khách: túi có chống nước không shop\nBot/người khác: Chào bạn\nNhân viên: Dạ túi chống nước nhẹ", note)
        self.assertIn("» Nhân viên gắn thẻ: VIP", note)
        for secret in ("0912", "345 678", "Hoà Bình", "Lan Trần", "Chưa chốt đơn"):               # che SĐT, địa chỉ; thẻ người khác gắn không tính
            self.assertNotIn(secret, note)
            self.assertNotIn(secret, pl._file().read_text(encoding="utf-8"))
        self.assertEqual(self.api.posts, [])                                                     # chỉ đọc
        # soạn tin dùng bản đã học + câu gần giống; câu có giá của Page khác thì không dùng
        self.assertIn("chống nước nhẹ", pl.examples("P2", "có chống nước không"))
        self.assertEqual(pl.examples("P2", "[SĐT] [ĐỊA CHỈ]"), "")
        self.load()
        seen.clear()
        pc.draft("P1", "c1")
        self.assertIn("- ngắn", seen[0])
        self.assertIn("CÂU GẦN GIỐNG", seen[0])
        self.assertEqual(pl.save_book(" sửa tay ")["book"], "sửa tay")

    def test_learn_all_and_resume(self):
        self.shop(70)                                                                            # hơn 1 trang danh sách
        self.api.convs["P1"][:0] = [conv(200 + i, [], ago(.05), type="COMMENT") for i in range(60)]  # nguyên 1 loạt bình luận mới nhất
        self.api.fail = {"P2": 404}
        self.api.convs["P1"].append(conv(99, [], ago(24 * 95)))                                  # cũ hơn 3 tháng
        seen = self.ai(lambda t: "ghi" if t.startswith("Dưới đây") else "bản mới")
        reads, real = [], pl.read_conv

        def counted(pid, page, auth, c, *a):
            reads.append(c["id"])
            if len(reads) == 20:
                pl.CANCEL.set()
            return real(pid, page, auth, c, *a)
        with mock.patch.object(pl, "read_conv", counted), mock.patch.object(pl, "MAX_AI", 30):
            r = self.learn(days=90, limit=0)
            self.assertIn("đọc tiếp", r["error"])
            first = len(reads)
            self.assertLess(first, 40)
            r = self.learn(days=90, limit=0)
            self.assertEqual((r["error"], r["convs"], len(reads)), ("", 70, 70))                 # đọc tiếp, không đọc lại
        self.assertNotIn("c99", reads)
        self.assertEqual(r["scan"], {"read": 70, "failed": 0, "ai": 30, "won": 0, "bad_pages": ["Page P2"]})
        self.assertEqual(sum(t.count("--- Đoạn") for t in seen if t.startswith("Dưới đây")), 30)
        book = next(t for t in seen if t.startswith("Gộp"))
        self.assertIn("Tổng 62 đoạn chat, 62 đoạn có số điện thoại", book)                        # thống kê trên tất cả
        self.assertIn("Thẻ VIP: gắn 62 lần, 62 lần sau khi đã có số điện thoại", book)
        self.assertEqual((r["pairs"], self.api.posts), (2, []))                                   # câu trùng chỉ giữ 1
        self.assertNotIn("0912", pl._seen_file().read_text(encoding="utf-8"))

    def test_learns_closing_from_all_pages(self):
        """Học đoạn chốt được đơn; Page khoá mới không vào được vẫn dùng phần đã đọc; không học tin AI tự gửi; quay lại được bản cũ."""
        from scout import claude, pancake_trial as pt
        pt.reset()
        self.addCleanup(pt.reset)
        self.shop(12)
        n = {"v": 0}

        def answer(t):
            if t.startswith("Gộp"):
                n["v"] += 1
                return f"## Trình tự\nbản {n['v']}: hỏi xã, huyện, tỉnh giúp em"
            return "ghi" if t.startswith("Dưới đây") else {"reply": "Dạ"}
        seen = self.ai(answer)
        self.learn(limit=0, days=30)
        self.assertFalse(pl.public()["old"])
        rows = [json.loads(x) for x in pl._seen_file().read_text(encoding="utf-8").splitlines()]
        good = next(r for r in rows if r["r"]["lines"])
        self.assertFalse(pl.won(good["r"]))
        good["k"], good["r"] = "PCU|c9", {**good["r"], "pid": "PCU", "page": "Page cũ", "lines": [*good["r"]["lines"], "» Nhân viên gắn thẻ: ĐơnchưalênData"]}
        self.assertTrue(pl.won(good["r"]))
        with pl._seen_file().open("a", encoding="utf-8") as f:
            f.write(json.dumps(good, ensure_ascii=False) + "\n")
        pt.data()["mine"] = {"P1|c0": [["x", 1]]}
        seen.clear()
        r = self.learn(limit=0, days=30)
        note = "".join(t for t in seen if t.startswith("Dưới đây"))
        self.assertIn("(Page Page cũ; CHỐT ĐƯỢC)", note)
        self.assertEqual((r["error"], r["scan"]["won"], r["old"]), ("", 1, True))
        self.assertIn("bản 2: hỏi xã, huyện, tỉnh", r["book"])                                   # lời dặn hỏi địa chỉ không bị che nhầm thành [ĐỊA CHỈ]
        self.assertIn("bản 1", pc.api("chat_learn_undo", {})["book"])
        self.assertIn("bản 2", pc.api("chat_learn_undo", {})["book"])

    def test_ai_error_resumes_without_reading_again(self):
        from scout.assistant import AssistantError
        self.shop(30)
        fail = {"on": True}

        def answer(t):
            if t.startswith("Gộp"):
                return "bản mới"
            if t.startswith("Dưới đây"):
                if fail["on"] and "Đoạn 13 " in t:
                    raise AssistantError("Gemini lỗi: khoá sai")
                return "ghi"
            return {"reply": "Dạ"}
        seen = self.ai(answer)
        reads, real = [], pl.read_conv
        with mock.patch.object(pl, "read_conv", lambda *a: reads.append(1) or real(*a)), mock.patch.object(pl, "BATCH", 1500):
            r = self.learn(limit=30)
            self.assertIn("làm tiếp", r["error"])
            self.assertEqual((r["book"], len(reads)), ("", 30))
            fail["on"] = False
            first = [t for t in seen if t.startswith("Dưới đây")][0]
            seen.clear()
            r = self.learn(limit=30)
        self.assertEqual((r["error"], r["book"], len(reads), r["convs"]), ("", "bản mới", 30, 30))
        self.assertNotIn(first, seen)                                                            # xấp đã ghi chép không hỏi AI lại
        self.assertFalse(pl._snap_file().exists())

    def test_slow_ai_gets_smaller_batches(self):
        from scout.assistant import AssistantError

        def answer(t):
            if t.count("--- Đoạn") > 2:
                raise AssistantError("Gemini lỗi: Gemini trả lời quá lâu hoặc mất mạng (The read operation timed out)")
            return "ghi " + ",".join(x.split()[0] for x in t.split("--- Đoạn ")[1:])
        self.ai(answer)
        with mock.patch.object(pl.ask_ai, "__defaults__", (8, lambda s: None, "low")):
            self.assertEqual(pl.note("".join(f"--- Đoạn {i} (Page A)\nKhách: a\n\n" for i in range(1, 6))), "ghi 1,2\n\nghi 3\n\nghi 4,5")

    def test_changing_names_rereads_only_what_changed(self):
        self.shop(6)
        other = [dict(m, **{"from": {"id": "P1", "admin_name": "Lucia Kramer"}}) if (m["from"].get("admin_name") == "Lan Trần") else m for m in self.api.msgs]
        reads, real = [], pl.read_conv

        def mixed(pid, page, auth, c, *a):                                                       # c4–c6 do Lucia trả lời
            reads.append(c["id"])
            keep, self.api.msgs = self.api.msgs, other if c["id"] in ("c4", "c5", "c6") else self.api.msgs
            try:
                return real(pid, page, auth, c, *a)
            finally:
                self.api.msgs = keep
        self.ai(lambda t: "x" if t[:4] in ("Dưới", "Gộp ") else {"reply": "Dạ"})
        with mock.patch.object(pl, "read_conv", mixed), mock.patch.object(pk, "WORKERS", 1):
            self.assertEqual(self.learn(names="Trần Lan, Lucia Kra")["convs"], 3)
            # giả bản 1.3.141: chưa ghi "staff"
            f = pl._seen_file()
            rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]
            for x in rows:
                x["r"].pop("staff")
                x["n"] = "cu"
            f.write_text("".join(json.dumps(x) + "\n" for x in rows), encoding="utf-8")
            reads.clear()
            r = self.learn(names="Trần Lan, Lucia Krame")                                        # thiếu 1 chữ cuối vẫn nhận ra
        self.assertEqual((sorted(reads), r["convs"]), (["c4", "c5", "c6"], 6))
        self.assertFalse(pl.is_staff("Lê", ["thao le"]))
        self.assertFalse(pl.is_staff("Nguyễn Quốc Hùng", ["nguyen quoc dung"]))

    def test_learn_stops_when_pancake_refuses(self):
        self.shop(70)
        self.ai("x")
        with mock.patch.object(pl, "read_conv", side_effect=pk.PancakeError("429")):
            r = self.learn(days=90, limit=0)
        self.assertIn("không cho đọc tiếp", r["error"])
        self.assertEqual(r["failed"], 48)

    def test_learn_errors_keep_old_book(self):
        self.shop(3)
        seen = self.ai("x")
        pl.save_book("bản cũ")
        with self.assertRaisesRegex(pk.PancakeError, "tên nhân viên"):
            pl.start({"names": " , "})
        r = self.learn(names="Không Có")
        self.assertIn("Lan Trần", r["error"])                                                    # gợi ý tên thật trên Pancake
        self.assertEqual((r["book"], seen), ("bản cũ", []))

    def test_mask_and_amounts(self):
        self.assertEqual(pl.mask("sđt +84 912.345.678 nhé\nSTK 1903 5566 7788\nxã A huyện B"), "sđt [SĐT] nhé\nSTK [SỐ]\nxã A huyện B")
        self.assertEqual(pl.mask("số 5 thôn Đông xã An Bình huyện B"), "[ĐỊA CHỈ]")
        self.assertEqual(pl.mask("ở huyện có ship tận xã không?"), "ở huyện có ship tận xã không?")
        self.assertEqual(pl.amounts("259k, 2 túi 519.000đ, 30 ngàn, cao 25 cm"), {259, 519, 30})


if __name__ == "__main__":
    unittest.main()
