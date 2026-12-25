"""Khách Pancake: nhận khoá, lọc thẻ có / loại trừ, ngày khách nhắn cuối, lỗi từng Page, Excel, API."""
import base64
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
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout import auth, pancake as pk, web  # noqa: E402

ACC = "ACCOUNT_TOKEN_abcdefghijklmnop"


def jwt(pid):
    return "aaaaaaaaaaaa." + base64.urlsafe_b64encode(json.dumps({"id": pid}).encode()).decode().rstrip("=") + ".sigsigsigsig"


def conv(i, tags, cust="2026-12-01T03:00:00.000000", upd=None, **kw):
    return dict({"id": f"c{i}", "type": "INBOX", "tags": tags, "from": {"id": "u", "name": f"Khách {i}"}, "snippet": "còn hàng không",
                 "updated_at": upd or cust or "2026-12-01T03:00:00", "last_customer_interactive_at": cust,
                 "recent_phone_numbers": [{"phone_number": "0900000001"}]}, **kw)


def wait(cond, t=15):
    end = time.time() + t
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.03)
    return False


class FakePancake:
    """Giả pages.fm: 2 loại khoá, 2 Page có mã thẻ khác nhau, trang 60 hội thoại."""

    def __init__(self):
        self.tags = {"P1": [{"id": 1, "text": "Chưa chốt đơn"}, {"id": 2, "text": "Báo hủy"}, {"id": 3, "text": "VIP"}],
                     "P2": [{"id": 7, "text": "CHƯA CHỐT ĐƠN"}, {"id": 1, "text": "Khác"}]}
        self.convs = {"P1": [conv(1, [1]), conv(2, [1, 2]), conv(3, [3])], "P2": [conv(20, [7]), conv(21, [1])]}
        self.filter_tags = True
        self.tag_500 = False
        self.fail = {}
        self.settings = {}
        self.calls = []

    def urlopen(self, req, timeout=0):
        u = urllib.parse.urlparse(req.full_url)
        q = dict(urllib.parse.parse_qsl(u.query))
        self.calls.append((req.get_method(), u.path, q))
        parts = u.path.split("/")
        if u.path == "/api/v1/pages":
            ok = q.get("access_token") == ACC
            return self._r({"success": True, "categorized": {"activated": [{"id": p, "name": f"Page {p}"} for p in self.tags]}} if ok else
                           {"success": False, "error_code": 102, "message": "Invalid access_token"})
        pid, what = parts[-2], parts[-1]
        public = "public_api" in u.path
        if pid not in self.tags or (q.get("page_access_token") != jwt(pid)) if public else (q.get("access_token") != ACC):
            return self._r({"success": False, "error_code": 102, "message": "Invalid access_token"})
        f = self.fail.get(pid)
        if f:
            raise urllib.error.HTTPError(req.full_url, f, "x", {}, io.BytesIO(b""))
        if what == "tags":
            return self._r({"tags": self.tags[pid]})
        if what == "settings":
            return self._r({"settings": {"tags": self.tags[pid], **self.settings.get(pid, {})}})
        tag = q.get("tags")
        if not public:                                  # API web: tags phải là JSON ("ALL" hoặc [mã số]), sai kiểu → 500 như thật
            try:
                tag = json.loads(tag)
                assert tag == "ALL" or isinstance(tag, list) and all(isinstance(x, int) for x in tag)
            except (AssertionError, TypeError, ValueError):
                raise urllib.error.HTTPError(req.full_url, 500, "x", {}, io.BytesIO(b"")) from None
            tag = "" if tag == "ALL" else tag[0]
        if tag and self.tag_500:
            raise urllib.error.HTTPError(req.full_url, 500, "x", {}, io.BytesIO(b""))
        rows = [c for c in self.convs[pid] if not (self.filter_tags and tag) or int(tag) in c["tags"]]
        ids = [c["id"] for c in rows]
        at = ids.index(q["last_conversation_id"]) + 1 if q.get("last_conversation_id") else int(q.get("current_count") or 0)
        return self._r({"success": True, "conversations": rows[at:at + 60]})

    @staticmethod
    def _r(d):
        return io.BytesIO(json.dumps(d).encode())


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.old = os.environ.get("PRODUCT_SCOUT_DATA")
        os.environ["PRODUCT_SCOUT_DATA"] = self.tmp
        self.api = FakePancake()
        real = urllib.request.urlopen

        def route(req, *a, **k):
            url = req if isinstance(req, str) else req.full_url
            return self.api.urlopen(req) if url.startswith(("https://pages.fm/", "https://pancake.vn/")) else real(req, *a, **k)
        for p in (mock.patch.object(urllib.request, "urlopen", route), mock.patch.object(pk, "GAP_S", 0),
                  mock.patch.object(pk, "MAX_CALLS", 50)):
            p.start()
            self.addCleanup(p.stop)
        pk.STATE.update(running=False, error="", pages=[], rows=[], done_at="", query=None, stopped=False)

    def tearDown(self):
        self.assertTrue(wait(lambda: not pk.STATE["running"]))
        if self.old is None:
            os.environ.pop("PRODUCT_SCOUT_DATA", None)
        else:
            os.environ["PRODUCT_SCOUT_DATA"] = self.old

    def run_scan(self, pages=("P1", "P2"), until="2026-12-05", include="chưa chốt đơn", exclude="báo huỷ"):
        pk.start({"pages": list(pages), "until": until, "include": include, "exclude": exclude})
        self.assertTrue(wait(lambda: not pk.STATE["running"]))
        return sorted(r["name"] for r in pk.STATE["rows"])


