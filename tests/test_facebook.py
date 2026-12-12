"""Facebook: kết nối tài khoản, quét Page, chọn video chưa đăng, AI viết nội dung, đăng, lịch tự đăng."""
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout.facebook import content, service  # noqa: E402
from scout.facebook.graph import Graph, GraphError  # noqa: E402
from scout.facebook.poster import Poster  # noqa: E402
from scout.facebook.store import ST_APPROVED, ST_DONE, ST_ERROR, ST_REVIEW, Store, fingerprint  # noqa: E402
from scout.secretstore import protect, unprotect  # noqa: E402
from scout.sheets.backends import MemoryBackend  # noqa: E402
from scout.sheets.merge import merge_table  # noqa: E402
from scout.sheets.schema import POSTS  # noqa: E402
from scout.util import VN_TZ  # noqa: E402

PAGES = [{"id": "111", "name": "Túi Xinh Shop", "access_token": "PAGE_TOKEN_1", "tasks": ["CREATE_CONTENT", "MODERATE"],
          "username": "tuixinhshop", "picture": {"data": {"url": "https://x/p.jpg"}}},
         {"id": "222", "name": "Balo Rẻ", "access_token": "PAGE_TOKEN_2", "tasks": ["ANALYZE"]}]


class FakeGraph:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, params=None, data=None, headers=None, timeout=120, opener=None):
        self.calls.append((method, url, params, data if isinstance(data, dict) else "<file>", headers))
        if "oauth/access_token" in url:
            assert params["fb_exchange_token"] == "SHORT"
            return {"access_token": "LONG_USER", "expires_in": 5184000}
        if url.endswith("/me/permissions"):
            return {"data": [{"permission": p, "status": "granted"} for p in
                             ("pages_show_list", "pages_read_engagement", "pages_manage_posts")]}
        if url.endswith("/me"):
            return {"id": "999", "name": "Lê Anh"}
        if url.endswith("/me/accounts"):
            return {"data": PAGES[:1], "paging": {"next": "https://graph.facebook.com/next"}}
        if url == "https://graph.facebook.com/next":
            return {"data": PAGES[1:]}
        if url.endswith("/APPID/uploads"):
            assert params["access_token"] == "LONG_USER" and params["file_type"] == "video/mp4"
            return {"id": "upload:SESSION"}
        if url.endswith("/upload:SESSION"):
            assert headers["Authorization"] == "OAuth LONG_USER" and headers["file_offset"] == "0"
            return {"h": "HANDLE"}
        if url.endswith("/111/videos"):
            assert data["access_token"] == "PAGE_TOKEN_1" and data["fbuploader_video_file_chunk"] == "HANDLE"
            assert "m.me/tuixinhshop" in data["description"]
            return {"id": "VID1"}
        if "/VID1" in url:
            return {"permalink_url": "/tuixinhshop/videos/VID1/"}
        raise AssertionError(url)


class FakeWriter:
    def __init__(self):
        self.n = 0

    def write(self, path, page, hint=""):
        self.n += 1
        return {"product_name": "Túi kẹp nách", "title": "Túi kẹp nách chần bông", "caption": "Xinh xỉu luôn 😍\n✅ Da PU",
                "hashtags": ["#tuikepnach", "tuixachnu"]}


def make_video(folder: Path, name: str, payload: bytes):
    p = folder / name
    p.write_bytes(payload)
    return p


