"""Lịch sử sản phẩm đã tìm – để loại bỏ sản phẩm trùng với các lần chạy trước (của mọi người).

Lưu ở hai nơi và luôn được gộp lại:
- trên máy: <thư mục dữ liệu>/lich_su_san_pham.json (dùng khi chưa có Google Sheets);
- trên Google Sheets chung: tab ẩn "_LICH_SU_SP" và "_LICH_SU_VIDEO" – nhờ đó nhiều nhân viên dùng
  chung một lịch sử: sản phẩm người này đã tìm thì người khác không bị trùng.

Một sản phẩm mới được coi là "đã tìm trước đó" khi:
1. trùng ID sản phẩm; hoặc
2. có chung ít nhất một video đã gặp; hoặc
3. trùng mã mẫu; hoặc
4. cùng ngành hàng, không mâu thuẫn ở khóa ưu tiên (ngăn/khóa/dây) và độ giống đặc điểm ≥ ngưỡng
   (hoặc tên sản phẩm gần như trùng khi thiếu đặc điểm).
"""
from __future__ import annotations

import json
from pathlib import Path

from .dedupe import conflicts, similarity
from .models import Product
from .paths import data_dir
from .sheets.schema import Col, Tab
from .util import fmt_vn, nkv, norm, norm_code, now_vn

FILE_NAME = "lich_su_san_pham.json"
TAB_HIST_PRODUCTS = Tab("_LICH_SU_SP", "ID", (Col("ID", width=200), Col("Dữ liệu", width=600)))
TAB_HIST_VIDEOS = Tab("_LICH_SU_VIDEO", "ID", (Col("ID", width=200), Col("Dữ liệu", width=600)))


def _name_sim(a: str, b: str) -> float:
    ta, tb = set(norm(a).split()), set(norm(b).split())
    return len(ta & tb) / len(ta | tb) if ta and tb else 0.0


def merge_product_entry(a: dict | None, b: dict | None) -> dict:
    """Gộp hai bản ghi lịch sử của cùng một sản phẩm (từ máy này và từ Sheets chung)."""
    if not a:
        return dict(b or {})
    if not b:
        return dict(a)
    sourced = None
    if "sourced" in a or "sourced" in b:
        sourced = bool(a.get("sourced")) or bool(b.get("sourced"))
    newer, older = (a, b) if (a.get("last_seen", "") >= b.get("last_seen", "")) else (b, a)
    out = {**older, **newer}
    firsts = sorted([x for x in (a, b) if x.get("first_seen")], key=lambda x: x["first_seen"])
    if firsts:
        out["first_seen"] = firsts[0]["first_seen"]
        out["first_finder"] = firsts[0].get("first_finder") or newer.get("first_finder", "")
    runs = list(dict.fromkeys((a.get("runs") or []) + (b.get("runs") or [])))
    out["runs"] = runs[-30:]
    out["times_seen"] = max(len(runs), a.get("times_seen", 0), b.get("times_seen", 0))
    out["finders"] = list(dict.fromkeys((older.get("finders") or []) + (newer.get("finders") or [])))
    if sourced is not None:
        out["sourced"] = sourced
    return out


