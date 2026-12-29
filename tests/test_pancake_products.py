"""Kho mẫu túi + nhận diện ảnh khách gửi: mẫu của đúng Page, không báo giá khi chưa chắc, file Excel nạp đúng mã."""
import base64
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from PIL import Image
except ImportError:
    Image = None
from scout import claude, pancake as pk, pancake_chat as pc, pancake_products as pp  # noqa: E402
import test_pancake_trial as tt  # noqa: E402
from test_pancake import conv, wait  # noqa: E402
from test_pancake_chat import CUS, ago  # noqa: E402


def pic(color, fmt="PNG", size=(900, 600)):
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, fmt)
    return b.getvalue()


def b64(raw):
    return "data:x;base64," + base64.b64encode(raw).decode()


QUICK = [{"shortcut": "baogiakhach", "message": "Dạ túi TDC05 giá 259k ạ", "photos": [{"id": "a", "url": "https://cdn.x/a.jpg", "preview_url": "https://cdn.x/a_s.jpg"}]},
         {"shortcut": "giatdc07", "message": "Dạ 299k ạ", "photos": ["https://cdn.x/b.jpg", "https://cdn.x/hong.jpg"]},
         {"shortcut": "chaokhach", "message": "Chào mình", "photos": [{"url": "https://cdn.x/c.jpg"}]},
         {"shortcut": "feedback", "message": "Khách khen ạ", "photos": [{"url": "https://cdn.x/d.jpg"}]}]


