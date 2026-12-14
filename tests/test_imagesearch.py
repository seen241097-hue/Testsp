import base64
import unittest
from unittest import mock

from scout import imagesearch as im

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
DATA = "data:image/png;base64," + base64.b64encode(PNG).decode()


class TestImageSearch(unittest.TestCase):
    def test_describe_and_keyword_rows(self):
        def t(parts):
            self.assertIn("inline_data", parts[1])
            return '{"name_vi":"Túi đựng giày","vi":["túi đựng giày du lịch","túi đựng giày"],"zh":["旅行鞋袋","鞋子收纳袋"],"features":["vải dù"]}'
        raw, mime = im.decode_data_url(DATA)
        d = im.describe(raw, mime, {}, transport=t)
        rows = im.keyword_rows(d, 2)
        self.assertEqual(rows[0], {"vi": "túi đựng giày du lịch", "zh": "旅行鞋袋", "missing": []})
        self.assertEqual(rows[1]["zh"], "鞋子收纳袋")

    def test_bad_image(self):
        with self.assertRaises(im.ImageSearchError):
            im.decode_data_url("hello")

    def test_rank_scores_by_cover(self):
        vids = [{"id": "a", "cover": "u1", "platform": "douyin"}, {"id": "b", "cover": "u2", "platform": "tiktok_vn"},
                {"id": "c", "cover": "", "platform": "douyin"}]
        seen = []

        def t(parts):
            seen.append(sum(1 for p in parts if "inline_data" in p))
            return '[{"i":0,"score":92,"why":"cùng mẫu"},{"i":1,"score":20,"why":"khác loại"}]'
        with mock.patch.object(im, "_fetch", lambda url, p: (PNG, "image/png") if url else None):
            out = im.rank(PNG, "image/png", vids, {}, transport=t)
        self.assertEqual(out["a"]["score"], 92)
        self.assertEqual(out["b"]["score"], 20)
        self.assertNotIn("c", out)                         # không có ảnh bìa → không chấm
        self.assertEqual(seen, [3])                        # ảnh gốc + 2 ảnh bìa trong 1 lần gọi

    def test_full_search_uses_ai_keywords(self):
        from scout import videosearch
        got = {}

        def fake_vs(cfg, kw, plats, log, retry, hook=None, cancel=None, kw_rows=None):
            got["rows"] = kw_rows
            return {"keyword": kw, "videos": [{"id": "a", "cover_url": "u", "platform": "douyin", "views": 5}], "comments": []}
        with mock.patch.object(videosearch, "search", fake_vs), \
             mock.patch.object(videosearch, "save_cache", lambda r: got.setdefault("saved", r)), \
             mock.patch.object(im, "describe", lambda *a, **k: {"name_vi": "Túi", "vi": ["túi a"], "zh": ["包"], "features": []}), \
             mock.patch.object(im, "rank", lambda *a, **k: {"a": {"score": 88, "why": "giống"}}):
            res = im.search({}, DATA, {"douyin"}, None, None)
        self.assertEqual(got["rows"][0]["zh"], "包")
        self.assertEqual(res["videos"][0]["sim"], 88)
        self.assertTrue(got["saved"]["by_image"])
        from scout.models import Video
        d = videosearch.video_to_dict(Video(id="a", platform="douyin", url="u", keyword="k"))
        d.update(sim=88, sim_why="giống")
        self.assertEqual(videosearch.cards_with_sim({"videos": [d]})[0]["sim"], 88)
