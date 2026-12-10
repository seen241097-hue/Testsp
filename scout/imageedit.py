"""Chỉnh ảnh bằng AI ngay trong app: ChatGPT (OpenAI Images API) nếu có khóa OpenAI, không thì Gemini (Nano Banana).

* Mặc định giữ nguyên sản phẩm 100% – chỉ được đổi phông nền / ánh sáng / bối cảnh.
* Sau khi chỉnh, AI đối chiếu ảnh mới với ảnh gốc (màu, kiểu dáng, chi tiết, kích thước) và chấm điểm giống;
  dưới ngưỡng thì tự chỉnh lại (tối đa 2 lần) kèm danh sách điểm sai, giữ bản giống nhất.
* Kết quả lưu vào thư mục ảnh bạn chọn (mặc định Ảnh/MKT-TALLC/ChatGPT).
"""
from __future__ import annotations

import base64
import json
import os
import re
import threading
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from .util import fmt_vn, now_vn

EDIT_URL = os.environ.get("SCOUT_OPENAI_IMAGE_URL", "https://api.openai.com/v1/images/edits")
GEMINI_URL = os.environ.get("SCOUT_GEMINI_URL", "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent")
GEMINI_IMAGE_MODELS = [m for m in [os.environ.get("SCOUT_GEMINI_IMAGE_MODEL", "")] if m] + [
    "gemini-3-pro-image", "gemini-3.1-flash-image", "gemini-2.5-flash-image"]
GEMINI_VISION_MODELS = ["gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.1-flash-lite", "gemini-2.5-flash"]
ASPECT = {"1024x1024": "1:1", "1024x1536": "2:3", "1536x1024": "3:2"}
KEEP_PRODUCT = ("IMPORTANT – keep the product 100% identical to the original photo: exact same shape, silhouette, proportions "
                "and size, same colors and color tones, same material texture, stitching, hardware, straps, zippers, logos, prints "
                "and every small detail. Do not redraw, restyle, recolor, resize, crop or add/remove any part of the product. "
                "Only the background, surroundings, lighting and scene may change.")
PASS_SCORE = 90
MODELS = [m for m in [os.environ.get("SCOUT_IMAGE_MODEL", "")] if m] + [
    "gpt-image-2.5-sunburst", "gpt-image-2", "gpt-image-1.5", "chatgpt-image-latest"]
