"""Chuẩn bị bài (chọn video chưa đăng → AI viết nội dung) và đăng lên Page; lịch tự đăng hằng ngày.

Mỗi bài đi qua: Đang viết nội dung → Chờ duyệt (hoặc Đã duyệt nếu Page bật tự đăng) → Đang đăng → Đã đăng / Lỗi.
Kết quả đăng được ghi vào tab "ĐĂNG BÀI" của bảng tính chung (nếu kết nối được).
"""
from __future__ import annotations

import os
import threading
import time
import traceback
from pathlib import Path

from ..util import fmt_vn, now_vn
from . import content as content_mod
from .graph import Graph, GraphError, messenger_link
from .store import ST_APPROVED, ST_DONE, ST_ERROR, ST_POSTING, ST_REVIEW, ST_WRITING, Store

GAP_BETWEEN_POSTS_SEC = int(os.environ.get("SCOUT_FB_GAP_SEC", "20"))   # giãn cách giữa 2 bài để tránh bị coi là spam


class Poster:
    def __init__(self, store: Store, graph: Graph | None = None, writer=None, sheet_logger=None,
                 user: str = "", sleep=time.sleep):
        self.store, self.graph = store, graph or Graph()
        self.writer = writer            # GeminiVideo hoặc None (khi chưa có khóa Gemini)
        self.sheet_logger = sheet_logger
        self.user = user
        self.sleep = sleep
        self.busy = threading.Lock()
        self.events: list[dict] = []

    def _event(self, text: str, level: str = "OK"):
        self.events.append({"time": fmt_vn(now_vn()), "level": level, "text": text})
        self.events = self.events[-200:]

    # ---------------- chuẩn bị bài
    def prepare(self, page_id: str, count: int = 1, product_hint: str = "") -> list[dict]:
        page = self.store.data["pages"][page_id]
        if not page.get("rights_ok"):
            raise PermissionError("Chưa xác nhận quyền đăng video trong thư mục nguồn của Page này")
        vids = self.store.candidate_videos(page_id, count)
        if not vids:
            self._event(f"{page['name']}: không còn video mới trong thư mục nguồn", "BỎ QUA")
            return []
        items = []
        for path, fp in vids:
            item = self.store.add_queue(page_id, path, fp, self.user)
            items.append(self._write(item, page, product_hint))
        return items

    def _write(self, item: dict, page: dict, product_hint: str = "") -> dict:
        path = Path(item["path"])
        try:
            gen = self.writer.write(path, page, product_hint) if self.writer else content_mod.fallback(path, page)
            if not gen.get("caption"):
                gen = {**content_mod.fallback(path, page), **{k: v for k, v in gen.items() if v}}
            note = "" if self.writer else "Chưa có khóa Gemini – nội dung là mẫu, nên sửa trước khi đăng"
        except Exception as e:  # noqa: BLE001
            gen, note = content_mod.fallback(path, page), f"AI chưa viết được ({type(e).__name__}: {e}) – dùng nội dung mẫu"
        title, caption = content_mod.compose(gen, page, messenger_link(page))
        status = ST_APPROVED if page.get("auto_publish") and not gen.get("fallback") else ST_REVIEW
        self._event(f"{page['name']}: đã viết nội dung cho {path.name}" + (f" ({note})" if note else ""))
        return self.store.update_item(item["id"], title=title, caption=caption, product=gen.get("product_name", ""),
                                      status=status, error=note)

    def rewrite(self, item_id: str, product_hint: str = "") -> dict:
        item = self.store.get_item(item_id)
        page = self.store.data["pages"][item["page_id"]]
        self.store.update_item(item_id, status=ST_WRITING)
        return self._write(item, page, product_hint)

    # ---------------- đăng
    def publish(self, item_id: str) -> dict:
        item = self.store.get_item(item_id)
        if item is None:
            raise KeyError(item_id)
        if item["status"] in (ST_DONE, ST_POSTING):
            return item
        page = self.store.data["pages"][item["page_id"]]
        acc_id = page.get("account_id")
        if not acc_id or acc_id not in self.store.data["accounts"]:
            return self.store.update_item(item_id, status=ST_ERROR, error="Page chưa gắn tài khoản Facebook còn hiệu lực")
        if not Path(item["path"]).exists():
            return self.store.update_item(item_id, status=ST_ERROR, error="Không tìm thấy file video (đã bị xóa/di chuyển?)")
        self.store.update_item(item_id, status=ST_POSTING, error="")
        try:
            app_id, _secret, user_token = self.store.account_secrets(acc_id)
            handle = self.graph.upload_video(app_id, user_token, item["path"])
            vid = self.graph.publish_video(page["id"], self.store.page_token(page["id"]), handle,
                                           item.get("title") or "", item.get("caption") or "")
            url = self.graph.permalink(vid, self.store.page_token(page["id"])) or f"https://www.facebook.com/{vid}"
            self.store.mark_posted(item, vid, url, self.user)
            self._event(f"{page['name']}: đã đăng {item['file']}")
        except (GraphError, OSError, KeyError) as e:
            self.store.update_item(item_id, status=ST_ERROR, error=str(e))
            self._event(f"{page['name']}: lỗi đăng {item['file']} – {e}", "LỖI")
        except Exception as e:  # noqa: BLE001
            self.store.update_item(item_id, status=ST_ERROR, error=f"{type(e).__name__}: {e}")
            self._event(f"{page['name']}: lỗi đăng {item['file']} – {e}", "LỖI")
        item = self.store.get_item(item_id)
        self._log_sheet(item, page)
        return item

    def publish_approved(self) -> int:
        """Đăng lần lượt mọi bài 'Đã duyệt', giãn cách giữa các bài."""
        n = 0
        with self.busy:
            for q in [q for q in self.store.data["queue"] if q["status"] == ST_APPROVED]:
                if n:
                    self.sleep(GAP_BETWEEN_POSTS_SEC)
                self.publish(q["id"])
                n += 1
        return n

    def _log_sheet(self, item: dict, page: dict):
        if not self.sheet_logger:
            return
        try:
            self.sheet_logger({
                "ID dòng": now_vn().strftime("%Y%m%d-%H%M%S-") + item["id"][:6],
                "Thời điểm": item.get("posted_at") or fmt_vn(now_vn()),
                "Người đăng": self.user, "Page": page.get("name", ""), "File video": item["file"],
                "Link bài đăng": item.get("url") or None, "Tiêu đề": item.get("title"), "Nội dung": item.get("caption"),
                "Sản phẩm": item.get("product"), "Trạng thái": item["status"], "Lỗi": item.get("error") or None,
            })
        except Exception as e:  # noqa: BLE001
            self._event(f"Không ghi được tab ĐĂNG BÀI: {e}", "LỖI")

    # ---------------- lịch tự đăng
    def due_slots(self, now=None) -> list[tuple[str, str]]:
        """Các (page_id, 'HH:MM') đến giờ chạy mà hôm nay chưa chạy."""
        now = now or now_vn()
        today, hm = now.strftime("%Y-%m-%d"), now.strftime("%H:%M")
        out = []
        for pid, p in self.store.data["pages"].items():
            if not p.get("enabled") or not p.get("folder") or not p.get("rights_ok"):
                continue
            for t in p.get("times") or []:
                key = f"{pid}|{today}|{t}"
                if t <= hm and key not in self.store.data["last_runs"]:
                    out.append((pid, t))
        return out

    def run_due(self, now=None) -> int:
        done = 0
        for pid, t in self.due_slots(now):
            today = (now or now_vn()).strftime("%Y-%m-%d")
            with self.store.lock:
                self.store.data["last_runs"][f"{pid}|{today}|{t}"] = fmt_vn(now_vn())
                # chỉ giữ 14 ngày gần nhất
                keys = sorted(self.store.data["last_runs"])
                for k in keys[:-500]:
                    self.store.data["last_runs"].pop(k, None)
                self.store.save()
            page = self.store.data["pages"][pid]
            try:
                items = self.prepare(pid, int(page.get("per_run") or 1))
                done += len(items)
            except Exception as e:  # noqa: BLE001
                self._event(f"{page.get('name')}: lịch {t} lỗi – {e}", "LỖI")
        if done:
            self.publish_approved()
        return done

    def start_scheduler(self, interval: int = 60):
        def loop():
            while True:
                try:
                    self.run_due()
                except Exception:  # noqa: BLE001
                    self._event("Lịch tự đăng lỗi: " + traceback.format_exc(limit=2), "LỖI")
                time.sleep(interval)
        threading.Thread(target=loop, daemon=True, name="fb-scheduler").start()
