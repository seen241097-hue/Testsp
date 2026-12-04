"""Tab Tìm video: tìm, hiển thị thẻ, chọn video rồi phân tích (không tìm lại video)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_auto import DOUYIN, TIKTOK_RUN1, Fake  # noqa: E402

from scout import videosearch  # noqa: E402
from scout.config import load_config  # noqa: E402
from scout.history import History  # noqa: E402
from scout.pipeline import RunLog, run_pipeline, with_retry  # noqa: E402
from scout.providers import apify  # noqa: E402
from scout.sheets.backends import MemoryBackend  # noqa: E402

COVER_ITEM = dict(TIKTOK_RUN1[0], videoMeta={"coverUrl": "https://p16.example/cover.jpg", "duration": 21})


class TestVideoSearch(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["PRODUCT_SCOUT_DATA"] = str(self.tmp)
        os.environ["APIFY_TOKEN"] = "t"
        self.orig = apify.run_actor

    def tearDown(self):
        apify.run_actor = self.orig
        os.environ.pop("PRODUCT_SCOUT_DATA", None)
        os.environ.pop("APIFY_TOKEN", None)

    def test_search_cards_cache_and_analyze_selected(self):
        f = Fake([COVER_ITEM] + TIKTOK_RUN1[1:])
        apify.run_actor = f.run_actor
        cfg = load_config(ROOT / "config.example.toml")
        res = videosearch.search(cfg, "túi kẹp nách", {"tiktok_vn", "douyin"}, RunLog("t"), with_retry)
        self.assertEqual(len(res["videos"]), 4)                     # 3 TikTok + 1 Douyin
        self.assertTrue((self.tmp / videosearch.CACHE_FILE).exists())
        cards = {c["id"]: c for c in videosearch.cards_from_result(videosearch.load_cache())}
        first = cards["V-tiktok_vn-7500000000000000001"]
        self.assertEqual((first["cover"], first["duration"]), ("https://p16.example/cover.jpg", 21))
        self.assertEqual(first["intent"], 1)                        # "giá bao nhiêu" là bình luận hỏi mua
        self.assertIsNone(first["product"])
        dy = cards["V-douyin-7500000000000000010"]
        self.assertEqual(dy["views"], 900000)

        # chọn 2 video kẹp nách → phân tích, không gọi lại bộ tìm video
        ids = ["V-tiktok_vn-7500000000000000001", "V-douyin-7500000000000000010"]
        vids, cmts = videosearch.selected(videosearch.load_cache(), ids)
        f2 = Fake([])
        apify.run_actor = f2.run_actor
        cfg["run"].update(mode="auto", keywords=["túi kẹp nách"], hide_seen=False, user="Lan")
        hist = History(self.tmp / "lich_su_san_pham.json")
        s = run_pipeline(cfg, backend=MemoryBackend(), data_dir=self.tmp, history=hist, ai_transport=f2.ai,
                         videos_in=vids, comments_in=cmts)
        self.assertFalse(any("tiktok" in a or "douyin" in a for a, _ in f2.calls["actor"]))
        self.assertEqual(s["products"], 1)
        p = s["products_obj"][0]
        self.assertEqual(len(p.videos), 2)
        self.assertEqual(next(v for v in p.videos if v.platform == "tiktok_vn").intent_counts.get("Hỏi giá"), 1)
        # thẻ video giờ hiện "Đã phân tích"
        cards = {c["id"]: c for c in videosearch.cards_from_result(videosearch.load_cache(), History(self.tmp / "lich_su_san_pham.json"))}
        self.assertEqual(cards[ids[0]]["product"]["name"], "Túi kẹp nách chần bông dây xích")
        self.assertIsNone(cards["V-tiktok_vn-7500000000000000003"]["product"])   # video vlog chưa phân tích

    def test_roundtrip_keeps_dates(self):
        v = apify.map_video(DOUYIN[0], "douyin", "túi", "túi")
        d = videosearch.video_from_dict(videosearch.video_to_dict(v))
        self.assertEqual(d.posted_at, v.posted_at)
        self.assertEqual(d.views, 900000)


if __name__ == "__main__":
    unittest.main()
