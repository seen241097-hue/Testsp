"""Trợ lý AI: Gemini gọi công cụ đọc dữ liệu → trả lời; đề xuất chỉ chạy khi Xác nhận; ChatGPT hết tiền → Gemini.
Tin nhắn khách: đọc, AI soạn, gửi; tự trả lời chỉ khi bật, trong 24h, tối đa 3 tin/khách/ngày, không trả lời lại tin đã xử lý."""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scout import assistant as asm  # noqa: E402
from scout import inbox as ibm  # noqa: E402
from scout.agents.openai_client import OpenAIChat  # noqa: E402
from scout.facebook.poster import Poster  # noqa: E402
from scout.facebook.store import ST_DONE, ST_ERROR  # noqa: E402
from scout.util import now_vn  # noqa: E402
from tests.test_facebook import FakeWriter, make_video  # noqa: E402
from tests.test_reels import PAGES, UID, Base  # noqa: E402
from tests.test_wizard import SchedFB  # noqa: E402


class FakeGemini:
    """Lượt 1: gọi công cụ theo kịch bản; lượt sau: trả lời bằng chữ dựa trên kết quả công cụ."""

    def __init__(self, plan):
        self.plan = list(plan)
        self.bodies = []

    def __call__(self, url, body, key, timeout=120):
        self.bodies.append(body)
        step = self.plan.pop(0) if self.plan else {"text": "Xong."}
        if callable(step):
            step = step(body)
        if "call" in step:
            name, args = step["call"]
            return 200, {"candidates": [{"content": {"parts": [{"functionCall": {"name": name, "args": args},
                                                               "thoughtSignature": "sig123"}]}}]}
        return 200, {"candidates": [{"content": {"parts": [{"text": step["text"]}]}}]}


