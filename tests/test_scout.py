"""Kiểm thử: chạy bằng `python -m pytest -q` hoặc `python -m unittest discover tests`."""
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout import economics, matching  # noqa: E402
from scout.config import load_config  # noqa: E402
from scout.keywords import to_chinese  # noqa: E402
from scout.models import PriceTier, Product, SourceOffer, Video  # noqa: E402
from scout.pipeline import run_pipeline  # noqa: E402
from scout.sheets.backends import GoogleSheetsBackend, HYPERLINK_RE, MemoryBackend, XlsxBackend  # noqa: E402
from scout.sheets.merge import Link, merge_table  # noqa: E402
from scout.sheets.schema import PRODUCTS, TAB_LOG, TAB_MARKET, TAB_PRODUCTS, TAB_SOURCES, TAB_SUMMARY, TAB_VIDEOS  # noqa: E402
from scout.signals import apply_filter, classify_comment, compute_metrics  # noqa: E402
from scout.util import VN_TZ, parse_kv  # noqa: E402

CFG = load_config(ROOT / "config.example.toml")
CFG["run"]["mode"] = "sample"


def table(backend, tab):
    h, rows = backend.read(tab)
    return h, [dict(zip(h, r)) for r in rows]


class TestSignals(unittest.TestCase):
    def test_intent_classification(self):
        self.assertEqual(classify_comment("giá bao nhiêu vậy shop"), "Hỏi giá")
        self.assertEqual(classify_comment("bn tiền v"), "Hỏi giá")
        self.assertEqual(classify_comment("mua ở đâu ạ"), "Hỏi nơi mua")
        self.assertEqual(classify_comment("xin link"), "Hỏi nơi mua")
        self.assertEqual(classify_comment("có màu trắng không"), "Hỏi màu/kích thước")
        self.assertEqual(classify_comment("求链接"), "Hỏi nơi mua")
        self.assertEqual(classify_comment("多少钱"), "Hỏi giá")
        self.assertEqual(classify_comment("đẹp quá trời"), "")
        self.assertEqual(classify_comment("mẫu này xinh ghê"), "")
        self.assertEqual(classify_comment("gia đình mình ai cũng thích"), "")

    def test_missing_metrics_are_reported(self):
        v = Video(id="v", platform="tiktok_vn", url="u", views=10000, likes=500, comments=20, shares=None,
                  posted_at=datetime(2026, 11, 21, tzinfo=VN_TZ), fetched_at=datetime(2026, 12, 1, tzinfo=VN_TZ))
        compute_metrics(v)
        self.assertAlmostEqual(v.engagement_rate, 0.052)
        self.assertIn("Thiếu: chia sẻ", v.calc_note)
        self.assertIn("(thích + bình luận)", v.calc_note)
        self.assertAlmostEqual(v.views_per_day, 1000)

        empty = Video(id="e", platform="douyin", url="u2")
        compute_metrics(empty)
        self.assertIsNone(empty.engagement_rate)
        self.assertIsNone(empty.views_per_day)
        self.assertIn("lượt xem", empty.calc_note)

    def test_filter_by_platform_and_category(self):
        v = Video(id="v", platform="tiktok_vn", url="u", views=9000, category="phụ kiện",
                  posted_at=datetime(2026, 11, 25, tzinfo=VN_TZ), fetched_at=datetime(2026, 12, 1, tzinfo=VN_TZ))
        compute_metrics(v)
        apply_filter(v, CFG)                     # ngưỡng riêng ngành phụ kiện: 8.000
        self.assertTrue(v.passes_filter)
        v.category = "túi xách nữ"              # ngưỡng TikTok chung: 20.000
        apply_filter(v, CFG)
        self.assertFalse(v.passes_filter)
        old = Video(id="o", platform="douyin", url="u", views=10 ** 6,
                    posted_at=datetime(2026, 10, 1, tzinfo=VN_TZ), fetched_at=datetime(2026, 12, 1, tzinfo=VN_TZ))
        compute_metrics(old)
        apply_filter(old, CFG)
        self.assertFalse(old.passes_filter)
        self.assertIn("ngày", old.filter_note)


class TestKeywords(unittest.TestCase):
    def test_vi_to_zh(self):
        self.assertEqual(to_chinese("túi xách nữ")[0], "女士手提包")
        self.assertEqual(to_chinese("túi du lịch chống nước")[0], "旅行包防水")
        zh, missing = to_chinese("túi xách abcxyz")
        self.assertEqual(missing, ["abcxyz"])