class TestFacebook(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["PRODUCT_SCOUT_DATA"] = str(self.tmp)
        self.vdir = self.tmp / "videos"
        self.vdir.mkdir()
        for i in range(3):
            v = make_video(self.vdir, f"video_{i}.mp4", f"video-{i}".encode() * 1000)
            os.utime(v, (1_700_000_000 + i, 1_700_000_000 + i))
        (self.vdir / "ghi_chu.txt").write_text("x")
        service._store, service._poster = Store(self.tmp / "facebook.json"), None
        self.g = FakeGraph()

    def tearDown(self):
        os.environ.pop("PRODUCT_SCOUT_DATA", None)
        service._store, service._poster = None, None

    def connect(self):
        return service.connect_account("APPID", "SECRET", "SHORT", graph=Graph(self.g))

    def test_secret_roundtrip(self):
        enc = protect("EAAG-secret")
        self.assertNotIn("EAAG-secret", enc)
        self.assertEqual(unprotect(enc), "EAAG-secret")

    def test_connect_scans_pages_and_encrypts_tokens(self):
        r = self.connect()
        self.assertEqual((r["account"], r["pages"], r["new_pages"]), ("Lê Anh", 2, 2))
        self.assertEqual(r["cannot_post"], ["Balo Rẻ"])
        raw = (self.tmp / "facebook.json").read_text(encoding="utf-8")
        for secret in ("LONG_USER", "PAGE_TOKEN_1", "SECRET"):
            self.assertNotIn(secret, raw)                       # không lưu token dạng chữ rõ
        st = service.store()
        self.assertEqual(st.page_token("111"), "PAGE_TOKEN_1")
        self.assertTrue(st.data["pages"]["111"]["can_post"])
        self.assertFalse(st.data["pages"]["222"]["can_post"])
        self.assertFalse(any("token" in p for p in st.public_pages()))

    def test_missing_permission_is_reported(self):
        g = self.g
        orig = g.__call__

        class G2(FakeGraph):
            def __call__(s, method, url, params=None, data=None, headers=None, timeout=120, opener=None):
                if url.endswith("/me/permissions"):
                    return {"data": [{"permission": "pages_show_list", "status": "granted"}]}
                return orig(method, url, params, data, headers, timeout)
        with self.assertRaises(ValueError) as cm:
            service.connect_account("APPID", "SECRET", "SHORT", graph=Graph(G2()))
        self.assertIn("pages_manage_posts", str(cm.exception))

    def test_prepare_review_publish_and_no_duplicates(self):
        self.connect()
        st = service.store()
        st.update_page("111", folder=str(self.vdir), rights_ok=True, extra_text="🚚 Freeship", hashtags="#shopxinh")
        logged = []
        poster = Poster(st, Graph(self.g), writer=FakeWriter(), sheet_logger=logged.append, user="Lan", sleep=lambda s: None)
        items = poster.prepare("111", 2)
        self.assertEqual([i["file"] for i in items], ["video_0.mp4", "video_1.mp4"])     # video cũ nhất trước
        it = items[0]
        self.assertEqual(it["status"], ST_REVIEW)
        self.assertIn("📩 Nhắn tin cho shop: https://m.me/tuixinhshop", it["caption"])
        self.assertIn("🚚 Freeship", it["caption"])
        self.assertIn("#tuikepnach #tuixachnu #shopxinh", it["caption"])
        done = poster.publish(it["id"])
        self.assertEqual(done["status"], ST_DONE, done["error"])
        self.assertEqual(done["url"], "https://www.facebook.com/tuixinhshop/videos/VID1/")
        self.assertEqual(logged[-1]["Người đăng"], "Lan")
        self.assertEqual(logged[-1]["Trạng thái"], "Đã đăng")
        # lần sau: video_0 (đã đăng) và video_1 (đang chờ) không bị chọn lại; đổi tên file cũng không lọt
        (self.vdir / "video_0.mp4").rename(self.vdir / "doi_ten.mp4")
        nxt = st.candidate_videos("111", 5)
        self.assertEqual([p.name for p, _ in nxt], ["video_2.mp4"])
        # Page khác: không đăng trùng giữa các Page khi bật mặc định
        st.update_page("222", folder=str(self.vdir), rights_ok=True)
        self.assertEqual([p.name for p, _ in st.candidate_videos("222", 5)], ["video_2.mp4"])
        st.data["settings"]["no_cross_page_dupes"] = False
        self.assertEqual(len(st.candidate_videos("222", 5)), 3)

    def test_rights_confirmation_required(self):
        self.connect()
        st = service.store()
        st.update_page("111", folder=str(self.vdir))
        with self.assertRaises(PermissionError):
            Poster(st, Graph(self.g)).prepare("111", 1)

    def test_publish_error_is_recorded(self):
        self.connect()
        st = service.store()
        st.update_page("111", folder=str(self.vdir), rights_ok=True)

        def bad(method, url, **kw):
            if url.endswith("/APPID/uploads"):
                raise GraphError("Facebook lỗi 190: token hết hạn", 190)
            return self.g(method, url, **kw)
        poster = Poster(st, Graph(lambda m, u, params=None, data=None, headers=None, timeout=120, opener=None:
                                  bad(m, u, params=params, data=data, headers=headers, timeout=timeout)),
                        writer=None, sleep=lambda s: None)
        it = poster.prepare("111", 1)[0]
        self.assertEqual(it["status"], ST_REVIEW)                    # không có Gemini → nội dung mẫu, luôn chờ duyệt
        self.assertIn("Chưa có khóa OpenAI", it["error"])
        res = poster.publish(it["id"])
        self.assertEqual(res["status"], ST_ERROR)
        self.assertIn("190", res["error"])
        self.assertEqual(st.data["posted"], {})

    def test_schedule_auto_publish_once_per_slot(self):
        self.connect()
        st = service.store()
        st.update_page("111", folder=str(self.vdir), rights_ok=True, times=["09:00", "20:00"], per_run=1, auto_publish=True)
        poster = Poster(st, Graph(self.g), writer=FakeWriter(), sleep=lambda s: None)
        t = datetime(2026, 12, 5, 9, 1, tzinfo=VN_TZ)
        self.assertEqual(poster.due_slots(t), [("111", "09:00")])
        self.assertEqual(poster.run_due(t), 1)
        self.assertEqual(sum(1 for q in st.data["queue"] if q["status"] == ST_DONE), 1)
        self.assertEqual(poster.run_due(t), 0)                          # cùng khung giờ không chạy lại
        self.assertEqual(poster.due_slots(datetime(2026, 12, 5, 19, 0, tzinfo=VN_TZ)), [])
        self.assertEqual(poster.due_slots(datetime(2026, 12, 5, 20, 5, tzinfo=VN_TZ)), [("111", "20:00")])

    def test_posts_tab_append(self):
        mem = MemoryBackend()
        for i in range(2):
            h, rows = mem.read(POSTS.name)
            headers, new_rows, _ = merge_table(POSTS, h, rows, [{"ID dòng": f"2026120{i}-x{i}", "Page": f"P{i}"}])
            mem.write(POSTS, headers, new_rows)
        h, rows = mem.tabs[POSTS.name]
        self.assertEqual([r[h.index("Page")] for r in rows], ["P1", "P0"])  # mới nhất ở trên


class TestGeminiVideo(unittest.TestCase):
    def test_upload_wait_write_delete(self):
        tmp = Path(tempfile.mkdtemp())
        v = tmp / "a.mp4"
        v.write_bytes(b"x" * 5000)
        calls = []

        def t(method, url, data=None, headers=None, timeout=300, want_headers=False):
            calls.append((method, url))
            if method == "POST" and url.endswith("/upload/v1beta/files"):
                return {}, {"x-goog-upload-url": "https://up/1"}
            if url == "https://up/1":
                return {"file": {"name": "files/abc", "uri": "https://g/files/abc", "state": "PROCESSING"}}
            if method == "GET" and url.endswith("files/abc"):
                return {"name": "files/abc", "uri": "https://g/files/abc", "state": "ACTIVE"}
            if url.endswith(":generateContent"):
                body = json.loads(data)
                self.assertEqual(body["contents"][0]["parts"][0]["file_data"]["file_uri"], "https://g/files/abc")
                return {"candidates": [{"content": {"parts": [{"text": '{"title":"T","caption":"C","hashtags":["#a"]}'}]}}]}
            if method == "DELETE":
                return {}
            raise AssertionError(url)
        g = content.GeminiVideo(key="k", transport=t, sleep=lambda s: None)
        g.INLINE_MAX = 1000                                                # video lớn → tải lên Files API
        out = g.write(v, {"name": "Shop"})
        self.assertEqual(out["caption"], "C")
        self.assertEqual(calls[-1][0], "DELETE")                          # xóa video trên Gemini sau khi dùng

    def test_prompt_forbids_invented_facts(self):
        p = content.prompt({"name": "Shop A", "style": "vui vẻ"})
        self.assertIn("KHÔNG bịa", p)
        self.assertIn("vui vẻ", p)


if __name__ == "__main__":
    unittest.main()
