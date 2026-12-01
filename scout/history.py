"""Lịch sử sản phẩm đã tìm – để loại bỏ sản phẩm trùng với các lần chạy trước.

Lưu ở <thư mục dữ liệu>/lich_su_san_pham.json. Một sản phẩm mới được coi là "đã tìm trước đó" khi:
1. trùng ID sản phẩm; hoặc
2. có chung ít nhất một video đã gặp; hoặc
3. trùng mã mẫu; hoặc
4. cùng ngành hàng, không mâu thuẫn ở khóa ưu tiên (ngăn/khóa/dây) và độ giống đặc điểm ≥ ngưỡng
   (hoặc tên sản phẩm gần như trùng khi thiếu đặc điểm).

Khi trùng: sản phẩm nhận lại ID cũ (để bảng tính cập nhật đúng dòng cũ) và – nếu bật
"Loại bỏ sản phẩm đã tìm lần trước" – bị bỏ khỏi lần chạy này (không tốn phí tìm 1688/Shopee).
"""
from __future__ import annotations

import json
from pathlib import Path

from .dedupe import conflicts, similarity
from .models import Product
from .paths import data_dir
from .util import fmt_vn, nkv, norm, norm_code, now_vn

FILE_NAME = "lich_su_san_pham.json"


def _name_sim(a: str, b: str) -> float:
    ta, tb = set(norm(a).split()), set(norm(b).split())
    return len(ta & tb) / len(ta | tb) if ta and tb else 0.0


class History:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else data_dir() / FILE_NAME
        self.data = {"products": {}, "videos": {}}
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
                self.data.setdefault("products", {})
                self.data.setdefault("videos", {})
            except (json.JSONDecodeError, OSError):
                bad = self.path.with_suffix(".hong.json")
                self.path.replace(bad)       # giữ lại file hỏng để kiểm tra, bắt đầu lịch sử mới

    # ---- tra cứu
    def video_cache(self, vid: str) -> dict | None:
        """Kết quả nhận diện sản phẩm đã lưu của video (để không phải gọi AI lại)."""
        return self.data["videos"].get(vid)

    def find(self, p: Product, cfg: dict) -> str | None:
        prods = self.data["products"]
        if p.id in prods:
            return p.id
        vids = {v.id for v in p.videos}
        for v in vids:
            pid = (self.data["videos"].get(v) or {}).get("product_id")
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
            s = similarity(hf, p.features) if hf and p.features else 0.0
            if not (hf and p.features):
                s = _name_sim(h.get("name", ""), p.name) * 0.9
            if s > best_s:
                best, best_s = pid, s
        return best if best_s >= thr else None

    # ---- ghi nhận
    def record(self, p: Product, run_id: str) -> None:
        now = fmt_vn(now_vn())
        h = self.data["products"].setdefault(p.id, {"first_seen": now, "times_seen": 0, "runs": []})
        h.update(name=p.name, category=p.category, model_code=p.model_code, features=nkv(p.features), last_seen=now)
        if run_id not in h["runs"]:
            h["runs"] = (h["runs"] + [run_id])[-20:]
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

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)


def apply_history(products: list[Product], hist: History, cfg: dict, hide_seen: bool):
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
            for v in p.videos:
                v.product_id = old
            p.id = old
            p.first_seen = hist.info(old).get("first_seen", "")
            p.is_new = False
            used[old] = p
            (seen if hide_seen else keep).append(p)
        else:
            p.is_new = True
            p.first_seen = fmt_vn(now_vn())
            keep.append(p)
    return keep, seen