def _product():
    feats = parse_kv("kiểu=kẹp nách; khóa=khóa kéo; dây=xích tháo rời; ngăn=1 ngăn + 1 ngăn trong; chất liệu=da PU")
    return Product(id="P-X", name="test", model_code="XM-1", features=feats, variant=parse_kv("màu=đen; size=nhỏ"))


def _offer(url, attrs, variant, tiers, code="", sample=False):
    return SourceOffer(id=url + variant, url=url, link_to="XM-1", model_code=code, attributes=parse_kv(attrs),
                       variant=parse_kv(variant), variant_text=variant, tiers=tiers, moq=2,
                       cn_ship_cny=2, weight_kg=0.35, sample_checked=sample)


class TestMatching(unittest.TestCase):
    def test_near_identical_and_variant_price(self):
        full = "kiểu=kẹp nách; khóa=khóa kéo; dây=xích tháo rời; ngăn=1 ngăn + 1 ngăn trong; chất liệu=da PU"
        p = _product()
        exact = _offer("u1", full, "màu=đen; size=nhỏ", [PriceTier(2, 49, 28), PriceTier(50, 199, 25)], code="XM-1")
        cheaper_other_variant = _offer("u1", full, "màu=trắng; size=nhỏ", [PriceTier(2, None, 19)], code="XM-1")
        lookalike = _offer("u2", full.replace("khóa=khóa kéo", "khóa=nam châm"), "màu=đen; size=nhỏ", [PriceTier(2, None, 20)])
        partial = _offer("u3", "kiểu=kẹp nách; khóa=khóa kéo", "màu=đen", [PriceTier(2, None, 26)])
        p.sources = [cheaper_other_variant, lookalike, exact, partial]
        matching.evaluate_offers(p, CFG)

        self.assertEqual(exact.match_label, matching.VERIFIED)
        self.assertEqual(lookalike.match_label, matching.SIMILAR)
        self.assertTrue(any("khóa" in d and "nam châm" in d for d in lookalike.diff_keys))
        self.assertEqual(partial.match_label, matching.NEED_CHECK)
        self.assertIn("ngăn", partial.unknown_keys)
        # giá thấp hơn của biến thể khác không được dùng
        self.assertIsNone(cheaper_other_variant.unit_price_cny)
        self.assertIs(p.best_source, exact)
        self.assertEqual(exact.unit_price_cny, 25)               # bậc 50–199 cho SL 50
        self.assertEqual(exact.rank, 1)
        self.assertEqual(cheaper_other_variant.rank, 0)
        self.assertLessEqual(len([o for o in p.sources if o.rank > 1]), 3)

    def test_code_match_without_priority_details_is_not_verified(self):
        p = _product()
        o = _offer("u", "kiểu=kẹp nách; chất liệu=da PU", "màu=đen; size=nhỏ", [PriceTier(1, None, 25)], code="XM-1")
        p.sources = [o]
        matching.evaluate_offers(p, CFG)
        self.assertEqual(o.match_label, matching.NEED_CHECK)

    def test_sample_checked_is_verified(self):
        p = _product()
        o = _offer("u", "kiểu=kẹp nách", "màu=đen; size=nhỏ", [PriceTier(1, None, 25)], sample=True)
        p.sources = [o]
        matching.evaluate_offers(p, CFG)
        self.assertEqual(o.match_label, matching.VERIFIED)


