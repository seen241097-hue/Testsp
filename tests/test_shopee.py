"""Mục Shopee: đọc file, tính lãi, khuyến mãi, xuất file đăng hàng loạt, xếp việc đơn hoàn, chấm quảng cáo."""
import base64
import io
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from datetime import timedelta
from http.server import ThreadingHTTPServer
from unittest import mock

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.datavalidation import DataValidation

from scout import auth, shopee as sp, web
from scout.util import fmt_vn, now_vn

DESC = "Túi du lịch vải dù, có ngăn đựng giày riêng, dây đeo tháo rời, quai xách may chắc chắn, gấp gọn khi không dùng. Giặt tay bằng nước lạnh."


def xlsx(*sheets) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for rows in sheets:
        ws = wb.create_sheet()
        for r in rows:
            ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


PRICE = xlsx([["Hướng dẫn"]], [
    ["et_title_product_id", "et_title_product_name", "et_title_variation_id", "et_title_variation_name", "et_title_parent_sku", "et_title_variation_sku", "et_title_variation_price", "et_title_variation_stock"],
    ["sales_info", "x"], ["Mã Sản phẩm", "Tên Sản phẩm", "Mã Phân loại", "Tên phân loại", "SKU Sản phẩm", "SKU", "Giá", "Số lượng"],
    [None, "Bắt buộc", None, None, "Không bắt buộc", None, "Nhập giá", None],
    ["111", "Túi TT01", "9001", "Đen", "TT01", "TT01-1", "200000", "10"], ["111", "Túi TT01", "9002", "Hồng", "TT01", "TT01-2", "200.000", "0"],
    ["222", "=Túi TDC08", "0", None, "TDC08", None, 100000, 5]])


def template() -> bytes:
    keys = ["ps_category", "ps_product_name", "ps_product_description", "ps_sku_parent_short", "et_title_variation_integration_no", "et_title_variation_1",
            "et_title_option_for_variation_1", "ps_price", "ps_stock", "ps_sku_short", "ps_item_cover_image", "ps_item_image_1", "ps_weight", "channel_id.5000", "channel_id.5001"]
    wb = Workbook()
    wb.active.title = "Hướng dẫn"
    ws = wb.create_sheet("Bản đăng tải")
    for r in (keys, ["basic", "abc", "0"], ["Ngành hàng", "Tên sản phẩm"] + [""] * 10 + ["Cân nặng", "Hỏa Tốc", "Nhanh"], ["Tùy chọn"], ["Vui lòng"], ["từ 10 đến 120 ký tự"],
              ["", "Hàng cũ", "cũ", "", "OLD"], ["", "Hàng cũ", "cũ", "", "OLD"], ["", "Hàng cũ", "cũ", "", "OLD"]):
        ws.append(r)
    dv = DataValidation(type="list", formula1='"Bật,Tắt"')
    dv.add("N7:O1007")
    ws.add_data_validation(dv)
    ws.freeze_panes = "A5"
    b = io.BytesIO()
    wb.save(b)
    out = io.BytesIO()                                       # Shopee ghi sai chuẩn chỗ này
    with zipfile.ZipFile(io.BytesIO(b.getvalue())) as z, zipfile.ZipFile(out, "w") as w:
        for n in z.namelist():
            w.writestr(n, z.read(n).replace(b'"bottomLeft"', b'"bottom_left"'))
    return out.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        p = mock.patch.dict(os.environ, {"PRODUCT_SCOUT_DATA": t.name})
        p.start()
        self.addCleanup(p.stop)

    def imp(self, kind, raw, name="f.xlsx", now=None):
        m = sp.parse(kind, name, raw)
        return sp.import_file(m["token"], {f["key"]: f["col"] for f in m["fields"]}, now)

    def prices(self):
        self.imp("price", PRICE)
        sp.save_settings({"fee": "10", "ads": "5", "pack": "5.000", "margin": "10"})


