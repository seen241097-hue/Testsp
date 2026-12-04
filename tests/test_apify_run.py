"""Gọi Apify bất đồng bộ: theo dõi tiến độ, không bị cắt ở 5 phút, không tự chạy lại khi lỗi nặng."""
import os
import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout.pipeline import RunLog, with_retry  # noqa: E402
from scout.providers import apify  # noqa: E402


class FakeApi:
    def __init__(self, polls_before_done=3, final="SUCCEEDED"):
        self.n = polls_before_done
        self.final = final
        self.calls = []

    def __call__(self, method, path, body=None, timeout=60):
        self.calls.append((method, path))
        if method == "POST" and path.endswith("/runs"):
            return {"id": "r1", "defaultDatasetId": "d1", "status": "READY"}
        if path == "/actor-runs/r1":
            self.n -= 1
            return {"status": "RUNNING" if self.n > 0 else self.final, "statusMessage": "x"}
        if path == "/datasets/d1":
            return {"itemCount": 7}
        if path.startswith("/datasets/d1/items"):
            return [{"a": 1}, {"a": 2}]
        if path.endswith("/abort"):
            return {}
        raise AssertionError(path)


class TestRunActor(unittest.TestCase):
    def setUp(self):
        os.environ["APIFY_TOKEN"] = "t"
        self.orig_api, self.orig_sleep = apify._api, apify.time.sleep
        apify.time.sleep = lambda s: None

    def tearDown(self):
        apify._api, apify.time.sleep = self.orig_api, self.orig_sleep
        apify.set_progress()
        os.environ.pop("APIFY_TOKEN", None)

    def test_polls_until_done_and_reports_progress(self):
        api = FakeApi(3)
        apify._api = api
        seen = []
        apify.set_progress(lambda l, t: seen.append((l, t)), None, "TikTok · túi")
        self.assertEqual(apify.run_actor("clockworks/tiktok-scraper", {"q": 1}), [{"a": 1}, {"a": 2}])
        self.assertIn(("POST", "/acts/clockworks~tiktok-scraper/runs"), api.calls)
        self.assertTrue(any("đã lấy 7 kết quả" in t for _, t in seen))
        self.assertEqual(seen[-1], ("TikTok · túi", "xong · 2 kết quả"))

    def test_failed_run_is_not_retried(self):
        api = FakeApi(1, final="FAILED")
        apify._api = api
        log = RunLog("t")
        res, ok = with_retry(log, "Apify TikTok", lambda: apify.run_actor("a/b", {}))
        self.assertFalse(ok)
        self.assertEqual(sum(1 for m, p in api.calls if p.endswith("/runs")), 1)   # chỉ khởi chạy 1 lần
        self.assertEqual(log.entries[-1]["result"], "LỖI")
        self.assertIn("FAILED", log.entries[-1]["detail"])

    def test_cancel_aborts_run(self):
        api = FakeApi(100)
        apify._api = api
        ev = threading.Event()
        ev.set()
        apify.set_progress(None, ev, "x")
        log = RunLog("t")
        res, ok = with_retry(log, "Apify TikTok", lambda: apify.run_actor("a/b", {}))
        self.assertFalse(ok)
        self.assertIn(("POST", "/actor-runs/r1/abort"), api.calls)
        self.assertEqual(log.entries[-1]["result"], "BỎ QUA")

    def test_timeout_aborts_without_retry(self):
        api = FakeApi(10_000)
        apify._api = api
        t = [0.0]

        def mono():
            t[0] += 100
            return t[0]
        orig = apify.time.monotonic
        apify.time.monotonic = mono
        try:
            res, ok = with_retry(RunLog("t"), "x", lambda: apify.run_actor("a/b", {}, timeout=600))
        finally:
            apify.time.monotonic = orig
        self.assertFalse(ok)
        self.assertIn(("POST", "/actor-runs/r1/abort"), api.calls)
        self.assertEqual(sum(1 for m, p in api.calls if p.endswith("/runs")), 1)


if __name__ == "__main__":
    unittest.main()
