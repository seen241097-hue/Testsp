"""Trợ lý AI trong app: hỏi đáp chung, viết content / kịch bản quảng cáo, hiểu dữ liệu đăng bài của app
(tra bài lỗi, đề xuất xếp lịch…) và soạn trả lời tin nhắn khách.

- AI: Gemini (miễn phí, mặc định) hoặc ChatGPT (khóa OpenAI còn tiền). ASSIST_AI = auto | gemini | openai.
  auto: có khóa OpenAI thì ChatGPT, ChatGPT hết tiền / khóa lỗi → tự chuyển Gemini 30 phút.
- Công cụ dữ liệu chỉ ĐỌC. Việc làm thay (xếp lịch, thử lại bài lỗi) chỉ tạo ĐỀ XUẤT – người dùng bấm Xác nhận mới chạy.
- Lưu hội thoại trong assistant.json (thư mục dữ liệu của app, trên máy).
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from .agents.openai_client import OpenAIChat, OpenAIError, is_billing
from .util import fmt_vn, now_vn

GEMINI_URL = os.environ.get("SCOUT_GEMINI_URL", "https://generativelanguage.googleapis.com/v1beta") + "/models/{model}:generateContent"
GEMINI_MODELS = ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash"]
MAX_STEPS = 6

SYSTEM = """Bạn là "Trợ lý MKT-TALLC" – trợ lý AI của phòng marketing một shop bán hàng online tại Việt Nam
(chủ yếu túi xách, ví, phụ kiện; đăng Reels/video lên nhiều Fanpage Facebook, chạy quảng cáo Meta).
Luôn trả lời bằng tiếng Việt, ngắn gọn, rõ ràng, dùng gạch đầu dòng khi liệt kê.

Bạn làm được:
1. Hỏi đáp chung như ChatGPT (kiến thức, mẹo bán hàng, quảng cáo Facebook…).
2. Viết content: caption bài đăng, kịch bản video/Reels (cảnh – lời thoại – chữ trên video), tiêu đề, hook, nội dung quảng cáo.
   Không bịa giá, khuyến mãi, cam kết nếu người dùng chưa cung cấp – để chỗ trống [giá] cho họ điền.
3. Tra dữ liệu đăng bài của app bằng các công cụ (Page, nhóm trang, bài đã đăng / đã hẹn / lỗi, tin nhắn khách).
   LUÔN gọi công cụ để lấy số liệu thật, không đoán. Ngày giờ theo giờ Việt Nam.
4. Việc làm thay (xếp lịch đăng, thử lại bài lỗi): gọi công cụ de_xuat_… để tạo ĐỀ XUẤT. Đề xuất hiện thành thẻ có nút
   "Xác nhận" – nói người dùng kiểm tra rồi bấm Xác nhận. KHÔNG nói là đã làm xong khi mới chỉ đề xuất.