class TestPrice(Base):
    def test_numbers(self):
        for a, b in (("159.000", 159000), ("₫1.234.567", 1234567), ("1.234.567,5", 1234567.5), ("1,234.50", 1234.5), ("12,5%", 12.5), ("", None), ("abc", None), (float("nan"), None)):
            self.assertEqual(sp.num(a), b, a)
        self.assertEqual(sp.dec("3,456"), 3.456)

    def test_import_and_profit(self):
        self.prices()
        rows = {r["key"]: r for r in sp.public("price")["rows"]}
        self.assertEqual(set(rows), {"9001", "9002", "222|"})
        self.assertEqual(rows["9001"]["st"], "Thiếu giá nhập")
        self.assertEqual(sp.set_cost("9001", "cost", "120.000", same=True), 2)
        r = {r["key"]: r for r in sp.public("price")["rows"]}["9001"]
        self.assertEqual(r["profit"], 200000 * 0.85 - 125000)          # phí 10% + ads 5%, đóng gói 5.000
        self.assertEqual(r["floor"], 166700)                            # 125000 / 0.75 làm tròn lên 100đ
        self.assertTrue(sp.econ(r["floor"], 120000, 10, sp._load()["settings"])["enough"])
        self.assertFalse(sp.econ(r["floor"] - 100, 120000, 10, sp._load()["settings"])["enough"])
        sp.set_cost("9001", "sale", "140000")
        self.assertEqual({r["key"]: r["st"] for r in sp.public("price")["rows"]}["9001"], "LỖ")
        self.imp("price", PRICE)                                         # nhập lại file giá: giá nhập còn nguyên
        self.assertEqual({r["key"]: r["cost"] for r in sp.public("price")["rows"]}["9002"], 120000)

    def test_cost_file(self):
        self.prices()
        r = self.imp("cost", "SKU;Giá nhập\nTT01-1;90.000\nTDC08;50000\n".encode("utf-8-sig"), "g.csv")
        self.assertEqual((r["ok"], r["missing"]), (2, 1))
        with self.assertRaises(sp.ShopeeError):
            self.imp("cost", "SKU,Giá nhập\nKHAC,1000\n".encode())

    def test_missing_fee_not_guessed(self):
        self.imp("price", PRICE)
        sp.set_cost("222|", "cost", "50000")
        self.assertEqual(sp.public("price")["rows"][2]["st"], "Thiếu phí sàn")

    def test_bad_files(self):
        for raw in (b"", b"PK\x03\x04hong", b"\xd0\xcf\x11\xe0abc", b"\x00\x01\x02" * 50):
            with self.assertRaises(sp.ShopeeError):
                sp.parse("price", "x", raw)
        with self.assertRaises(sp.ShopeeError):
            m = sp.parse("price", "x.csv", "a,b\n1,2\n".encode())
            sp.import_file(m["token"], {})

    def test_sale_invite(self):
        self.prices()
        for k in ("9001", "9002", "222|"):
            sp.set_cost(k, "cost", "100000" if k != "222|" else "70000")    # 9001: đủ lãi từ 140.000
        r = self.imp("sale", xlsx([["Mã phân loại", "SKU", "Giá đề xuất"], ["9001", "", 185000], ["9001", "", 150000], ["9002", "", 185000], ["", "TDC08", 95000], ["777", "", 1000]]))
        self.assertEqual(r["ok"], 5)
        got = [(x["do"], x["send"]) for x in sp.public("price")["sale"]]
        self.assertEqual(got, [("Nhận", 185000), ("Sửa giá", 180000), ("Bỏ qua", None), ("Từ chối", None), ("Bỏ qua", None)])

    def test_corrupt_store_kept(self):
        sp._file().write_text("{hong", encoding="utf-8")
        self.assertEqual(sp.public("price")["rows"], [])
        self.assertEqual(len(list(sp._file().parent.glob("shopee.hong-*.json"))), 1)


class TestPromo(Base):
    def test_calc(self):
        self.prices()
        sp.set_cost("9001", "cost", "120000", same=True)
        r = sp.promo_calc(sp._load(), {"type": "discount", "unit": "pct", "value": "20", "q": "tt01"})
        self.assertEqual({(x["pay"], x["profit"], x["st"]) for x in r["rows"]}, {(160000, 11000, "SÁT LÃI")})
        self.assertEqual(r["rows"][0]["max_off"], 16.6)
        r = sp.promo_calc(sp._load(), {"type": "voucher", "unit": "pct", "value": "50", "cap": "30.000", "min": "300.000", "uses": "100", "q": "đen"})
        x = r["rows"][0]
        self.assertEqual((x["n"], x["pay"], x["profit"], r["spend"]), (2, 370000, round(370000 * .85 - 245000), 3_000_000))
        self.assertEqual(sp.promo_calc(sp._load(), {"type": "combo", "unit": "vnd", "value": "500000", "qty": 2, "q": "đen"})["rows"][0]["st"], "Giảm quá giá bán")
        for bad in ({"value": "100"}, {"value": ""}, {"value": "5", "start": "2027-01-02T00:00", "end": "2027-01-01T00:00"}, {"value": "5", "q": "khongco"}):
            with self.assertRaises(sp.ShopeeError):
                sp.promo_calc(sp._load(), {"type": "discount", "unit": "pct", **bad})
        it = sp.promo_save({"type": "flash", "unit": "pct", "value": "60", "name": "FS"})
        self.assertEqual((it["bad"], it["unknown"]), (2, 1))