class TestEconomics(unittest.TestCase):
    def test_breakeven_cpa_by_hand(self):
        c = CFG["costs"]
        lc = economics.landed_cost(25, c, cn_ship_cny=2, weight_kg=0.35)
        # 25×3700 + 2×3700 + 3%×92.500 + 0,35×32.000 + 0
        self.assertAlmostEqual(lc["total"], 92500 + 7400 + 2775 + 11200)
        po = economics.per_order(239000, lc["total"], c, return_rate=0.10)
        # 239.000 − 113.875 − 14%×239.000 − 4%×239.000 − 10%×35.000 − (4.000+8.000+2.000)
        expected = 239000 - 113875 - 33460 - 9560 - 3500 - 14000
        self.assertAlmostEqual(po["profit_before_ads"], expected)
        self.assertAlmostEqual(po["breakeven_cpa"], 64605)

    def test_negative_profit_gives_zero_cpa(self):
        po = economics.per_order(40000, 41000, CFG["costs"], 0.1)
        self.assertLess(po["profit_before_ads"], 0)
        self.assertEqual(po["breakeven_cpa"], 0)

    def test_missing_cost_keeps_status_need_verify(self):
        mem = MemoryBackend()
        s = run_pipeline(CFG, backend=mem)
        by_id = {p.id: p for p in s["products_obj"]}
        # túi du lịch: nguồn chỉ "Cần xác minh" → không được "Ưu tiên test"
        travel = [p for p in by_id.values() if "du lịch" in p.name][0]
        self.assertEqual(travel.status, "Cần xác minh")
        self.assertTrue(travel.to_verify)
        gau = by_id["P-GB07"]
        self.assertEqual(gau.status, "Tạm bỏ")
        kep = by_id["P-XM2381"]
        self.assertAlmostEqual(kep.economics["scenarios"]["co_so"]["breakeven_cpa"], 64605)


class TestMerge(unittest.TestCase):
    def test_upsert_preserves_manual_and_extra_and_old_values(self):
        h, rows, st = merge_table(PRODUCTS, [], [], [{"ID sản phẩm": "P1", "Tên sản phẩm": "A", "Điểm (100)": 50,
                                                      "Giá vốn về kho": 100}])
        self.assertEqual(st["added"], 1)
        d = dict(zip(h, rows[0]))
        d["Ghi chú"] = "gọi NCC"
        d["Quyết định test"] = "Có"
        h2 = h + ["Cột riêng của tôi"]
        r2 = [[d.get(x) for x in h] + ["giữ nhé"]]
        h3, rows3, st3 = merge_table(PRODUCTS, h2, r2, [
            {"ID sản phẩm": "P1", "Tên sản phẩm": "A2", "Điểm (100)": 60, "Giá vốn về kho": None,
             "Ghi chú": "KHÔNG ĐƯỢC GHI", "Quyết định test": ""},
            {"ID sản phẩm": "P2", "Tên sản phẩm": "B", "Điểm (100)": 70},
        ])
        self.assertEqual(len(rows3), 2)
        rows3 = {r[0]: dict(zip(h3, r)) for r in rows3}
        p1 = rows3["P1"]
        self.assertEqual(p1["Ghi chú"], "gọi NCC")
        self.assertEqual(p1["Quyết định test"], "Có")
        self.assertEqual(p1["Cột riêng của tôi"], "giữ nhé")
        self.assertEqual(p1["Giá vốn về kho"], 100)          # dữ liệu mới rỗng → giữ giá trị cũ
        self.assertEqual(p1["Tên sản phẩm"], "A2")
        self.assertEqual(h3[0], "ID sản phẩm")
        self.assertEqual(list(rows3)[0], "P2")              # sắp theo điểm giảm dần