class AssistantTest(Base):
    def setUp(self):
        super().setUp()
        self.old = {k: os.environ.get(k) for k in ("OPENAI_API_KEY", "GEMINI_API_KEY", "ASSIST_AI")}
        os.environ["GEMINI_API_KEY"] = "g"
        os.environ.pop("OPENAI_API_KEY", None)
        os.environ.pop("ASSIST_AI", None)
        self.st.upsert_browser_account(UID, "Anh Lê", "Lan")
        self.st.set_browser_pages(UID, PAGES)
        for pid in ("501", "502"):
            d = self.tmp / "V" / pid
            d.mkdir(parents=True)
            for i in range(2):
                make_video(d, f"v{pid}_{i}.mp4", f"{pid}{i}".encode() * 800)
            self.st.bulk_update([pid], rights_ok=True, folder=str(d), post_type="reel", group="chạy ads")
        self.st.data["settings"].update(gap_sec=0, msg_link=False, msg_button=False, story=False, max_per_page_day=0)
        y = (now_vn() - timedelta(days=1)).strftime("%Y-%m-%d")
        it = self.st.add_queue("502", self.tmp / "V" / "502" / "old.mp4", "fpo", "Lan")
        self.st.update_item(it["id"], status=ST_ERROR, error="Facebook từ chối: (#10) Permission Denied", scheduled_at=f"{y} 19:00")
        it2 = self.st.add_queue("501", self.tmp / "V" / "501" / "ok.mp4", "fpk", "Lan")
        self.st.update_item(it2["id"], status=ST_DONE, posted_at=f"{y} 20:00:00")
        self.fb = SchedFB()
        self.poster = Poster(self.st, writer=FakeWriter(), user="Lan", sleep=lambda s: None, browser=self.fb)
        self.tools = asm.Tools(lambda: self.st, lambda: self.poster)

    def tearDown(self):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def mk(self, plan, oai=None):
        g = FakeGemini(plan)
        a = asm.Assistant(self.tmp / "assistant.json", llm=asm.LLM(gemini_post=g, openai_chat=oai, sleep=lambda s: None),
                          tools=self.tools)
        return a, g

    def test_data_question_uses_tool(self):
        def answer(body):
            res = body["contents"][-1]["parts"][0]["functionResponse"]["response"]["result"]
            self.assertEqual(res["page_co_bai_loi"], ["Balo Rẻ"])
            self.assertEqual(res["theo_trang_thai"], {"Lỗi": 1, "Đã đăng": 1})
            # gửi lại đúng phần AI trả (kèm thoughtSignature – Gemini 3 bắt buộc)
            self.assertEqual(body["contents"][-2]["parts"][0]["thoughtSignature"], "sig123")
            return {"text": "Hôm qua **Balo Rẻ** bị lỗi:\n- (#10) Permission Denied"}
        a, g = self.mk([{"call": ("tong_quan_ngay", {"ngay": "hôm qua"})}, answer])
        r = a.ask("", "Hôm qua Page nào đăng lỗi?")
        self.assertEqual([m["role"] for m in r["new"]], ["assistant"])
        self.assertIn("Balo Rẻ", r["new"][0]["text"])
        self.assertEqual(r["by"], "Gemini")
        self.assertIn("tong_quan_ngay", json.dumps(g.bodies[0]["tools"]))
        t = a.get(r["id"])
        self.assertEqual([m["role"] for m in t["msgs"]], ["user", "assistant"])
        # hỏi tiếp trong cùng cuộc trò chuyện → gửi kèm lịch sử
        a2, g2 = a, g
        g.plan = [{"text": "Bạn bấm Thử lại ở Lịch đăng."}]
        a.ask(r["id"], "Sửa sao?")
        self.assertEqual(g.bodies[-1]["contents"][0]["parts"][0]["text"], "Hôm qua Page nào đăng lỗi?")
        self.assertEqual(len(a.threads()), 1)

    def test_plan_proposal_needs_confirm(self):
        day = (now_vn() + timedelta(days=1)).strftime("%d/%m")
        a, g = self.mk([{"call": ("de_xuat_xep_lich", {"nhom": "chạy ads", "so_video_moi_page": 1, "ngay": day, "khung_gio": "19h, 20:30"})},
                        {"text": "Mình đã tạo đề xuất, anh bấm Xác nhận nhé."}])
        r = a.ask("", "Lên lịch 1 video mỗi page nhóm chạy ads 19h và 20h30 ngày mai")
        card = next(m["card"] for m in r["new"] if m["role"] == "card")
        self.assertEqual(card["title"], "Xếp lịch 2 Reels")
        self.assertTrue(any("19:00" in ln for ln in card["lines"]))
        self.assertEqual([q for q in self.st.data["queue"] if q["file"].startswith("v")], [])   # chưa xác nhận → chưa có gì
        out = self.tools.confirm(card["id"])
        self.assertTrue(out["ok"])
        for _ in range(100):
            if len(self.fb.sched) == 2:
                break
            time.sleep(0.05)
        self.assertEqual(len(self.fb.sched), 2)
        with self.assertRaises(asm.AssistantError):                    # đề xuất chỉ chạy 1 lần
            self.tools.confirm(card["id"])

    def test_retry_proposal_and_page_list(self):
        res = self.tools.run("de_xuat_thu_lai_bai_loi", {"ngay": "hôm qua"})
        self.assertEqual(res["de_xuat"]["title"], "Thử lại 1 bài lỗi")
        out = self.tools.confirm(res["de_xuat"]["id"])
        self.assertIn("1 bài", out["msg"])
        pl = self.tools.run("danh_sach_page", {"nhom": "chạy ads"})
        self.assertEqual(pl["so_page"], 2)
        self.assertEqual({p["video_moi"] for p in pl["pages"]}, {2})
        self.assertEqual(self.tools.run("danh_sach_nhom", {})["nhom"], [{"ten": "chạy ads", "so_page": 2}])
        self.assertIn("loi", self.tools.run("khong_co", {}))

    def test_openai_out_of_credit_switches_to_gemini(self):
        os.environ["OPENAI_API_KEY"] = "sk-x"
        calls = []

        def t(url, headers, body):
            calls.append(body)
            return 429, {"error": {"message": "You have no credits remaining."}}
        a, g = self.mk([{"text": "Chào anh!"}], oai=OpenAIChat(api_key="sk-x", transport=t, sleep=lambda s: None))
        r = a.ask("", "chào")
        self.assertEqual(r["new"][0]["text"], "Chào anh!")
        self.assertEqual(r["new"][0]["by"], "Gemini")
        self.assertEqual(len(calls), 1)
        self.assertIn("đang dùng Gemini", r["by"])

    def test_openai_tool_roundtrip(self):
        os.environ["OPENAI_API_KEY"] = "sk-x"
        seen = []

        def t(url, headers, body):
            seen.append(body)
            if len(seen) == 1:
                self.assertEqual(body["reasoning_effort"], "low")
                return 200, {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "danh_sach_nhom", "arguments": "{}"}}]}}]}
            self.assertEqual(body["messages"][-1]["role"], "tool")
            self.assertIn("chạy ads", body["messages"][-1]["content"])
            return 200, {"choices": [{"message": {"role": "assistant", "content": "Có 1 nhóm: chạy ads (2 Page)."}}]}
        a, _ = self.mk([], oai=OpenAIChat(api_key="sk-x", transport=t, sleep=lambda s: None))
        r = a.ask("", "Có những nhóm nào?")
        self.assertEqual(r["new"][-1]["text"], "Có 1 nhóm: chạy ads (2 Page).")
        self.assertEqual(r["by"], "ChatGPT")


