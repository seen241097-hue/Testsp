"""Trình quản lý quảng cáo (Marketing API giả lập), cảnh báo tự tắt, Page bật kiếm tiền bị bỏ khỏi đăng bài."""
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout.ads import api as ads_api  # noqa: E402
from scout.ads import service as ads  # noqa: E402
from scout.facebook import service as fbs  # noqa: E402
from scout.facebook.graph import Graph, GraphError  # noqa: E402
from scout.facebook.poster import Poster  # noqa: E402
from scout.facebook.store import Store  # noqa: E402

from tests.test_facebook import make_video  # noqa: E402

INS = {"spend": "300000", "impressions": "25000", "clicks": "410", "cpm": "12000", "ctr": "1.64", "cpc": "731",
       "actions": [{"action_type": "onsite_conversion.messaging_conversation_started_7d", "value": "12"},
                   {"action_type": "link_click", "value": "300"}]}


class FakeMarketing:
    def __init__(self):
        self.posts = []
        self.fail_190 = 0

    def __call__(self, method, url, params=None, data=None, headers=None, timeout=120, opener=None):
        if self.fail_190:
            self.fail_190 -= 1
            raise GraphError("expired", 190)
        if method == "POST":
            self.posts.append((url.rsplit("/", 2)[-2:], dict(data)))
            tail = url.rsplit("/", 1)[-1]
            return {"id": {"campaigns": "C9", "adsets": "S9", "adcreatives": "CR9", "ads": "AD9"}.get(tail, "x"), "success": True}
        if url.endswith("/me/adaccounts"):
            return {"data": [{"id": "act_1", "name": "TK Túi", "account_status": 1, "currency": "VND", "amount_spent": "5000000"}]}
        if url.endswith("/act_1/campaigns"):
            assert "insights.date_preset(last_7d)" in params["fields"] and "ACTIVE" in params["effective_status"]
            return {"data": [{"id": "C1", "name": "Túi kẹp nách", "status": "ACTIVE", "effective_status": "ACTIVE",
                              "objective": "OUTCOME_ENGAGEMENT", "daily_budget": "200000", "insights": {"data": [INS]}},
                             {"id": "C2", "name": "Balo", "status": "PAUSED", "effective_status": "PAUSED"}]}
        if url.endswith("/act_1/ads"):
            return {"data": [
                {"id": "A1", "name": "QC đắt", "status": "ACTIVE", "effective_status": "ACTIVE",
                 "insights": {"data": [{"spend": "200000", "actions": [{"action_type": "onsite_conversion.messaging_conversation_started_7d", "value": "2"}]}]}},
                {"id": "A2", "name": "QC không tin", "status": "ACTIVE", "effective_status": "ACTIVE", "insights": {"data": [{"spend": "90000"}]}},
                {"id": "A3", "name": "QC tốt", "status": "ACTIVE", "effective_status": "ACTIVE",
                 "insights": {"data": [{"spend": "50000", "actions": [{"action_type": "onsite_conversion.messaging_conversation_started_7d", "value": "5"}]}]}}]}
        if url.endswith("/P1/videos"):
            return {"data": [{"id": "V1", "description": "Túi xinh", "created_time": "2026-12-08T03:00:00+0000",
                              "picture": "https://x/p.jpg", "permalink_url": "/P1/videos/V1/", "post_id": "777"}]}
        raise AssertionError(url)


