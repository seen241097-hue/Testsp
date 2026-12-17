"""Lịch đăng theo ngày: ChatGPT viết AIDA 1 lần/video, đăng mỗi video lên tất cả Page theo khung giờ."""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout.facebook.poster import Poster  # noqa: E402
from scout.facebook.store import ST_APPROVED, ST_DONE, Store  # noqa: E402
from scout.util import VN_TZ  # noqa: E402

from tests.test_facebook import make_video  # noqa: E402
from tests.test_reels import FakeBrowser  # noqa: E402


class CountingWriter:
    def __init__(self):
        self.calls = []

    def write(self, path, page, hint=""):
        self.calls.append(Path(path).name)
        self.nvar = page.get("_variants")
        st = Path(path).stem
        return {"title": f"T {st}", "caption": f"AIDA cho {st}", "hashtags": ["#tui"], "script": "Cảnh 1", "writer": "ChatGPT",
                "variants": [f"Bản 2 {st}", f"Bản 3 {st}", f"Bản 4 {st}"]}


class TestPlan(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["PRODUCT_SCOUT_DATA"] = str(self.tmp)
        from scout.util import now_vn
        self.day = now_vn().replace(hour=8, minute=30, second=0, microsecond=0)   # thư mục ngày = hôm nay
        root = self.tmp / "Video"
        self.dd = root / f"{self.day:%d-%m-%Y}"
        self.dd.mkdir(parents=True)
        for i in range(5):
            v = make_video(self.dd, f"video_{i}.mp4", f"v{i}".encode() * 900)
            os.utime(v, (1_700_000_000 + i, 1_700_000_000 + i))
        self.st = Store(self.tmp / "facebook.json")
        self.st.upsert_browser_account("U1", "Anh Lê")
        self.st.set_browser_pages("U1", [{"id": f"P{i}", "name": f"Page {i}", "source": "me"} for i in range(4)])
        self.st.bulk_update(["P0", "P1", "P2"], group="chạy ads")
        self.st.data["settings"].update(daily_on=True, daily_root=str(root), daily_rights_ok=True,
                                        max_per_page_day=5, gap_sec=0, msg_link=False)
        self.writer = CountingWriter()
        self.fb = FakeBrowser()
        self.poster = Poster(self.st, writer=self.writer, user="Lan", sleep=lambda s: None, browser=self.fb)

    def tearDown(self):
        os.environ.pop("PRODUCT_SCOUT_DATA", None)

    def test_aida_once_per_video_and_all_pages_per_slot(self):
        pl = self.poster.plan
        self.st.data["settings"]["caption_spin"] = "variants"      # cách cũ: AI viết sẵn nhiều phiên bản
        pl.update(times="08:00, 11:00, 14:00, 17:00, 20:00", targets={"all": False, "groups": ["chạy ads"]}, enabled=True)
        pl.refresh(self.day)
        self.assertEqual([v["slot"] for v in pl.data["videos"]], ["08:00", "11:00", "14:00", "17:00", "20:00"])
        self.assertEqual(pl.write_all(), 5)
        self.assertEqual(len(self.writer.calls), 5)
        pl.set_caption(pl.data["videos"][0]["fp"], "Mô tả sửa tay")
        self.assertEqual(pl.due(self.day), ["08:00"])
        n = pl.queue_slot("08:00", self.day)
        self.assertEqual(n, 3)                                          # 1 video × 3 Page của nhóm
        q = [x for x in self.st.data["queue"]]
        self.assertTrue(all(x["status"] == ST_APPROVED and x["file"] == "video_0.mp4" for x in q))
        self.assertEqual(self.writer.nvar, 3)                            # 4 phiên bản = bài chính + 3 bản khác
        heads = {x["page_id"]: x["caption"].split("\n")[0] for x in q}
        self.assertTrue(all(h in ("Mô tả sửa tay", "Bản 2 video_0", "Bản 3 video_0", "Bản 4 video_0") for h in heads.values()))
        from scout.facebook.poster import pick_variant
        g = {"title": "T", "caption": "A", "variants": ["B", "C", "D"]}
        self.assertEqual(pick_variant(g, "P1")["caption"], pick_variant(g, "P1")["caption"])     # cố định theo Page
        self.assertGreater(len({pick_variant(g, f"X{i}")["caption"] for i in range(40)}), 2)      # các Page nhận bản khác nhau
        gaps = []
        self.poster.sleep = gaps.append
        self.st.data["settings"]["gap_sec"] = 100
        self.poster.publish_approved()
        self.assertEqual(sorted(p[1] for p in self.fb.posts), ["P0", "P1", "P2"])
        self.assertTrue(len(gaps) == 2 and all(60 <= g <= 160 for g in gaps))      # chờ ngẫu nhiên quanh 100 giây
        self.assertEqual(pl.due(self.day), [])                          # khung giờ đã chạy
        later = self.day.replace(hour=20, minute=5)
        self.assertEqual(pl.due(later), ["11:00", "14:00", "17:00", "20:00"])
        self.assertEqual(pl.queue_slot("08:00", later), 0)              # chạy lại không đăng trùng cùng Page
        self.assertEqual(pl.tick(later), 12)
        self.assertEqual(len(self.writer.calls), 5)                     # không gọi ChatGPT thêm
        s = pl.summary()
        self.assertEqual((s["pages"], s["posts_per_day"]), (3, 15))

    def test_post_now_all_videos_to_every_page_with_caption_cache(self):
        self.poster.batch(["P0", "P1"], 5, caption_mode="ai", publish=True)
        posted = sorted((p[1], p[2]) for p in self.fb.posts)
        self.assertEqual(len(posted), 10)                               # 5 video lên cả 2 Page (đăng trùng)
        self.assertEqual(sorted(self.writer.calls), [f"video_{i}.mp4" for i in range(5)])   # ChatGPT 1 lần/video
        self.st.data["settings"]["daily_all_pages"] = False
        self.assertEqual(self.st.candidate_videos("P2", 5), [])         # bỏ đăng trùng → video đã dùng không lấy nữa

    def test_post_one_video_to_selected_pages(self):
        pl = self.poster.plan
        pl.update(targets={"all": False, "groups": ["chạy ads"]})
        pl.refresh()
        fp = pl.data["videos"][1]["fp"]
        self.assertEqual(pl.queue_video(fp, ["P0"]), 1)                 # thử 1 Page trước
        self.poster.publish_approved()
        self.assertEqual(self.fb.posts[-1][1], "P0")
        self.assertEqual(pl.queue_video(fp), 2)                          # rồi cả nhóm: bỏ P0 đã đăng
        self.assertTrue(all(q["file"] == "video_1.mp4" for q in self.st.data["queue"]))
        self.assertEqual(self.writer.calls, ["video_1.mp4"])            # ChatGPT 1 lần


    def test_rotation_match_basic(self):
        import random
        from scout.facebook.plan import match_rotation
        rng = random.Random(1)
        m = match_rotation(["A", "B", "C"], ["v1", "v2"], {}, rng)
        self.assertEqual(len(m), 2)                                     # ít video hơn Page → 1 Page nghỉ
        self.assertEqual(len(set(m.values())), 2)                       # không trùng video
        m = match_rotation(["A", "B"], ["v1", "v2", "v3"], {"A": ["v1", "v2"], "B": ["v3"]}, rng)
        self.assertEqual(m["A"], "v3")                                  # A chỉ còn v3 chưa đăng
        self.assertIn(m["B"], ("v1", "v2"))

    def test_rotation_17_pages_17_videos(self):
        from datetime import timedelta
        rot = self.tmp / "Xoay"
        rot.mkdir()
        for i in range(17):
            make_video(rot, f"r_{i:02d}.mp4", f"r{i}".encode() * 900)
        self.st.set_browser_pages("U1", [{"id": f"Q{i:02d}", "name": f"Trang {i}", "source": "me"} for i in range(17)])
        self.st.bulk_update([f"Q{i:02d}" for i in range(17)], group="xoay")
        self.st.data["settings"]["max_per_page_day"] = 0
        pl = self.poster.plan
        pl.update(mode="rotate", rot_folder=str(rot), times="08:00, 12:00, 19:00", targets={"all": False, "groups": ["xoay"]},
                  enabled=True)
        page_ids = {p["id"] for p in pl.target_pages()}
        self.assertEqual(len(page_ids), 17)
        seen = {pid: [] for pid in page_ids}
        for day_i in range(18):
            day = self.day + timedelta(days=day_i)
            pl.refresh(day)
            self.assertEqual(len(pl.data["videos"]), 17)
            n = pl.tick(day.replace(hour=23, minute=0))                 # mọi khung giờ đã tới
            self.assertEqual(n, 17)
            today = {}
            for q in self.st.data["queue"]:
                if q["status"] != ST_DONE:
                    today[q["page_id"]] = q["fingerprint"]
                    q["status"] = ST_DONE                               # coi như đã đăng
            self.assertEqual(set(today), page_ids)                      # mỗi Page đúng 1 bài
            self.assertEqual(len(set(today.values())), 17)              # không 2 Page cùng video trong ngày
            for pid, fp in today.items():
                seen[pid].append(fp)
            self.assertEqual(pl.tick(day.replace(hour=23, minute=30)), 0)   # chạy lại không đăng thêm
            if day_i == 0:
                s = pl.summary()
                self.assertEqual((s["mode"], s["posts_per_day"], len(s["rotation"])), ("rotate", 17, 17))
                self.assertEqual(sorted({r["slot"] for r in s["rotation"]}), ["08:00", "12:00", "19:00"])
        for pid, fps in seen.items():
            self.assertEqual(len(set(fps[:17])), 17, pid)              # 17 ngày đầu: mỗi Page đăng đủ 17 video khác nhau
        self.assertEqual(len(self.writer.calls), 17)                    # ChatGPT 1 lần/video


    def test_rotation_settings_change_midday_no_double_post(self):
        rot = self.tmp / "Xoay"
        rot.mkdir()
        for i in range(4):
            make_video(rot, f"r_{i}.mp4", f"r{i}".encode() * 900)
        pl = self.poster.plan
        pl.update(mode="rotate", rot_folder=str(rot), times="08:00, 20:00", targets={"all": False, "groups": ["chạy ads"]},
                  enabled=True)
        first = pl.tick(self.day.replace(hour=9))                       # chỉ khung 08:00 đã tới
        pl.update(times="08:00, 15:00, 20:00", targets={"all": True})  # đổi cài đặt giữa ngày (thêm P3)
        rest = pl.tick(self.day.replace(hour=23))
        self.assertEqual(first + rest, 4)                               # 4 Page, mỗi Page đúng 1 bài
        q = self.st.data["queue"]
        self.assertEqual(sorted(x["page_id"] for x in q), ["P0", "P1", "P2", "P3"])
        self.assertEqual(len({x["fingerprint"] for x in q}), 4)


if __name__ == "__main__":
    unittest.main()
