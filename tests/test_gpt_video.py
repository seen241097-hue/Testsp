"""ChatGPT xem video viết kịch bản mô tả: khung hình (Chrome) + chép lời + mô tả gốc → JSON."""
import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout.agents.openai_client import OpenAIChat  # noqa: E402
from scout.facebook import browser as fbb  # noqa: E402
from scout.facebook import gpt_video  # noqa: E402
from scout.facebook.poster import Poster  # noqa: E402
from scout.facebook.store import Store  # noqa: E402

from tests.test_facebook import make_video  # noqa: E402


class TestChatGPTVideo(unittest.TestCase):
    def test_write_script_from_frames_transcript_and_original(self):
        tmp = Path(tempfile.mkdtemp())
        v = make_video(tmp, "Túi kẹp nách 7106594312292453675.mp4", b"\x00" * 5000)
        v.with_suffix(".txt").write_text("这款腋下包真好看 #包包", encoding="utf-8")
        sent = {}

        def chat_transport(url, headers, body):
            sent["body"] = body
            return 200, {"choices": [{"message": {"role": "assistant", "content": json.dumps({
                "product_name": "Túi kẹp nách", "title": "Túi kẹp nách da PU",
                "scenes": ["Cảnh 1 (0–3s): cận túi", "Cảnh 2: mở ngăn"],
                "caption": "Đi chơi mà túi to quá? 😩\n👜 Da PU mềm\n📩 Nhắn shop nhé", "hashtags": ["#tuikepnach"]})}}]}

        def tpost(url, body, headers, timeout=600):
            sent["transcribe"] = (url, headers["Content-Type"], b'name="model"' in body, b"Content-Type: video/mp4" in body)
            return 200, {"text": "Túi này có ba ngăn, da mềm"}
        frames = {"duration": 15.2, "frames": [{"t": 1.0, "img": "data:image/jpeg;base64,AAA"},
                                               {"t": 8.0, "img": "data:image/jpeg;base64,BBB"}]}
        w = gpt_video.ChatGPTVideo(OpenAIChat("sk-x", "gpt-5.4-mini", transport=chat_transport),
                                   frames_fn=lambda p, n: frames, transcribe_post=tpost)
        out = w.write(v, {"name": "Túi Xinh", "style": "trẻ trung"}, "giá 159k")
        self.assertEqual(out["caption"].splitlines()[0], "Đi chơi mà túi to quá? 😩")
        self.assertEqual(out["script"], "Cảnh 1 (0–3s): cận túi\nCảnh 2: mở ngăn")
        self.assertEqual(out["writer"], "ChatGPT")
        body = sent["body"]
        self.assertEqual(body["response_format"], {"type": "json_object"})
        parts = body["messages"][0]["content"]
        text = parts[0]["text"]
        self.assertIn("Túi này có ba ngăn", text)                      # lời thoại
        self.assertIn("这款腋下包", text)                                # mô tả gốc
        self.assertIn("giá 159k", text)
        self.assertIn("KHÔNG bịa giá", text)
        self.assertIn("AIDA", text)
        self.assertNotIn('"variants"', text)                           # mặc định không xin thêm phiên bản
        imgs = [p for p in parts if p["type"] == "image_url"]
        self.assertEqual([i["image_url"]["url"] for i in imgs], ["data:image/jpeg;base64,AAA", "data:image/jpeg;base64,BBB"])
        self.assertTrue(sent["transcribe"][0].endswith("/audio/transcriptions") and all(sent["transcribe"][2:]))

    def test_variants_requested_and_returned(self):
        tmp = Path(tempfile.mkdtemp())
        v = make_video(tmp, "a.mp4", b"\x00" * 5000)
        seen = {}

        def t(url, headers, body):
            seen["text"] = body["messages"][0]["content"][0]["text"]
            return 200, {"choices": [{"message": {"content": json.dumps({"title": "T", "caption": "Chính",
                         "variants": ["Bản 2", "Bản 3", "", 5, "Bản 4"], "hashtags": []})}}]}
        w = gpt_video.ChatGPTVideo(OpenAIChat("sk-x", transport=t), frames_fn=lambda p, n: {"frames": [{"t": 1, "img": "data:x"}]},
                                   transcribe_post=lambda *a, **k: (200, {"text": ""}))
        out = w.write(v, {"_variants": 2})
        self.assertIn('"variants": ["2 bài viết AIDA KHÁC', seen["text"])
        self.assertEqual(out["variants"], ["Bản 2", "Bản 3"])

    def test_partial_inputs_and_poster_integration(self):
        tmp = Path(tempfile.mkdtemp())
        os.environ["PRODUCT_SCOUT_DATA"] = str(tmp)
        try:
            d = tmp / "v"
            d.mkdir()
            make_video(d, "a.mp4", b"a" * 5000)

            def chat_transport(url, headers, body):
                return 200, {"choices": [{"message": {"content": '{"title":"T","caption":"Kịch bản","hashtags":["#a"],"scenes":["C1"]}'}}]}

            def bad_frames(p, n):
                raise RuntimeError("HEVC không hỗ trợ")
            w = gpt_video.ChatGPTVideo(OpenAIChat("sk-x", transport=chat_transport), frames_fn=bad_frames,
                                       transcribe_post=lambda *a, **k: (200, {"text": "xin chào"}))
            st = Store(tmp / "facebook.json")
            st.set_pages("A", [{"id": "P", "name": "Shop", "tasks": ["CREATE_CONTENT"]}])
            st.update_page("P", folder=str(d), rights_ok=True, caption_mode="ai")
            poster = Poster(st, writer=w, user="Lan", sleep=lambda s: None)
            it = poster.prepare("P", 1)[0]
            self.assertTrue(it["caption"].startswith("Kịch bản"))
            self.assertEqual(it["script"], "C1")
            self.assertIn("không chụp được khung hình", it["error"])       # người duyệt biết AI thiếu khung hình
        finally:
            os.environ.pop("PRODUCT_SCOUT_DATA", None)


