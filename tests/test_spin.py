import os
import tempfile
import unittest
from pathlib import Path

from scout.facebook.poster import Poster, spin_ok
from scout.facebook.store import Store

BASE = """🔥 Túi đeo chéo Zobago – gọn nhẹ, đi đâu cũng hợp!
✅ Kích thước 25 x 18 x 8 cm, nặng 350g
✅ Chất liệu da PU chống nước
💰 Giá chỉ 159.000đ – miễn phí ship
👉 Nhắn tin ngay để được tư vấn!
#tuixach #zobago"""

GOOD = """🔥 Túi đeo chéo Zobago – nhỏ gọn, mang đi đâu cũng đẹp!
✅ Kích thước 25 x 18 x 8 cm, chỉ nặng 350g
✅ Da PU cao cấp, chống nước tốt
💰 Giá chỉ 159.000đ – freeship toàn quốc
👉 Inbox ngay để shop tư vấn nhé!
#tuixach #zobago"""


class FakeLLM:
    def __init__(self, outs):
        self.outs, self.prompts = list(outs), []

    def turn(self, system, msgs, tools):
        self.prompts.append(msgs[-1]["text"])
        return {"text": self.outs.pop(0)}


class SpinTest(unittest.TestCase):
    def setUp(self):
        self.st = Store(Path(tempfile.mkdtemp()) / "fb.json")
        self.p = Poster(self.st, sleep=lambda s: None)
        self.st.data["captions"] = {"FP": {"caption": BASE, "title": "Túi"}}
        self.gen = {"caption": BASE, "title": "Túi", "hashtags": []}

    def test_checks(self):
        self.assertEqual(spin_ok(BASE, GOOD), "")
        self.assertIn("thông số", spin_ok(BASE, GOOD.replace("159.000", "149.000")))
        self.assertIn("kết cấu", spin_ok(BASE, GOOD.replace("\n✅ Da PU cao cấp, chống nước tốt", "")))
        self.assertIn("hashtag", spin_ok(BASE, GOOD.replace("#zobago", "#zobagoshop")))
        self.assertIn("giống", spin_ok(BASE, BASE))

    def test_first_page_base_then_rewrite_once_per_page(self):
        fake = FakeLLM([GOOD.replace("159.000", "99"), GOOD])     # lần 1 sai giá → AI viết lại lần 2
        self.p.spinner = fake
        a = self.p.page_caption(self.gen, "FP", {"id": "A", "name": "Zobago Shop 3"})
        self.assertEqual(a["caption"], BASE)                        # Page đầu: bài AI xem video viết
        b = self.p.page_caption(self.gen, "FP", {"id": "B", "name": "Zobago 2"})
        self.assertEqual(b["caption"], GOOD)
        self.assertEqual(len(fake.prompts), 2)
        self.assertIn("159.000đ", fake.prompts[0])
        self.assertEqual(self.p.page_caption(self.gen, "FP", {"id": "B", "name": "Zobago 2"})["caption"], GOOD)  # nhớ bản của Page
        self.assertEqual(len(fake.prompts), 2)
        self.assertEqual(self.st.data["captions"]["FP"]["pages"], {"A": BASE, "B": GOOD})

    def test_bad_rewrite_falls_back(self):
        self.p.spinner = FakeLLM([BASE, BASE, BASE])
        self.p.page_caption(self.gen, "FP", {"id": "A", "name": "a"})
        c = self.p.page_caption(self.gen, "FP", {"id": "C", "name": "c"})
        self.assertEqual(c["caption"], BASE)                         # không có bản đạt → không đăng bản sai thông số
        self.assertNotIn("C", self.st.data["captions"]["FP"]["pages"])

    def test_same_mode(self):
        self.st.data["settings"]["caption_spin"] = "same"
        self.p.spinner = FakeLLM([])
        self.p.page_caption(self.gen, "FP", {"id": "A", "name": "a"})
        self.assertEqual(self.p.page_caption(self.gen, "FP", {"id": "B", "name": "b"})["caption"], BASE)


class StuckTest(unittest.TestCase):
    def test_recover_stuck(self):
        from datetime import timedelta
        from scout.util import now_vn
        from scout.facebook.store import ST_POSTING, ST_ERROR, ST_APPROVED
        st = Store(Path(tempfile.mkdtemp()) / "fb.json")
        p = Poster(st, sleep=lambda s: None)
        old = (now_vn() - timedelta(hours=20)).strftime("%Y-%m-%d %H:%M")
        soon = (now_vn() + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M")
        st.data["queue"] = [
            {"id": "a", "file": "a.mp4", "status": ST_POSTING, "scheduled_at": old,
             "steps": {"tai": {"st": "doing", "note": "87%", "at": old}}},
            {"id": "b", "file": "b.mp4", "status": ST_POSTING, "scheduled_at": soon,
             "steps": {"tai": {"st": "doing", "at": old}}},
            {"id": "c", "file": "c.mp4", "status": ST_POSTING, "scheduled_at": old,
             "steps": {"dang": {"st": "doing", "at": old}}},
            {"id": "d", "file": "d.mp4", "status": ST_POSTING, "scheduled_at": soon, "steps": {"tai": {"st": "doing", "at": old}}},
        ]
        p.active.add("d")
        self.assertEqual(p.recover_stuck(), 3)
        g = {q["id"]: q for q in st.data["queue"]}
        self.assertEqual(g["a"]["status"], ST_ERROR)
        self.assertIn("quá giờ", g["a"]["error"])
        self.assertEqual(g["b"]["status"], ST_APPROVED)
        self.assertIn("kiểm tra", g["c"]["error"])
        self.assertEqual(g["d"]["status"], ST_POSTING)
