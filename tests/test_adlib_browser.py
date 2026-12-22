"""Quét Thư viện quảng cáo miễn phí: đọc JSON của trang, cuộn thêm, dừng khi bị chặn (trang giả, không gọi Facebook)."""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout import adlib_browser as ab  # noqa: E402
from scout import adlibrary as al  # noqa: E402
from scout.providers.apify import Cancelled  # noqa: E402


def ad(i):
    return {"ad_archive_id": str(10000 + i), "page_name": f"Shop {i}", "page_id": str(i), "is_active": True,
            "start_date": 1790000000, "collation_count": 2, "snapshot": {"body": {"text": f"túi đeo chéo {i}"}}}


def wrap(ids):
    return {"data": {"ad_library_main": {"search_results_connection": {
        "edges": [{"node": {"collated_results": [ad(i)]}} for i in ids]}}}}


PAGE = """<html><body><div style="height:3000px">Thư viện quảng cáo</div>
<script type="application/json">%s</script>
<script>let n=0;addEventListener("scroll",async()=>{if(n>=3)return;n++;await fetch("/api/graphql/?p="+n);
document.body.insertAdjacentHTML("beforeend",'<div style="height:2000px">x</div>')})</script></body></html>"""


class Site(BaseHTTPRequestHandler):
    cookies: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):  # noqa: N802
        Site.cookies.append(self.headers.get("Cookie"))
        code, body = 200, ""
        if self.path.startswith("/api/graphql"):
            p = int(self.path.split("=")[1])
            body = "for (;;);" + json.dumps(wrap(range(p * 5, p * 5 + 5))) + "\n" + json.dumps({"label": "x"})
        elif self.path == "/ok":
            body = PAGE % json.dumps(wrap(range(5)))
        elif self.path == "/none":
            body = "<body>Không có quảng cáo nào khớp với tiêu chí tìm kiếm</body>"
        elif self.path == "/odd":
            body = "<body>giao diện mới</body>"
        elif self.path == "/block":
            body = "<body>Bạn tạm thời bị chặn</body>"
        elif self.path == "/tologin":
            self.send_response(302)
            self.send_header("Location", "/login/?next=x")
            self.end_headers()
            return
        elif self.path.startswith("/429"):
            code = 429
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class TestParse(unittest.TestCase):
    def test_payload_shapes(self):
        ids = [a["ad_archive_id"] for a in ab.parse_payload("for (;;);" + json.dumps(wrap([1, 2])) + "\n" + json.dumps(wrap([3])))]
        self.assertEqual(ids, ["10001", "10002", "10003"])
        self.assertEqual(ab.parse_payload("<html>"), [])
        self.assertEqual(al.map_ad(ad(7))["page"], "Shop 7")          # cùng kiểu dữ liệu với bộ đọc có sẵn


class TestScan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patches = [mock.patch.object(ab, "HEADLESS", True), mock.patch.object(ab, "PAUSE", (0.5, 0.6)),
                       mock.patch.object(ab, "KEYWORD_PAUSE", (0.1, 0.2)), mock.patch.object(ab, "FIRST_WAIT", 2),
                       mock.patch.dict(os.environ, SCOUT_BROWSER_CHANNEL="auto")]
        for p in cls.patches:
            p.start()
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                ab._launch(pw).close()
        except Exception as e:  # noqa: BLE001
            for p in cls.patches:
                p.stop()
            raise unittest.SkipTest(f"không có trình duyệt: {e}")
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        for p in cls.patches:
            p.stop()

    def setUp(self):
        p = mock.patch.dict(os.environ, PRODUCT_SCOUT_DATA=tempfile.mkdtemp())
        p.start()
        self.addCleanup(p.stop)
        Site.cookies.clear()

    def fetch(self, *paths, limit=100, **kw):
        return ab.fetch([(p, self.base + p) for p in paths], limit, **kw)

    def test_scroll_collects_all_without_login(self):
        rows = self.fetch("/ok")
        self.assertEqual({r["ad_archive_id"] for r in rows}, {str(10000 + i) for i in range(20)})
        self.assertTrue(all(c is None for c in Site.cookies))           # phiên trắng, không mang cookie nào

    def test_limit(self):
        self.assertEqual(len(self.fetch("/ok", limit=7)), 7)

    def test_empty_and_unreadable(self):
        self.assertEqual(self.fetch("/none"), [])
        with self.assertRaisesRegex(RuntimeError, "đổi giao diện"):
            self.fetch("/odd")
        self.assertEqual(ab._block_until(), 0)

    def test_blocked_stops_and_rests(self):
        for path in ("/block", "/tologin", "/429"):
            (Path(os.environ["PRODUCT_SCOUT_DATA"]) / ab.BLOCK_FILE).unlink(missing_ok=True)
            with self.assertRaises(ab.Blocked):
                self.fetch(path)
        n = len(Site.cookies)
        with self.assertRaisesRegex(ab.Blocked, "đang nghỉ"):
            self.fetch("/ok")
        self.assertEqual(len(Site.cookies), n)                          # đang nghỉ thì không mở trang

    def test_blocked_later_keeps_earlier_results(self):
        self.assertEqual(len(self.fetch("/ok", "/block", "/ok")), 20)

    def test_cancel(self):
        c = threading.Event()
        c.set()
        with self.assertRaises(Cancelled):
            self.fetch("/ok", cancel=c)

    def test_search_uses_free_source(self):
        with mock.patch.object(al, "library_url", lambda *a: self.base + "/ok"):
            r = al.search({}, ["túi đeo chéo"], limit=20, source="free")
        self.assertEqual(len(r["ads"]), 20)
        self.assertIn("đúng từ khóa", r["ads"][0]["why"])


if __name__ == "__main__":
    unittest.main()