def _can_launch():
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
class TestFrames(unittest.TestCase):
    def test_extract_frames_with_chrome(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:                       # tạo video webm thật bằng MediaRecorder
            b = p.chromium.launch()
            pg = b.new_page()
            data = pg.evaluate("""async () => {
              const c = document.createElement('canvas'); c.width = 320; c.height = 568; const g = c.getContext('2d');
              const rec = new MediaRecorder(c.captureStream(25), {mimeType: 'video/webm'}); const chunks = [];
              rec.ondataavailable = e => chunks.push(e.data); rec.start(100);
              const t0 = performance.now();
              await new Promise(ok => { (function draw(){ const t = performance.now() - t0;
                g.fillStyle = t < 1000 ? 'red' : 'blue'; g.fillRect(0, 0, 320, 568);
                if (t < 2000) requestAnimationFrame(draw); else ok(); })(); });
              rec.stop(); await new Promise(ok => rec.onstop = ok);
              const buf = await new Blob(chunks).arrayBuffer(); let s = ''; const u = new Uint8Array(buf);
              for (let i = 0; i < u.length; i++) s += String.fromCharCode(u[i]); return btoa(s); }""")
            b.close()
        tmp = Path(tempfile.mkdtemp())
        v = tmp / "clip.webm"
        v.write_bytes(base64.b64decode(data))
        meta = gpt_video.extract_frames(v, 4, worker=fbb.BrowserWorker(channel="auto"))
        self.assertEqual(len(meta["frames"]), 4)
        self.assertEqual((meta["width"], meta["height"]), (320, 568))
        self.assertTrue(all(f["img"].startswith("data:image/jpeg;base64,") for f in meta["frames"]))


if __name__ == "__main__":
    unittest.main()
