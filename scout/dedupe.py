"""Bước 1 (tiếp): xác định sản phẩm trong video và gộp các video cùng một mẫu.

Thứ tự ưu tiên khi gộp:
1. product_key do người dùng gán (chắc chắn nhất)
2. mã mẫu (model_code) trùng nhau
3. cùng ngành hàng và độ giống đặc điểm (Jaccard trên cặp khóa=giá trị) >= ngưỡng,
   đồng thời không có khóa ưu tiên nào (ngăn/khóa/dây) mâu thuẫn.

ID sản phẩm cố định: P-<key> nếu có product_key/mã mẫu, ngược lại băm tập đặc
điểm của video đại diện (video nhiều đặc điểm nhất, hòa thì ID nhỏ nhất).
"""
from __future__ import annotations

from .models import Product, Video
from .util import nkv, norm, norm_code, short_hash


def _pairs(features: dict) -> set[str]:
    return {f"{k}={v}" for k, v in nkv(features).items()}


def similarity(a: dict, b: dict) -> float:
    pa, pb = _pairs(a), _pairs(b)
    if not pa or not pb:
        return 0.0
    return len(pa & pb) / len(pa | pb)


def conflicts(a: dict, b: dict, priority_keys: list[str]) -> list[str]:
    a, b = nkv(a), nkv(b)
    return [k for k in priority_keys if k in a and k in b and a[k] != b[k]]


def group_videos(videos: list[Video], cfg: dict) -> tuple[list[Product], list[Video]]:
    """Trả về (danh sách sản phẩm, các video chưa xác định được sản phẩm)."""
    mcfg = cfg.get("matching", {})
    thr = float(mcfg.get("dedupe_similarity", 0.6))
    pkeys = [norm(k) for k in mcfg.get("priority_keys", [])]

    clusters: list[list[Video]] = []
    unassigned: list[Video] = []
    by_key: dict[str, list[Video]] = {}

    for v in sorted(videos, key=lambda x: x.id):
        if not (v.product_key or v.model_code or v.features or v.product_name):
            unassigned.append(v)
            continue
        key = norm_code(v.product_key) and f"k:{norm_code(v.product_key)}"
        key = key or (norm_code(v.model_code) and f"m:{norm_code(v.model_code)}")
        if key:
            if key not in by_key:
                by_key[key] = []
                clusters.append(by_key[key])
            by_key[key].append(v)
            continue
        best, best_sim = None, 0.0
        for c in clusters:
            rep = max(c, key=lambda x: len(x.features))
            if norm(rep.category) != norm(v.category):
                continue
            if conflicts(rep.features, v.features, pkeys):
                continue
            s = similarity(rep.features, v.features)
            if s > best_sim:
                best, best_sim = c, s
        if best is not None and best_sim >= thr:
            best.append(v)
        else:
            clusters.append([v])

    products = []
    for c in clusters:
        rep = sorted(c, key=lambda x: (-len(x.features), x.id))[0]
        keyed = next((x.product_key for x in c if x.product_key), "") or next((x.model_code for x in c if x.model_code), "")
        if keyed:
            pid = "P-" + norm_code(keyed).upper()[:24]
        else:
            pid = "P-" + short_hash(norm(rep.category), *sorted(_pairs(rep.features)), n=10).upper()
        feats: dict = {}
        seen: set = set()
        for x in sorted(c, key=lambda x: (-len(x.features), x.id)):
            for k, val in x.features.items():
                if norm(k) not in seen:
                    seen.add(norm(k)); feats[k] = val
        variant: dict = {}
        seen = set()
        for x in sorted(c, key=lambda x: x.id):
            for k, val in x.variant.items():
                if norm(k) not in seen:
                    seen.add(norm(k)); variant[k] = val
        vn_name = next((x.product_name for x in sorted(c, key=lambda x: x.id)
                        if x.platform == "tiktok_vn" and x.product_name), "")
        p = Product(
            id=pid,
            name=vn_name or rep.product_name or " ".join(f"{k} {v}" for k, v in list(feats.items())[:3]),
            category=rep.category,
            model_code=next((x.model_code for x in c if x.model_code), ""),
            features=feats,
            variant=variant,
            videos=c,
        )
        for x in c:
            x.product_id = pid
            if x.data_label:
                p.data_labels.add(x.data_label)
        products.append(p)
    return merge_similar(products, thr, pkeys), unassigned


def merge_similar(products: list[Product], thr: float, pkeys: list[str]) -> list[Product]:
    """Gộp các nhóm có khóa khác nhau nhưng đặc điểm gần như trùng (vd AI đặt 2 tên khác cho cùng mẫu)."""
    out: list[Product] = []
    for p in sorted(products, key=lambda x: (not x.model_code, -len(x.videos), x.id)):
        target = None
        for q in out:
            if norm(q.category) != norm(p.category) or len(p.features) < 3 or len(q.features) < 3:
                continue
            if p.model_code and q.model_code and norm_code(p.model_code) != norm_code(q.model_code):
                continue
            if conflicts(q.features, p.features, pkeys) or similarity(q.features, p.features) < thr:
                continue
            target = q
            break
        if target is None:
            out.append(p)
            continue
        for v in p.videos:
            v.product_id = target.id
        target.videos += p.videos
        target.data_labels |= p.data_labels
        for k, v in p.features.items():
            if norm(k) not in {norm(x) for x in target.features}:
                target.features[k] = v
    return out
