"""ChatGPT xem video và viết kịch bản mô tả cho bài đăng.

ChatGPT (API) không nhận file video trực tiếp, nên app:
  1. mở video bằng Google Chrome (chạy ẩn) và chụp 8 khung hình rải đều từ đầu đến cuối;
  2. gửi âm thanh của video cho OpenAI chép lời (giọng nói tiếng Việt/Trung…);
  3. gửi khung hình + lời thoại + mô tả gốc (nếu có file .txt) cho ChatGPT viết kịch bản mô tả:
     theo cấu trúc AIDA: Thu hút → Thích thú → Khao khát (lợi ích thấy trong video) → Hành động (nhắn tin).
Không bịa giá/khuyến mãi; khung hình hoặc lời thoại không lấy được thì vẫn viết với phần còn lại.
"""
from __future__ import annotations

import json
import mimetypes
import os
import time
import threading
import uuid
from pathlib import Path

from .. import ai
from ..agents.openai_client import OpenAIChat, OpenAIError, is_billing

TRANSCRIBE_URL = "https://api.openai.com/v1/audio/transcriptions"
TRANSCRIBE_MODELS = ["gpt-4o-mini-transcribe", "whisper-1"]
MAX_AUDIO_BYTES = 24 * 1024 * 1024
AUDIO_OK = {".mp4", ".m4v", ".mov", ".mpeg", ".mpg", ".webm"}   # định dạng OpenAI chép lời được
MEDIA_ORIGIN = "http://scout.media"

FRAMES_JS = """async (n) => {
  const v = document.getElementById('v');
  await new Promise((ok, bad) => { if (v.readyState >= 1) ok(); v.onloadedmetadata = ok;
    v.onerror = () => bad(new Error('Chrome không phát được video này (định dạng/mã hóa không hỗ trợ)')); });
  let d = v.duration;
  if (!isFinite(d)) {                     // một số file (MOV/WebM) chưa biết thời lượng → tua tới cuối để Chrome tính
    await new Promise(ok => { v.ondurationchange = ok; try { v.currentTime = 1e7; } catch (e) {} setTimeout(ok, 3000); });
    d = isFinite(v.duration) ? v.duration : (v.seekable && v.seekable.length ? v.seekable.end(0) : 0);
  }
  d = isFinite(d) && d > 0 ? d : 0;
  const W = v.videoWidth, H = v.videoHeight, k = Math.min(1, 512 / Math.max(W, H));
  const c = document.createElement('canvas'); c.width = Math.round(W * k); c.height = Math.round(H * k);
  const g = c.getContext('2d'), out = [];
  for (let i = 0; i < n; i++) {
    const t = d ? Math.min(d - 0.05, d * (i + 0.5) / n) : 0;
    await new Promise(ok => { v.onseeked = ok; v.currentTime = t; setTimeout(ok, 4000); });
    g.drawImage(v, 0, 0, c.width, c.height);
    out.push({t: Math.round(t * 10) / 10, img: c.toDataURL('image/jpeg', 0.72)});
  }
  return {duration: d, width: W, height: H, frames: out};
}"""


def extract_frames(path: str | Path, n: int = 8, worker=None) -> dict:
    """Khung hình (ảnh JPEG dạng data URL) rải đều trong video, dùng Google Chrome chạy ẩn."""
    from .browser import BrowserWorker
    w = worker or _media_worker()
    p = Path(path)
    ctype = "video/mp4"   # MOV/M4V thường cũng là H.264 – Chrome phát được khi gọi là mp4

    def run():
        browser = getattr(w, "_media_browser", None)
        if browser is None or not browser.is_connected():
            browser, last = None, None
            for ch in ([w.channel] if w.channel not in ("auto", "") else ["chrome", None]):
                try:
                    browser = w._pw.chromium.launch(**({"headless": True, "channel": ch} if ch else {"headless": True}))
                    break
                except Exception as e:  # noqa: BLE001
                    last = e
            if browser is None:
                raise RuntimeError(f"Không mở được Google Chrome: {last}")
            w._media_browser = browser          # giữ Chrome mở cho video sau (nhanh hơn), tự đóng khi rảnh 5 phút
        w._media_used = time.time()
        page = browser.new_page()
        try:
            page.route(f"{MEDIA_ORIGIN}/v", lambda r: r.fulfill(path=str(p), content_type=ctype))
            page.route(f"{MEDIA_ORIGIN}/", lambda r: r.fulfill(
                body="<html><body><video id='v' muted playsinline preload='auto' src='/v'></video></body></html>",
                content_type="text/html"))
            page.goto(f"{MEDIA_ORIGIN}/")
            return page.evaluate(FRAMES_JS, n)
        finally:
            try:
                page.close()
            except Exception:  # noqa: BLE001
                pass
            _schedule_close(w)
    return w.call("Xem video (chụp khung hình)", run, timeout=300)


