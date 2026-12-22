"""SerpApi (https://serpapi.com) – tìm trong Thư viện quảng cáo Facebook theo từ khóa (engine=meta_ad_library).

Khoá SERPAPI_API_KEY do người dùng nhập ở Cài đặt. Mỗi trang tối đa 30 quảng cáo = 1 lượt tìm; gói miễn phí có
giới hạn lượt/tháng. Hỏi số lượt còn lại (account.json) không tính lượt.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from .apify import Cancelled, NoRetry

BASE = "https://serpapi.com"
PER_PAGE = 30
MAX_PAGES = 4
_MEDIA = {"video": "video", "image": "image_and_meme"}


class BadKey(NoRetry):
    """Khoá sai (khác với hết lượt hay lỗi mạng)."""


def key() -> str:
    k = (os.environ.get("SERPAPI_API_KEY") or "").strip()
    if not k:
        raise NoRetry("Chưa có khoá SerpApi – dán vào ô khoá ở mục Tìm quảng cáo")
    return k


def _error(code: int, msg: str) -> NoRetry:
    if re.search(r"run out of searches", msg, re.I):
        return NoRetry("SerpApi đã hết hạn mức lượt tìm tháng này – chờ kỳ mới hoặc nâng gói tại serpapi.com")
    if code == 401 or re.search(r"invalid api key", msg, re.I):
        return BadKey("Khoá SerpApi không đúng – vào serpapi.com → Api Key, bấm nút chép rồi dán lại")
    if code == 429:
        return NoRetry("SerpApi báo tìm quá nhanh (gói miễn phí giới hạn số lượt mỗi giờ) – đợi một lúc rồi thử lại")
    return NoRetry(f"SerpApi báo lỗi{f' {code}' if code else ''}: {msg[:200] or 'không rõ'}")


def _get(path: str, timeout: int = 90, api_key: str = "", **params) -> dict:
    url = f"{BASE}/{path}?" + urllib.parse.urlencode({**params, "api_key": api_key or key()})
    try:
        with urllib.request.urlopen(urllib.request.Request(url), timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            raw = str(json.loads(raw).get("error") or "")
        except (ValueError, AttributeError):
            raw = ""
        raise _error(e.code, raw) from None                 # không kèm địa chỉ gọi (có khoá)
    except (OSError, ValueError):
        raise NoRetry("Không kết nối được SerpApi – kiểm tra mạng rồi thử lại") from None
    return data if isinstance(data, dict) else {}


def quota(api_key: str = "") -> dict:
    """{"left": …, "total": …} hoặc {} nếu không hỏi được. Khoá sai → BadKey khi truyền api_key (lúc lưu khoá)."""
    try:
        d = _get("account.json", timeout=15, api_key=api_key)
        left = d.get("total_searches_left", d.get("plan_searches_left"))
        return {} if left is None else {"left": int(left), "total": int(d.get("searches_per_month") or 0)}
    except (NoRetry, TypeError, ValueError) as e:
        if api_key and isinstance(e, BadKey):
            raise
        return {}


def ad_library(keyword: str, country: str = "VN", active: str = "active", media: str = "all", limit: int = PER_PAGE,
               on_page=None, cancel=None) -> list[dict]:
    """Quảng cáo của một từ khóa. Lỗi ở trang sau → giữ các trang đã lấy (đã tốn lượt)."""
    params = {"engine": "meta_ad_library", "q": keyword, "country": country, "active_status": active,
              "media_type": _MEDIA.get(media, "all"), "search_type": "keyword_unordered"}
    out: list[dict] = []
    for page in range(min(MAX_PAGES, max(1, -(-limit // PER_PAGE)))):
        if cancel is not None and cancel.is_set():
            raise Cancelled("Đã dừng theo yêu cầu")
        try:
            data = _get("search.json", **params)
            err = str(data.get("error") or "")
            if err and not re.search(r"hasn.t returned any results|no results", err, re.I):
                raise _error(0, err)
        except NoRetry:
            if out:
                break
            raise
        for a in data.get("ads") or []:
            if isinstance(a, dict):                         # SerpApi chỉ ghi is_active với quảng cáo đang chạy
                out.append({**a, "is_active": active == "active" or bool(a.get("is_active"))})
        if on_page:
            on_page(len(out))
        tok = (data.get("serpapi_pagination") or {}).get("next_page_token")
        if not tok:
            break
        params["next_page_token"] = tok
    return out
