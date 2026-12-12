"""Tìm 1688 bằng ảnh (trang giả lập, Chrome thật của Playwright) + chỉnh ảnh ChatGPT (OpenAI giả lập)."""
import base64
import http.server
import os as _os
_os.environ.setdefault("SCOUT_1688_TEST_HOST", "127.0.0.1")
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout import imageedit as ie  # noqa: E402
from scout import sourcing1688 as s8  # noqa: E402
from scout.facebook import browser as fbb  # noqa: E402

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")

HOME = """<html><body><div class="search"><input id="kw"><span class="img-search" title="图片搜索">📷</span>
<input type="file" id="f" accept=".jpg,.jpeg,.png,.bmp,.webp" aria-label="以图搜款" style="display:none">
<button class="searchBtn--x">搜索</button></div>
<div class="imageSearchPopover--x" id="pop" style="display:none"><div class="previewList--x"><img id="pv"></div>
<button class="action--x actionPrimary--x" id="go">搜索</button></div>
<script>
// giống trang chủ 1688 bản 2025: đưa ảnh vào chỉ hiện ảnh xem trước, phải bấm 搜索 mới mở trang kết quả (tab mới)
document.getElementById('f').onchange=()=>{const r=new FileReader();r.onload=()=>{document.getElementById('pv').src=r.result;
 document.getElementById('pop').style.display='block'};r.readAsDataURL(document.getElementById('f').files[0])};
document.getElementById('go').onclick=()=>{fetch('/up',{method:'POST',body:document.getElementById('f').files[0]})
 .then(()=>window.open('/kapp/1688-search/pc-image-search/?tab=imageSearch&imageId=9'))};
</script></body></html>"""
RESULTS = """<html><body>""" + "".join(
    f"""<div class="card"><a href="https://detail.1688.com/offer/6900000000{i}.html" title="女包斜挎包 款{i}"><img src="//cbu01.alicdn.com/img/ibank/O1CN0{i}.jpg_220x220.jpg"></a>
    <div>女包斜挎包 新款 款{i}</div><div class="price">¥{20 + i}.50</div><div>义乌市某某箱包厂</div><div>成交 1{i}00 件</div></div>"""
    for i in range(10)) + "</body></html>"
RESULTS_2025 = """<html><body>""" + "".join(
    f"""<div data-renderkey="1_{i}_normal_b2b-2216x_7900000000{i}" class="searchOfferWrapper--x">
    <a href="https://air.1688.com/app/im/index.html?uid=x&offerId=7900000000{i}">聊</a>
    <img src="https://img.alicdn.com/imgextra/i4/O1CN01tag!!6000-2-tps-60-36.png">
    <img src="https://cbu01.alicdn.com/img/ibank/O1CN0{i}x.jpg_460x460q100.jpg_.webp">
    <div class="offerTitleRow--x"><span class="titleText--x">女包斜挎包 2026 款{i}</span></div>
    <div>¥</div><div>5{i}</div><div>.2</div><div>6.7万+件</div><div>2件起批</div><div>广州某某皮具商行</div></div>"""
    for i in range(10)) + "</body></html>"
DETAIL = """<html><head><title>斜挎包女 - 阿里巴巴</title></head><body><h1>斜挎包女 2026新款 尼龙防水</h1>
<div class="price">¥25.00 - ¥32.00</div><div class="company-name">义乌市某某箱包厂</div>
<table><tr><td>材质: 尼龙</td></tr><tr><td>颜色: 黑色,米白</td></tr></table>
<img src="https://cbu01.alicdn.com/img/ibank/O1CN01main.jpg_b.jpg" width="400" height="400">
<div id="detailContentContainer">防水尼龙面料，大容量。<img src="https://cbu01.alicdn.com/img/ibank/O1CN01desc1.jpg"><img src="https://cbu01.alicdn.com/img/ibank/O1CN01desc2.png_.webp"></div>
<script>var d={"detailUrl":"PORT/desc.html"}</script></body></html>"""
DESC = '<p>详情</p><img src="https://cbu01.alicdn.com/img/ibank/O1CN01desc3.jpg">'