class History:
    def __init__(self, path: Path | None = None, backend=None):
        self.path = Path(path) if path else data_dir() / FILE_NAME
        self.backend = backend
        self.data = {"products": {}, "videos": {}}
        self.pull_error = ""
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
                self.data.setdefault("products", {})
                self.data.setdefault("videos", {})
            except (json.JSONDecodeError, OSError):
                self.path.replace(self.path.with_suffix(".hong.json"))   # giữ file hỏng để kiểm tra
        if backend is not None:
            self.pull()

    # ---- đồng bộ với Google Sheets chung
    def _read_tab(self, tab: Tab) -> dict:
        h, rows = self.backend.read(tab.name)
        out = {}
        if not h:
            return out
        try:
            i_id, i_d = h.index("ID"), h.index("Dữ liệu")
        except ValueError:
            return out
        for r in rows:
            if len(r) > max(i_id, i_d) and r[i_id]:
                try:
                    out[str(r[i_id])] = json.loads(r[i_d]) if isinstance(r[i_d], str) else {}
                except json.JSONDecodeError:
                    continue
        return out

    def pull(self) -> bool:
        if self.backend is None:
            return False
        try:
            prods = self._read_tab(TAB_HIST_PRODUCTS)
            vids = self._read_tab(TAB_HIST_VIDEOS)
        except Exception as e:  # noqa: BLE001 – không có mạng vẫn chạy được với lịch sử trên máy
            self.pull_error = f"{type(e).__name__}: {e}"
            return False
        for pid, e in prods.items():
            self.data["products"][pid] = merge_product_entry(self.data["products"].get(pid), e)
        for vid, e in vids.items():
            cur = self.data["videos"].get(vid)
            if not cur or (not cur.get("product_id") and e.get("product_id")):
                self.data["videos"][vid] = e
        return True

    # ---- tra cứu
    def video_cache(self, vid: str) -> dict | None:
        """Kết quả nhận diện sản phẩm đã lưu của video (để không phải gọi AI lại)."""
        return self.data["videos"].get(vid)

    def find(self, p: Product, cfg: dict) -> str | None:
        prods = self.data["products"]
        if p.id in prods:
            return p.id
        for v in p.videos:
            pid = (self.data["videos"].get(v.id) or {}).get("product_id")
            if pid in prods:
                return pid
        code = norm_code(p.model_code)
        mcfg = cfg.get("matching", {})
        pkeys = [norm(k) for k in mcfg.get("priority_keys", [])]
        thr = float(cfg.get("history", {}).get("similarity", mcfg.get("dedupe_similarity", 0.6)))
        best, best_s = None, 0.0
        for pid, h in prods.items():
            if code and norm_code(h.get("model_code")) == code:
                return pid
            if norm(h.get("category", "")) != norm(p.category):
                continue
            hf = h.get("features", {})
            if conflicts(hf, p.features, pkeys):
                continue
            s = similarity(hf, p.features) if hf and p.features else _name_sim(h.get("name", ""), p.name) * 0.9
            if s > best_s:
                best, best_s = pid, s
        return best if best_s >= thr else None

    # ---- ghi nhận
    def record(self, p: Product, run_id: str, user: str = "") -> None:
        now = fmt_vn(now_vn())
        h = self.data["products"].setdefault(p.id, {"first_seen": now, "first_finder": user, "times_seen": 0,
                                                     "runs": [], "finders": []})
        h.update(name=p.name, category=p.category, model_code=p.model_code, features=nkv(p.features), last_seen=now)
        # Chưa tìm nguồn 1688 → lần sau vẫn xử lý tiếp, không bị loại vì trùng
        h["sourced"] = bool(h.get("sourced")) or bool(getattr(p, "sourced", True))
        h.setdefault("first_finder", user)
        if user and user not in h.setdefault("finders", []):
            h["finders"].append(user)
        if run_id not in h["runs"]:
            h["runs"] = (h["runs"] + [run_id])[-30:]
            h["times_seen"] = h.get("times_seen", 0) + 1
        for v in p.videos:
            self.data["videos"][v.id] = {
                "product_id": p.id, "product_name": v.product_name, "product_key": v.product_key,
                "model_code": v.model_code, "features": v.features, "variant": v.variant,
                "zh_query": getattr(v, "zh_query", ""), "vi_query": getattr(v, "vi_query", ""),
            }

    def remember_non_product(self, vid: str) -> None:
        self.data["videos"].setdefault(vid, {"product_id": None})

    def info(self, pid: str) -> dict:
        return self.data["products"].get(pid, {})

    def save(self) -> str:
        """Lưu trên máy và (nếu có) lên Sheets chung. Trả về thông báo lỗi Sheets, rỗng nếu ổn."""
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)
        if self.backend is None:
            return ""
        try:
            self.pull()          # lấy phần người khác vừa ghi để không ghi đè mất
            dump = lambda d: json.dumps(d, ensure_ascii=False, separators=(",", ":"))  # noqa: E731
            self.backend.write(TAB_HIST_PRODUCTS, ["ID", "Dữ liệu"],
                               [[k, dump(v)] for k, v in sorted(self.data["products"].items())])
            self.backend.write(TAB_HIST_VIDEOS, ["ID", "Dữ liệu"],
                               [[k, dump(v)] for k, v in sorted(self.data["videos"].items())])
            return ""
        except Exception as e:  # noqa: BLE001
            return f"{type(e).__name__}: {e}"


def apply_history(products: list[Product], hist: History, cfg: dict, hide_seen: bool, user: str = ""):
    """Gán lại ID cũ cho sản phẩm trùng. Trả về (sản phẩm giữ lại, sản phẩm đã tìm trước đó)."""
    keep, seen = [], []
    used: dict[str, Product] = {}
    for p in products:
        old = hist.find(p, cfg)
        if old and old in used:                  # cùng một sản phẩm cũ → gộp vào nhóm đã có trong lần chạy này
            target = used[old]
            for v in p.videos:
                v.product_id = old
            target.videos += p.videos
            target.data_labels |= p.data_labels
            continue
        if old:
            info = hist.info(old)
            for v in p.videos:
                v.product_id = old
            p.id = old
            p.first_seen = info.get("first_seen", "")
            p.first_finder = info.get("first_finder", "")
            p.finders = list(info.get("finders", []))
            p.is_new = False
            used[old] = p
            pending = info.get("sourced") is False       # lần trước chưa kịp tìm nguồn 1688
            (seen if hide_seen and not pending else keep).append(p)
        else:
            p.is_new = True
            p.first_seen = fmt_vn(now_vn())
            p.first_finder = user
            p.finders = [user] if user else []
            keep.append(p)
    return keep, seen
