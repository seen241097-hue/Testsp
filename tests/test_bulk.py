import shutil
import tempfile
import unittest
from pathlib import Path

from scout.facebook.store import Store, ST_APPROVED, ST_REVIEW, ST_DONE


class BulkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.st = Store(self.tmp / "facebook.json")
        self.st.data["queue"] = [
            {"id": "a", "status": ST_APPROVED}, {"id": "b", "status": ST_APPROVED},
            {"id": "c", "status": ST_REVIEW}, {"id": "d", "status": ST_DONE}]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def st_of(self, i):
        return self.st.get_item(i)["status"]

    def test_unapprove_and_skip_done(self):
        r = self.st.bulk_items(["a", "b", "d"], "unapprove")
        self.assertEqual((r["done"], r["skipped"]), (2, 1))
        self.assertEqual([self.st_of(i) for i in "abcd"], [ST_REVIEW, ST_REVIEW, ST_REVIEW, ST_DONE])

    def test_approve_delete(self):
        self.st.bulk_items(["c"], "approve")
        self.assertEqual(self.st_of("c"), ST_APPROVED)
        self.st.bulk_items(["a", "c", "d"], "delete")
        self.assertEqual([q["id"] for q in self.st.data["queue"]], ["b", "d"])

    def test_bad_op(self):
        with self.assertRaises(ValueError):
            self.st.bulk_items(["a"], "x")


if __name__ == "__main__":
    unittest.main()


class MovTest(unittest.TestCase):
    def test_uppercase_mov_counted(self):
        from scout.facebook.store import VIDEO_EXT
        self.assertIn(Path("TDC13.MOV").suffix.lower(), VIDEO_EXT)
        tmp = Path(tempfile.mkdtemp())
        try:
            d = tmp / "10-12-2026"
            d.mkdir()
            for n in ("BL01.mp4", "TDC13.MOV", "a.AVI", "b.mkv", "c.WMV", "d.3gp", "e.webm", "x.txt", "y.jpg"):
                (d / n).write_bytes(b"x" * 100)
            st = Store(tmp / "fb.json")
            st.data["settings"].update(daily_on=True, daily_root=str(tmp))
            from datetime import datetime
            from scout.util import VN_TZ
            day = datetime(2026, 12, 10, 9, 0, tzinfo=VN_TZ)
            dd = st.daily_dir(day)
            self.assertEqual(dd, d)
            self.assertEqual(sorted((f.name for f in dd.iterdir() if f.suffix.lower() in VIDEO_EXT), key=lambda n: ["BL01.mp4", "TDC13.MOV", "a.AVI", "b.mkv", "c.WMV", "d.3gp", "e.webm"].index(n)), ["BL01.mp4", "TDC13.MOV", "a.AVI", "b.mkv", "c.WMV", "d.3gp", "e.webm"])
            from scout.facebook.store import video_mime
            self.assertEqual(video_mime("x.MOV"), "video/quicktime")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class SlotTest(unittest.TestCase):
    def test_same_slots_every_page(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            st = Store(tmp / "fb.json")
            q = []
            for pid in ("P1", "P2"):
                for f in ("TT07.mp4", "BL01.mp4", "TDC09.mp4", "TT05.mp4", "TDC13.MOV", "X99.mp4"):
                    q.append({"id": pid + f, "page_id": pid, "file": f, "status": ST_REVIEW, "created": "2026-12-10 09:00"})
            q.append({"id": "done", "page_id": "P1", "file": "A.mp4", "status": ST_DONE})
            st.data["queue"] = q
            r = st.schedule_slots([x["id"] for x in q], "2026-12-11", ["20:00", "11:30", "12:00", "13:00", "19:00", "bad"])
            self.assertEqual((r["done"], r["pages"], r["times"]), (12, 2, ["11:30", "12:00", "13:00", "19:00", "20:00"]))
            for pid in ("P1", "P2"):
                got = {x["file"]: x["scheduled_at"] for x in st.data["queue"] if x["page_id"] == pid and x["id"] != "done"}
                self.assertEqual(got["BL01.mp4"], "2026-12-11 11:30")      # cùng thứ tự video, cùng khung trên mọi Page
                self.assertEqual(got["TT07.mp4"], "2026-12-11 20:00")
                self.assertEqual(got["X99.mp4"], "2026-12-12 11:30")       # dư → hôm sau
            self.assertEqual(st.get_item("P1BL01.mp4")["status"], ST_APPROVED)
            self.assertEqual(st.get_item("done").get("scheduled_at"), None)
            r = st.schedule_slots(["P1X99.mp4"], "2026-12-11", ["08:00"], next_day=True)
            self.assertEqual(r["done"], 1)
            with self.assertRaises(ValueError):
                st.schedule_slots(["P1X99.mp4"], "2026-12-11", ["x"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