_mw = None


def _schedule_close(w, idle: int = 300):
    """Đóng Chrome chụp khung hình khi không dùng 5 phút (chạy trên luồng của trình duyệt)."""
    def later():
        def close():
            b = getattr(w, "_media_browser", None)
            if b is not None and time.time() - getattr(w, "_media_used", 0) >= idle - 1:
                try:
                    b.close()
                except Exception:  # noqa: BLE001
                    pass
                w._media_browser = None
        try:
            w.call("Đóng Chrome chụp khung hình", close, timeout=60)
        except Exception:  # noqa: BLE001
            pass
    t = threading.Timer(idle, later)
    t.daemon = True
    t.start()


def _media_worker():
    global _mw
    if _mw is None:
        from .browser import BrowserWorker
        _mw = BrowserWorker()
    return _mw


def _up_name(path: Path) -> str:
    """OpenAI chỉ nhận vài đuôi: MOV/M4V cùng khuôn MP4 nên gửi với tên .mp4."""
    return path.stem + (".mp4" if path.suffix.lower() in (".mov", ".m4v") else path.suffix.lower())


def _multipart(fields: dict, file_field: str, path: Path) -> tuple[bytes, str]:
    b = uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{_up_name(path)}"\r\n'
                 f'Content-Type: {"video/webm" if path.suffix.lower() == ".webm" else "video/mpeg" if path.suffix.lower() in (".mpeg", ".mpg") else "video/mp4"}\r\n\r\n'.encode() + path.read_bytes() + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={b}"


def _post_raw(url: str, body: bytes, headers: dict, timeout: int = 600) -> tuple[int, dict]:
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 – URL cố định của OpenAI
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except json.JSONDecodeError:
            return e.code, {}


def script_prompt(page: dict, product_hint: str, transcript: str, original: str, meta: dict, variants: int = 0) -> str:
    style = page.get("style") or "thân thiện, gần gũi, đúng chất bán hàng online Việt Nam"
    shop = f' cho shop "{page["name"]}"' if page.get("name") else ""
    return f"""Bạn là copywriter quảng cáo Facebook{shop} bán hàng online tại Việt Nam.
Bên dưới là các khung hình chụp rải đều từ đầu đến cuối một video (thời lượng ~{round(meta.get('duration') or 0)} giây), lời thoại trong video và mô tả gốc (nếu có).
XEM KỸ các khung hình (sản phẩm, chữ trên video, cách dùng) rồi viết mô tả hay, hấp dẫn cho bài đăng kèm video THEO CẤU TRÚC AIDA:

A – Attention (Thu hút): 1 câu mở đầu thật cuốn, đánh trúng nhu cầu/nỗi đau hoặc gây tò mò (có thể dùng câu hỏi, con số, emoji).
I – Interest (Thích thú): 1–2 câu nói về điều thú vị/khác biệt của sản phẩm mà video cho thấy.
D – Desire (Khao khát): 3–5 gạch đầu dòng lợi ích cụ thể, mỗi dòng 1 emoji, chỉ nêu điểm NHÌN/NGHE THẤY trong video
    (chất liệu, kích thước, số ngăn, màu, công dụng, cảm giác khi dùng…), viết sao cho người xem muốn sở hữu.
A – Action (Hành động): 1 câu kêu gọi nhắn tin/inbox cho shop ngay để được tư vấn, chọn mẫu, đặt hàng.

Quy tắc:
- KHÔNG bịa giá, khuyến mãi, chứng nhận, cam kết không có trong video. Không ghi giá nếu video không nói.
- Viết tiếng Việt (dịch ý nếu lời thoại/mô tả gốc là tiếng Trung). Giọng văn: {style}. Tối đa ~140 từ. Không chèn link.
- KHÔNG ghi chữ "Attention/Interest/Desire/Action" hay "A-I-D-A" vào bài – chỉ viết liền mạch theo đúng thứ tự đó.
- 3–6 hashtag tiếng Việt không dấu liên quan sản phẩm.
{('- Thông tin thêm từ shop: ' + product_hint) if product_hint else ''}

Lời thoại trong video: {transcript or '(không có / không nghe được)'}
Mô tả gốc của video: {original or '(không có)'}

Chỉ trả JSON: {{"product_name": "...", "title": "tiêu đề ngắn ≤ 80 ký tự",
"aida": {{"attention": "...", "interest": "...", "desire": ["..."], "action": "..."}},
"scenes": ["Cảnh 1 (0–3s): …", "Cảnh 2: …"], "caption": "bài viết hoàn chỉnh theo AIDA để đăng", "hashtags": ["#..."]{variants_spec(variants)}}}"""


