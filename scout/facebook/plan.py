"""Lịch đăng theo ngày: mỗi ngày lấy toàn bộ video trong thư mục ngày-tháng-năm, ChatGPT viết mô tả AIDA cho
TỪNG video (1 lần/video), rồi đăng mỗi video lên TẤT CẢ Page đã chọn theo các khung giờ (đăng trùng giữa các Page).

Video i được gán khung giờ thứ (i mod số khung giờ): 5 video + 5 khung giờ → mỗi khung giờ 1 video lên mọi Page.

Chế độ "xoay vòng" (mode="rotate"): 1 thư mục cố định (vd 17 video cho 17 Page). Mỗi ngày mỗi Page đăng đúng 1 video,
chọn ngẫu nhiên sao cho: trong 1 ngày không có 2 Page nào đăng cùng 1 video, và mỗi Page không đăng lại video đã đăng
cho tới khi đăng hết cả thư mục (hết vòng thì bắt đầu vòng mới). Các Page được rải đều vào các khung giờ.
"""
from __future__ import annotations

import random
import threading
from pathlib import Path

from ..util import fmt_vn, now_vn
from .store import ST_APPROVED, ST_DONE, ST_ERROR, ST_REVIEW, VIDEO_EXT, fingerprint

DEFAULT_PLAN = {"enabled": False, "times": ["08:00", "11:00", "14:00", "17:00", "20:00"],
                "targets": {"all": True, "groups": [], "page_ids": []}, "post_type": "", "date": "", "videos": [],
                "runs": {}, "mode": "daily", "rot_folder": "",
                "rot": {"cycle": {}, "day": "", "assign": {}, "queued": {}}}


def match_rotation(page_ids: list[str], videos: list[str], done: dict, rng=random) -> dict:
    """Ghép mỗi Page với 1 video khác nhau (không 2 Page cùng video), ưu tiên video Page đó chưa đăng trong vòng này.

    done[page] = các video Page đã đăng trong vòng hiện tại. Page đã đăng hết thư mục → coi như vòng mới.
    Dùng ghép cặp tăng dần (Kuhn) với thứ tự ngẫu nhiên → kết quả ngẫu nhiên nhưng luôn ghép được nhiều Page nhất.
    Trả về {page: video}; Page không ghép được (ít video hơn Page) thì không có trong kết quả."""
    vids = list(videos)
    allowed = {}
    for p in page_ids:
        left = [v for v in vids if v not in set(done.get(p) or [])]
        allowed[p] = left or list(vids)                 # hết vòng → được chọn lại mọi video
        rng.shuffle(allowed[p])
    owner: dict[str, str] = {}

    def try_page(p, seen):
        for v in allowed[p]:
            if v in seen:
                continue
            seen.add(v)
            if v not in owner or try_page(owner[v], seen):
                owner[v] = p
                return True
        return False

    order = list(page_ids)
    rng.shuffle(order)
    for p in order:
        try_page(p, set())
    return {p: v for v, p in owner.items()}


def _times(v) -> list[str]:
    from ..agents.core import parse_times
    return parse_times(v)


