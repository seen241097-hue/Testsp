"""Tạo Reels 2 bước (như ReelHub): xem trước lịch/thứ tự/lý do thiếu video → xếp lịch đúng kế hoạch; Lịch đăng hàng loạt."""
import sys
import unittest
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scout.facebook.poster import Poster  # noqa: E402
from scout.facebook.store import ST_APPROVED, ST_DONE, ST_ERROR, ST_FBSCHED, ST_REVIEW  # noqa: E402
from scout.util import now_vn  # noqa: E402
from tests.test_facebook import FakeWriter, make_video  # noqa: E402
from tests.test_reels import PAGES, UID, Base, FakeBrowser  # noqa: E402


class SchedFB(FakeBrowser):
    def __init__(self):
        super().__init__()
        self.sched, self.edits = [], []
        self.edit_fail = set()

    def post_reel_api(self, key, page_id, video, caption, page_token="", progress=None, schedule_ts=0):
        self.sched.append((page_id, Path(video).name, schedule_ts))
        return {"url": "u", "video_id": f"V_{page_id}_{Path(video).stem}"}

    def post_video_cta(self, *a, **k):
        return {"url": "u", "video_id": "VC"}

    def fb_video_edit(self, key, page_id, video_ids, op, schedule_ts=None, page_token=""):
        self.edits.append((op, page_id, list(video_ids), dict(schedule_ts or {})))
        return {v: ("Facebook lỗi" if v in self.edit_fail else "") for v in video_ids}