class TestPipelineSync(unittest.TestCase):
    def test_run_twice_no_duplicates_keeps_manual_notes(self):
        mem = MemoryBackend()
        run_pipeline(CFG, backend=mem)
        counts1 = {t: len(mem.tabs[t][1]) for t in (TAB_PRODUCTS, TAB_VIDEOS, TAB_SOURCES, TAB_MARKET)}

        # người dùng nhập tay
        h, rows = mem.tabs[TAB_PRODUCTS]
        i_note, i_dec, i_bud = h.index("Ghi chú"), h.index("Quyết định test"), h.index("Ngân sách thực tế")
        rows[0][i_note], rows[0][i_dec], rows[0][i_bud] = "Đã hỏi xưởng", "Test", 2000000
        pid = rows[0][0]
        hv, rv = mem.tabs[TAB_VIDEOS]
        rv[0][hv.index("Ghi chú")] = "video mẫu tốt"
        vid = rv[0][0]

        s2 = run_pipeline(CFG, backend=mem)
        counts2 = {t: len(mem.tabs[t][1]) for t in counts1}
        self.assertEqual(counts1, counts2)
        _, prods = table(mem, TAB_PRODUCTS)
        p = next(r for r in prods if r["ID sản phẩm"] == pid)
        self.assertEqual((p["Ghi chú"], p["Quyết định test"], p["Ngân sách thực tế"]), ("Đã hỏi xưởng", "Test", 2000000))
        _, vids = table(mem, TAB_VIDEOS)
        self.assertEqual(next(r for r in vids if r["ID video"] == vid)["Ghi chú"], "video mẫu tốt")
        self.assertEqual(s2["sync"][TAB_PRODUCTS]["added"], 0)
        # nhật ký: 2 lần chạy, không ghi đè
        _, logs = table(mem, TAB_LOG)
        self.assertEqual(len({r["Lần chạy"] for r in logs}), 2)

    def test_failed_source_continues_and_keeps_old_values(self):
        mem = MemoryBackend()
        run_pipeline(CFG, backend=mem)
        _, before = table(mem, TAB_PRODUCTS)
        before = {r["ID sản phẩm"]: r for r in before}

        tmp = Path(tempfile.mkdtemp())
        try:
            for f in (ROOT / "sample_data").glob("*.csv"):
                shutil.copy(f, tmp / f.name)
            (tmp / "nguon_1688.csv").write_text(
                (tmp / "nguon_1688.csv").read_text(encoding="utf-8").replace("2-49:28|50-199:25|200+:23", "giá-lỗi"),
                encoding="utf-8")
            s = run_pipeline(CFG, backend=mem, data_dir=tmp)
        finally:
            shutil.rmtree(tmp)
        self.assertTrue(any("1688" in e["source"] for e in s["errors"]))
        self.assertTrue(s["sink_ok"])
        _, after = table(mem, TAB_PRODUCTS)
        for r in after:
            old = before[r["ID sản phẩm"]]
            for col in ("Trạng thái", "Điểm (100)", "Giá vốn về kho", "CPA hòa vốn – Cơ sở"):
                self.assertEqual(r[col], old[col], f"{r['ID sản phẩm']} {col} bị ghi đè")
        _, logs = table(mem, TAB_LOG)
        self.assertTrue(any(r["Kết quả"] == "LỖI" and "dòng" in (r["Chi tiết lỗi / ghi chú"] or "") for r in logs))
        self.assertEqual(len(mem.tabs[TAB_SOURCES][1]), 9)   # tab nguồn giữ nguyên

    def test_videos_grouped_without_double_counting(self):
        s = run_pipeline(CFG, backend=MemoryBackend())
        kep = next(p for p in s["products_obj"] if p.id == "P-XM2381")
        self.assertEqual(len(kep.videos), 3)                  # 2 video có mã + 1 video gộp theo đặc điểm
        self.assertEqual(s["products"], 5)


class TestBackends(unittest.TestCase):
    def test_xlsx_roundtrip_and_formula_injection(self):
        tmp = Path(tempfile.mkdtemp()) / "t.xlsx"
        try:
            b = XlsxBackend(tmp)
            run_pipeline(CFG, backend=b)
            b2 = XlsxBackend(tmp)
            h, rows = b2.read(TAB_PRODUCTS)
            rows[0][h.index("Ghi chú")] = "=HACK()"
            b2.write(PRODUCTS, h, rows)
            b2.finalize()
            run_pipeline(CFG, backend=XlsxBackend(tmp))
            b3 = XlsxBackend(tmp)
            self.assertEqual(b3.wb.sheetnames[:2], [TAB_SUMMARY, TAB_PRODUCTS])
            h, rows = b3.read(TAB_PRODUCTS)
            self.assertEqual(len(rows), 5)
            ws = b3.wb[TAB_PRODUCTS]
            cell = ws.cell(row=2, column=h.index("Ghi chú") + 1)
            self.assertEqual(cell.data_type, "s")             # lưu dạng chữ, không thành công thức
            link = rows[0][h.index("Video tốt nhất")]
            self.assertIsInstance(link, Link)
        finally:
            shutil.rmtree(tmp.parent)

    def test_google_cell_encoding(self):
        self.assertEqual(GoogleSheetsBackend._cell("=IMPORTXML(x)"), "'=IMPORTXML(x)")
        self.assertEqual(GoogleSheetsBackend._cell("-5% giảm"), "'-5% giảm")
        self.assertEqual(GoogleSheetsBackend._cell(Link("https://detail.1688.com/offer/1.html", "Mở")),
                         "https://detail.1688.com/offer/1.html")      # không dùng công thức (tránh #ERROR! theo ngôn ngữ)
        m = HYPERLINK_RE.match('=HYPERLINK("https://a.b/c?x=""1""","Mở")')   # vẫn đọc được link cũ dạng công thức
        self.assertEqual(m.group(1).replace('""', '"'), 'https://a.b/c?x="1"')
        m = HYPERLINK_RE.match('=HYPERLINK("https://a.b";"Mở")')
        self.assertEqual(m.group(1), "https://a.b")
        self.assertEqual(GoogleSheetsBackend._cell(12.5), 12.5)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------