@unittest.skipIf(Image is None, "cần Pillow")
class TestProducts(tt.TestTrial):
    def setUp(self):
        super().setUp()
        pp.reset()
        self.addCleanup(pp.reset)
        self.api.settings = {"P1": {"quick_replies": QUICK}, "P2": {"quick_replies": QUICK[:1]}}
        pc.META.clear()
        self.got = []

        def get(url):
            self.got.append(url)
            if "hong" in url:
                raise OSError("404")
            return pic({"a": "red", "b": "blue"}.get(url[14:15], "green"))
        p = mock.patch.object(pp, "_get", get)
        p.start()
        self.addCleanup(p.stop)
        self.see = {"kind": "product", "match": "TDC07", "sure": True, "options": [], "see": "túi xanh nắp gập"}
        real = claude._post

        def post(body, timeout=0):
            if isinstance(body["messages"][0]["content"], list) and any(b.get("type") == "image" for b in body["messages"][0]["content"]):
                self.asked.append(body)
                return {"content": [{"type": "text", "text": json.dumps(self.see, ensure_ascii=False)}], "stop_reason": "end_turn", "usage": {"input_tokens": 10000, "output_tokens": 100}}
            return real(body)
        p = mock.patch.object(claude, "_post", post)
        p.start()
        self.addCleanup(p.stop)

    def photo(self):
        self.api.msgs = [{"id": "9", "from": CUS, "message": "", "attachments": [{"type": "photo", "url": "https://cdn.x/khach.jpg"}], "inserted_at": ago(60 * tt.S)}]

    def test_reads_colours_printed_on_photos(self):
        """Lỗi thật 29/12/2026: ảnh có chữ "Màu Đen" mà AI bảo không biết có màu đen."""
        self.see = {"colors": ["Màu Đen", "Trắng Kem", "đen", "Xanh Rêu", "239k"], "size": "Cao 14cm"}
        self.api.settings["P1"]["quick_replies"] = [{"shortcut": "TDC08", "message": "Túi con sò 239k", "photos": [{"id": "a", "url": "https://cdn.x/a.jpg"}, {"id": "b", "url": "https://cdn.x/b.jpg"}]},
                                                    {"shortcut": "TDC09", "message": "Túi 259k", "photos": [{"id": "h", "url": "https://cdn.x/hong.jpg"}]}, *QUICK[2:]]
        pc.META.clear()
        tt.pt.STOP.clear()
        self.warm(["P1"])
        self.assertTrue(tt.wait(lambda: pp.public()["ink"]))
        self.assertTrue(tt.wait(lambda: tt.pt.data()["usd"] > 0))
        self.assertEqual(pp.public()["ink"], {"TDC08": ["đen", "Trắng Kem", "Xanh Rêu"]})                             # không lấy giá trên ảnh, ảnh hỏng thì để lần sau
        n = len(self.asked)
        pp.reset()                                                                                                 # mở lại app: đọc từ file, không tốn tiền lần nữa
        quick = pc.meta("P1", pc._page("P1")["auth"])["quick"]
        self.assertEqual((pp.read_ink(quick), len(self.asked)), (0.0, n))
        self.assertIn("Túi con sò 239k\nMàu đang bán (chữ ghi trên ảnh): đen, Trắng Kem, Xanh Rêu; Kích thước ghi trên ảnh: Cao 14cm", pc.knowledge(quick))

    def test_labels(self):
        lb = lambda s, t="": pp.label({"shortcut": s, "text": t})  # noqa: E731
        self.assertEqual([lb("TDC05"), lb("giatdc20"), lb("=tdh-02"), lb("tdc05den"), lb("baogiakhach", "Túi TDC05 259k"), lb("baogiakhach", "Túi 259k"),
                          lb("feedback", "đẹp"), lb("mau", "TDC05 và TDC07"), lb("ck", "TDC05 chuyển khoản số tài khoản")],
                         ["TDC05", "TDC20", "TDH02", "TDC05", "TDC05", "[baogiakhach]", "", "", ""])

    def test_scan_quick_replies(self):
        pp.scan()
        self.assertTrue(wait(lambda: not pp.STATE["running"]))
        s = pp.public()["scan"]
        self.assertEqual({k: (v["pages"], len(v["imgs"])) for k, v in s["codes"].items()}, {"TDC05": (2, 1), "TDC07": (1, 1)})
        self.assertEqual((s["photos"], s["lost"], s["skipped"], s["bad_pages"]), (6, 1, ["feedback"], []))
        self.assertIn("https://cdn.x/a.jpg", self.got)                                            # lấy ảnh gốc, không lấy ảnh thu nhỏ
        self.assertIsNone(pp.image("../../x.jpg"))
        self.assertTrue(pp.image(s["codes"]["TDC05"]["imgs"][0]).startswith(b"\xff\xd8"))

    def test_customer_photo_is_named_before_answering(self):
        self.photo()
        self.out = {"action": "reply", "why": "khách hỏi mẫu", "reply": "Dạ mẫu này 299k ạ"}
        r = self.tick()
        look, ask = self.asked
        kinds = [b.get("text", "ẢNH")[:14] for b in look["messages"][0]["content"]]
        self.assertEqual(kinds[:6], ["MẪU TDC05:", "ẢNH", "MẪU TDC07:", "ẢNH", "ẢNH KHÁCH GỬI:", "ẢNH"])
        self.assertIn("cache_control", look["messages"][0]["content"][3])
        self.assertIn("Khách: [Ảnh khách gửi: mẫu TDC07 (túi xanh nắp gập)]", ask["messages"][0]["content"])
        self.assertEqual((r["rows"][0]["act"], r["rows"][0]["text"]), ("reply", "Dạ mẫu này 299k ạ"))
        self.assertAlmostEqual(tt.pt.data()["usd"], (10000 * .1 + 100 * .5 + 10000 * .1 + 5000 * .01 + 600 * .5) / 1e6)
        self.assertEqual(self.api.posts, [])
        pc.draft("P1", "c1")
        self.assertEqual(len(self.asked), 3)                                                      # ảnh đã xem rồi thì không xem lại

    def test_unknown_or_unsure_never_names_one_model(self):
        r = {"kind": "product", "match": "TDC99", "sure": True, "options": ["TDC05", "TDC99"], "see": ""}
        self.see = r
        box = pp.refs("P1", pc.meta("P1", pc._page("P1")["auth"])["quick"])
        got = pp.identify(box, [pp.shrink(pic("red"))])
        self.assertEqual((got["match"], got["sure"], got["options"]), ("", False, ["TDC05"]))
        self.assertIn("chưa chắc", pp._say(got))
        self.see = {**r, "options": []}
        self.assertIn("không khớp", pp._say(pp.identify(box, [b"x"])))
        self.see = {**r, "kind": "other"}
        self.assertIn("không phải ảnh sản phẩm", pp._say(pp.identify(box, [b"x"])))

    def test_unsure_photo_gets_a_second_look(self):
        """Lỗi thật 29/12/2026: ảnh TDC01 mà AI phân vân TDC04 với TDC01 rồi không báo giá."""
        self.photo()
        base, n = claude._post, []

        def post(body, timeout=0):
            if isinstance(body["messages"][0]["content"], list):
                n.append(body)
                self.see = [{"kind": "product", "match": "TDC05", "sure": False, "options": ["TDC05", "TDC07"], "see": "túi"}, self.final][min(len(n), 2) - 1]
            return base(body)
        with mock.patch.object(claude, "_post", post):
            self.final = {"diff": "quai mảnh", "match": "TDC07", "sure": True, "options": ["TDC07"], "see": "túi xanh"}
            quick = pc.meta("P1", pc._page("P1")["auth"])["quick"]
            r = pp.look("P1", quick, pp.refs("P1", quick), [pic("blue")])
            self.assertEqual((r["match"], r["sure"], len(n), pp._say(r)), ("TDC07", True, 2, "[Ảnh khách gửi: mẫu TDC07 (túi xanh)]"))
            self.assertIn("Soi lại", n[1]["messages"][0]["content"][-1]["text"])
            self.assertAlmostEqual(r["usd"], 2 * (10000 * .1 + 100 * .5) / 1e6)
            # vẫn chưa chắc → gửi ảnh cả 2 mẫu cho khách chọn, không im lặng
            n.clear()
            self.final = {"match": "", "sure": False, "options": ["TDC07", "TDC05"], "see": "túi"}
            self.out = {"action": "reply", "why": "ảnh giống 2 mẫu", "reply": "Dạ giống TDC05 259k hoặc TDC07 299k ạ, mình ưng mẫu nào ạ?", "photos": "TDC05, TDC07"}
            x = self.tick()["rows"][0]
        self.assertEqual((x["act"], x["pics"], x["warn"]), ("reply", 3, ""))
        self.assertIn("giống mẫu TDC07 hoặc TDC05", x["chat"][0])

    def test_quick_reply_with_customer_name(self):
        self.api.settings["P1"]["quick_replies"] = [{"shortcut": "baogiakhach", "message": "Túi 259k. Anh/Chị #{FULL_NAME} ưng mẫu nào ạ"}, {"shortcut": "la", "message": "Dạ #{STAFF} 259k"}]
        pc.META.clear()
        self.out = {"action": "reply", "reply": "Dạ 259k ạ", "quick": "baogiakhach"}
        x = self.tick()["rows"][0]
        self.assertTrue(x["whole"])
        self.assertNotIn("#", x["text"])

    def test_excel_round_trip(self):
        from openpyxl import load_workbook
        from openpyxl.drawing.image import Image as XImg
        pp.scan()
        self.assertTrue(wait(lambda: not pp.STATE["running"]))
        wb = load_workbook(io.BytesIO(pp.template()))
        ws = wb["San pham"]
        self.assertEqual([ws.cell(r, 1).value for r in (2, 3)], ["TDC05", "TDC07"])                # mã app đã biết điền sẵn
        ws["A4"], ws["C4"], ws["D4"], ws["I4"] = "tdc 20", 259, "đen, kem", "page p1"
        ws["A5"], ws["C5"], ws["I5"] = "TDC21", 1250000, "Page Lạ"
        for cell, c in (("J4", "red"), ("K4", "blue")):
            ws.add_image(XImg(io.BytesIO(pic(c))), cell)
        b = io.BytesIO()
        wb.save(b)
        r = pp.api("excel", {"data": b64(b.getvalue())})
        self.assertEqual([(i["code"], i["price"], i["pages"], len(i["imgs"])) for i in r["items"]], [("TDC20", "259k", ["Page P1"], 2)])
        self.assertEqual(len(r["msg"]), 3, r["msg"])                                              # dòng mã điền sẵn không bị báo lỗi
        self.assertTrue(any("Page Lạ" in m for m in r["msg"]))
        self.assertIn("[SẢN PHẨM TDC20]\nGiá bán: 259k\nMàu: đen, kem", pp.text("P1"))
        self.assertEqual(pp.text("P2"), "")
        q = lambda p: pc.meta(p, pc._page(p)["auth"])["quick"]  # noqa: E731
        self.assertIn("TDC20", pp.refs("P1", q("P1")))
        self.assertNotIn("TDC20", pp.refs("P2", q("P2")))
        again = load_workbook(io.BytesIO(pp.template()))                                          # nạp lại không kèm ảnh → giữ ảnh cũ
        b = io.BytesIO()
        again.save(b)
        r = pp.import_excel(b.getvalue())
        self.assertEqual([(i["code"], i["price"], len(i["imgs"])) for i in r["items"]], [("TDC20", "259k", 2)])
        self.assertEqual(pp.delete("TDC20")["items"], [])
        with self.assertRaises(pk.PancakeError):
            pp.import_excel(b"khong phai excel")

    def test_images_named_by_code(self):
        r = pp.api("image", {"name": "tdc05 (2).png", "data": b64(pic("red"))})
        r = pp.api("image", {"name": "TDC05-den.jpg", "data": b64(pic("blue", "JPEG"))})
        self.assertEqual([(i["code"], len(i["imgs"])) for i in r["items"]], [("TDC05", 2)])
        for name, raw in (("anh dep.jpg", pic("red")), ("TDC06.jpg", b"hong")):
            with self.assertRaises(pk.PancakeError):
                pp.api("image", {"name": name, "data": b64(raw)})
        self.assertEqual(len(pp.public()["items"]), 1)

    def test_try_one_image(self):
        r = pp.api("try", {"pid": "P1", "data": b64(pic("blue"))})
        self.assertEqual((r["say"], [i["code"] for i in r["imgs"]], r["n"]), ("Ảnh khách gửi: mẫu TDC07 (túi xanh nắp gập)", ["TDC07"], 2))


for _n in [n for n in dir(tt.TestTrial) if n.startswith("test_") and n not in TestProducts.__dict__]:
    setattr(TestProducts, _n, None)                               # chỉ mượn phần chuẩn bị, không chạy lại bài kiểm tra của lớp cha

if __name__ == "__main__":
    unittest.main()
