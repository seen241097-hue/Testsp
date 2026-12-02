"""Nhận diện sản phẩm bằng AI: Google Gemini (có gói miễn phí, GEMINI_API_KEY) hoặc Claude (ANTHROPIC_API_KEY).

Dùng cho 3 việc trong chế độ tự tìm:
1. Đọc caption/hashtag video → tên sản phẩm, đặc điểm nhận dạng, từ khóa tìm 1688/Shopee.
2. Đọc tiêu đề tiếng Trung của nguồn 1688 → đặc điểm theo cùng bộ khóa để đối chiếu.
3. Phân loại listing Shopee: cùng mẫu / tương tự / không liên quan.

AI chỉ được ghi đặc điểm có bằng chứng trong văn bản; không đoán. Mọi kết luận cuối cùng
vẫn đi qua quy tắc đối chiếu trong matching.py (nhãn "Đã xác minh" không bao giờ đến từ AI).
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

API_URL = "https://api.anthropic.com/v1/messages"
FEATURE_KEYS = ["kiểu", "chất liệu", "họa tiết", "khóa", "dây", "ngăn", "kích thước", "phụ kiện", "hình", "công dụng"]
VARIANT_KEYS = ["màu", "size"]


from .providers.tiktok_research import NotConfigured


class AINotConfigured(NotConfigured):
    pass


GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GEMINI_FALLBACK_MODELS = ["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.1-flash-lite"]
_last_call = [0.0]
_lock = threading.Lock()


def provider(cfg: dict | None = None) -> str | None:
    """'claude' | 'gemini' | None. Mặc định (tự động): có khóa Claude thì dùng Claude, không thì Gemini."""
    want = (os.environ.get("SCOUT_AI_PROVIDER") or (cfg or {}).get("ai", {}).get("provider") or "auto").lower()
    has_c, has_g = bool(os.environ.get("ANTHROPIC_API_KEY")), bool(os.environ.get("GEMINI_API_KEY"))
    if want == "claude":
        return "claude" if has_c else ("gemini" if has_g else None)
    if want == "gemini":
        return "gemini" if has_g else ("claude" if has_c else None)
    return "claude" if has_c else ("gemini" if has_g else None)


def configured(cfg: dict | None = None) -> bool:
    return provider(cfg) is not None


def _extract_json(text: str):
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    if start < 0:
        raise ValueError("AI không trả JSON")
    return json.loads(text[start:])


def _post(url: str, body: dict, headers: dict, timeout: int) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"content-type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _call_claude(prompt: str, cfg: dict, max_tokens: int) -> str:
    acfg = cfg.get("ai", {})
    body = {"model": acfg.get("model", "claude-haiku-5-5"), "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}]}
    data = _post(API_URL, body, {"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"},
                 int(acfg.get("timeout", 120)))
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


def _throttle(min_interval: float):
    """Giãn cách các lần gọi để không vượt giới hạn lượt/phút của gói miễn phí."""
    with _lock:
        wait = _last_call[0] + min_interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.monotonic()


def _call_gemini(prompt: str, cfg: dict, max_tokens: int) -> str:
    acfg = cfg.get("ai", {})
    first = acfg.get("gemini_model", GEMINI_FALLBACK_MODELS[0])
    models = [first] + [m for m in GEMINI_FALLBACK_MODELS if m != first]
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": max_tokens,
                                 "temperature": 0.1}}
    key = os.environ["GEMINI_API_KEY"]
    last_err = None
    for model in models:
        for attempt in range(4):
            _throttle(float(acfg.get("gemini_min_interval_sec", 6)))
            try:
                data = _post(GEMINI_URL.format(model=model), body, {"x-goog-api-key": key}, int(acfg.get("timeout", 120)))
            except urllib.error.HTTPError as e:
                last_err = e
                if e.code == 404:            # mẫu không còn / không có quyền → thử mẫu kế tiếp
                    break
                if e.code in (429, 500, 503):  # vượt giới hạn miễn phí hoặc máy chủ bận → chờ rồi thử lại
                    ra = e.headers.get("Retry-After") if e.headers else None
                    time.sleep(float(ra) if ra and ra.isdigit() else 20 * (attempt + 1))
                    continue
                detail = e.read().decode("utf-8", "replace")[:300] if hasattr(e, "read") else ""
                raise RuntimeError(f"Gemini lỗi {e.code}: {detail}") from e
            cands = data.get("candidates") or []
            if not cands:
                raise RuntimeError(f"Gemini không trả kết quả: {str(data.get('promptFeedback', ''))[:200]}")
            parts = cands[0].get("content", {}).get("parts", [])
            return "".join(p.get("text", "") for p in parts)
    if isinstance(last_err, urllib.error.HTTPError) and last_err.code == 429:
        raise RuntimeError("Gemini: đã hết lượt miễn phí trong ngày/phút – thử lại sau hoặc giảm số từ khóa")
    raise RuntimeError(f"Gemini: không gọi được mẫu nào ({', '.join(models)}): {last_err}")


def call_json(prompt: str, cfg: dict, max_tokens: int = 4000, transport=None):
    if transport:                       # dùng cho kiểm thử
        body = {"model": "test", "max_tokens": max_tokens, "messages": [{"role": "user", "content": prompt}]}
        return _extract_json(transport(body))
    prov = provider(cfg)
    if prov is None:
        raise AINotConfigured("Chưa có khóa AI (Gemini miễn phí hoặc Claude) – vào Cài đặt để nhập")
    text = _call_claude(prompt, cfg, max_tokens) if prov == "claude" else _call_gemini(prompt, cfg, max_tokens)
    return _extract_json(text)


def identify_videos(videos: list[dict], cfg: dict, transport=None) -> list[dict]:
    """videos: [{i, platform, caption, keyword}] → [{i, is_product, canonical_key, product_name_vi, features, variant, zh_query, vi_query}]"""
    prompt = f"""Bạn là chuyên viên nghiên cứu sản phẩm thương mại điện tử. Dưới đây là caption/hashtag của các video TikTok VN và Douyin.