# Mô phỏng gspread để kiểm thử luồng ghi Google Sheets mà không cần mạng
# ---------------------------------------------------------------------------
import types  # noqa: E402


def _install_fake_gspread():
    if "gspread" in sys.modules and getattr(sys.modules["gspread"], "_fake", False):
        return
    g = types.ModuleType("gspread")
    g._fake = True

    class WorksheetNotFound(Exception):
        pass
    g.WorksheetNotFound = WorksheetNotFound
    u = types.ModuleType("gspread.utils")

    def rowcol_to_a1(r, c):
        s = ""
        while c:
            c, rem = divmod(c - 1, 26)
            s = chr(65 + rem) + s
        return f"{s}{r}"
    u.rowcol_to_a1 = rowcol_to_a1
    g.utils = u
    sys.modules["gspread"], sys.modules["gspread.utils"] = g, u


class FakeWS:
    _next = 100

    def __init__(self, title, rows, cols):
        FakeWS._next += 1
        self.id, self.title, self.row_count, self.col_count, self.values = FakeWS._next, title, rows, cols, []

    def get(self, **kw):
        assert kw.get("value_render_option") == "FORMULA"
        return [list(r) for r in self.values]

    def batch_clear(self, ranges):
        self.values = []

    def resize(self, rows, cols):
        self.row_count, self.col_count = rows, cols

    def update(self, values, range_name, value_input_option):
        assert value_input_option == "USER_ENTERED"
        self.values = [[(v[1:] if isinstance(v, str) and v.startswith("'") else v) for v in r] for r in values]


class FakeSS:
    id = "FAKE_SHEET"

    def __init__(self):
        self.ws, self.rules, self.requests = {}, {}, []

    def worksheet(self, name):
        if name not in self.ws:
            raise sys.modules["gspread"].WorksheetNotFound(name)
        return self.ws[name]

    def add_worksheet(self, title, rows, cols):
        self.ws[title] = FakeWS(title, rows, cols)
        return self.ws[title]

    def worksheets(self):
        return list(self.ws.values())

    def fetch_sheet_metadata(self):
        return {"sheets": [{"properties": {"sheetId": w.id}, "conditionalFormats": list(self.rules.get(w.id, []))}
                           for w in self.ws.values()]}

    def batch_update(self, body):
        self.requests.append(body["requests"])
        for r in body["requests"]:
            if "deleteConditionalFormatRule" in r:
                d = r["deleteConditionalFormatRule"]
                self.rules[d["sheetId"]].pop(d["index"])
            if "addConditionalFormatRule" in r:
                rule = r["addConditionalFormatRule"]["rule"]
                self.rules.setdefault(rule["ranges"][0]["sheetId"], []).insert(0, rule)


class FakeClient:
    def __init__(self):
        self.ss = FakeSS()

    def open_by_key(self, key):
        return self.ss


class TestGoogleBackendFlow(unittest.TestCase):
    def test_two_runs_against_fake_sheets(self):
        _install_fake_gspread()
        client = FakeClient()
        run_pipeline(CFG, backend=GoogleSheetsBackend(sheet_id="x", client=client))
        ws = client.ss.ws[TAB_PRODUCTS]
        h = ws.values[0]
        self.assertTrue(str(ws.values[1][h.index("Video tốt nhất")]).startswith("https://"))
        self.assertFalse(any(str(c).startswith("=") for r in ws.values for c in r))
        ws.values[1][h.index("Kết quả test")] = "ROAS 2.1"
        user_rule = {"ranges": [{"sheetId": ws.id}], "booleanRule": {"condition": {"type": "NUMBER_GREATER", "values": [{"userEnteredValue": "80"}]}}}
        client.ss.rules[ws.id].append(user_rule)
        n_rules = len(client.ss.rules[ws.id])

        run_pipeline(CFG, backend=GoogleSheetsBackend(sheet_id="x", client=client))
        ws = client.ss.ws[TAB_PRODUCTS]
        self.assertEqual(len(ws.values), 6)                                 # 1 tiêu đề + 5 sản phẩm
        self.assertIn("ROAS 2.1", [r[h.index("Kết quả test")] for r in ws.values])
        self.assertEqual(len(client.ss.rules[ws.id]), n_rules)              # không nhân bản quy tắc màu
        self.assertIn(user_rule, client.ss.rules[ws.id])                    # quy tắc của người dùng còn nguyên
        order = [r["updateSheetProperties"]["properties"] for r in client.ss.requests[-1]
                 if "updateSheetProperties" in r and "index" in r["updateSheetProperties"]["properties"]]
        first = next(p["sheetId"] for p in order if p["index"] == 0)
        self.assertEqual(first, client.ss.ws[TAB_SUMMARY].id)
        second = next(p["sheetId"] for p in order if p["index"] == 1)
        self.assertEqual(second, client.ss.ws[TAB_PRODUCTS].id)
        self.assertEqual(len(client.ss.ws[TAB_VIDEOS].values), 12)


