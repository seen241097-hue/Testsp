"""Lịch đăng theo ngày: mỗi ngày lấy toàn bộ video trong thư mục ngày-tháng-năm, ChatGPT viết mô tả AIDA cho
TỪNG video (1 lần/video), rồi đăng mỗi video lên TẤT CẢ Page đã chọn theo các khung giờ (đăng trùng giữa các Page).

Video i được gán khung giờ thứ (i mod số khung giờ): 5 video + 5 khung giờ → mỗi khung giờ 1 video lên mọi Page.

Chế độ "xoay vòng" (mode="rotate"): 1 thư mục cố định (vd 34 video cho 17 Page × 2 bài). Mỗi ngày mỗi Page đăng
rot_per_page video, chọn ngẫu nhiên sao cho: trong 1 ngày không có 2 bài nào cùng video (nếu đủ video; thiếu thì chỉ
lặp ở lượt khác, cách nhau nhiều giờ), và mỗi Page không đăng lại video đã đăng cho tới khi đăng hết cả thư mục (hết
vòng thì bắt đầu vòng mới). Giờ đăng ngẫu nhiên trong khoảng rot_from–rot_to: chia khoảng thành rot_per_page phần
(lượt 1 ở phần đầu, lượt 2 ở phần sau…), trong mỗi phần các Page được rải đều nhưng giờ cụ thể ngẫu nhiên mỗi ngày.
Người dùng có thể huỷ một bài của riêng hôm nay (e["off"], Page nghỉ lượt đó, video quay lại hôm khác) hoặc bỏ hẳn một video
khỏi một Page (rot["ban"], không tính vào vòng nữa). rot_stop: Page đăng đủ vòng thì dừng, không lặp lại video.
"""
from __future__ import annotations

import copy
import random
import re
import shutil
import threading
from pathlib import Path

from ..util import fmt_vn, now_vn
from .store import ST_APPROVED, ST_DONE, ST_ERROR, ST_FBSCHED, ST_POSTING, ST_REVIEW, ST_WRITING, VIDEO_EXT, fingerprint

NO_RIGHTS = "chưa xác nhận quyền dùng video cho Page"
DEFAULT_PLAN = {"enabled": False, "times": ["08:00", "11:00", "14:00", "17:00", "20:00"],
                "targets": {"all": True, "groups": [], "page_ids": []}, "post_type": "", "date": "", "videos": [],
                "runs": {}, "mode": "daily", "rot_folder": "", "rot_from": "08:00", "rot_to": "21:00", "rot_per_page": 1,
                "rot_time_mode": "random", "rot_stop": False,
                "rot": {"cycle": {}, "day": "", "assign": {}, "queued": {}, "fixed": {}, "manual": [], "ban": {}}}
ROT_MAX_PER_PAGE = 5


def _hm(v: str, default: str) -> str:
    m = re.fullmatch(r"\s*(\d{1,2})[:hH.](\d{2})\s*", str(v or ""))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return default
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def _mins(hm: str) -> int:
    h, m = hm.split(":")
    return int(h) * 60 + int(m)


def match_capacity(need: dict, videos: list[str], done: dict, rng=random, forbid: dict | None = None) -> dict:
    """Ghép cả ngày 1 lần: Page p cần need[p] video, mọi video khác nhau (mỗi video tối đa 1 bài/ngày).
    Ưu tiên video Page chưa đăng trong vòng này; không đủ thì cho phép video Page đã đăng ở vòng (vẫn không trùng
    trong ngày). Trả về {page: [video…]} (có thể ít hơn need nếu thiếu video)."""
    vids = list(videos)
    copies = [(p, i) for p, c in need.items() for i in range(c)]
    rng.shuffle(copies)
    base = {p: [v for v in vids if v not in set((forbid or {}).get(p) or [])] for p in need}
    allowed = {}
    for c in copies:
        pref = [v for v in base[c[0]] if v not in set(done.get(c[0]) or [])]
        rng.shuffle(pref)
        allowed[c] = pref
    owner: dict[str, tuple] = {}

    def try_copy(c, seen):
        for v in allowed[c]:
            if v in seen:
                continue
            seen.add(v)
            if v not in owner or try_copy(owner[v], seen):
                owner[v] = c
                return True
        return False

    for c in copies:
        try_copy(c, set())
    matched = set(owner.values())
    for c in copies:                               # bậc 2: Page đã đăng hết vòng → cho chọn lại video cũ
        if c not in matched:
            extra = [v for v in base[c[0]] if v not in allowed[c]]
            rng.shuffle(extra)
            allowed[c] = allowed[c] + extra
            if try_copy(c, set()):
                matched = set(owner.values())
    out: dict[str, list] = {}
    for v, (p, _) in owner.items():
        out.setdefault(p, []).append(v)
    return out