Với MỖI video, xác định sản phẩm vật lý chính đang được giới thiệu/bán (nếu không có sản phẩm rõ ràng thì is_product=false).

Quy tắc:
- Chỉ ghi đặc điểm có bằng chứng trong caption/hashtag. KHÔNG suy đoán. Thiếu thì bỏ khóa đó.
- features dùng đúng các khóa tiếng Việt sau (chữ thường): {", ".join(FEATURE_KEYS)}. Giá trị ngắn, tiếng Việt, chữ thường.
- "kích thước" ghi dạng "ngang x cao x rộng cm" (vd "25x14x7cm"), số đầu tiên là chiều ngang túi. "ngăn" ghi số lượng, vd "2 ngăn chính + 1 ngăn khóa kéo".
- variant chỉ dùng khóa: {", ".join(VARIANT_KEYS)}.
- canonical_key: slug ASCII chữ thường nối bằng gạch ngang, gồm loại sản phẩm + 2-3 đặc điểm định danh, ví dụ "tui-kep-nach-chan-bong-day-xich". Các video cùng một mẫu phải có CÙNG canonical_key.
- product_name_vi: tên ngắn gọn tiếng Việt.
- zh_query: từ khóa tiếng Trung ngắn để tìm đúng mẫu này trên 1688. vi_query: từ khóa tiếng Việt để tìm trên Shopee.

Chỉ trả về JSON dạng: {{"items":[{{"i":0,"is_product":true,"canonical_key":"...","product_name_vi":"...","features":{{}},"variant":{{}},"zh_query":"...","vi_query":"..."}}]}}

Video:
{json.dumps(videos, ensure_ascii=False)}"""
    return call_json(prompt, cfg, transport=transport).get("items", [])


def extract_offer_attributes(product: dict, offers: list[dict], cfg: dict, transport=None) -> list[dict]:
    """offers: [{i, title}] → [{i, attributes, model_code}] theo cùng bộ khóa với product.features."""
    keys = list(product.get("features", {}).keys()) or FEATURE_KEYS
    prompt = f"""Sản phẩm cần tìm nguồn: {json.dumps(product, ensure_ascii=False)}
Dưới đây là tiêu đề (tiếng Trung) các nguồn hàng 1688. Với mỗi nguồn, trích các đặc điểm CÓ GHI RÕ trong tiêu đề,
dịch sang tiếng Việt chữ thường, dùng đúng các khóa: {", ".join(keys)}.
Cách diễn đạt giá trị phải nhất quán với sản phẩm cần tìm khi cùng nghĩa (ví dụ 拉链 → "khóa kéo", 磁扣 → "nam châm").
Không suy đoán; thiếu thì bỏ khóa. model_code = mã mẫu nếu tiêu đề có (vd "XM-2381"), không có thì "".
chieu_ngang_cm = chiều ngang/dài túi (cm) nếu tiêu đề ghi (vd "长25cm" hoặc "25*14*7" → 25), không có thì null.
so_ngan = tổng số ngăn nếu tiêu đề ghi (vd "3个隔层" → 3), không có thì null.
Chỉ trả JSON: {{"items":[{{"i":0,"attributes":{{}},"model_code":"","chieu_ngang_cm":null,"so_ngan":null}}]}}

Nguồn: {json.dumps(offers, ensure_ascii=False)}"""
    return call_json(prompt, cfg, transport=transport).get("items", [])


def classify_listings(product: dict, listings: list[dict], cfg: dict, transport=None) -> list[dict]:
    """listings: [{i, title}] → [{i, match}] với match ∈ {"cùng mẫu","tương tự","không liên quan"}."""
    prompt = f"""Sản phẩm: {json.dumps(product, ensure_ascii=False)}
Phân loại từng listing Shopee/TikTok Shop theo tiêu đề:
- "cùng mẫu": tiêu đề cho thấy đúng mẫu này (cùng các đặc điểm định danh).
- "tương tự": cùng loại/phân khúc nhưng không chắc cùng mẫu.
- "không liên quan": khác loại sản phẩm.
Chỉ trả JSON: {{"items":[{{"i":0,"match":"tương tự"}}]}}

Listing: {json.dumps(listings, ensure_ascii=False)}"""
    return call_json(prompt, cfg, transport=transport).get("items", [])