class WizardTest(Base):
    def setUp(self):
        super().setUp()
        self.st.upsert_browser_account(UID, "Anh Lê", "Lan")
        self.st.set_browser_pages(UID, PAGES + [{"id": "503", "name": "Ví Xinh", "tasks": ["CREATE_CONTENT"]}])
        self.dirs = {}
        for pid, n in (("501", 3), ("502", 2), ("503", 0)):
            d = self.tmp / "V" / pid
            d.mkdir(parents=True)
            for i in range(n):
                make_video(d, f"p{pid}_{i}.mp4", f"{pid}-{i}".encode() * 700)
            self.dirs[pid] = d
            self.st.bulk_update([pid], rights_ok=True, folder=str(d), post_type="reel")
        self.st.data["settings"].update(gap_sec=0, msg_link=False, msg_button=False, max_per_page_day=0, story=False)
        self.fb = SchedFB()
        self.p = Poster(self.st, writer=FakeWriter(), user="Lan", sleep=lambda s: None, browser=self.fb)

    def test_times_and_order(self):
        self.assertEqual(Poster.plan_times(3, "2026-12-13", ["19:00"]), ["2026-12-13 19:00"] * 3)  # 1 khung: cùng giờ
        self.assertEqual(Poster.plan_times(3, "2026-12-13", ["20:15", "18:45"]),
                         ["2026-12-13 18:45", "2026-12-13 20:15", "2026-12-14 18:45"])           # hết khung → ngày sau
        per = {"A": [1, 2], "B": [1, 2], "C": [1]}
        self.assertEqual(Poster.plan_order(per, "round"), [("A", 0), ("B", 0), ("C", 0), ("A", 1), ("B", 1)])
        self.assertEqual(Poster.plan_order(per, "page"), [("A", 0), ("A", 1), ("B", 0), ("B", 1), ("C", 0)])

    def test_preview_commit_schedule(self):
        day = (now_vn() + timedelta(days=1)).strftime("%Y-%m-%d")
        pv = self.p.plan_preview(["501", "502", "503"], 3, "sched", day, ["18:45", "19:00", "19:15"], "round")
        self.assertEqual(pv["total"], 5)
        a = {p["page_id"]: p for p in pv["pages"]}
        self.assertEqual([v["at"][11:] for v in a["501"]["videos"]], ["18:45", "19:00", "19:15"])
        self.assertEqual([v["file"] for v in a["501"]["videos"]], ["p501_0.mp4", "p501_1.mp4", "p501_2.mp4"])
        self.assertEqual([v["seq"] for v in a["501"]["videos"]], [1, 3, 5])        # so le: A1 B1 A2 B2 A3
        self.assertEqual([v["seq"] for v in a["502"]["videos"]], [2, 4])
        w = " | ".join(pv["warnings"])
        self.assertIn('"Balo Rẻ" thiếu 1 video', w)
        self.assertIn('"Ví Xinh" thiếu 3 video', w)
        self.assertIn("thư mục còn 0 video dùng được", w)
        self.assertEqual(self.st.data["queue"], [])                                   # xem trước không tạo bài
        items = [v for p in pv["pages"] for v in p["videos"]]
        # bỏ 1 video ra khỏi kế hoạch → chỉ xếp đúng những gì đã xem
        r = self.p.plan_commit([x for x in items if x["file"] != "p501_2.mp4"], "sched", "original")
        self.assertEqual(r["items"], 4)
        self.assertEqual([x[1] for x in self.fb.sched], ["p501_0.mp4", "p502_0.mp4", "p501_1.mp4", "p502_1.mp4"])  # đúng thứ tự so le
        q = {x["file"]: x for x in self.st.data["queue"]}
        self.assertEqual(q["p502_1.mp4"]["scheduled_at"], f"{day} 19:00")
        self.assertTrue(all(x["status"] == ST_FBSCHED for x in q.values()))
        # xem lại lần nữa: video đã hẹn không bị lấy lại, lý do hiện rõ
        pv2 = self.p.plan_preview(["501"], 3, "sched", day, ["18:45"], "page")
        self.assertEqual([v["file"] for v in pv2["pages"][0]["videos"]], ["p501_2.mp4"])
        self.assertIn("2 video đã có bài hẹn", " ".join(pv2["warnings"]))
        # commit lại đúng video đã có bài → bỏ qua, không đăng trùng
        r = self.p.plan_commit([items[0]], "sched", "original")
        self.assertEqual(r["items"], 0)
        self.assertIn("đã có bài", r["skipped"][0])

    def test_now_mode_order_page_first(self):
        pv = self.p.plan_preview(["501", "502"], 2, "now", order="page")
        self.assertTrue(all(v["at"] == "" for p in pv["pages"] for v in p["videos"]))
        self.p.plan_commit([v for p in pv["pages"] for v in p["videos"]], "now", "original")
        self.assertEqual([x[2] for x in self.fb.posts], ["p501_0.mp4", "p501_1.mp4", "p502_0.mp4", "p502_1.mp4"])

    def test_error_reason_and_sched_actions(self):
        day = (now_vn() + timedelta(days=2)).strftime("%Y-%m-%d")
        pv = self.p.plan_preview(["501"], 3, "sched", day, ["10:00", "11:00", "12:00"])
        self.p.plan_commit(pv["pages"][0]["videos"], "sched", "original", publish=False)   # chỉ tạo hàng chờ
        q = sorted(self.st.data["queue"], key=lambda x: x["seq"])
        self.assertEqual([x["status"] for x in q], [ST_REVIEW] * 3)
        self.st.update_item(q[0]["id"], status=ST_ERROR, error="Facebook lỗi")
        pv2 = self.p.plan_preview(["501"], 3, "now")
        self.assertIn("1 video nằm ở bài đăng lỗi", " ".join(pv2["warnings"]))
        # Huỷ lịch bài chờ duyệt có giờ hẹn → bỏ giờ
        r = self.p.sched_action([q[1]["id"]], "cancel")
        self.assertEqual(r["done"], 1)
        self.assertEqual(self.st.get_item(q[1]["id"])["scheduled_at"], "")
        # Dời lịch bài app-side 30 phút
        self.st.update_item(q[2]["id"], status=ST_APPROVED)
        self.p.sched_action([q[2]["id"]], "move", 30)
        self.assertEqual(self.st.get_item(q[2]["id"])["scheduled_at"], f"{day} 12:30")
        # bài đã hẹn trên Facebook: dời → đổi giờ trên Facebook; huỷ → xoá trên Facebook, video dùng lại được
        self.st.data["settings"]["fb_schedule"] = True
        self.p.fb_schedule_pending()
        fbq = self.st.get_item(q[2]["id"])
        self.assertEqual(fbq["status"], ST_FBSCHED)
        r = self.p.sched_action([fbq["id"]], "move", -60)
        self.assertEqual(r["done"], 1)
        self.assertEqual(self.fb.edits[-1][0], "move")
        self.assertEqual(self.st.get_item(fbq["id"])["scheduled_at"], f"{day} 11:30")
        self.fb.edit_fail = {fbq["video_id"]}
        r = self.p.sched_action([fbq["id"]], "cancel")
        self.assertEqual(r["done"], 0)
        self.assertIn("Facebook chưa huỷ được", r["notes"][0])
        self.assertEqual(self.st.get_item(fbq["id"])["status"], ST_FBSCHED)                 # lỗi → giữ nguyên
        self.fb.edit_fail = set()
        r = self.p.sched_action([fbq["id"]], "cancel")
        self.assertEqual(r["done"], 1)
        self.assertEqual((self.st.get_item(fbq["id"])["status"], self.fb.edits[-1][0]), (ST_REVIEW, "delete"))
        self.assertNotIn(fbq["fingerprint"], self.st.data["posted"])                       # video dùng lại được
        # Thử lại bài lỗi
        r = self.p.sched_action([q[0]["id"]], "retry")
        self.assertEqual(r["done"], 1)
        self.assertIn(self.st.get_item(q[0]["id"])["status"], (ST_APPROVED, ST_FBSCHED, ST_DONE, "Đang đăng"))
        # Xoá khỏi danh sách
        r = self.p.sched_action([q[1]["id"]], "remove")
        self.assertEqual(r["done"], 1)
        self.assertIsNone(self.st.get_item(q[1]["id"]))
        with self.assertRaises(ValueError):
            self.p.sched_action([q[2]["id"]], "move", 0)


if __name__ == "__main__":
    unittest.main()