def variants_spec(n: int) -> str:
    if n <= 0:
        return ""
    return (f',\n"variants": ["{n} bài viết AIDA KHÁC cho cùng video – mỗi bài có câu mở đầu, góc nhìn và cách diễn đạt '
            f'khác hẳn bài chính và khác nhau (vd: hỏi đáp, kể chuyện, liệt kê, so sánh), vẫn đúng quy tắc trên"]')


class ChatGPTVideo:
    """Cùng giao diện với GeminiVideo: write(path, page, product_hint) → {title, caption, hashtags, ...}."""

    def __init__(self, chat: OpenAIChat | None = None, frames_fn=None, transcribe_post=None, n_frames: int = 6,
                 variants: int = 0):
        self.variants = variants
        self.chat = chat or OpenAIChat()
        self.frames_fn = frames_fn or extract_frames
        self.post = transcribe_post or _post_raw
        self.n = n_frames

    def available(self) -> bool:
        return self.chat.available()

    def transcribe(self, path: Path) -> str:
        if path.stat().st_size > MAX_AUDIO_BYTES:
            return ""                                   # quá 25MB: bỏ qua lời thoại, vẫn xem khung hình
        if path.suffix.lower() not in AUDIO_OK:
            return ""                                   # OpenAI không nhận định dạng này: chỉ xem khung hình
        last = ""
        for model in TRANSCRIBE_MODELS:
            body, ctype = _multipart({"model": model, "response_format": "json"}, "file", path)
            status, data = self.post(TRANSCRIBE_URL, body, {"Authorization": f"Bearer {self.chat.api_key}",
                                                            "Content-Type": ctype})
            if status == 200:
                return (data.get("text") or "").strip()[:2500]
            last = (data.get("error") or {}).get("message", f"HTTP {status}")
            if status not in (400, 404):
                break
        raise OpenAIError(f"Chép lời thất bại: {last}")

    def write(self, path: Path, page: dict, product_hint: str = "") -> dict:
        path = Path(path)
        notes = []
        # chụp khung hình và chép lời CÙNG LÚC (trước đây làm lần lượt)
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as ex:
            f_meta = ex.submit(self.frames_fn, path, self.n)
            f_tr = ex.submit(self.transcribe, path)
            try:
                meta = f_meta.result() or {}
            except Exception as e:  # noqa: BLE001
                meta, _ = {}, notes.append(f"không chụp được khung hình ({e})")
            try:
                transcript = f_tr.result()
            except Exception as e:  # noqa: BLE001
                transcript, _ = "", notes.append(f"không chép được lời ({e})")
                if is_billing(str(e)):
                    raise OpenAIError(str(e)) from None     # hết tiền: báo ngay để chuyển sang Gemini
        original = ""
        for ext in (".txt", ".description"):
            if path.with_suffix(ext).exists():
                original = path.with_suffix(ext).read_text(encoding="utf-8", errors="ignore").strip()[:600]
                break
        frames = meta.get("frames") or []
        if not frames and not transcript and not original:
            raise RuntimeError("ChatGPT không có gì để xem: " + "; ".join(notes))
        nvar = int(page.get("_variants", self.variants) or 0)
        content = [{"type": "text", "text": script_prompt(page, product_hint, transcript, original, meta, nvar)}]
        for f in frames:
            content.append({"type": "text", "text": f"Khung hình lúc {f['t']}s:"})
            content.append({"type": "image_url", "image_url": {"url": f["img"], "detail": "low"}})
        msg = self.chat.chat([{"role": "user", "content": content}], None, response_format={"type": "json_object"},
                             reasoning_effort="low")       # viết mô tả không cần suy nghĩ lâu → trả lời nhanh hơn
        out = ai._extract_json(msg.get("content") or "")
        if not isinstance(out, dict) or not out.get("caption"):
            raise RuntimeError("ChatGPT trả kết quả không đúng định dạng")
        out["script"] = "\n".join(out.get("scenes") or [])
        out["variants"] = [v.strip() for v in (out.get("variants") or []) if isinstance(v, str) and v.strip()][:nvar]
        out["writer"] = "ChatGPT" + (f" ({'; '.join(notes)})" if notes else "")
        return out


