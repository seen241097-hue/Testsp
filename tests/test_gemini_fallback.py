"""Gemini quá tải hoặc trả lời quá lâu → tự đổi sang bản Gemini khác thay vì báo lỗi ngay."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scout.assistant import GEMINI_MODELS, LLM, AssistantError  # noqa: E402

OK = {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}


class TestFallback(unittest.TestCase):
    def run_llm(self, reply):
        calls = []

        def post(url, body, key):
            model = next(m for m in sorted(GEMINI_MODELS, key=len, reverse=True) if f"/{m}:" in url)
            calls.append(model)
            return reply(model)
        env = {"GEMINI_API_KEY": "k", "ASSIST_AI": "gemini", "SCOUT_GEMINI_CHAT_MODEL": ""}
        with mock.patch.dict(os.environ, env):
            llm = LLM(gemini_post=post, sleep=lambda s: None)
            try:
                return llm.turn("s", [{"role": "user", "text": "a"}], [])["text"], calls, llm
            except AssistantError as e:
                return str(e), calls, llm

    def test_timeout_moves_on_at_once(self):
        slow = (599, {"error": {"message": "Gemini trả lời quá lâu"}})
        text, calls, llm = self.run_llm(lambda m: slow if m == GEMINI_MODELS[0] else (200, OK))
        self.assertEqual((text, calls, llm.gmodel), ("ok", GEMINI_MODELS[:2], ""))               # lần sau vẫn thử bản tốt nhất trước

    def test_all_busy_reports(self):
        text, calls, _ = self.run_llm(lambda m: (429, {"error": {"message": "quota"}}))
        self.assertIn("hết lượt", text)
        self.assertEqual(len(calls), 3 * len(GEMINI_MODELS))

    def test_bad_key_stops(self):
        text, calls, _ = self.run_llm(lambda m: (400, {"error": {"message": "API key not valid"}}))
        self.assertEqual((len(calls), "Khóa Gemini sai" in text), (1, True))


if __name__ == "__main__":
    unittest.main()