def rot_times(n_pages: int, j: int, k: int, start: str, end: str, rng=random) -> list[str]:
    """Giờ ngẫu nhiên cho n_pages bài của lượt j (trong k lượt): lượt j nằm ở phần thứ j của khoảng giờ;
    trong phần đó mỗi bài 1 ô nhỏ riêng (rải đều) và giờ cụ thể ngẫu nhiên trong ô."""
    a, b = _mins(start), _mins(end)
    if b <= a:
        b = a + 1
    lo, hi = a + (b - a) * j / k, a + (b - a) * (j + 1) / k
    out = []
    for i in range(n_pages):
        c0 = lo + (hi - lo) * i / max(1, n_pages)
        c1 = lo + (hi - lo) * (i + 1) / max(1, n_pages)
        t = int(rng.uniform(c0, max(c0, c1 - 1e-6)))
        t = min(max(t, a), 23 * 60 + 59)
        out.append(f"{t // 60:02d}:{t % 60:02d}")
    return out


def _hhmm(t: float) -> str:
    t = min(max(int(t), 0), 23 * 60 + 59)
    return f"{t // 60:02d}:{t % 60:02d}"


def _nat(p: dict) -> list:
    """Khoá sắp xếp theo tên Page, số so theo giá trị (Page 2 trước Page 10)."""
    return [(0, int(t), "") if t.isdecimal() else (1, 0, t.lower()) for t in re.split(r"(\d+)", p.get("name") or "") if t]


def spread_times(n: int, taken: list[str], j: int, k: int, start: str, end: str) -> list[str]:
    """n giờ cố định cho lượt j: chưa có giờ nào → rải đều; đã có → chen vào khoảng trống lớn nhất."""
    a, b = _mins(start), _mins(end)
    if b <= a:
        b = a + 1
    lo, hi = a + (b - a) * j / k, a + (b - a) * (j + 1) / k
    if not taken:
        return [_hhmm(lo + (hi - lo) * i / n) for i in range(n)]
    used, out = sorted(_mins(t) for t in taken), []
    for _ in range(n):
        pts = [lo] + [t for t in used if lo < t < hi] + [hi]
        g = max(range(len(pts) - 1), key=lambda i: pts[i + 1] - pts[i])
        t = int((pts[g] + pts[g + 1]) / 2)
        out.append(_hhmm(t))
        used = sorted(used + [t])
    return out


