"""Nhận diện sản phẩm bằng Claude API (tùy chọn, cần ANTHROPIC_API_KEY).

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
import urllib.request

API_URL = "https://api.anthropic.com/v1/messages"
FEATURE_KEYS = ["kiểu", "chất liệu", "họa tiết", "khóa", "dây", "ngăn", "kích thước", "phụ kiện", "hình", "công dụng"]
VARIANT_KEYS = ["màu", "size"]


from .providers.tiktok_research import NotConfigured


class AINotConfigured(NotConfigured):
    pass


def configured() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def _extract_json(text: str):
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    if start < 0:
        raise ValueError("AI không trả JSON")
    return json.loads(text[start:])


def call_json(prompt: str, cfg: dict, max_tokens: int = 4000, transport=None):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key and transport is None:
        raise AINotConfigured("Chưa có ANTHROPIC_API_KEY")
    acfg = cfg.get("ai", {})
    body = {
        "model": acfg.get("model", "claude-haiku-5-5"),
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    if transport:                       # dùng cho kiểm thử
        return _extract_json(transport(body))
    req = urllib.request.Request(API_URL, data=json.dumps(body).encode("utf-8"), method="POST", headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=int(acfg.get("timeout", 120))) as r:
        data = json.loads(r.read().decode("utf-8"))
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    return _extract_json(text)


def identify_videos(videos: list[dict], cfg: dict, transport=None) -> list[dict]:
    """videos: [{i, platform, caption, keyword}] → [{i, is_product, canonical_key, product_name_vi, features, variant, zh_query, vi_query}]"""
    prompt = f"""Bạn là chuyên viên nghiên cứu sản phẩm thương mại điện tử. Dưới đây là caption/hashtag của các video TikTok VN và Douyin.
Với MỖI video, xác định sản phẩm vật lý chính đang được giới thiệu/bán (nếu không có sản phẩm rõ ràng thì is_product=false).

Quy tắc:
- Chỉ ghi đặc điểm có bằng chứng trong caption/hashtag. KHÔNG suy đoán. Thiếu thì bỏ khóa đó.
- features dùng đúng các khóa tiếng Việt sau (chữ thường): {", ".join(FEATURE_KEYS)}. Giá trị ngắn, tiếng Việt, chữ thường.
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
Chỉ trả JSON: {{"items":[{{"i":0,"attributes":{{}},"model_code":""}}]}}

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