class Fake1688(http.server.BaseHTTPRequestHandler):
    uploads = 0

    def log_message(self, *a):
        pass

    def _send(self, body, ctype="text/html; charset=utf-8"):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        port = f"http://127.0.0.1:{self.server.server_port}"
        if self.path.startswith("/youyuan"):
            return self._send(RESULTS)
        if self.path.startswith("/kapp/"):
            return self._send(RESULTS_2025)
        if self.path.startswith("/offer/"):
            return self._send(DETAIL.replace("PORT", port))
        if self.path.startswith("/desc"):
            return self._send(DESC)
        if self.path.startswith("/img/"):
            return self._send(PNG, "image/png")
        return self._send(HOME)

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        Fake1688.uploads += 1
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


class TestHelpers(unittest.TestCase):
    def test_clean_and_ids(self):
        self.assertEqual(s8.clean_img("//cbu01.alicdn.com/img/ibank/O1CN01.jpg_220x220.jpg"), "https://cbu01.alicdn.com/img/ibank/O1CN01.jpg")
        self.assertEqual(s8.clean_img("https://cbu01.alicdn.com/img/ibank/a.png_.webp"), "https://cbu01.alicdn.com/img/ibank/a.png")
        self.assertEqual(s8.offer_id("https://detail.1688.com/offer/712345678901.html?spm=x"), "712345678901")
        raw, ext = s8.decode_image("data:image/png;base64," + base64.b64encode(PNG).decode())
        self.assertEqual((raw, ext), (PNG, "png"))
        with self.assertRaises(ValueError):
            s8.decode_image("xx")
        with self.assertRaises(ValueError):
            s8.Source1688.fetch("https://evil.example.com/a.jpg")     # chỉ tải ảnh từ 1688/alicdn


class TestLogin(unittest.TestCase):
    def test_logged_in_cookie(self):
        class Ctx:
            def __init__(self, ck):
                self.ck = ck

            def cookies(self, urls):
                return [{"name": k, "value": v} for k, v in self.ck.items()]
        self.assertIs(s8.Source1688._logged_in(Ctx({"__cn_logon__": "false"})), False)
        self.assertIs(s8.Source1688._logged_in(Ctx({"__cn_logon__": "true"})), True)
        self.assertIsNone(s8.Source1688._logged_in(Ctx({})))


