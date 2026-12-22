"""Khung agent: ChatGPT suy nghĩ → gọi công cụ của ProductScout → đọc kết quả → lặp lại đến khi xong.

Mỗi agent có:
  * công cụ riêng (đăng video, hoặc tìm video/sản phẩm) – giới hạn an toàn nằm TRONG code công cụ, không phụ thuộc AI;
  * ghi nhớ lâu dài (quy tắc bạn dặn qua khung chat);
  * chu kỳ tự động theo lịch khi app đang mở;
  * nhật ký hoạt động + báo cáo mỗi chu kỳ vào tab AGENT trên bảng tính chung.
"""
from __future__ import annotations

import json
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..paths import data_dir
from .. import license
from ..util import fmt_vn, now_vn
from .openai_client import OpenAIChat, OpenAIError

MAX_STEPS = 16
MAX_TOOL_RESULT = 7000


@dataclass
class Tool:
    name: str
    description: str
    params: dict                       # {"ten": {"type": "string", "description": "..."}}
    fn: Callable
    required: list[str] = field(default_factory=list)

    def spec(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description,
            "parameters": {"type": "object", "properties": self.params, "required": self.required}}}


class AgentBusy(RuntimeError):
    pass


class Agent:
    id = "agent"
    name = "Agent"
    role = ""
    default_settings: dict = {}

    def __init__(self, llm: OpenAIChat | None = None, path: Path | None = None, reporter=None, user: str = ""):
        self.llm = llm or OpenAIChat()
        self.path = Path(path) if path else data_dir() / "agents" / f"{self.id}.json"
        self.reporter = reporter          # hàm ghi 1 dòng vào tab AGENT
        self.user = user
        self.lock = threading.Lock()
        self.state = {"settings": dict(self.default_settings), "notes": [], "chat": [], "activity": [],
                      "last_cycle": "", "cycles": {}, "counters": {}}
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text(encoding="utf-8"))
                self.state.update(saved)
                self.state["settings"] = {**self.default_settings, **saved.get("settings", {})}
            except (OSError, json.JSONDecodeError):
                pass
        self.running = ""
        self._tools = {t.name: t for t in self.tools() + self._memory_tools()}

    # ------------------------------------------------------------------ lưu trạng thái
    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def log(self, text: str, level: str = "OK"):
        self.state["activity"].append({"time": fmt_vn(now_vn()), "level": level, "text": text[:600]})
        self.state["activity"] = self.state["activity"][-300:]

    def count_today(self, key: str) -> int:
        today = now_vn().strftime("%Y-%m-%d")
        return int(self.state["counters"].get(f"{today}|{key}", 0))

    def bump_today(self, key: str, n: int = 1):
        today = now_vn().strftime("%Y-%m-%d")
        c = self.state["counters"]
        c[f"{today}|{key}"] = c.get(f"{today}|{key}", 0) + n
        for k in sorted(c)[:-200]:
            c.pop(k, None)

    def update_settings(self, **kw):
        for k, v in kw.items():
            if k in self.default_settings and v is not None:
                self.state["settings"][k] = v
        self.save()
        return self.state["settings"]

    # ------------------------------------------------------------------ để lớp con định nghĩa
    def tools(self) -> list[Tool]:
        return []

    def context(self) -> str:
        """Bối cảnh ngắn đưa vào lời nhắc hệ thống (cài đặt, tình trạng)."""
        return ""

    def cycle_prompt(self) -> str:
        return "Chạy một chu kỳ tự động."

    def due(self, now=None) -> str | None:
        """Trả về mã chu kỳ nếu đến giờ chạy (mỗi mã chỉ chạy 1 lần), ngược lại None."""
        return None

    def precheck(self) -> str | None:
        """Lý do bỏ qua chu kỳ mà không cần gọi AI (tiết kiệm chi phí), hoặc None."""
        return None

    # ------------------------------------------------------------------ ghi nhớ
    def _memory_tools(self) -> list[Tool]:
        def ghi_nho(noi_dung: str):
            noi_dung = (noi_dung or "").strip()
            if not noi_dung:
                return {"loi": "Nội dung trống"}
            self.state["notes"].append(noi_dung[:300])
            self.state["notes"] = self.state["notes"][-40:]
            return {"ok": True, "so_ghi_nho": len(self.state["notes"])}

        def xoa_ghi_nho(so_thu_tu: int):
            i = int(so_thu_tu) - 1
            if not 0 <= i < len(self.state["notes"]):
                return {"loi": "Không có ghi nhớ số này"}
            return {"ok": True, "da_xoa": self.state["notes"].pop(i)}
        return [
            Tool("ghi_nho", "Lưu lâu dài một quy tắc/sở thích người dùng dặn (ví dụ 'không đăng Page A sau 22h'). "
                 "Chỉ lưu khi người dùng yêu cầu nhớ hoặc đặt quy tắc lâu dài.",
                 {"noi_dung": {"type": "string"}}, ghi_nho, ["noi_dung"]),
            Tool("xoa_ghi_nho", "Xóa một ghi nhớ theo số thứ tự (bắt đầu từ 1).",
                 {"so_thu_tu": {"type": "integer"}}, xoa_ghi_nho, ["so_thu_tu"]),
        ]

    # ------------------------------------------------------------------ vòng suy nghĩ – hành động
    def _system(self, mode: str) -> str:
        notes = "\n".join(f"{i}. {n}" for i, n in enumerate(self.state["notes"], 1)) or "(chưa có)"
        return (
            f"Bạn là {self.name} trong phần mềm MKT-TALLC của một shop bán hàng online ở Việt Nam.\n{self.role}\n\n"
            "Quy tắc chung:\n"
            "- Luôn trả lời bằng tiếng Việt, ngắn gọn, rõ ràng.\n"
            "- Chỉ hành động bằng các công cụ được cấp; không bịa kết quả. Nếu công cụ báo lỗi hoặc từ chối, "
            "nói rõ lý do và đề xuất cách xử lý, KHÔNG thử lách giới hạn.\n"
            "- Tuân theo các ghi nhớ của người dùng bên dưới (ưu tiên hơn thói quen mặc định).\n"
            f"- Chế độ hiện tại: {'CHU KỲ TỰ ĐỘNG (không có người đang xem, tự quyết trong giới hạn)' if mode == 'auto' else 'TRÒ CHUYỆN với người dùng'}.\n"
            f"- Bây giờ: {fmt_vn(now_vn())} (giờ Việt Nam). Người dùng máy: {self.user or '(chưa đặt tên)'}.\n\n"
            f"Ghi nhớ của người dùng:\n{notes}\n\nTình trạng hiện tại:\n{self.context()}"
        )

    def _call_tool(self, name: str, raw_args: str) -> str:
        tool = self._tools.get(name)
        if not tool:
            return json.dumps({"loi": f"Không có công cụ {name}"}, ensure_ascii=False)
        try:
            args = json.loads(raw_args or "{}")
            res = tool.fn(**args)
            short = json.dumps(args, ensure_ascii=False)[:160]
            self.log(f"→ {name}({short})" + (f" ✗ {res.get('loi')}" if isinstance(res, dict) and res.get("loi") else " ✓"),
                     "BỎ QUA" if isinstance(res, dict) and res.get("loi") else "OK")
        except Exception as e:  # noqa: BLE001
            res = {"loi": f"{type(e).__name__}: {e}"}
            self.log(f"→ {name} lỗi: {e}", "LỖI")
        out = json.dumps(res, ensure_ascii=False, default=str)
        return out if len(out) <= MAX_TOOL_RESULT else out[:MAX_TOOL_RESULT] + "…(đã cắt bớt)"

    def _loop(self, messages: list[dict]) -> tuple[str, int]:
        specs = [t.spec() for t in self._tools.values()]
        steps = 0
        for _ in range(MAX_STEPS):
            msg = self.llm.chat(messages, specs)
            calls = msg.get("tool_calls") or []
            if not calls:
                return (msg.get("content") or "").strip(), steps
            messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
            for c in calls:
                steps += 1
                fn = c.get("function") or {}
                messages.append({"role": "tool", "tool_call_id": c.get("id"),
                                 "content": self._call_tool(fn.get("name", ""), fn.get("arguments", "{}"))})
                self.save()
        messages.append({"role": "user", "content": "Đã hết số bước cho phép. Tóm tắt ngắn những gì đã làm và việc còn dở."})
        msg = self.llm.chat(messages, None)
        return (msg.get("content") or "").strip(), steps

    def chat(self, text: str) -> str:
        if not self.lock.acquire(blocking=False):
            raise AgentBusy(f"{self.name} đang bận ({self.running}) – thử lại sau ít phút")
        try:
            self.running = "trả lời tin nhắn"
            history = [{"role": m["role"], "content": m["content"]} for m in self.state["chat"][-12:]]
            messages = [{"role": "system", "content": self._system("chat")}, *history, {"role": "user", "content": text}]
            self.state["chat"].append({"role": "user", "content": text, "time": fmt_vn(now_vn())})
            try:
                reply, steps = self._loop(messages)
            except OpenAIError as e:
                reply, steps = f"⚠️ {e}", 0
            self.state["chat"].append({"role": "assistant", "content": reply or "(không có trả lời)", "time": fmt_vn(now_vn())})
            self.state["chat"] = self.state["chat"][-60:]
            self.save()
            if steps:
                self._report("Chat", f"Yêu cầu: {text[:200]}\nKết quả: {reply[:800]}", steps)
            return reply
        finally:
            self.running = ""
            self.lock.release()

    def run_cycle(self, reason: str = "Chạy tay") -> str:
        if not self.lock.acquire(blocking=False):
            raise AgentBusy(f"{self.name} đang bận ({self.running})")
        try:
            self.running = "chu kỳ tự động"
            self.state["last_cycle"] = fmt_vn(now_vn())
            skip = self.precheck()
            if skip:
                self.log(f"Chu kỳ ({reason}): bỏ qua – {skip}", "BỎ QUA")
                self.save()
                return skip
            self.log(f"Bắt đầu chu kỳ ({reason})")
            messages = [{"role": "system", "content": self._system("auto")}, {"role": "user", "content": self.cycle_prompt()}]
            try:
                reply, steps = self._loop(messages)
                level = "OK"
            except OpenAIError as e:
                reply, steps, level = f"Không gọi được ChatGPT: {e}", 0, "LỖI"
            self.log(f"Kết thúc chu kỳ: {reply[:500]}", level)
            self.state["chat"].append({"role": "assistant", "content": f"🤖 Báo cáo chu kỳ tự động ({reason}):\n{reply}",
                                       "time": fmt_vn(now_vn())})
            self.state["chat"] = self.state["chat"][-60:]
            self.save()
            self._report("Tự động", reply, steps, error="" if level == "OK" else reply)
            return reply
        finally:
            self.running = ""
            self.lock.release()

    def _report(self, kind: str, text: str, steps: int, error: str = ""):
        if not self.reporter:
            return
        try:
            self.reporter({"ID dòng": now_vn().strftime("%Y%m%d-%H%M%S-") + self.id[:6],
                           "Thời điểm": fmt_vn(now_vn()), "Người dùng": self.user, "Agent": self.name,
                           "Loại": kind, "Kết quả": text[:3000], "Số thao tác": steps, "Lỗi": error or None})
        except Exception as e:  # noqa: BLE001
            self.log(f"Không ghi được tab AGENT: {e}", "LỖI")

    # ------------------------------------------------------------------ lịch
    def tick(self, now=None) -> bool:
        s = self.state["settings"]
        if not s.get("enabled") or not self.llm.available():
            return False
        key = self.due(now)
        if not key or key in self.state["cycles"]:
            return False
        self.state["cycles"][key] = fmt_vn(now_vn())
        for k in sorted(self.state["cycles"])[:-300]:
            self.state["cycles"].pop(k, None)
        self.save()
        try:
            self.run_cycle("Theo lịch")
        except AgentBusy:
            self.state["cycles"].pop(key, None)
        except Exception:  # noqa: BLE001
            self.log("Chu kỳ lỗi: " + traceback.format_exc(limit=2), "LỖI")
            self.save()
        return True

    def start(self, interval: int = 60):
        def loop():
            while True:
                try:
                    if license.active():
                        self.tick()
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(interval)
        threading.Thread(target=loop, daemon=True, name=f"agent-{self.id}").start()

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "settings": self.state["settings"], "notes": self.state["notes"],
                "chat": self.state["chat"][-40:], "activity": list(reversed(self.state["activity"][-80:])),
                "last_cycle": self.state["last_cycle"], "running": self.running, "ready": self.llm.available(),
                "model": self.llm.model}


def parse_times(v) -> list[str]:
    """'9:00, 20:30' → ['09:00', '20:30']"""
    items = v if isinstance(v, list) else str(v or "").replace(";", ",").split(",")
    out = []
    for t in items:
        t = str(t).strip()
        if not t:
            continue
        try:
            h, m = (t.split(":") + ["0"])[:2]
            h, m = int(h), int(m)
            if 0 <= h < 24 and 0 <= m < 60:
                out.append(f"{h:02d}:{m:02d}")
        except ValueError:
            continue
    return sorted(set(out))
