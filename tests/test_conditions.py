"""Điều kiện sản phẩm: chiều ngang túi, giá nhập 1688, số ngăn."""
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from scout import conditions as cnd  # noqa: E402
from scout.config import load_config  # noqa: E402
from scout.pipeline import run_pipeline  # noqa: E402
from scout.sheets.backends import MemoryBackend  # noqa: E402
from scout.sheets.schema import TAB_SOURCES  # noqa: E402
from scout.util import parse_kv  # noqa: E402


def cfg_with(**c):
    cfg = load_config(ROOT / "config.example.toml")
    cfg["run"]["mode"] = "sample"
    cfg["conditions"] = c
    return cfg


class TestParsing(unittest.TestCase):
    def test_width(self):
        self.assertEqual(cnd.parse_width(parse_kv("kích thước=25x14x7cm")), 25)
        self.assertEqual(cnd.parse_width(parse_kv("kích thước=22 x 16 x 8 cm")), 22)
        self.assertEqual(cnd.parse_width({}, "菱格腋下包 25*14*7 链条"), 25)
        self.assertEqual(cnd.parse_width({}, "女包 长30cm 高20cm"), 30)
        self.assertEqual(cnd.parse_width(parse_kv("chiều ngang=28")), 28)
        self.assertIsNone(cnd.parse_width({}, "腋下包 链条 拉链"))

    def test_compartments(self):
        self.assertEqual(cnd.parse_compartments(parse_kv("ngăn=1 ngăn chính + 1 ngăn khóa kéo trong")), 2)
        self.assertEqual(cnd.parse_compartments(parse_kv("ngăn=3 ngăn trong + 1 ngăn ngoài")), 4)
        self.assertEqual(cnd.parse_compartments(parse_kv("số ngăn=5")), 5)
        self.assertEqual(cnd.parse_compartments({}, "帆布托特包 3个隔层"), 3)
        self.assertIsNone(cnd.parse_compartments(parse_kv("ngăn=ngăn giày riêng ở đáy")))

    def test_evaluate_states_and_vnd_price(self):
        c = cnd.from_cfg({"conditions": {"width_min_cm": 20, "width_max_cm": 26, "price_unit": "VND",
                                         "price_max": 100000}, "costs": {"exchange_rate_vnd_per_cny": 4000}})
        self.assertAlmostEqual(c.price_max_cny, 25)
        self.assertEqual(cnd.evaluate(c, 25, None, 24)[0], cnd.PASS)
        self.assertEqual(cnd.evaluate(c, 27, None, 24)[0], cnd.FAIL)
        self.assertEqual(cnd.evaluate(c, 25, None, 26)[0], cnd.FAIL)
        self.assertEqual(cnd.evaluate(c, None, None, 24)[0], cnd.UNKNOWN)
        self.assertEqual(cnd.evaluate(cnd.from_cfg({"conditions": {}}), 99, 9, 999)[0], cnd.NONE)
        self.assertEqual(cnd.from_cfg({"conditions": {"width_min_cm": "", "price_max": 0}}).active, False)


class TestPipelineConditions(unittest.TestCase):
    def run_cfg(self, **c):
        s = run_pipeline(cfg_with(**c), backend=MemoryBackend())
        return {p.id: p for p in s["products_obj"]}, s

    def test_width_condition_drops_product(self):
        prods, _ = self.run_cfg(width_min_cm=20, width_max_cm=24)
        kep = prods["P-XM2381"]                 # túi kẹp nách 25cm
        self.assertEqual(kep.status, "Tạm bỏ")
        self.assertIn("không đạt điều kiện", kep.reason)
        self.assertEqual(prods["P-LK5512"].cond_status, cnd.PASS)    # đeo chéo 22cm
        self.assertNotEqual(prods["P-LK5512"].status, "Tạm bỏ")

    def test_price_condition_excludes_expensive_source(self):
        # Đeo chéo: nguồn G 27¥ (SL 50), nguồn H 26.5¥ → đặt tối đa 26.6¥ → chỉ H đạt
        prods, s = self.run_cfg(price_max=26.6)
        lk = prods["P-LK5512"]
        self.assertEqual(lk.best_source.url, "https://detail.1688.com/offer/600000000008.html")
        g = next(o for o in lk.sources if o.url.endswith("600000000007.html"))
        self.assertEqual(g.cond_status, cnd.FAIL)
        self.assertEqual(g.rank, 0)

    def test_all_sources_fail_price(self):
        prods, s = self.run_cfg(price_max=10, price_unit="CNY")
        kep = prods["P-XM2381"]
        self.assertIsNone(kep.best_source)
        self.assertEqual(kep.status, "Tạm bỏ")
        self.assertIn("Mọi nguồn 1688", kep.reason)

    def test_compartment_condition_and_sheet_column(self):
        mem = MemoryBackend()
        run_pipeline(cfg_with(compartments_min=3), backend=mem)
        h, rows = mem.tabs[TAB_SOURCES]
        notes = [r[h.index("Điều kiện")] for r in rows]
        self.assertTrue(any(n and n.startswith("Không đạt") and "số ngăn 2" in n for n in notes))
        self.assertTrue(any(n and n.startswith("Đạt") for n in notes))