class DailyPlan:
    def __init__(self, poster):
        self.p = poster
        self.st = poster.store
        self.lock = threading.RLock()
        self.writing = False

    @property
    def data(self) -> dict:
        d = self.st.data.setdefault("plan", {})
        for k, v in DEFAULT_PLAN.items():
            d.setdefault(k, v if not isinstance(v, (dict, list)) else type(v)(v))
        return d

    def update(self, **kw):
        with self.st.lock:
            d = self.data
            if "times" in kw:
                d["times"] = _times(kw["times"]) or d["times"]
            if "enabled" in kw:
                d["enabled"] = bool(kw["enabled"])
            if kw.get("post_type") in ("", "reel", "video"):
                d["post_type"] = kw["post_type"]
            changed = False
            if kw.get("mode") in ("daily", "rotate") and kw["mode"] != d.get("mode"):
                d["mode"], changed = kw["mode"], True
            if "rot_folder" in kw and str(kw["rot_folder"] or "").strip() != d.get("rot_folder", ""):
                d["rot_folder"], changed = str(kw["rot_folder"] or "").strip(), True
                d["videos"] = []
            if isinstance(kw.get("targets"), dict):
                t = kw["targets"]
                new_t = {"all": bool(t.get("all")), "groups": [str(x) for x in t.get("groups") or []],
                         "page_ids": [str(x) for x in t.get("page_ids") or []]}
                changed = changed or new_t != d["targets"]
                d["targets"] = new_t
            if changed or "times" in kw:
                self._rot()["day"] = ""                   # xếp lại phần chưa đăng hôm nay
            self._assign_slots()
            self.st.save()
        return d

    # ---------------------------------------------------------------- đối tượng
    def target_pages(self) -> list[dict]:
        t = self.data["targets"]
        pages = self.st.data["pages"].values()
        if not t.get("all"):
            ids, groups = set(t.get("page_ids") or []), set(t.get("groups") or [])
            pages = [p for p in pages if p["id"] in ids or (p.get("group") and p.get("group") in groups)]
        return [p for p in pages if p.get("enabled", True) and not self.st.excluded(p["id"])]

    def rotating(self) -> bool:
        return self.data.get("mode") == "rotate"

    def _rot(self) -> dict:
        r = self.data.setdefault("rot", {})
        for k, v in DEFAULT_PLAN["rot"].items():
            r.setdefault(k, type(v)(v) if isinstance(v, dict) else v)
        return r

    def _folder(self, day) -> Path | None:
        if self.rotating():
            f = Path(self.data.get("rot_folder") or "")
            return f if self.data.get("rot_folder") and f.is_dir() else None
        return self.st.daily_dir(day)

    # ---------------------------------------------------------------- video hôm nay
    def refresh(self, day=None) -> dict:
        """Đồng bộ danh sách video với thư mục ngày (giữ mô tả đã viết, video mới thêm vào cuối)."""
        day = day or now_vn()
        d = self.data
        folder = self._folder(day)
        with self.st.lock:
            if d.get("date") != f"{day:%d-%m-%Y}":
                d["date"] = f"{day:%d-%m-%Y}"
                if not self.rotating():                 # thư mục xoay vòng cố định → giữ danh sách + mô tả
                    d["videos"] = []
            old = {v["fp"]: v for v in d["videos"]}
            vids = []
            if folder:
                files = sorted((f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in VIDEO_EXT),
                               key=lambda f: (f.stat().st_mtime, f.name))
                for f in files:
                    try:
                        fp = fingerprint(f)
                    except OSError:
                        continue
                    v = old.get(fp) or {"fp": fp, "title": "", "caption": "", "hashtags": [], "script": "",
                                        "writer": "", "error": ""}
                    v.update(path=str(f), file=f.name)
                    vids.append(v)
            d["videos"] = vids
            d["folder"] = str(folder or "")
            self._assign_slots()
            self.st.save()
        return d

    def _assign_slots(self):
        times = self.data["times"] or ["08:00"]
        for i, v in enumerate(self.data["videos"]):
            v["slot"] = "" if self.rotating() else times[i % len(times)]

    # ---------------------------------------------------------------- xoay vòng
    def rotation(self, day=None) -> dict:
        """Phân công hôm nay {page_id: {"fp", "slot"}} – tính 1 lần/ngày (tính lại phần chưa đăng khi đổi cài đặt)."""
        day = day or now_vn()
        key = f"{day:%d-%m-%Y}"
        with self.st.lock:
            r = self._rot()
            if r.get("day") == key:
                return r["assign"]
            queued = r["queued"] if r["queued"].get("_day") == key else {"_day": key}
            r["queued"] = queued
            keep = {pid: a for pid, a in (r["assign"] if r.get("assign_day") == key else {}).items() if pid in queued}
            fps = [v["fp"] for v in self.data["videos"]]
            pages = sorted(p["id"] for p in self.target_pages() if p["id"] not in keep)
            free = [f for f in fps if f not in {a["fp"] for a in keep.values()}]
            m = match_rotation(pages, free, r["cycle"])
            times = self.data["times"] or ["08:00"]
            order = list(m)
            random.shuffle(order)                        # rải đều các Page vào các khung giờ
            assign = dict(keep)
            for i, pid in enumerate(order):
                assign[pid] = {"fp": m[pid], "slot": times[i % len(times)]}
            r.update(day=key, assign_day=key, assign=assign)
            self.st.save()
            return assign

    def _queue_rotation(self, slot: str, now) -> int:
        self.refresh(now)
        assign = self.rotation(now)
        r = self._rot()
        vids = {v["fp"]: v for v in self.data["videos"]}
        pages = {p["id"]: p for p in self.target_pages()}
        n = 0
        for pid, a in sorted(assign.items()):
            # khung giờ <= khung đang chạy: Page bị xếp lại vào khung đã qua (đổi cài đặt giữa ngày) vẫn được đăng
            if (a.get("slot") or "") > slot or pid in r["queued"] or pid not in pages or a["fp"] not in vids:
                continue
            v = vids[a["fp"]]
            if not v.get("caption") and self.p.writer:
                try:
                    self.write_one(v)
                except Exception as e:  # noqa: BLE001
                    self.p._event(f"ChatGPT chưa viết được {v['file']}: {e} – dùng mô tả gốc", "LỖI")
            n += self._queue([v], [pages[pid]], repeat_ok=True)
            with self.st.lock:
                r["queued"][pid] = a["fp"]
                cyc = r["cycle"].setdefault(pid, [])
                if a["fp"] in cyc or not set(vids) - set(cyc):
                    cyc.clear()                                     # đã đăng hết thư mục → vòng mới
                cyc.append(a["fp"])
                self.st.save()
        if n:
            self.p._event(f"Xoay vòng {slot}: {n} Page × 1 video (không trùng nhau)")
        return n

    def write_all(self, force: bool = False) -> int:
        """ChatGPT viết mô tả AIDA cho các video chưa có mô tả (hoặc tất cả nếu force)."""
        self.refresh()
        if not self.p.writer:
            raise RuntimeError("Chưa có khóa OpenAI (ChatGPT) trong Cài đặt")
        n = 0
        self.writing = True
        try:
            todo = [v for v in list(self.data["videos"]) if force or not v.get("caption")]

            def one(v):
                try:
                    gen = self.p.ai_caption(Path(v["path"]), v["fp"], force=force)
                    with self.st.lock:
                        v.update(title=gen.get("title") or "", caption=gen.get("caption") or "",
                                 hashtags=gen.get("hashtags") or [], script=gen.get("script") or "",
                                 variants=gen.get("variants") or [], writer=gen.get("writer") or "ChatGPT", error="")
                        self.st.save()
                    self.p._event(f"ChatGPT đã viết mô tả AIDA cho {v['file']}")
                    return 1
                except Exception as e:  # noqa: BLE001
                    with self.st.lock:
                        v["error"] = f"{type(e).__name__}: {e}"[:300]
                        self.st.save()
                    self.p._event(f"ChatGPT chưa viết được {v['file']}: {e}", "LỖI")
                    return 0
            if todo:
                from concurrent.futures import ThreadPoolExecutor
                with ThreadPoolExecutor(max_workers=min(3, len(todo))) as ex:   # 3 video cùng lúc
                    n = sum(ex.map(one, todo))
        finally:
            self.writing = False
        return n

    def set_caption(self, fp: str, caption: str, title: str | None = None, idx: int = 0):
        """idx 0 = bài chính, 1.. = các phiên bản khác; để trống phiên bản = bỏ phiên bản đó."""
        with self.st.lock:
            for v in self.data["videos"]:
                if v["fp"] == fp:
                    if idx <= 0:
                        v["caption"] = caption
                    else:
                        vs = list(v.get("variants") or [])
                        while len(vs) < idx:
                            vs.append("")
                        vs[idx - 1] = caption
                        v["variants"] = [x for x in vs if x.strip()]
                    if title is not None:
                        v["title"] = title
                    v["writer"] = "Đã sửa tay"
                    cache = self.st.data.setdefault("captions", {})
                    cache[fp] = {**cache.get(fp, {}), "caption": v["caption"], "title": v["title"],
                                 "hashtags": v.get("hashtags", []), "variants": v.get("variants", [])}
            self.st.save()

    # ---------------------------------------------------------------- đăng theo khung giờ
    def due(self, now=None) -> list[str]:
        d = self.data
        if not d.get("enabled"):
            return []
        now = now or now_vn()
        hm, key = now.strftime("%H:%M"), now.strftime("%d-%m-%Y")
        return [t for t in d["times"] if t <= hm and f"{key}|{t}" not in d["runs"]]

    def queue_slot(self, slot: str, now=None) -> int:
        """Đưa các video của khung giờ vào hàng chờ cho mọi Page (đã duyệt sẵn). Trả về số bài."""
        now = now or now_vn()
        self.refresh(now)
        d = self.data
        with self.st.lock:
            d["runs"][f"{now:%d-%m-%Y}|{slot}"] = fmt_vn(now_vn())
            for k in sorted(d["runs"])[:-60]:
                d["runs"].pop(k, None)
            self.st.save()
        if self.rotating():
            return self._queue_rotation(slot, now)
        vids = [v for v in d["videos"] if v.get("slot") == slot]
        if not vids:
            return 0
        for v in vids:
            if not v.get("caption") and self.p.writer:
                try:
                    self.write_one(v)
                except Exception as e:  # noqa: BLE001
                    self.p._event(f"ChatGPT chưa viết được {v['file']}: {e} – dùng mô tả gốc", "LỖI")
        pages = self.target_pages()
        n = self._queue(vids, pages)
        self.p._event(f"Lịch theo ngày {slot}: {len(vids)} video × {len(pages)} Page → {n} bài vào hàng chờ")
        return n

    def _queue(self, vids: list[dict], pages: list[dict], approve: bool = True, repeat_ok: bool = False) -> int:
        """Đưa từng video vào hàng chờ cho từng Page (bỏ Page đã đăng/đang chờ video đó).
        repeat_ok: xoay vòng sang vòng mới – Page được đăng lại video đã đăng ở vòng trước."""
        from . import content as content_mod
        from .graph import messenger_link
        from .poster import pick_variant
        d = self.data
        if self.st.data["settings"].get("shuffle_pages", True):
            random.shuffle(pages)                    # mỗi khung giờ đăng các Page theo thứ tự khác nhau
        n = 0
        for v in vids:
            done_pages = set() if repeat_ok else {e["page_id"] for e in self.st.data["posted"].get(v["fp"], [])}
            skip = (ST_ERROR, ST_DONE) if repeat_ok else (ST_ERROR,)
            pending = {q["page_id"] for q in self.st.data["queue"] if q["fingerprint"] == v["fp"] and q["status"] not in skip}
            for page in pages:
                if page["id"] in done_pages or page["id"] in pending or not self.st.rights_ok(page):
                    continue
                g0 = {"title": v.get("title"), "caption": v.get("caption"), "hashtags": v.get("hashtags") or [],
                      "variants": v.get("variants") or [], "writer": v.get("writer") or ""}
                if not v.get("caption"):
                    gen = content_mod.original(Path(v["path"]), page)
                elif v.get("writer") == "Đã sửa tay" and v.get("variants"):
                    gen = pick_variant(g0, page["id"])          # đã tự viết các phiên bản → dùng đúng bản đã viết
                else:
                    gen = self.p.page_caption(g0, v["fp"], page)
                link = messenger_link(page) if self.st.data["settings"].get("msg_link", True) else ""
                title, caption = content_mod.compose(gen, page, link)
                item = self.st.add_queue(page["id"], Path(v["path"]), v["fp"], self.p.user or "Lịch theo ngày",
                                         d.get("post_type") or "")
                self.st.update_item(item["id"], title=title, caption=caption, status=ST_APPROVED if approve else ST_REVIEW, product=title,
                                    script=v.get("script", ""), writer="Lịch theo ngày · " + (v.get("writer") or "mô tả gốc"))
                n += 1
        return n

    def queue_video(self, fp: str, page_ids: list[str] | None = None, approve: bool = True) -> int:
        """Đăng ngay MỘT video của hôm nay lên các Page đã chọn trong lịch (hoặc danh sách page_ids)."""
        self.refresh()
        v = next((x for x in self.data["videos"] if x["fp"] == fp), None)
        if v is None:
            raise KeyError("Không còn video này trong thư mục hôm nay")
        if not v.get("caption") and self.p.writer:
            try:
                self.write_one(v)
            except Exception as e:  # noqa: BLE001
                with self.st.lock:
                    v["error"] = f"{type(e).__name__}: {e}"[:300]
                    self.st.save()
                raise RuntimeError(f"ChatGPT chưa viết được mô tả cho {v['file']} ({e}) – CHƯA đăng. "
                                   "Bấm '✍ ChatGPT viết mô tả' hoặc tự gõ mô tả rồi Lưu, sau đó đăng lại.") from e
        if page_ids:
            want = set(page_ids)
            pages = [p for p in self.st.data["pages"].values() if p["id"] in want and not self.st.excluded(p["id"])]
        else:
            pages = self.target_pages()
        n = self._queue([v], pages, approve)
        self.p._event(f"Đăng ngay {v['file']}: {len(pages)} Page → {n} bài vào hàng chờ")
        return n

    def write_one(self, v: dict):
        gen = self.p.ai_caption(Path(v["path"]), v["fp"])
        with self.st.lock:
            v.update(title=gen.get("title") or "", caption=gen.get("caption") or "", hashtags=gen.get("hashtags") or [],
                     script=gen.get("script") or "", variants=gen.get("variants") or [],
                     writer=gen.get("writer") or "ChatGPT", error="")
            self.st.save()

    def tick(self, now=None) -> int:
        total = 0
        for slot in self.due(now):
            total += self.queue_slot(slot, now)
        if total:
            threading.Thread(target=self.p.publish_approved, daemon=True, name="plan-publish").start()
        return total

    def summary(self) -> dict:
        d = self.data
        pages = self.target_pages()
        stats = []
        for v in d["videos"]:
            posted = {e["page_id"] for e in self.st.data["posted"].get(v["fp"], [])}
            errs = sum(1 for q in self.st.data["queue"] if q["fingerprint"] == v["fp"] and q["status"] == ST_ERROR)
            waiting = sum(1 for q in self.st.data["queue"] if q["fingerprint"] == v["fp"] and q["status"] not in (ST_DONE, ST_ERROR))
            stats.append({**v, "posted": len(posted & {p["id"] for p in pages}), "errors": errs, "waiting": waiting})
        cap = int(self.st.data["settings"].get("max_per_page_day") or 0)
        out = {**{k: d[k] for k in ("enabled", "times", "targets", "post_type", "date")}, "folder": d.get("folder", ""),
               "videos": stats, "pages": len(pages), "posts_per_day": len(pages) * len(d["videos"]),
               "cap": cap, "writing": self.writing, "mode": d.get("mode", "daily"), "rot_folder": d.get("rot_folder", "")}
        if self.rotating():
            assign, r = (self.rotation() if d["videos"] else {}), self._rot()
            names = {fp: v["file"] for fp, v in ((v["fp"], v) for v in d["videos"])}
            n = len(d["videos"])
            rows = []
            import re as _re
            nat = lambda p: [int(t) if t.isdigit() else t.lower() for t in _re.split(r"(\d+)", p.get("name", ""))]  # noqa: E731
            for p in sorted(pages, key=nat):
                a = assign.get(p["id"])
                cyc = [f for f in r["cycle"].get(p["id"], []) if f in names]
                rows.append({"page_id": p["id"], "page": p.get("name", p["id"]), "file": names.get(a["fp"], "") if a else "",
                             "slot": a["slot"] if a else "", "queued": p["id"] in r["queued"],
                             "round": f"{len(cyc)}/{n}"})
            out.update(rotation=rows, posts_per_day=min(len(pages), n))
        return out
