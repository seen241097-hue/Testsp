"""Nguồn dữ liệu nhập tay / CSV – chạy được cho mọi nền tảng khi chưa có API.

Các file (UTF-8, có dòng tiêu đề) trong thư mục dữ liệu:
  videos.csv          – video TikTok VN / Douyin (link, số liệu, đặc điểm sản phẩm)
  comments.csv        – bình luận theo link video (để phân loại ý định mua)
  video_products.csv  – (tùy chọn) gán sản phẩm cho video lấy từ API: link → tên/đặc điểm
  nguon_1688.csv      – nguồn 1688 theo từng biến thể
  thi_truong_vn.csv   – listing Shopee VN / TikTok Shop VN
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

from ..models import Comment, Listing, PriceTier, SourceOffer, Video, listing_id, source_id, video_id
from ..util import now_vn, parse_dt, parse_kv, to_bool, to_float, to_int

PLATFORM_ALIASES = {
    "tiktok": "tiktok_vn", "tiktok vn": "tiktok_vn", "tiktok_vn": "tiktok_vn",
    "douyin": "douyin", "抖音": "douyin",
    "shopee": "shopee", "shopee vn": "shopee",
    "tiktok shop": "tiktok_shop", "tiktok_shop": "tiktok_shop", "tiktokshop": "tiktok_shop",
}
MATCH_ALIASES = {"cùng mẫu": "Cùng mẫu", "cung mau": "Cùng mẫu", "same": "Cùng mẫu",
                 "tương tự": "Tương tự", "tuong tu": "Tương tự", "similar": "Tương tự"}


class CsvError(Exception):
    pass


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    return [{(k or "").strip(): (v or "").strip() for k, v in r.items()} for r in rows]


def platform_of(value: str, url: str = "") -> str:
    p = PLATFORM_ALIASES.get((value or "").strip().lower())
    if p:
        return p
    if "douyin.com" in url:
        return "douyin"
    if "shopee.vn" in url:
        return "shopee"
    if "tiktok.com" in url:
        return "tiktok_vn"
    return (value or "khac").strip().lower()


def parse_tiers(s: str) -> list[PriceTier]:
    """'2-49:32.5|50-199:29|200+:26.5' → các bậc giá."""
    tiers = []
    for part in re.split(r"[|;]", s or ""):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d+)\s*(?:-\s*(\d+)|\+)?\s*:\s*([\d.,]+)", part)
        if not m:
            raise CsvError(f"Bậc giá không hợp lệ: '{part}' (định dạng đúng: 2-49:32.5|50+:29)")
        lo, hi, price = m.groups()
        tiers.append(PriceTier(int(lo), int(hi) if hi else None, to_float(price)))
    return tiers


class CsvProvider:
    def __init__(self, folder: str | Path, label: str = "Nhập tay"):
        self.folder = Path(folder)
        self.label = label

    def available(self, name: str) -> bool:
        return (self.folder / name).exists()

    def videos(self) -> list[Video]:
        out = []
        for i, r in enumerate(read_csv(self.folder / "videos.csv"), start=2):
            url = r.get("url", "")
            if not url:
                raise CsvError(f"videos.csv dòng {i}: thiếu url")
            plat = platform_of(r.get("platform", ""), url)
            out.append(Video(
                id=video_id(plat, url), platform=plat, url=url, channel=r.get("channel", ""),
                posted_at=parse_dt(r.get("posted_at")), fetched_at=parse_dt(r.get("fetched_at")) or now_vn(),
                views=to_int(r.get("views")), likes=to_int(r.get("likes")),
                comments=to_int(r.get("comments")), shares=to_int(r.get("shares")),
                description=r.get("description", ""), category=r.get("category", ""), keyword=r.get("keyword", ""),
                product_name=r.get("product_name", ""), product_key=r.get("product_key", ""),
                model_code=r.get("model_code", ""), features=parse_kv(r.get("features")),
                variant=parse_kv(r.get("variant")), product_timestamp=r.get("product_timestamp", ""),
                data_label=r.get("data_label") or self.label,
            ))
        return out

    def video_products(self) -> dict[str, dict]:
        return {r["url"]: r for r in read_csv(self.folder / "video_products.csv") if r.get("url")}

    def comments(self, videos: list[Video]) -> list[Comment]:
        by_url = {v.url: v.id for v in videos}
        out = []
        for r in read_csv(self.folder / "comments.csv"):
            vid = by_url.get(r.get("video_url", ""))
            if vid and r.get("text"):
                out.append(Comment(video_id=vid, text=r["text"]))
        return out

    def offers(self) -> list[SourceOffer]:
        out = []
        for i, r in enumerate(read_csv(self.folder / "nguon_1688.csv"), start=2):
            url = r.get("url", "")
            if not url:
                raise CsvError(f"nguon_1688.csv dòng {i}: thiếu url")
            try:
                tiers = parse_tiers(r.get("price_tiers", ""))
            except CsvError as e:
                raise CsvError(f"nguon_1688.csv dòng {i}: {e}") from e
            out.append(SourceOffer(
                id=source_id(url, r.get("variant", "")), url=url, link_to=r.get("link_to", ""),
                supplier=r.get("supplier", ""), title=r.get("title", ""), model_code=r.get("model_code", ""),
                variant=parse_kv(r.get("variant")), variant_text=r.get("variant", ""),
                attributes=parse_kv(r.get("attributes")), tiers=tiers, moq=to_int(r.get("moq")),
                cn_ship_cny=to_float(r.get("cn_ship_cny")), weight_kg=to_float(r.get("weight_kg")),
                checked_at=parse_dt(r.get("checked_at")) or now_vn(), evidence=r.get("evidence", ""),
                sample_checked=to_bool(r.get("sample_checked")), image_url=r.get("image_url", ""),
                data_label=r.get("data_label") or self.label,
            ))
        return out

    def listings(self) -> list[Listing]:
        out = []
        for i, r in enumerate(read_csv(self.folder / "thi_truong_vn.csv"), start=2):
            url = r.get("url", "")
            if not url:
                raise CsvError(f"thi_truong_vn.csv dòng {i}: thiếu url")
            plat = platform_of(r.get("platform", ""), url)
            out.append(Listing(
                id=listing_id(plat, url, r.get("variant", "")), platform=plat, url=url,
                link_to=r.get("link_to", ""), title=r.get("title", ""), shop=r.get("shop", ""),
                variant_text=r.get("variant", ""), price_vnd=to_float(r.get("price_vnd")),
                sold=to_int(r.get("sold")), rating=to_float(r.get("rating")), reviews=to_int(r.get("reviews")),
                match_type=MATCH_ALIASES.get(r.get("match_type", "").lower(), "Tương tự"),
                fetched_at=parse_dt(r.get("fetched_at")) or now_vn(),
                data_label=r.get("data_label") or self.label,
            ))
        return out
