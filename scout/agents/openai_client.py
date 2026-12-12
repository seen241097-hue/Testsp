"""Gọi ChatGPT (OpenAI API – Chat Completions, có gọi công cụ). Chỉ dùng thư viện chuẩn.

Lưu ý: tài khoản ChatGPT Plus/Pro KHÔNG dùng được cho API. Cần khóa API tạo tại
https://platform.openai.com/api-keys (trả tiền theo lượt dùng, tách riêng với gói ChatGPT).
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request

API_URL = "https://api.openai.com/v1/chat/completions"
DEFAULT_MODEL = "gpt-5.4-mini"
FALLBACK_MODELS = ["gpt-5.4-mini", "gpt-5-mini", "gpt-4.1-mini"]


class OpenAIError(RuntimeError):
    pass


def _http(url: str, headers: dict, body: dict, timeout: int = 300) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 – URL cố định của OpenAI
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except json.JSONDecodeError:
            return e.code, {"error": {"message": str(e)}}
    except (TimeoutError, OSError) as e:        # mạng chậm / OpenAI trả lời lâu → thử lại
        return 599, {"error": {"message": f"OpenAI trả lời quá lâu hoặc mất mạng ({e})"}}


def _hint(status: int, msg: str) -> str:
    if status == 401:
        return "Khóa OpenAI sai hoặc đã bị thu hồi – vào Cài đặt nhập lại khóa API (bắt đầu bằng sk-)"
    if status in (402, 429) and re.search(r"quota|credit|billing|insufficient", msg, re.I):
        return "Tài khoản OpenAI API hết tiền/hạn mức – nạp thêm tại platform.openai.com → Billing (gói ChatGPT Plus không dùng cho API)"
    return msg


def is_billing(msg: str) -> bool:
    """Lỗi hết tiền / hết hạn mức: thử lại cũng vô ích → báo ngay."""
    return bool(re.search(r"quota|credit|billing|insufficient|hết tiền", msg or "", re.I))


class OpenAIChat:
    def __init__(self, api_key: str | None = None, model: str | None = None, transport=None, sleep=time.sleep):
        self._key = api_key                 # None → đọc từ cài đặt mỗi lần (nhận khóa mới không cần mở lại app)
        self._model = model
        self.transport = transport or _http
        self.sleep = sleep

    @property
    def api_key(self) -> str:
        return self._key if self._key is not None else os.environ.get("OPENAI_API_KEY", "")

    @property
    def model(self) -> str:
        return self._model or os.environ.get("OPENAI_MODEL") or DEFAULT_MODEL

    @model.setter
    def model(self, v: str):
        self._model = v

    def available(self) -> bool:
        return bool(self.api_key)

    def chat(self, messages: list[dict], tools: list[dict] | None = None, **extra) -> dict:
        """Trả về message của trợ lý: {"role": "assistant", "content": ..., "tool_calls": [...]}"""
        if not self.api_key:
            raise OpenAIError("Chưa có khóa OpenAI API – vào Cài đặt để nhập")
        models = [self.model] + [m for m in FALLBACK_MODELS if m != self.model]
        last = ""
        for model in models:
            body = {"model": model, "messages": messages, **extra}
            if tools:
                body["tools"] = tools
            for attempt in range(3):
                status, data = self.transport(API_URL, {"Authorization": f"Bearer {self.api_key}",
                                                        "Content-Type": "application/json"}, body)
                if status == 200:
                    if model != self.model:
                        self.model = model        # nhớ mẫu chạy được cho các lần sau
                    return data["choices"][0]["message"]
                msg = (data.get("error") or {}).get("message", "") or f"HTTP {status}"
                last = _hint(status, msg)
                if status == 400 and "reasoning_effort" in body and re.search(r"reasoning", msg, re.I):
                    body.pop("reasoning_effort", None)    # mẫu không hỗ trợ mức suy nghĩ → gọi lại không kèm
                    extra.pop("reasoning_effort", None)
                    continue
                if status in (429, 500, 502, 503, 599) and not is_billing(msg) and attempt < 2:
                    self.sleep(3 * (attempt + 1))
                    continue
                break
            code = (data.get("error") or {}).get("code") or ""
            if status in (400, 404) and ("model" in code or "model" in last.lower()):
                continue                          # mẫu không tồn tại / không được phép → thử mẫu khác
            raise OpenAIError(last)
        raise OpenAIError(last or "Không gọi được OpenAI")