class TestListing(Base):
    GOOD = {"code": "TT01", "title": "Túi du lịch size lớn TT01", "desc": DESC, "price": "499.000", "stock": "10", "weight": "600", "group": "Màu sắc", "variants": "Đen\nHồng | 450.000 | 5"}

    def test_check(self):
        s = dict(sp.DEFAULTS)
        base = {**self.GOOD, "imgs": []}
        self.assertEqual(sp.check_draft(base, s)["errors"], [])
        for ch, word in (({"title": "ngắn"}, "10–120"), ({"desc": DESC + " Hàng CHÍNH HÃNG"}, "chính hãng"), ({"desc": DESC + " gọi 0912 345 678"}, "điện thoại"),
                         ({"desc": DESC + " xem shop.vn"}, "link"), ({"variants": "Đen\nđen"}, "trùng"), ({"weight": ""}, "cân nặng"), ({"price": "500", "variants": ""}, "giá"), ({"group": ""}, "nhóm")):
            self.assertIn(word, " ".join(sp.check_draft({**base, **ch}, s)["errors"]), ch)
        self.assertEqual(sp.check_draft({**base, "desc": DESC + " có 10 ngăn, số 10"}, s)["errors"], [])      # "số 1" không bắt nhầm "số 10"

    def test_approve_then_export(self):
        d = sp.draft_save(self.GOOD)
        with self.assertRaises(sp.ShopeeError):
            sp.export_listing()
        t = sp.set_template(template())
        self.assertEqual([c["name"] for c in t["channels"]], ["Hỏa Tốc", "Nhanh"])
        with self.assertRaises(sp.ShopeeError):
            sp.export_listing()                                    # chưa duyệt
        sp.draft_ok(d["id"], True)
        with self.assertRaises(sp.ShopeeError):
            sp.export_listing()                                    # chưa chọn vận chuyển
        sp.save_settings({"channels": ["channel_id.5001"]})
        ws = load_workbook(io.BytesIO(sp.export_listing()))["Bản đăng tải"]
        self.assertEqual([c.value for c in ws[7]], [None, "Túi du lịch size lớn TT01", DESC, "TT01", "TT01", "Màu sắc", "Đen", 499000, 10, "TT01-1", None, None, 0.6, "Tắt", "Bật"])
        self.assertEqual([ws.cell(8, c).value for c in (7, 8, 9)], ["Hồng", 450000, 5])
        self.assertIsNone(ws["B9"].value)                          # hàng cũ trong file mẫu đã bỏ
        self.assertEqual(ws["B1"].value, "ps_product_name")
        self.assertFalse(sp.draft_save({**self.GOOD, "id": d["id"], "price": "1"})["ok"])          # sửa thì phải duyệt lại
        with self.assertRaises(sp.ShopeeError):
            sp.draft_ok(d["id"], True)
        with self.assertRaises(sp.ShopeeError):
            sp.draft_save(self.GOOD)                               # trùng mã
        with self.assertRaises(sp.ShopeeError):
            sp.set_template(PRICE)

    def test_muse_images(self):
        from scout import imageedit
        png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + (500).to_bytes(4, "big") + (900).to_bytes(4, "big")
        jpg = b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc0\x00\x11\x08" + (1024).to_bytes(2, "big") + (800).to_bytes(2, "big") + b"\x00" * 10
        self.assertEqual((sp.image_size(png), sp.image_size(jpg), sp.image_size(b"x")), ((500, 900), (800, 1024), None))
        a, b = imageedit.out_dir() / "a.png", imageedit.out_dir() / "b.jpg"
        a.write_bytes(png)
        b.write_bytes(jpg)
        self.addCleanup(lambda: [f.unlink(missing_ok=True) for f in (a, b)])
        out = sp._file()
        out.write_text("{}")
        d = sp.draft_save({**self.GOOD, "code": "../TT/01", "imgs": [str(a), str(b), str(out)]})
        self.assertEqual(len(d["imgs"]), 2)                        # file ngoài thư mục ảnh của app bị bỏ
        self.assertIn("500×900", " ".join(d["warns"]))
        sp.draft_ok(d["id"], True)
        self.assertEqual(zipfile.ZipFile(io.BytesIO(sp.export_images())).namelist(), ["_TT_01/01-bia.png", "_TT_01/02.jpg"])

    def test_ai(self):
        seen = []
        r = sp.ai_draft({"name": "Túi", "info": "vải dù"}, {}, lambda b: (seen.append(b), json.dumps({"title": "T", "desc": "D", "missing": ["kích thước"]}))[1])
        self.assertEqual(r["missing"], ["kích thước"])
        self.assertIn("vải dù", seen[0]["messages"][0]["content"])
        ok = lambda b: '{"reply": "Dạ shop kiểm tra ngay", "escalate": false}'
        self.assertTrue(sp.reply({"message": "Túi bị rách, trả hàng"}, {}, ok)["escalate"])
        self.assertFalse(sp.reply({"message": "Còn màu đen không shop"}, {}, ok)["escalate"])