class TestPancake(Base):
    def test_account_token_and_tag_filter(self):
        self.assertEqual(pk.add_tokens(ACC), {"added": 2, "errors": []})
        self.assertNotIn(ACC, (Path(self.tmp) / "pancake.json").read_text())       # không lưu chữ thường
        self.assertEqual(self.run_scan(), ["Khách 1", "Khách 20"])                   # mỗi Page mã thẻ riêng; Báo hủy = báo huỷ
        self.assertTrue(all(m == "GET" for m, _, _ in self.api.calls))               # chỉ đọc
        self.assertEqual(pk.STATE["rows"][0]["phones"], ["0900000001"])

    def test_page_tokens(self):
        r = pk.add_tokens(jwt("P1") + "\n" + "P2 " + jwt("P2") + "\nsai\n" + jwt("P9x"), {"P1": "Shop Một"})
        self.assertEqual((r["added"], len(r["errors"])), (2, 2))
        self.assertEqual([p["name"] for p in pk.public()["saved"]], ["P2", "Shop Một"])
        self.assertEqual(self.run_scan(), ["Khách 1", "Khách 20"])
        self.assertTrue(any("/public_api/v2/" in p for _, p, _ in self.api.calls))

    def test_paging_both_tokens(self):
        self.api.convs["P1"] = [conv(i, [1]) for i in range(150)]
        for t in (ACC, jwt("P1")):
            pk.add_tokens(t)
            self.assertEqual(len(self.run_scan(["P1"])), 150)

    def test_server_ignoring_tag_filter_still_correct(self):
        self.api.filter_tags = False
        self.api.convs["P1"] += [conv(i, [1]) for i in range(100, 200)]
        pk.add_tokens(ACC)
        self.assertEqual(len(self.run_scan(["P1"])), 101)

    def test_tag_query_failing_falls_back_to_full_read(self):
        self.api.tag_500 = True
        pk.add_tokens(ACC)
        with mock.patch.object(pk._get, "__defaults__", (lambda s: None,)):
            self.assertEqual(self.run_scan(), ["Khách 1", "Khách 20"])
        self.assertEqual([p["error"] for p in pk.STATE["pages"]], ["", ""])

    def test_cutoff_is_vietnam_end_of_day_and_uses_customer_time(self):
        self.api.convs["P1"] = [
            conv(1, [1], cust="2026-12-05T16:59:00.000000"),                         # 23:59 ngày 5/12 giờ VN
            conv(2, [1], cust="2026-12-05T17:01:00.000000"),                         # 00:01 ngày 6/12 giờ VN
            conv(3, [1], cust="2026-12-01T01:00:00", upd="2026-12-20T01:00:00"),     # shop nhắn sau, khách thì từ 1/12
            conv(4, [1], cust=None, upd="2026-12-02T01:00:00"),                      # không rõ, nhưng mọi động tĩnh đều trước hạn
            conv(5, [1], cust=None, upd="2026-12-20T01:00:00"),                      # không rõ → không đoán
            conv(6, [1], type="COMMENT")]
        pk.add_tokens(ACC)
        self.assertEqual(self.run_scan(["P1"]), ["Khách 1", "Khách 3", "Khách 4"])
        self.assertEqual(pk.STATE["pages"][0]["unsure"], 1)
        self.assertEqual([r["name"] for r in pk.STATE["rows"] if r["approx"]], ["Khách 4"])

    def test_one_page_error_is_shown_not_hidden(self):
        pk.add_tokens(ACC)
        self.api.fail["P2"] = 400
        self.assertEqual(self.run_scan(), ["Khách 1"])
        err = {p["page_id"]: p["error"] for p in pk.STATE["pages"]}
        self.assertEqual(err["P1"], "")
        self.assertIn("400", err["P2"])
        self.assertNotIn(ACC, json.dumps(pk.public(), ensure_ascii=False))

    def test_missing_tag_is_reported(self):
        self.api.tags["P2"] = [{"id": 1, "text": "Khác"}]
        pk.add_tokens(ACC)
        self.run_scan()
        self.assertIn("không có thẻ cần lọc", {p["page_id"]: p["note"] for p in pk.STATE["pages"]}["P2"])

    def test_excel_no_formula(self):
        from openpyxl import load_workbook
        self.api.convs["P1"] = [conv(1, [1], **{"from": {"name": '=HYPERLINK("http://x")'}})]
        pk.add_tokens(ACC)
        self.run_scan(["P1"])
        wb = load_workbook(io.BytesIO(pk.export_xlsx()))
        self.assertEqual(wb["Khach"]["B2"].data_type, "s")
        self.assertEqual(wb["Khach"]["D2"].value, "2026-12-01 10:00")
        self.assertEqual(wb["Theo Page"]["C2"].value, 1)

    def test_quick_replies(self):
        with self.assertRaisesRegex(pk.PancakeError, "khoá tài khoản"):
            pk.quick_start(["P1"])
        pk.add_tokens(ACC)
        same = {"shortcut": "gia", "message": "Dạ túi <b>279k</b><br>ship 30k &amp; đổi trả"}
        self.api.settings = {"P1": {"quick_replies": [same, {"title": "=anh", "messages": [{"message": "Mẫu đây ạ", "photos": [{"url": "x"}, {"url": "y"}]}]}],
                                    "secret_token": "KHONG_LUU"}, "P2": {"quick_replies": [same]}}
        pk.quick_start(["P1", "P2"])
        self.assertTrue(wait(lambda: not pk.QSTATE["running"]))
        d = pk.quick()
        self.assertEqual(d["items"], [{"shortcut": "gia", "text": "Dạ túi 279k\nship 30k & đổi trả", "photos": 0, "pages": ["Page P1", "Page P2"]},
                                      {"shortcut": "=anh", "text": "Mẫu đây ạ", "photos": 2, "pages": ["Page P1"]}])
        self.assertIn("Chưa chốt đơn", d["pages"][0]["tags"])
        self.assertNotIn("KHONG_LUU", pk._quick_file().read_text(encoding="utf-8"))
        self.assertTrue(all(m == "GET" for m, _, _ in self.api.calls))                                       # chỉ đọc
        from openpyxl import load_workbook
        c = load_workbook(io.BytesIO(pk.quick_xlsx()))["Tra loi nhanh"]["A3"]
        self.assertEqual((c.value, c.data_type), ("=anh", "s"))
        self.api.settings = {"P1": {"la_lung": 1}}                                                             # không thấy → ghi tên mục để dò
        self.api.fail = {"P2": 404}
        pk.quick_start(["P1", "P2"])
        self.assertTrue(wait(lambda: not pk.QSTATE["running"]))
        p1, p2 = pk.quick()["pages"]
        self.assertEqual((p1["count"], "la_lung" in p1["fields"], p2["error"]), (0, True, "Pancake báo lỗi 404"))
        pk.clear_tokens()
        self.assertEqual(pk.quick()["items"], [])

    def test_api_and_permission(self):
        self.assertEqual(auth.perm_for("/api/pancake/start"), "inbox")
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def call(path, body=None):
            req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", "X-Scout": "1"})
            try:
                with urllib.request.urlopen(req, timeout=15) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                return e.code, e.read()
        self.assertEqual(call("/api/pancake/start", {"until": "2026-12-05", "pages": ["P1"]})[0], 400)       # chưa có khoá
        self.assertEqual(call("/api/pancake/key", {"text": "x"})[0], 400)
        self.assertEqual(call("/api/pancake/key", {"text": ACC})[0], 200)
        self.assertEqual(call("/api/pancake/start", {"until": "", "pages": ["P1"]})[0], 400)
        self.assertEqual(call("/api/pancake/start", {"until": "2026-12-05", "pages": ["P1"], "include": "chưa chốt đơn"})[0], 202)
        self.assertTrue(wait(lambda: not pk.STATE["running"]))
        self.assertEqual(json.loads(call("/api/pancake")[1])["total"], 2)
        self.assertEqual(call("/api/pancake/export")[1][:2], b"PK")
        self.assertEqual(call("/api/pancake/quick", {"pages": ["P1"]})[0], 202)
        self.assertTrue(wait(lambda: not pk.QSTATE["running"]))
        self.assertEqual(call("/api/pancake/quick_export")[1][:2], b"PK")
        self.assertEqual(call("/api/pancake/clear", {})[0], 200)
        self.assertEqual(json.loads(call("/api/pancake")[1])["saved"], [])


if __name__ == "__main__":
    unittest.main()