class TestAutoSkipsFailing(unittest.TestCase):
    def test_no_1688_search_for_failing_product(self):
        import tempfile
        from test_auto import TIKTOK_RUN1, Fake, KEP
        from scout.history import History
        from scout.providers import apify
        os.environ["APIFY_TOKEN"] = "t"
        orig = apify.run_actor
        try:
            KEP_W = dict(KEP, **{"kích thước": "30x18x8cm"})
            f = Fake(TIKTOK_RUN1)
            base_ai = f.ai

            import json as _j

            def ai2(body):
                out = _j.loads(base_ai(body))
                for it in out.get("items", []):
                    if it.get("features") == KEP:
                        it["features"] = KEP_W
                return _j.dumps(out, ensure_ascii=False)
            apify.run_actor = f.run_actor
            cfg = load_config(ROOT / "config.example.toml")
            cfg["run"].update(mode="auto", keywords=["túi kẹp nách"], categories=[], hide_seen=True)
            cfg["conditions"] = {"width_max_cm": 26}
            d = Path(tempfile.mkdtemp())
            s = run_pipeline(cfg, backend=MemoryBackend(), data_dir=d, history=History(d / "h.json"), ai_transport=ai2)
            self.assertFalse(any("1688" in a for a, _ in f.calls["actor"]))
            self.assertEqual(s["products_obj"][0].status, "Tạm bỏ")
            self.assertTrue(any(e["source"] == "Điều kiện sản phẩm" for e in s["skipped"]))
        finally:
            apify.run_actor = orig
            os.environ.pop("APIFY_TOKEN", None)


if __name__ == "__main__":
    unittest.main()


class TestMaterialAndDate(unittest.TestCase):
    def test_material_matching(self):
        t = cnd.material_terms("canvas, da PU")
        self.assertEqual(cnd.check_material(t, "da pu")[0], cnd.PASS)
        self.assertEqual(cnd.check_material(t, "vải canvas")[0], cnd.PASS)
        self.assertEqual(cnd.check_material(t, "nylon chống nước")[0], cnd.FAIL)
        self.assertEqual(cnd.check_material(t, "", "帆布托特包 多隔层")[0], cnd.PASS)       # tiêu đề 1688
        self.assertEqual(cnd.check_material(t, "", "尼龙旅行包")[0], cnd.FAIL)
        self.assertEqual(cnd.check_material(t, "", "斜挎包 女")[0], cnd.UNKNOWN)
        self.assertEqual(cnd.check_material(cnd.material_terms("vải"), "nylon chống nước")[0], cnd.FAIL)
        self.assertEqual(cnd.check_material(cnd.material_terms("vải"), "", "尼龙旅行包")[0], cnd.PASS)
        self.assertEqual(cnd.check_material([], "da")[0], None)

    def test_material_condition_in_pipeline(self):
        s = run_pipeline(cfg_with(materials="canvas"), backend=MemoryBackend())
        prods = {p.id: p for p in s["products_obj"]}
        self.assertEqual(prods["P-XM2381"].status, "Tạm bỏ")                 # da PU
        self.assertIn("chất liệu", prods["P-XM2381"].reason)
        tote = next(p for p in prods.values() if "tote" in p.name)
        self.assertEqual(tote.cond_status, cnd.PASS)

    def test_video_date_range(self):
        cfg = cfg_with()
        cfg["run"].update(date_from="2026-11-20", date_to="2026-11-30")
        s = run_pipeline(cfg, backend=MemoryBackend())
        vids = {v.url[-2:]: v for p in s["products_obj"] for v in p.videos}
        self.assertFalse(vids["02"].passes_filter)                           # Douyin đăng 10/11
        self.assertIn("trước 20/11/2026", vids["02"].filter_note)
        self.assertFalse(vids["01"].passes_filter)                           # TikTok đăng 18/11
        self.assertTrue(vids["03"].passes_filter)                            # TikTok đăng 25/11, đủ lượt xem
        from scout.signals import days_needed, video_date_range
        self.assertEqual(video_date_range(cfg)[1].isoformat(), "2026-11-30")
        self.assertGreaterEqual(days_needed(cfg), 1)