class TestReturns(Base):
    def test_flow(self):
        now = now_vn()
        raw = xlsx([["Mã đơn hàng", "Mã vận đơn", "Tên sản phẩm", "Trạng thái", "Số tiền hoàn", "Số tiền bồi thường cho Người bán", "Hạn xử lý", "Ngày đặt hàng"],
                    ["261200AAA1", "SPX1", "Túi A", "Kiểm tra hàng hoàn", 200000, None, "Hết hạn sau 5 giờ", None],
                    ["261200AAA2", "SPX2", "Túi B", "Kiểm tra hàng hoàn", 300000, None, "Hết hạn sau 5 ngày", None],
                    ["261200AAA3", "SPX3", "Túi C", "Đang trả hàng cho Người bán", 100000, None, None, fmt_vn(now - timedelta(days=9))],
                    ["261200AAA4", "SPX4", "Túi D", "Chờ bạn phản hồi quyết định hoàn tiền của Shopee", 100000, None, "trước 13-11-2030", None],
                    ["261200AAA5", "SPX5", "Túi E", "Thất lạc", 400000, 150000, None, None],
                    ["261200AAA6", "SPX6", "Túi F", "Kiện hàng bị thất lạc", 400000, 400000, None, None],
                    ["Tổng", None, None, None, 1, None, None, None]])
        self.assertEqual(self.imp("returns", raw, now=now)["ok"], 6)
        g = lambda: {r["order"][-1]: r["g"] for r in sp.return_rows(sp._load(), now)}
        self.assertEqual(g(), {"1": "gap", "2": "kiem", "3": "lac", "4": "quyet", "5": "den", "6": "xong"})
        with self.assertRaises(sp.ShopeeError):
            sp.kho_save({"order": "SPX1", "result": "Thiếu"})
        self.assertEqual(sp.kho_save({"order": "spx1", "result": "Thiếu", "note": "mất dây đeo"}), "261200AAA1")
        sp.kho_save({"order": "SPX2", "result": "Đủ"})
        sp.kho_save({"order": "999999LA", "result": "Đủ"})
        self.assertEqual({k: v for k, v in g().items() if k in "12A"}, {"1": "den", "2": "du", "A": "la"})
        row = next(r for r in sp.return_rows(sp._load(), now) if r["order"].endswith("A1"))
        for w in ("thiếu hàng – mất dây đeo", "200.000đ", "SPX1"):
            self.assertIn(w, row["claim"])
        self.assertIn("còn thiếu 250.000đ", next(r for r in sp.return_rows(sp._load(), now) if r["order"].endswith("5"))["claim"])
        sp.return_set({"order": "261200AAA1", "act": "comp", "value": "200.000"})
        self.assertEqual(g()["1"], "xong")
        self.imp("returns", raw, now=now)                          # nhập lại: kết quả kho và tiền đền gõ tay còn nguyên
        self.assertEqual((g()["1"], g()["2"]), ("xong", "du"))

    def test_deadline(self):
        now = now_vn()
        self.assertEqual(sp.parse_deadline("Hết hạn sau 1 ngày 2 giờ", now), fmt_vn(now + timedelta(hours=26)))
        self.assertEqual(sp.parse_deadline("trước 13-11-2026", now), "2026-11-13 23:59")
        self.assertEqual(sp.parse_deadline("2026-11-13 08:30", now), "2026-11-13 08:30")
        self.assertEqual(sp.parse_deadline("không rõ", now), "")
        self.assertEqual(sp.parse_deadline("45-13-2026", now), "")


