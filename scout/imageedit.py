"""Chỉnh ảnh bằng ChatGPT (OpenAI Images API – /v1/images/edits) ngay trong app.

Dùng chung khóa OpenAI trong Cài đặt. Mỗi lần chỉnh chạy nền (30 giây – 3 phút), kết quả lưu vào
Ảnh/MKT-TALLC/ChatGPT/ và hiện trong app để tải về hoặc chỉnh tiếp.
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
MODELS = [m for m in [os.environ.get("SCOUT_IMAGE_MODEL", "")] if m] + [
    "gpt-image-2.5-sunburst", "gpt-image-2", "gpt-image-1.5", "chatgpt-image-latest"]
SIZES = {"auto", "1024x1024", "1024x1536", "1536x1024"}
PRESETS = [
    ("Nền trắng sạch", "Tách sản phẩm, đặt trên nền trắng tinh, ánh sáng studio mềm, giữ nguyên hình dáng, màu sắc và chi tiết sản phẩm."),
    ("Xoá chữ Trung / logo", "Xoá toàn bộ chữ tiếng Trung, logo, watermark và số điện thoại trên ảnh; phục hồi nền tự nhiên; không thay đổi sản phẩm."),
    ("Ảnh lifestyle", "Đặt sản phẩm vào bối cảnh đời thường sang trọng phù hợp (bàn gỗ, quán cà phê hoặc phòng khách sáng), ánh sáng tự nhiên, giữ nguyên sản phẩm."),
    ("Người mẫu cầm/đeo", "Tạo ảnh một người mẫu nữ Việt Nam đang đeo/cầm sản phẩm này, phong cách thời trang tự nhiên, giữ nguyên thiết kế và màu sản phẩm."),
    ("Banner khuyến mãi", "Thiết kế ảnh quảng cáo vuông cho Facebook: sản phẩm ở giữa, nền gradient hiện đại, khoảng trống phía trên để chèn chữ, không thêm chữ."),
    ("Làm nét & sáng", "Tăng độ nét, cân bằng sáng và màu cho tự nhiên, giảm nhiễu; không thay đổi bố cục và sản phẩm."),
]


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


def edit(images: list[tuple[str, bytes]], prompt: str, size: str = "auto", quality: str = "auto", n: int = 1,
         post=None, key: str | None = None) -> tuple[list[bytes], str]:
    """Trả về (danh sách ảnh PNG/JPG, tên mẫu đã dùng)."""
    key = key or os.environ.get("OPENAI_API_KEY", "")
    if not key:
        raise RuntimeError("Chưa có khóa OpenAI – vào Cài đặt → OpenAI (ChatGPT) API key")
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


class Studio:
    """Hàng việc chỉnh ảnh chạy nền + lịch sử (lưu file trên máy)."""

    def __init__(self, post=None):
        self.post = post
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

    def start(self, images: list[tuple[str, bytes]], prompt: str, size: str = "auto", quality: str = "auto", n: int = 1) -> dict:
        if not images:
            raise ValueError("Chưa có ảnh nào – dán (Ctrl+V), kéo thả hoặc chọn file ảnh")
        if not (prompt or "").strip():
            raise ValueError("Hãy gõ yêu cầu chỉnh ảnh")
        jid = uuid.uuid4().hex[:10]
        src_dir = out_dir() / "_goc"
        src_dir.mkdir(exist_ok=True)
        srcs = []
        for i, (nm, d) in enumerate(images[:16], start=1):
            p = src_dir / f"{jid}_{i}.{'png' if _ctype(nm, d) == 'image/png' else 'jpg'}"
            p.write_bytes(d)
            srcs.append(str(p))
        job = {"id": jid, "prompt": prompt.strip(), "size": size, "quality": quality, "n": n, "status": "Đang chỉnh",
               "created": fmt_vn(now_vn()), "sources": srcs, "outputs": [], "error": "", "model": ""}
        with self.lock:
            self.jobs.append(job)
            self._save()
        threading.Thread(target=self._run, args=(job, images), daemon=True).start()
        return job

    def _run(self, job: dict, images):
        try:
            outs, model = edit(images, job["prompt"], job["size"], job["quality"], job["n"], post=self.post)
            paths = []
            stamp = now_vn().strftime("%Y%m%d-%H%M%S")
            for i, data in enumerate(outs, start=1):
                ext = "png" if data[:4] == b"\x89PNG" else "jpg"
                p = out_dir() / f"{stamp}_{job['id']}_{i}.{ext}"
                p.write_bytes(data)
                paths.append(str(p))
            with self.lock:
                job.update(status="Xong", outputs=paths, model=model, done=fmt_vn(now_vn()))
                self._save()
        except Exception as e:  # noqa: BLE001
            with self.lock:
                job.update(status="Lỗi", error=str(e)[:500])
                self._save()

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
        from .sourcing1688 import out_root
        try:
            path = Path(p).resolve()
            root = out_root().resolve()
            return path if path.is_file() and root in path.parents else None
        except (OSError, ValueError):
            return None


_st: Studio | None = None


def studio() -> Studio:
    global _st
    if _st is None:
        _st = Studio()
    return _st