class FakeInboxBrowser:
    def __init__(self, convs):
        self.convs, self.sent = convs, []

    def fb_inbox(self, key, page_id, limit=25, page_token=""):
        return json.loads(json.dumps(self.convs))

    def fb_send_message(self, key, page_id, psid, text, page_token=""):
        self.sent.append((page_id, psid, text))
        return {"message_id": "m"}


class InboxTest(Base):
    def setUp(self):
        super().setUp()
        self.st.upsert_browser_account(UID, "Anh Lê", "Lan")
        self.st.set_browser_pages(UID, PAGES)
        now = datetime.now(timezone.utc)
        iso = lambda d: (now - d).strftime("%Y-%m-%dT%H:%M:%S+0000")  # noqa: E731
        self.br = FakeInboxBrowser([
            {"id": "c1", "updated": iso(timedelta(minutes=5)), "unread": 1, "name": "Lan Anh", "psid": "p1",
             "messages": [{"id": "a1", "text": "Túi này giá bao nhiêu shop?", "from_page": False, "at": iso(timedelta(minutes=5))}]},
            {"id": "c2", "updated": iso(timedelta(hours=30)), "unread": 1, "name": "Cũ", "psid": "p2",
             "messages": [{"id": "b1", "text": "còn hàng ko", "from_page": False, "at": iso(timedelta(hours=30))}]},
            {"id": "c3", "updated": iso(timedelta(minutes=9)), "unread": 0, "name": "Đã trả lời", "psid": "p3",
             "messages": [{"id": "d1", "text": "ok", "from_page": False, "at": iso(timedelta(minutes=10))},
                          {"id": "d2", "text": "Dạ shop gửi ạ", "from_page": True, "at": iso(timedelta(minutes=9))}]}])

        class FakeA:
            calls = []

            def draft_reply(self, conv, page_name, kb=""):
                FakeA.calls.append((conv["id"], page_name, kb))
                return "Dạ bạn ơi, mẫu này shop báo giá ngay ạ!"
        self.A = FakeA()
        self.ib = ibm.Inbox(self.tmp / "inbox.json", lambda: self.st, lambda: self.br, lambda: self.A, sleep=lambda s: None)

    def test_list_draft_send(self):
        convs = self.ib.conversations("501")
        self.assertEqual(len(convs), 3)
        self.ib.set_page("501", kb="Túi đeo chéo 189k")
        self.assertEqual(self.ib.draft("501", "c1"), "Dạ bạn ơi, mẫu này shop báo giá ngay ạ!")
        self.assertEqual(self.A.calls[-1], ("c1", "AUDI SHOP - Chuyên Túi", "Túi đeo chéo 189k"))
        self.ib.send("501", "p1", "Dạ 189k ạ", by="Lan")
        self.assertEqual(self.br.sent, [("501", "p1", "Dạ 189k ạ")])
        self.assertEqual(self.ib.data["log"][-1]["by"], "Lan")
        with self.assertRaises(ibm.InboxError):
            self.ib.send("501", "p1", "  ")

    def test_auto_reply_rules(self):
        self.assertEqual(self.ib.auto_once(), 0)                       # chưa bật → không gửi gì
        self.assertEqual(self.br.sent, [])
        self.ib.set_page("501", auto=True)
        self.assertEqual(self.ib.auto_once(), 1)                       # chỉ c1: c2 quá 24h, c3 shop đã trả lời
        self.assertEqual(self.br.sent[0][1], "p1")
        self.assertTrue(self.ib.data["log"][-1]["auto"])
        self.assertEqual(self.ib.auto_once(), 0)                       # tin đã xử lý → không trả lời lại
        for i in range(5):                                             # khách nhắn tiếp: tối đa 3 tin tự động/ngày
            self.br.convs[0]["messages"].append({"id": f"a{i + 2}", "text": "?", "from_page": False,
                                                 "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000")})
            self.ib.auto_once()
        self.assertEqual(len(self.br.sent), 3)


if __name__ == "__main__":
    import unittest
    unittest.main()
