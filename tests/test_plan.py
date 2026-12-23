"""Lịch đăng theo ngày: ChatGPT viết AIDA 1 lần/video, đăng mỗi video lên tất cả Page theo khung giờ."""
import os
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout.facebook.poster import Poster  # noqa: E402
from scout.facebook.store import ST_APPROVED, ST_DONE, ST_FBSCHED, ST_POSTING, Store  # noqa: E402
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

    def _rot_setup(self, n_videos, n_pages=17):
        rot = self.tmp / "Xoay"
        rot.mkdir()
        for i in range(n_videos):
            make_video(rot, f"r_{i:02d}.mp4", f"r{i}".encode() * 900)
        self.st.set_browser_pages("U1", [{"id": f"Q{i:02d}", "name": f"Trang {i}", "source": "me"} for i in range(n_pages)])
        self.st.bulk_update([f"Q{i:02d}" for i in range(n_pages)], group="xoay")
        self.st.data["settings"]["max_per_page_day"] = 0
        self.poster.publish_approved = lambda *a, **k: 0                # luồng đăng nền không đổi trạng thái giữa lúc đếm
        return rot

    def _run_days(self, pl, days):
        from datetime import timedelta
        out = []
        for day_i in range(days):
            day = self.day + timedelta(days=day_i)
            pl.refresh(day)
            n = pl.tick(day.replace(hour=23, minute=59))                # mọi giờ đã tới
            times = {(pid, e["j"]): e["time"] for pid, es in pl.rotation(day).items() for e in es}
            today = []
            for q in self.st.data["queue"]:
                if q["status"] != ST_DONE:
                    today.append((q["page_id"], q["fingerprint"]))
                    q["status"] = ST_DONE                               # coi như đã đăng
            self.assertEqual(n, len(today))
            self.assertEqual(pl.tick(day.replace(hour=23, minute=59)), 0)   # chạy lại không đăng thêm
            out.append((today, times))
        return out

    def test_rotation_17_pages_34_videos_2_per_day_random_times(self):
        rot = self._rot_setup(34)
        pl = self.poster.plan
        pl.update(mode="rotate", rot_folder=str(rot), rot_from="08:00", rot_to="22:00", rot_per_page=2,
                  targets={"all": False, "groups": ["xoay"]}, enabled=True)
        self.assertEqual(pl.tick(self.day.replace(hour=7, minute=59)), 0)    # chưa tới khoảng giờ
        page_ids = {p["id"] for p in pl.target_pages()}
        seen = {pid: [] for pid in page_ids}
        all_times = set()
        for today, times in self._run_days(pl, 18):
            self.assertEqual(len(today), 34)                            # 17 Page × 2
            per_page = {}
            for pid, fp in today:
                per_page.setdefault(pid, []).append(fp)
                seen[pid].append(fp)
            self.assertEqual(set(per_page), page_ids)
            self.assertTrue(all(len(v) == 2 for v in per_page.values()))
            self.assertEqual(len({fp for _, fp in today}), 34)          # đủ 34 video → không bài nào trùng trong ngày
            for pid in page_ids:
                t0, t1 = times[(pid, 0)], times[(pid, 1)]
                self.assertTrue("08:00" <= t0 < "15:00" <= t1 < "22:00", (t0, t1))   # lượt 1 nửa đầu, lượt 2 nửa sau
                all_times.add(t0)
        self.assertGreater(len(all_times), 60)                          # giờ đăng thay đổi ngẫu nhiên mỗi ngày
        for pid, fps in seen.items():
            self.assertEqual(len(set(fps[:34])), 34, pid)               # 17 ngày đầu: mỗi Page đăng đủ 34 video khác nhau
        s = pl.summary()
        self.assertEqual((s["mode"], s["rot_per_page"], s["rot_need"], s["rot_dup"]), ("rotate", 2, 34, 0))
        self.assertEqual(len(self.writer.calls), 34)                    # ChatGPT 1 lần/video

    def test_rotation_fewer_videos_no_dup_within_round(self):
        rot = self._rot_setup(17)
        pl = self.poster.plan
        pl.update(mode="rotate", rot_folder=str(rot), rot_per_page=2, targets={"all": False, "groups": ["xoay"]},
                  enabled=True)
        for today, times in self._run_days(pl, 3):
            self.assertEqual(len(today), 34)
            per_page = {}
            for pid, fp in today:
                per_page.setdefault(pid, []).append(fp)
            self.assertTrue(all(len(set(v)) == 2 for v in per_page.values()))   # 2 video khác nhau mỗi Page
            assign = pl.rotation()
            for j in (0, 1):
                fps = [e["fp"] for es in assign.values() for e in es if e["j"] == j]
                self.assertEqual(len(fps), len(set(fps)))              # trong cùng lượt không trùng

    def test_rotation_17_pages_17_videos(self):
        rot = self._rot_setup(17)
        pl = self.poster.plan
        pl.update(mode="rotate", rot_folder=str(rot), targets={"all": False, "groups": ["xoay"]}, enabled=True)
        seen = {}
        for today, _ in self._run_days(pl, 18):
            self.assertEqual(len(today), 17)
            self.assertEqual(len({fp for _, fp in today}), 17)          # không 2 Page cùng video trong ngày
            for pid, fp in today:
                seen.setdefault(pid, []).append(fp)
        self.assertTrue(all(len(set(v[:17])) == 17 for v in seen.values()))

    def test_rotation_settings_change_midday_no_double_post(self):
        rot = self.tmp / "Xoay"
        rot.mkdir()
        for i in range(8):
            make_video(rot, f"r_{i}.mp4", f"r{i}".encode() * 900)
        pl = self.poster.plan
        pl.update(mode="rotate", rot_folder=str(rot), rot_from="08:00", rot_to="20:00", rot_per_page=2,
                  targets={"all": False, "groups": ["chạy ads"]}, enabled=True)
        first = pl.tick(self.day.replace(hour=13))                      # khoảng nửa số bài đã tới giờ
        pl.update(rot_from="09:00", rot_to="21:00", targets={"all": True})   # đổi cài đặt giữa ngày (thêm P3)
        rest = pl.tick(self.day.replace(hour=23))
        self.assertEqual(first + rest, 8)                               # 4 Page × 2, không Page nào bị đăng thừa
        q = self.st.data["queue"]
        self.assertEqual(sorted(x["page_id"] for x in q), ["P0", "P0", "P1", "P1", "P2", "P2", "P3", "P3"])
        self.assertEqual(len({x["fingerprint"] for x in q}), 8)

    def _one_video(self, when):
        """Xoay vòng 1 Page 1 video, Page còn 1 bài 'Đã hẹn trên Facebook' của chính video đó."""
        rot = self.tmp / "Xoay"
        rot.mkdir()
        make_video(rot, "r_0.mp4", b"r0" * 900)
        pl = self.poster.plan
        pl.update(mode="rotate", rot_folder=str(rot), rot_from="08:00", rot_to="20:00", rot_per_page=1,
                  targets={"all": False, "groups": [], "page_ids": ["P0"]}, enabled=True)
        pl.refresh(self.day)
        v = pl.data["videos"][0]
        it = self.st.add_queue("P0", Path(v["path"]), v["fp"], "Lan")
        self.st.update_item(it["id"], status=ST_FBSCHED, scheduled_at=when)
        return pl, v["fp"]

    def test_rotation_not_blocked_by_past_facebook_schedule(self):
        pl, fp = self._one_video("2020-12-12 17:00")
        self.assertEqual(pl._queue_rotation("23:59", self.day.replace(hour=23, minute=59)), 1)
        self.assertEqual([q["status"] for q in self.st.data["queue"] if q["fingerprint"] == fp].count(ST_APPROVED), 1)
        self.poster.publish_approved()
        self.assertEqual([q["status"] for q in self.st.data["queue"] if q["fingerprint"] == fp].count(ST_DONE), 1)

    def test_rotation_skip_is_reported_and_not_counted(self):
        pl, fp = self._one_video(f"{self.day.replace(year=self.day.year + 1, day=1):%Y-%m-%d %H:%M}")   # thật sự còn chờ
        late = self.day.replace(hour=23, minute=59)
        self.assertEqual(pl._queue_rotation("23:59", late), 0)
        self.assertEqual(pl._queue_rotation("23:59", late), 0)
        self.assertEqual(sum("KHÔNG đăng" in e["text"] for e in self.poster.events), 1)     # báo đúng 1 lần
        self.assertNotIn(fp, pl._rot()["cycle"].get("P0", []))                                # video không bị tính là đã đăng
        self.assertTrue(pl._rot()["assign"]["P0"][0]["skip"])

    # ---- huỷ hôm nay / bỏ hẳn video khỏi Page / đủ vòng thì dừng
    def _rot3(self, **kw):
        rot = self.tmp / "Xoay"
        rot.mkdir()
        for i in range(4):
            make_video(rot, f"TT0{i}.mp4", f"t{i}".encode() * 900)
        pl = self.poster.plan
        pl.update(mode="rotate", rot_folder=str(rot), rot_from="08:00", rot_to="20:00", rot_per_page=1,
                  targets={"all": False, "groups": ["chạy ads"]}, enabled=True, **kw)
        self._at(7)
        pl.refresh()
        return pl

    def _day(self, pl, i):
        """Chạy trọn ngày thứ i, trả về {page: tên video đã đăng}."""
        t = self.day.replace(hour=23, minute=50) + timedelta(days=i)
        with mock.patch("scout.facebook.plan.now_vn", lambda: t):
            n0 = len(self.st.data["queue"])
            pl._queue_rotation("23:59", t)
        new = self.st.data["queue"][n0:]
        for q in new:
            q["status"] = ST_DONE
        return {q["page_id"]: q["file"] for q in new}

    def test_skip_today_only(self):
        pl = self._rot3()
        before = {p: e[0]["fp"] for p, e in pl.rotation().items()}
        fp = before["P0"]
        pl.choose("P0", fp, "skip")
        pl.update(rot_from="09:00")                                     # xếp lại giữa ngày: không nhét video khác vào chỗ đã huỷ
        self.assertTrue(pl.rotation()["P0"][0]["off"])
        self.assertEqual(sum(not i["off"] for r in pl.summary()["rotation"] for i in r["items"]), 2)
        self.assertEqual(set(self._day(pl, 0)), {"P1", "P2"})
        got = [self._day(pl, i)["P0"] for i in range(1, 5)]
        self.assertEqual(len(set(got)), 4)                              # các ngày sau vẫn đủ 4 video, có cả video đã huỷ

    def test_unskip_and_pull_from_queue(self):
        pl = self._rot3()
        fp = pl.rotation()["P0"][0]["fp"]
        late = self._at(22)
        pl._queue_rotation("23:59", late)
        pl.choose("P0", fp, "skip")                                     # đã vào hàng nhưng chưa đăng → rút ra được
        self.assertFalse([q for q in self.st.data["queue"] if q["page_id"] == "P0"])
        self.assertNotIn(fp, pl._rot()["cycle"]["P0"])
        self.assertEqual(pl._queue_rotation("23:59", late), 0)
        pl.choose("P0", fp, "unskip")
        self.assertEqual(pl._queue_rotation("23:59", late), 1)
        q = next(q for q in self.st.data["queue"] if q["page_id"] == "P0")
        for st in (ST_DONE, ST_FBSCHED, ST_POSTING):
            q["status"] = st
            with self.assertRaisesRegex(ValueError, "Không huỷ được"):
                pl.choose("P0", fp, "skip")
        self.assertIn("không rút lại được", pl.choose("P0", fp, "ban"))  # đã đăng: vẫn bỏ được cho các ngày sau
        self.assertIn(fp, pl.banned("P0"))

    def test_ban_forever_and_stop_after_cycle(self):
        pl = self._rot3(rot_stop=True)
        fp = pl.rotation()["P0"][0]["fp"]
        file = next(v["file"] for v in pl.data["videos"] if v["fp"] == fp)
        pl.choose("P0", fp, "ban")
        with self.assertRaises(ValueError):
            pl.choose("P0", fp, "unskip")
        got = [self._day(pl, i) for i in range(12)]
        per = {p: [d[p] for d in got if p in d] for p in ("P0", "P1", "P2")}
        self.assertEqual({p: (len(v), len(set(v))) for p, v in per.items()}, {"P0": (3, 3), "P1": (4, 4), "P2": (4, 4)})
        self.assertNotIn(file, per["P0"])
        t = self.day + timedelta(days=12)
        with mock.patch("scout.facebook.plan.now_vn", lambda: t):
            pl.refresh()
            rows = {r["page_id"]: r for r in pl.summary()["rotation"]}
            self.assertEqual([(r["round"], r["full"]) for r in rows.values()], [("3/3", True), ("4/4", True), ("4/4", True)])
            self.assertEqual([x["file"] for x in rows["P0"]["ban"]], [file])
            make_video(self.tmp / "Xoay", file, b"xuat lai" * 900)      # xuất lại file cùng tên: Page đó vẫn không đăng
            make_video(self.tmp / "Xoay", "moi.mp4", b"moi" * 900)
        more = [self._day(pl, i).get("P0") for i in range(13, 19)]
        self.assertEqual([x for x in more if x], ["moi.mp4"])           # thêm video mới → đăng đúng video mới rồi lại dừng
        pl.update(rot_stop=False)
        again = [self._day(pl, i).get("P0") for i in range(19, 27)]
        self.assertTrue(all(again) and file not in again)               # lặp vòng mới nhưng vẫn không có video đã bỏ
        pl.choose("P0", fp if fp in {v["fp"] for v in pl.data["videos"]} else next(v["fp"] for v in pl.data["videos"] if v["file"] == file), "unban")
        self.assertFalse(pl.banned("P0"))

    def test_toggle_stop_keeps_today(self):
        pl = self._rot3()
        a = {p: e[0]["fp"] for p, e in pl.rotation().items()}
        pl.update(rot_stop=True)
        pl.update(rot_stop=False)
        self.assertEqual({p: e[0]["fp"] for p, e in pl.rotation().items()}, a)

    def test_cancel_while_writing(self):
        pl = self._rot3()
        fp = pl.rotation()["P0"][0]["fp"]
        orig = pl._queue

        def slow(vids, pages, **kw):
            n = orig(vids, pages, **kw)
            if pages[0]["id"] == "P0":
                pl.choose("P0", fp, "ban")                              # bấm bỏ đúng lúc bài đang được tạo
            return n
        late = self._at(22)
        with mock.patch.object(pl, "_queue", slow):
            self.assertEqual(pl._queue_rotation("23:59", late), 2)
        self.assertFalse([q for q in self.st.data["queue"] if q["page_id"] == "P0"])

    def test_add_only_new_videos_and_no_repeat(self):
        pl = self._rot3(rot_stop=True)
        rot, src = self.tmp / "Xoay", self.tmp / "Tai ve"
        for i in range(8):
            self._day(pl, i)
        first = pl.data["videos"][0]["file"]
        (rot / first).unlink()                                          # video đã đăng đợt trước, đã xoá khỏi thư mục
        src.mkdir()
        make_video(src, "TT99.mp4", b"moi" * 900)
        make_video(src, "TT99 (1).mp4", b"moi" * 900)                   # chép 2 lần ngay trong nguồn
        make_video(src, "ten khac.mp4", b"t3" * 900 if first != "TT03.mp4" else b"t2" * 900)
        make_video(src, "da dang.mp4", f"t{first[3]}".encode() * 900)
        other = "TT03.mp4" if first != "TT03.mp4" else "TT02.mp4"
        make_video(src, other, b"khac noi dung" * 900)
        (src / "ghi chu.txt").write_text("x")
        a = pl.add_videos(str(src))
        got = {k: [x["file"] for x in a[k]] for k in ("old", "name")}
        self.assertEqual(got, {"old": ["da dang.mp4"], "name": [other]})
        self.assertEqual((len(a["new"]), len(a["have"]), a["copied"]), (1, 2, 0))
        self.assertEqual(len(list(rot.iterdir())), 3)                   # mới kiểm tra, chưa chép
        self.assertEqual(pl.add_videos(str(src), go=True)["copied"], 1)
        self.assertEqual(pl.add_videos(str(src), go=True)["copied"], 0)
        self.assertEqual(len(list(rot.iterdir())), 4)
        self.assertEqual(len(list(src.iterdir())), 6)                   # file nguồn giữ nguyên
        marks = [v["mark"] for v in pl.summary()["videos"]]
        self.assertEqual(sorted(marks), ["full", "full", "full", "new"])
        posts = [x for i in range(9, 15) for x in self._day(pl, i).values()]
        self.assertEqual(len(posts), 3)                                 # 3 Page, mỗi Page đúng 1 video mới
        self.assertEqual(len(set(posts)), 1)
        for bad in ("", str(self.tmp / "khong co"), str(rot)):
            with self.assertRaises(ValueError):
                pl.add_videos(bad)

    def test_duplicate_file_used_once_and_history_counts_when_stop(self):
        pl = self._rot3()
        make_video(self.tmp / "Xoay", "TT00 - Copy.mp4", b"t0" * 900)
        pl.refresh()
        self.assertEqual((len(pl.data["videos"]), len(pl.summary()["dups"])), (4, 1))
        fps = [v["fp"] for v in pl.data["videos"]]
        for fp in fps[:3]:                                              # Page 0 đã đăng 3 video từ trước (không nằm trong vòng)
            self.st.data["posted"][fp] = [{"page_id": "P0"}]
        pl.update(rot_stop=True)
        self.assertEqual(pl.rotation()["P0"][0]["fp"], fps[3])
        self.st.data["posted"][fps[3]] = [{"page_id": "P0"}]             # vừa đăng tay đúng video của hôm nay
        self.assertNotIn("P0", self._day(pl, 0))

    def test_confirm_rights_reruns_skipped_today(self):
        pl = self._rot3()
        self.st.data["settings"]["daily_rights_ok"] = False
        for pid, p in self.st.data["pages"].items():
            p["rights_ok"] = pid != "P0"
        late = self._at(22)
        self.assertEqual(len(pl.summary()["no_rights"]), 1)
        self.assertEqual(pl._queue_rotation("23:59", late), 2)
        self.assertIn("quyền", pl.rotation()["P0"][0]["skip"])
        self.assertEqual(pl._queue_rotation("23:59", late), 0)           # chưa xác nhận thì không tự đăng
        self.assertEqual(pl.confirm_rights(), 1)
        self.assertEqual(pl.summary()["no_rights"], [])
        self.assertEqual(pl._queue_rotation("23:59", late), 1)           # chỉ chạy lại bài bị bỏ qua
        self.assertEqual({q["page_id"] for q in self.st.data["queue"]}, {"P0", "P1", "P2"})
        self.assertEqual(len(self.st.data["queue"]), 3)

    def _at(self, h, m=0):
        """Giả lập đồng hồ của app."""
        t = self.day.replace(hour=h, minute=m)
        p = mock.patch("scout.facebook.plan.now_vn", lambda: t)
        p.start()
        self.addCleanup(p.stop)
        return t

    def test_fixed_times_same_every_day_only_videos_change(self):
        rot = self._rot_setup(34)
        pl = self.poster.plan
        pl.update(mode="rotate", rot_folder=str(rot), rot_from="08:00", rot_to="22:00", rot_per_page=2, rot_time_mode="fixed",
                  targets={"all": False, "groups": ["xoay"]}, enabled=True)
        days = self._run_days(pl, 4)
        first = days[0][1]
        self.assertEqual(len(set(first.values())), 34)                  # các Page không trùng giờ
        self.assertTrue(all("08:00" <= t < ("15:00" if j == 0 else "22:00") for (_, j), t in first.items()))
        vids = set()
        for today, times in days:
            self.assertEqual(times, first)                              # giờ y hệt mỗi ngày
            self.assertEqual(len({fp for _, fp in today}), 34)
            vids.add(tuple(sorted(today)))
        self.assertEqual(len(vids), 4)                                  # video thay đổi mỗi ngày

    def test_fixed_times_edit_keep_and_new_page(self):
        rot = self._rot_setup(6)
        self._at(7)
        pl = self.poster.plan
        pl.update(mode="rotate", rot_folder=str(rot), rot_from="08:00", rot_to="20:00", rot_time_mode="fixed",
                  targets={"all": False, "groups": ["chạy ads"]}, enabled=True)
        pl.refresh()
        before = {p: es[0]["fp"] for p, es in pl.rotation().items()}
        self.assertEqual(pl.fixed_times(), {"P0": "08:00", "P1": "12:00", "P2": "16:00"})
        pl.update(rot_fixed={"P1": "09:15", "P2": "xx", "KHONG_CO": "10:00"})
        a = pl.rotation()
        self.assertEqual({p: es[0]["time"] for p, es in a.items()}, {"P0": "08:00", "P1": "09:15", "P2": "16:00"})
        self.assertEqual({p: es[0]["fp"] for p, es in a.items()}, before)   # sửa giờ không bốc lại video
        self.st.bulk_update(["P3"], group="chạy ads")                   # Page mới không làm đổi giờ Page cũ
        f = pl.fixed_times()
        self.assertEqual((f["P0"], f["P1"], f["P2"]), ("08:00", "09:15", "16:00"))
        self.assertNotIn(f["P3"], ("08:00", "09:15", "16:00"))
        pl.update(rot_from="10:00")                                     # đổi khoảng giờ: giữ giờ tự sửa
        f = pl.fixed_times()
        self.assertEqual((f["P0"], f["P1"]), ("10:00", "09:15"))
        pl.update(rot_fixed_reset=True)
        self.assertEqual(pl.fixed_times()["P1"], "12:30")
        self.assertEqual(pl.summary()["rotation"][1]["fixed"], [{"key": "P1", "time": "12:30"}])

    def test_switch_to_fixed_midday_does_not_dump_posts(self):
        rot = self._rot_setup(6)
        self._at(7)
        pl = self.poster.plan
        pl.update(mode="rotate", rot_folder=str(rot), rot_from="18:00", rot_to="21:00",
                  targets={"all": False, "groups": ["chạy ads"]}, enabled=True)
        pl.refresh()
        old = {p: es[0]["time"] for p, es in pl.rotation().items()}
        t = self._at(15)
        pl.update(rot_time_mode="fixed", rot_from="08:00")              # giờ cố định 08:00, 12:20, 16:40
        now = {p: es[0]["time"] for p, es in pl.rotation().items()}
        self.assertEqual((now["P0"], now["P1"], now["P2"]), (old["P0"], old["P1"], "16:40"))
        self.assertEqual(pl.tick(t), 0)                                 # không dồn bài đăng ngay
        self.assertEqual(pl.fixed_times()["P0"], "08:00")               # từ mai theo giờ cố định


if __name__ == "__main__":
    unittest.main()