def match_rotation(page_ids: list[str], videos: list[str], done: dict, rng=random, forbid: dict | None = None) -> dict:
    """Ghép mỗi Page với 1 video khác nhau (không 2 Page cùng video), ưu tiên video Page đó chưa đăng trong vòng này.

    done[page] = các video Page đã đăng trong vòng hiện tại. Page đã đăng hết thư mục → coi như vòng mới.
    Dùng ghép cặp tăng dần (Kuhn) với thứ tự ngẫu nhiên → kết quả ngẫu nhiên nhưng luôn ghép được nhiều Page nhất.
    forbid[page] = video tuyệt đối không được chọn cho Page đó (vd video Page đã nhận hôm nay).
    Trả về {page: video}; Page không ghép được (ít video hơn Page) thì không có trong kết quả."""
    vids = list(videos)
    allowed = {}
    for p in page_ids:
        ok = [v for v in vids if v not in set((forbid or {}).get(p) or [])]
        left = [v for v in ok if v not in set(done.get(p) or [])]
        allowed[p] = left or ok                         # hết vòng → được chọn lại mọi video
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
            if k not in d:
                d[k] = copy.deepcopy(v)                  # không dùng chung dict/list mặc định giữa các kho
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
            changed = window = retime = False
            if kw.get("mode") in ("daily", "rotate") and kw["mode"] != d.get("mode"):
                d["mode"], changed = kw["mode"], True
            if "rot_folder" in kw and str(kw["rot_folder"] or "").strip() != d.get("rot_folder", ""):
                d["rot_folder"], changed = str(kw["rot_folder"] or "").strip(), True
                d["videos"] = []
            for k, dflt in (("rot_from", "08:00"), ("rot_to", "21:00")):
                if k in kw:
                    v = _hm(kw[k], d.get(k) or dflt)
                    window, d[k] = window or v != d.get(k), v
            if "rot_per_page" in kw:
                try:
                    v = min(ROT_MAX_PER_PAGE, max(1, int(kw["rot_per_page"])))
                except (TypeError, ValueError):
                    v = d.get("rot_per_page", 1)
                if v != d.get("rot_per_page"):
                    changed = window = True
                d["rot_per_page"] = v
            r = self._rot()
            tm = kw.get("rot_time_mode")
            if tm in ("random", "fixed") and tm != d["rot_time_mode"]:
                d["rot_time_mode"], retime = tm, tm == "fixed"
                changed = changed or tm == "random"
            if "rot_stop" in kw and bool(kw["rot_stop"]) != d["rot_stop"]:
                d["rot_stop"], k = bool(kw["rot_stop"]), int(d.get("rot_per_page") or 1)
                # chỉ xếp lại hôm nay khi cần: có bài sắp lặp video cũ, hoặc có Page đang nghỉ vì đã đủ vòng
                changed = changed or any(
                    any(e["fp"] in self.done(pid) and self._qkey(pid, e["j"]) not in r["queued"] and not e.get("off") for e in es)
                    if d["rot_stop"] else len(es) < k
                    for pid, es in ((p["id"], r["assign"].get(p["id"]) or []) for p in self.target_pages()) if isinstance(es, list))
            if kw.get("rot_fixed_reset"):
                r["fixed"], r["manual"], retime = {}, [], True
            if window:                                    # đổi khoảng giờ: chia lại, giữ giờ người dùng tự đặt
                r["fixed"] = {q: t for q, t in r["fixed"].items() if q in r["manual"]}
                if d["rot_time_mode"] == "fixed":
                    retime = True                         # chỉ đổi giờ, không bốc lại video
                else:
                    changed = True
            if isinstance(kw.get("rot_fixed"), dict):     # {"page" / "page#j": "HH:MM"} người dùng tự đặt
                for q, t in kw["rot_fixed"].items():
                    t = _hm(t, "")
                    if t and str(q).split("#")[0] in self.st.data["pages"]:
                        r["fixed"][str(q)], retime = t, True
                        r["manual"] = sorted({*r["manual"], str(q)})
            if isinstance(kw.get("targets"), dict):
                t = kw["targets"]
                new_t = {"all": bool(t.get("all")), "groups": [str(x) for x in t.get("groups") or []],
                         "page_ids": [str(x) for x in t.get("page_ids") or []]}
                changed = changed or new_t != d["targets"]
                d["targets"] = new_t
            if changed or "times" in kw:
                self._rot()["day"] = ""                   # xếp lại phần chưa đăng hôm nay
            elif retime:
                self._retime()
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
            if k not in r:
                r[k] = copy.deepcopy(v)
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
            vids, first, dups = [], {}, []
            if folder:
                files = sorted((f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in VIDEO_EXT),
                               key=lambda f: (f.stat().st_mtime, f.name))
                for f in files:
                    try:
                        fp = fingerprint(f)
                    except OSError:
                        continue
                    if self.rotating():
                        if fp in first:                  # cùng một video chép 2 lần (dù khác tên) → chỉ dùng 1 bản
                            dups.append({"file": f.name, "same": first[fp]})
                            continue
                        first[fp] = f.name
                    v = old.get(fp) or {"fp": fp, "title": "", "caption": "", "hashtags": [], "script": "",
                                        "writer": "", "error": ""}
                    v.update(path=str(f), file=f.name)
                    vids.append(v)
            d["videos"], d["dups"] = vids, dups
            d["folder"] = str(folder or "")
            self._assign_slots()
            self.st.save()
        return d

    def _assign_slots(self):
        times = self.data["times"] or ["08:00"]
        for i, v in enumerate(self.data["videos"]):
            v["slot"] = "" if self.rotating() else times[i % len(times)]

    # ---------------------------------------------------------------- xoay vòng
    @staticmethod
    def _qkey(pid: str, j: int) -> str:
        return pid if j == 0 else f"{pid}#{j}"

    def fixed_times(self) -> dict:
        """Giờ cố định {page / page#j: "HH:MM"} của mọi Page trong lịch. Giờ đã có giữ nguyên mãi; Page mới thêm được
        chen vào chỗ trống, không làm đổi giờ Page khác."""
        d = self.data
        with self.st.lock:
            r, k = self._rot(), int(d.get("rot_per_page") or 1)
            pages = sorted(self.target_pages(), key=_nat)
            out = {}
            for j in range(k):
                keys = [self._qkey(p["id"], j) for p in pages]
                miss = [q for q in keys if q not in r["fixed"]]
                auto = [r["fixed"][q] for q in keys if q in r["fixed"] and q not in r["manual"]]
                if miss:
                    r["fixed"].update(zip(miss, spread_times(len(miss), auto, j, k, d.get("rot_from") or "08:00",
                                                             d.get("rot_to") or "21:00")))
                out.update({q: r["fixed"][q] for q in keys})
            return out

    def _retime(self, before: dict | None = None):
        """Áp giờ cố định cho các bài hôm nay chưa vào hàng đăng (giữ nguyên video đã bốc). Đang bật tự đăng mà giờ mới
        đã trôi qua còn giờ cũ chưa tới → hôm nay giữ giờ cũ, để không dồn nhiều bài đăng liền một lúc."""
        r, now = self._rot(), now_vn()
        if self.data.get("rot_time_mode") != "fixed" or r.get("assign_day") != f"{now:%d-%m-%Y}":
            return
        fixed, hm = self.fixed_times(), f"{now:%H:%M}"
        for pid, es in r["assign"].items():
            for e in es if isinstance(es, list) else []:
                q = self._qkey(pid, e["j"])
                if q in r["queued"] or q not in fixed:
                    continue
                old = e.get("time") if before is None else before.get(q)
                e["time"] = old if self.data.get("enabled") and old and fixed[q] <= hm < old else fixed[q]

    def banned(self, pid: str) -> set:
        """Video đã bỏ hẳn khỏi Page: theo nội dung file, hoặc cùng tên (file được xuất lại)."""
        b = self._rot()["ban"].get(pid) or {}
        names = {n.lower() for n in b.values()}
        return {v["fp"] for v in self.data["videos"] if v["fp"] in b or v["file"].lower() in names} if b else set()

    def done(self, pid: str) -> set:
        """Video Page đã đăng: trong vòng này; ở chế độ dừng khi đủ vòng thì tính cả mọi lần đăng trước đây."""
        out = set(self._rot()["cycle"].get(pid, []))
        if self.data["rot_stop"]:
            out |= {fp for fp, es in self.st.data["posted"].items() if any(e.get("page_id") == pid for e in es)}
        return out

    def add_videos(self, src: str, go: bool = False) -> dict:
        """So thư mục nguồn với thư mục xoay vòng và lịch sử đăng (theo nội dung, không theo tên). go=True: chép video mới."""
        dest, src = self._folder(now_vn()), Path(str(src or "").strip() or "?")
        if not self.rotating() or dest is None:
            raise ValueError("Chọn thư mục video xoay vòng trước")
        if not src.is_dir():
            raise ValueError("Không mở được thư mục nguồn")
        if src.resolve() == dest.resolve():
            raise ValueError("Thư mục nguồn chính là thư mục xoay vòng – chọn thư mục chứa video mới tải về")
        self.refresh()
        with self.st.lock:
            have = {v["fp"]: v["file"] for v in self.data["videos"]}
            used = {f for f, es in self.st.data["posted"].items() if es} | {f for c in self._rot()["cycle"].values() for f in c}
        names = {f.name.lower() for f in dest.iterdir()}
        out: dict = {"src": str(src), "new": [], "have": [], "old": [], "name": [], "copied": 0, "rot_stop": self.data["rot_stop"]}
        try:
            for f in sorted((f for f in src.iterdir() if f.is_file() and f.suffix.lower() in VIDEO_EXT), key=lambda f: f.name.lower()):
                fp = fingerprint(f)
                if fp in have:
                    out["have"].append({"file": f.name, "same": have[fp]})
                elif fp in used:
                    out["old"].append({"file": f.name})
                elif f.name.lower() in names:
                    out["name"].append({"file": f.name})
                else:
                    out["new"].append({"file": f.name})
                    have[fp] = f.name
                    names.add(f.name.lower())
                    if go:
                        tmp = dest / (f.name + ".part")      # chưa chép xong thì lịch không thấy file
                        try:
                            shutil.copy2(f, tmp)
                            tmp.rename(dest / f.name)
                        finally:
                            tmp.unlink(missing_ok=True)
                        out["copied"] += 1
        except OSError as e:
            raise ValueError(f"Không chép được (đã chép {out['copied']} video): {e.strerror or e}") from e
        if go:
            self.refresh()
            self.p._event(f"Xoay vòng: thêm {out['copied']} video mới vào thư mục")
        return out

    def _pull(self, pid: str, fp: str) -> str:
        """Rút bài hôm nay khỏi hàng đăng nếu chưa đăng. Trả về lý do nếu không rút được nữa."""
        today = f"{now_vn():%Y-%m-%d}"
        mine = [q for q in self.st.data["queue"] if q["page_id"] == pid and q["fingerprint"] == fp and (q.get("created") or "")[:10] == today]
        for s, why in ((ST_POSTING, "đang đăng"), (ST_WRITING, "đang viết mô tả"), (ST_DONE, "đã đăng rồi"), (ST_FBSCHED, "đã hẹn trên Facebook")):
            if any(q["status"] == s for q in mine):
                return why
        for q in mine:
            if q["status"] in (ST_APPROVED, ST_REVIEW):
                self.st.remove_item(q["id"])
        return ""

    def confirm_rights(self) -> int:
        """Người dùng tự xác nhận có quyền đăng video của lịch lên các Page của lịch; bài hôm nay bị bỏ qua vì lý do này được chạy lại."""
        with self.st.lock:
            need = [p for p in self.target_pages() if not self.st.rights_ok(p)]
            for p in need:
                p["rights_ok"] = True
            if self.rotating():
                r = self._rot()
                for pid, es in r["assign"].items():
                    for e in es:
                        if e.get("skip") == NO_RIGHTS and self.st.rights_ok(self.st.data["pages"].get(pid) or {}):
                            e.pop("skip")
                            r["queued"].pop(self._qkey(pid, e["j"]), None)
            self.st.save()
        self.p._event(f"Lịch theo ngày: {self.p.user or 'người dùng'} đã xác nhận quyền đăng video cho {len(need)} Page")
        return len(need)

    def choose(self, page_id: str, fp: str, op: str) -> str:
        """skip: huỷ bài của riêng hôm nay · unskip: đăng lại hôm nay · ban: bỏ hẳn video khỏi Page · unban: cho đăng lại.
        Trả về ghi chú cho người dùng ("" = xong trọn vẹn)."""
        self.refresh()
        with self.st.lock:
            page = self.st.data["pages"].get(page_id)
            if not page or op not in ("skip", "unskip", "ban", "unban"):
                raise ValueError("Không tìm thấy Page hoặc thao tác này")
            r, note = self._rot(), ""
            file = next((v["file"] for v in self.data["videos"] if v["fp"] == fp), "")
            if op == "unban":
                b = r["ban"].get(page_id) or {}
                name = (file or b.get(fp) or "").lower()
                r["ban"][page_id] = {f: n for f, n in b.items() if f != fp and n.lower() != name}
                if not r["ban"][page_id]:
                    del r["ban"][page_id]
                self.st.save()
                return ""
            if not file:
                raise ValueError("Không còn video này trong thư mục")
            e = next((e for e in self.rotation().get(page_id) or [] if e["fp"] == fp), None)
            if op == "ban":
                r["ban"].setdefault(page_id, {})[fp] = file
            elif e is None:
                raise ValueError("Hôm nay Page này không có bài đó")
            if op == "unskip":
                if fp in self.banned(page_id):
                    raise ValueError("Video này đã bỏ hẳn khỏi Page – mở Danh sách video để cho đăng lại trước")
                e.pop("off", None)
                e.pop("skip", None)
            elif e is not None and not e.get("off"):
                why = self._pull(page_id, fp)
                if why and op == "skip":
                    raise ValueError(f"Không huỷ được: bài này {why}")
                if why:
                    note = f"Bài hôm nay {why} nên không rút lại được. Từ mai Page này không đăng video đó nữa."
                else:
                    e["off"] = True
                    if r["queued"].pop(self._qkey(page_id, e["j"]), None) and not e.pop("skip", "") and fp in r["cycle"].get(page_id, []):
                        r["cycle"][page_id].remove(fp)       # chưa đăng nên không tính vào vòng
            self.st.save()
        self.p._event(f"Xoay vòng: {page.get('name', page_id)} – " + {
            "skip": "huỷ bài hôm nay", "unskip": "đăng lại hôm nay", "ban": "bỏ hẳn video"}[op] + f" {file}")
        return note

    def rotation(self, day=None) -> dict:
        """Phân công hôm nay {page_id: [{"j", "fp", "time"}, …]} – tính 1 lần/ngày; khi đổi cài đặt giữa ngày thì
        giữ các bài đã vào hàng đăng, xếp lại phần còn lại."""
        day = day or now_vn()
        key = f"{day:%d-%m-%Y}"
        d = self.data
        with self.st.lock:
            r = self._rot()
            if r.get("day") == key and r.get("v") == 2:
                return r["assign"]
            queued = r["queued"] if r["queued"].get("_day") == key else {"_day": key}
            r["queued"] = queued
            old = r["assign"] if r.get("assign_day") == key else {}
            before = {self._qkey(pid, e["j"]): e.get("time", "") for pid, a in old.items() if isinstance(a, list) for e in a}
            fx_times = self.fixed_times() if d.get("rot_time_mode") == "fixed" else None
            keep: dict[str, list] = {}
            for pid, a in old.items():
                for e in (a if isinstance(a, list) else [{"j": 0, "fp": a.get("fp"), "time": a.get("slot", "")}]):
                    if self._qkey(pid, e["j"]) in queued or e.get("off"):    # bài đã huỷ: giữ chỗ, không xếp video khác vào
                        keep.setdefault(pid, []).append(e)
            fps = [v["fp"] for v in d["videos"]]
            k = int(d.get("rot_per_page") or 1)
            start, end = d.get("rot_from") or "08:00", d.get("rot_to") or "21:00"
            targets = sorted(p["id"] for p in self.target_pages())
            assign = {pid: list(es) for pid, es in keep.items()}
            missing = {pid: [j for j in range(k) if not any(e["j"] == j for e in assign.get(pid, []))] for pid in targets}
            mine = {pid: [e["fp"] for e in assign.get(pid, [])] for pid in targets}
            fixed = {f for es in assign.values() for e in es for f in [e["fp"]]}
            no = {pid: self.banned(pid) | (self.done(pid) if d["rot_stop"] else set()) for pid in targets}

            def forbid():
                return {pid: no[pid] | set(mine[pid]) for pid in targets}
            # 1) cả ngày không trùng video nào (đủ video)
            got = match_capacity({pid: len(js) for pid, js in missing.items() if js},
                                 [f for f in fps if f not in fixed], r["cycle"], forbid=forbid())
            new: list[tuple] = []                        # (pid, j, fp)
            for pid, vs in got.items():
                js = list(missing[pid])
                random.shuffle(js)
                for j, fp in zip(js, vs):
                    new.append((pid, j, fp))
                    mine[pid].append(fp)
            # 2) thiếu video: lượt còn trống chỉ cần không trùng trong cùng lượt (lặp ở lượt khác, cách nhau nhiều giờ)
            for j in range(k):
                in_round = {e["fp"] for es in assign.values() for e in es if e["j"] == j} | {f for _, jj, f in new if jj == j}
                rest = [pid for pid in targets if j in missing[pid] and not any(pp == pid and jj == j for pp, jj, _ in new)]
                if rest:
                    m = match_rotation(rest, [f for f in fps if f not in in_round], r["cycle"], forbid=forbid())
                    for pid, fp in m.items():
                        new.append((pid, j, fp))
                        mine[pid].append(fp)
            for j in range(k):                           # giờ ngẫu nhiên: lượt j ở phần thứ j của khoảng giờ
                es = [(pid, fp) for pid, jj, fp in new if jj == j]
                random.shuffle(es)                       # mỗi ngày thứ tự Page khác nhau
                times = [fx_times[self._qkey(pid, j)] for pid, _ in es] if fx_times is not None else \
                    rot_times(len(es), j, k, start, end)
                for (pid, fp), t in zip(es, times):
                    assign.setdefault(pid, []).append({"j": j, "fp": fp, "time": t})
            for es in assign.values():
                es.sort(key=lambda e: e["j"])
            r.update(day=key, assign_day=key, assign=assign, v=2)
            self._retime(before)
            self.st.save()
            return assign

    def _queue_rotation(self, cutoff: str, now) -> int:
        """Đưa vào hàng đăng các bài xoay vòng có giờ <= cutoff (HH:MM) chưa đưa."""
        self.refresh(now)
        assign = self.rotation(now)
        r = self._rot()
        vids = {v["fp"]: v for v in self.data["videos"]}
        pages = {p["id"]: p for p in self.target_pages()}
        n = 0
        for pid, es in sorted(assign.items()):
            for e in es:
                qk = self._qkey(pid, e["j"])
                if (e.get("time") or "") > cutoff or qk in r["queued"] or pid not in pages or e["fp"] not in vids \
                        or e.get("off") or e["fp"] in self.banned(pid):
                    continue
                v = vids[e["fp"]]
                if self.data["rot_stop"] and e["fp"] in self.done(pid):   # vừa được đăng tay lên Page này
                    with self.st.lock:
                        r["queued"][qk], e["skip"] = e["fp"], "Page đã đăng video này rồi"
                        self.st.save()
                    continue
                if not v.get("caption") and self.p.writer:
                    try:
                        self.write_one(v)
                    except Exception as ex:  # noqa: BLE001
                        self.p._event(f"ChatGPT chưa viết được {v['file']}: {ex} – dùng mô tả gốc", "LỖI")
                if e.get("off"):                         # vừa bị huỷ trong lúc ChatGPT viết
                    continue
                added = self._queue([v], [pages[pid]], repeat_ok=True, now=now)
                with self.st.lock:
                    if e.get("off"):
                        self._pull(pid, e["fp"])
                        continue
                    if added:
                        r["queued"][qk] = e["fp"]
                n += added
                if not added:                            # không im lặng bỏ qua: báo rõ Page nào, vì sao
                    why = "bài cũ của video này trên Page còn đang chờ" if self.st.rights_ok(pages[pid]) else \
                        NO_RIGHTS
                    self.p._event(f"Xoay vòng: {pages[pid].get('name', pid)} hôm nay KHÔNG đăng {v['file']} – {why}", "LỖI")
                    with self.st.lock:
                        r["queued"][qk] = e["fp"]
                        e["skip"] = why                  # không tính vào vòng → hôm khác vẫn đăng video này
                        self.st.save()
                    continue
                with self.st.lock:
                    r["queued"][qk] = e["fp"]
                    if e.get("off"):
                        continue
                    cyc = r["cycle"].setdefault(pid, [])
                    if e["fp"] in cyc or not set(vids) - self.banned(pid) - set(cyc):
                        cyc.clear()                                     # đã đăng hết thư mục → vòng mới
                    cyc.append(e["fp"])
                    self.st.save()
        if n:
            self.p._event(f"Xoay vòng: {n} bài vào hàng đăng (không trùng video)")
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
            for v in todo:
                v["error"] = ""                          # đang viết lại: bỏ dòng báo lỗi của lần trước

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
                        v["error"] = (str(e) if isinstance(e, RuntimeError) else f"{type(e).__name__}: {e}")[:300]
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

    def _queue(self, vids: list[dict], pages: list[dict], approve: bool = True, repeat_ok: bool = False,
               now=None) -> int:
        """Đưa từng video vào hàng chờ cho từng Page (bỏ Page đã đăng/đang chờ video đó).
        repeat_ok: xoay vòng sang vòng mới – Page được đăng lại video đã đăng ở vòng trước."""
        from . import content as content_mod
        from .graph import messenger_link
        from .poster import pick_variant
        d = self.data
        hm = f"{now or now_vn():%Y-%m-%d %H:%M}"
        if self.st.data["settings"].get("shuffle_pages", True):
            random.shuffle(pages)                    # mỗi khung giờ đăng các Page theo thứ tự khác nhau
        n = 0
        for v in vids:
            done_pages = set() if repeat_ok else {e["page_id"] for e in self.st.data["posted"].get(v["fp"], [])}
            skip = (ST_ERROR, ST_DONE) if repeat_ok else (ST_ERROR,)
            pending = {q["page_id"] for q in self.st.data["queue"] if q["fingerprint"] == v["fp"] and q["status"] not in skip
                       # bài hẹn trên Facebook đã qua giờ = Facebook đã tự đăng, trạng thái không đổi → không phải đang chờ
                       and not (repeat_ok and q["status"] == ST_FBSCHED and (q.get("scheduled_at") or "") <= hm)}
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
                link = messenger_link(page) if self.st.data["settings"].get("msg_link", False) else ""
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
            pages = [p for p in self.target_pages() if not self.rotating() or fp not in self.banned(p["id"])]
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
        if self.rotating():
            now = now or now_vn()
            if self.data.get("enabled"):
                total = self._queue_rotation(now.strftime("%H:%M"), now)
            if total:
                threading.Thread(target=self.p.publish_approved, daemon=True, name="plan-publish").start()
            return total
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
               "no_rights": [p.get("name") or p["id"] for p in pages if not self.st.rights_ok(p)],
               "cap": cap, "writing": self.writing, "mode": d.get("mode", "daily"), "rot_folder": d.get("rot_folder", "")}
        if self.rotating():
            assign, r = (self.rotation() if d["videos"] else {}), self._rot()
            names = {fp: v["file"] for fp, v in ((v["fp"], v) for v in d["videos"])}
            rows = []
            k = int(d.get("rot_per_page") or 1)
            fixed = self.fixed_times() if d["rot_time_mode"] == "fixed" else {}
            for p in sorted(pages, key=_nat):
                ban = self.banned(p["id"])
                left = [f for f in names if f not in ban]
                did = self.done(p["id"])
                done = [f for f in left if f in did]
                items = [{"fp": e["fp"], "off": bool(e.get("off")), "ban": e["fp"] in ban, "file": names.get(e["fp"], ""), "time": e.get("time", ""),
                          "queued": self._qkey(p["id"], e["j"]) in r["queued"], "skip": e.get("skip", "")} for e in assign.get(p["id"], [])]
                fx = [{"key": q, "time": fixed[q]} for q in (self._qkey(p["id"], j) for j in range(k)) if q in fixed]
                rows.append({"fixed": fx, "page_id": p["id"], "page": p.get("name", p["id"]), "items": items, "need": k,
                             "round": f"{len(done)}/{len(left)}", "full": bool(left) and len(done) >= len(left), "done": done,
                             "ban": [{"fp": f, "file": names[f]} for f in names if f in ban]
                             + [{"fp": f, "file": x} for f, x in (r["ban"].get(p["id"]) or {}).items()
                                if f not in names and x.lower() not in {y.lower() for y in names.values()}]})
            ids = {p["id"] for p in pages}
            for v in stats:                              # đánh dấu video: mới / đang chạy / đã đăng đủ các Page
                on = {e["page_id"] for e in self.st.data["posted"].get(v["fp"], [])} | {q for q, c in r["cycle"].items() if v["fp"] in c}
                need = {q["page_id"] for q in rows if v["fp"] not in {b["fp"] for b in q["ban"]}}
                v["posted"] = len(on & ids)
                v["mark"] = "full" if need and need <= on else "run" if on & ids else "new"
            out["dups"] = d.get("dups") or []
            uses = [e["fp"] for es in assign.values() for e in es if not e.get("off")]
            out.update(rotation=rows, posts_per_day=sum(not i["off"] for r_ in rows for i in r_["items"]), rot_stop=d["rot_stop"],
                       rot_from=d.get("rot_from", "08:00"), rot_to=d.get("rot_to", "21:00"), rot_per_page=k,
                       rot_time_mode=d["rot_time_mode"], rot_need=len(pages) * k, rot_dup=len(uses) - len(set(uses)))
        return out
