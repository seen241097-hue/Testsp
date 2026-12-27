"""Giống ReelHub: tài khoản trình duyệt, Quản lý Page/Nhân sự, Tạo Reels hàng loạt, giới hạn/ngày,
và đăng Reel bằng trình duyệt thật (Playwright) trên một trang soạn Reels giả lập chạy cục bộ."""
import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout.facebook import browser as fbb  # noqa: E402
from scout.facebook import content, service  # noqa: E402
from scout.facebook.poster import Poster  # noqa: E402
from scout.facebook.store import ST_APPROVED, ST_DONE, ST_ERROR, ST_REVIEW, Store  # noqa: E402

from tests.test_facebook import FakeWriter, make_video  # noqa: E402

UID = "100008303523695"
PAGES = [{"id": "501", "name": "AUDI SHOP - Chuyên Túi", "tasks": ["CREATE_CONTENT"]},
         {"id": "502", "name": "Balo Rẻ", "tasks": ["CREATE_CONTENT"]}]


class FakeBrowser:
    def __init__(self, fail_on=None):
        self.posts = []
        self.fail_on = fail_on or set()

    def post_reel(self, key, page_id, video, caption, headless=True, progress=None):
        if progress:
            progress("tai", "done", "ok")
        if Path(video).name in self.fail_on:
            if progress:
                progress("dang", "doing", "bấm")
            raise fbb.BrowserError("Lỗi ở bước bấm Chia sẻ: hết thời gian")
        self.posts.append((key, page_id, Path(video).name, caption, headless))
        return {"url": f"https://www.facebook.com/{page_id}/reels/", "video_id": ""}

    stories_fail = 0

    def post_story_api(self, key, page_id, video, page_token="", progress=None):
        if progress:
            progress("story", "doing", "", sub="Story: tải video lên")
        if self.stories_fail:
            self.stories_fail -= 1
            raise fbb.BrowserError("Facebook từ chối Story: tạm lỗi")
        self.__dict__.setdefault("stories", []).append((page_id, Path(video).name))
        return {"post_id": f"S_{Path(video).stem}", "video_id": "1"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["PRODUCT_SCOUT_DATA"] = str(self.tmp)
        service._store, service._poster = Store(self.tmp / "facebook.json"), None
        self.st = service.store()

    def tearDown(self):
        os.environ.pop("PRODUCT_SCOUT_DATA", None)
        service._store, service._poster = None, None


class TestReelsFlow(Base):
    def setUp(self):
        super().setUp()
        self.st.upsert_browser_account(UID, "Anh Lê", "Lan")
        added, total = self.st.set_browser_pages(UID, PAGES)
        self.assertEqual((added, total), (2, 2))
        self.root = self.tmp / "Video"

    def test_browser_pages_default_to_reels_and_keep_api_owner(self):
        p = self.st.data["pages"]["501"]
        self.assertEqual((p["method"], p["browser_account"], p["caption_mode"]), ("browser", UID, "ai"))
        acc = self.st.public_accounts()[0]
        self.assertEqual((acc["browser"], acc["api"], acc["pages"]), (True, False, 2))
        # Quét lại không đổi cách đăng người dùng đã chọn
        self.st.update_page("501", method="api")
        self.st.set_browser_pages(UID, PAGES)
        self.assertEqual(self.st.data["pages"]["501"]["method"], "api")

    def test_folders_bulk_roles_and_batch_with_daily_cap(self):
        n = service.make_page_folders(["501", "502"], str(self.root))
        self.assertEqual(n, 2)
        d1 = Path(self.st.data["pages"]["501"]["folder"])
        self.assertEqual(d1, self.root / "AUDI SHOP - Chuyên Túi")
        self.assertTrue(d1.is_dir())
        for i in range(4):
            v = make_video(d1, f"Túi kẹp nách xinh #tuixach #fyp 72345678901{i}.mp4", f"v{i}".encode() * 900)
            os.utime(v, (1_700_000_000 + i, 1_700_000_000 + i))
        (d1 / "Túi kẹp nách xinh #tuixach #fyp 723456789010.txt").write_text("Túi kẹp nách da PU 🔥 #tuikepnach", encoding="utf-8")
        self.assertEqual(self.st.bulk_update(["501", "502"], poster="Lan", owner="Anh", group="Túi nữ", rights_ok=True), 2)
        self.st.data["settings"].update(max_per_page_day=2, gap_sec=0, trash_posted=True, msg_link=False)
        fb = FakeBrowser()
        poster = Poster(self.st, writer=FakeWriter(), user="Lan", sleep=lambda s: None, browser=fb)
        res = poster.batch(["501", "502"], 3, caption_mode="original", publish=True)
        self.assertEqual(res["items"], 3)                                     # Page 502 chưa có video
        self.assertEqual(len(fb.posts), 2)                                     # giới hạn 2 bài/Page/ngày
        key, pid, name, caption, headless = fb.posts[0]
        self.assertEqual((key, pid, headless), (f"fb_{UID}", "501", True))
        self.assertEqual(caption, "Túi kẹp nách da PU 🔥\n\n#tuikepnach")      # mô tả gốc từ file .txt
        self.assertNotIn("m.me", caption)
        self.assertEqual(fb.posts[1][3], "Túi kẹp nách xinh\n\n#tuixach #fyp")   # mô tả gốc từ tên file
        left = [q for q in self.st.data["queue"] if q["status"] == ST_APPROVED]
        self.assertEqual(len(left), 1)                                         # bài thứ 3 chờ ngày sau
        self.assertTrue(any("2/2" in e["text"] for e in poster.events))
        posted = [e for es in self.st.data["posted"].values() for e in es]
        self.assertEqual({(e["poster"], e["method"]) for e in posted}, {("Lan", "browser")})
        self.assertTrue((d1 / "_da_dang").is_dir() or os.name == "nt")          # đã chuyển video đã đăng
        self.assertEqual(self.st.data["batch"]["items"].__len__(), 3)

    def test_schedule_steps_and_messenger_button(self):
        from datetime import timedelta
        from scout.util import now_vn
        d1 = self.root / "p1"
        d1.mkdir(parents=True)
        for i in range(3):
            make_video(d1, f"v{i}.mp4", f"x{i}".encode() * 900)
        self.st.bulk_update(["501"], rights_ok=True, folder=str(d1), post_type="video")
        self.st.data["settings"].update(gap_sec=0, msg_link=False, max_per_page_day=9)

        class CtaBrowser(FakeBrowser):
            def __init__(self):
                super().__init__()
                self.cta, self.fail = [], True

            def post_video_cta(self, key, page_id, video, caption, title="", page_token="", progress=None, cta=True,
                               schedule_ts=0):
                progress("tai", "doing", "lấy quyền")
                if self.fail:
                    raise fbb.BrowserError("không lấy được mã Page")
                progress("hen" if schedule_ts else "dang", "doing", "ok")
                progress("hen" if schedule_ts else "dang", "done", "ok")
                self.cta.append((Path(video).name, schedule_ts))
                return {"url": "u", "video_id": "9"}

            def post_video(self, key, page_id, video, caption, headless=True, progress=None):
                return self.post_reel(key, page_id, video, caption, headless, progress)

            def post_reel_api(self, key, page_id, video, caption, page_token="", progress=None, schedule_ts=0):
                return self.post_video_cta(key, page_id, video, caption, "", page_token, progress, False, schedule_ts)
        fb = CtaBrowser()
        self.st.data["settings"]["fb_schedule"] = False                       # phần đầu: app tự đăng đúng giờ
        poster = Poster(self.st, writer=FakeWriter(), user="Lan", sleep=lambda s: None, browser=fb)
        later = (now_vn() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
        poster.batch(["501"], 3, caption_mode="original", publish=True, schedule_start=later, schedule_every=30)
        q = sorted(self.st.data["queue"], key=lambda x: x["scheduled_at"])
        self.assertEqual([x["status"] for x in q], [ST_APPROVED] * 3)              # chưa tới giờ → chưa đăng
        self.assertEqual(fb.posts, [])
        self.assertEqual(q[1]["scheduled_at"][11:], (now_vn() + timedelta(hours=2, minutes=30)).strftime("%H:%M"))
        self.assertTrue(all(x["steps"]["chon"]["st"] == "done" and "Hẹn đăng" in x["steps"]["lich"]["note"] for x in q))
        self.assertEqual(poster.due_scheduled(), [])
        self.assertEqual(len(poster.due_scheduled(now_vn() + timedelta(hours=2, minutes=1))), 1)
        past = (now_vn() - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M")
        self.st.set_schedule([q[0]["id"]], past)
        self.assertEqual(poster.publish_approved(due_only=True), 1)               # chỉ bài đã tới giờ
        a = self.st.get_item(q[0]["id"])
        self.assertEqual(a["status"], ST_DONE)
        self.assertEqual([a["steps"][k]["st"] for k in ("chon", "lich", "hen", "tai", "xacnhan")], ["done"] * 5)
        self.assertEqual(len(fb.posts), 1)                                       # không gắn được nút → đăng thường
        fb.fail = False
        self.st.set_schedule([q[1]["id"]], "")                                    # bỏ hẹn → đăng ngay
        poster.publish_approved()
        self.assertEqual(fb.cta, [(q[1]["file"], 0)])
        self.assertEqual(self.st.get_item(q[1]["id"])["steps"]["hen"]["st"], "skip")
        self.assertEqual(self.st.get_item(q[2]["id"])["status"], ST_APPROVED)    # vẫn chờ giờ hẹn
        # Hẹn giờ thẳng trên Facebook: tải lên ngay, Facebook tự đăng (tắt máy được)
        self.st.data["settings"]["fb_schedule"] = True
        self.assertEqual(poster.fb_schedule_pending(), 1)
        c = self.st.get_item(q[2]["id"])
        self.assertEqual(c["status"], "Đã hẹn trên Facebook")
        self.assertEqual(c["steps"]["hen"]["st"], "done")
        self.assertGreater(fb.cta[-1][1], 0)
        self.assertEqual(poster.fb_schedule_pending(), 0)                         # không hẹn lại lần 2
        self.assertEqual(poster.publish_approved(), 0)
        # Không hẹn được → quay về để app tự đăng đúng giờ, không thử lại liên tục
        self.st.set_schedule([q[0]["id"]], "")
        self.st.update_item(q[0]["id"], status=ST_APPROVED)
        self.st.set_schedule([q[0]["id"]], later)
        fb.fail = True
        self.assertEqual(poster.fb_schedule_pending(), 0)
        a = self.st.get_item(q[0]["id"])
        self.assertEqual((a["status"], a["steps"]["hen"]["st"]), (ST_APPROVED, "error"))
        self.assertTrue(a.get("fb_sched_fail"))

    def test_reel_permission_denied_falls_back_to_fb_video_schedule(self):
        """Facebook từ chối hẹn Reels ((#10) Permission Denied) → vẫn hẹn trên Facebook dạng video bài viết (máy tắt vẫn đăng)."""
        from datetime import timedelta
        from scout.util import now_vn
        d1 = self.root / "rp"
        d1.mkdir(parents=True)
        for i in range(4):
            make_video(d1, f"r{i}.mp4", f"r{i}".encode() * 900)
        self.st.bulk_update(["501"], rights_ok=True, folder=str(d1), post_type="reel")
        self.st.data["settings"].update(gap_sec=0, msg_button=False, msg_link=False, max_per_page_day=9, fb_schedule=False, story=False)

        class DenyReels(FakeBrowser):
            def __init__(self):
                super().__init__()
                self.reel_calls, self.cta, self.cta_fail = 0, [], False

            def post_reel_api(self, key, page_id, video, caption, page_token="", progress=None, schedule_ts=0):
                self.reel_calls += 1
                raise fbb.BrowserError("Facebook từ chối: (#10) Permission Denied")

            def post_video_cta(self, key, page_id, video, caption, title="", page_token="", progress=None, cta=True, schedule_ts=0):
                if self.cta_fail:
                    raise fbb.BrowserError("Không lấy được quyền đăng của Page")
                self.cta.append((Path(video).name, schedule_ts, cta))
                return {"url": "u", "video_id": "V"}
        fb = DenyReels()
        texts = []
        self.st.hooks.append(lambda ev, q: texts.append(q.get("text")) if ev == "text" else None)
        poster = Poster(self.st, writer=FakeWriter(), user="Lan", sleep=lambda s: None, browser=fb)
        later = (now_vn() + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M")
        poster.batch(["501"], 3, caption_mode="original", publish=True, schedule_start=later, schedule_every=60)
        q = sorted(self.st.data["queue"], key=lambda x: x["scheduled_at"])
        # bài cũ đã bị từ chối quyền (bản trước) → được hẹn lại 1 lần bằng cách mới
        self.st.update_item(q[2]["id"], fb_sched_fail="Facebook từ chối: (#10) Permission Denied")
        self.st.data["settings"]["fb_schedule"] = True
        self.assertEqual(poster.fb_schedule_pending(), 3)
        self.assertEqual(fb.reel_calls, 1)                       # từ chối 1 lần → các bài sau đi thẳng dạng video
        self.assertEqual(len(fb.cta), 3)
        self.assertTrue(all(ts > 0 and not cta for _, ts, cta in fb.cta))  # hẹn giờ thật trên Facebook, nút đang tắt
        for x in q:
            it = self.st.get_item(x["id"])
            self.assertEqual((it["status"], it.get("sched_as")), ("Đã hẹn trên Facebook", "video"))
            self.assertIn("dạng video bài viết", it["steps"]["hen"]["note"])
        self.assertEqual(texts, [])
        # lỗi khác (không phải quyền) → app tự đăng, báo Telegram 1 tin tổng hợp
        fb.cta_fail = True
        poster.batch(["501"], 1, caption_mode="original", publish=True,
                     schedule_start=(now_vn() + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M"))
        self.assertEqual(poster.fb_schedule_pending(), 0)
        old_ids = {x["id"] for x in q}
        z = next(x for x in self.st.data["queue"] if x["id"] not in old_ids)
        self.assertEqual(z["status"], ST_APPROVED)
        self.assertEqual(len(texts), 1)
        self.assertIn("1 bài KHÔNG hẹn được trên Facebook", texts[0])
        self.assertIn("cần mở máy", texts[0])
        self.assertEqual(poster.fb_schedule_pending(), 0)        # không thử lại liên tục, không báo lặp
        self.assertEqual(len(texts), 1)

    def test_every_post_gets_button_and_no_link(self):
        """Bật nút: bài chọn Reels (đăng ngay lẫn hẹn giờ) đều đăng dạng video có nút; bài soạn từ trước còn link thì bỏ link."""
        from datetime import timedelta
        from scout.util import now_vn
        d1 = self.root / "nut"
        d1.mkdir(parents=True)
        for i in range(3):
            make_video(d1, f"n{i}.mp4", f"n{i}".encode() * 900)
        self.st.bulk_update(["501"], rights_ok=True, folder=str(d1), post_type="reel")
        self.st.data["settings"].update(gap_sec=0, max_per_page_day=9, story=False)

        class B(FakeBrowser):
            cta: list = []

            def post_reel_api(self, *a, **k):
                raise AssertionError("không được hẹn dạng Reels")

            def post_video_cta(self, key, page_id, video, caption, title="", page_token="", progress=None, cta=True, schedule_ts=0):
                self.cta.append((caption, cta, bool(schedule_ts)))
                return {"url": "u", "video_id": "V"}
        fb = B()
        poster = Poster(self.st, writer=FakeWriter(), user="Lan", sleep=lambda s: None, browser=fb)
        poster.batch(["501"], 2, caption_mode="original", publish=False)
        a, b = self.st.data["queue"]
        old = "Túi xinh\n\n📩 Nhắn tin cho shop: https://m.me/tuixinh\n\n#tui"
        for x in (a, b):
            self.st.update_item(x["id"], caption=old, status=ST_APPROVED)
        self.st.set_schedule([b["id"]], (now_vn() + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M"))
        self.assertEqual(poster.fb_schedule_pending(), 1)
        poster.publish_approved()
        self.assertEqual(fb.cta, [("Túi xinh\n\n#tui", True, True), ("Túi xinh\n\n#tui", True, False)])
        self.assertEqual(fb.posts, [])

    def test_strip_msg_link(self):
        f = content.strip_msg_link
        self.assertEqual(f("A\n👉 https://m.me/shop\nB"), "A\nB")
        self.assertEqual(f("Nhắn shop m.me/shop nhé"), "Nhắn shop nhé")
        self.assertEqual(f("Xem https://shop.vn/a"), "Xem https://shop.vn/a")
        self.assertEqual(f(""), "")

    def test_old_settings_link_is_turned_off_once(self):
        from scout.facebook.store import Store
        import json
        p = self.root / "fb_cu.json"
        self.root.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"settings": {"msg_link": True}}), encoding="utf-8")
        st = Store(p)
        self.assertFalse(st.data["settings"]["msg_link"])
        st.data["settings"]["msg_link"] = True                    # người dùng tự bật lại → giữ nguyên
        st.save()
        self.assertTrue(Store(p).data["settings"]["msg_link"])

    def test_app_side_reel_gets_message_button_when_reels_denied(self):
        """Tài khoản bị Facebook chặn hẹn Reels → bài app tự đăng đúng giờ cũng thành video bài viết có nút Gửi tin nhắn."""
        import time as _t
        d1 = self.root / "cta"
        d1.mkdir(parents=True)
        make_video(d1, "c0.mp4", b"c0" * 900)
        self.st.bulk_update(["501"], rights_ok=True, folder=str(d1), post_type="reel")
        self.st.data["settings"].update(gap_sec=0, msg_link=False, max_per_page_day=9, fb_schedule=False, story=False,
                                        reel_sched_denied={UID: _t.time()})

        class B(FakeBrowser):
            cta = []

            def post_video_cta(self, key, page_id, video, caption, title="", page_token="", progress=None, cta=True, schedule_ts=0):
                B.cta.append(Path(video).name)
                return {"url": "u", "video_id": "V"}
        fb = B()
        poster = Poster(self.st, writer=FakeWriter(), user="Lan", sleep=lambda s: None, browser=fb)
        poster.batch(["501"], 1, caption_mode="original", publish=True)
        self.assertEqual(B.cta, ["c0.mp4"])
        self.assertEqual(fb.posts, [])                                   # không đăng Reels bằng trình soạn (không có nút)
        it = self.st.data["queue"][0]
        self.assertEqual((it["status"], it.get("sched_as")), (ST_DONE, "video"))

    def test_global_pause_stops_everything(self):
        """Tạm dừng đăng: không đăng, không hẹn trên Facebook; tiếp tục thì chạy lại bình thường."""
        from datetime import timedelta
        from scout.util import now_vn
        d1 = self.root / "pz"
        d1.mkdir(parents=True)
        for i in range(2):
            make_video(d1, f"p{i}.mp4", f"p{i}".encode() * 900)
        self.st.bulk_update(["501"], rights_ok=True, folder=str(d1), post_type="video")
        self.st.data["settings"].update(gap_sec=0, msg_link=False, max_per_page_day=9, fb_schedule=False, story=False)

        class B(FakeBrowser):
            n = 0

            def post_video_cta(self, *a, **k):
                B.n += 1
                return {"url": "u", "video_id": "V"}
        poster = Poster(self.st, writer=FakeWriter(), user="Lan", sleep=lambda s: None, browser=B())
        poster.set_paused(True, reason="TK bị hạn chế")
        poster.batch(["501"], 1, caption_mode="original", publish=True)
        self.assertEqual(B.n, 0)
        self.assertTrue(all(q["status"] == "Đã duyệt – chờ đăng" for q in self.st.data["queue"]))
        self.st.data["settings"]["fb_schedule"] = True
        poster.batch(["501"], 1, caption_mode="original", publish=True,
                     schedule_start=(now_vn() + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M"), schedule_every=60)
        self.assertEqual(poster.fb_schedule_pending(now=now_vn()), 0)
        self.assertEqual(B.n, 0)
        poster.set_paused(False)
        self.assertFalse(poster.paused())
        self.assertGreaterEqual(poster.fb_schedule_pending(now=now_vn()), 1)
        self.assertGreaterEqual(B.n, 1)

    def test_rate_block_pauses_then_reschedules(self):
        """Facebook chặn tạm vì hẹn quá nhanh → dừng tài khoản đó, chờ rồi tự hẹn tiếp các bài còn lại."""
        from datetime import timedelta
        from scout.util import now_vn
        d1 = self.root / "rt"
        d1.mkdir(parents=True)
        for i in range(4):
            make_video(d1, f"t{i}.mp4", f"t{i}".encode() * 900)
        self.st.bulk_update(["501"], rights_ok=True, folder=str(d1), post_type="video")
        self.st.data["settings"].update(gap_sec=0, msg_link=False, max_per_page_day=9, fb_schedule=False, story=False)

        class Rate(FakeBrowser):
            calls, block = 0, True

            def post_video_cta(self, key, page_id, video, caption, title="", page_token="", progress=None, cta=True, schedule_ts=0):
                Rate.calls += 1
                if self.block and Rate.calls == 2:
                    raise fbb.BrowserError("Facebook từ chối: Có vẻ như bạn đang dùng nhầm tính năng này do sử dụng quá nhanh. "
                                           "Bạn tạm thời đã bị chặn sử dụng nó.")
                return {"url": "u", "video_id": "V"}
        fb = Rate()
        poster = Poster(self.st, writer=FakeWriter(), user="Lan", sleep=lambda s: None, browser=fb)
        poster.batch(["501"], 4, caption_mode="original", publish=True,
                     schedule_start=(now_vn() + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M"), schedule_every=60)
        self.st.data["settings"]["fb_schedule"] = True
        t0 = now_vn()
        self.assertEqual(poster.fb_schedule_pending(now=t0), 1)
        self.assertEqual(Rate.calls, 2)                               # dừng ngay khi bị chặn, không dội tiếp
        q = sorted(self.st.data["queue"], key=lambda x: x["scheduled_at"])
        self.assertEqual(self.st.get_item(q[1]["id"])["steps"]["hen"]["st"], "wait")
        self.assertEqual(poster.fb_schedule_pending(now=t0 + timedelta(minutes=10)), 0)   # còn trong thời gian chờ
        self.assertEqual(Rate.calls, 2)
        self.assertEqual(poster.fb_schedule_pending(now=t0 + timedelta(minutes=50)), 3)   # hết chờ → hẹn tiếp cả bài bị chặn
        self.assertTrue(all(self.st.get_item(x["id"])["status"] == "Đã hẹn trên Facebook" for x in q))

    def test_story_always_with_post(self):
        from datetime import timedelta
        from scout.util import now_vn
        d1 = self.root / "s"
        d1.mkdir(parents=True)
        for i in range(3):
            make_video(d1, f"s{i}.mp4", f"s{i}".encode() * 900)
        self.st.bulk_update(["501"], rights_ok=True, folder=str(d1), post_type="reel")
        self.st.data["settings"].update(gap_sec=0, msg_link=False, max_per_page_day=9, trash_posted=True, fb_schedule=False)
        fb = FakeBrowser()
        poster = Poster(self.st, writer=FakeWriter(), user="Lan", sleep=lambda s: None, browser=fb)
        poster.batch(["501"], 1, caption_mode="original", publish=True)
        a = next(q for q in self.st.data["queue"] if q["status"] == ST_DONE)
        self.assertEqual(fb.stories, [("501", a["file"])])                       # đăng xong bài → lên Story ngay
        self.assertEqual((a["story"]["st"], a["steps"]["story"]["st"]), ("done", "done"))
        self.assertFalse(Path(a["path"]).exists())                                # Story xong mới dọn file
        # Story lỗi → dừng luôn, bài vẫn "Đã đăng"; chỉ đăng lại khi người dùng bấm
        self.st.data["settings"]["trash_posted"] = False
        fb.stories_fail = 1
        poster.batch(["501"], 1, caption_mode="original", publish=True)
        b = next(q for q in self.st.data["queue"] if q["status"] == ST_DONE and q["story"]["st"] == "fail")
        self.assertEqual(b["steps"]["story"]["st"], "error")
        self.assertFalse([e for e in b["log"] if e["st"] == "doing"])             # không còn đồng hồ chạy mãi
        self.assertEqual(poster.story_pending(), 0)
        self.assertEqual(len(fb.stories), 1)
        self.st.update_item(b["id"], story={**b["story"], "st": "wait", "force": True})
        self.assertEqual(poster.story_pending(), 1)
        self.assertEqual(self.st.get_item(b["id"])["story"]["st"], "done")
        # Bài hẹn trên Facebook: Story chờ tới giờ hẹn (Facebook không cho hẹn Story)
        class SchedFB(FakeBrowser):
            def post_reel_api(self, key, page_id, video, caption, page_token="", progress=None, schedule_ts=0):
                return {"url": "u", "video_id": "R1"}

            def post_video_cta(self, *a, **k):
                return {"url": "u", "video_id": "V1"}
        sb = SchedFB()
        poster.browser = sb
        self.st.data["settings"]["fb_schedule"] = True
        t = now_vn() + timedelta(hours=1)
        poster.batch(["501"], 1, caption_mode="original", publish=True, schedule_start=t.strftime("%Y-%m-%dT%H:%M"))
        poster.fb_schedule_pending()                                              # (đợt đăng đã tự hẹn trên Facebook)
        c = next(q for q in self.st.data["queue"] if q["status"] == "Đã hẹn trên Facebook")
        self.assertEqual((c["story"]["st"], c["story"]["due"]), ("wait", t.strftime("%Y-%m-%d %H:%M")))
        self.assertEqual(c["steps"]["story"]["st"], "wait")
        self.assertEqual(poster.story_pending(), 0)                               # chưa tới giờ
        self.assertEqual(poster.story_pending(t + timedelta(minutes=1)), 1)
        self.assertEqual(sb.stories, [("501", c["file"])])
        # app tắt quá 12 giờ → bỏ Story, không đăng muộn
        self.st.update_item(c["id"], story={"st": "wait", "due": c["story"]["due"], "tries": 0})
        self.assertEqual(poster.story_pending(t + timedelta(hours=13)), 0)
        self.assertEqual(self.st.get_item(c["id"])["story"]["st"], "fail")
        # tắt "Bắt buộc đăng kèm Story" → không đăng Story
        self.st.data["settings"]["story"] = False
        self.st.update_item(c["id"], story={"st": "wait", "due": c["story"]["due"], "tries": 0})
        self.assertEqual(poster.story_pending(t + timedelta(minutes=2)), 0)

    def test_story_stop_and_denied(self):
        d1 = self.root / "s"
        d1.mkdir(parents=True)
        make_video(d1, "s.mp4", b"s" * 900)
        self.st.bulk_update(["501"], rights_ok=True, folder=str(d1), post_type="reel")
        self.st.data["settings"].update(gap_sec=0, msg_link=False, max_per_page_day=9, fb_schedule=False)
        events = []
        self.st.hooks.append(lambda ev, q: events.append(ev))

        class FB(FakeBrowser):
            during, err = None, ""

            def post_story_api(self, key, page_id, video, page_token="", progress=None):
                progress("story", "doing", "", sub="Story: tải video lên")
                if self.during:
                    self.during()
                if self.err:
                    raise fbb.BrowserError(self.err)
                progress("story", "doing", "", sub="Story: đăng lên Story")
                self.__dict__.setdefault("stories", []).append(page_id)
                return {"post_id": "S"}
        fb = FB()
        poster = Poster(self.st, writer=FakeWriter(), user="Lan", sleep=lambda s: None, browser=fb)
        fb.during = lambda: self.assertEqual(poster.stop_story([poster.story_now]), {"stopped": 0, "stopping": 1})
        poster.batch(["501"], 1, caption_mode="original", publish=True)
        q = self.st.data["queue"][-1]
        self.assertEqual((q["status"], q["story"]["st"], fb.__dict__.get("stories")), (ST_DONE, "skip", None))   # dừng trước khi Story hiện
        self.assertNotIn("stopping", q["story"])
        self.assertFalse([e for e in q["log"] if e["st"] == "doing"])
        self.assertEqual(poster.story_pending(), 0)

        def again(**kw):
            self.st.update_item(q["id"], story={"st": "wait", "due": q["posted_at"][:16], "tries": 0, **kw})
            return poster.story_pending()
        fb.during, fb.err = None, "Facebook từ chối Story: (#10) Permission Denied"
        again(force=True)
        self.assertEqual((q["story"]["st"], events.count("story")), ("fail", 1))
        fb.err = ""
        again()                                                                   # tài khoản đang bị từ chối → bỏ ngay, không báo lặp
        self.assertEqual((q["story"]["st"], events.count("story"), fb.__dict__.get("stories")), ("skip", 1, None))
        self.assertFalse([e for e in q["log"] if e["st"] == "doing"])
        self.assertEqual(again(force=True), 1)                                    # người dùng tự bấm đăng lại → thử thật
        self.assertEqual(poster.stop_story([q["id"], "khong-co"]), {"stopped": 0, "stopping": 0})   # đã lên rồi thì thôi
        self.st.update_item(q["id"], story={"st": "wait", "due": "2099-01-01 00:00"})
        self.assertEqual(poster.stop_story([q["id"]])["stopped"], 1)
        self.st.update_item(q["id"], story={"st": "doing"})                       # kẹt từ lần mở app trước
        poster.story_pending()
        self.assertEqual(q["story"]["st"], "skip")

    def test_errors_and_missing_account(self):
        d = self.root / "x"
        d.mkdir(parents=True)
        make_video(d, "a.mp4", b"a" * 5000)
        make_video(d, "b.mp4", b"b" * 6000)
        self.st.update_page("501", folder=str(d), rights_ok=True, caption_mode="original")
        fb = FakeBrowser(fail_on={"a.mp4"})
        poster = Poster(self.st, user="Lan", sleep=lambda s: None, browser=fb)
        poster.batch(["501"], 2)
        st = {q["file"]: q for q in self.st.data["queue"]}
        self.assertEqual(st["a.mp4"]["status"], ST_ERROR)
        self.assertIn("Chia sẻ", st["a.mp4"]["error"])
        self.assertEqual(st["b.mp4"]["status"], ST_DONE)
        self.st.remove_account(UID)
        q = self.st.add_queue("501", d / "a.mp4", "fpx")
        self.assertIn("trình duyệt", poster.publish(q["id"])["error"])

    def test_queue_only_mode_and_rights_required(self):
        d = self.root / "y"
        d.mkdir(parents=True)
        make_video(d, "c.mp4", b"c" * 5000)
        self.st.update_page("502", folder=str(d))
        poster = Poster(self.st, user="Lan", sleep=lambda s: None, browser=FakeBrowser())
        poster.batch(["502"], 1, publish=False)
        self.assertEqual(self.st.data["queue"], [])                            # chưa xác nhận quyền → không lấy
        self.assertTrue(any("quyền" in e["text"] for e in poster.events))
        self.st.update_page("502", rights_ok=True)
        poster.batch(["502"], 1, caption_mode="original", publish=False)
        self.assertEqual(self.st.data["queue"][0]["status"], ST_REVIEW)

    def test_post_type_video_and_api_reels(self):
        d = self.root / "z"
        d.mkdir(parents=True)
        make_video(d, "v1.mp4", b"1" * 5000)
        make_video(d, "v2.mp4", b"2" * 6000)
        self.st.update_page("501", folder=str(d), rights_ok=True, caption_mode="original")
        calls = []

        class FB2(FakeBrowser):
            def post_video(self, key, page_id, video, caption, headless=True, progress=None):
                calls.append(("video", Path(video).name))
                return {"url": f"https://www.facebook.com/{page_id}/videos/"}

            def post_reel(self, key, page_id, video, caption, headless=True, progress=None):
                calls.append(("reel", Path(video).name))
                return {"url": ""}
        poster = Poster(self.st, user="Lan", sleep=lambda s: None, browser=FB2())
        poster.batch(["501"], 1, post_type="video")                         # đợt này đăng video bài viết
        poster.batch(["501"], 1)                                            # theo cài đặt Page (Reels)
        self.assertEqual(calls, [("video", "v1.mp4"), ("reel", "v2.mp4")])
        self.assertEqual([q["post_type"] for q in self.st.data["queue"]], ["video", "reel"])

        from scout.facebook.graph import Graph
        seen = []

        def transport(method, url, params=None, data=None, headers=None, timeout=120, opener=None):
            seen.append((url, (data or {}).get("upload_phase") if isinstance(data, dict) else "<file>", headers))
            if url.endswith("/777/video_reels") and data["upload_phase"] == "start":
                return {"video_id": "R1", "upload_url": "https://rupload.facebook.com/video-upload/v21.0/R1"}
            if "rupload" in url:
                assert headers["Authorization"] == "OAuth PT" and headers["offset"] == "0"
                return {"success": True}
            if url.endswith("/777/video_reels"):
                assert data["video_state"] == "PUBLISHED" and data["description"] == "Mô tả"
                return {"success": True}
            raise AssertionError(url)
        self.assertEqual(Graph(transport).publish_reel("777", "PT", d / "v1.mp4", "Mô tả"), "R1")
        self.assertEqual([x[1] for x in seen], ["start", "<file>", "finish"])

    def test_permission_states(self):
        self.st.set_browser_pages(UID, [
            {"id": "a1", "name": "Đủ quyền", "tasks": ["ANALYZE", "CREATE_CONTENT"]},
            {"id": "a2", "name": "Không trả quyền", "tasks": []},
            {"id": "a3", "name": "Chỉ quảng cáo", "tasks": ["ADVERTISE", "ANALYZE"]},
            {"id": "a4", "name": "Doanh nghiệp", "business": "Trúc Anh"}])
        P = self.st.data["pages"]
        self.assertEqual([(P[i]["access"], P[i]["can_post"]) for i in ("a1", "a2", "a3", "a4")],
                         [("direct", True), ("unknown", True), ("none", False), ("business", True)])
        self.st.bulk_update(["a3"], post_ok_manual=True)                   # người dùng tự xác nhận đăng được
        self.assertTrue(P["a3"]["can_post"])
        self.st.set_browser_pages(UID, [{"id": "a3", "name": "Chỉ quảng cáo", "tasks": ["ADVERTISE"]}])
        self.assertTrue(P["a3"]["can_post"])                               # quét lại vẫn giữ xác nhận

    def test_me_accounts_without_tasks_and_prune(self):
        self.st.update_page("501", folder="D:/x")                           # Page cũ có thư mục → giữ, đánh dấu
        self.st.set_browser_pages(UID, [{"id": "900", "name": "AUDI", "tasks": [], "source": "me"},
                                        {"id": "901", "name": "Biz", "business": "BM 1"}], prune=True)
        P = self.st.data["pages"]
        self.assertEqual((P["900"]["access"], P["900"]["can_post"]), ("direct", True))
        self.assertNotIn("502", P)                                          # bản ghi cũ không còn thấy, chưa dùng → bỏ
        self.assertTrue(P["501"]["stale"])
        raw = json.loads((self.tmp / "facebook.json").read_text(encoding="utf-8"))
        raw["pages"]["900"].update(access="none", can_post=False)          # dữ liệu do bản 1.3.25 báo nhầm
        (self.tmp / "facebook.json").write_text(json.dumps(raw), encoding="utf-8")
        self.assertEqual(Store(self.tmp / "facebook.json").data["pages"]["900"]["access"], "direct")

    def test_migrate_old_scan(self):
        raw = json.loads((self.tmp / "facebook.json").read_text(encoding="utf-8"))
        for p in raw["pages"].values():
            p.pop("access", None)
            p["can_post"] = False
        (self.tmp / "facebook.json").write_text(json.dumps(raw), encoding="utf-8")
        st2 = Store(self.tmp / "facebook.json")
        self.assertTrue(all(p["can_post"] and p["access"] == "unknown" for p in st2.data["pages"].values()))

    def test_original_caption_parsing(self):
        g = content.original(Path("Balo đi học chống nước #balo #xuhuong 7301234567890123.mp4"), {})
        self.assertEqual((g["caption"], g["hashtags"]), ("Balo đi học chống nước", ["#balo", "#xuhuong"]))


# ---------------------------------------------------------------- trình duyệt thật trên trang giả lập
FAKE_HOME = """<html><head><title>Anh Lê | Facebook</title></head><body>Trang chủ
<script>setTimeout(()=>{document.cookie='c_user=%s; path=/; max-age=2592000'},800)</script></body></html>""" % UID
FAKE_CONTENT = "<html><body><script>var cfg={\"accessToken\":\"EAAG" + "x" * 60 + "\"}</script>Business Suite</body></html>"
FOOT = 'style="position:fixed;bottom:16px;right:24px"'
FAKE_POST_COMPOSER = """<html><body><h3>Tạo bài viết</h3><div contenteditable="true" role="textbox" id="cap" style="min-height:40px"></div>
<button id="add">Thêm ảnh/video</button><input type="file" id="f" style="display:none" disabled>
<div FOOT><button id="pub" disabled>Đăng</button></div><div id="done"></div>
<script>
const f=document.getElementById('f');
document.getElementById('add').onclick=()=>{f.disabled=false;f.remove();document.body.appendChild(f)};
// input chỉ "có" sau khi bấm Thêm ảnh/video
// như Facebook thật: có chữ là nút Đăng sáng, dù video chưa vào bài. Page 603: Facebook bỏ qua file.
document.getElementById('cap').oninput=()=>{document.getElementById('pub').disabled=false};
f.onchange=()=>setTimeout(()=>{if(location.search.includes('603'))return;const d=document.createElement('div');d.innerText=f.files[0].name;document.body.prepend(d);document.getElementById('pub').disabled=false},3000);
document.getElementById('pub').onclick=()=>{fetch('/posted',{method:'POST',body:JSON.stringify({kind:'video',file:f.files[0].name,caption:document.getElementById('cap').innerText})})
  .then(()=>{document.getElementById('done').innerText='Bài viết của bạn đã được đăng'})};
</script></body></html>""".replace("FOOT", FOOT)
# Giống Business Suite thật: thanh bước "Tạo · Chỉnh sửa · Chia sẻ" ở TRÊN (bẫy: không được bấm),
# nút Tiếp/Chia sẻ ở CHÂN trang, có cửa sổ gợi ý "Xong" che màn hình.
FAKE_COMPOSER = """<html><body><h3>Tạo thước phim</h3>
<div role="radiogroup"><button role="radio" aria-checked="true">Tạo</button><button role="radio" aria-checked="false">Chỉnh sửa</button>
<button id="trap" role="radio" aria-checked="false">Chia sẻ</button></div>
<div id="tip" style="border:1px solid #888;padding:6px">Thêm nhiều file phương tiện <button id="ok">Xong</button></div>
<input type="file" accept="video/*" id="f" style="display:none">
<div id="step1" style="display:none"><div contenteditable="true" role="textbox" id="cap" style="min-height:40px;border:1px solid #ccc"></div></div>
<div FOOT><button id="cancel">Hủy</button> <button id="nx" disabled>Tiếp</button><button id="sh" style="display:none">Chia sẻ</button></div>
<div id="done"></div>
<script>
let step=1;const f=document.getElementById('f'),nx=document.getElementById('nx'),sh=document.getElementById('sh');
document.getElementById('ok').onclick=()=>document.getElementById('tip').remove();
document.getElementById('trap').onclick=()=>fetch('/posted',{method:'POST',body:JSON.stringify({trap:1})});
f.onchange=()=>{document.getElementById('step1').style.display='block';setTimeout(()=>{nx.disabled=false},1200)};
nx.onclick=()=>{if(document.getElementById('tip'))return;step++;if(step===3){nx.style.display='none';sh.style.display='inline'}};
sh.onclick=()=>{fetch('/posted',{method:'POST',body:JSON.stringify({file:f.files[0].name,caption:document.getElementById('cap').innerText})})
  .then(()=>{document.getElementById('done').innerText='Thước phim của bạn đã được chia sẻ'})};
</script></body></html>""".replace("FOOT", FOOT)


class FakeFB(http.server.BaseHTTPRequestHandler):
    posted: list = []

    def log_message(self, *a):
        pass

    def _send(self, body, ctype="text/html; charset=utf-8"):
        b = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path.startswith("/home") or self.path.startswith("/profile"):
            return self._send(FAKE_HOME)
        if self.path.startswith("/content"):
            return self._send(FAKE_CONTENT)
        if self.path.startswith("/composer"):
            return self._send(FAKE_COMPOSER)
        if self.path.startswith("/postcomposer"):
            return self._send(FAKE_POST_COMPOSER.replace('id="f" style="display:none" disabled', 'id="f" style="display:none" disabled').replace(
                '<input type="file" id="f" style="display:none" disabled>', '<template id="t"></template>').replace(
                "const f=document.getElementById('f');", "const f=document.createElement('input');f.type='file';f.style.display='none';").replace(
                "f.disabled=false;f.remove();document.body.appendChild(f)", "document.body.appendChild(f)"))
        J = "application/json"
        if self.path.startswith("/graph/"):
            assert "access_token=EAAG" in self.path
        if self.path.startswith("/graph/me/adaccounts"):
            return self._send(json.dumps({"data": [{"id": "act_1"}]}), J)
        if self.path.startswith("/graph/me?"):
            return self._send(json.dumps({"id": UID, "name": "Anh Lê"}), J)
        if self.path.startswith("/graph/me/accounts"):
            return self._send(json.dumps({"data": [{"id": "501", "name": "AUDI SHOP", "tasks": ["CREATE_CONTENT"],
                                                    "access_token": "PAGETOK"}]}), J)
        if self.path.startswith("/graph/me/businesses"):
            return self._send(json.dumps({"data": [{"id": "B1", "name": "Trúc Anh"}]}), J)
        if self.path.startswith("/graph/B1/owned_pages"):
            if "after=2" in self.path:
                return self._send(json.dumps({"data": [{"id": "602", "name": "BEST TÚI"}]}), J)
            nxt = f"http://127.0.0.1:{self.server.server_port}/graph/B1/owned_pages?after=2&access_token=EAAG" + "x" * 60
            return self._send(json.dumps({"data": [{"id": "601", "name": "BA BAR TÚI"}, {"id": "501", "name": "AUDI SHOP"}],
                                          "paging": {"next": nxt}}), J)
        if self.path.startswith("/graph/B1/client_pages"):
            return self._send(json.dumps({"data": []}), J)
        self.send_error(404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) or b"{}"
        if "/video_reels" in self.path:                    # Reels API: start / finish (form urlencoded)
            from urllib.parse import parse_qs
            f = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
            if f.get("upload_phase") == "start":
                return self._send(json.dumps({"video_id": "R9", "upload_url": f"http://127.0.0.1:{self.server.server_port}/rupload/R9"}),
                                  "application/json")
            FakeFB.posted.append({"reel_finish": f})
            return self._send(json.dumps({"success": True}), "application/json")
        if "/video_stories" in self.path:                  # Story API: start / finish
            from urllib.parse import parse_qs
            f = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
            if f.get("upload_phase") == "start":
                return self._send(json.dumps({"video_id": "ST1", "upload_url": f"http://127.0.0.1:{self.server.server_port}/rupload/ST1"}),
                                  "application/json")
            FakeFB.posted.append({"story_finish": f})
            return self._send(json.dumps({"success": True, "post_id": "501_STORY1"}), "application/json")
        if self.path.startswith("/rupload/"):
            FakeFB.posted.append({"rupload": len(raw), "auth": self.headers.get("Authorization")})
            return self._send(json.dumps({"success": True}), "application/json")
        if "/videos" in self.path:                         # Graph API tải video theo từng phần
            import re as _re
            f = {m.group(1): m.group(2) for m in _re.finditer(rb'name="([a-z_]+)"\r\n\r\n([^\r]*)\r\n', raw)}
            f = {k.decode(): v.decode("utf-8", "ignore") for k, v in f.items()}
            ph = f.get("upload_phase")
            if ph == "start":
                FakeFB.size = int(f["file_size"])
                return self._send(json.dumps({"upload_session_id": "S1", "video_id": "777", "start_offset": "0",
                                              "end_offset": str(min(FakeFB.size, 8000))}), "application/json")
            if ph == "transfer":
                a = int(f["start_offset"]) + min(8000, FakeFB.size - int(f["start_offset"]))
                return self._send(json.dumps({"start_offset": str(a), "end_offset": str(min(FakeFB.size, a + 8000))}),
                                  "application/json")
            FakeFB.posted.append({"finish": f})
            return self._send(json.dumps({"success": True}), "application/json")
        FakeFB.posted.append(json.loads(raw))
        self._send("{}", "application/json")


def _can_launch() -> bool:
    if fbb.available():
        return False
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch().close()
        return True
    except Exception:  # noqa: BLE001
        return False


@unittest.skipUnless(_can_launch(), "Không có Chromium cho Playwright trên máy kiểm thử")
class TestRealBrowser(Base):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeFB)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{cls.srv.server_port}"
        cls.saved = {k: getattr(fbb, k) for k in ("HOME_URL", "PAGES_URL", "COMPOSER_URL", "GRAPH", "PROFILE_URL",
                                                  "COOKIE_DOMAIN", "TOKEN_URLS", "POST_COMPOSER_URL", "ADS_URLS")}
        fbb.HOME_URL, fbb.PAGES_URL, fbb.COMPOSER_URL = f"{base}/home", f"{base}/content", f"{base}/composer?asset_id={{page_id}}"
        fbb.TOKEN_URLS, fbb.POST_COMPOSER_URL = [f"{base}/home", f"{base}/content"], f"{base}/postcomposer?asset_id={{page_id}}"
        fbb.ADS_URLS = [f"{base}/home", f"{base}/content"]
        fbb.GRAPH, fbb.PROFILE_URL, fbb.COOKIE_DOMAIN = f"{base}/graph", f"{base}/profile?id={{uid}}", "127.0.0.1"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        for k, v in cls.saved.items():
            setattr(fbb, k, v)

    def test_login_scan_and_post_reel(self):
        w = fbb.BrowserWorker(channel="auto", headless_default=True)
        orig_open = w._open
        w._open = lambda key, headless: orig_open(key, True)          # máy kiểm thử không có màn hình
        res = service.browser_add_account(worker=w)
        self.assertEqual(res["account"], "Anh Lê")
        self.assertEqual(res["pages"], 3)                           # 1 Page cá nhân + 2 Page của doanh nghiệp (2 trang kết quả)
        self.assertIn("cá nhân 1 + doanh nghiệp 2", res["detail"])
        self.assertIn("Trúc Anh: 2", res["detail"])
        self.assertIn("3 Page", self.st.data["accounts"][UID]["last_scan"])
        biz = self.st.data["pages"]["601"]                           # Page doanh nghiệp: không có "tasks" cá nhân
        self.assertEqual((biz["can_post"], biz["access"], biz["business"]), (True, "business", "Trúc Anh"))
        self.assertEqual(self.st.data["pages"]["501"]["access"], "direct")
        self.assertTrue((fbb.profiles_dir() / f"fb_{UID}").is_dir())
        page = self.st.data["pages"]["501"]
        self.assertEqual((page["method"], page["browser_account"]), ("browser", UID))
        self.assertEqual(self.st.page_token("501"), "PAGETOK")
        vid = make_video(self.tmp, "reel_test.mp4", b"\x00" * 20000)
        v = w.view_open(f"fb_{UID}")                                    # trình duyệt trong app (chạy ẩn, xem bằng ảnh)
        self.assertTrue(v["open"] and v["logged_in"])
        self.assertTrue(w.view_frame(f"fb_{UID}")["img"][:2] == b"\xff\xd8")
        self.assertTrue(w.view_act(f"fb_{UID}", "reload")["open"])
        self.assertEqual(w.check_account(f"fb_{UID}")["state"], "ok")
        steps = []
        out = w.post_reel(f"fb_{UID}", "501", str(vid), "Túi xinh 😍 #tuixach", headless=True,
                          progress=lambda k, st, note="": steps.append((k, st)))   # đăng dùng chung trình duyệt đang xem
        self.assertIn("/501/reels", out["url"])
        self.assertEqual(FakeFB.posted[-1], {"file": "reel_test.mp4", "caption": "Túi xinh 😍 #tuixach"})
        self.assertNotIn({"trap": 1}, FakeFB.posted)                    # không bấm nhầm chữ "Chia sẻ" trên thanh bước
        for k in ("tai", "dang", "xacnhan"):
            self.assertIn((k, "done"), steps)
        self.assertTrue(w.view_frame(f"fb_{UID}"))
        w.view_close(f"fb_{UID}")
        s = w.ads_token(f"fb_{UID}")                                     # quyền đọc quảng cáo từ phiên đăng nhập
        self.assertTrue(s["token"].startswith("EAAG"))
        self.assertIn(f"c_user={UID}", s["cookie"])
        steps = []
        out = w.post_video_cta(f"fb_{UID}", "501", str(vid), "Có nút nhắn tin", "Tiêu đề", page_token="PAGETOK",
                               progress=lambda k, st, note="": steps.append((k, st)), schedule_ts=1_900_000_000)
        fin = FakeFB.posted[-1]["finish"]
        self.assertEqual((out["video_id"], fin["published"], fin["scheduled_publish_time"]), ("777", "false", "1900000000"))
        self.assertIn("MESSAGE_PAGE", fin["call_to_action"])
        self.assertIn(("hen", "done"), steps)
        out = w.post_reel_api(f"fb_{UID}", "501", str(vid), "Reels hẹn giờ", page_token="PAGETOK", schedule_ts=1_900_000_000)
        self.assertEqual(out["video_id"], "R9")
        self.assertEqual(FakeFB.posted[-2], {"rupload": vid.stat().st_size, "auth": "OAuth PAGETOK"})
        fin = FakeFB.posted[-1]["reel_finish"]
        self.assertEqual((fin["video_state"], fin["scheduled_publish_time"], fin["description"]), ("SCHEDULED", "1900000000", "Reels hẹn giờ"))
        steps = []
        out = w.post_story_api(f"fb_{UID}", "501", str(vid), page_token="PAGETOK",
                               progress=lambda k, st, note="", sub=None: steps.append((k, st, sub)))
        self.assertEqual(out["post_id"], "501_STORY1")
        self.assertEqual(FakeFB.posted[-2], {"rupload": vid.stat().st_size, "auth": "OAuth PAGETOK"})
        self.assertEqual(FakeFB.posted[-1]["story_finish"], {"upload_phase": "finish", "video_id": "ST1", "access_token": "PAGETOK"})
        self.assertIn(("story", "done", "Story: đăng lên Story"), steps)
        out = w.post_video(f"fb_{UID}", "602", str(vid), "Video bài viết", headless=True)
        self.assertIn("/602/videos", out["url"])
        self.assertEqual(list(w._ctxs), [f"fb_{UID}"])                    # 1 Chrome cho tài khoản, dùng lại cho mọi việc
        self.assertLessEqual(len(w._ctxs[f"fb_{UID}"].pages), 2)             # mỗi việc 1 tab, xong tự đóng
        self.assertEqual(FakeFB.posted[-1], {"kind": "video", "file": "reel_test.mp4", "caption": "Video bài viết"})
        n, w.ATTACH_WAIT = len(FakeFB.posted), 5                          # video không vào bài → không được đăng bài chỉ có chữ
        with self.assertRaisesRegex(fbb.BrowserError, "KHÔNG bấm Chia sẻ"):
            w.post_video(f"fb_{UID}", "603", str(vid), "Chỉ có chữ reel_test.mp4", headless=True)
        self.assertEqual(len(FakeFB.posted), n)


if __name__ == "__main__":
    unittest.main()