SIZES = {"auto", "1024x1024", "1024x1536", "1536x1024"}
# Mẫu yêu cầu, chia nhóm. one=True: trong nhóm chỉ chọn 1 (vd chỉ 1 kiểu nền). size: gợi ý khổ ảnh.
PRESET_GROUPS = [
    {"g": "Phông nền", "one": True, "items": [
        {"l": "Nền trắng tinh", "t": "Tách sản phẩm và đặt trên nền trắng tinh (#FFFFFF), đều màu, không bóng lem – chuẩn ảnh sàn TMĐT."},
        {"l": "Nền xám nhạt studio", "t": "Đặt sản phẩm trên nền xám nhạt trơn kiểu phòng chụp studio, chuyển sắc rất nhẹ."},
        {"l": "Nền pastel", "t": "Đặt sản phẩm trên nền một màu pastel nhẹ nhàng (hồng phấn / be / xanh mint) hợp với màu sản phẩm."},
        {"l": "Nền gradient hiện đại", "t": "Đặt sản phẩm trên nền gradient hiện đại, hài hoà với màu sản phẩm, sạch sẽ, cao cấp."},
        {"l": "Bục trưng bày", "t": "Đặt sản phẩm trên bục tròn trưng bày (podium) tối giản, nền trơn, phong cách quảng cáo mỹ phẩm/thời trang cao cấp."},
        {"l": "Mặt đá cẩm thạch", "t": "Đặt sản phẩm trên mặt bàn đá cẩm thạch trắng, nền mờ nhẹ, sang trọng."},
    ]},
    {"g": "Bối cảnh lifestyle", "one": True, "items": [
        {"l": "Quán cà phê", "t": "Đặt sản phẩm trong bối cảnh quán cà phê ấm áp, bàn gỗ, ly cà phê mờ phía sau, ánh sáng cửa sổ tự nhiên."},
        {"l": "Phòng khách sang", "t": "Đặt sản phẩm trong phòng khách hiện đại sang trọng, sofa và cây xanh mờ phía sau."},
        {"l": "Bàn trang điểm", "t": "Đặt sản phẩm trên bàn trang điểm nữ tính với gương, hoa và vài phụ kiện mờ phía sau."},
        {"l": "Đường phố", "t": "Đặt sản phẩm trong bối cảnh đường phố thành thị buổi chiều, hậu cảnh xoá phông."},
        {"l": "Văn phòng", "t": "Đặt sản phẩm trên bàn làm việc văn phòng gọn gàng, laptop và sổ tay mờ phía sau."},
        {"l": "Du lịch / biển", "t": "Đặt sản phẩm trong bối cảnh đi du lịch: bãi biển hoặc sảnh khách sạn, nắng nhẹ, hậu cảnh xoá phông."},
        {"l": "Không khí Tết / lễ", "t": "Bối cảnh trang trí mùa lễ (Tết: hoa mai, bao lì xì đỏ; hoặc Giáng sinh) phía sau, không che sản phẩm."},
    ]},
    {"g": "Người mẫu", "one": True, "items": [
        {"l": "Người mẫu đeo vai", "t": "Tạo ảnh người mẫu nữ Việt Nam trẻ đang đeo sản phẩm trên vai, trang phục hợp thời trang, khung hình nửa người."},
        {"l": "Đeo chéo dạo phố", "t": "Tạo ảnh người mẫu nữ Việt Nam đeo chéo sản phẩm khi dạo phố, dáng tự nhiên, khung hình toàn thân."},
        {"l": "Cận cảnh tay cầm", "t": "Tạo ảnh cận cảnh bàn tay nữ đang cầm sản phẩm, móng tay gọn gàng, nền xoá phông."},
    ]},
    {"g": "Dọn ảnh", "one": False, "items": [
        {"l": "Xoá chữ Trung / logo / watermark", "t": "Xoá toàn bộ chữ tiếng Trung, logo shop, watermark, số điện thoại, mã QR in đè trên ảnh; phục hồi nền tự nhiên."},
        {"l": "Xoá người / tay cầm", "t": "Xoá người và bàn tay đang cầm sản phẩm, chỉ giữ lại sản phẩm, phục hồi phần bị che một cách tự nhiên."},
        {"l": "Xoá đồ vật thừa", "t": "Xoá các đồ vật thừa, đạo cụ, nhãn giá, móc treo không thuộc sản phẩm."},
        {"l": "Xoá bụi, xước, xơ vải", "t": "Làm sạch bụi bẩn, sợi vải, vết xước nhỏ trên bề mặt sản phẩm mà không đổi chất liệu và màu."},
    ]},
    {"g": "Ánh sáng & màu", "one": False, "items": [
        {"l": "Ánh sáng studio mềm", "t": "Ánh sáng studio mềm, đều, không cháy sáng, không bóng gắt."},
        {"l": "Màu chuẩn như thật", "t": "Cân bằng trắng và màu cho đúng màu thật của sản phẩm, không ám vàng/xanh."},
        {"l": "Làm nét & sáng", "t": "Tăng độ nét, độ sáng và tương phản vừa phải, giảm nhiễu; ảnh rõ chi tiết."},
        {"l": "Bóng đổ tự nhiên", "t": "Thêm bóng đổ mềm tự nhiên dưới sản phẩm để sản phẩm có chiều sâu, không lơ lửng."},
        {"l": "Phản chiếu mặt bóng", "t": "Thêm phản chiếu mờ của sản phẩm trên mặt sàn bóng phía dưới."},
    ]},
    {"g": "Bố cục & định dạng", "one": False, "items": [
        {"l": "Ảnh chính sàn TMĐT 1:1", "t": "Ảnh vuông 1:1 kiểu ảnh chính Shopee/TikTok Shop: sản phẩm ở giữa, chiếm khoảng 80–85% khung, cân đối.", "size": "1024x1024"},
        {"l": "Ảnh dọc Reels/TikTok", "t": "Bố cục ảnh dọc cho Reels/TikTok, sản phẩm ở giữa, chừa khoảng trống phía trên và dưới.", "size": "1024x1536"},
        {"l": "Ảnh bìa ngang", "t": "Bố cục ngang làm ảnh bìa/banner, sản phẩm lệch phải, chừa khoảng trống bên trái.", "size": "1536x1024"},
        {"l": "Chừa chỗ chèn chữ", "t": "Chừa khoảng trống sạch phía trên ảnh để chèn chữ khuyến mãi sau; không tự thêm chữ."},
        {"l": "Banner khuyến mãi", "t": "Thiết kế ảnh quảng cáo bắt mắt cho Facebook: sản phẩm nổi bật ở giữa, nền hiện đại, hiệu ứng ánh sáng nhẹ, không thêm chữ."},
        {"l": "Góc chụp 3/4", "t": "Trình bày sản phẩm ở góc nghiêng 3/4 nhìn rõ mặt trước và cạnh bên (chỉ xoay góc nhìn, không đổi thiết kế)."},
    ]},
]
PRESETS = [(i["l"], i["t"]) for g in PRESET_GROUPS for i in g["items"]]       # (giữ cho bản cũ)


