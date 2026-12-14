"""Tìm video TikTok / Douyin bằng HÌNH ẢNH sản phẩm.

TikTok và Douyin không có tìm-bằng-ảnh trên web, nên app làm 3 bước:
1. AI (Gemini) nhìn ảnh → tên sản phẩm + từ khóa tìm kiếm tiếng Việt (TikTok VN) và tiếng Trung (Douyin).
2. Tìm video theo các từ khóa đó (Apify, như tìm bằng từ khóa).
3. AI so ảnh bìa từng video với ảnh gốc → điểm "giống ảnh" 0–100 để xếp video đúng mẫu lên đầu.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from . import ai

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")
BATCH = 10                  # số ảnh bìa so trong 1 lần gọi AI
MAX_RANK = 80               # so tối đa 80 video


class ImageSearchError(RuntimeError):
    pass


def decode_data_url(s: str) -> tuple[bytes, str]:
    m = re.match(r"data:(image/[\w.+-]+);base64,(.+)$", (s or "").strip(), re.S)
    if not m:
        raise ImageSearchError("Ảnh không hợp lệ – chọn file ảnh JPG/PNG/WebP")
    raw = base64.b64decode(m.group(2))
    if len(raw) > 12 * 1024 * 1024:
        raise ImageSearchError("Ảnh quá lớn (tối đa 12MB)")
    return raw, m.group(1)


def shrink(raw: bytes, mime: str, side: int = 768) -> tuple[bytes, str]:
    """Thu nhỏ ảnh để gửi AI nhanh, rẻ. Không có Pillow thì gửi nguyên ảnh."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        im.thumbnail((side, side))
        b = io.BytesIO()
        im.save(b, "JPEG", quality=85)
        return b.getvalue(), "image/jpeg"
    except Exception:  # noqa: BLE001
        return raw, mime


def _gemini(parts: list, cfg: dict, max_tokens: int = 2000, transport=None):
    if transport:
        return ai._extract_json(transport(parts))
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise ImageSearchError("Tìm bằng ảnh cần khóa Gemini (miễn phí) – vào Cài đặt để nhập")
    acfg = cfg.get("ai", {})
    first = acfg.get("gemini_model", ai.GEMINI_FALLBACK_MODELS[0])
    models = [first] + [m for m in ai.GEMINI_FALLBACK_MODELS if m != first]
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": max_tokens, "temperature": 0.1}}
    last = None
    for model in models:
        try:
            data = ai._post(ai.GEMINI_URL.format(model=model), body, {"x-goog-api-key": key}, 120)
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (404, 400):
                continue
            if e.code == 429:
                raise ImageSearchError("Gemini hết lượt miễn phí trong phút/ngày – thử lại sau ít phút") from e
            continue
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = e
            continue
        cands = data.get("candidates") or []
        if cands:
            text = "".join(p.get("text", "") for p in cands[0].get("content", {}).get("parts", []))
            return ai._extract_json(text)
    raise ImageSearchError(f"Gemini không đọc được ảnh: {last}")


def _img_part(raw: bytes, mime: str) -> dict:
    return {"inline_data": {"mime_type": mime, "data": base64.b64encode(raw).decode()}}


DESCRIBE = """Bạn là chuyên viên tìm nguồn hàng. Nhìn ảnh sản phẩm và trả về JSON:
{"name_vi": "tên sản phẩm ngắn gọn tiếng Việt",
 "vi": ["2-3 từ khóa tiếng Việt người bán TikTok Việt Nam hay dùng, mỗi từ khóa 2-5 chữ, từ cụ thể đến chung"],
 "zh": ["2-3 từ khóa tiếng Trung giản thể người bán Douyin hay dùng, mỗi từ khóa 2-8 chữ Hán"],
 "features": ["3-5 đặc điểm nhìn thấy: kiểu dáng, chất liệu, màu, chi tiết riêng"]}
Từ khóa phải là loại sản phẩm (không kèm thương hiệu nếu không thấy rõ logo). Chỉ trả JSON."""


def describe(raw: bytes, mime: str, cfg: dict, hint: str = "", transport=None) -> dict:
    img, m = shrink(raw, mime)
    prompt = DESCRIBE + (f"\nGợi ý của người dùng: {hint}" if hint else "")
    out = _gemini([{"text": prompt}, _img_part(img, m)], cfg, 800, transport) or {}
    vi = [str(x).strip() for x in (out.get("vi") or []) if str(x).strip()][:3]
    zh = [str(x).strip() for x in (out.get("zh") or []) if str(x).strip()][:3]
    if not vi and not zh:
        raise ImageSearchError("AI không nhận ra sản phẩm trong ảnh – thử ảnh rõ hơn, chụp riêng sản phẩm")
    return {"name_vi": str(out.get("name_vi") or (vi[0] if vi else zh[0])), "vi": vi, "zh": zh,
            "features": [str(x) for x in (out.get("features") or [])][:6]}


