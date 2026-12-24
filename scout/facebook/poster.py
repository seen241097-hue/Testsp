"""Chuẩn bị bài (chọn video chưa đăng → AI viết nội dung) và đăng lên Page; lịch tự đăng hằng ngày.

Mỗi bài đi qua: Đang viết nội dung → Chờ duyệt (hoặc Đã duyệt nếu Page bật tự đăng) → Đang đăng → Đã đăng / Lỗi.
Kết quả đăng được ghi vào tab "ĐĂNG BÀI" của bảng tính chung (nếu kết nối được).
"""
from __future__ import annotations

import os
import random
import re
import threading
import time
import traceback
from pathlib import Path

from .. import license
from ..util import fmt_vn, now_vn
from . import content as content_mod
from .graph import Graph, GraphError, messenger_link
from .store import ST_APPROVED, ST_DONE, ST_ERROR, ST_POSTING, ST_REVIEW, ST_WRITING, ST_FBSCHED, Store, fingerprint

GAP_BETWEEN_POSTS_SEC = int(os.environ.get("SCOUT_FB_GAP_SEC", "20"))   # giãn cách giữa 2 bài để tránh bị coi là spam


def pick_variant(gen: dict, page_id: str) -> dict:
    """Mỗi Page nhận một phiên bản mô tả (cố định theo Page) – cùng video nhưng chữ khác nhau giữa các Page."""
    opts = [gen.get("caption")] + [v for v in (gen.get("variants") or []) if v]
    opts = [o for o in opts if o]
    if len(opts) <= 1:
        return gen
    import hashlib
    i = int(hashlib.md5(f"{page_id}|{gen.get('title', '')}".encode()).hexdigest(), 16) % len(opts)
    return {**gen, "caption": opts[i], "variant": i}


SPIN_PROMPT = """Bạn là người viết nội dung bán hàng Facebook. Dưới đây là BÀI GỐC đăng cho Page A.
Hãy viết lại thành phiên bản số {k} để đăng cùng video lên Page khác, sao cho chữ KHÁC bài gốc (tránh Facebook coi là trùng nội dung).

BẮT BUỘC:
1. Giữ nguyên 100% mọi thông số: con số, giá, kích thước, khối lượng, dung tích, chất liệu, màu, tên sản phẩm, số điện thoại, link, hashtag, mã giảm giá.
2. Giữ nguyên kết cấu: đúng {n} dòng có chữ như bài gốc, cùng thứ tự các phần, dòng trống ở đúng chỗ, emoji/gạch đầu dòng ở đầu dòng nào thì giữ ở đầu dòng đó.
3. Chỉ đổi cách diễn đạt: thay từ đồng nghĩa, đảo vế câu, đổi câu mở đầu và câu kêu gọi – khoảng 30–40% câu chữ. Không thêm ý mới, không bớt ý.
4. Phải khác cả các bản đã có bên dưới.
5. Chỉ trả về bài viết, không giải thích, không đặt trong dấu ngoặc.

BÀI GỐC:
{base}
{others}"""

_NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")


def _lines(t: str) -> list[str]:
    return [ln for ln in (t or "").splitlines() if ln.strip()]


def spin_ok(base: str, new: str, others: list[str] = ()) -> str:
    """'' nếu bản viết lại đạt (giữ thông số + kết cấu, khác chữ), ngược lại là lý do."""
    import difflib
    if not new or not new.strip():
        return "trống"
    if sorted(_NUM_RE.findall(base)) != sorted(_NUM_RE.findall(new)):
        return "sai thông số (con số khác bài gốc)"
    if len(_lines(base)) != len(_lines(new)):
        return f"sai kết cấu ({len(_lines(new))} dòng, bài gốc {len(_lines(base))} dòng)"
    tags = lambda t: sorted(re.findall(r"#\w+", t))           # noqa: E731
    urls = lambda t: sorted(re.findall(r"https?://\S+", t))    # noqa: E731
    if tags(base) != tags(new) or urls(base) != urls(new):
        return "sai hashtag/link"
    for o in [base, *others]:
        if difflib.SequenceMatcher(None, o.strip(), new.strip()).ratio() > 0.93:
            return "gần như giống hệt bản đã có"
    return ""


# lỗi quyền của Facebook khi hẹn Reels qua API → chuyển sang hẹn dạng video bài viết
# Facebook tạm chặn vì thao tác quá nhanh → chờ rồi hẹn lại (không phải lỗi quyền)
STOP_MSG = "đã dừng theo yêu cầu"


class StoryStopped(RuntimeError):
    """Người dùng bấm Dừng khi Story đang đăng dở."""


RATE_RE = re.compile(r"quá nhanh|tạm thời (đã )?bị chặn|temporarily blocked|going too fast|too fast|rate limit|"
                     r"too many|\(#(4|17|32|368|613)\)|spam", re.I)
RATE_WAIT_MIN = 45        # chờ sau khi bị chặn
RATE_MAX_TRIES = 4        # số lần hẹn lại tối đa cho mỗi bài
SCHED_GAP_S = 45          # nghỉ giữa 2 lần tải video lên (tránh bị Facebook chặn vì quá nhanh)
class RateLimited(Exception):
    """Facebook tạm chặn vì thao tác quá nhanh."""


PERM_RE = re.compile(r"\(#(10|200|3)\)|permission|không có quyền|not authorized|capability|Error loading application|OAuthException|Invalid OAuth|mã quyền", re.I)