class TestImageEdit(unittest.TestCase):
    def test_keep_product_retry_and_separate(self):
        prompts, scores = [], iter([60, 85, 95])

        def fake_edit(imgs, prompt, size, quality, n):
            prompts.append(prompt)
            return [b"V%d" % len(prompts)], "fake-model"
        home = self.tmp / "h2"
        (home / "Pictures").mkdir(parents=True)
        old = os.environ.get("HOME"), os.environ.get("USERPROFILE")
        os.environ["HOME"] = os.environ["USERPROFILE"] = str(home)
        try:
            st = ie.Studio(edit_fn=fake_edit, compare_fn=lambda o, n: {"score": next(scores), "differences": ["màu quai đậm hơn"], "model": "f"})
            st.start([("a", PNG)], "nền trắng")
            for _ in range(300):
                if st.public()[0]["status"] != "Đang chỉnh":
                    break
                threading.Event().wait(0.05)
            j = st.public()[0]
            self.assertEqual(j["status"], "Xong")
            self.assertIn("100% identical", prompts[0])                   # luôn yêu cầu giữ nguyên sản phẩm
            self.assertIn("màu quai đậm hơn", prompts[1])                  # chỉnh lại kèm điểm sai
            self.assertEqual((j["checks"][0]["score"], j["checks"][0]["retries"], j["checks"][0]["ok"]), (95, 2, True))
            self.assertEqual(Path(j["outputs"][0]).read_bytes(), b"V3")     # giữ bản giống nhất
            r = ie.Studio(edit_fn=fake_edit, compare_fn=lambda o, n: {"score": None, "differences": [], "model": ""}).start(
                [("a", PNG), ("b", PNG), ("c", PNG)], "đổi nền", separate=True)
            self.assertEqual(len(r["jobs"]), 3)                             # mỗi ảnh 1 việc riêng
        finally:
            for k, v in zip(("HOME", "USERPROFILE"), old):
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_gemini_edit_and_compare_parse(self):
        def post(url, body, headers):
            self.assertIn("gemini-3-pro-image", url)
            self.assertEqual(body["generationConfig"]["imageConfig"]["aspectRatio"], "1:1")
            return 200, {"candidates": [{"content": {"parts": [{"text": "ok"}, {"inlineData": {"mimeType": "image/png",
                                                                                              "data": base64.b64encode(b"G").decode()}}]}}]}
        out, model = ie.edit_gemini([("a", PNG)], "nền trắng", "1024x1024", 2, post=post, key="g")
        self.assertEqual((out, model), ([b"G", b"G"], "gemini-3-pro-image"))
        with self.assertRaises(RuntimeError) as c:
            ie.edit_gemini([("a", PNG)], "x", post=lambda *a: (429, {"error": {"message": "Quota exceeded, limit: 0 free tier"}}), key="g")
        self.assertIn("Billing", str(c.exception))
        self.assertEqual(ie._parse_cmp('```json {"score": 88, "differences": ["khoá kéo khác"]}```', "m")["score"], 88)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["PRODUCT_SCOUT_DATA"] = str(self.tmp)

    def tearDown(self):
        os.environ.pop("PRODUCT_SCOUT_DATA", None)

    def test_muse_edit_and_compare(self):
        calls = []

        def post(url, body, headers):
            calls.append((url, body, headers))
            self.assertEqual(url, "https://api.meta.ai/v1/images/edits")
            self.assertEqual(headers["Authorization"], "Bearer LLM|k")
            self.assertTrue(headers["Content-Type"].startswith("multipart/form-data; boundary="))
            self.assertIn(b'name="model"\r\n\r\nmuse-image-1.0', body)
            self.assertIn('name="prompt"\r\n\r\nnền trắng'.encode(), body)
            self.assertIn(b'name="size"\r\n\r\n1024x1024', body)
            self.assertIn(b"\x89PNG", body)
            return 200, {"data": [{"b64_json": base64.b64encode(b"M").decode()}]}   # Muse trả 1 ảnh/lần → app gọi thêm
        out, model = ie.edit_muse([("a", PNG)], "nền trắng", "1024x1024", 2, post=post, key="LLM|k")
        self.assertEqual((out, model), ([b"M", b"M"], "muse-image-1.0"))
        self.assertEqual(len(calls), 2)
        self.assertIn(b'name="image"; filename="anh1.png"', calls[0][1])
        # nhiều ảnh tham khảo → image[]
        ie.edit_muse([("a", PNG), ("b", PNG)], "ghép", post=lambda u, b, h: (calls.append(b) or 200, {"data": [{"b64_json": "TQ=="}]}), key="k")
        self.assertIn(b'name="image[]"', calls[-1])
        self.assertNotIn(b'name="size"', calls[-1])                       # Tự động → không gửi khổ ảnh
        with self.assertRaises(RuntimeError) as c:
            ie.edit_muse([("a", PNG)], "x", post=lambda *a: (401, {"error": {"message": "Invalid key"}}), key="k")
        self.assertIn("Khóa AI Muse sai", str(c.exception))
        # đối chiếu bằng Muse Spark (chat/completions, ảnh dạng data URL)
        os.environ["META_API_KEY"] = "LLM|k"
        try:
            seen = []

            def cpost(url, body, headers):
                seen.append(body["model"])
                self.assertTrue(url.endswith("/chat/completions"))
                parts = body["messages"][0]["content"]
                self.assertTrue(parts[1]["image_url"]["url"].startswith("data:image/png;base64,"))
                if body["model"] == "muse-spark-1.3":
                    return 404, {"error": {"message": "model not found"}}
                return 200, {"choices": [{"message": {"content": '```json {"score": 93, "differences": []}```'}}]}
            r = ie.compare(PNG, PNG, post=cpost)
            self.assertEqual((r["score"], r["model"]), (93, "muse-spark-1.2"))
            self.assertEqual(seen, ["muse-spark-1.3", "muse-spark-1.2"])
        finally:
            os.environ.pop("META_API_KEY", None)
        self.assertEqual(ie._parse_cmp('```json {"score": 88, "differences": ["khoá kéo khác"]}```', "m")["score"], 88)

    def test_vercel_edit_and_claude_check(self):
        calls = []

        def post(url, body, headers):
            calls.append((url, body))
            self.assertEqual(url, "https://ai-gateway.vercel.sh/v1/images/edits")
            self.assertEqual(headers["Authorization"], "Bearer vck_test")
            self.assertIn(b'name="model"\r\n\r\nmeta/muse-image-1.0', body)
            return 200, {"data": [{"b64_json": base64.b64encode(b"V").decode()}]}
        os.environ["AI_GATEWAY_API_KEY"] = "vck_test"
        os.environ["META_API_KEY"] = "LLM|k"
        try:
            self.assertEqual(ie.provider(), "vercel")                        # có khóa Vercel → ưu tiên Vercel
            self.assertIn("Vercel AI Gateway", ie.provider_label())
            out, model = ie.edit([("a", PNG)], "nền trắng", "1024x1024", 1, post=post)
            self.assertEqual((out, model), ([b"V"], "meta/muse-image-1.0"))
            os.environ["VERCEL_IMG_MODEL"] = "google/gemini-3.1-flash-image"
            out, model = ie.edit([("a", PNG)], "x", post=lambda u, b, h: (calls.append(b) or 200,
                                 {"data": [{"url": "data:image/png;base64," + base64.b64encode(b"G").decode()}]}))
            self.assertEqual((out, model), ([b"G"], "google/gemini-3.1-flash-image"))
            self.assertIn(b"google/gemini-3.1-flash-image", calls[-1])
            with self.assertRaises(RuntimeError) as c:                       # gói miễn phí không có mô hình chỉnh ảnh
                ie.edit([("a", PNG)], "x", post=lambda *a: (403, {"error": {"message": "Free tier users do not have access to this model."}}))
            self.assertIn("Vercel chưa nạp tiền", str(c.exception))
            with self.assertRaises(RuntimeError) as c:
                ie.edit([("a", PNG)], "x", post=lambda *a: (402, {"error": {"message": "Insufficient credits"}}))
            self.assertIn("Hết tiền trên Vercel", str(c.exception))
            # kiểm tra ảnh bằng Claude qua Vercel; Claude không dùng được → thử mẫu sau
            seen = []

            def cpost(url, body, headers):
                seen.append((url, body["model"]))
                if body["model"] == "anthropic/claude-haiku-5.5":
                    return 403, {"error": {"message": "model not available on free tier"}}
                return 200, {"choices": [{"message": {"content": '{"score": 96, "differences": []}'}}]}
            r = ie.compare(PNG, PNG, post=cpost)
            self.assertEqual((r["score"], r["model"]), (96, "anthropic/claude-sonnet-5.5"))
            self.assertTrue(all(u.startswith("https://ai-gateway.vercel.sh/v1/chat/completions") for u, _ in seen))
        finally:
            for k in ("AI_GATEWAY_API_KEY", "META_API_KEY", "VERCEL_IMG_MODEL"):
                os.environ.pop(k, None)

    def test_only_muse(self):
        self.assertFalse(hasattr(ie, "EDIT_URL"))                          # không còn đường chỉnh ảnh bằng ChatGPT
        os.environ.pop("META_API_KEY", None)
        os.environ["GEMINI_API_KEY"] = "g"
        try:
            self.assertEqual(ie.provider(), "")                            # khóa Gemini không còn dùng để chỉnh ảnh
            with self.assertRaises(RuntimeError) as c:
                ie.edit([("a", PNG)], "nền trắng")
            self.assertIn("AI Muse", str(c.exception))
            with self.assertRaises(ValueError):  # chưa có khóa chỉnh ảnh nào
                ie.Studio().start([("a", PNG)], "nền trắng")
            os.environ["META_API_KEY"] = "LLM|k"
            self.assertEqual(ie.provider(), "muse")
        finally:
            os.environ.pop("GEMINI_API_KEY", None)
            os.environ.pop("META_API_KEY", None)

    def test_studio_retry_selected(self):
        home = self.tmp / "home2"
        (home / "Pictures").mkdir(parents=True)
        old = os.environ.get("HOME"), os.environ.get("USERPROFILE")
        os.environ["HOME"] = os.environ["USERPROFILE"] = str(home)
        fail = {"on": True}
        seen = []

        def edit_fn(imgs, p, size, q, n):
            seen.append((imgs[0][1], p.split("\n")[0], size))
            if fail["on"]:
                raise RuntimeError("Free tier users do not have access to this model")
            return [PNG] * n, "meta/muse-image-1.0"
        try:
            st = ie.Studio(edit_fn=edit_fn, compare_fn=lambda o, n: {"score": 95, "differences": []})

            def wait():
                for _ in range(300):
                    if all(j["status"] != "Đang chỉnh" for j in st.public()):
                        return
                    threading.Event().wait(0.05)
            st.start([("a", PNG), ("b", PNG)], "nền trắng", size="1024x1024", separate=True)
            wait()
            jobs = st.public()
            self.assertEqual([j["status"] for j in jobs], ["Lỗi", "Lỗi"])
            fail["on"] = False
            seen.clear()
            self.assertEqual(st.retry([j["id"] for j in jobs]), 2)        # chọn tất cả → thử lại, không cần chọn lại ảnh
            wait()
            again = st.public()
            self.assertEqual([j["id"] for j in again], [j["id"] for j in jobs])   # chạy lại tại chỗ, không nhân bản
            self.assertEqual([j["status"] for j in again], ["Xong", "Xong"])
            self.assertEqual([j.get("tries") for j in again], [1, 1])
            self.assertEqual(seen[0][0], PNG)                                    # đúng ảnh gốc đã lưu
            self.assertEqual(seen[0][1:], ("nền trắng", "1024x1024"))            # đúng yêu cầu + khổ ảnh cũ
            # việc đã xong → thử lại tạo việc mới, giữ kết quả cũ
            self.assertEqual(st.retry([again[0]["id"]]), 1)
            wait()
            self.assertEqual(len(st.public()), 3)
            # mất ảnh gốc → báo lỗi rõ, không chạy
            j = st.public()[-1]
            for sp in j["sources"]:
                Path(sp).unlink()
            st._set(next(x for x in st.jobs if x["id"] == j["id"]), status="Lỗi")
            self.assertEqual(st.retry([j["id"]]), 0)
            self.assertIn("Không còn ảnh gốc", next(x for x in st.public() if x["id"] == j["id"])["error"])
            self.assertEqual(st.delete_many([x["id"] for x in st.public()]), 3)
            self.assertEqual(st.public(), [])
        finally:
            for k, v in zip(("HOME", "USERPROFILE"), old):
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_studio_job(self):
        home = self.tmp / "home"
        (home / "Pictures").mkdir(parents=True)
        old = os.environ.get("HOME"), os.environ.get("USERPROFILE")
        os.environ["HOME"] = os.environ["USERPROFILE"] = str(home)
        try:
            st = ie.Studio(edit_fn=lambda imgs, p, size, q, n: ([PNG] * n, "muse-image-1.0"),
                           compare_fn=lambda o, n: {"score": 97, "differences": [], "model": "fake"})
            job = st.start([("a", PNG)], "xoá chữ", n=2)
            for _ in range(300):
                if st.public()[0]["status"] != "Đang chỉnh":
                    break
                threading.Event().wait(0.05)
            j = st.public()[0]
            self.assertEqual((j["status"], len(j["outputs"])), ("Xong", 2))
            self.assertEqual([c["score"] for c in j["checks"]], [97, 97])
            self.assertTrue(ie.Studio.safe_path(j["outputs"][0]))
            self.assertIsNone(ie.Studio.safe_path(str(self.tmp / "khac.png")))  # ngoài thư mục ảnh → không cho đọc
            # chọn tất cả → lưu vào thư mục khác, rồi xoá ảnh đã chọn
            dst = home / "Pictures" / "chon"
            self.assertEqual(ie.Studio.copy_to(j["outputs"] + [str(self.tmp / "khac.png")], str(dst)), 2)
            self.assertEqual(len(list(dst.iterdir())), 2)
            self.assertEqual(st.remove_outputs([j["outputs"][0]]), 1)
            self.assertFalse(Path(j["outputs"][0]).exists())
            self.assertEqual(st.public()[0]["outputs"], [j["outputs"][1]])
            self.assertEqual(st.public()[0]["checks"][0]["score"], 97)
            self.assertEqual(st.remove_outputs([j["outputs"][1]]), 1)
            self.assertEqual(st.public(), [])                              # hết ảnh → bỏ luôn việc đó
        finally:
            for k, v in zip(("HOME", "USERPROFILE"), old):
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


