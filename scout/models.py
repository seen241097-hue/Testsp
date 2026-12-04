"""Cấu trúc dữ liệu dùng xuyên suốt quy trình."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from .util import short_hash

PLATFORM_LABEL = {
    "tiktok_vn": "TikTok VN",
    "douyin": "Douyin",
    "shopee": "Shopee VN",
    "tiktok_shop": "TikTok Shop VN",
    "1688": "1688",
}


def video_id(platform: str, url: str) -> str:
    m = re.search(r"/video/(\d+)", url or "") or re.search(r"modal_id=(\d+)", url or "")
    native = m.group(1) if m else short_hash(url or "")
    return f"V-{platform}-{native}"


def listing_id(platform: str, url: str, variant: str = "") -> str:
    m = (re.search(r"-i\.(\d+)\.(\d+)", url or "") or re.search(r"shopee\.[a-z.]+/product/(\d+)/(\d+)", url or "")
         or re.search(r"/product/(\d+)", url or ""))
    native = ".".join(m.groups()) if m else short_hash(url or "")
    vid = f"-{short_hash(variant, n=6)}" if variant else ""
    return f"L-{platform}-{native}{vid}"


def source_id(url: str, variant: str = "") -> str:
    m = re.search(r"offer/(\d+)", url or "")
    native = m.group(1) if m else short_hash(url or "")
    vid = f"-{short_hash(variant, n=6)}" if variant else ""
    return f"S-1688-{native}{vid}"


@dataclass
class Video:
    id: str
    platform: str
    url: str
    channel: str = ""
    posted_at: datetime | None = None
    fetched_at: datetime | None = None
    views: int | None = None
    likes: int | None = None
    comments: int | None = None
    shares: int | None = None
    description: str = ""
    category: str = ""
    keyword: str = ""
    product_name: str = ""
    product_key: str = ""
    model_code: str = ""
    features: dict = field(default_factory=dict)
    variant: dict = field(default_factory=dict)
    product_timestamp: str = ""        # mốc thời gian/khung hình thấy rõ sản phẩm
    data_label: str = ""               # "Dữ liệu minh họa" / "Nhập tay" / "TikTok Research API"
    # tính toán
    engagement_rate: float | None = None
    views_per_day: float | None = None
    calc_note: str = ""
    intent_counts: dict = field(default_factory=dict)
    total_comments_analyzed: int = 0
    passes_filter: bool = False
    filter_note: str = ""
    product_id: str = ""
    cover_url: str = ""                # ảnh bìa (hiển thị trong tab Tìm video)
    duration: int | None = None        # thời lượng (giây)
    zh_query: str = ""                 # từ khóa tìm 1688 (do AI hoặc nhập tay)
    vi_query: str = ""                 # từ khóa tìm Shopee


@dataclass
class Comment:
    video_id: str
    text: str
    intent: str = ""                   # "" = xã giao


@dataclass
class PriceTier:
    min_qty: int
    max_qty: int | None
    price_cny: float


@dataclass
class SourceOffer:
    id: str
    url: str
    link_to: str                       # product_key hoặc link video
    supplier: str = ""
    title: str = ""
    model_code: str = ""
    variant: dict = field(default_factory=dict)
    variant_text: str = ""
    attributes: dict = field(default_factory=dict)
    tiers: list[PriceTier] = field(default_factory=list)
    moq: int | None = None
    cn_ship_cny: float | None = None
    weight_kg: float | None = None
    checked_at: datetime | None = None
    evidence: str = ""
    sample_checked: bool = False
    image_url: str = ""
    data_label: str = ""
    # kết quả đối chiếu
    product_id: str = ""
    match_label: str = ""
    match_score: float = 0.0
    matched_keys: list = field(default_factory=list)
    diff_keys: list = field(default_factory=list)
    unknown_keys: list = field(default_factory=list)
    variant_ok: bool = False
    unit_price_cny: float | None = None
    price_note: str = ""
    cond_status: str = ""              # Đạt / Không đạt / Chưa rõ theo điều kiện người dùng
    cond_note: str = ""
    rank: int = 0                      # 1 = phương án khớp nhất, 2..4 = thay thế


@dataclass
class Listing:
    id: str
    platform: str
    url: str
    link_to: str
    title: str = ""
    shop: str = ""
    variant_text: str = ""
    price_vnd: float | None = None
    sold: int | None = None
    rating: float | None = None
    reviews: int | None = None
    match_type: str = ""               # "Cùng mẫu" | "Tương tự"
    fetched_at: datetime | None = None
    data_label: str = ""
    product_id: str = ""


@dataclass
class Product:
    id: str
    name: str
    category: str = ""
    model_code: str = ""
    features: dict = field(default_factory=dict)
    variant: dict = field(default_factory=dict)
    videos: list[Video] = field(default_factory=list)
    sources: list[SourceOffer] = field(default_factory=list)
    listings: list[Listing] = field(default_factory=list)
    best_source: SourceOffer | None = None
    economics: dict = field(default_factory=dict)
    market: dict = field(default_factory=dict)
    score: float = 0.0
    score_parts: dict = field(default_factory=dict)
    score_reasons: list = field(default_factory=list)
    status: str = ""
    reason: str = ""
    risks: list = field(default_factory=list)
    to_verify: list = field(default_factory=list)
    ad_angle: str = ""
    expected_price: float | None = None
    data_labels: set = field(default_factory=set)
    is_new: bool = True
    first_seen: str = ""
    first_finder: str = ""
    finders: list = field(default_factory=list)
    cond_status: str = ""
    cond_note: str = ""
    sourced: bool = False              # đã tìm nguồn 1688 (dù có tìm được hay không)
    times_seen: int = 1
