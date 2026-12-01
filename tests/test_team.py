"""Nhiều nhân viên dùng chung một bảng tính: ghi tên người tìm, lịch sử chung, khóa ghi."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_auto import TIKTOK_RUN1, NEW_VIDEO, Fake  # noqa: E402

from scout.config import load_config  # noqa: E402
from scout.history import TAB_HIST_PRODUCTS, History  # noqa: E402
from scout.pipeline import run_pipeline  # noqa: E402
from scout.providers import apify  # noqa: E402
from scout.sheets import lock  # noqa: E402
from scout.sheets.backends import MemoryBackend  # noqa: E402
from scout.sheets.schema import TAB_LOG, TAB_PRODUCTS, TAB_SOURCES, TAB_VIDEOS  # noqa: E402


def rows(mem, tab):
    h, rs = mem.read(tab)
    return [dict(zip(h, r)) for r in rs]


class TestTeam(unittest.TestCase):
    def setUp(self):
        os.environ["APIFY_TOKEN"] = "test"
        self.orig = apify.run_actor
        self.sheet = MemoryBackend()                     # Google Sheets chung của cả nhóm
        self.machines = {u: Path(tempfile.mkdtemp()) for u in ("Lan", "Minh")}   # mỗi người một máy

    def tearDown(self):
        apify.run_actor = self.orig
        os.environ.pop("APIFY_TOKEN", None)

    def run_as(self, user, tiktok):
        cfg = load_config(ROOT / "config.example.toml")
        cfg["run"].update(mode="auto", keywords=["túi kẹp nách"], categories=[], hide_seen=True, user=user)
        f = Fake(tiktok)
        apify.run_actor = f.run_actor
        d = self.machines[user]
        hist = History(d / "h.json", backend=self.sheet)   # lịch sử máy riêng + lịch sử chung trên Sheets
        return run_pipeline(cfg, backend=self.sheet, data_dir=d, history=hist, ai_transport=f.ai), f

    def test_two_employees_share_history_and_are_identified(self):
        s1, _ = self.run_as("Lan", TIKTOK_RUN1)
        self.assertEqual(s1["products"], 1)
        p = rows(self.sheet, TAB_PRODUCTS)[0]
        self.assertEqual(p["Người tìm"], "Lan")
        self.assertTrue(all(r["Người tìm"] == "Lan" for r in rows(self.sheet, TAB_VIDEOS) if r["ID sản phẩm"] == p["ID sản phẩm"]))
        self.assertTrue(all(r["Người tìm"] == "Lan" for r in rows(self.sheet, TAB_SOURCES)))

        # Minh dùng máy khác (chưa có lịch sử trên máy) nhưng vẫn không bị trùng sản phẩm Lan đã tìm
        s2, f2 = self.run_as("Minh", TIKTOK_RUN1 + [NEW_VIDEO])
        self.assertEqual(s2["seen_detail"][0]["finder"], "Lan")
        self.assertEqual([t["name"] for t in s2["top"]], ["Túi du lịch gấp gọn ngăn giày"])
        self.assertFalse(any("1688" in a and "腋下包" in json.dumps(i, ensure_ascii=False) for a, i in f2.calls["actor"]))
        prods = {r["Tên sản phẩm"]: r for r in rows(self.sheet, TAB_PRODUCTS)}
        self.assertEqual(len(prods), 2)
        self.assertEqual(prods["Túi du lịch gấp gọn ngăn giày"]["Người tìm"], "Minh")
        self.assertEqual(prods["Túi kẹp nách chần bông dây xích"]["Người tìm"], "Lan")   # không bị đổi thành Minh

        logs = rows(self.sheet, TAB_LOG)
        self.assertEqual({r["Người chạy"] for r in logs}, {"Lan", "Minh"})
        hist_rows = rows(self.sheet, TAB_HIST_PRODUCTS.name)
        self.assertEqual(len(hist_rows), 2)
        kep = json.loads(next(r["Dữ liệu"] for r in hist_rows if "KEPNACH" in r["ID"]))
        self.assertEqual(kep["first_finder"], "Lan")
        self.assertEqual(set(kep["finders"]), {"Lan", "Minh"})
        self.assertEqual(lock._current(self.sheet), None)          # khóa đã được nhả

    def test_shown_seen_product_keeps_first_finder(self):
        self.run_as("Lan", TIKTOK_RUN1)
        cfg = load_config(ROOT / "config.example.toml")
        cfg["run"].update(mode="auto", keywords=["túi kẹp nách"], categories=[], hide_seen=False, user="Minh")
        f = Fake(TIKTOK_RUN1)
        apify.run_actor = f.run_actor
        run_pipeline(cfg, backend=self.sheet, data_dir=self.machines["Minh"],
                     history=History(self.machines["Minh"] / "h.json", backend=self.sheet), ai_transport=f.ai)
        p = rows(self.sheet, TAB_PRODUCTS)[0]
        self.assertEqual((p["Người tìm"], p["Người đã gặp"]), ("Lan", "Lan, Minh"))


class TestLock(unittest.TestCase):
    def test_waits_for_other_writer_then_takes_lock(self):
        mem = MemoryBackend()
        t = [1000.0]
        lock.acquire(mem, "Lan", "run-A", clock=lambda: t[0])
        waits = []

        def sleep(sec):
            waits.append(sec)
            t[0] += sec
            if len(waits) == 2:
                lock.release(mem, "run-A")          # Lan ghi xong
        note = lock.acquire(mem, "Minh", "run-B", sleep=sleep, clock=lambda: t[0], poll=8)
        self.assertEqual(note, "")
        self.assertEqual(len(waits), 2)
        self.assertEqual(lock._current(mem)["Người"], "Minh")

    def test_stale_lock_is_ignored(self):
        mem = MemoryBackend()
        lock.acquire(mem, "Lan", "run-A", clock=lambda: 0.0)
        note = lock.acquire(mem, "Minh", "run-B", clock=lambda: 10_000.0, sleep=lambda s: self.fail("không được chờ"))
        self.assertEqual(note, "")
        self.assertEqual(lock._current(mem)["Người"], "Minh")


if __name__ == "__main__":
    unittest.main()
