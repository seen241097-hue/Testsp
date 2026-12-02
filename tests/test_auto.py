"""Kiểm thử chế độ tự tìm (Apify + AI được mô phỏng) và lọc trùng theo lịch sử."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout.config import load_config  # noqa: E402
from scout.history import History  # noqa: E402
from scout.pipeline import run_pipeline  # noqa: E402
from scout.providers import apify  # noqa: E402
from scout.sheets.backends import MemoryBackend  # noqa: E402
from scout.sheets.schema import TAB_PRODUCTS  # noqa: E402

KEP = {"kiểu": "kẹp nách", "họa tiết": "chần bông", "dây": "xích", "khóa": "khóa kéo"}
VI_DU_LICH = {"kiểu": "túi du lịch gấp gọn", "ngăn": "ngăn giày"}

TIKTOK_RUN1 = [
    {"webVideoUrl": "https://www.tiktok.com/@a/video/7500000000000000001", "playCount": 200000, "diggCount": 12000,
     "commentCount": 400, "shareCount": 300, "createTimeISO": "2026-11-25T10:00:00.000Z", "authorMeta": {"name": "a"},
     "text": "Túi kẹp nách chần bông dây xích #tuixach", "comments": [{"text": "giá bao nhiêu"}, {"text": "đẹp"}]},
    {"webVideoUrl": "https://www.tiktok.com/@b/video/7500000000000000002", "playCount": 90000, "diggCount": 5000,
     "commentCount": 100, "shareCount": 50, "createTimeISO": "2026-11-26T10:00:00.000Z", "authorMeta": {"name": "b"},
     "text": "Review túi kẹp nách xích khóa kéo"},
    {"webVideoUrl": "https://www.tiktok.com/@c/video/7500000000000000003", "playCount": 50000, "diggCount": 900,
     "commentCount": 10, "shareCount": 5, "createTimeISO": "2026-11-27T10:00:00.000Z", "authorMeta": {"name": "c"},
     "text": "Vlog đi chơi cuối tuần"},
    {"authorMeta": {"name": "profile-only"}},           # dòng hồ sơ, không phải video → bỏ
]
NEW_VIDEO = {"webVideoUrl": "https://www.tiktok.com/@d/video/7500000000000000004", "playCount": 300000, "diggCount": 20000,
             "commentCount": 600, "shareCount": 900, "createTimeISO": "2026-11-28T10:00:00.000Z", "authorMeta": {"name": "d"},
             "text": "Túi du lịch gấp gọn có ngăn giày"}
DOUYIN = [{"videoPageUrl": "https://www.douyin.com/video/7500000000000000010", "awemeId": "7500000000000000010",
           "playCount": 900000, "likeCount": 40000, "commentCount": 900, "shareCount": 1200,
           "publishedAt": "2026-11-20T08:00:00+08:00", "authorNickname": "店", "desc": "菱格腋下包 链条"}]
OFFERS = [
    {"offerId": 900001, "url": "https://detail.1688.com/offer/900001.html", "title": "菱格腋下包 链条 拉链", "price": 20,
     "priceTiers": [{"quantity": "2~49件", "price": 28}, {"quantity": "50~199件", "price": 25}, {"quantity": "≥200件", "price": 23}],
     "sellerName": "厂A"},
    {"offerId": 900002, "url": "https://detail.1688.com/offer/900002.html", "title": "腋下包 磁扣", "price": 18, "sellerName": "厂B"},
]
SHOPEE = [
    {"rowType": "suggestion", "title": "túi kẹp nách", "product_url": "https://shopee.vn/product/1/1"},
    {"rowType": "product_listing", "title": "Túi kẹp nách chần bông xích", "price": 239000, "sold": "1,2k", "rating_star": 4.8,
     "shop_name": "S1", "product_url": "https://shopee.vn/product/11/101"},
    {"rowType": "product_listing", "title": "Túi kẹp nách da trơn", "price": 199000, "sold": 800, "shop_name": "S2",
     "product_url": "https://shopee.vn/product/12/102"},
    {"rowType": "product_listing", "title": "Ốp điện thoại", "price": 30000, "sold": 9000, "shop_name": "S3",
     "product_url": "https://shopee.vn/product/13/103"},
]


class Fake:
    def __init__(self, tiktok):
        self.tiktok = tiktok
        self.calls = {"actor": [], "ai": []}

    def run_actor(self, actor, run_input, timeout=300):
        self.calls["actor"].append((actor, run_input))
        if "tiktok" in actor:
            assert run_input["searchQueries"] == ["túi kẹp nách"] and run_input["resultsPerPage"] == 30
            return self.tiktok
        if "douyin" in actor:
            assert run_input["searchQueries"] == ["腋下包"]
            assert run_input["publishTime"] == "halfYear", run_input   # không dùng "month" (quá ít kết quả)
            return DOUYIN
        if "1688" in actor:
            return OFFERS
        if "shopee" in actor:
            return SHOPEE
        raise AssertionError(actor)

    def ai(self, body):
        prompt = body["messages"][0]["content"]
        self.calls["ai"].append(prompt[:40])
        if "caption/hashtag" in prompt:
            vids = json.loads(prompt[prompt.rindex("Video:") + 6:])
            items = []
            for v in vids:
                c = v["caption"]
                if "kẹp nách" in c or "腋下包" in c:
                    items.append({"i": v["i"], "is_product": True, "canonical_key": "tui-kep-nach-chan-bong-xich",
                                  "product_name_vi": "Túi kẹp nách chần bông dây xích", "features": KEP,
                                  "zh_query": "菱格腋下包", "vi_query": "túi kẹp nách chần bông"})
                elif "du lịch" in c:
                    items.append({"i": v["i"], "is_product": True, "canonical_key": "tui-du-lich-gap-gon-ngan-giay",
                                  "product_name_vi": "Túi du lịch gấp gọn ngăn giày", "features": VI_DU_LICH,
                                  "zh_query": "折叠旅行包", "vi_query": "túi du lịch gấp gọn"})
                else:
                    items.append({"i": v["i"], "is_product": False})
            return json.dumps({"items": items})
        if "nguồn hàng 1688" in prompt:
            return '```json\n{"items":[{"i":0,"attributes":{"kiểu":"kẹp nách","họa tiết":"chần bông","dây":"xích","khóa":"khóa kéo"},"model_code":""},' \
                   '{"i":1,"attributes":{"kiểu":"kẹp nách","khóa":"nam châm"}}]}\n```'
        if "Phân loại từng listing" in prompt:
            return json.dumps({"items": [{"i": 0, "match": "cùng mẫu"}, {"i": 1, "match": "tương tự"}, {"i": 2, "match": "không liên quan"}]})
        raise AssertionError(prompt[:80])


class TestAuto(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["APIFY_TOKEN"] = "test"
        self.cfg = load_config(ROOT / "config.example.toml")
        self.cfg["run"].update(mode="auto", keywords=["túi kẹp nách"], categories=[], hide_seen=True)
        self._orig = apify.run_actor

    def tearDown(self):
        apify.run_actor = self._orig
        os.environ.pop("APIFY_TOKEN", None)

    def _run(self, fake, mem):
        apify.run_actor = fake.run_actor
        return run_pipeline(self.cfg, backend=mem, data_dir=self.tmp, history=History(self.tmp / "h.json"),
                            ai_transport=fake.ai)

    def test_tier_parsing(self):
        t = apify.parse_apify_tiers(OFFERS[0]["priceTiers"])
        self.assertEqual([(x.min_qty, x.max_qty, x.price_cny) for x in t], [(2, 49, 28), (50, 199, 25), (200, None, 23)])

    def test_auto_run_then_skip_seen_products(self):
        mem = MemoryBackend()
        f1 = Fake(TIKTOK_RUN1)
        s1 = self._run(f1, mem)
        self.assertEqual(s1["products"], 1, s1["top"])
        p = s1["products_obj"][0]
        self.assertEqual(len(p.videos), 3)                       # 2 TikTok + 1 Douyin cùng mẫu
        self.assertEqual({o.id for o in p.sources}, {"S-1688-900001", "S-1688-900002"})
        best = p.best_source
        self.assertEqual(best.url, OFFERS[0]["url"])
        self.assertEqual(best.unit_price_cny, 25)                # bậc 50–199 cho SL 50
        self.assertEqual(next(o for o in p.sources if o.id == "S-1688-900002").match_label, "Mẫu tương tự")
        self.assertEqual(len(p.listings), 2)                      # bỏ dòng gợi ý + listing không liên quan
        self.assertEqual(sorted(l.match_type for l in p.listings), ["Cùng mẫu", "Tương tự"])
        self.assertEqual(next(l for l in p.listings if l.match_type == "Cùng mẫu").sold, 1200)
        self.assertEqual(p.status, "Cần xác minh")               # nguồn tìm tự động chưa xác minh
        self.assertTrue(p.is_new)
        self.assertEqual(len(mem.tabs[TAB_PRODUCTS][1]), 1)

        # Lần 2: cùng kết quả tìm kiếm → sản phẩm đã gặp bị loại, không gọi AI nhận diện, không tìm 1688 lại
        f2 = Fake(TIKTOK_RUN1)
        s2 = self._run(f2, mem)
        self.assertEqual(s2["products"], 0)
        self.assertEqual(s2["seen_skipped"], ["Túi kẹp nách chần bông dây xích"])
        self.assertFalse(any("caption" in c for c in f2.calls["ai"]))
        self.assertFalse(any("1688" in a for a, _ in f2.calls["actor"]))
        self.assertEqual(len(mem.tabs[TAB_PRODUCTS][1]), 1)       # dòng cũ còn nguyên, không trùng

        # Lần 3: có thêm video sản phẩm mới → chỉ sản phẩm mới được xử lý
        f3 = Fake(TIKTOK_RUN1 + [NEW_VIDEO])
        s3 = self._run(f3, mem)
        self.assertEqual([x["name"] for x in s3["top"]], ["Túi du lịch gấp gọn ngăn giày"])
        self.assertEqual(len(mem.tabs[TAB_PRODUCTS][1]), 2)
        hist = json.loads((self.tmp / "h.json").read_text(encoding="utf-8"))
        self.assertEqual(len(hist["products"]), 2)
        self.assertEqual(hist["products"]["P-TUIKEPNACHCHANBONGXICH"]["times_seen"], 3)

    def test_show_seen_updates_same_row(self):
        mem = MemoryBackend()
        self._run(Fake(TIKTOK_RUN1), mem)
        self.cfg["run"]["hide_seen"] = False
        s2 = self._run(Fake(TIKTOK_RUN1), mem)
        self.assertEqual(s2["products"], 1)
        self.assertFalse(s2["products_obj"][0].is_new)
        h, rows = mem.tabs[TAB_PRODUCTS]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][h.index("Mới / Đã gặp")], "Đã gặp trước")

    def test_similar_product_with_new_key_is_recognised(self):
        mem = MemoryBackend()
        self._run(Fake(TIKTOK_RUN1), mem)
        # Lần sau AI đặt slug khác cho cùng mẫu, video cũng khác → vẫn nhận ra nhờ đặc điểm giống nhau
        other = dict(NEW_VIDEO, webVideoUrl="https://www.tiktok.com/@e/video/7500000000000000005",
                     text="Túi kẹp nách xinh lắm")
        f = Fake([other])
        orig_ai = f.ai

        def ai(body):
            out = json.loads(orig_ai(body))
            for it in out.get("items", []):
                if it.get("canonical_key"):
                    it["canonical_key"] = "tui-kep-nach-xich-mini"
            return json.dumps(out)
        f.ai = ai
        f.tiktok = [other]
        s = self._run(f, mem)
        self.assertEqual(s["products"], 0)
        self.assertEqual(len(s["seen_skipped"]), 1)

    def test_no_ai_key_groups_by_keyword(self):
        mem = MemoryBackend()
        f = Fake(TIKTOK_RUN1)
        apify.run_actor = f.run_actor
        s = run_pipeline(self.cfg, backend=mem, data_dir=self.tmp, history=History(self.tmp / "h2.json"))
        self.assertEqual(s["products"], 1)
        self.assertIn("chưa nhận diện mẫu", s["products_obj"][0].name)
        self.assertTrue(any(e["source"].startswith("Nhận diện sản phẩm") for e in s["skipped"]))

    def test_missing_token_is_skipped_not_crash(self):
        os.environ.pop("APIFY_TOKEN", None)
        apify.run_actor = self._orig
        s = run_pipeline(self.cfg, backend=MemoryBackend(), data_dir=self.tmp, history=History(self.tmp / "h3.json"))
        self.assertTrue(s["sink_ok"])
        self.assertTrue(any("APIFY_TOKEN" in e["detail"] for e in s["skipped"]))


if __name__ == "__main__":
    unittest.main()


class TestDouyin(unittest.TestCase):
    def setUp(self):
        os.environ["APIFY_TOKEN"] = "t"
        self.orig = apify.run_actor

    def tearDown(self):
        apify.run_actor = self.orig
        os.environ.pop("APIFY_TOKEN", None)

    def _run(self, douyin_items, publish_cfg):
        from scout import auto_search
        from scout.keywords import expand_keywords
        from scout.pipeline import RunLog, with_retry
        cfg = load_config(ROOT / "config.example.toml")
        cfg["auto"]["douyin"]["input"]["publishTime"] = publish_cfg   # cấu hình cũ trên máy người dùng
        seen = {}

        def run_actor(actor, inp, timeout=300):
            seen[actor] = inp
            return douyin_items if "douyin" in actor else []
        apify.run_actor = run_actor
        log = RunLog("r")
        vids, _ = auto_search.search_videos(cfg, expand_keywords(["túi kẹp nách"], cfg), {"douyin"}, log, with_retry)
        return vids, log, seen["khadinakbar/douyin-search-scraper"]

    def test_old_month_setting_is_widened_and_videos_mapped(self):
        vids, log, inp = self._run(DOUYIN, "month")
        self.assertEqual(inp["publishTime"], "halfYear")
        self.assertEqual(len(vids), 1)
        self.assertEqual(vids[0].platform, "douyin")
        self.assertEqual(vids[0].views, 900000)

    def test_zero_douyin_results_are_reported(self):
        vids, log, _ = self._run([], "{publish}")
        self.assertEqual(vids, [])
        e = [x for x in log.entries if x["source"].startswith("Apify Douyin")][-1]
        self.assertEqual(e["result"], "BỎ QUA")
        self.assertIn("0 kết quả", e["detail"])


class TestPendingSources(unittest.TestCase):
    """Sản phẩm chưa kịp tìm nguồn 1688 (vượt giới hạn) không bị coi là 'đã tìm xong'."""

    def setUp(self):
        os.environ["APIFY_TOKEN"] = "t"
        self.orig = apify.run_actor
        self.tmp = Path(tempfile.mkdtemp())
        self.mem = MemoryBackend()

    def tearDown(self):
        apify.run_actor = self.orig
        os.environ.pop("APIFY_TOKEN", None)

    def _run(self, tiktok, **run):
        cfg = load_config(ROOT / "config.example.toml")
        cfg["run"].update(mode="auto", keywords=["túi kẹp nách"], categories=[], hide_seen=True, user="Lan", **run)
        cfg["auto"]["max_products_per_run"] = 1
        f = Fake(tiktok)
        apify.run_actor = f.run_actor
        s = run_pipeline(cfg, backend=self.mem, data_dir=self.tmp, history=History(self.tmp / "h.json", backend=self.mem),
                         ai_transport=f.ai)
        return s, f

    def _sourced(self):
        h, rows = self.mem.tabs[TAB_PRODUCTS]
        return {r[h.index("Tên sản phẩm")]: str(r[h.index("Nguồn 1688 khớp nhất")] or "") for r in rows}

    def test_pending_product_is_not_hidden_next_time(self):
        self._run(TIKTOK_RUN1 + [NEW_VIDEO])
        links = self._sourced()
        self.assertEqual(sum(1 for v in links.values() if v), 1)             # chỉ 1 sản phẩm được tìm nguồn
        s2, f2 = self._run(TIKTOK_RUN1 + [NEW_VIDEO])
        self.assertEqual(len(s2["seen_skipped"]), 1)                          # sản phẩm đã có nguồn → loại
        self.assertEqual(s2["products"], 1)                                   # sản phẩm còn thiếu → xử lý tiếp
        self.assertTrue(all(self._sourced().values()))

    def test_fill_missing_sources_without_video_search(self):
        self._run(TIKTOK_RUN1 + [NEW_VIDEO])
        missing = [k for k, v in self._sourced().items() if not v]
        self.assertEqual(len(missing), 1)
        s, f = self._run([], fill_missing=True)
        self.assertFalse(any("tiktok" in a or "douyin" in a for a, _ in f.calls["actor"]))   # không tìm lại video
        self.assertTrue(any("1688" in a for a, _ in f.calls["actor"]))
        self.assertEqual([t["name"] for t in s["top"]], missing)
        self.assertTrue(all(self._sourced().values()))
        h, rows = self.mem.tabs["TỔNG HỢP"]
        newest = dict(zip(h, rows[0]))
        self.assertEqual(newest["Tên sản phẩm"], missing[0])
        self.assertTrue(str(newest["Link sản phẩm (1688)"]).startswith("https://detail.1688.com/"))
        self.assertTrue(newest["Lượt xem TikTok"])                            # số liệu video lấy lại từ tab VIDEO
        s3, _ = self._run([], fill_missing=True)
        self.assertEqual(s3["products"], 0)                                   # không còn sản phẩm thiếu link
