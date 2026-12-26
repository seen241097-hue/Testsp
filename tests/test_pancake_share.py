"""Đồng bộ bản AI đã học qua Google Sheet chung: máy chủ đẩy, máy nhân viên tự lấy."""
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scout import pancake as pk, pancake_learn as pl, pancake_share as ps  # noqa: E402
from scout.sheets.backends import MemoryBackend  # noqa: E402


class TestShare(unittest.TestCase):
    def setUp(self):
        self.sheet, self.owner = MemoryBackend(), True
        self.pc = {n: tempfile.mkdtemp() for n in ("chủ", "nv")}
        for p in (mock.patch.dict(os.environ, {"GOOGLE_SHEET_ID": "x", "PRODUCT_SCOUT_DATA": self.pc["chủ"]}),
                  mock.patch.object(ps, "_backend", lambda: self.sheet), mock.patch.object(ps, "is_owner", lambda: self.owner)):
            p.start()
            self.addCleanup(p.stop)
        ps.STATE.update(checked=0.0, busy=False, error="", remote=None)

    def at(self, name):
        os.environ["PRODUCT_SCOUT_DATA"] = self.pc[name]
        self.owner = name == "chủ"
        ps.STATE.update(checked=0.0, error="", remote=None)

    def learned(self, book, n=3):
        rnd = random.Random(1)
        pl._save({"at": "2026-12-26 09:00", "names": "Lan", "convs": 9, "book": book, "tests": [{"real": "bí mật"}],
                  "pairs": [{"q": f"giá {i}", "a": "Dạ " + "%x" % rnd.getrandbits(1600), "quick": "", "pid": "P1"} for i in range(n)]})

    def test_owner_shares_staff_gets_it(self):
        self.learned("## Giọng\n=1+1 Dạ ạ", 1200)                                               # nhiều khúc
        ps.push("chu@x")
        self.assertGreater(len(self.sheet.tabs[ps.DATA_TAB][1]), 3)
        self.assertTrue(all(len(r[1]) <= 50000 for r in self.sheet.tabs[ps.DATA_TAB][1]))
        self.at("nv")
        self.assertEqual(pl.load()["book"], "")
        ps.check(wait=True)
        d = pl.load()
        self.assertEqual((d["book"], len(d["pairs"]), d["convs"], d["tests"]), ("## Giọng\n=1+1 Dạ ạ", 1200, 9, []))
        self.assertIn("Khách: giá 7\n", pl.examples("P1", "giá 7"))
        self.assertEqual((pl.public()["share"]["using"]["by"], pl.public()["share"]["behind"]), ("chu@x", False))
        self.assertFalse(ps.pull())                                                             # không đổi thì không tải lại

    def test_is_owner_reads_login(self):
        self.doCleanups()
        from scout import auth
        a = auth.Auth(backend_factory=MemoryBackend, data_dir=tempfile.mkdtemp())
        with mock.patch.object(auth, "auth", lambda: a):
            self.assertTrue(ps.is_owner())                                                      # chưa bật đăng nhập
            for u, want in (({"role": "owner"}, True), ({"role": "staff"}, False), (None, False)):
                with mock.patch.object(auth.Auth, "enabled", lambda s: True), mock.patch.object(auth.Auth, "user", u):
                    self.assertEqual(ps.is_owner(), want)

    def test_only_owner_shares(self):
        self.learned("a")
        self.owner = False
        with self.assertRaisesRegex(pk.PancakeError, "tài khoản chủ"):
            ps.push()
        self.assertEqual(self.sheet.tabs, {})

    def test_owner_new_book_is_not_overwritten(self):
        self.learned("bản 1")
        ps.push()
        self.at("nv")
        self.learned("nv tự học")
        self.assertTrue(ps.pull())                                                              # nhân viên luôn theo bản chung, bản riêng để dành
        self.assertEqual(pl.load()["book"], "bản 1")
        self.assertIn("nv tự học", (Path(self.pc["nv"]) / "pancake_cach_chat_cu.json").read_text(encoding="utf-8"))
        self.at("chủ")
        pl.save_book("đang sửa dở")
        self.assertFalse(ps.pull())
        self.learned("học lại")
        self.assertFalse(ps.pull())
        self.assertEqual(pl.load()["book"], "học lại")
        self.assertTrue(ps.pull(force=True))                                                    # tự bấm Lấy bản chung
        self.assertEqual(pl.load()["book"], "bản 1")

    def test_half_written_or_broken_sheet_keeps_old(self):
        self.learned("bản 1")
        ps.push()
        self.at("nv")
        ps.pull()
        good = pl.load()
        self.at("chủ")
        self.learned("bản 2", 900)
        ps.push()
        self.sheet.tabs[ps.DATA_TAB][1].pop()
        self.at("nv")
        ps.check(force=True, wait=True)
        self.assertIn("đang được cập nhật", ps.STATE["error"])
        self.assertEqual(pl.load(), good)
        self.sheet.tabs[ps.META_TAB] = (["thong_tin"], [["linh tinh"]])
        ps.check(force=True, wait=True)
        self.assertIn("Chưa xem được", ps.STATE["error"])
        self.assertEqual(pl.load(), good)

    def test_too_big_is_thinned(self):
        self.learned("a", 400)
        with mock.patch.object(ps, "MAX_SEND", 50000):
            text, n = ps._pack(pl.load())
        self.assertLessEqual(len(text), 50000)
        self.assertGreater(n, 40)


if __name__ == "__main__":
    unittest.main()