class AutoWriter:
    """Chọn AI viết mô tả lúc chạy. CAPTION_AI: auto (mặc định) | gemini | openai.
    auto: ChatGPT nếu có khóa OpenAI; ChatGPT hết tiền / khóa sai → tự chuyển sang Gemini (nếu có khóa) trong 30 phút,
    không chờ lỗi từng video."""

    DEAD_SEC = 1800

    def __init__(self):
        self._gpt = None
        self.gpt_dead_until = 0.0
        self.gpt_dead_why = ""

    def _gemini(self):
        if os.environ.get("GEMINI_API_KEY"):
            from .content import GeminiVideo
            return GeminiVideo()
        return None

    def pick(self):
        want = (os.environ.get("CAPTION_AI") or "auto").lower()
        if want == "gemini":
            return self._gemini()
        if os.environ.get("OPENAI_API_KEY") and (want == "openai" or time.time() >= self.gpt_dead_until):
            if self._gpt is None:
                self._gpt = ChatGPTVideo()
            return self._gpt
        return self._gemini()

    def __bool__(self):
        return self.pick() is not None

    def write(self, path, page, product_hint=""):
        w = self.pick()
        if w is None:
            raise RuntimeError(self.gpt_dead_why or "Chưa có khóa OpenAI (ChatGPT) hoặc Gemini trong Cài đặt")
        try:
            out = w.write(path, page, product_hint)
        except OpenAIError as e:
            want = (os.environ.get("CAPTION_AI") or "auto").lower()
            bad_key = "Khóa OpenAI sai" in str(e)
            if want == "openai" or not (is_billing(str(e)) or bad_key):
                raise
            self.gpt_dead_until = time.time() + self.DEAD_SEC
            self.gpt_dead_why = f"ChatGPT: {e}"
            g = self._gemini()
            if g is None:
                raise
            out = g.write(path, page, product_hint)            # viết lại ngay bằng Gemini, không bỏ video này
            if isinstance(out, dict):
                out["writer"] = "Gemini (ChatGPT hết tiền/khóa lỗi – tự chuyển)"
            return out
        if isinstance(out, dict) and w is not self._gpt and not out.get("writer"):
            out["writer"] = "Gemini"
        return out

    def probe(self) -> None:
        """Kiểm tra nhanh ChatGPT còn tiền không (1 câu hỏi rất ngắn, tốn gần như 0) – chạy khi mở bước Lịch đăng,
        nhớ kết quả 10 phút. Hết tiền / khóa lỗi → đánh dấu để dùng Gemini ngay từ video đầu."""
        want = (os.environ.get("CAPTION_AI") or "auto").lower()
        if want != "auto" or not os.environ.get("OPENAI_API_KEY") or time.time() < self.gpt_dead_until:
            return
        if time.time() - getattr(self, "_probed", 0) < 600:
            return
        self._probed = time.time()
        if self._gpt is None:
            self._gpt = ChatGPTVideo()
        try:
            self._gpt.chat.chat([{"role": "user", "content": "ok"}], None, max_completion_tokens=16, reasoning_effort="low")
        except OpenAIError as e:
            if is_billing(str(e)) or "Khóa OpenAI sai" in str(e):
                self.gpt_dead_until = time.time() + self.DEAD_SEC
                self.gpt_dead_why = f"ChatGPT: {e}"
        except Exception:  # noqa: BLE001 – mạng lỗi: để lần viết thật tự xử lý
            pass

    def status(self) -> dict:
        w = self.pick()
        return {"writer": "ChatGPT" if (w is not None and w is self._gpt) else ("Gemini" if w is not None else ""),
                "gpt_dead": time.time() < self.gpt_dead_until, "why": self.gpt_dead_why}
