"""Xem video và viết nội dung quảng cáo bằng Gemini (gói miễn phí xem được video).

Quy trình: tải video lên Gemini File API → chờ xử lý xong (ACTIVE) → yêu cầu viết nội dung → xóa file.
Không có khóa Gemini: dùng mẫu nội dung theo tên file để người dùng tự sửa trước khi đăng.
"""
from __future__ import annotations

import json
import re
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from .. import ai
from .store import video_mime

UPLOAD_URL = "https://generativelanguage.googleapis.com/upload/v1beta/files"
API = "https://generativelanguage.googleapis.com/v1beta"
VIDEO_MODELS = ["gemini-3.5-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash"]


SLOW_MSG = "Gemini trả lời quá lâu hoặc mạng chậm, đã thử lại 3 lần – bấm \"ChatGPT viết mô tả AIDA\" để viết lại video này"


def _req(method, url, data=None, headers=None, timeout=300, want_headers=False):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read().decode("utf-8") or "{}"
        return (json.loads(body), r.headers) if want_headers else json.loads(body)


class GeminiSlow(RuntimeError):
    """Gemini trả lời quá lâu / mạng chập chờn, đã thử lại mà chưa được."""


class GeminiVideo:
    NET_TRIES = 3                        # số lần gửi khi mạng chậm / Gemini không trả lời
    WRITE_TIMEOUT = 180

    def __init__(self, key: str | None = None, model: str | None = None, transport=None, sleep=time.sleep):
        self.key = key or os.environ.get("GEMINI_API_KEY", "")
        self.model = model or os.environ.get("SCOUT_GEMINI_VIDEO_MODEL", "gemini-3.5-flash")
        self.t = transport or _req
        self.sleep = sleep

    def upload(self, path: Path) -> dict:
        size = path.stat().st_size
        _, headers = self.t("POST", UPLOAD_URL, data=json.dumps({"file": {"display_name": path.name[:100]}}).encode(),
                            headers={"x-goog-api-key": self.key, "X-Goog-Upload-Protocol": "resumable",
                                     "X-Goog-Upload-Command": "start", "X-Goog-Upload-Header-Content-Length": str(size),
                                     "X-Goog-Upload-Header-Content-Type": video_mime(path), "Content-Type": "application/json"},
                            want_headers=True)
        up_url = headers.get("x-goog-upload-url") or headers.get("X-Goog-Upload-URL")
        if not up_url:
            raise RuntimeError("Gemini không trả địa chỉ tải video lên")
        with open(path, "rb") as f:
            info = self.t("POST", up_url, data=f, timeout=1800, headers={
                "Content-Length": str(size), "X-Goog-Upload-Offset": "0", "X-Goog-Upload-Command": "upload, finalize"})
        file = info.get("file", info)
        for _ in range(300):                       # chờ tối đa ~10 phút
            if file.get("state") == "ACTIVE":
                return file
            if file.get("state") == "FAILED":
                raise RuntimeError("Gemini xử lý video thất bại")
            self.sleep(2)
            file = self.t("GET", f"{API}/{file['name']}", headers={"x-goog-api-key": self.key})
        raise RuntimeError("Gemini xử lý video quá lâu")

    def delete(self, file: dict):
        try:
            self.t("DELETE", f"{API}/{file['name']}", headers={"x-goog-api-key": self.key})
        except Exception:  # noqa: BLE001 – file tự xóa sau 48 giờ
            pass

    INLINE_MAX = 18 * 1024 * 1024        # Gemini nhận video gửi thẳng trong câu hỏi khi cả yêu cầu < 20MB

    def write(self, path: Path, page: dict, product_hint: str = "") -> dict:
        path = Path(path)
        if path.stat().st_size <= self.INLINE_MAX:
            import base64
            file = None                       # video nhỏ: gửi thẳng, không phải tải lên rồi chờ Gemini xử lý
            vpart = {"inline_data": {"mime_type": video_mime(path), "data": base64.b64encode(path.read_bytes()).decode()}}
        else:
            for i in range(self.NET_TRIES):
                try:
                    file = self.upload(path)
                    break
                except urllib.error.HTTPError:
                    raise
                except OSError as e:
                    if i == self.NET_TRIES - 1:
                        raise GeminiSlow(SLOW_MSG) from e
                    self.sleep(3 * (i + 1))
            vpart = {"file_data": {"mime_type": file.get("mimeType") or "video/mp4", "file_uri": file["uri"]}}
        try:
            body = {"contents": [{"role": "user", "parts": [
                vpart,
                {"text": prompt(page, product_hint)}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": 0.7}}
            res, last, slow = None, None, 0
            for model in [self.model] + [m for m in VIDEO_MODELS if m != self.model]:
                for attempt in range(3):
                    try:
                        res = self.t("POST", f"{API}/models/{model}:generateContent", data=json.dumps(body).encode(),
                                     headers={"x-goog-api-key": self.key, "Content-Type": "application/json"},
                                     timeout=self.WRITE_TIMEOUT)
                        break
                    except urllib.error.HTTPError as e:
                        last = e
                        if e.code in (429, 500, 503):       # hết lượt miễn phí tạm thời / máy chủ bận
                            self.sleep(20 * (attempt + 1))
                            continue
                        break                               # 404: mẫu không dùng được → thử mẫu khác
                    except OSError as e:                    # hết giờ chờ / rớt mạng → gửi lại bằng mẫu kế tiếp
                        slow += 1
                        if slow >= self.NET_TRIES:
                            raise GeminiSlow(SLOW_MSG) from e
                        self.sleep(3 * slow)
                        break
                if res is not None:
                    break
            if res is None:
                raise RuntimeError(f"Gemini không viết được nội dung: {last}")
            parts = ((res.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
            out = ai._extract_json("".join(p.get("text", "") for p in parts))
            return out if isinstance(out, dict) else {}
        finally:
            if file:
                self.delete(file)


def prompt(page: dict, product_hint: str = "") -> str:
    style = page.get("style") or "thân thiện, gần gũi, ngắn gọn, đúng chất bán hàng online Việt Nam"
    return f"""Bạn là người viết nội dung quảng cáo Facebook cho shop "{page.get('name', '')}" bán hàng online tại Việt Nam.
XEM KỸ video (hình ảnh, chữ trên video, lời nói) rồi viết bài đăng kèm video.

Yêu cầu:
- Xác định đúng sản phẩm trong video và các điểm bán hàng NHÌN/NGHE THẤY ĐƯỢC (chất liệu, kích thước, số ngăn, màu, công dụng...).
- KHÔNG bịa thông tin không có trong video (giá, khuyến mãi, chứng nhận, cam kết). Không ghi giá nếu video không nói giá.
- Giọng văn: {style}.
- Cấu trúc: 1 câu mở đầu gây chú ý (hook) → 3–5 gạch đầu dòng lợi ích có emoji → 1 câu kêu gọi nhắn tin cho shop để được tư vấn/đặt hàng.
- Không chèn link (bài đã có sẵn nút Gửi tin nhắn). Tối đa khoảng 120 từ.
- 3–6 hashtag tiếng Việt không dấu liên quan sản phẩm.
{('- Thông tin thêm từ shop: ' + product_hint) if product_hint else ''}

Chỉ trả JSON: {{"product_name": "...", "title": "tiêu đề ngắn ≤ 80 ký tự", "caption": "nội dung bài", "hashtags": ["#..."]}}"""


def fallback(path: Path, page: dict) -> dict:
    name = path.stem.replace("_", " ").replace("-", " ").strip()
    return {"product_name": name, "title": name[:80],
            "caption": f"✨ {name}\n\n👉 Hàng có sẵn, nhắn tin cho shop để được tư vấn mẫu và giá nhé!",
            "hashtags": [], "fallback": True}


def original(path: Path, page: dict) -> dict:
    """Giữ tiêu đề + hashtag gốc của video (như ReelHub): lấy từ file .txt/.description cùng tên nếu có,
    không thì từ tên file (các trình tải TikTok/Douyin thường đặt tên file bằng mô tả gốc)."""
    text = ""
    for ext in (".txt", ".description"):
        side = path.with_suffix(ext)
        if side.exists():
            try:
                text = side.read_text(encoding="utf-8", errors="ignore").strip()
                break
            except OSError:
                pass
    if not text:
        text = path.stem.replace("_", " ")
        text = re.sub(r"\s*[\(\[]?\d{8,}[\)\]]?\s*$", "", text)      # bỏ mã số video cuối tên file
        text = re.sub(r"\s{2,}", " ", text).strip()
    tags = [t for t in text.split() if t.startswith("#")]
    body = " ".join(t for t in text.split(" ") if not t.startswith("#")).strip() if len(text) < 300 else text
    return {"product_name": body[:80], "title": body.split("\n")[0][:100], "caption": body if len(text) < 300 else text,
            "hashtags": tags if len(text) < 300 else [], "original": True}


MSG_URL_RE = re.compile(r"(?:https?://)?(?:www\.)?(?:m\.me|messenger\.com/t|facebook\.com/messages/t)/\S+", re.I)


def strip_msg_link(caption: str) -> str:
    """Bỏ link Messenger khỏi mô tả (bài đã có nút Gửi tin nhắn). Dòng chỉ để dẫn tới link thì bỏ cả dòng."""
    if not MSG_URL_RE.search(caption or ""):
        return caption or ""
    out = []
    for line in caption.split("\n"):
        if not MSG_URL_RE.search(line):
            out.append(line)
            continue
        rest = re.sub(r"(?<=\S) {2,}", " ", MSG_URL_RE.sub("", line)).rstrip()
        if rest.strip() and not rest.endswith((":", "👉", "➡️", "📩")) and re.search(r"\w", rest):
            out.append(rest)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def compose(gen: dict, page: dict, msg_link: str) -> tuple[str, str]:
    """Ghép nội dung cuối cùng: nội dung AI + đoạn thêm của Page + link nhắn tin + hashtag."""
    caption = (gen.get("caption") or "").strip()
    parts = [caption]
    if page.get("extra_text"):
        parts.append(page["extra_text"].strip())
    if msg_link:
        parts.append(f"📩 Nhắn tin cho shop: {msg_link}")
    tags = [t if str(t).startswith("#") else f"#{t}" for t in (gen.get("hashtags") or [])]
    tags += [t for t in (page.get("hashtags") or "").split() if t.startswith("#") and t not in tags]
    if tags:
        parts.append(" ".join(dict.fromkeys(tags)))
    return (gen.get("title") or gen.get("product_name") or "").strip()[:100], "\n\n".join(p for p in parts if p)