class TestGoogleFallback(unittest.TestCase):
    def test_missing_google_credentials_falls_back_to_excel(self):
        import os as _os
        tmp = Path(tempfile.mkdtemp())
        old = {k: _os.environ.pop(k, None) for k in ("GOOGLE_SERVICE_ACCOUNT_FILE", "PRODUCT_SCOUT_DATA")}
        _os.environ["PRODUCT_SCOUT_DATA"] = str(tmp)
        try:
            cfg = load_config(ROOT / "config.example.toml")
            cfg["run"]["mode"] = "sample"
            cfg["sink"]["type"] = "google"
            s = run_pipeline(cfg)
            self.assertTrue(s["sink_ok"])
            self.assertTrue(s["location"].endswith("ket_qua.xlsx"))
            self.assertTrue(any("Google Sheets" in e["source"] for e in s["skipped"]))
        finally:
            _os.environ.pop("PRODUCT_SCOUT_DATA", None)
            for k, v in old.items():
                if v is not None:
                    _os.environ[k] = v
            shutil.rmtree(tmp)


class TestSummaryTab(unittest.TestCase):
    def test_summary_rows_per_run_newest_first(self):
        mem = MemoryBackend()
        cfg = load_config(ROOT / "config.example.toml")
        cfg["run"].update(mode="sample", user="Lan")
        s1 = run_pipeline(cfg, backend=mem)
        cfg["run"]["user"] = "Minh"
        s2 = run_pipeline(cfg, backend=mem)
        h, rows = mem.tabs[TAB_SUMMARY]
        self.assertEqual(h[:11], ["Ngày", "Người chạy", "Tên sản phẩm", "Link sản phẩm (1688)", "Giá nhập 1688 (¥)",
                                  "Giá bán dự kiến (₫)", "Link video TikTok", "Lượt xem TikTok", "Link video Douyin",
                                  "Lượt xem Douyin", "Điểm đánh giá (100)"])
        self.assertEqual(len(rows), 10)                                   # 5 sản phẩm × 2 lần chạy
        rows = [dict(zip(h, r)) for r in rows]
        self.assertEqual([r["Người chạy"] for r in rows[:5]], ["Minh"] * 5)  # lần chạy mới nhất ở trên
        kep = next(r for r in rows if r["ID sản phẩm"] == "P-XM2381")
        self.assertEqual(str(kep["Link sản phẩm (1688)"]), "https://detail.1688.com/offer/600000000001.html")
        self.assertEqual(kep["Giá nhập 1688 (¥)"], 25)
        self.assertEqual(kep["Lượt xem Douyin"], 1350000)                 # mỗi nền tảng một video tốt nhất
        self.assertTrue(str(kep["Link video Douyin"]).startswith("https://www.douyin.com/video/"))
        self.assertEqual(kep["Lượt xem TikTok"], 482000)
        self.assertTrue(str(kep["Link video TikTok"]).startswith("https://www.tiktok.com/"))
        self.assertGreater(kep["Điểm đánh giá (100)"], 0)
        # ghi chú nhập tay ở dòng cũ được giữ khi chạy tiếp
        h, rr = mem.tabs[TAB_SUMMARY]
        rr[-1][h.index("Ghi chú")] = "đã gọi xưởng"
        run_pipeline(cfg, backend=mem)
        h, rr = mem.tabs[TAB_SUMMARY]
        self.assertEqual(len(rr), 15)
        self.assertIn("đã gọi xưởng", [r[h.index("Ghi chú")] for r in rr])
