"""Tab Tìm quảng cáo: đọc kết quả Thư viện quảng cáo Facebook, gộp mẫu trùng, chấm điểm, API."""
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout import adlibrary as al  # noqa: E402
from scout import auth, web  # noqa: E402
from scout.config import load_config  # noqa: E402
from scout.providers import apify  # noqa: E402

DAY = 86400


def raw(aid, page="Túi Lan", text="Túi tote canvas giá rẻ", days=5, count=1, group=None, **snap):
    """Đúng kiểu kết quả của actor mặc định (snake_case, ngày = giây epoch)."""
    return {"ad_archive_id": aid, "page_id": "99" + str(len(page)), "page_name": page, "is_active": True,
            "start_date": int(time.time()) - days * DAY - 3600, "collation_count": count, "collation_id": group,
            "publisher_platform": ["FACEBOOK"],
            "snapshot": dict({"body": {"text": text}, "cards": [], "images": [], "videos": [],
                              "link_url": "https://shop.example/tote", "cta_text": "Shop now"}, **snap)}


ITEMS = [
    raw("100001", days=2),
    raw("100002", page="Shop Hot", text="TÚI TOTE CANVAS bán chạy", days=80, count=9, group="g1",
        videos=[{"video_hd_url": "https://v.example/a.mp4", "video_preview_image_url": "https://v.example/a.jpg"}]),
    raw("100003", page="Shop Hot", text="lời khác", days=10, count=9, group="g1"),
    raw("100004", page="Nồi Cơm", text="Nồi cơm điện", days=80, count=9, link_url="javascript:alert(1)"),
    raw("100002"),
    {"error": "x"},
]


def wait(cond, t=10):
    end = time.time() + t
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.env = {k: os.environ.get(k) for k in ("PRODUCT_SCOUT_DATA", "APIFY_TOKEN")}
        os.environ.update(PRODUCT_SCOUT_DATA=self.tmp, APIFY_TOKEN="t")
        self.orig, self.calls = apify.run_actor, []

        def fake(actor, inp, timeout=None):
            self.calls.append((actor, inp))
            return ITEMS
        apify.run_actor = fake

    def tearDown(self):
        apify.run_actor = self.orig
        for k, v in self.env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


class TestSearch(Base):
    def test_search_ranks_and_dedupes(self):
        r = al.search({}, ["túi tote canvas"], limit=20)              # config cũ không có mục facebook_ads
        actor, inp = self.calls[0]
        self.assertEqual((actor, inp["limitPerSource"]), (al.DEFAULT_ACTOR, 20))
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(inp["urls"][0]["url"]).query)
        self.assertEqual((q["q"], q["country"], q["active_status"]), (["túi tote canvas"], ["VN"], ["active"]))
        self.assertEqual([a["id"] for a in r["ads"]], ["100002", "100001", "100004"])
        top = r["ads"][0]
        self.assertEqual((top["days"], top["variants"], top["kind"], top["image"]), (80, 9, "video", "https://v.example/a.jpg"))
        self.assertIn("đúng từ khóa", top["why"])
        self.assertEqual(r["ads"][2]["link"], "")                       # link không phải http(s) bị bỏ
        self.assertEqual(al.load_cache()["ads"], r["ads"])

    def test_example_config_same_as_default(self):
        c = load_config(ROOT / "config.example.toml")["auto"]["facebook_ads"]
        self.assertEqual((c["actor"], c["input"]), (al.DEFAULT_ACTOR, al.DEFAULT_INPUT))

    def test_camel_case_and_catalog_cards(self):
        a = al.map_ad({"adArchiveID": "555555", "pageName": "P", "isActive": False, "startDate": "2026-04-01", "endDate": "2026-04-11",
                       "collationCount": 3, "snapshot": {"body": {"text": "{{product.name}}"}, "cards": [
                           {"body": "Túi da", "title": "Mẫu 1", "resizedImageUrl": "https://i.example/1.jpg", "linkUrl": "https://x.vn"}]}})
        self.assertEqual((a["text"], a["title"], a["image"], a["link"]), ("Túi da", "Mẫu 1", "https://i.example/1.jpg", "https://x.vn"))
        self.assertEqual((a["start"], a["days"], a["active"], a["variants"]), ("01/04/2026", 10, False, 3))
        self.assertIsNone(al.map_ad({"snapshot": {}}))
        self.assertIsNone(al.map_ad({"ad_archive_id": "1');alert(1)"}))

    def test_unreadable_result_is_error_not_empty(self):
        apify.run_actor = lambda *a, **k: [{"error": "blocked"}]
        with self.assertRaisesRegex(RuntimeError, "blocked"):
            al.search({}, ["túi"])
        apify.run_actor = lambda *a, **k: []
        self.assertEqual(al.search({}, ["túi"])["ads"], [])

    def test_split_keywords(self):
        self.assertEqual(al.split_keywords(" túi  tote, Túi tote ;balo,"), ["túi tote", "balo"])
        self.assertEqual(len(al.split_keywords("a,b,c,d,e,f,g")), al.MAX_KEYWORDS)

    def test_permission(self):
        self.assertEqual(auth.perm_for("/api/adlib"), "vid")
        self.assertEqual(auth.perm_for("/api/adlib/search"), "vid")