def out_dir() -> Path:
    from .sourcing1688 import out_root
    d = out_root() / "ChatGPT"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _multipart(fields: dict, files: list[tuple[str, str, bytes, str]]) -> tuple[bytes, str]:
    b = uuid.uuid4().hex
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()]
    for field, name, data, ctype in files:
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{field}"; filename="{name}"\r\nContent-Type: {ctype}\r\n\r\n'.encode()
                     + data + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={b}"


def _post(url: str, body: bytes, headers: dict, timeout: int = 360) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 – URL cố định của OpenAI
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except json.JSONDecodeError:
            return e.code, {"error": {"message": str(e)}}
    except (TimeoutError, OSError) as e:
        return 599, {"error": {"message": f"OpenAI trả lời quá lâu hoặc mất mạng ({e})"}}


def _ctype(name: str, data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def _post_json(url: str, body: dict, headers: dict, timeout: int = 360) -> tuple[int, dict]:
    return _post(url, json.dumps(body).encode(), {**headers, "Content-Type": "application/json"}, timeout)


def provider() -> str:
    """'openai' nếu có khóa OpenAI, không thì 'gemini' nếu có khóa Gemini, '' nếu chưa có khóa nào."""
    if os.environ.get("OPENAI_API_KEY"):
        return "openai"
    if os.environ.get("GEMINI_API_KEY"):
        return "gemini"
    return ""


def edit(images: list[tuple[str, bytes]], prompt: str, size: str = "auto", quality: str = "auto", n: int = 1,
         post=None, key: str | None = None, prov: str | None = None) -> tuple[list[bytes], str]:
    """Trả về (danh sách ảnh, tên mẫu đã dùng). prov: openai / gemini / None = tự chọn theo khóa có sẵn."""
    prov = prov or ("openai" if key else provider())
    if prov == "gemini":
        return edit_gemini(images, prompt, size, n, post=post)
    key = key or os.environ.get("OPENAI_API_KEY", "")
    if not key:
        raise RuntimeError("Chưa có khóa OpenAI hay Gemini – vào Cài đặt nhập khóa OpenAI (ChatGPT) hoặc Google Gemini")
    if not images:
        raise ValueError("Chưa có ảnh nào")
    if not (prompt or "").strip():
        raise ValueError("Hãy gõ yêu cầu chỉnh ảnh")
    post = post or _post
    files = [("image[]", f"anh{i}.{'png' if _ctype(nm, d) == 'image/png' else 'webp' if _ctype(nm, d) == 'image/webp' else 'jpg'}",
              d, _ctype(nm, d)) for i, (nm, d) in enumerate(images[:16], start=1)]
    last = ""
    for model in MODELS:
        fields = {"model": model, "prompt": prompt.strip()[:4000], "n": str(max(1, min(int(n or 1), 4)))}
        if size in SIZES and size != "auto":
            fields["size"] = size
        if quality in ("low", "medium", "high"):
            fields["quality"] = quality
        body, ctype = _multipart(fields, files)
        for attempt in range(2):
            status, data = post(EDIT_URL, body, {"Authorization": f"Bearer {key}", "Content-Type": ctype})
            if status == 200:
                out = [base64.b64decode(x["b64_json"]) for x in data.get("data") or [] if x.get("b64_json")]
                if not out:
                    raise RuntimeError("OpenAI không trả về ảnh")
                return out, model
            msg = (data.get("error") or {}).get("message", "") or f"HTTP {status}"
            last = msg
            if status in (429, 500, 502, 503, 599) and "quota" not in msg.lower() and attempt == 0:
                continue
            break
        if status in (400, 404) and re.search(r"model|not (found|exist|supported)|does not have access", last, re.I) \
                and not re.search(r"safety|moderation|content policy", last, re.I):
            continue                     # mẫu chưa mở cho tài khoản → thử mẫu khác
        if status == 401:
            raise RuntimeError("Khóa OpenAI sai hoặc đã bị thu hồi – vào Cài đặt nhập lại")
        if "quota" in last.lower() or "billing" in last.lower():
            raise RuntimeError("Tài khoản OpenAI API hết tiền – nạp thêm tại platform.openai.com → Billing")
        if re.search(r"verif", last, re.I):
            raise RuntimeError("OpenAI yêu cầu xác minh tổ chức (Verify Organization) trước khi dùng mẫu ảnh – "
                               "platform.openai.com → Settings → Organization → Verify. " + last)
        if re.search(r"safety|moderation|content policy", last, re.I):
            raise RuntimeError("OpenAI từ chối yêu cầu này vì chính sách nội dung – thử diễn đạt khác. " + last)
        raise RuntimeError(f"OpenAI báo lỗi: {last}")
    raise RuntimeError(f"Tài khoản OpenAI chưa dùng được mẫu chỉnh ảnh nào ({last})")


def _gem_err(status: int, data: dict) -> str:
    msg = (data.get("error") or {}).get("message", "") or f"HTTP {status}"
    if status in (401, 403) and "API key" in msg:
        return "Khóa Gemini sai hoặc hết hạn – vào Cài đặt nhập lại"
    if status == 429 and re.search(r"free|limit: 0|quota", msg, re.I):
        return ("Khóa Gemini đang ở gói miễn phí / hết hạn mức – mẫu tạo ảnh cần bật thanh toán (Billing) tại "
                "aistudio.google.com → Get API key → Set up billing. " + msg[:200])
    return msg


def edit_gemini(images, prompt: str, size: str = "auto", n: int = 1, post=None, key: str | None = None) -> tuple[list[bytes], str]:
    """Gemini (Nano Banana) – mỗi lần gọi trả 1 ảnh; gọi n lần."""
    key = key or os.environ.get("GEMINI_API_KEY", "")
    if not key:
        raise RuntimeError("Chưa có khóa Gemini – vào Cài đặt nhập khóa Google Gemini")
    if not images:
        raise ValueError("Chưa có ảnh nào")
    post = post or _post_json
    parts = [{"inlineData": {"mimeType": _ctype(nm, d), "data": base64.b64encode(d).decode()}} for nm, d in images[:14]]
    parts.append({"text": prompt.strip()[:4000]})
    gen = {"responseModalities": ["TEXT", "IMAGE"]}
    if size in ASPECT:
        gen["imageConfig"] = {"aspectRatio": ASPECT[size]}
    body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": gen}
    last = ""
    for model in GEMINI_IMAGE_MODELS:
        outs = []
        for _ in range(max(1, min(int(n or 1), 4))):
            status, data = 0, {}
            for attempt in range(2):
                status, data = post(GEMINI_URL.format(model=model), body, {"x-goog-api-key": key})
                if status in (500, 502, 503, 599) and attempt == 0:
                    continue
                break
            if status != 200:
                last = _gem_err(status, data)
                break
            cands = data.get("candidates") or []
            got = None
            for c in cands:
                for prt in ((c.get("content") or {}).get("parts") or []):
                    inl = prt.get("inlineData") or prt.get("inline_data")
                    if inl and inl.get("data"):
                        got = base64.b64decode(inl["data"])
                        break
                if got:
                    break
            if not got:
                why = (data.get("promptFeedback") or {}).get("blockReason") or (cands[0].get("finishReason") if cands else "")
                last = f"Gemini không trả ảnh ({why or 'không rõ lý do'})"
                if why and re.search(r"SAFETY|PROHIBITED|BLOCK", str(why)):
                    raise RuntimeError("Gemini từ chối vì chính sách nội dung – thử diễn đạt khác. " + str(why))
                break
            outs.append(got)
        if outs:
            return outs, model
        if status in (400, 404) and re.search(r"model|not found|not supported", last, re.I):
            continue
        if status in (401, 403, 429):
            raise RuntimeError(last)
    raise RuntimeError(f"Gemini chưa chỉnh được ảnh: {last}")


COMPARE_PROMPT = (
    "Ảnh 1 là ảnh GỐC của sản phẩm, ảnh 2 là ảnh ĐÃ CHỈNH. Phông nền, ánh sáng, bối cảnh ĐƯỢC PHÉP thay đổi. "
    "Hãy so sánh CHỈ riêng sản phẩm (túi) giữa 2 ảnh thật nghiêm khắc: màu sắc/tông màu, kiểu dáng, tỉ lệ & kích thước, "
    "chất liệu/vân, đường may, khoá kéo, quai, phụ kiện kim loại, logo/hoạ tiết, số ngăn, mọi chi tiết nhỏ. "
    "Chấm điểm giống nhau 0–100 (100 = sản phẩm y hệt; trừ mạnh nếu đổi màu, đổi dáng, thêm/bớt chi tiết, méo tỉ lệ). "
    'Trả về JSON: {"score": số, "differences": ["điểm khác 1", ...] (tiếng Việt, ngắn; rỗng nếu y hệt), '
    '"background_changed": true/false}')


def compare(orig: bytes, new: bytes, post=None) -> dict:
    """AI đối chiếu sản phẩm giữa ảnh gốc và ảnh mới. {"score", "differences", "model"} – score None nếu không chấm được."""
    post = post or _post_json
    gk, ok = os.environ.get("GEMINI_API_KEY", ""), os.environ.get("OPENAI_API_KEY", "")
    if gk:
        body = {"contents": [{"role": "user", "parts": [
            {"text": "Ảnh 1 (GỐC):"}, {"inlineData": {"mimeType": _ctype("a", orig), "data": base64.b64encode(orig).decode()}},
            {"text": "Ảnh 2 (ĐÃ CHỈNH):"}, {"inlineData": {"mimeType": _ctype("b", new), "data": base64.b64encode(new).decode()}},
            {"text": COMPARE_PROMPT}]}], "generationConfig": {"responseMimeType": "application/json", "temperature": 0}}
        for model in GEMINI_VISION_MODELS:
            st, data = post(GEMINI_URL.format(model=model), body, {"x-goog-api-key": gk})
            if st == 200:
                try:
                    txt = data["candidates"][0]["content"]["parts"][0]["text"]
                    return _parse_cmp(txt, model)
                except (KeyError, IndexError, TypeError):
                    continue
            if st not in (400, 404):
                break
    if ok:
        from .agents.openai_client import OpenAIChat
        try:
            u = lambda b: f"data:{_ctype('x', b)};base64,{base64.b64encode(b).decode()}"  # noqa: E731
            msg = OpenAIChat().chat([{"role": "user", "content": [
                {"type": "text", "text": "Ảnh 1 (GỐC):"}, {"type": "image_url", "image_url": {"url": u(orig)}},
                {"type": "text", "text": "Ảnh 2 (ĐÃ CHỈNH):"}, {"type": "image_url", "image_url": {"url": u(new)}},
                {"type": "text", "text": COMPARE_PROMPT}]}], None, response_format={"type": "json_object"})
            return _parse_cmp(msg.get("content") or "", "ChatGPT")
        except Exception as e:  # noqa: BLE001
            return {"score": None, "differences": [f"Không đối chiếu được: {e}"], "model": ""}
    return {"score": None, "differences": ["Chưa có khóa AI để đối chiếu"], "model": ""}


def _parse_cmp(txt: str, model: str) -> dict:
    m = re.search(r"\{.*\}", txt or "", re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except ValueError:
        d = {}
    try:
        score = max(0, min(100, int(float(d.get("score")))))
    except (TypeError, ValueError):
        score = None
    diffs = [str(x)[:160] for x in (d.get("differences") or []) if str(x).strip()][:8]
    return {"score": score, "differences": diffs, "model": model}


class Studio:
    """Hàng việc chỉnh ảnh chạy nền + lịch sử (lưu file trên máy)."""

    def __init__(self, post=None, edit_fn=None, compare_fn=None):
        self.post = post
        self._custom = post is not None or edit_fn is not None
        self.edit_fn = edit_fn or (lambda imgs, prompt, size, quality, n: edit(imgs, prompt, size, quality, n, post=self.post))
        self.compare_fn = compare_fn or compare
        self.lock = threading.Lock()
        self.jobs: list[dict] = []
        self._load()

    def _file(self) -> Path:
        from .paths import data_dir
        return data_dir() / "image_jobs.json"

    def _load(self):
        try:
            self.jobs = json.loads(self._file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.jobs = []

    def _save(self):
        try:
            self._file().write_text(json.dumps(self.jobs[-60:], ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass

    def start(self, images: list[tuple[str, bytes]], prompt: str, size: str = "auto", quality: str = "auto", n: int = 1,
              keep: bool = True, check: bool = True, separate: bool = False) -> dict:
        """separate=True: mỗi ảnh là 1 việc riêng (cùng yêu cầu) – dùng khi đổi nền nhiều ảnh sản phẩm."""
        if not images:
            raise ValueError("Chưa có ảnh nào – dán (Ctrl+V), kéo thả hoặc chọn file ảnh")
        if not (prompt or "").strip():
            raise ValueError("Hãy gõ yêu cầu chỉnh ảnh")
        if not provider() and not self._custom:
            raise ValueError("Chưa có khóa AI – vào Cài đặt nhập khóa OpenAI (ChatGPT) hoặc Google Gemini")
        groups = [[im] for im in images[:30]] if separate and len(images) > 1 else [images[:16]]
        jobs = []
        for g in groups:
            jid = uuid.uuid4().hex[:10]
            src_dir = out_dir() / "_goc"
            src_dir.mkdir(exist_ok=True)
            srcs = []
            for i, (nm, d) in enumerate(g, start=1):
                p = src_dir / f"{jid}_{i}.{'png' if _ctype(nm, d) == 'image/png' else 'jpg'}"
                p.write_bytes(d)
                srcs.append(str(p))
            job = {"id": jid, "prompt": prompt.strip(), "size": size, "quality": quality, "n": n, "status": "Đang chỉnh",
                   "created": fmt_vn(now_vn()), "sources": srcs, "outputs": [], "checks": [], "error": "", "model": "",
                   "keep": keep, "check": check, "note": ""}
            with self.lock:
                self.jobs.append(job)
                self._save()
            threading.Thread(target=self._run, args=(job, g), daemon=True).start()
            jobs.append(job)
        return {"jobs": jobs, **jobs[0]}

    def _set(self, job, **kw):
        with self.lock:
            job.update(**kw)
            self._save()

    def _run(self, job: dict, images):
        try:
            prompt = job["prompt"] + ("\n\n" + KEEP_PRODUCT if job.get("keep", True) else "")
            outs, model = self.edit_fn(images, prompt, job["size"], job["quality"], job["n"])
            checks = []
            if job.get("check", True) and images:
                orig = images[0][1]
                final = []
                for i, out in enumerate(outs):
                    self._set(job, note=f"AI đang đối chiếu ảnh {i + 1}/{len(outs)} với ảnh gốc…")
                    best, cmp_ = out, self.compare_fn(orig, out)
                    tries = 0
                    while cmp_.get("score") is not None and cmp_["score"] < PASS_SCORE and tries < 2:
                        tries += 1
                        self._set(job, note=f"Ảnh {i + 1}: sản phẩm giống {cmp_['score']}% – đang chỉnh lại lần {tries} cho giống gốc…")
                        fix = (prompt + "\n\nThe previous attempt changed the product. Fix these differences and keep the product "
                               "exactly as in the original photo: " + "; ".join(cmp_.get("differences") or []))
                        try:
                            again, _ = self.edit_fn(images, fix, job["size"], job["quality"], 1)
                        except Exception:  # noqa: BLE001
                            break
                        c2 = self.compare_fn(orig, again[0])
                        if (c2.get("score") or 0) > (cmp_.get("score") or 0):
                            best, cmp_ = again[0], c2
                    final.append(best)
                    checks.append({**cmp_, "retries": tries,
                                   "ok": cmp_.get("score") is None or cmp_["score"] >= PASS_SCORE})
                outs = final
            paths = []
            stamp = now_vn().strftime("%Y%m%d-%H%M%S")
            for i, data in enumerate(outs, start=1):
                ext = "png" if data[:4] == b"\x89PNG" else "jpg"
                p = out_dir() / f"{stamp}_{job['id']}_{i}.{ext}"
                p.write_bytes(data)
                paths.append(str(p))
            self._set(job, status="Xong", outputs=paths, checks=checks, model=model, done=fmt_vn(now_vn()), note="")
        except Exception as e:  # noqa: BLE001
            self._set(job, status="Lỗi", error=str(e)[:500], note="")

    def public(self) -> list[dict]:
        with self.lock:
            return [dict(j) for j in reversed(self.jobs[-40:])]

    def delete(self, jid: str):
        with self.lock:
            self.jobs = [j for j in self.jobs if j["id"] != jid]
            self._save()

    @staticmethod
    def safe_path(p: str) -> Path | None:
        """Chỉ cho đọc file nằm trong thư mục ảnh của app."""
        from .sourcing1688 import default_root, out_root
        try:
            path = Path(p).resolve()
            roots = {out_root().resolve(), default_root().resolve()}
            return path if path.is_file() and any(r in path.parents for r in roots) else None
        except (OSError, ValueError):
            return None


_st: Studio | None = None


def studio() -> Studio:
    global _st
    if _st is None:
        _st = Studio()
    return _st