class TestAds(Base):
    CSV = ("Báo cáo Quảng cáo Shopee\nTên shop,abc\n\nThứ tự,Tên Dịch vụ Hiển thị,Trạng thái,Ngân sách,Lượt chuyển đổi,Doanh số,Chi phí,ROAS\n"
           "1,Thắng,Đang diễn ra,100000,20,5000000,600000,8.3\n2,Hoà,Đang diễn ra,100000,8,2000000,600000,3.3\n3,Thua,Đang diễn ra,100000,1,250000,600000,0.4\n"
           "4,Mới,Đang diễn ra,100000,0,0,20000,0\n5,Tắt,Tạm dừng,100000,0,0,900000,0\n6,Chậm,Đang diễn ra,900000,20,5000000,600000,8.3\n")

    def test_report(self):
        self.imp("ads", self.CSV.encode("utf-8-sig"), "a.csv")
        self.assertEqual({r["st"] for r in sp.public("ads")["ads"]["rows"]}, {"Chưa chấm", "Đang tắt"})
        sp.save_settings({"gross": "40", "aov": "250000", "days": "7", "cap": "1.400.000"})
        a = sp.public("ads")["ads"]
        r = {x["name"]: x for x in a["rows"]}
        self.assertEqual((a["even"], a["target"], a["waste"]), (2.5, 3.75, 600000))
        self.assertEqual({k: v["st"] for k, v in r.items()}, {"Thắng": "THẮNG", "Hoà": "TIỀM NĂNG", "Thua": "THUA", "Mới": "Chưa đủ số", "Tắt": "Đang tắt", "Chậm": "THẮNG"})
        self.assertEqual((r["Thắng"]["to"], r["Chậm"]["to"]), (150000, None))
        sp.save_settings({"cap": "1300000"})
        self.assertIsNone({x["name"]: x for x in sp.public("ads")["ads"]["rows"]}["Thắng"]["to"])


class TestApi(Base):
    def test_http(self):
        self.assertEqual(auth.perm_for("/api/shopee/cost"), "shopee")
        self.assertEqual(auth.perm_for("/api/shopee?part=price"), "shopee")
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def call(path, body=None):
            req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}{path}", data=None if body is None else json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", "X-Scout": "1"})
            try:
                with urllib.request.urlopen(req, timeout=15) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                return e.code, e.read()
        c, b = call("/api/shopee/parse", {"kind": "price", "name": "g.xlsx", "data": "data:x;base64," + base64.b64encode(PRICE).decode()})
        m = json.loads(b)
        self.assertEqual((c, m["rows"]), (200, 4))
        self.assertEqual(call("/api/shopee/import", {"token": m["token"], "map": {f["key"]: f["col"] for f in m["fields"]}})[0], 200)
        self.assertEqual(call("/api/shopee/import", {"token": m["token"], "map": {}})[0], 400)
        x = call("/api/shopee/export?kind=price")[1]
        self.assertNotEqual(load_workbook(io.BytesIO(x)).active["B4"].data_type, "f")        # tên "=…" không thành công thức
        for path, body in (("/api/shopee/export?kind=ads", None), ("/api/shopee/khongco", {}), ("/api/shopee/parse", {"kind": "price", "data": "@@"}), ("/api/shopee/settings", {"fee": "120"})):
            self.assertEqual(call(path, body)[0], 400, path)
        for part in ("price", "list", "promo", "returns", "ads", "video", "chat"):
            self.assertEqual(call("/api/shopee?part=" + part)[0], 200)
        self.assertEqual(call("/api/shopee/video", {"date": "2026-12-25", "title": "V", "views": "1.200"})[0], 200)
        self.assertEqual(json.loads(call("/api/shopee?part=video")[1])["videos"][0]["views"], 1200)


if __name__ == "__main__":
    unittest.main()