@unittest.skipUnless(_can_launch(), "Không có Chromium cho Playwright trên máy kiểm thử")
class TestFake1688(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake1688)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{cls.srv.server_port}"
        cls.saved = (s8.HOME, s8.DETAIL)
        s8.HOME, s8.DETAIL = base + "/", base + "/offer/{oid}.html"
        cls.tmp = Path(tempfile.mkdtemp())
        os.environ["PRODUCT_SCOUT_DATA"] = str(cls.tmp)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        s8.HOME, s8.DETAIL = cls.saved
        os.environ.pop("PRODUCT_SCOUT_DATA", None)

    def test_search_detail_download(self):
        src = s8.Source1688(worker=fbb.BrowserWorker(channel="auto", headless_default=True))
        res = src.search_image(PNG, "png")
        self.assertEqual(Fake1688.uploads, 1)
        self.assertEqual(len(res), 10)
        r = res[0]
        self.assertEqual(r["offer_id"], "79000000000")
        self.assertEqual(r["price"], "50.2")                     # "¥ / 50 / .2" tách dòng
        self.assertEqual(r["image"], "https://cbu01.alicdn.com/img/ibank/O1CN00x.jpg")
        self.assertIn("女包斜挎包", r["title"])
        self.assertIn("商行", r["shop"])
        self.assertEqual(r["sold"], "6.7万+件")
        self.assertEqual(r["moq"], "2件起批")
        d = src.detail(r["url"])
        self.assertIn("尼龙防水", d["title"])
        self.assertIn("https://cbu01.alicdn.com/img/ibank/O1CN01main.jpg", d["main_images"])
        self.assertEqual(sorted(u.rsplit("/", 1)[-1] for u in d["desc_images"]), ["O1CN01desc1.jpg", "O1CN01desc2.png", "O1CN01desc3.jpg"])
        self.assertTrue(any("材质" in a for a in d["attrs"]))
        self.assertIn("大容量", d["desc"])
        port = self.srv.server_port
        out = src.download(d["offer_id"], [f"http://127.0.0.1:{port}/img/1.png", "https://evil.example.com/x.jpg"], d,
                           folder=str(self.tmp / "dl"))
        self.assertEqual(out["saved"], 1)
        self.assertEqual(len(out["errors"]), 1)
        self.assertIn("斜挎包女", (self.tmp / "dl" / "mo_ta.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
