"""Kiểm thử AI Gemini (mô phỏng máy chủ Google) và chế độ tiết kiệm."""
import io
import json
import os
import sys
import unittest
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout import ai  # noqa: E402
from scout.config import apply_economy, load_config  # noqa: E402

KEYS = ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "SCOUT_AI_PROVIDER")


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class TestGemini(unittest.TestCase):
    def setUp(self):
        self.saved = {k: os.environ.pop(k, None) for k in KEYS}
        self.cfg = load_config(ROOT / "config.example.toml")
        self.cfg["ai"]["gemini_min_interval_sec"] = 0
        self.orig = ai.urllib.request.urlopen
        self.calls = []

    def tearDown(self):
        ai.urllib.request.urlopen = self.orig
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_provider_selection(self):
        self.assertIsNone(ai.provider(self.cfg))
        os.environ["GEMINI_API_KEY"] = "g"
        self.assertEqual(ai.provider(self.cfg), "gemini")
        os.environ["ANTHROPIC_API_KEY"] = "c"
        self.assertEqual(ai.provider(self.cfg), "claude")          # tự động: ưu tiên Claude khi có
        os.environ["SCOUT_AI_PROVIDER"] = "gemini"
        self.assertEqual(ai.provider(self.cfg), "gemini")

    def test_gemini_call_with_model_fallback(self):
        os.environ["GEMINI_API_KEY"] = "g-key"

        def urlopen(req, timeout=0):
            self.calls.append(req.full_url)
            self.assertEqual(req.headers.get("X-goog-api-key"), "g-key")
            body = json.loads(req.data)
            self.assertEqual(body["generationConfig"]["responseMimeType"], "application/json")
            if "gemini-3.5-flash-lite" in req.full_url:
                raise urllib.error.HTTPError(req.full_url, 404, "not found", {}, io.BytesIO(b"{}"))
            out = {"candidates": [{"content": {"parts": [{"text": '{"items":[{"i":0,"is_product":true,'
                                                          '"canonical_key":"tui-a","features":{"kiểu":"tote"}}]}'}]}}]}
            return FakeResp(json.dumps(out).encode())
        ai.urllib.request.urlopen = urlopen
        items = ai.identify_videos([{"i": 0, "platform": "tiktok_vn", "caption": "túi tote", "keyword": "túi"}], self.cfg)
        self.assertEqual(items[0]["canonical_key"], "tui-a")
        self.assertIn("gemini-3.5-flash-lite", self.calls[0])
        self.assertIn("gemini-3.8-flash", self.calls[1])

    def test_gemini_rate_limit_then_success(self):
        os.environ["GEMINI_API_KEY"] = "g"
        n = {"c": 0}

        def urlopen(req, timeout=0):
            n["c"] += 1
            if n["c"] == 1:
                raise urllib.error.HTTPError(req.full_url, 429, "quota", {"Retry-After": "0"}, io.BytesIO(b"{}"))
            return FakeResp(json.dumps({"candidates": [{"content": {"parts": [{"text": '{"items":[]}'}]}}]}).encode())
        ai.urllib.request.urlopen = urlopen
        self.assertEqual(ai.classify_listings({"name": "x"}, [{"i": 0, "title": "y"}], self.cfg), [])
        self.assertEqual(n["c"], 2)

    def test_no_key_raises_not_configured(self):
        with self.assertRaises(ai.AINotConfigured):
            ai.call_json("x", self.cfg)

    def test_economy_mode_caps_limits(self):
        cfg = apply_economy(load_config(ROOT / "config.example.toml"))
        a = cfg["auto"]
        self.assertEqual((a["videos_per_keyword"], a["comments_per_video"], a["max_products_per_run"]), (15, 10, 5))


if __name__ == "__main__":
    unittest.main()