class TestQuota(unittest.TestCase):
    """Apify báo hết hạn mức tháng → câu tiếng Việt dễ hiểu, không thử lại."""
    BODY = b'{"error":{"type":"platform-feature-disabled","message":"Monthly usage hard limit exceeded"}}'

    def run_with(self, limits):
        def opener(req, timeout=0):
            if req.full_url.endswith("/users/me/limits") and limits is not None:
                return io.BytesIO(json.dumps({"data": limits}).encode())
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, io.BytesIO(self.BODY))
        with mock.patch.dict(os.environ, APIFY_TOKEN="t"), mock.patch("urllib.request.urlopen", opener):
            with self.assertRaises(apify.QuotaExceeded) as c:
                apify.run_actor("a/b", {})
        return str(c.exception)

    def test_message_with_reset_date(self):
        m = self.run_with({"monthlyUsageCycle": {"endAt": "2027-01-04T23:59:59.999Z"},
                           "limits": {"maxMonthlyUsageUsd": 5}, "current": {"monthlyUsageUsd": 5.012}})
        self.assertIn("hết hạn mức tháng này (đã dùng 5.01/5.00 USD)", m)
        self.assertIn("05/01/2027", m)                                  # giờ VN
        self.assertNotIn("{", m)

    def test_message_when_limits_unavailable(self):
        self.assertIn("hết hạn mức", self.run_with(None))


class TestApi(Base):
    def setUp(self):
        super().setUp()
        self.srv, _ = web.make_server(port=0)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        wait(lambda: not web.LSTATE["running"])
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def call(self, path, body=None):
        req = urllib.request.Request(self.url.rstrip("/") + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"X-Scout": "1", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_search_flow(self):
        self.assertEqual(self.call("/api/adlib/search", {"keyword": " , "})[0], 400)
        self.assertEqual(self.call("/api/adlib/search", {"keyword": "túi tote", "limit": 3, "country": "??", "source": "apify"})[0], 202)
        self.assertTrue(wait(lambda: not self.call("/api/adlib")[1]["running"]))
        r = self.call("/api/adlib")[1]
        self.assertEqual((len(r["ads"]), r["error"], r["country"]), (3, None, "VN"))
        self.assertEqual(self.calls[0][1]["limitPerSource"], al.MIN_LIMIT)

    def test_cancel_keeps_old_result_and_blocks_second_run(self):
        al.search({}, ["cũ"])

        def slow(*a, **k):
            web.LCANCEL.wait(10)
            raise apify.Cancelled("dừng")
        apify.run_actor = slow
        self.assertEqual(self.call("/api/adlib/search", {"keyword": "mới", "source": "apify"})[0], 202)
        self.assertEqual(self.call("/api/adlib/search", {"keyword": "mới", "source": "apify"})[0], 409)
        self.call("/api/adlib/cancel", {})
        self.assertTrue(wait(lambda: not self.call("/api/adlib")[1]["running"]))
        r = self.call("/api/adlib")[1]
        self.assertEqual((r["keywords"], r["error"]), (["cũ"], None))

    def test_missing_token(self):
        os.environ.pop("APIFY_TOKEN")
        code, r = self.call("/api/adlib/search", {"keyword": "túi", "source": "apify"})
        self.assertEqual(code, 400)
        self.assertIn("Apify", r["error"])


if __name__ == "__main__":
    unittest.main()
