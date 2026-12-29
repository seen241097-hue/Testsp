"""Gọi Claude Haiku cho phần chat khách (soạn tin, học cách chat, chạy thử). Trả về cả tiền thật của từng lượt."""
from __future__ import annotations

import http.client
import json
import os
import time
import urllib.error
import urllib.request

URL = "https://api.anthropic.com/v1/messages"
MODEL = "claude-haiku-5-5"
PRICE = {"input_tokens": .10, "cache_creation_input_tokens": .125, "cache_read_input_tokens": .01, "output_tokens": .50}   # USD / 1 triệu token, câu hỏi ≤ 100 nghìn token
TRIES = 3


def ready() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def cost(usage: dict) -> float:
    n = {k: int(usage.get(k) or 0) for k in PRICE}
    long = sum(v for k, v in n.items() if k != "output_tokens") > 100_000                        # câu hỏi dài thì giá gấp 5
    return sum(n[k] * p for k, p in PRICE.items()) / 1e6 * (5 if long else 1)


def _post(body: dict, timeout: float = 120) -> dict:
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), method="POST", headers={
        "content-type": "application/json", "x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def turn(system: str, prompt: str | list, shared: str = "", max_tokens: int = 6000, sleep=time.sleep, effort: str = "low", think: bool = True, timeout: float = 0) -> dict:
    """shared = phần giống nhau ở mọi câu hỏi (quy tắc, bản cách chat): được nhớ sẵn nên rẻ và nhanh hơn. → {text, usd}"""
    from .assistant import AssistantError
    blocks = [{"type": "text", "text": system + ("\n\n" + shared if shared else "")}]
    if shared:
        blocks[0]["cache_control"] = {"type": "ephemeral"}
    body = {"model": MODEL, "max_tokens": max_tokens, "output_config": {"effort": effort}, "system": blocks,
            "messages": [{"role": "user", "content": prompt}]}
    if not think:                                                # trả lời ngay, không suy nghĩ trước: nhanh hơn, dùng cho câu thường
        body["thinking"] = {"type": "disabled"}
    for n in range(TRIES):
        try:
            d = _post(body, timeout) if timeout else _post(body)
            break
        except urllib.error.HTTPError as e:
            try:
                msg = str(json.loads(e.read().decode("utf-8", "replace"))["error"]["message"])[:200]
            except (ValueError, KeyError, TypeError, OSError):
                msg = f"HTTP {e.code}"
            if e.code == 401:
                raise AssistantError("Khoá Claude sai hoặc đã bị xoá – vào Cài đặt nhập lại") from None
            if "credit balance" in msg.lower() or e.code == 402:
                raise AssistantError("Tài khoản Claude hết tiền – vào console.anthropic.com → Billing nạp thêm") from None
            if e.code not in (429, 500, 502, 503, 504, 529):
                raise AssistantError(f"Claude lỗi: {msg}") from None
            if n == TRIES - 1:
                raise AssistantError(f"Claude đang quá tải hoặc quá giới hạn mỗi phút: {msg}") from None
        except (OSError, http.client.HTTPException, ValueError):
            if n == TRIES - 1:
                raise AssistantError("Claude trả lời quá lâu hoặc mất mạng") from None
        sleep(3 * (n + 1))
    text = "".join(b.get("text", "") for b in d.get("content") or [] if b.get("type") == "text").strip()
    if d.get("stop_reason") == "refusal":
        raise AssistantError("Claude từ chối trả lời đoạn này")
    if d.get("stop_reason") == "max_tokens":
        raise AssistantError("Claude trả lời dài quá, bị cắt giữa chừng")
    return {"text": text, "usd": cost(d.get("usage") or {})}