def keyword_rows(desc: dict, n: int = 2) -> list[dict]:
    """Ghép cặp từ khóa Việt (TikTok) – Trung (Douyin) cho bước tìm video."""
    vi, zh = desc.get("vi") or [], desc.get("zh") or []
    rows = []
    for i in range(max(min(n, max(len(vi), len(zh))), 1)):
        rows.append({"vi": vi[i] if i < len(vi) else (vi[0] if vi else ""),
                     "zh": zh[i] if i < len(zh) else (zh[0] if zh else ""), "missing": []})
    return rows


def _fetch(url: str, platform: str) -> tuple[bytes, str] | None:
    if not url:
        return None
    ref = "https://www.douyin.com/" if platform == "douyin" else "https://www.tiktok.com/"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": ref})
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read(6 * 1024 * 1024)
            mime = (r.headers.get("Content-Type") or "image/jpeg").split(";")[0]
        if not mime.startswith("image/"):
            mime = "image/jpeg"
        return shrink(raw, mime, 384)
    except Exception:  # noqa: BLE001
        return None


RANK = """Ảnh đầu tiên là ẢNH GỐC của sản phẩm cần tìm. Các ảnh sau là ảnh bìa video, đánh số từ 0.
Chấm mỗi ảnh bìa 0–100 theo mức chắc chắn video đang bán/giới thiệu ĐÚNG MẪU sản phẩm trong ảnh gốc
(cùng kiểu dáng, chi tiết; khác màu vẫn tính là cùng mẫu): 90+ gần như chắc chắn cùng mẫu, 60–89 rất giống,
30–59 cùng loại nhưng khác mẫu, dưới 30 không liên quan. Trả JSON: [{"i": số, "score": 0-100, "why": "lý do ngắn tiếng Việt"}]"""


def rank(raw: bytes, mime: str, videos: list[dict], cfg: dict, progress=None, cancel=None, transport=None) -> dict:
    """videos: [{id, cover, platform}] → {id: {"score", "why"}} (video không tải được ảnh bìa → không có điểm)."""
    q, qm = shrink(raw, mime, 512)
    todo = videos[:MAX_RANK]
    with ThreadPoolExecutor(8) as ex:
        covers = list(ex.map(lambda v: _fetch(v.get("cover") or "", v.get("platform", "")), todo))
    have = [(v, c) for v, c in zip(todo, covers) if c]
    out: dict[str, dict] = {}
    for s in range(0, len(have), BATCH):
        if cancel is not None and cancel.is_set():
            break
        chunk = have[s:s + BATCH]
        if progress:
            progress(f"AI đang so ảnh bìa với ảnh gốc ({min(s + BATCH, len(have))}/{len(have)})…")
        parts = [{"text": RANK}, _img_part(q, qm)]
        for i, (_v, (b, m)) in enumerate(chunk):
            parts += [{"text": f"Ảnh bìa {i}:"}, _img_part(b, m)]
        try:
            res = _gemini(parts, cfg, 1500, transport) or []
        except ImageSearchError:
            if s == 0:
                raise
            break
        if isinstance(res, dict):
            res = res.get("items") or res.get("results") or []
        for r in res:
            try:
                i = int(r.get("i"))
                out[chunk[i][0]["id"]] = {"score": max(0, min(100, int(float(r.get("score") or 0)))),
                                          "why": str(r.get("why") or "")[:160]}
            except (TypeError, ValueError, IndexError, AttributeError):
                continue
    return out


def search(cfg: dict, image_data_url: str, platforms: set, log, with_retry, hint: str = "", hook=None, cancel=None,
           progress=None, n_keywords: int = 2) -> dict:
    """Toàn bộ: nhận diện → tìm video → xếp theo độ giống. Lưu vào bộ nhớ đệm như tìm bằng từ khóa."""
    from . import videosearch
    raw, mime = decode_data_url(image_data_url)
    if progress:
        progress("AI đang nhận diện sản phẩm trong ảnh…")
    desc = describe(raw, mime, cfg, hint)
    rows = keyword_rows(desc, n_keywords)
    if progress:
        progress(f"Đang tìm video: {', '.join(r['vi'] for r in rows)} / {', '.join(r['zh'] for r in rows)}")
    res = videosearch.search(cfg, desc["name_vi"], platforms, log, with_retry, hook=hook, cancel=cancel, kw_rows=rows)
    vids = res.get("videos") or []
    if vids and not (cancel is not None and cancel.is_set()):
        try:
            scores = rank(raw, mime, [{"id": v["id"], "cover": v.get("cover_url"), "platform": v.get("platform")}
                                      for v in sorted(vids, key=lambda v: -(v.get("views") or 0))],
                          cfg, progress, cancel)
        except ImageSearchError as e:
            scores = {}
            res["rank_error"] = str(e)
        for v in vids:
            if v["id"] in scores:
                v["sim"], v["sim_why"] = scores[v["id"]]["score"], scores[v["id"]]["why"]
    thumb, _ = shrink(raw, mime, 240)
    res.update(by_image=True, image=f"data:image/jpeg;base64,{base64.b64encode(thumb).decode()}", desc=desc,
               zh=" / ".join(r["zh"] for r in rows))
    videosearch.save_cache(res)
    return res