class TestAdsAPI(unittest.TestCase):
    def test_read_parse_and_edit(self):
        t = FakeMarketing()
        a = ads_api.AdsAPI("TOK", t)
        self.assertEqual(a.ad_accounts()[0]["status_vi"], "Hoạt động")
        rows = a.objects("act_1", "campaigns", "last_7d", "VND")
        r = rows[0]
        self.assertEqual((r["spend"], r["messages"], r["cost_per_message"], r["daily_budget"]), (300000, 12, 25000, 200000))
        self.assertEqual(rows[1]["status_vi"], "Tạm dừng")
        a.set_status("C1", False)
        a.set_daily_budget("C1", 350000, "VND")
        a.set_daily_budget("C1", 12.5, "USD")
        self.assertEqual([p[1].get("status") or p[1].get("daily_budget") for p in t.posts], ["PAUSED", 350000, 1250])
        self.assertEqual(ads_api.from_minor("1250", "USD"), 12.5)

    def test_create_message_ad_from_posted_video(self):
        t = FakeMarketing()
        a = ads_api.AdsAPI("TOK", t)
        v = a.page_videos("P1")[0]
        self.assertEqual((v["post_id"], v["url"]), ("777", "https://www.facebook.com/P1/videos/V1/"))
        res = a.create_message_ad("act_1", "P1", v, name="TN túi", daily_budget=200000, currency="VND",
                                  age_min=22, age_max=45, genders=[2])
        self.assertEqual(res, {"campaign_id": "C9", "adset_id": "S9", "creative_id": "CR9", "ad_id": "AD9", "status": "PAUSED"})
        steps = {p[0][1]: p[1] for p in t.posts}
        self.assertEqual(steps["campaigns"]["objective"], "OUTCOME_ENGAGEMENT")
        self.assertEqual(steps["adsets"]["destination_type"], "MESSENGER")
        self.assertEqual(steps["adsets"]["optimization_goal"], "CONVERSATIONS")
        self.assertEqual(steps["adsets"]["daily_budget"], 200000)
        tg = json.loads(steps["adsets"]["targeting"])
        self.assertEqual((tg["age_min"], tg["genders"], tg["geo_locations"]["countries"]), (22, [2], ["VN"]))
        self.assertEqual(steps["adcreatives"]["object_story_id"], "P1_777")      # dùng đúng bài đã đăng
        self.assertEqual(json.loads(steps["ads"]["creative"]), {"creative_id": "CR9"})
        self.assertEqual(steps["ads"]["status"], "PAUSED")