class Poster:
    def __init__(self, store: Store, graph: Graph | None = None, writer=None, sheet_logger=None,
                 user: str = "", sleep=time.sleep, browser=None):
        self.store, self.graph = store, graph or Graph()
        self.browser = browser          # BrowserWorker (đăng Reels bằng trình duyệt) – tạo khi cần
        self.writer = writer            # GeminiVideo hoặc None (khi chưa có khóa Gemini)
        self.sheet_logger = sheet_logger
        self.user = user
        self.sleep = sleep
        self.busy = threading.Lock()
        self.events: list[dict] = []
        self.story_now = ""             # bài đang đăng Story trong tiến trình này
        self.story_stop: set[str] = set()   # bài người dùng bấm Dừng khi Story đang đăng dở
        self.active: set[str] = set()   # bài đang được xử lý thật trong tiến trình này

    def _event(self, text: str, level: str = "OK"):
        self.events.append({"time": fmt_vn(now_vn()), "level": level, "text": text})
        self.events = self.events[-200:]

    # ---------------- chuẩn bị bài
    def prepare(self, page_id: str, count: int = 1, product_hint: str = "", approve: bool | None = None,
                caption_mode: str | None = None, post_type: str | None = None, write: bool = True) -> list[dict]:
        page = self.store.data["pages"][page_id]
        if not self.store.rights_ok(page):
            raise PermissionError("Chưa xác nhận quyền đăng video trong thư mục nguồn của Page này")
        vids = self.store.candidate_videos(page_id, count)
        if not vids:
            self._event(f"{page['name']}: không còn video mới trong thư mục nguồn", "BỎ QUA")
            return []
        items = []
        for path, fp in vids:
            item = self.store.add_queue(page_id, path, fp, self.user, post_type or "")
            items.append(self._write(item, page, product_hint, approve, caption_mode) if write else item)
        return items

    def prewarm(self, items: list[dict], caption_mode: str | None = None, workers: int = 4):
        """ChatGPT viết mô tả cho các video KHÁC NHAU cùng lúc (mỗi video 1 lần) trước khi điền vào từng bài."""
        if not self.writer:
            return
        todo = {}
        for it in items:
            page = self.store.data["pages"].get(it["page_id"]) or {}
            if (caption_mode or page.get("caption_mode") or "ai") != "original" and it.get("fingerprint"):
                todo.setdefault(it["fingerprint"], Path(it["path"]))
        cache = self.store.data.setdefault("captions", {})
        todo = {fp: pth for fp, pth in todo.items() if not (cache.get(fp) or {}).get("caption")}
        if not todo:
            return
        who = (self.writer.status().get("writer") if hasattr(self.writer, "status") else "") or "AI"
        self._event(f"{who} đang viết mô tả cho {len(todo)} video (chạy song song {min(workers, len(todo))} video)…")

        def one(fp_path):
            fp, pth = fp_path
            try:
                self.ai_caption(pth, fp)
                self._event(f"Đã viết xong mô tả {pth.name}")
            except Exception as e:  # noqa: BLE001  – lỗi sẽ được báo lại ở từng bài khi điền nội dung
                self._event(f"AI chưa viết được {pth.name}: {e}", "LỖI")
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(todo)))) as ex:
            list(ex.map(one, todo.items()))

    def ai_caption(self, path: Path, fp: str, product_hint: str = "", force: bool = False) -> dict:
        """ChatGPT viết 1 lần cho mỗi video (nhớ theo dấu vân tay) – đăng cùng video lên nhiều Page không tốn thêm."""
        cache = self.store.data.setdefault("captions", {})
        if not force and not product_hint and fp in cache and cache[fp].get("caption"):
            return dict(cache[fp])
        nvar = 0 if self.spin_mode() == "rewrite" else max(0, int(self.store.data["settings"].get("caption_variants", 4) or 1) - 1)
        gen = self.writer.write(path, {"style": self.store.data["settings"].get("ai_style", ""), "_variants": nvar}, product_hint)
        if gen.get("caption"):
            with self.store.lock:
                cache[fp] = {k: gen.get(k) for k in ("product_name", "title", "caption", "hashtags", "script", "writer",
                                                     "variants")}
                for k in sorted(cache, key=lambda x: cache[x].get("_at", ""))[:-500]:
                    cache.pop(k, None)
                self.store.save()
        return gen

    def _spin_llm(self):
        if getattr(self, "spinner", None) is None:
            from ..assistant import LLM
            self.spinner = LLM()
        return self.spinner

    def spin_mode(self) -> str:
        return str(self.store.data["settings"].get("caption_spin", "rewrite"))

    def page_caption(self, gen: dict, fp: str, page: dict) -> dict:
        """Cùng video đăng nhiều Page: Page đầu tiên dùng bài AI viết khi xem video; mỗi Page sau AI viết lại từ bài đó
        (chỉ đổi câu chữ, giữ nguyên thông số + kết cấu). Mỗi Page nhớ bản của mình – viết lại không tốn xem video."""
        mode = self.spin_mode()
        if mode == "variants":
            return pick_variant(gen, page["id"])
        cache = self.store.data.setdefault("captions", {})
        base = gen.get("caption") or ""
        if mode != "rewrite" or not base or fp not in cache or cache[fp].get("caption") != base:
            return gen
        if not hasattr(self, "_spin_lock"):
            self._spin_lock = threading.Lock()
        with self._spin_lock:
            if cache[fp].get("pages_base") != base:          # bài gốc đã đổi (viết lại/sửa tay) → làm lại các bản
                cache[fp]["pages"], cache[fp]["pages_base"] = {}, base
            pages = cache[fp].setdefault("pages", {})
            if page["id"] in pages:
                return {**gen, "caption": pages[page["id"]], "variant": list(pages).index(page["id"])}
            if not pages:
                with self.store.lock:
                    pages[page["id"]] = base
                    self.store.save()
                return gen
            others = [c for c in pages.values() if c != base][-4:]
            ot = ("\nCÁC BẢN ĐÃ CÓ (phải khác):\n" + "\n---\n".join(others)) if others else ""
            k = len(pages) + 1
            why, new = "", ""
            for _ in range(3):
                try:
                    r = self._spin_llm().turn("Bạn viết lại bài đăng bán hàng tiếng Việt, giữ nguyên thông số.",
                                             [{"role": "user", "text": SPIN_PROMPT.format(k=k, n=len(_lines(base)), base=base,
                                                                                         others=ot)}], [])
                except Exception as e:  # noqa: BLE001
                    why = str(e)[:120]
                    break
                new = (r.get("text") or "").strip().strip("`").strip()
                why = spin_ok(base, new, others)
                if not why:
                    break
            if why:
                self._event(f"{page['name']}: AI chưa viết lại được mô tả ({why}) – dùng phiên bản có sẵn", "BỎ QUA")
                return pick_variant(gen, page["id"])
            with self.store.lock:
                pages[page["id"]] = new
                self.store.save()
            return {**gen, "caption": new, "variant": k - 1,
                    "writer": (gen.get("writer") or "AI") + f" · viết lại bản {k} từ bài Page đầu"}

    def _write(self, item: dict, page: dict, product_hint: str = "", approve: bool | None = None,
               caption_mode: str | None = None, force: bool = False) -> dict:
        path = Path(item["path"])
        mode = caption_mode or page.get("caption_mode") or "ai"
        if mode == "original":
            gen, note = content_mod.original(path, page), ""
        elif self.writer and item.get("fingerprint"):
            try:
                gen = self.page_caption(self.ai_caption(path, item["fingerprint"], product_hint, force),
                                        item["fingerprint"], page)
                if not gen.get("caption"):
                    gen = {**content_mod.fallback(path, page), **{k: v for k, v in gen.items() if v}}
                note = gen["writer"] if str(gen.get("writer", "")).startswith("ChatGPT (") or "tự chuyển" in str(gen.get("writer", "")) else ""
            except Exception as e:  # noqa: BLE001
                gen, note = content_mod.fallback(path, page), f"AI chưa viết được ({type(e).__name__}: {e}) – dùng nội dung mẫu"
        else:
            try:
                gen = self.writer.write(path, page, product_hint) if self.writer else content_mod.fallback(path, page)
                if not gen.get("caption"):
                    gen = {**content_mod.fallback(path, page), **{k: v for k, v in gen.items() if v}}
                note = "" if self.writer else "Chưa có khóa OpenAI (ChatGPT) – nội dung là mẫu, nên sửa trước khi đăng"
                if gen.get("writer", "").startswith("ChatGPT ("):
                    note = gen["writer"]           # viết được nhưng thiếu khung hình/lời thoại → ghi chú cho người duyệt
            except Exception as e:  # noqa: BLE001
                gen, note = content_mod.fallback(path, page), f"AI chưa viết được ({type(e).__name__}: {e}) – dùng nội dung mẫu"
        link = messenger_link(page) if self.store.data["settings"].get("msg_link", False) else ""
        title, caption = content_mod.compose(gen, page, link)
        if approve is None:
            approve = bool(page.get("auto_publish")) and not gen.get("fallback")
        status = ST_APPROVED if approve else ST_REVIEW
        if approve and not (item.get("steps") or {}).get("lich"):
            self.store.set_step(item["id"], "lich", "done", "Đăng ngay khi tới lượt")
        self._event(f"{page['name']}: đã viết nội dung cho {path.name}" + (f" ({note})" if note else ""))
        return self.store.update_item(item["id"], title=title, caption=caption, product=gen.get("product_name", ""),
                                      status=status, error=note, script=gen.get("script", ""),
                                      writer=gen.get("writer", "") or ("Mô tả gốc" if mode == "original" else ""))

    def rewrite(self, item_id: str, product_hint: str = "") -> dict:
        item = self.store.get_item(item_id)
        page = self.store.data["pages"][item["page_id"]]
        self.store.update_item(item_id, status=ST_WRITING)
        return self._write(item, page, product_hint, caption_mode="ai", force=True)   # "viết lại" luôn nhờ ChatGPT xem lại

    # ---------------- đăng
    def paused(self) -> bool:
        """Tạm dừng MỌI việc đăng (vd tài khoản Facebook bị hạn chế): không đăng, không hẹn, không Story."""
        if not license.active():                 # bản khách hết hạn mã kích hoạt
            return True
        S = self.store.data["settings"]
        until = float(S.get("paused_until") or 0)
        return bool(S.get("paused")) and (not until or time.time() < until)

    def set_paused(self, on: bool, hours: float = 0, reason: str = "", by: str = "") -> dict:
        with self.store.lock:
            S = self.store.data["settings"]
            S["paused"] = bool(on)
            S["paused_until"] = time.time() + hours * 3600 if on and hours else 0
            S["paused_reason"] = reason[:200] if on else ""
            S["paused_at"] = fmt_vn(now_vn()) if on else ""
            S["paused_by"] = by if on else ""
            self.store.save()
        self._event(("⏸ TẠM DỪNG mọi việc đăng" + (f" – {reason}" if reason else "")) if on else "▶ Tiếp tục đăng", "LỖI" if on else "OK")
        return self.pause_state()

    def pause_state(self) -> dict:
        S = self.store.data["settings"]
        return {"paused": self.paused(), "until": float(S.get("paused_until") or 0), "reason": S.get("paused_reason", ""),
                "at": S.get("paused_at", ""), "by": S.get("paused_by", "")}

    def publish(self, item_id: str) -> dict:
        item = self.store.get_item(item_id)
        if item is None:
            raise KeyError(item_id)
        if item["status"] in (ST_DONE, ST_POSTING):
            return item
        if self.paused():
            return item                                   # đang tạm dừng: để nguyên "chờ đăng"
        page = self.store.data["pages"][item["page_id"]]
        acc_id = page.get("browser_account") if page.get("method") == "browser" else page.get("account_id")
        if not acc_id or acc_id not in self.store.data["accounts"]:
            return self.store.update_item(item_id, status=ST_ERROR, error=(
                "Page chưa gắn tài khoản Facebook đăng nhập bằng trình duyệt" if page.get("method") == "browser"
                else "Page chưa gắn tài khoản Facebook (API) còn hiệu lực"))
        if not Path(item["path"]).exists():
            return self.store.update_item(item_id, status=ST_ERROR, error="Không tìm thấy file video (đã bị xóa/di chuyển?)")
        self.store.update_item(item_id, status=ST_POSTING, error="")
        item = self._clean_caption(item)
        if not (item.get("steps") or {}).get("lich"):
            self.store.set_step(item_id, "lich", "done", "Đăng ngay")
        when = item.get("scheduled_at") or ""
        self.store.set_step(item_id, "hen", "done" if when else "skip",
                            f"Đến giờ hẹn {when[11:]} {when[8:10]}/{when[5:7]}" if when else "Không hẹn giờ – đăng ngay")
        self.active.add(item_id)
        try:
            kind = item.get("post_type") or page.get("post_type") or "reel"
            if page.get("method") == "browser":
                vid, url = self._publish_browser(item, page, kind)
            elif kind == "reel":
                ptoken = self.store.page_token(page["id"])
                vid = self.graph.publish_reel(page["id"], ptoken, item["path"], item.get("caption") or "")
                url = self.graph.permalink(vid, ptoken) or f"https://www.facebook.com/reel/{vid}"
            else:
                app_id, _secret, user_token = self.store.account_secrets(acc_id)
                handle = self.graph.upload_video(app_id, user_token, item["path"])
                vid = self.graph.publish_video(page["id"], self.store.page_token(page["id"]), handle,
                                               item.get("title") or "", item.get("caption") or "")
                url = self.graph.permalink(vid, self.store.page_token(page["id"])) or f"https://www.facebook.com/{vid}"
            self.store.mark_posted(item, vid, url, self.user)
            self.store.set_step(item_id, "xacnhan", "done", "Đăng xong" + (f" · {url}" if url else ""))
            if (self.store.get_item(item_id) or {}).get("sched_as") == "video":
                kind = "video"
            self._event(f"{page['name']}: đã đăng {item['file']} ({'Reels' if kind == 'reel' else 'video bài viết'}"
                        f"{', trình duyệt' if page.get('method') == 'browser' else ', API'})")
            if self.story_on():
                self.store.update_item(item_id, story={"st": "wait", "due": fmt_vn(now_vn())[:16], "tries": 0})
                self.post_story(item_id)
            self._maybe_trash(item_id)
        except RateLimited as e:
            tries = int(item.get("rate_tries") or 0) + 1
            acc = page.get("browser_account") or acc_id
            with self.store.lock:
                self.store.data["settings"].setdefault("fb_rate_until", {})[acc] = time.time() + RATE_WAIT_MIN * 60
                self.store.save()
            if tries > RATE_MAX_TRIES:
                self._fail_step(item_id, str(e))
                self.store.update_item(item_id, status=ST_ERROR, error=f"Facebook chặn tạm nhiều lần: {e}", rate_tries=tries)
            else:
                self.store.update_item(item_id, status=ST_APPROVED, error="", rate_tries=tries,
                                       post_after=time.time() + RATE_WAIT_MIN * 60)
                self.store.set_step(item_id, "tai", "wait", f"Facebook tạm chặn vì đăng quá nhanh – app chờ {RATE_WAIT_MIN} phút "
                                    f"rồi tự đăng lại (lần {tries}/{RATE_MAX_TRIES})")
            self._event(f"{page['name']}: Facebook tạm chặn ({str(e)[:90]}) → chờ {RATE_WAIT_MIN} phút rồi đăng lại {item['file']}", "LỖI")
        except (GraphError, OSError, KeyError) as e:
            self._fail_step(item_id, str(e))
            self.store.update_item(item_id, status=ST_ERROR, error=str(e))
            self._event(f"{page['name']}: lỗi đăng {item['file']} – {e}", "LỖI")
        except Exception as e:  # noqa: BLE001
            self._fail_step(item_id, str(e))
            self.store.update_item(item_id, status=ST_ERROR, error=f"{type(e).__name__}: {e}")
            self._event(f"{page['name']}: lỗi đăng {item['file']} – {e}", "LỖI")
        finally:
            self.active.discard(item_id)
        item = self.store.get_item(item_id)
        self._log_sheet(item, page)
        return item

    def _clean_caption(self, item: dict) -> dict:
        """Tắt "Thêm dòng link" → bỏ link m.me còn sót trong bài đã soạn từ trước."""
        if self.store.data["settings"].get("msg_link", False):
            return item
        cap = item.get("caption") or ""
        new = content_mod.strip_msg_link(cap)
        return self.store.update_item(item["id"], caption=new) if new != cap else item

    def _publish_browser(self, item: dict, page: dict, kind: str = "reel") -> tuple[str, str]:
        from .browser import worker
        acc = self.store.data["accounts"][page["browser_account"]]
        br = self.browser or worker()
        caption = "\n\n".join(x for x in (item.get("caption") or "",) if x)
        key = acc.get("browser_key") or f"fb_{acc['id']}"
        reached = {"dang": False}

        def progress(k, st, note="", sub=None):
            if k == "dang":
                reached["dang"] = True
            self.store.set_step(item["id"], k, st, note, sub)
        S = self.store.data["settings"]
        if kind == "reel" and S.get("msg_button", True) and hasattr(br, "post_video_cta"):
            # Reels không gắn được nút Gửi tin nhắn → bật nút thì mọi bài đăng dạng video bài viết
            kind = "video"
            self.store.update_item(item["id"], sched_as="video")
        if kind != "reel" and self.store.data["settings"].get("msg_button", True) and hasattr(br, "post_video_cta"):
            try:
                res = br.post_video_cta(key, page["id"], item["path"], caption, item.get("title") or "",
                                        page_token=self.store.page_token(page["id"]) or "", progress=progress)
                return res.get("video_id", ""), res.get("url", "")
            except Exception as e:  # noqa: BLE001
                if reached["dang"]:
                    raise                      # đã gửi lệnh đăng → không đăng lại kẻo trùng bài
                if RATE_RE.search(str(e)):
                    raise RateLimited(str(e)) from e   # đang bị chặn → đăng kiểu khác cũng bị chặn, chờ rồi thử lại
                self._event(f"{page['name']}: chưa gắn được nút Gửi tin nhắn ({e}) – đăng bằng trình soạn bài viết", "BỎ QUA")
                self.store.set_step(item["id"], "tai", "doing", "Không gắn được nút Gửi tin nhắn → đăng thường")
        fn = br.post_reel if kind == "reel" else br.post_video
        res = fn(key, page["id"], item["path"], caption,
                 headless=not self.store.data["settings"].get("browser_visible"), progress=progress)
        return res.get("video_id", ""), res.get("url", "")

    def _fail_step(self, item_id: str, err: str):
        it = self.store.get_item(item_id) or {}
        steps = it.get("steps") or {}
        k = next((k for k in ("xacnhan", "dang", "tai", "hen") if (steps.get(k) or {}).get("st") == "doing"), "tai")
        self.store.set_step(item_id, k, "error", err[:200])

    @staticmethod
    def _trash(path: str):
        """Chuyển video đã đăng vào Thùng rác (Windows); máy khác: chuyển vào thư mục con _da_dang."""
        p = Path(path)
        try:
            if os.name == "nt":
                import ctypes
                from ctypes import wintypes

                class SHFILEOPSTRUCTW(ctypes.Structure):
                    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                                ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
                op = SHFILEOPSTRUCTW(None, 3, str(p) + "\0", None, 0x0040 | 0x0010 | 0x0400 | 0x0004, False, None, None)
                if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0:
                    return
            dest = p.parent / "_da_dang"
            dest.mkdir(exist_ok=True)
            p.replace(dest / p.name)
        except OSError:
            pass

    def limit_reason(self, page_id: str, today: str | None = None) -> str:
        cap = int(self.store.data["settings"].get("max_per_page_day") or 0)
        if not cap:
            return ""
        today = today or now_vn().strftime("%Y-%m-%d")
        n = len(self.store.posted_on_day(page_id, today))
        return f"đã đăng {n}/{cap} bài hôm nay" if n >= cap else ""

    # ---------------- hẹn giờ ngay trên Facebook (tắt máy được)
    def fb_schedule_pending(self, now=None) -> int:
        """Bài 'Video dạng bài viết' có giờ hẹn ≥ 12 phút nữa: tải lên ngay và đặt lịch trên Facebook."""
        from datetime import datetime, timedelta
        from ..util import VN_TZ
        if not self.store.data["settings"].get("fb_schedule", True):
            return 0
        fixed_now = now
        now = now or now_vn()
        br = self.browser
        if br is None:
            from .browser import worker
            br = worker()
        if not hasattr(br, "post_video_cta"):
            return 0
        n = 0
        with self.busy:
            cands = []
            retry_perm = self.store.data["settings"].get("reel_sched_fallback", True)
            for q in [q for q in self.store.data["queue"] if q["status"] == ST_APPROVED and q.get("scheduled_at")
                      and (not q.get("fb_sched_fail") or (retry_perm and PERM_RE.search(q["fb_sched_fail"])
                                                          and not RATE_RE.search(q["fb_sched_fail"])
                                                          and not q.get("fb_sched_retried"))
                           or (RATE_RE.search(q["fb_sched_fail"]) and int(q.get("fb_rate_tries") or 0) < RATE_MAX_TRIES))]:
                page = self.store.data["pages"].get(q["page_id"]) or {}
                kind = q.get("post_type") or page.get("post_type") or "reel"
                if page.get("method") != "browser" or not page.get("browser_account"):
                    continue
                if kind == "reel" and not hasattr(br, "post_reel_api"):
                    continue
                t = datetime.strptime(q["scheduled_at"], "%Y-%m-%d %H:%M").replace(tzinfo=VN_TZ)
                if now + timedelta(minutes=12) <= t <= now + timedelta(days=29):
                    cands.append(q)
            # theo thứ tự app đăng đã chọn ở bước Lịch đăng (so le / hết Page này), bài khác theo giờ hẹn
            cands.sort(key=lambda q: (q.get("plan_at") or q["scheduled_at"], q.get("seq") or 0, q["scheduled_at"]))
            rate = self.store.data["settings"].setdefault("fb_rate_until", {})
            ts_now = (fixed_now or now_vn()).timestamp()
            cands = [q for q in cands if rate.get((self.store.data["pages"].get(q["page_id"]) or {}).get("browser_account"), 0) <= ts_now]
            if not cands:
                return 0
            self._batch([q["id"] for q in cands], "hen")
            uploaded = 0
            for q in cands:
                page = self.store.data["pages"].get(q["page_id"]) or {}
                kind = q.get("post_type") or page.get("post_type") or "reel"
                if page.get("method") != "browser" or not page.get("browser_account"):
                    continue
                if kind == "reel" and not hasattr(br, "post_reel_api"):
                    continue
                t = datetime.strptime(q["scheduled_at"], "%Y-%m-%d %H:%M").replace(tzinfo=VN_TZ)
                ref = fixed_now or now_vn()       # giờ hiện tại thật (đợt dài: bài sau có thể đã sát giờ)
                if t < ref + timedelta(minutes=11) or t > ref + timedelta(days=29):
                    continue                     # sát giờ quá (Facebook cần ≥10 phút) → để app tự đăng đúng giờ
                cur = self.store.get_item(q["id"])
                if not cur or cur["status"] != ST_APPROVED or not Path(cur["path"]).exists():
                    continue
                acc = page["browser_account"]
                if rate.get(acc, 0) > (fixed_now or now_vn()).timestamp():
                    continue                     # tài khoản đang bị Facebook tạm chặn → để lượt sau (sau thời gian chờ)
                if cur.get("fb_sched_fail"):
                    if RATE_RE.search(cur["fb_sched_fail"]):     # bị chặn vì quá nhanh → hẹn lại sau khi chờ
                        self.store.update_item(cur["id"], fb_rate_tries=int(cur.get("fb_rate_tries") or 0) + 1, fb_sched_fail="")
                    else:                                        # lần trước bị từ chối quyền → thử lại 1 lần bằng cách mới
                        self.store.update_item(cur["id"], fb_sched_retried=True, fb_sched_fail="")
                if uploaded and not fixed_now and self.due_scheduled():
                    break                        # có bài tới giờ đăng → nhường cho việc đăng, lượt sau hẹn tiếp
                if uploaded and not fixed_now:
                    g = int(self.store.data["settings"].get("sched_gap_s", SCHED_GAP_S) or 0)
                    self.sleep(round(random.uniform(g * 0.7, g * 1.4)))
                uploaded += 1
                n += self._fb_schedule_one(cur, page, br, t)
                last = self.store.get_item(cur["id"]) or {}
                if RATE_RE.search(last.get("fb_sched_fail") or ""):
                    with self.store.lock:
                        rate[acc] = (fixed_now or now_vn()).timestamp() + RATE_WAIT_MIN * 60
                        self.store.save()
                    self._event(f"Facebook tạm chặn tài khoản {acc} vì hẹn quá nhanh → nghỉ {RATE_WAIT_MIN} phút rồi tự hẹn "
                                "tiếp các bài còn lại (bài nào sát giờ thì app tự đăng đúng giờ)", "LỖI")
            self._warn_app_side([q["id"] for q in cands])
        return n

    def _warn_app_side(self, ids: list[str]):
        """Báo (Telegram + nhật ký) khi có bài KHÔNG hẹn được trên Facebook → phải mở máy lúc tới giờ."""
        items = [self.store.get_item(i) for i in ids]
        items = [q for q in items if q and q["status"] == ST_APPROVED and q.get("fb_sched_fail")]
        if not items:
            return
        times = sorted({q["scheduled_at"][11:16] + " " + q["scheduled_at"][8:10] + "/" + q["scheduled_at"][5:7] for q in items})
        why = items[0]["fb_sched_fail"][:160]
        if all(RATE_RE.search(q["fb_sched_fail"]) for q in items):
            why += f" → app tự hẹn lại sau {RATE_WAIT_MIN} phút, bài nào không kịp thì app tự đăng đúng giờ"
        text = (f"⚠️ <b>{len(items)} bài KHÔNG hẹn được trên Facebook</b>\nCác bài này app phải tự đăng → "
                f"<b>cần mở máy + app</b> lúc: {', '.join(times[:12])}{'…' if len(times) > 12 else ''}\n❗ {why}")
        for h in list(self.store.hooks):
            try:
                h("text", {"text": text})
            except Exception:  # noqa: BLE001
                pass

    def _fb_schedule_one(self, item: dict, page: dict, br, t) -> int:
        if self.paused():
            return 0
        acc = self.store.data["accounts"].get(page["browser_account"]) or {}
        key = acc.get("browser_key") or f"fb_{page['browser_account']}"
        sent = {"finish": False}

        def progress(k, st, note="", sub=None):
            if k == "hen" and st == "doing":
                sent["finish"] = True
            self.store.set_step(item["id"], k, st, note, sub)
        self.active.add(item["id"])
        try:
            return self._fb_schedule_one_inner(item, page, br, t, key, sent, progress)
        finally:
            self.active.discard(item["id"])

    def _fb_schedule_one_inner(self, item, page, br, t, key, sent, progress) -> int:
        self.store.update_item(item["id"], status=ST_POSTING, error="")
        item = self._clean_caption(item)
        self.store.set_step(item["id"], "hen", "doing", f"Tải lên trước rồi hẹn {t:%H:%M} trên Facebook")
        kind = item.get("post_type") or page.get("post_type") or "reel"
        S = self.store.data["settings"]
        denied = (S.get("reel_sched_denied") or {}).get(page["browser_account"], 0)
        button = kind == "reel" and bool(S.get("msg_button", True))      # muốn có nút → không hẹn Reels
        as_video = button or (kind == "reel" and S.get("reel_sched_fallback", True) and time.time() - float(denied or 0) < 7 * 86400)
        why = "để có nút Gửi tin nhắn" if button else "Facebook không cho hẹn Reels"
        try:
            if kind == "reel" and not as_video:
                try:
                    res = br.post_reel_api(key, page["id"], item["path"], item.get("caption") or "",
                                           page_token=self.store.page_token(page["id"]) or "", progress=progress,
                                           schedule_ts=int(t.timestamp()))
                except Exception as e:  # noqa: BLE001
                    # Facebook không cho tài khoản này hẹn Reels qua API → hẹn dạng video bài viết (vẫn do Facebook tự đăng)
                    if sent["finish"] or not S.get("reel_sched_fallback", True) or not PERM_RE.search(str(e)):
                        raise
                    with self.store.lock:
                        S.setdefault("reel_sched_denied", {})[page["browser_account"]] = time.time()
                        self.store.save()
                    self._event(f"{page['name']}: Facebook không cho hẹn Reels ({str(e)[:80]}) → chuyển sang hẹn dạng video bài viết")
                    as_video = True
            if as_video:
                self.store.set_step(item["id"], "hen", "doing", f"Hẹn dạng video bài viết lúc {t:%H:%M} ({why})")
            if kind != "reel" or as_video:
                res = br.post_video_cta(key, page["id"], item["path"], item.get("caption") or "", item.get("title") or "",
                                        page_token=self.store.page_token(page["id"]) or "", progress=progress,
                                        cta=bool(self.store.data["settings"].get("msg_button", True)),
                                        schedule_ts=int(t.timestamp()))
            self.store.mark_posted(item, res.get("video_id", ""), res.get("url", ""), self.user, status=ST_FBSCHED)
            if as_video:
                self.store.update_item(item["id"], sched_as="video")
                self.store.set_step(item["id"], "hen", "done", f"Đã hẹn {t:%H:%M} trên Facebook dạng video bài viết "
                                    f"({why}) – máy tắt vẫn đăng")
            self._event(f"{page['name']}: đã hẹn {item['file']} lúc {t:%H:%M %d/%m} trên Facebook (Facebook tự đăng)"
                        + (" – dạng video bài viết" if as_video else ""))
            if self.story_on():
                self.store.update_item(item["id"], story={"st": "wait", "due": f"{t:%Y-%m-%d %H:%M}", "tries": 0})
                self.store.set_step(item["id"], "story", "wait",
                                    f"Story đăng lúc {t:%H:%M} – Facebook không cho hẹn Story nên app tự đăng, cần mở app lúc đó")
            return 1
        except Exception as e:  # noqa: BLE001
            if sent["finish"]:
                self._fail_step(item["id"], str(e))
                self.store.update_item(item["id"], status=ST_ERROR, error=f"Không rõ đã hẹn được chưa – kiểm tra Business Suite → "
                                       f"Nội dung đã lên lịch trước khi hẹn lại ({e})")
                return 0
            self.store.update_item(item["id"], status=ST_APPROVED, fb_sched_fail=str(e)[:300])
            if RATE_RE.search(str(e)):
                self.store.set_step(item["id"], "hen", "wait", f"Facebook tạm chặn vì hẹn quá nhanh – app chờ {RATE_WAIT_MIN} phút rồi "
                                    f"tự hẹn lại (nếu không kịp, app tự đăng lúc {t:%H:%M})")
                return 0
            self.store.set_step(item["id"], "hen", "error", f"Không hẹn được trên Facebook ({str(e)[:120]}) – app sẽ tự đăng lúc "
                                f"{t:%H:%M}, cần để máy mở")
            self._event(f"{page['name']}: không hẹn được {item['file']} trên Facebook – {e}. App tự đăng đúng giờ.", "LỖI")
            return 0

    # ---------------- Story (bắt buộc đăng kèm mỗi video)
    STORY_LATE_H = 12

    def story_on(self) -> bool:
        return bool(self.store.data["settings"].get("story", True))

    def post_story(self, item_id: str) -> bool:
        """Đăng video của bài lên Story của Page. Lỗi thì dừng luôn, không tự thử lại (bài đã đăng không ảnh hưởng);
        người dùng tự bấm "Đăng lại Story" (story["force"]: bỏ qua khoảng nghỉ 6 giờ của tài khoản bị Facebook từ chối)."""
        if self.paused():
            return False
        item = self.store.get_item(item_id)
        if not item:
            return False
        page = self.store.data["pages"].get(item["page_id"]) or {}
        st = dict(item.get("story") or {})
        if st.get("st") == "done":
            return True
        force = st.pop("force", False)
        st["tries"] = int(st.get("tries") or 0) + 1
        acc_id = page.get("browser_account") or page.get("account_id") or ""
        denied = float((self.store.data["settings"].get("story_denied") or {}).get(acc_id) or 0)
        if not force and time.time() - denied < 6 * 3600:
            self._skip_story(item_id, "Facebook không cho tài khoản này đăng Story qua app", st)
            return False
        self.story_stop.discard(item_id)
        self.story_now = item_id
        st.update(st="doing", err="")
        self.store.update_item(item_id, story=dict(st))
        self.store.set_step(item_id, "story", "doing", "Đăng video lên Story", sub="Đăng lên Story")

        def prog(k, s_, note="", sub=None):          # chạy giữa các bước, bước cuối cùng là trước khi cho Story hiện lên
            if s_ == "doing" and item_id in self.story_stop:
                raise StoryStopped()
            self.store.set_step(item_id, "story", s_, note, sub)
        try:
            if not Path(item["path"]).exists():
                raise FileNotFoundError("Không còn file video để đăng Story")
            if page.get("method") == "browser":
                from .browser import worker
                acc = self.store.data["accounts"].get(page.get("browser_account") or "") or {}
                if not acc:
                    raise RuntimeError("Page chưa gắn tài khoản Facebook trình duyệt")
                br = self.browser or worker()
                res = br.post_story_api(acc.get("browser_key") or f"fb_{acc['id']}", page["id"], item["path"],
                                        page_token=self.store.page_token(page["id"]) or "",
                                        progress=prog)
                sid = res.get("post_id", "")
            else:
                sid = self.graph.publish_story(page["id"], self.store.page_token(page["id"]), item["path"])
            st.update(st="done", id=sid, at=fmt_vn(now_vn()), err="")
            self.store.update_item(item_id, story=dict(st))
            self.store.set_step(item_id, "story", "done", "Đã đăng Story")
            self._event(f"{page.get('name', '')}: đã đăng Story {item['file']}")
            return True
        except StoryStopped:
            self._skip_story(item_id, STOP_MSG, st)
            return False
        except Exception as e:  # noqa: BLE001
            if item_id in self.story_stop:
                self._skip_story(item_id, STOP_MSG, st)
                return False
            msg = str(e)[:250]
            if re.search(r"(duration|too (short|long)|resolution|aspect|540|90 ?s)", msg, re.I):
                msg += " – Story cần video 3–90 giây, dọc 9:16, tối thiểu 540×960"
            if PERM_RE.search(msg) and not RATE_RE.search(msg):
                with self.store.lock:
                    self.store.data["settings"].setdefault("story_denied", {})[acc_id] = time.time()
                    self.store.save()
            st.update(st="fail", err=msg)
            self.store.update_item(item_id, story=dict(st))
            self.store.set_step(item_id, "story", "error", f"Story lỗi, đã dừng: {msg}")
            self._event(f"{page.get('name', '')}: lỗi đăng Story {item['file']} – {msg}", "LỖI")
            return False
        finally:
            self.story_now = ""
            self.story_stop.discard(item_id)

    def _skip_story(self, item_id: str, why: str, st: dict | None = None):
        """Bỏ Story của bài (không tính là lỗi, không báo Telegram từng bài)."""
        st = {k: v for k, v in (st or (self.store.get_item(item_id) or {}).get("story") or {}).items() if k != "force"}
        self.store.update_item(item_id, story={**st, "st": "skip", "err": why})
        self.store.set_step(item_id, "story", "skip", "Bỏ Story – " + why)

    def stop_story(self, ids) -> dict:
        """Người dùng bấm Dừng: Story đang chờ/lỗi/kẹt thì bỏ ngay; đang tải dở thì dừng trước bước cho Story hiện lên."""
        out = {"stopped": 0, "stopping": 0}
        for i in ids:
            with self.store.lock:
                it = self.store.get_item(i) or {}
                s = (it.get("story") or {}).get("st")
                if s not in ("wait", "error", "doing"):
                    continue
                if s == "doing" and self.story_now == i:
                    self.story_stop.add(i)
                    self.store.update_item(i, story={**it["story"], "stopping": True})
                    out["stopping"] += 1
                    continue
                self._skip_story(i, STOP_MSG)
                out["stopped"] += 1
            self._maybe_trash(i)
        return out

    def story_pending(self, now=None) -> int:
        """Đăng Story cho bài đã lên (hẹn trên Facebook tới giờ, hoặc người dùng bấm đăng lại). Quá 12 giờ thì bỏ."""
        from datetime import datetime, timedelta
        from ..util import VN_TZ
        if not self.story_on():
            return 0
        now = now or now_vn()
        hm = now.strftime("%Y-%m-%d %H:%M")
        n = 0
        with self.busy:
            for q in list(self.store.data["queue"]):
                st = q.get("story") or {}
                if st.get("st") == "doing" and self.story_now != q["id"]:     # app bị tắt giữa lúc đăng Story
                    self._skip_story(q["id"], "app bị tắt khi đang đăng Story, xem trên Page đã có Story chưa rồi hãy đăng lại")
                    self._maybe_trash(q["id"])
                    continue
                if st.get("st") not in ("wait", "error") or q["status"] not in (ST_DONE, ST_FBSCHED):
                    continue
                due = st.get("due") or q.get("scheduled_at") or ""
                if not due or due > hm:
                    continue
                if st.get("st") == "error":              # lỗi để lại từ bản cũ (từng tự thử lại): dừng luôn
                    self._skip_story(q["id"], st.get("err") or "lần trước lỗi")
                    self._maybe_trash(q["id"])
                    continue
                try:
                    late = now - datetime.strptime(due, "%Y-%m-%d %H:%M").replace(tzinfo=VN_TZ)
                except ValueError:
                    late = timedelta(0)
                if late > timedelta(hours=self.STORY_LATE_H):
                    self.store.update_item(q["id"], story={**st, "st": "fail", "err": "Quá 12 giờ sau giờ đăng (app tắt) – bỏ Story"})
                    self.store.set_step(q["id"], "story", "error", "Không đăng Story: app tắt quá 12 giờ sau giờ đăng")
                    self._maybe_trash(q["id"])
                    continue
                n += 1 if self.post_story(q["id"]) else 0
                self._maybe_trash(q["id"])
        return n

    def _maybe_trash(self, item_id: str):
        """Chuyển video đã đăng vào Thùng rác (nếu bật) – chỉ sau khi Story xong/bỏ, để Story còn file mà đăng."""
        it = self.store.get_item(item_id) or {}
        if not self.store.data["settings"].get("trash_posted") or it.get("status") != ST_DONE:
            return
        if self.story_on() and (it.get("story") or {}).get("st") in ("wait", "error", "doing"):
            return
        if Path(it.get("path") or "").exists():
            self._trash(it["path"])

    def _batch(self, ids: list[str], kind: str):
        """Ghi 'đợt' đang chạy (để bảng nổi 'Đang đăng x/N' hiện đúng các bài) – không đè đợt khác còn đang chạy."""
        if not ids:
            return
        with self.store.lock:
            b = self.store.data.get("batch") or {}
            live = [self.store.get_item(i) for i in b.get("items", [])]
            if any(x and x["status"] in (ST_POSTING, ST_WRITING) for x in live) and set(ids) <= set(b.get("items", [])):
                return
            self.store.data["batch"] = {"started": fmt_vn(now_vn()), "by": self.user, "items": list(ids), "kind": kind,
                                        "pages": len({self.store.get_item(i)["page_id"] for i in ids if self.store.get_item(i)})}
            self.store.save()

    def _acc_of(self, q: dict) -> str:
        page = self.store.data["pages"].get(q.get("page_id")) or {}
        return page.get("browser_account") or page.get("account_id") or ""

    def due_scheduled(self, now=None) -> list[dict]:
        hm = (now or now_vn()).strftime("%Y-%m-%d %H:%M")
        ts = time.time()
        rate = self.store.data["settings"].get("fb_rate_until") or {}
        return [q for q in self.store.data["queue"] if q["status"] == ST_APPROVED and q.get("scheduled_at")
                and q["scheduled_at"] <= hm and float(q.get("post_after") or 0) <= ts and rate.get(self._acc_of(q), 0) <= ts]

    STALE_MIN = 40       # bài "Đang đăng" không nhúc nhích quá lâu (app tắt/treo giữa chừng)
    LATE_H = 6           # quá giờ hẹn bao lâu thì không tự đăng bù nữa

    def recover_stuck(self, startup: bool = False) -> int:
        """Gỡ bài kẹt ở "Đang đăng" (app bị tắt hoặc treo khi đang tải lên): chưa gửi lệnh đăng → đưa về chờ đăng;
        đã gửi lệnh đăng/hẹn → báo lỗi để người dùng kiểm tra Page (không tự đăng lại kẻo trùng)."""
        from datetime import datetime, timedelta
        from ..util import VN_TZ
        n, now = 0, now_vn()
        for q in list(self.store.data["queue"]):
            if q["status"] != ST_POSTING or q["id"] in self.active:
                continue
            steps = q.get("steps") or {}
            last = max([str((v or {}).get("at") or "") for v in steps.values()] or [""])
            if not startup:
                try:
                    if (now - datetime.strptime(last[:16], "%Y-%m-%d %H:%M").replace(tzinfo=VN_TZ)).total_seconds() < self.STALE_MIN * 60:
                        continue
                except ValueError:
                    pass
            sent = any((steps.get(k) or {}).get("st") in ("doing", "done", "error") for k in ("dang", "xacnhan"))
            late = False
            if q.get("scheduled_at"):
                t = datetime.strptime(q["scheduled_at"], "%Y-%m-%d %H:%M").replace(tzinfo=VN_TZ)
                late = now - t > timedelta(hours=self.LATE_H)
            k = next((k for k in ("xacnhan", "dang", "tai", "hen") if (steps.get(k) or {}).get("st") == "doing"), "tai")
            if sent:
                self.store.set_step(q["id"], k, "error", "App bị tắt/treo lúc đang đăng – mở Page kiểm tra trước khi đăng lại")
                self.store.update_item(q["id"], status=ST_ERROR, error="App bị tắt/treo lúc đang đăng – mở Page kiểm tra "
                                       "xem bài đã lên chưa rồi mới bấm Đăng lại")
            elif late:
                self.store.set_step(q["id"], k, "error", "Bị treo khi tải lên, đã quá giờ đăng – bấm Đăng lại nếu vẫn muốn đăng")
                self.store.update_item(q["id"], status=ST_ERROR, error="Bị treo khi tải video lên (chưa đăng), đã quá giờ hẹn "
                                       f"{q['scheduled_at'][11:]} {q['scheduled_at'][8:10]}/{q['scheduled_at'][5:7]} – "
                                       "bấm Đăng lại nếu vẫn muốn đăng")
            else:
                self.store.set_step(q["id"], k, "wait", "Bị ngắt khi đang tải lên (chưa đăng) – app tự làm lại")
                self.store.update_item(q["id"], status=ST_APPROVED, error="")
            self._event(f"Gỡ bài bị kẹt: {q['file']}", "LỖI")
            n += 1
        return n

    def publish_approved(self, due_only: bool = False) -> int:
        """Đăng lần lượt mọi bài 'Đã duyệt' (bài hẹn giờ chỉ đăng khi tới giờ), giãn cách, không vượt số bài/Page/ngày."""
        n = 0
        with self.busy:
            S = self.store.data["settings"]
            gap = int(S.get("gap_sec") or GAP_BETWEEN_POSTS_SEC)
            hm = now_vn().strftime("%Y-%m-%d %H:%M")
            ts = time.time()
            rate = S.get("fb_rate_until") or {}
            todo = [q for q in self.store.data["queue"] if q["status"] == ST_APPROVED
                    and (not q.get("scheduled_at") or q["scheduled_at"] <= hm)
                    and (not due_only or q.get("scheduled_at"))
                    and float(q.get("post_after") or 0) <= ts
                    and rate.get(self._acc_of(q), 0) <= ts]
            todo.sort(key=lambda q: (q.get("scheduled_at") or "", q.get("plan_at") or "", q.get("seq") or 0))
            self._batch([q["id"] for q in todo], "dang")
            for q in todo:
                cur = self.store.get_item(q["id"])
                if not cur or cur["status"] != ST_APPROVED:      # đã bị bỏ duyệt / xoá trong lúc đang chạy đợt
                    continue
                why = self.limit_reason(q["page_id"])
                if why:
                    self._event(f"{self.store.data['pages'].get(q['page_id'], {}).get('name')}: {why} – để {q['file']} sang ngày sau", "BỎ QUA")
                    continue
                if n:
                    # chờ ngẫu nhiên quanh mức đã đặt (60%–160%) để nhịp đăng không đều như máy
                    self.sleep(round(random.uniform(gap * 0.6, gap * 1.6)) if S.get("gap_jitter", True) else gap)
                    cur = self.store.get_item(q["id"])
                    if not cur or cur["status"] != ST_APPROVED:
                        continue
                self.publish(q["id"])
                n += 1
        return n

    def batch(self, page_ids: list[str], per_page: int, caption_mode: str | None = None, publish: bool = True,
              post_type: str | None = None, schedule_start: str = "", schedule_every: int = 0) -> dict:
        """'Tạo Reels' hàng loạt như ReelHub: lấy N video mới mỗi Page → mô tả → duyệt sẵn → đăng lần lượt."""
        ids, made = [], []
        page_ids = list(page_ids)
        if self.store.data["settings"].get("shuffle_pages", True):
            random.shuffle(page_ids)                 # thứ tự Page khác nhau mỗi đợt
        with self.store.lock:
            self.store.data["batch"] = {"started": fmt_vn(now_vn()), "by": self.user, "items": [], "pages": len(page_ids)}
            self.store.save()
        for pid in page_ids:
            page = self.store.data["pages"].get(pid)
            if not page:
                continue
            why = self.store.excluded(pid)
            if why:
                self._event(f"{page.get('name')}: {why}", "BỎ QUA")
                continue
            try:
                items = self.prepare(pid, per_page, approve=publish, caption_mode=caption_mode, post_type=post_type,
                                     write=False)        # tạo ngay đủ bài (Đang viết nội dung) để thấy hết
                made += items
                ids += [i["id"] for i in items]
            except Exception as e:  # noqa: BLE001
                self._event(f"{page.get('name')}: {e}", "LỖI")
            with self.store.lock:
                self.store.data["batch"]["items"] = list(ids)
                self.store.save()
        if schedule_start and made:
            self.store.set_schedule([i["id"] for i in made], schedule_start, schedule_every)
            self._event(f"Đã hẹn giờ {len(made)} bài, bắt đầu {schedule_start.replace('T', ' ')}"
                        + (f", cách nhau {schedule_every} phút" if schedule_every else ""))
        self.prewarm(made, caption_mode)
        for it in made:
            page = self.store.data["pages"].get(it["page_id"])
            cur = self.store.get_item(it["id"])
            if page and cur:
                try:
                    self._write(cur, page, "", publish, caption_mode)
                except Exception as e:  # noqa: BLE001
                    self._event(f"{page.get('name')}: {e}", "LỖI")
        if publish and ids:
            if schedule_start:
                self.fb_schedule_pending()
            self.publish_approved()
        return {"items": len(ids)}

    # ---------------- Tạo Reels 2 bước (như ReelHub): chọn Page → lịch đăng & xem lại
    @staticmethod
    def plan_times(n: int, day: str, times: list[str]) -> list[str]:
        """Giờ cho n video của 1 Page: 1 khung → mọi video cùng khung trong ngày; ≥2 khung → mỗi khung 1 video,
        hết khung thì sang ngày sau."""
        from datetime import datetime, timedelta
        times = sorted({t for t in times if re.fullmatch(r"\d{2}:\d{2}", t or "")})
        if not times or not day:
            return [""] * n
        d0 = datetime.strptime(day, "%Y-%m-%d")
        out = []
        for i in range(n):
            if len(times) == 1:
                out.append(f"{d0:%Y-%m-%d} {times[0]}")
            else:
                out.append(f"{d0 + timedelta(days=i // len(times)):%Y-%m-%d} {times[i % len(times)]}")
        return out

    @staticmethod
    def plan_order(per_page: dict, order: str) -> list:
        """order='round': A1 B1 C1 A2 B2… (so le giữa các Page); 'page': A1 A2 B1 B2… (hết Page này rồi sang Page khác)."""
        keys = list(per_page)
        if order == "page":
            return [(k, i) for k in keys for i in range(len(per_page[k]))]
        out, i = [], 0
        while any(i < len(per_page[k]) for k in keys):
            out += [(k, i) for k in keys if i < len(per_page[k])]
            i += 1
        return out

    def plan_preview(self, page_ids: list[str], per_page: int, mode: str = "now", day: str = "", times=None,
                     order: str = "round", post_type: str = "") -> dict:
        """Xem trước: mỗi Page lấy video nào, đăng lúc mấy giờ, Page nào thiếu video và vì sao. Chưa tạo bài nào."""
        from datetime import datetime, timedelta
        from ..util import VN_TZ
        S = self.store.data["settings"]
        cap = int(S.get("max_per_page_day") or 0)
        cross = S.get("no_cross_page_dupes", True) and not (S.get("daily_on") and S.get("daily_all_pages"))
        taken: set = set()
        pages, warns, per = [], [], {}
        now = now_vn()
        for pid in page_ids:
            page = self.store.data["pages"].get(pid)
            if not page:
                continue
            why = self.store.excluded(pid)
            if why:
                warns.append(f'"{page.get("name")}": {why} – bỏ qua')
                continue
            if not self.store.rights_ok(page):
                warns.append(f'"{page.get("name")}": chưa xác nhận quyền đăng video trong thư mục nguồn – bỏ qua')
                continue
            stt = self.store.video_stats(pid, per_page, taken if cross else None)
            vids = stt["usable"]
            if cross:
                taken |= {fp for _, fp in vids}
            ts = self.plan_times(len(vids), day, times or []) if mode == "sched" else [""] * len(vids)
            kind = post_type or page.get("post_type") or "reel"
            rows = []
            for (f, fp), t in zip(vids, ts):
                note = ""
                if t:
                    at = datetime.strptime(t, "%Y-%m-%d %H:%M").replace(tzinfo=VN_TZ)
                    if at < now:
                        note = "giờ đã qua – app đăng ngay khi xếp lịch"
                    elif at < now + timedelta(minutes=12):
                        note = "sát giờ (<12 phút) – app tự đăng đúng giờ, cần mở app"
                rows.append({"page_id": pid, "path": str(f), "file": f.name, "fp": fp, "at": t, "note": note})
            per[pid] = rows
            if len(vids) < per_page:
                bits = [f"thư mục còn {stt['left']} video dùng được"] if stt["folder"] else [stt["why"] or "chưa có thư mục video"]
                for k, lbl in (("error", "nằm ở bài đăng lỗi (vào Tiến trình bấm Thử lại, hoặc xoá bài lỗi để xếp lại)"),
                               ("posted", "đã đăng"), ("scheduled", "đã có bài hẹn / đang chờ đăng"),
                               ("other_page", "đã dùng cho Page khác"), ("used_in_plan", "được chia cho Page khác trong đợt này")):
                    if stt[k]:
                        bits.append(f"{stt[k]} video {lbl}")
                warns.append(f'"{page.get("name")}" thiếu {per_page - len(vids)} video cho lịch này ({"; ".join(bits)})')
            if cap and mode == "now":
                today = sum(1 for x in self.store.data["queue"] if x["page_id"] == pid and x["status"] == ST_DONE
                            and (x.get("posted_at") or "").startswith(now.strftime("%Y-%m-%d")))
                if today + len(vids) > cap:
                    warns.append(f'"{page.get("name")}": vượt giới hạn {cap} bài/ngày – bài dư sẽ để sang ngày sau')
            pages.append({"page_id": pid, "name": page.get("name", ""), "method": page.get("method", "api"),
                          "kind": kind, "videos": rows, "folder": stt["folder"]})
        seq = self.plan_order(per, order)
        for n, (pid, i) in enumerate(seq, start=1):
            per[pid][i]["seq"] = n
        total = sum(len(p["videos"]) for p in pages)
        return {"pages": pages, "warnings": warns, "total": total, "order": order, "mode": mode}

    def plan_commit(self, items: list[dict], mode: str = "now", caption_mode: str | None = None, post_type: str = "",
                    publish: bool = True) -> dict:
        """Tạo bài đúng theo bảng 'Xem lại' (video + giờ + thứ tự) → viết mô tả → hẹn trên Facebook / đăng lần lượt."""
        plan_at = fmt_vn(now_vn())
        made, skipped = [], []
        items = sorted(items or [], key=lambda x: int(x.get("seq") or 0))
        with self.store.lock:
            self.store.data["batch"] = {"started": plan_at, "by": self.user, "items": [], "pages": len({x.get("page_id") for x in items}),
                                        "kind": "hen" if mode == "sched" else "dang"}
            self.store.save()
        for x in items:
            pid, path = x.get("page_id"), Path(x.get("path") or "")
            page = self.store.data["pages"].get(pid)
            if not page or not path.is_file():
                skipped.append(f"{path.name}: không còn file / Page")
                continue
            try:
                fp = fingerprint(path)
            except OSError:
                skipped.append(f"{path.name}: không đọc được file")
                continue
            if any(q["page_id"] == pid and q["fingerprint"] == fp and q["status"] != ST_ERROR for q in self.store.data["queue"]) \
                    or any(r["page_id"] == pid for r in self.store.data["posted"].get(fp, [])):
                skipped.append(f"{path.name}: đã có bài trên {page.get('name')}")
                continue
            it = self.store.add_queue(pid, path, fp, self.user, post_type or "")
            self.store.update_item(it["id"], plan_at=plan_at, seq=int(x.get("seq") or 0),
                                   scheduled_at=(x.get("at") or "") if mode == "sched" else "")
            if mode == "sched" and x.get("at"):
                self.store.set_step(it["id"], "lich", "done", f"Hẹn {x['at'][11:16]} ngày {x['at'][8:10]}/{x['at'][5:7]}")
            made.append(self.store.get_item(it["id"]))
            with self.store.lock:
                self.store.data["batch"]["items"] = [m["id"] for m in made]
                self.store.save()
        if skipped:
            self._event(f"Bỏ qua {len(skipped)} video khi xếp lịch: " + "; ".join(skipped[:5]), "BỎ QUA")
        self.prewarm(made, caption_mode)
        for it in made:
            page = self.store.data["pages"].get(it["page_id"])
            cur = self.store.get_item(it["id"])
            if page and cur:
                try:
                    self._write(cur, page, "", publish, caption_mode)
                except Exception as e:  # noqa: BLE001
                    self._event(f"{page.get('name')}: {e}", "LỖI")
        if publish and made:
            if mode == "sched":
                self.fb_schedule_pending()
            self.publish_approved()
        return {"items": len(made), "skipped": skipped}

    # ---------------- Lịch đăng: thao tác hàng loạt (như ReelHub)
    def _fb_edit(self, items: list[dict], op: str, ts: dict | None = None) -> dict:
        """Huỷ / dời bài đã hẹn trên Facebook, gom theo Page. Trả về {item_id: lỗi hoặc ''}."""
        out, by_page = {}, {}
        for q in items:
            by_page.setdefault(q["page_id"], []).append(q)
        br = self.browser
        if br is None:
            from .browser import worker
            br = worker()
        for pid, qs in by_page.items():
            page = self.store.data["pages"].get(pid) or {}
            acc = self.store.data["accounts"].get(page.get("browser_account") or "") or {}
            vids = [q.get("video_id") for q in qs if q.get("video_id")]
            for q in qs:
                if not q.get("video_id"):
                    out[q["id"]] = "không có mã video trên Facebook"
            if not vids:
                continue
            if not acc:
                for q in qs:
                    out.setdefault(q["id"], "Page chưa gắn tài khoản Facebook trình duyệt")
                continue
            try:
                res = br.fb_video_edit(acc.get("browser_key") or f"fb_{acc['id']}", pid, vids, op,
                                       {q["video_id"]: (ts or {}).get(q["id"], 0) for q in qs if q.get("video_id")},
                                       page_token=self.store.page_token(pid) or "")
            except Exception as e:  # noqa: BLE001
                res = {v: str(e)[:200] for v in vids}
            for q in qs:
                if q.get("video_id"):
                    out[q["id"]] = res.get(q["video_id"], "không rõ kết quả")
        return out

    def _unpost(self, q: dict):
        """Bỏ ghi nhận 'đã đăng/đã hẹn' để video dùng lại được cho Page này."""
        with self.store.lock:
            lst = self.store.data["posted"].get(q["fingerprint"], [])
            self.store.data["posted"][q["fingerprint"]] = [r for r in lst if not (r.get("page_id") == q["page_id"]
                                                            and r.get("video_id") == q.get("video_id"))]
            if not self.store.data["posted"][q["fingerprint"]]:
                self.store.data["posted"].pop(q["fingerprint"], None)
            self.store.save()

    def sched_action(self, ids: list[str], op: str, minutes: int = 0) -> dict:
        """op: retry (thử lại bài lỗi) · move (dời lịch N phút) · cancel (huỷ lịch) · remove (xoá khỏi danh sách)."""
        from datetime import datetime, timedelta
        from ..util import VN_TZ
        qs = [q for q in (self.store.get_item(i) for i in ids) if q]
        done, notes = 0, []
        if op == "retry":
            for q in qs:
                if q["status"] != ST_ERROR:
                    continue
                past = q.get("scheduled_at") and q["scheduled_at"] < now_vn().strftime("%Y-%m-%d %H:%M")
                self.store.update_item(q["id"], status=ST_APPROVED, error="", fb_sched_fail="", fb_sched_retried=False,
                                       scheduled_at="" if past else q.get("scheduled_at", ""))
                self.store.set_step(q["id"], "lich", "done", "Thử lại từ Lịch đăng")
                done += 1
            if done:
                threading.Thread(target=lambda: (self.fb_schedule_pending(), self.publish_approved()), daemon=True,
                                 name="retry-errors").start()
            return {"done": done, "notes": notes}
        if op == "move":
            if not minutes:
                raise ValueError("Nhập số phút cần dời (âm = đưa lên sớm hơn)")
            fb_items, ts = [], {}
            for q in qs:
                if not q.get("scheduled_at"):
                    continue
                t = datetime.strptime(q["scheduled_at"], "%Y-%m-%d %H:%M") + timedelta(minutes=minutes)
                new = f"{t:%Y-%m-%d %H:%M}"
                if q["status"] == ST_FBSCHED:
                    at = t.replace(tzinfo=VN_TZ)
                    if at < now_vn() + timedelta(minutes=11):
                        notes.append(f"{q['file']}: giờ mới quá sát – Facebook cần hẹn trước ≥ 10 phút")
                        continue
                    fb_items.append(q)
                    ts[q["id"]] = int(at.timestamp())
                    q["_new"] = new
                elif q["status"] in (ST_APPROVED, ST_REVIEW, ST_WRITING):
                    self.store.update_item(q["id"], scheduled_at=new, fb_sched_fail="")
                    self.store.set_step(q["id"], "lich", "done", f"Dời lịch sang {new[11:16]} {new[8:10]}/{new[5:7]}")
                    done += 1
            for iid, err in self._fb_edit(fb_items, "move", ts).items():
                q = next(x for x in fb_items if x["id"] == iid)
                if err:
                    notes.append(f"{q['file']}: Facebook chưa dời được ({err})")
                else:
                    self.store.update_item(iid, scheduled_at=q["_new"])
                    self.store.set_step(iid, "hen", "done", f"Đã dời lịch trên Facebook sang {q['_new'][11:16]} {q['_new'][8:10]}/{q['_new'][5:7]}")
                    done += 1
            if done:
                threading.Thread(target=self.fb_schedule_pending, daemon=True, name="move-sched").start()
            return {"done": done, "notes": notes}
        if op == "cancel":
            fb_items = [q for q in qs if q["status"] == ST_FBSCHED]
            for q in qs:
                if q["status"] == ST_APPROVED or (q["status"] == ST_REVIEW and q.get("scheduled_at")):
                    self.store.update_item(q["id"], status=ST_REVIEW, scheduled_at="")
                    self.store.set_step(q["id"], "lich", "skip", "Đã huỷ lịch – bài về Chờ duyệt")
                    done += 1
            for iid, err in self._fb_edit(fb_items, "delete").items():
                q = next(x for x in fb_items if x["id"] == iid)
                if err:
                    notes.append(f"{q['file']}: Facebook chưa huỷ được ({err})")
                    continue
                self._unpost(q)
                self.store.update_item(iid, status=ST_REVIEW, scheduled_at="", video_id="", url="")
                self.store.set_step(iid, "hen", "skip", "Đã huỷ bài hẹn trên Facebook – bài về Chờ duyệt")
                done += 1
            return {"done": done, "notes": notes}
        if op == "remove":
            keep_ids = set()
            for q in qs:
                if q["status"] == ST_POSTING:
                    notes.append(f"{q['file']}: đang đăng – không xoá")
                    keep_ids.add(q["id"])
            with self.store.lock:
                before = len(self.store.data["queue"])
                self.store.data["queue"] = [q for q in self.store.data["queue"] if q["id"] not in set(ids) or q["id"] in keep_ids]
                done = before - len(self.store.data["queue"])
                self.store.save()
            return {"done": done, "notes": notes}
        raise ValueError("Thao tác không hợp lệ")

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
            if not p.get("enabled") or not self.store.source_folder(p)[0] or not self.store.rights_ok(p):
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
            if self.store.excluded(pid):
                continue
            try:
                items = self.prepare(pid, int(page.get("per_run") or 1))
                done += len(items)
            except Exception as e:  # noqa: BLE001
                self._event(f"{page.get('name')}: lịch {t} lỗi – {e}", "LỖI")
        if done:
            self.publish_approved()
        return done

    @property
    def plan(self):
        if getattr(self, "_plan", None) is None:
            from .plan import DailyPlan
            self._plan = DailyPlan(self)
        return self._plan

    def start_scheduler(self, interval: int = 60):
        def loop():
            try:
                self.recover_stuck(startup=True)
            except Exception:  # noqa: BLE001
                pass
            while True:
                try:
                    self.recover_stuck()
                except Exception:  # noqa: BLE001
                    pass
                if self.paused():
                    time.sleep(interval)
                    continue
                try:
                    self.run_due()
                except Exception:  # noqa: BLE001
                    self._event("Lịch tự đăng lỗi: " + traceback.format_exc(limit=2), "LỖI")
                try:
                    if not self.busy.locked():
                        self.fb_schedule_pending()
                except Exception:  # noqa: BLE001
                    self._event("Hẹn trên Facebook lỗi: " + traceback.format_exc(limit=2), "LỖI")
                try:
                    if self.due_scheduled() and not self.busy.locked():
                        self.publish_approved(due_only=True)
                except Exception:  # noqa: BLE001
                    self._event("Đăng theo giờ hẹn lỗi: " + traceback.format_exc(limit=2), "LỖI")
                try:
                    if not self.busy.locked():
                        self.story_pending()
                except Exception:  # noqa: BLE001
                    self._event("Đăng Story lỗi: " + traceback.format_exc(limit=2), "LỖI")
                try:
                    self.plan.tick()
                except Exception:  # noqa: BLE001
                    self._event("Lịch theo ngày lỗi: " + traceback.format_exc(limit=2), "LỖI")
                time.sleep(interval)
        threading.Thread(target=loop, daemon=True, name="fb-scheduler").start()
