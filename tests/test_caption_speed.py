"""Viết mô tả nhanh hơn: ChatGPT hết tiền → chuyển Gemini ngay; không thử lại lỗi hết tiền; mức suy nghĩ thấp có dự phòng;
chụp khung hình + chép lời chạy song song; Gemini gửi thẳng video nhỏ (không tải lên + chờ)."""
import base64
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scout.agents.openai_client import OpenAIChat, OpenAIError, is_billing  # noqa: E402
from scout.facebook import gpt_video as gv  # noqa: E402
from scout.facebook.content import GeminiVideo  # noqa: E402


class SpeedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.vid = self.tmp / "TT03.mp4"
        self.vid.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"x" * 5000)
        self.old = {k: os.environ.get(k) for k in ("OPENAI_API_KEY", "GEMINI_API_KEY", "CAPTION_AI")}

    def tearDown(self):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_billing_not_retried(self):
        calls, sleeps = [], []

        def t(url, headers, body):
            calls.append(body["model"])
            return 429, {"error": {"message": "You have no credits remaining. Add credits to continue using the API"}}
        c = OpenAIChat(api_key="sk-x", transport=t, sleep=sleeps.append)
        with self.assertRaises(OpenAIError) as e:
            c.chat([{"role": "user", "content": "x"}])
        self.assertEqual(len(calls), 1)                      # không chờ thử lại 3 lần
        self.assertEqual(sleeps, [])
        self.assertIn("hết tiền", str(e.exception))
        self.assertTrue(is_billing(str(e.exception)))

    def test_reasoning_effort_fallback(self):
        bodies = []

        def t(url, headers, body):
            bodies.append(dict(body))
            if "reasoning_effort" in body:
                return 400, {"error": {"message": "Unsupported parameter: 'reasoning_effort'"}}
            return 200, {"choices": [{"message": {"role": "assistant", "content": "{}"}}]}
        c = OpenAIChat(api_key="sk-x", model="gpt-4.1-mini", transport=t, sleep=lambda s: None)
        c.chat([{"role": "user", "content": "x"}], reasoning_effort="low")
        self.assertEqual(["reasoning_effort" in b for b in bodies], [True, False])

    def test_frames_and_transcript_in_parallel(self):
        started = {}

        def frames(path, n):
            started["f"] = time.time()
            time.sleep(0.4)
            return {"frames": [{"t": 1, "img": "data:image/jpeg;base64,AA"}], "duration": 5}

        class Chat:
            api_key = "sk-x"

            def available(self):
                return True

            def chat(self, messages, tools=None, **kw):
                self.kw = kw
                return {"content": json.dumps({"caption": "Túi đẹp", "title": "Túi", "variants": []})}
        w = gv.ChatGPTVideo(chat=Chat(), frames_fn=frames)
        w.transcribe = lambda p: (started.__setitem__("t", time.time()), time.sleep(0.4), "xin chào")[2]
        t0 = time.time()
        out = w.write(self.vid, {"name": "Shop"})
        self.assertLess(time.time() - t0, 0.75)              # 2 việc 0.4s chạy song song
        self.assertLess(abs(started["f"] - started["t"]), 0.2)
        self.assertEqual(out["caption"], "Túi đẹp")
        self.assertEqual(w.chat.kw.get("reasoning_effort"), "low")
        self.assertEqual(w.n, 6)

    def test_autowriter_switches_to_gemini_when_out_of_credit(self):
        os.environ["OPENAI_API_KEY"] = "sk-x"
        os.environ["GEMINI_API_KEY"] = "g"
        os.environ.pop("CAPTION_AI", None)
        aw = gv.AutoWriter()
        gpt_calls, gem_calls = [], []

        class GPT:
            def write(self, path, page, hint=""):
                gpt_calls.append(path)
                raise OpenAIError("Tài khoản OpenAI API hết tiền/hạn mức – nạp thêm (You have no credits remaining)")

        class Gem:
            def write(self, path, page, hint=""):
                gem_calls.append(path)
                return {"caption": "Gemini viết"}
        aw._gpt = GPT()
        aw._gemini = lambda: Gem()
        out = aw.write(self.vid, {"name": "Shop"})
        self.assertEqual(out["caption"], "Gemini viết")                   # video này vẫn có mô tả AI
        self.assertIn("tự chuyển", out["writer"])
        aw.write(self.vid, {"name": "Shop"})
        aw.write(self.vid, {"name": "Shop"})
        self.assertEqual((len(gpt_calls), len(gem_calls)), (1, 3))       # các video sau đi thẳng Gemini
        st = aw.status()
        self.assertEqual((st["writer"], st["gpt_dead"]), ("Gemini", True))
        os.environ["CAPTION_AI"] = "openai"                              # chọn "Luôn dùng ChatGPT" → báo lỗi thật
        with self.assertRaises(OpenAIError):
            aw.write(self.vid, {"name": "Shop"})
        os.environ["CAPTION_AI"] = "gemini"
        self.assertIsInstance(aw.pick(), Gem)

    def test_probe_marks_out_of_credit_before_first_video(self):
        os.environ["OPENAI_API_KEY"] = "sk-x"
        os.environ["GEMINI_API_KEY"] = "g"
        os.environ.pop("CAPTION_AI", None)
        aw = gv.AutoWriter()
        calls = []

        def t(url, headers, body):
            calls.append(body)
            return 429, {"error": {"message": "You have no credits remaining."}}
        aw._gpt = gv.ChatGPTVideo(chat=OpenAIChat(api_key="sk-x", transport=t, sleep=lambda s: None))
        self.assertEqual(aw.status()["writer"], "ChatGPT")
        aw.probe()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["max_completion_tokens"], 16)
        st = aw.status()
        self.assertEqual((st["writer"], st["gpt_dead"]), ("Gemini", True))   # nhãn đổi ngay sang Gemini
        aw.probe()
        self.assertEqual(len(calls), 1)                                       # không kiểm tra lại liên tục

    def test_gemini_inline_small_video(self):
        reqs = []

        def t(method, url, data=None, headers=None, timeout=300, want_headers=False):
            reqs.append((method, url))
            body = json.loads(data.decode())
            part = body["contents"][0]["parts"][0]
            self.assertEqual(base64.b64decode(part["inline_data"]["data"]), self.vid.read_bytes())
            return {"candidates": [{"content": {"parts": [{"text": json.dumps({"caption": "ok"})}]}}]}
        out = GeminiVideo(key="g", transport=t, sleep=lambda s: None).write(self.vid, {"name": "Shop"})
        self.assertEqual(out["caption"], "ok")
        self.assertEqual(len(reqs), 1)                                   # không tải lên, không chờ xử lý
        self.assertIn(":generateContent", reqs[0][1])

    def test_gemini_timeout_retries_then_clear_message(self):
        urls, fail = [], [2]

        def t(method, url, data=None, headers=None, timeout=300, want_headers=False):
            urls.append(url)
            if fail[0]:
                fail[0] -= 1
                raise TimeoutError("The read operation timed out")
            return {"candidates": [{"content": {"parts": [{"text": json.dumps({"caption": "ok"})}]}}]}
        g = GeminiVideo(key="g", transport=t, sleep=lambda s: None)
        self.assertEqual(g.write(self.vid, {"name": "Shop"})["caption"], "ok")
        self.assertEqual(len(set(urls)), 3)                              # mỗi lần chậm thì đổi sang mẫu khác
        urls.clear()
        fail[0] = 99
        with self.assertRaisesRegex(RuntimeError, "quá lâu"):
            g.write(self.vid, {"name": "Shop"})
        self.assertEqual(len(urls), 3)                                   # có giới hạn, không chờ mãi
        g.INLINE_MAX = 0                                                 # video lớn: bước tải lên cũng thử lại
        urls.clear()
        with self.assertRaisesRegex(RuntimeError, "quá lâu"):
            g.write(self.vid, {"name": "Shop"})
        self.assertEqual(len(urls), 3)


if __name__ == "__main__":
    unittest.main()