class TestAdsService(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["PRODUCT_SCOUT_DATA"] = str(self.tmp)
        fbs._store, fbs._poster = Store(self.tmp / "facebook.json"), None
        fbs.store().upsert_browser_account("U1", "Anh Lê")
        self.t = FakeMarketing()
        ads._tokens.clear()
        ads._act_owner.clear()
        self.got = []
        ads._token_getter = lambda uid: self.got.append(uid) or "TOK"
        ads._api_factory = lambda tok: ads_api.AdsAPI(tok, self.t)

    def tearDown(self):
        ads._token_getter, ads._api_factory = None, ads_api.AdsAPI
        os.environ.pop("PRODUCT_SCOUT_DATA", None)
        fbs._store, fbs._poster = None, None

    def test_accounts_token_refresh_and_alerts_autopause(self):
        accs = ads.accounts()
        self.assertEqual((accs[0]["id"], accs[0]["fb_account"]), ("act_1", "Anh Lê"))
        self.t.fail_190 = 1                                   # mã hết hạn → lấy mã mới và gọi lại
        self.assertEqual(len(ads.objects("act_1", "campaigns", "last_7d", "VND")), 2)
        self.assertEqual(self.got, ["U1", "U1"])
        d = ads.load()
        d["alerts"].update(enabled=True, max_cost_per_message=60000, no_message_spend=80000, max_daily_spend=300000,
                           auto_pause=True, accounts=[{"id": "act_1", "name": "TK Túi", "currency": "VND"}])
        ads.save(d)
        found = ads.check_alerts()
        self.assertTrue(any("tiêu 340,000" in f for f in found))
        self.assertTrue(any("QC đắt" in f and "100,000 > 60,000" in f and "ĐÃ TỰ TẮT" in f for f in found))
        self.assertTrue(any("QC không tin" in f and "ĐÃ TỰ TẮT" in f for f in found))
        self.assertFalse(any("QC tốt" in f for f in found))
        paused = [p[0][1] for p in self.t.posts if p[1].get("status") == "PAUSED"]
        self.assertEqual(sorted(paused), ["A1", "A2"])
        self.assertEqual(ads.load()["events"][-1]["level"], "CẢNH BÁO")


    def test_group_rules_and_telegram(self):
        """Quy tắc riêng cho nhóm: chỉ xét QC có tên thuộc nhóm; cảnh báo gửi Telegram 1 lần/ngày kèm nút Tắt."""
        sent = []
        old = ads._send_tg
        ads._send_tg = lambda text, buttons=None: sent.append((text, buttons))
        try:
            d = ads.load()
            d["groups"] = [{"name": "dat", "kw": ["đắt"]}]
            d["alerts"].update(enabled=True, accounts=[{"id": "act_1", "name": "TK Túi", "currency": "VND"}],
                               rules=ads.clean_rules([{"group": "dat", "name": "Nhóm đắt", "max_ad_spend": 150000,
                                                       "max_spend_day": 100000}]))
            ads.save(d)
            found = ads.check_alerts()
            self.assertTrue(any(f.startswith("[Nhóm đắt]") and "QC đắt" in f and "200,000 > 150,000" in f for f in found))
            self.assertFalse(any("QC không tin" in f for f in found))          # không thuộc nhóm, ngưỡng chung = 0
            self.assertTrue(any("cả nhóm đã tiêu 200,000" in f for f in found))
            self.assertEqual(len(sent), 2)
            self.assertEqual(sent[0][1][0][0]["callback_data"], "ap:act_1|A1")
            ads.check_alerts()
            self.assertEqual(len(sent), 2)                                     # không gửi lặp trong ngày
        finally:
            ads._send_tg = old

    def test_rule_purchase_and_registration(self):
        sent = []
        old = ads._send_tg
        ads._send_tg = lambda text, buttons=None: sent.append(text)
        try:
            d = ads.load()
            d["groups"] = [{"name": "all", "kw": ["QC"]}]
            d["alerts"].update(enabled=True, accounts=[{"id": "act_1", "name": "TK Túi", "currency": "VND"}],
                               rules=ads.clean_rules([{"group": "all", "name": "DS", "no_purchase_spend": 80000,
                                                       "no_registration_spend": 1}]))
            ads.save(d)
            found = ads.check_alerts()
            self.assertTrue(any("QC đắt" in f and "chưa có lượt mua" in f for f in found))
            self.assertTrue(any("QC tốt" in f and "chưa có lượt hoàn tất đăng ký" in f for f in found))
        finally:
            ads._send_tg = old

    def test_schedule_turn_on_at_time(self):
        from datetime import timedelta
        from scout.util import now_vn
        sent = []
        old = ads._send_tg
        ads._send_tg = lambda text, buttons=None: sent.append(text)
        try:
            ads.accounts()
            t0 = now_vn()
            at = (t0 + timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M")
            ads.add_schedules("act_1", [{"id": "C2", "name": "Balo"}], "on", at, by="Anh")
            with self.assertRaises(ValueError):
                ads.add_schedules("act_1", [{"id": "C2"}], "on", (t0 - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M"))
            self.assertEqual(ads.run_schedules(t0), 0)                      # chưa tới giờ
            self.assertEqual(ads.run_schedules(t0 + timedelta(minutes=31)), 1)
            self.assertIn((("C2",), "ACTIVE"), [((p[0][1],), p[1].get("status")) for p in self.t.posts])
            self.assertEqual(ads.schedules()[0]["st"], "done")
            self.assertTrue(sent and "Hẹn giờ bật" in sent[0])
            late = (t0 + timedelta(minutes=40)).strftime("%Y-%m-%d %H:%M")
            sc = ads.add_schedules("act_1", [{"id": "C1", "name": "Túi"}], "off", late)
            self.assertEqual(ads.run_schedules(t0 + timedelta(hours=14)), 0)  # app mở trễ > 12 giờ → bỏ
            self.assertEqual(next(x for x in ads.schedules() if x["sid"] == sc[0]["sid"])["st"], "skip")
        finally:
            ads._send_tg = old

    def test_session_survives_app_restart(self):
        """Mở app lại: dùng mã + danh sách TKQC đã lưu, không lấy mã bằng trình duyệt nữa."""
        ads.accounts()
        self.assertEqual(self.got, ["U1"])
        ads._tokens.clear()                                   # giả lập tắt app
        ads._act_owner.clear()
        ads._sess_loaded = False
        self.assertEqual([a["id"] for a in ads.cached_accounts()], ["act_1"])
        self.assertEqual(len(ads.objects("act_1", "campaigns", "last_7d", "VND")), 2)
        self.assertEqual(self.got, ["U1"])                    # không phải kết nối lại
        raw = (self.tmp / "ads_session.json").read_text(encoding="utf-8")
        self.assertNotIn('"TOK"', raw)                        # mã không lưu dạng chữ thường


class TestMonetized(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["PRODUCT_SCOUT_DATA"] = str(self.tmp)
        fbs._store, fbs._poster = Store(self.tmp / "facebook.json"), None
        st = fbs.store()
        st.upsert_browser_account("U1", "Anh Lê")
        st.set_browser_pages("U1", [{"id": "M1", "name": "Có tiền", "source": "me", "access_token": "PT1"},
                                    {"id": "M2", "name": "Không", "source": "me", "access_token": "PT2"},
                                    {"id": "M3", "name": "Thiếu mã", "source": "me"}])

    def tearDown(self):
        os.environ.pop("PRODUCT_SCOUT_DATA", None)
        fbs._store, fbs._poster = None, None

    def test_check_and_exclude_from_posting(self):
        def t(method, url, params=None, **kw):
            if "/M1/insights" in url:
                return {"data": [{"name": "content_monetization_earnings", "values": [{"value": {"microAmount": 1520000}}]}]}
            raise GraphError("(#100) metric invalid", 100)
        res = fbs.check_monetization(Graph(t))
        self.assertEqual(res, {"monetized": 1, "not": 1, "unknown": 1})
        st = fbs.store()
        self.assertTrue(st.excluded("M1"))
        self.assertFalse(st.excluded("M2"))
        st.bulk_update(["M2"], monetized_manual=True)          # đánh dấu tay
        self.assertTrue(st.excluded("M2"))
        st.bulk_update(["M2"], monetized_manual="auto")
        self.assertFalse(st.excluded("M2"))
        d = self.tmp / "v"
        d.mkdir()
        make_video(d, "a.mp4", b"a" * 4000)
        st.update_page("M1", folder=str(d), rights_ok=True, caption_mode="original")
        poster = Poster(st, user="Lan", sleep=lambda s: None)
        poster.batch(["M1"], 1, publish=False)
        self.assertEqual(st.data["queue"], [])
        self.assertTrue(any("kiếm tiền" in e["text"] for e in poster.events))
        st.data["settings"]["hide_monetized"] = False          # tắt tùy chọn bỏ Page kiếm tiền
        poster.batch(["M1"], 1, publish=False)
        self.assertEqual(len(st.data["queue"]), 1)


class TestSessionTransport(unittest.TestCase):
    def test_cookie_and_version_sent(self):
        seen = {}

        class Resp:
            def __init__(self, req):
                seen["url"], seen["h"] = req.full_url, dict(req.header_items())

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"data": [{"id": "act_9", "name": "X", "account_status": 1, "currency": "VND"}]}'
        t = ads_api.session_transport("c_user=1; xs=abc", "Mozilla/5.0 Chrome/140")
        a = ads_api.AdsAPI("EAAB", lambda *ar, **kw: t(*ar, **{**kw, "opener": lambda req, timeout: Resp(req)}),
                           base="https://graph.facebook.com/v21.0")
        self.assertEqual(a.ad_accounts()[0]["id"], "act_9")
        self.assertTrue(seen["url"].startswith("https://graph.facebook.com/v21.0/me/adaccounts"))
        self.assertEqual(seen["h"]["Cookie"], "c_user=1; xs=abc")
        self.assertIn("Chrome", seen["h"]["User-agent"])


if __name__ == "__main__":
    unittest.main()


class TestDaily(unittest.TestCase):
    def test_daily_fills_missing_days_and_filters(self):
        seen = {}

        def t(method, url, params=None, data=None, headers=None, timeout=120, opener=None):
            seen.update(params or {})
            return {"data": [{"date_start": "2026-12-02", "spend": "50000", "impressions": "400",
                              "actions": [{"action_type": "onsite_conversion.messaging_conversation_started_7d", "value": "5"}]}]}
        a = ads_api.AdsAPI("TOK", t)
        rows = a.daily("act_1", "2026-12-01", "2026-12-03", ["C1"], "campaigns")
        self.assertEqual(rows[0]["cost_per_message"], 10000)
        self.assertEqual(seen["time_increment"], "1")
        self.assertIn('"campaign.id"', seen["filtering"])
        ads._api_factory = lambda tok: ads_api.AdsAPI(tok, t)
        ads._token_getter = lambda uid: "TOK"
        ads._act_owner["act_1"] = "U1"
        try:
            d = ads.daily("act_1", "2026-12-01", "2026-12-03")
            self.assertEqual([x["date"] for x in d], ["2026-12-01", "2026-12-02", "2026-12-03"])
            self.assertEqual((d[0]["spend"], d[1]["spend"]), (0, 50000))
        finally:
            ads._api_factory, ads._token_getter = ads_api.AdsAPI, None
            ads._act_owner.clear()


class TestExtraMetrics(unittest.TestCase):
    def test_outbound_registration_roas(self):
        r = ads_api.parse_insights({"spend": "100000", "impressions": "5000", "reach": "4000",
                                    "outbound_clicks": [{"action_type": "outbound_click", "value": "40"}],
                                    "actions": [{"action_type": "offsite_conversion.fb_pixel_complete_registration", "value": "4"},
                                                {"action_type": "offsite_conversion.fb_pixel_purchase", "value": "2"}],
                                    "action_values": [{"action_type": "offsite_conversion.fb_pixel_purchase", "value": "500000"}]})
        self.assertEqual((r["outbound_clicks"], r["cost_per_outbound"], r["registrations"], r["cost_per_registration"], r["roas"]),
                         (40, 2500, 4, 25000, 5.0))


MSG = "onsite_conversion.messaging_conversation_started_7d"


def _ad(camp, spend, adset="", ad="", out=0, **acts):
    return {"outbound_clicks": [{"action_type": "outbound_click", "value": str(out)}], "campaign_id": camp, "campaign_name": camp, "adset_name": adset, "ad_id": ad, "ad_name": ad, "spend": str(spend),
            "actions": [{"action_type": {"msg": MSG, "reg": "offsite_conversion.fb_pixel_complete_registration", "lead": "lead"}[k], "value": str(v)}
                        for k, v in acts.items()]}


class TestReport(unittest.TestCase):
    def test_codes(self):
        from scout.ads.report import codes, label
        for name, want in (("TT01 - túi du lịch", ["TT01"]), ("25/12_tdc08_BM02", ["TDC08"]), ("Túi TDCM21 landingpage", ["TDCM21"]),
                           ("TDH 02 CBO 50", ["TDH02"]), ("Tuổi 25-45 test 01", []), ("TDC05 + TT04", ["TDC05", "TT04"]), ("Túi xinh", [])):
            self.assertEqual(codes(name), want, name)
        self.assertEqual(label({"campaign_name": "Chiến dịch mới", "adset_name": "nhóm", "ad_name": "TDC15"}), ("TDC15", True))
        self.assertEqual(label({"campaign_name": "TDC05 + TT04", "adset_name": "TT04 nữ"}), ("TT04", True))
        self.assertEqual(label({"campaign_name": "TDC05 Landing Page"}, True), ("TDC05 landingpage", True))

    def test_groups_picked_by_hand(self):
        from scout.ads import report
        gs = ads.clean_groups([{"name": "Túi du lịch", "ids": ["C1", "C2", "C1"]}, {"name": "Chữ", "kw": ["balo"], "cols": ["spend"]},
                               {"name": "Trùng", "ids": ["C2"]}, {"name": "", "ids": ["C9"]}, {"name": "Rỗng"}])
        self.assertEqual(gs, [{"name": "Túi du lịch", "kw": [], "ids": ["C1", "C2"]}, {"name": "Chữ", "kw": ["balo"], "cols": ["spend"]}])
        self.assertTrue(ads.in_group({"id": "C1", "name": "x"}, gs[0]))                          # dòng chiến dịch
        self.assertTrue(ads.in_group({"id": "A5", "campaign_id": "C2", "name": "x"}, gs[0]))     # QC nằm trong chiến dịch đó
        self.assertFalse(ads.in_group({"id": "C3", "name": "x"}, gs[0]))
        rows = [{**_ad("balo C1", 100, msg=2), "campaign_id": "C1"}, {**_ad("b", 50, msg=1), "campaign_id": "C2"},
                {**_ad("Balo nam", 30, msg=1), "campaign_id": "C3"}, {**_ad("khác", 7, msg=1), "campaign_id": "C4"}]
        with unittest.mock.patch.object(ads, "ad_rows", lambda *a: ([{**r, **ads_api.parse_insights(r)} for r in rows], "")), \
                unittest.mock.patch.object(ads, "load", lambda: {"groups": gs}):
            d = report.build([{"id": "act_1", "name": "TK"}], "2026-12-25", "2026-12-25", by="group")
            self.assertEqual([(r["code"], r["leads"], r["spend"]) for r in d["rows"]], [("Túi du lịch", 3, 150), ("Chữ", 1, 30)])
            self.assertEqual((d["rest"], d["total"]["leads"], d["total"]["spend"]), ({"camps": 1, "leads": 1, "spend": 7}, 4, 180))
            self.assertIn("qc_theo_nhom_", report.export_xlsx()[1])
        with unittest.mock.patch.object(ads, "load", lambda: {}), self.assertRaisesRegex(ValueError, "Chưa có nhóm"):
            report.build([{"id": "act_1"}], "2026-12-25", "2026-12-25", by="group")
        report.STATE["last"] = None

    def test_build_and_excel(self):
        import io
        from openpyxl import load_workbook
        from scout.ads import report
        seen = {}
        data = [_ad("TT01 a", 100000, msg=5), _ad("TT01 b", 57640, msg=4), _ad("TDC05 mess", 1000, msg=1, lead=9),
                _ad("TDC05-Doanh số", 156946, out=33, reg=2), _ad("=1+1", 500), _ad("TT09", 0)]

        def t(method, url, params=None, data_=None, headers=None, timeout=120, opener=None, **kw):
            seen.update(params or {})
            return {"data": data}
        ads._api_factory = lambda tok: ads_api.AdsAPI(tok, t)
        ads._token_getter = lambda uid: "TOK"
        ads._act_owner["act_77"] = "U1"
        try:
            acc = [{"id": "act_77", "name": "TK", "currency": "VND"}]
            d = report.build(acc, "2026-12-25", "2026-12-25")
            self.assertEqual([(r["code"], r["leads"], r["spend"]) for r in d["rows"]],
                             [("TT01", 9, 157640), ("TDC05 landingpage", 33, 156946), ("TDC05", 1, 1000), ("=1+1", 0, 500)])
            self.assertEqual(d["total"], {"leads": 43, "spend": 316086, "messages": 10, "clicks": 33, "regs": 11, "purchases": 0})
            self.assertEqual(d["rows"][1]["regs"], 2)                        # đăng ký để cột riêng, không lẫn với lượt nhấp
            self.assertEqual(json.loads(seen["time_range"]), {"since": "2026-12-25", "until": "2026-12-25"})
            raw, fn = report.export_xlsx()
            self.assertIn("2026-12-25_luc_", fn)
            wb = load_workbook(io.BytesIO(raw))
            rows = list(wb["Theo ma SP"].iter_rows(values_only=True))
            self.assertEqual(rows[:2], [("Mã sản phẩm", "Số KH tiềm năng", "Số $ đã chi tiêu", "Tin nhắn", "Nhấp ra trang đích", "Đăng ký", "Lượt mua"),
                                        ("TT01", 9, 157640, 9, 0, 0, 0)])
            self.assertEqual(wb["Theo ma SP"]["A5"].data_type, "s")          # tên chiến dịch không thành công thức
            self.assertEqual(rows[5], ("Tổng", 43, 316086, 10, 33, 11, 0))
            self.assertEqual(report.build(acc, "2026-12-25", "2026-12-25", "leads")["rows"][2]["leads"], 9)
            with self.assertRaises(ValueError):
                report.build(acc + [{"id": "act_78", "currency": "USD"}], "2026-12-25", "2026-12-25")
            with self.assertRaises(ValueError):
                report.build([], "2026-12-25", "2026-12-25")
        finally:
            ads._api_factory, ads._token_getter = ads_api.AdsAPI, None
            ads._act_owner.clear()
            report.STATE["last"] = None


class TestLimit(unittest.TestCase):
    def test_rate_limit_serves_cached_then_cools_down(self):
        import time as _t
        ads._obj_cache.clear(); ads._cool.clear(); ads._strikes.clear()
        calls = []

        def ok():
            calls.append(1)
            return [{"id": "C1"}]

        def lim():
            calls.append(1)
            raise ads.GraphError("Application request limit reached", 4, 1504022)
        self.assertEqual(ads._cached_read(("obj", "act_9", "c", "t"), "act_9", ok)[1], "")
        self.assertEqual(ads._cached_read(("obj", "act_9", "c", "t"), "act_9", lim)[1], "")      # < 90 giây: dùng số vừa đọc
        self.assertEqual(ads._cached_read(("obj", "act_9", "c", "t"), "act_9", lim, force=True)[1], "")   # bấm Làm mới dồn dập
        self.assertEqual(len(calls), 1)
        ads._obj_cache[("obj", "act_9", "c", "t")] = (_t.time() - 60, [{"id": "C1"}])
        rows, stale = ads._cached_read(("obj", "act_9", "c", "t"), "act_9", lim, force=True)    # bị giới hạn → số cũ
        self.assertTrue(stale and rows == [{"id": "C1"}])
        n = len(calls)
        ads._cached_read(("obj", "act_9", "c", "t"), "act_9", lim, force=True)                  # đang nghỉ → không gọi
        self.assertEqual(len(calls), n)
        with self.assertRaises(ads.Limited):
            ads._cached_read(("obj", "act_9", "x", "t"), "act_9", ok)
        ads._cool["act_9"] = _t.time() - 1
        self.assertEqual(ads._cached_read(("obj", "act_9", "x", "t"), "act_9", ok)[1], "")


class TestLimitMore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ["PRODUCT_SCOUT_DATA"] = self.tmp
        self.reset()
        ads._act_owner.update(act_a="u1", act_b="u1", act_c="u2")
        self.calls, self.err = [], None
        self.old = ads._call
        ads._call = lambda uid, fn: self.fake(uid)

    def tearDown(self):
        ads._call = self.old
        self.reset()
        for k in ("act_a", "act_b", "act_c"):
            ads._act_owner.pop(k, None)
        os.environ.pop("PRODUCT_SCOUT_DATA", None)

    @staticmethod
    def reset():
        ads._obj_cache.clear(); ads._cool.clear(); ads._strikes.clear()
        ads._disk["dir"] = None

    def fake(self, uid):
        self.calls.append(uid)
        if self.err:
            raise GraphError("limit", self.err)
        return [{"id": "C1", "name": "x", "status": "ACTIVE", "effective_status": "ACTIVE", "spend": 5}]

    def age(self, sec):
        for k, (t, d) in list(ads._obj_cache.items()):
            ads._obj_cache[k] = (t - sec, d)

    def test_backoff_doubles_and_resets(self):
        self.err = 80000
        for want in (5, 10, 20, 40, 40):
            with self.assertRaises(ads.Limited):
                ads.objects_ex("act_a", "ads", "maximum", "VND")
            self.assertAlmostEqual(ads.cool_left("act_a") / 60, want, delta=0.1)
            ads._cool.clear()
        self.assertEqual(ads.cool_left("act_b"), 0)               # lỗi riêng của 1 TKQC
        self.err = None
        ads.objects_ex("act_a", "ads", "maximum", "VND")
        self.assertEqual(ads._strikes, {})

    def test_user_limit_rests_all_accounts_of_that_facebook(self):
        self.err = 17
        with self.assertRaises(ads.Limited):
            ads.objects_ex("act_a", "ads", "maximum", "VND")
        n = len(self.calls)
        with self.assertRaises(ads.Limited):
            ads.objects_ex("act_b", "ads", "maximum", "VND")      # cùng nick Facebook → không hỏi thêm
        self.assertEqual(len(self.calls), n)
        self.err = None
        self.assertTrue(ads.objects_ex("act_c", "ads", "maximum", "VND")[0])

    def test_numbers_survive_restart_and_toggle_updates_them(self):
        ads.objects_ex("act_a", "campaigns", "maximum", "VND")
        self.reset()                                              # mở lại app
        self.err = 4
        rows, stale = ads.objects_ex("act_a", "campaigns", "maximum", "VND")
        self.assertEqual((rows[0]["id"], stale, len(self.calls)), ("C1", "", 1))
        self.age(600)
        rows, stale = ads.objects_ex("act_a", "campaigns", "maximum", "VND")
        self.assertTrue(rows and stale)                           # bị giới hạn → vẫn có số cũ
        self.err = None
        ads.set_status("act_a", "C1", False)
        self.assertEqual(rows[0]["effective_status"], "PAUSED")

    def test_yesterdays_today_is_not_shown(self):
        ads.objects_ex("act_a", "ads", "today", "VND")
        ads.objects_ex("act_a", "ads", "maximum", "VND")
        self.age(86400)
        self.err = 4
        with self.assertRaises(ads.Limited):
            ads.objects_ex("act_a", "ads", "today", "VND")
        self.assertIn("/", ads.objects_ex("act_a", "ads", "maximum", "VND")[1])

    def test_auto_pause_never_uses_old_numbers(self):
        ads.objects_ex("act_a", "ads", "today", "VND")
        with ads._lock:
            d = ads.load()
            d["alerts"].update(enabled=True, auto_pause=True, no_message_spend=1, accounts=[{"id": "act_a", "name": "A"}])
            ads.save(d)
        ads._obj_cache[("obj", "act_a", "ads", "today")][1][0].update(messages=0, spend=999)
        t, data = ads._obj_cache[("obj", "act_a", "ads", "today")]
        with unittest.mock.patch.object(ads, "CACHE_S", 0):
            self.err = 4
            self.assertEqual(ads.check_alerts(), [])
        self.assertEqual(data[0]["status"], "ACTIVE")