Hôm nay: {today}. {shop}"""


class AssistantError(RuntimeError):
    pass


# ----------------------------------------------------------------------------- AI (Gemini / ChatGPT, có gọi công cụ)
def _gemini_post(url: str, body: dict, key: str, timeout: int = 120) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 – URL cố định của Google
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except json.JSONDecodeError:
            return e.code, {"error": {"message": str(e)}}
    except (TimeoutError, OSError) as e:
        return 599, {"error": {"message": f"Gemini trả lời quá lâu hoặc mất mạng ({e})"}}


class LLM:
    """Một lượt hỏi AI với lịch sử dạng chung:
    {"role":"user","text"} · {"role":"assistant","text","calls":[{"id","name","args"}],"raw":...} ·
    {"role":"tool","call_id","name","result"}"""

    DEAD_SEC = 1800

    def __init__(self, gemini_post=None, openai_chat: OpenAIChat | None = None, sleep=time.sleep):
        self.gpost = gemini_post or _gemini_post
        self.oai = openai_chat or OpenAIChat()
        self.sleep = sleep
        self.gpt_dead_until = 0.0
        self.gpt_dead_why = ""
        self.gmodel = ""

    def provider(self) -> str:
        want = (os.environ.get("ASSIST_AI") or os.environ.get("CAPTION_AI") or "auto").lower()
        has_o, has_g = bool(os.environ.get("OPENAI_API_KEY")), bool(os.environ.get("GEMINI_API_KEY"))
        if want == "gemini":
            return "gemini" if has_g else ""
        if want == "openai":
            return "openai" if has_o else ""
        if has_o and time.time() >= self.gpt_dead_until:
            return "openai"
        return "gemini" if has_g else ""

    def label(self) -> str:
        p = self.provider()
        return {"openai": "ChatGPT", "gemini": "Gemini"}.get(p, "") + (" (ChatGPT hết tiền – đang dùng Gemini)"
                                                                       if p == "gemini" and time.time() < self.gpt_dead_until else "")

    def turn(self, system: str, msgs: list[dict], tools: list[dict]) -> dict:
        p = self.provider()
        if not p:
            raise AssistantError("Chưa có khóa AI – vào Cài đặt nhập khóa Gemini (miễn phí) hoặc OpenAI")
        if p == "openai":
            try:
                return self._openai(system, msgs, tools)
            except OpenAIError as e:
                if (os.environ.get("ASSIST_AI") or os.environ.get("CAPTION_AI") or "auto").lower() == "openai" or not (
                        is_billing(str(e)) or "Khóa OpenAI sai" in str(e)) or not os.environ.get("GEMINI_API_KEY"):
                    raise AssistantError(str(e)) from None
                self.gpt_dead_until, self.gpt_dead_why = time.time() + self.DEAD_SEC, str(e)
        return self._gemini(system, msgs, tools)

    # -- ChatGPT
    def _openai(self, system, msgs, tools):
        out = [{"role": "system", "content": system}]
        for m in msgs:
            if m["role"] == "user":
                out.append({"role": "user", "content": m.get("text", "")})
            elif m["role"] == "assistant":
                x = {"role": "assistant", "content": m.get("text") or ""}
                if m.get("calls"):
                    x["tool_calls"] = [{"id": c["id"], "type": "function",
                                        "function": {"name": c["name"], "arguments": json.dumps(c.get("args") or {}, ensure_ascii=False)}}
                                       for c in m["calls"]]
                out.append(x)
            elif m["role"] == "tool":
                out.append({"role": "tool", "tool_call_id": m["call_id"], "content": json.dumps(m["result"], ensure_ascii=False)[:12000]})
        spec = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                  "parameters": t["parameters"]}} for t in tools]
        msg = self.oai.chat(out, spec or None, reasoning_effort="low")
        calls = []
        for c in msg.get("tool_calls") or []:
            try:
                args = json.loads((c.get("function") or {}).get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append({"id": c.get("id") or uuid.uuid4().hex[:8], "name": (c.get("function") or {}).get("name", ""), "args": args})
        return {"text": msg.get("content") or "", "calls": calls, "by": "ChatGPT"}

    # -- Gemini
    def _gemini(self, system, msgs, tools):
        key = os.environ.get("GEMINI_API_KEY", "")
        if not key:
            raise AssistantError("Chưa có khóa Gemini – vào Cài đặt nhập Google Gemini API key (miễn phí)")
        contents = []
        for m in msgs:
            if m["role"] == "user":
                contents.append({"role": "user", "parts": [{"text": m.get("text", "")}]})
            elif m["role"] == "assistant":
                parts = m.get("raw") if m.get("by") == "Gemini" and m.get("raw") else None
                if not parts:
                    parts = ([{"text": m["text"]}] if m.get("text") else []) + [
                        {"functionCall": {"name": c["name"], "args": c.get("args") or {}}} for c in m.get("calls") or []]
                contents.append({"role": "model", "parts": parts or [{"text": " "}]})
            elif m["role"] == "tool":
                part = {"functionResponse": {"name": m["name"], "response": {"result": m["result"]}}}
                if contents and contents[-1]["role"] == "user" and "functionResponse" in contents[-1]["parts"][0]:
                    contents[-1]["parts"].append(part)            # nhiều kết quả công cụ cùng lượt → gộp 1 tin
                else:
                    contents.append({"role": "user", "parts": [part]})
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
                "generationConfig": {"temperature": 0.6}}
        if tools:
            body["tools"] = [{"functionDeclarations": [{"name": t["name"], "description": t["description"],
                                                        "parameters": t["parameters"]} for t in tools]}]
        models = ([self.gmodel] if self.gmodel else []) + [m for m in GEMINI_MODELS if m != self.gmodel]
        if os.environ.get("SCOUT_GEMINI_CHAT_MODEL"):
            models.insert(0, os.environ["SCOUT_GEMINI_CHAT_MODEL"])
        last, st, busy = "", 0, False
        for model in models:
            for attempt in range(3):
                st, data = self.gpost(GEMINI_URL.format(model=model), body, key)
                if st == 200:
                    if not busy:                                 # chỉ nhớ khi bản trước không dùng được, không phải vì đang quá tải
                        self.gmodel = model
                    cand = (data.get("candidates") or [{}])[0]
                    parts = (cand.get("content") or {}).get("parts") or []
                    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                    calls = [{"id": uuid.uuid4().hex[:8], "name": p["functionCall"].get("name", ""),
                              "args": p["functionCall"].get("args") or {}} for p in parts if p.get("functionCall")]
                    if not text and not calls and cand.get("finishReason") in ("SAFETY", "PROHIBITED_CONTENT"):
                        text = "Gemini không trả lời câu này vì chính sách nội dung – thử diễn đạt khác."
                    return {"text": text, "calls": calls, "by": "Gemini", "raw": parts}
                msg = (data.get("error") or {}).get("message", "") or f"HTTP {st}"
                last = msg
                if st == 400 and "API key" in msg:
                    raise AssistantError("Khóa Gemini sai – vào Cài đặt nhập lại")
                if st in (429, 500, 503) and attempt < 2:        # quá lâu (599) thì chờ thêm cũng vậy → đổi bản khác luôn
                    self.sleep(4 * (attempt + 1))
                    continue
                break
            if st in (400, 404) and re.search(r"model|not found|not supported", last, re.I):
                continue
            if st in (429, 500, 503, 599):                       # bản này quá tải/hết lượt → thử bản Gemini khác
                busy = True
                continue
            raise AssistantError(f"Gemini lỗi: {last[:300]}")
        if st == 429:
            raise AssistantError("Gemini miễn phí đang hết lượt (giới hạn mỗi phút/ngày) – đợi 1 phút rồi hỏi lại. " + last[:120])
        raise AssistantError(f"Gemini lỗi: {last[:300]}")


# ----------------------------------------------------------------------------- công cụ dữ liệu
def _day(s: str | None, default: int = 0) -> str:
    s = (s or "").strip().lower()
    base = now_vn()
    words = {"hôm nay": 0, "hom nay": 0, "today": 0, "hôm qua": -1, "hom qua": -1, "yesterday": -1,
             "ngày mai": 1, "ngay mai": 1, "mai": 1, "tomorrow": 1, "hôm kia": -2}
    if s in words:
        return (base + timedelta(days=words[s])).strftime("%Y-%m-%d")
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", s)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.match(r"^(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?$", s)
    if m:
        y = int(m.group(3) or base.year)
        y = y + 2000 if y < 100 else y
        return f"{y:04d}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    return (base + timedelta(days=default)).strftime("%Y-%m-%d")


def _when(q: dict) -> str:
    return q.get("scheduled_at") or q.get("posted_at") or q.get("created") or ""


class Tools:
    """Công cụ AI dùng để đọc dữ liệu app + tạo đề xuất. store/poster/inbox lấy lười (khi gọi)."""

    def __init__(self, store_fn, poster_fn, inbox_fn=None):
        self.store_fn, self.poster_fn, self.inbox_fn = store_fn, poster_fn, inbox_fn
        self.pending: dict[str, dict] = {}

    # ---- khai báo cho AI
    def specs(self) -> list[dict]:
        S = lambda d: {"type": "string", "description": d}  # noqa: E731
        I = lambda d: {"type": "integer", "description": d}  # noqa: E731
        obj = lambda props, req=None: {"type": "object", "properties": props, **({"required": req} if req else {})}  # noqa: E731
        return [
            {"name": "tong_quan_ngay", "description": "Tổng quan đăng bài 1 ngày: số bài đã đăng, đã hẹn, lỗi, chờ; Page nào lỗi, Page nào chưa có bài.",
             "parameters": obj({"ngay": S("Ngày: 'hôm nay', 'hôm qua', 'ngày mai', 'dd/mm' hoặc 'yyyy-mm-dd'")})},
            {"name": "danh_sach_bai", "description": "Liệt kê bài đăng theo bộ lọc (trạng thái, khoảng ngày, tên Page).",
             "parameters": obj({"trang_thai": S("loi | da_dang | da_hen | cho | tat_ca"), "tu_ngay": S("ngày bắt đầu"),
                                "den_ngay": S("ngày kết thúc"), "ten_page": S("một phần tên Page"), "gioi_han": I("tối đa, mặc định 30")})},
            {"name": "danh_sach_page", "description": "Danh sách Page (tên, nhóm, cách đăng, thư mục video, số video mới còn dùng được).",
             "parameters": obj({"nhom": S("tên nhóm trang để lọc"), "tu_khoa": S("một phần tên Page")})},
            {"name": "danh_sach_nhom", "description": "Các nhóm trang và số Page mỗi nhóm.", "parameters": obj({})},
            {"name": "de_xuat_xep_lich", "description": "Tạo ĐỀ XUẤT xếp lịch / đăng video mới cho Page hoặc nhóm trang (người dùng bấm Xác nhận mới chạy). "
             "Mỗi Page lấy N video mới; 1 khung giờ = mọi video cùng giờ, nhiều khung = mỗi khung 1 video.",
             "parameters": obj({"nhom": S("tên nhóm trang (ví dụ 'chạy ads')"), "pages": S("tên các Page, cách nhau dấu phẩy (nếu không dùng nhóm)"),
                                "so_video_moi_page": I("số video mỗi Page, mặc định 1"), "ngay": S("ngày bắt đầu, mặc định hôm nay"),
                                "khung_gio": S("các giờ HH:MM cách nhau dấu phẩy, ví dụ '11:30,19:00'. Bỏ trống = đăng ngay"),
                                "thu_tu": S("so_le (mặc định) | het_page")})},
            {"name": "de_xuat_thu_lai_bai_loi", "description": "Tạo ĐỀ XUẤT thử lại các bài đăng lỗi (theo ngày / tên Page).",
             "parameters": obj({"ngay": S("ngày của bài lỗi, bỏ trống = mọi bài lỗi"), "ten_page": S("lọc theo tên Page")})},
            {"name": "tin_nhan_chua_tra_loi", "description": "Tin nhắn khách trên Page chưa được trả lời (đọc từ Facebook).",
             "parameters": obj({"ten_page": S("tên Page cần xem")}, ["ten_page"])},
        ]

    def run(self, name: str, args: dict) -> dict:
        fn = getattr(self, "t_" + name, None)
        if fn is None:
            return {"loi": f"Không có công cụ {name}"}
        try:
            return fn(**{k: v for k, v in (args or {}).items() if v not in (None, "")})
        except TypeError as e:
            return {"loi": f"Tham số không đúng: {e}"}
        except Exception as e:  # noqa: BLE001
            return {"loi": str(e)[:300]}

    # ---- helpers
    def _pages(self, nhom: str = "", tu_khoa: str = "", names: str = "") -> list[dict]:
        st = self.store_fn()
        pages = list(st.data["pages"].values())
        if nhom:
            k = nhom.strip().casefold()
            pages = [p for p in pages if k in (p.get("group") or "").casefold()]
        if tu_khoa:
            k = tu_khoa.strip().casefold()
            pages = [p for p in pages if k in (p.get("name") or "").casefold()]
        if names:
            want = [x.strip().casefold() for x in re.split(r"[,;\n]", names) if x.strip()]
            pages = [p for p in pages if any(w in (p.get("name") or "").casefold() for w in want)]
        return pages

    @staticmethod
    def _brief(q: dict, pages: dict) -> dict:
        return {"page": (pages.get(q["page_id"]) or {}).get("name", ""), "file": q.get("file"), "trang_thai": q.get("status"),
                "gio": _when(q), "loi": (q.get("error") or "")[:160], "link": q.get("url") or "", "id": q["id"]}

    # ---- công cụ
    def t_tong_quan_ngay(self, ngay: str = "") -> dict:
        st = self.store_fn()
        d = _day(ngay)
        pages = st.data["pages"]
        items = [q for q in st.data["queue"] if _when(q).startswith(d)]
        by = {}
        for q in items:
            by[q["status"]] = by.get(q["status"], 0) + 1
        err_pages = sorted({(pages.get(q["page_id"]) or {}).get("name", "") for q in items if q["status"] == "Lỗi"})
        has = {q["page_id"] for q in items}
        none = [p.get("name") for pid, p in pages.items() if pid not in has and p.get("rights_ok")][:40]
        return {"ngay": d, "tong_bai": len(items), "theo_trang_thai": by, "page_co_bai_loi": err_pages,
                "bai_loi": [self._brief(q, pages) for q in items if q["status"] == "Lỗi"][:20],
                "page_chua_co_bai": none, "so_page": len(pages)}

    def t_danh_sach_bai(self, trang_thai: str = "tat_ca", tu_ngay: str = "", den_ngay: str = "", ten_page: str = "",
                        gioi_han: int = 30) -> dict:
        st = self.store_fn()
        pages = st.data["pages"]
        smap = {"loi": "Lỗi", "da_dang": "Đã đăng", "da_hen": "Đã hẹn trên Facebook", "cho": "Đã duyệt – chờ đăng"}
        want = smap.get(trang_thai)
        a = _day(tu_ngay) if tu_ngay else ""
        b = _day(den_ngay) if den_ngay else (a or "")
        k = ten_page.casefold()
        rows = []
        for q in st.data["queue"]:
            w = _when(q)[:10]
            if want and q["status"] != want:
                continue
            if a and w < a or b and w > b:
                continue
            if k and k not in (pages.get(q["page_id"]) or {}).get("name", "").casefold():
                continue
            rows.append(q)
        rows.sort(key=_when, reverse=True)
        return {"so_bai": len(rows), "bai": [self._brief(q, pages) for q in rows[:max(1, min(int(gioi_han or 30), 80))]]}

    def t_danh_sach_page(self, nhom: str = "", tu_khoa: str = "") -> dict:
        st = self.store_fn()
        out = []
        for p in self._pages(nhom, tu_khoa)[:80]:
            try:
                left = st.video_stats(p["id"], 0)["left"]
            except Exception:  # noqa: BLE001
                left = None
            out.append({"ten": p.get("name"), "nhom": p.get("group") or "", "cach_dang": p.get("method"),
                        "loai_bai": p.get("post_type") or "reel", "video_moi": left, "thu_muc": p.get("folder") or ""})
        return {"so_page": len(out), "pages": out}

    def t_danh_sach_nhom(self) -> dict:
        st = self.store_fn()
        g = {}
        for p in st.data["pages"].values():
            if p.get("group"):
                g[p["group"]] = g.get(p["group"], 0) + 1
        return {"nhom": [{"ten": k, "so_page": v} for k, v in sorted(g.items())]}

    def t_de_xuat_xep_lich(self, nhom: str = "", pages: str = "", so_video_moi_page: int = 1, ngay: str = "",
                           khung_gio: str = "", thu_tu: str = "so_le") -> dict:
        ps = self._pages(nhom=nhom) if nhom else self._pages(names=pages)
        if not ps:
            return {"loi": "Không tìm thấy Page/nhóm nào khớp – gọi danh_sach_nhom hoặc danh_sach_page để xem tên đúng"}
        times = [t for t in re.findall(r"\b(\d{1,2})[:hH](\d{2})?\b", khung_gio or "")]
        times = [f"{int(h):02d}:{int(m or 0):02d}" for h, m in times if int(h) < 24]
        mode = "sched" if times else "now"
        per = max(1, min(int(so_video_moi_page or 1), 20))
        pv = self.poster_fn().plan_preview([p["id"] for p in ps], per, mode, _day(ngay), times,
                                           "page" if thu_tu in ("het_page", "page") else "round")
        if not pv["total"]:
            return {"loi": "Không có video mới nào để xếp", "canh_bao": pv["warnings"][:10]}
        aid = uuid.uuid4().hex[:10]
        items = [{"page_id": v["page_id"], "path": v["path"], "at": v["at"], "seq": v["seq"]} for p in pv["pages"] for v in p["videos"]]
        self.pending[aid] = {"kind": "plan", "mode": mode, "items": items, "created": time.time()}
        card = {"id": aid, "kind": "plan", "title": (f"Xếp lịch {pv['total']} Reels" if mode == "sched" else f"Đăng ngay {pv['total']} Reels"),
                "lines": [f"{p['name']}: " + ", ".join((v["at"][11:16] + " " + v["at"][8:10] + "/" + v["at"][5:7]) if v["at"] else v["file"]
                                                       for v in p["videos"]) for p in pv["pages"] if p["videos"]][:30],
                "warnings": pv["warnings"][:10]}
        return {"de_xuat": card, "ghi_chu": "Đã tạo đề xuất – người dùng cần bấm Xác nhận trên thẻ để chạy."}

    def t_de_xuat_thu_lai_bai_loi(self, ngay: str = "", ten_page: str = "") -> dict:
        st = self.store_fn()
        pages = st.data["pages"]
        d = _day(ngay) if ngay else ""
        k = ten_page.casefold()
        errs = [q for q in st.data["queue"] if q["status"] == "Lỗi" and (not d or _when(q).startswith(d))
                and (not k or k in (pages.get(q["page_id"]) or {}).get("name", "").casefold())]
        if not errs:
            return {"ket_qua": "Không có bài lỗi nào khớp"}
        aid = uuid.uuid4().hex[:10]
        self.pending[aid] = {"kind": "retry", "ids": [q["id"] for q in errs], "created": time.time()}
        card = {"id": aid, "kind": "retry", "title": f"Thử lại {len(errs)} bài lỗi",
                "lines": [f"{(pages.get(q['page_id']) or {}).get('name', '')} · {q['file']} – {(q.get('error') or '')[:80]}" for q in errs[:30]],
                "warnings": []}
        return {"de_xuat": card, "ghi_chu": "Đã tạo đề xuất – người dùng cần bấm Xác nhận trên thẻ để chạy."}

    def t_tin_nhan_chua_tra_loi(self, ten_page: str) -> dict:
        if not self.inbox_fn:
            return {"loi": "Chưa bật mục Tin nhắn khách"}
        ps = self._pages(tu_khoa=ten_page)
        if not ps:
            return {"loi": f"Không thấy Page '{ten_page}'"}
        convs = self.inbox_fn().conversations(ps[0]["id"])
        todo = [c for c in convs if c["messages"] and not c["messages"][-1]["from_page"]]
        return {"page": ps[0].get("name"), "chua_tra_loi": len(todo),
                "tin": [{"khach": c["name"], "tin_cuoi": c["messages"][-1]["text"][:200], "luc": c["messages"][-1]["at"]} for c in todo[:15]]}

    # ---- xác nhận đề xuất
    def confirm(self, aid: str) -> dict:
        act = self.pending.pop(aid, None)
        if not act or time.time() - act["created"] > 3600:
            raise AssistantError("Đề xuất đã hết hạn hoặc đã chạy – hỏi lại trợ lý để tạo đề xuất mới")
        p = self.poster_fn()
        if act["kind"] == "plan":
            threading.Thread(target=p.plan_commit, args=(act["items"], act["mode"], None, "", True), daemon=True,
                             name="assistant-plan").start()
            return {"ok": True, "msg": f"Đang {'xếp lịch' if act['mode'] == 'sched' else 'đăng'} {len(act['items'])} bài – xem ở Tiến trình"}
        if act["kind"] == "retry":
            r = p.sched_action(act["ids"], "retry")
            return {"ok": True, "msg": f"Đã đưa {r['done']} bài lỗi vào hàng đăng lại"}
        raise AssistantError("Đề xuất không hợp lệ")


# ----------------------------------------------------------------------------- hội thoại
class Assistant:
    def __init__(self, path: Path, llm: LLM | None = None, tools: Tools | None = None):
        self.path = Path(path)
        self.llm = llm or LLM()
        self.tools = tools
        self.lock = threading.RLock()
        self.data = {"threads": [], "shop": ""}
        try:
            self.data.update(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            pass

    def save(self):
        with self.lock:
            self.data["threads"] = self.data["threads"][-60:]
            try:
                self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            except OSError:
                pass

    def _thread(self, tid: str, user: str) -> dict:
        for t in self.data["threads"]:
            if t["id"] == tid:
                return t
        t = {"id": uuid.uuid4().hex[:10], "title": "", "user": user, "created": fmt_vn(now_vn()), "updated": "", "msgs": []}
        self.data["threads"].append(t)
        return t

    def threads(self, user: str = "") -> list[dict]:
        return [{"id": t["id"], "title": t.get("title") or "Cuộc trò chuyện mới", "updated": t.get("updated") or t["created"]}
                for t in reversed(self.data["threads"]) if not user or t.get("user", "") in ("", user)]

    def get(self, tid: str) -> dict | None:
        t = next((t for t in self.data["threads"] if t["id"] == tid), None)
        if not t:
            return None
        return {"id": t["id"], "title": t.get("title", ""), "msgs": self.public_msgs(t["msgs"])}

    @staticmethod
    def public_msgs(msgs: list[dict]) -> list[dict]:
        out = []
        for m in msgs:
            if m["role"] == "user":
                out.append({"role": "user", "text": m["text"], "at": m.get("at", "")})
            elif m["role"] == "assistant" and (m.get("text") or "").strip():
                out.append({"role": "assistant", "text": m["text"], "by": m.get("by", ""), "at": m.get("at", "")})
            elif m["role"] == "tool" and isinstance(m.get("result"), dict) and m["result"].get("de_xuat"):
                out.append({"role": "card", "card": m["result"]["de_xuat"]})
        return out

    def delete(self, tid: str):
        with self.lock:
            self.data["threads"] = [t for t in self.data["threads"] if t["id"] != tid]
            self.save()

    def set_shop(self, text: str):
        with self.lock:
            self.data["shop"] = (text or "")[:4000]
            self.save()

    def system(self) -> str:
        shop = self.data.get("shop") or ""
        return SYSTEM.format(today=now_vn().strftime("%A %d/%m/%Y %H:%M"),
                             shop=("Thông tin shop do người dùng cung cấp:\n" + shop) if shop else "")

    def ask(self, tid: str, text: str, user: str = "") -> dict:
        text = (text or "").strip()
        if not text:
            raise AssistantError("Nhập câu hỏi")
        with self.lock:
            t = self._thread(tid, user)
            if not t.get("title"):
                t["title"] = text[:60]
            t["msgs"].append({"role": "user", "text": text, "at": fmt_vn(now_vn())})
            start = len(t["msgs"])
        hist = [m for m in t["msgs"][-40:]]
        while hist and hist[0]["role"] == "tool":
            hist.pop(0)
        specs = self.tools.specs() if self.tools else []
        new: list[dict] = []
        for _ in range(MAX_STEPS):
            r = self.llm.turn(self.system(), hist + new, specs)
            am = {"role": "assistant", "text": r.get("text") or "", "calls": r.get("calls") or [], "by": r.get("by", ""),
                  "at": fmt_vn(now_vn())}
            if r.get("raw") is not None:
                am["raw"] = r["raw"]
            new.append(am)
            if not am["calls"]:
                break
            for c in am["calls"]:
                res = self.tools.run(c["name"], c.get("args") or {}) if self.tools else {"loi": "không có công cụ"}
                new.append({"role": "tool", "call_id": c["id"], "name": c["name"], "result": res})
        else:
            new.append({"role": "assistant", "text": "Mình đã tra nhiều bước nhưng chưa xong – hãy hỏi cụ thể hơn.",
                        "calls": [], "by": "", "at": fmt_vn(now_vn())})
        with self.lock:
            t["msgs"].extend(new)
            t["msgs"] = t["msgs"][-80:]
            t["updated"] = fmt_vn(now_vn())
            self.save()
        return {"id": t["id"], "title": t["title"], "new": self.public_msgs(new), "by": self.llm.label()}

    def draft_reply(self, convo: dict, page_name: str, kb: str = "") -> str:
        """Soạn 1 tin trả lời khách (không dùng công cụ). Không bịa giá/chính sách ngoài thông tin shop."""
        lines = [f"{'Shop' if m['from_page'] else 'Khách'}: {m['text']}" for m in convo.get("messages", [])[-8:] if m.get("text")]
        prompt = (f"Bạn là nhân viên chăm sóc khách hàng của Fanpage \"{page_name}\" (shop bán hàng online). "
                  "Viết 1 tin nhắn trả lời khách bằng tiếng Việt: lịch sự, thân thiện, ngắn (1–4 câu), xưng 'shop', gọi khách là 'bạn' "
                  "(hoặc anh/chị nếu khách xưng vậy). Trả lời đúng câu hỏi cuối của khách. "
                  "KHÔNG bịa giá, khuyến mãi, phí ship, chính sách nếu không có trong thông tin shop – khi thiếu thông tin thì hỏi lại "
                  "khách nhu cầu (màu, mẫu, số lượng, địa chỉ) hoặc nói shop sẽ báo giá ngay. Chỉ trả về nội dung tin nhắn.\n\n"
                  f"Thông tin shop:\n{(kb or self.data.get('shop') or '(chưa có)')[:3000]}\n\nĐoạn chat gần nhất:\n" + "\n".join(lines))
        r = self.llm.turn("Bạn viết tin nhắn chăm sóc khách hàng.", [{"role": "user", "text": prompt}], [])
        return (r.get("text") or "").strip().strip('"')[:1900]


_inst: Assistant | None = None


def assistant() -> Assistant:
    global _inst
    if _inst is None:
        from .paths import data_dir
        from .facebook import service as fbs
        _inst = Assistant(data_dir() / "assistant.json",
                          tools=Tools(fbs.store, fbs.poster, lambda: __import__("scout.inbox", fromlist=["inbox"]).inbox()))
    return _inst
