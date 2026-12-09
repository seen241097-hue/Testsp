"""Lấy video theo thư mục ngày (ngày-tháng-năm) trong thư mục tổng."""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout.facebook.poster import Poster  # noqa: E402
from scout.facebook.store import Store  # noqa: E402
from scout.util import VN_TZ  # noqa: E402

from tests.test_facebook import make_video  # noqa: E402


class TestDaily(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["PRODUCT_SCOUT_DATA"] = str(self.tmp)
        self.root = self.tmp / "video chăm page" / "Video"
        for name in ("08-12-2026", "09-12-2026", "10-12-2026", "ghi chú"):
            (self.root / name).mkdir(parents=True)
        self.st = Store(self.tmp / "facebook.json")
        self.st.set_pages("A", [{"id": "P1", "name": "AUDI SHOP - Chuyên Túi", "tasks": ["CREATE_CONTENT"]},
                                {"id": "P2", "name": "Balo Rẻ", "tasks": ["CREATE_CONTENT"]},
                                {"id": "P3", "name": "Bags Best", "tasks": ["CREATE_CONTENT"]}])
        self.st.data["settings"].update(daily_on=True, daily_root=str(self.root), daily_rights_ok=True, daily_all_pages=False)

    def tearDown(self):
        os.environ.pop("PRODUCT_SCOUT_DATA", None)

    def test_find_today_folder_variants(self):
        day = datetime(2026, 12, 9, 9, 0, tzinfo=VN_TZ)
        self.assertEqual(self.st.daily_dir(day).name, "09-12-2026")
        (self.root / "09-12-2026").rename(self.root / "9.12.26")
        self.assertEqual(self.st.daily_dir(day).name, "9.12.26")
        self.assertIsNone(self.st.daily_dir(datetime(2026, 12, 11, tzinfo=VN_TZ)))
        src, _rec, why = self.st.source_folder(self.st.data["pages"]["P1"], datetime(2026, 12, 11, tzinfo=VN_TZ))
        self.assertIsNone(src)
        self.assertIn("11-12-2026", why)

    def test_two_folders_same_day_and_status(self):
        day = datetime(2026, 12, 9, 9, 0, tzinfo=VN_TZ)
        (self.root / "9.12.2026").mkdir()
        make_video(self.root / "9.12.2026", "a.mp4", b"a" * 5000)          # thư mục có video thắng thư mục rỗng
        self.assertEqual(self.st.daily_dir(day).name, "9.12.2026")
        make_video(self.root / "09-12-2026", "b.mp4", b"b" * 5000)
        self.assertEqual(self.st.daily_dir(day).name, "09-12-2026")       # bằng nhau → ưu tiên dd-mm-yyyy
        s = self.st.daily_status(day)
        self.assertEqual((s["state"], sorted(s["matches"])), ("ok", ["09-12-2026", "9.12.2026"]))
        self.st.data["settings"].update(daily_root="", root_folder=str(self.root))
        self.assertEqual(self.st.daily_status(day)["state"], "ok")        # chưa chọn → dùng Thư mục gốc
        self.st.data["settings"]["root_folder"] = ""
        self.assertEqual(self.st.daily_status(day)["state"], "no_root")
        self.st.data["settings"]["daily_root"] = str(self.root / "khong_co")
        self.assertEqual(self.st.daily_status(day)["state"], "root_missing")

    def test_shared_pool_and_page_subfolder(self):
        from scout.util import now_vn
        today = self.root / now_vn().strftime("%d-%m-%Y")
        today.mkdir(exist_ok=True)
        for i in range(3):
            v = make_video(today, f"chung_{i}.mp4", f"c{i}".encode() * 900)
            os.utime(v, (1_700_000_000 + i, 1_700_000_000 + i))
        sub = today / "balo  rẻ"                                  # trùng tên Page (không phân biệt hoa thường/khoảng trắng)
        sub.mkdir()
        make_video(sub, "rieng.mp4", b"r" * 7000)
        make_video(self.root / "08-12-2026", "hom_qua.mp4", b"y" * 7000)
        self.assertTrue(self.st.rights_ok(self.st.data["pages"]["P1"]))   # xác nhận quyền chung cho thư mục ngày
        poster = Poster(self.st, user="Lan", sleep=lambda s: None)
        for pid in ("P1", "P2", "P3"):
            poster.prepare(pid, 2, caption_mode="original", approve=False)
        got = {}
        for q in self.st.data["queue"]:
            got.setdefault(q["page_id"], []).append(q["file"])
        self.assertEqual(got["P2"], ["rieng.mp4"])                   # thư mục con của Page
        self.assertEqual(got["P1"], ["chung_0.mp4", "chung_1.mp4"])  # dùng chung, cũ nhất trước
        self.assertEqual(got["P3"], ["chung_2.mp4"])                 # không trùng video giữa các Page
        self.assertNotIn("hom_qua.mp4", sum(got.values(), []))       # không lấy thư mục ngày khác
        self.st.data["settings"]["daily_rights_ok"] = False
        self.assertFalse(self.st.rights_ok(self.st.data["pages"]["P1"]))


if __name__ == "__main__":
    unittest.main()
