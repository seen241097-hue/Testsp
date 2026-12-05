"""2 agent ChatGPT: vòng gọi công cụ, ghi nhớ, giới hạn an toàn trong code, lịch chạy, báo cáo tab AGENT."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout.agents.core import Agent, Tool, parse_times  # noqa: E402
from scout.agents.openai_client import OpenAIChat, OpenAIError  # noqa: E402
from scout.agents.poster_agent import PosterAgent  # noqa: E402
from scout.agents.search_agent import SearchAgent  # noqa: E402
from scout.facebook import service  # noqa: E402
from scout.facebook.graph import Graph  # noqa: E402
from scout.facebook.poster import Poster  # noqa: E402
from scout.facebook.store import ST_DONE, Store  # noqa: E402
from scout.util import VN_TZ, fmt_vn, now_vn  # noqa: E402

from tests.test_facebook import FakeGraph, FakeWriter, make_video  # noqa: E402


def call(name, **args):
    return {"id": f"c_{name}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class ScriptLLM:
    """Giả lập ChatGPT: trả lần lượt các message định sẵn, ghi lại những gì được gửi."""
    def __init__(self, script):
        self.script = list(script)
        self.sent = []
        self.model = "fake"

    def available(self):
        return True

    def chat(self, messages, tools=None):
        self.sent.append(([dict(m) for m in messages], tools))
        step = self.script.pop(0)
        if isinstance(step, list):
            return {"role": "assistant", "content": None, "tool_calls": step}
        return {"role": "assistant", "content": step}


class TestOpenAIClient(unittest.TestCase):
    def test_model_fallback_and_errors(self):
        seen = []

        def transport(url, headers, body):
            seen.append(body["model"])
            assert headers["Authorization"] == "Bearer sk-test"
            if body["model"] == "gpt-x":
                return 404, {"error": {"message": "The model `gpt-x` does not exist", "code": "model_not_found"}}
            return 200, {"choices": [{"message": {"role": "assistant", "content": "Xin chào"}}]}
        c = OpenAIChat("sk-test", "gpt-x", transport=transport, sleep=lambda s: None)
        self.assertEqual(c.chat([{"role": "user", "content": "hi"}])["content"], "Xin chào")
        self.assertEqual(seen, ["gpt-x", "gpt-5.4-mini"])
        self.assertEqual(c.model, "gpt-5.4-mini")

        c2 = OpenAIChat("sk-bad", transport=lambda u, h, b: (401, {"error": {"message": "Incorrect API key"}}))
        with self.assertRaises(OpenAIError) as cm:
            c2.chat([])
        self.assertIn("Khóa OpenAI sai", str(cm.exception))
        c3 = OpenAIChat("sk-x", transport=lambda u, h, b: (429, {"error": {"message": "You exceeded your current quota"}}))
        with self.assertRaises(OpenAIError) as cm:
            c3.chat([])
        self.assertIn("Billing", str(cm.exception))
        with self.assertRaises(OpenAIError):
            OpenAIChat("").chat([])

    def test_parse_times(self):
        self.assertEqual(parse_times("9:00, 20:30;25:00, x"), ["09:00", "20:30"])


class EchoAgent(Agent):
    id = "echo"
    name = "Agent thử"
    default_settings = {"enabled": True}

    def tools(self):
        return [Tool("cong", "cộng", {"a": {"type": "integer"}, "b": {"type": "integer"}}, lambda a, b: {"tong": a + b}),
                Tool("hong", "lỗi", {}, lambda: 1 / 0)]


class TestCore(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_tool_loop_memory_and_report(self):
        llm = ScriptLLM([[call("cong", a=2, b=3), call("hong")], [call("ghi_nho", noi_dung="Luôn xưng shop")], "Tổng là 5"])
        rows = []
        ag = EchoAgent(llm=llm, path=self.tmp / "echo.json", reporter=rows.append, user="Lan")
        self.assertEqual(ag.chat("2 cộng 3?"), "Tổng là 5")
        msgs = llm.sent[1][0]
        tool_msgs = [m for m in msgs if m["role"] == "tool"]
        self.assertEqual(json.loads(tool_msgs[0]["content"]), {"tong": 5})
        self.assertIn("ZeroDivisionError", tool_msgs[1]["content"])        # lỗi công cụ trả về cho AI, không làm sập
        self.assertEqual(ag.state["notes"], ["Luôn xưng shop"])
        self.assertEqual(rows[0]["Agent"], "Agent thử")
        self.assertEqual(rows[0]["Số thao tác"], 3)
        # Ghi nhớ được đưa vào lời nhắc hệ thống ở lần sau, và trạng thái được lưu ra file
        ag2 = EchoAgent(llm=ScriptLLM(["ok"]), path=self.tmp / "echo.json")
        ag2.chat("hi")
        self.assertIn("1. Luôn xưng shop", ag2.llm.sent[0][0][0]["content"])
        self.assertEqual([m["role"] for m in ag2.llm.sent[0][0]][-3:], ["user", "assistant", "user"])

    def test_tick_runs_each_slot_once(self):
        class Timed(EchoAgent):
            def due(self, now=None):
                return "2026-12-05|08:00"
        ag = Timed(llm=ScriptLLM(["Đã xong"]), path=self.tmp / "t.json")
        self.assertTrue(ag.tick())
        self.assertFalse(ag.tick())                      # cùng mã chu kỳ → không chạy lại
        self.assertIn("Báo cáo chu kỳ", ag.state["chat"][-1]["content"])


class TestPosterAgent(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["PRODUCT_SCOUT_DATA"] = str(self.tmp)
        self.vdir = self.tmp / "videos"
        (self.vdir / "Tui").mkdir(parents=True)
        for i in range(3):
            v = make_video(self.vdir, f"video_{i}.mp4", f"video-{i}".encode() * 1000)
            os.utime(v, (1_700_000_000 + i, 1_700_000_000 + i))
        service._store, service._poster = Store(self.tmp / "facebook.json"), None
        self.g = FakeGraph()
        service.connect_account("APPID", "SECRET", "SHORT", graph=Graph(self.g))
        self.poster = Poster(service.store(), Graph(self.g), writer=FakeWriter(), user="Lan", sleep=lambda s: None)

    def tearDown(self):
        os.environ.pop("PRODUCT_SCOUT_DATA", None)
        service._store, service._poster = None, None

    def agent(self, script, **settings):
        ag = PosterAgent(poster_factory=lambda: self.poster, folder_stats=service.folder_stats, llm=ScriptLLM(script),
                         path=self.tmp / "agent_post.json")
        ag.update_settings(active_from="00:00", active_to="23:59", **settings)
        return ag

    def tools(self, ag):
        return {k: t.fn for k, t in ag._tools.items()}

    def test_cannot_post_without_human_rights_confirmation(self):
        ag = self.agent([])
        t = self.tools(ag)
        r = t["cai_dat_page"](page_id="111", thu_muc=str(self.vdir))
        self.assertIn("tick lại", r["ghi_chu"])
        self.assertFalse(service.store().data["pages"]["111"]["rights_ok"])
        self.assertNotIn("rights_ok", ag._tools["cai_dat_page"].params)
        self.assertEqual(ag.precheck(), "chưa Page nào có thư mục nguồn đã xác nhận quyền đăng")
        with self.assertRaises(PermissionError):
            t["chuan_bi_bai"](page_id="111")

    def test_full_cycle_posts_within_daily_cap(self):
        service.store().update_page("111", folder=str(self.vdir), rights_ok=True)
        ag = self.agent([], max_posts_per_page_day=1, min_gap_min=0)
        t = self.tools(ag)
        ov = t["tong_quan"]()
        p = next(x for x in ov["pages"] if x["page_id"] == "111")
        self.assertEqual((p["so_video_trong_thu_muc"], p["da_dang_hom_nay"]), (3, 0))
        self.assertEqual(ov["tai_khoan"][0]["token_con_ngay"] > 50, True)
        bai = t["chuan_bi_bai"](page_id="111", so_luong=2)["bai"]
        self.assertEqual(len(bai), 2)
        t["sua_bai"](item_id=bai[0]["item_id"], noi_dung="Nội dung mới 📩 https://m.me/tuixinhshop")
        self.assertEqual(t["duyet_bai"](item_id=bai[0]["item_id"])["ok"], True)
        r = t["dang_bai"](item_id=bai[0]["item_id"])
        self.assertTrue(r["ok"])
        self.assertIn("facebook.com", r["link"])
        r2 = t["dang_bai"](item_id=bai[1]["item_id"])          # vượt chỉ tiêu 1 bài/ngày → code chặn
        self.assertIn("đủ chỉ tiêu", r2["loi"])
        self.assertEqual(ag.precheck(), "mọi Page đã đủ chỉ tiêu hôm nay")
        ag.update_settings(max_posts_per_page_day=5, min_gap_min=60)
        self.assertIn("cần cách ít nhất 60 phút", t["dang_bai"](item_id=bai[1]["item_id"])["loi"])
        ag.update_settings(allow_publish=False)
        self.assertIn("tắt quyền tự đăng", t["dang_bai"](item_id=bai[1]["item_id"])["loi"])

    def test_browse_folders_readonly(self):
        ag = self.agent([])
        r = self.tools(ag)["xem_thu_muc"](duong_dan=str(self.vdir))
        self.assertEqual(r["so_mp4_o_day"], 3)
        self.assertEqual(r["thu_muc_con"][0]["ten"], "Tui")
        self.assertIn("loi", self.tools(ag)["xem_thu_muc"](duong_dan=str(self.tmp / "khong_co")))

    def test_schedule_window(self):
        ag = self.agent([], interval_min=30)
        ag.update_settings(active_from="07:00", active_to="22:00")
        self.assertIsNone(ag.due(datetime(2026, 12, 5, 6, 30, tzinfo=VN_TZ)))
        k1 = ag.due(datetime(2026, 12, 5, 9, 5, tzinfo=VN_TZ))
        self.assertEqual(k1, ag.due(datetime(2026, 12, 5, 9, 29, tzinfo=VN_TZ)))
        self.assertNotEqual(k1, ag.due(datetime(2026, 12, 5, 9, 31, tzinfo=VN_TZ)))

    def test_cycle_with_llm(self):
        service.store().update_page("111", folder=str(self.vdir), rights_ok=True)
        script = [[call("tong_quan")], [call("chuan_bi_bai", page_id="111", so_luong=1)]]
        ag = self.agent(script, min_gap_min=0)
        item_id = None

        def after_prepare(messages, tools=None):
            nonlocal item_id
            item_id = next(q["id"] for q in service.store().data["queue"])
            return {"role": "assistant", "content": None,
                    "tool_calls": [call("duyet_bai", item_id=item_id), call("dang_bai", item_id=item_id)]}
        orig = ag.llm.chat
        seq = iter([orig, orig, after_prepare, lambda m, t=None: {"role": "assistant", "content": "Đã đăng 1 bài lên Túi Xinh Shop"}])
        ag.llm.chat = lambda m, t=None: next(seq)(m, t)
        rows = []
        ag.reporter = rows.append
        self.assertEqual(ag.run_cycle(), "Đã đăng 1 bài lên Túi Xinh Shop")
        self.assertEqual(service.store().get_item(item_id)["status"], ST_DONE)
        self.assertEqual(rows[0]["Loại"], "Tự động")


class TestSearchAgent(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.calls = []

    def agent(self, **settings):
        def run_products(params):
            self.calls.append(params)
            return {"videos": 40, "products": 2, "location": "Google Sheets", "seen_skipped": ["Túi cũ"],
                    "top": [{"name": "Túi đeo chéo mini", "status": "Ưu tiên test", "score": 82, "landed": 61000,
                             "price": 159000, "cpa": 38000, "reason": "Nhiều view, lãi tốt"}],
                    "errors": [{"source": "Shopee", "detail": "hết tín dụng"}]}
        ag = SearchAgent(run_products=run_products, run_videos=lambda k, p, d: [{"url": "u1", "views": 5, "platform": "douyin"},
                                                                               {"url": "u2", "views": 900, "platform": "tiktok_vn"}],
                         history=lambda: {"p1": {"name": "Túi cũ", "last_seen": "2026-12-01 08:00", "sourced": False}},
                         conditions=lambda: {"price_max": 100}, llm=ScriptLLM([]), path=self.tmp / "s.json")
        ag.update_settings(**settings)
        return ag

    def test_budget_and_digest(self):
        ag = self.agent(max_runs_per_day=2, keywords_per_run=2, max_products=5, topics="túi xách")
        t = {k: v.fn for k, v in ag._tools.items()}
        r = t["tim_san_pham"](tu_khoa=["túi đeo chéo", "túi tote", "ví nữ"], so_san_pham=50)
        self.assertEqual(self.calls[0]["keywords"], ["túi đeo chéo", "túi tote"])       # cắt theo giới hạn từ khóa
        self.assertEqual(self.calls[0]["max_products"], 5)                              # không vượt giới hạn sản phẩm
        self.assertEqual(r["san_pham"][0]["status"], "Ưu tiên test")
        self.assertEqual(r["loi"], ["Shopee: hết tín dụng"])
        v = t["tim_video"](tu_khoa="túi mini")
        self.assertEqual(v["video"][0]["link"], "u2")                                   # sắp theo lượt xem
        self.assertIn("hết 2 lượt", t["bo_sung_link_1688"]()["loi"])
        self.assertEqual(ag.precheck(), "đã dùng hết số lượt tìm hôm nay")
        h = t["lich_su"]()
        self.assertEqual(h["san_pham_gan_day"][0]["ten"], "Túi cũ")
        self.assertEqual([k["tu_khoa"] for k in h["tu_khoa_agent_da_chay"]], ["túi đeo chéo", "túi tote", "túi mini"])

    def test_needs_topics_and_daily_times(self):
        ag = self.agent(times="08:00, 14:00")
        self.assertIn("chưa đặt chủ đề", ag.precheck())
        self.assertIsNone(ag.due(datetime(2026, 12, 5, 7, 59, tzinfo=VN_TZ)))
        self.assertEqual(ag.due(datetime(2026, 12, 5, 9, 0, tzinfo=VN_TZ)), "2026-12-05|08:00")
        self.assertEqual(ag.due(datetime(2026, 12, 5, 15, 0, tzinfo=VN_TZ)), "2026-12-05|14:00")


if __name__ == "__main__":
    unittest.main()
