"""Tin nhắn khách trên Page (Messenger): đọc hộp thư, AI soạn trả lời, người dùng sửa rồi bấm Gửi.
Tự trả lời bằng AI: TẮT mặc định, bật riêng từng Page. Khi bật, app kiểm tra mỗi 3 phút: tin cuối là của khách,
trong 24 giờ, chưa xử lý → AI soạn theo "Thông tin shop" của Page rồi gửi; mỗi khách tối đa 3 tin tự động/ngày,
khách hỏi giá/đặt hàng mà thông tin shop chưa có giá thì AI hỏi lại nhu cầu, không bịa giá.
Dữ liệu: inbox.json trong thư mục dữ liệu của app (cài đặt từng Page, nhật ký gửi)."""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import license
from .util import fmt_vn, now_vn

AUTO_EVERY = 180
AUTO_MAX_PER_CUSTOMER_DAY = 3


class InboxError(RuntimeError):
    pass


def _parse(ts: str):
    try:
        return datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


class Inbox:
    def __init__(self, path: Path, store_fn, browser_fn, assistant_fn, sleep=time.sleep):
        self.path = Path(path)
        self.store_fn, self.browser_fn, self.assistant_fn = store_fn, browser_fn, assistant_fn
        self.sleep = sleep
        self.lock = threading.RLock()
        self.data = {"pages": {}, "log": [], "handled": {}, "auto_count": {}}
        try:
            self.data.update(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            pass
        self.cache: dict[str, tuple[float, list]] = {}
        self._started = False

    def save(self):
        with self.lock:
            self.data["log"] = self.data["log"][-300:]
            if len(self.data["handled"]) > 3000:
                self.data["handled"] = dict(list(self.data["handled"].items())[-2000:])
            try:
                self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            except OSError:
                pass

    # ---- cài đặt từng Page
    def page_cfg(self, page_id: str) -> dict:
        return {"auto": False, "kb": "", **(self.data["pages"].get(page_id) or {})}

    def set_page(self, page_id: str, **kw) -> dict:
        with self.lock:
            cur = self.data["pages"].setdefault(page_id, {})
            if "auto" in kw:
                cur["auto"] = bool(kw["auto"])
            if "kb" in kw:
                cur["kb"] = str(kw["kb"] or "")[:4000]
            self.save()
        return self.page_cfg(page_id)

    def _acc(self, page_id: str) -> tuple[dict, str]:
        st = self.store_fn()
        page = st.data["pages"].get(page_id)
        if not page:
            raise InboxError("Không thấy Page")
        acc = st.data["accounts"].get(page.get("browser_account") or "") or {}
        if not acc:
            raise InboxError("Page chưa gắn tài khoản Facebook trình duyệt (vào Acc FB để thêm)")
        return page, acc.get("browser_key") or f"fb_{acc['id']}"

    # ---- đọc / soạn / gửi
    def conversations(self, page_id: str, fresh: bool = False) -> list[dict]:
        c = self.cache.get(page_id)
        if c and not fresh and time.time() - c[0] < 60:
            return c[1]
        page, key = self._acc(page_id)
        convs = self.browser_fn().fb_inbox(key, page_id, 25, page_token=self.store_fn().page_token(page_id) or "")
        self.cache[page_id] = (time.time(), convs)
        return convs

    def draft(self, page_id: str, conv_id: str) -> str:
        page = self.store_fn().data["pages"].get(page_id) or {}
        conv = next((c for c in self.conversations(page_id) if c["id"] == conv_id), None)
        if not conv:
            raise InboxError("Không thấy cuộc trò chuyện – bấm Làm mới")
        return self.assistant_fn().draft_reply(conv, page.get("name", ""), self.page_cfg(page_id).get("kb") or "")

    def send(self, page_id: str, psid: str, text: str, by: str = "", auto: bool = False, conv_id: str = "") -> dict:
        text = (text or "").strip()
        if not text or not psid:
            raise InboxError("Thiếu nội dung hoặc người nhận")
        page, key = self._acc(page_id)
        res = self.browser_fn().fb_send_message(key, page_id, psid, text, page_token=self.store_fn().page_token(page_id) or "")
        with self.lock:
            self.data["log"].append({"at": fmt_vn(now_vn()), "page": page.get("name", ""), "page_id": page_id, "psid": psid,
                                     "text": text[:500], "by": by or ("AI tự trả lời" if auto else ""), "auto": auto})
            self.save()
        self.cache.pop(page_id, None)
        return res

    # ---- tự trả lời (tắt mặc định)
    def auto_once(self, now=None) -> int:
        n = 0
        now = now or datetime.now(timezone.utc)
        today = now_vn().strftime("%Y-%m-%d")
        for pid, cfg in list(self.data["pages"].items()):
            if not cfg.get("auto"):
                continue
            try:
                convs = self.conversations(pid, fresh=True)
            except Exception as e:  # noqa: BLE001
                self._log_err(pid, f"không đọc được tin nhắn: {e}")
                continue
            for c in convs:
                if not c["messages"] or c["messages"][-1]["from_page"] or not c["psid"]:
                    continue
                last = c["messages"][-1]
                t = _parse(last["at"])
                if t is None or now - t > timedelta(hours=23):
                    continue                                    # quá 24 giờ: Facebook không cho trả lời
                if self.data["handled"].get(last["id"]):
                    continue
                ck = f"{pid}|{c['psid']}|{today}"
                if self.data["auto_count"].get(ck, 0) >= AUTO_MAX_PER_CUSTOMER_DAY:
                    continue
                try:
                    text = self.assistant_fn().draft_reply(c, (self.store_fn().data["pages"].get(pid) or {}).get("name", ""),
                                                           cfg.get("kb") or "")
                    if text:
                        self.send(pid, c["psid"], text, auto=True, conv_id=c["id"])
                        n += 1
                        with self.lock:
                            self.data["auto_count"][ck] = self.data["auto_count"].get(ck, 0) + 1
                except Exception as e:  # noqa: BLE001
                    self._log_err(pid, f"tự trả lời {c['name']} lỗi: {e}")
                with self.lock:
                    self.data["handled"][last["id"]] = fmt_vn(now_vn())
                    self.save()
                self.sleep(2)
        with self.lock:
            self.data["auto_count"] = {k: v for k, v in self.data["auto_count"].items() if k.endswith(today)}
        return n

    def _log_err(self, pid: str, msg: str):
        with self.lock:
            self.data["log"].append({"at": fmt_vn(now_vn()), "page_id": pid, "error": msg[:300]})
            self.save()

    def start(self):
        if self._started:
            return
        self._started = True

        def loop():
            while True:
                self.sleep(AUTO_EVERY)
                try:
                    if license.active() and any(c.get("auto") for c in self.data["pages"].values()):
                        self.auto_once()
                except Exception:  # noqa: BLE001
                    pass
        threading.Thread(target=loop, daemon=True, name="inbox-auto").start()


_inst: Inbox | None = None


def inbox() -> Inbox:
    global _inst
    if _inst is None:
        from .assistant import assistant
        from .facebook import service as fbs
        from .facebook.browser import worker
        from .paths import data_dir
        _inst = Inbox(data_dir() / "inbox.json", fbs.store, worker, assistant)
    return _inst
