"""Sinh từ khóa tiếng Trung từ từ khóa tiếng Việt (để tìm trên Douyin và 1688).

Dùng từ điển cụm từ thương mại điện tử (khớp cụm dài nhất trước). Từ điển có thể
bổ sung qua mục [keyword_map] trong config.toml. Phần không dịch được sẽ được báo
lại để người dùng tự bổ sung – công cụ không tự đoán.
"""
from __future__ import annotations

from .util import norm

BASE_MAP = {
    # loại túi
    "túi xách nữ": "女士手提包", "túi xách": "手提包", "túi nữ": "女包",
    "túi đeo chéo": "斜挎包", "túi kẹp nách": "腋下包", "túi tote": "托特包",
    "túi du lịch": "旅行包", "túi du lịch gấp gọn": "折叠旅行包", "túi gấp gọn": "折叠包",
    "túi đựng đồ": "收纳包", "túi đựng mỹ phẩm": "化妆包", "túi đựng giày": "鞋袋",
    "túi trống": "旅行袋", "balo": "双肩包", "ba lô": "双肩包", "ví": "钱包", "ví nữ": "女士钱包",
    "vali": "行李箱", "túi bao tử": "腰包", "túi đeo vai": "单肩包",
    # phụ kiện
    "phụ kiện": "配饰", "phụ kiện túi": "包包配饰", "móc khóa": "钥匙扣", "móc treo túi": "包包挂件",
    "dây đeo túi": "包带", "dây đeo": "肩带", "gấu bông": "毛绒公仔",
    # chất liệu / đặc điểm
    "da pu": "PU皮", "da thật": "真皮", "vải canvas": "帆布", "canvas": "帆布", "nylon": "尼龙",
    "chống nước": "防水", "chần bông": "菱格", "size lớn": "大容量", "dung tích lớn": "大容量",
    "nhiều ngăn": "多隔层", "khóa kéo": "拉链", "khóa xoay": "转锁", "nam châm": "磁扣",
    "dây xích": "链条", "mini": "迷你", "ngăn giày": "鞋仓", "cài vali": "可套拉杆",
    "vải dù": "尼龙", "dù": "尼龙", "vải oxford": "牛津布", "da lộn": "麂皮绒", "vải nhung": "灯芯绒",
    "mẫu mới": "新款", "mới": "新款", "hot": "爆款", "hot trend": "爆款", "giá rẻ": "平价", "cao cấp": "高级感",
    "đi học": "学生", "học sinh": "学生", "công sở": "通勤", "đi làm": "通勤", "du lịch": "旅行",
    "nữ": "女", "nam": "男", "unisex": "男女同款", "hàn quốc": "韩版", "vintage": "复古", "nhỏ": "小", "lớn": "大号",
    "túi vải": "布包", "túi đeo chéo nữ": "女士斜挎包", "túi bucket": "水桶包", "túi hộp": "盒子包", "túi bánh bao": "云朵包",
    "túi nhung": "毛绒包", "túi đan": "编织包", "túi cói": "草编包", "túi laptop": "电脑包", "balo laptop": "电脑双肩包",
    "đen": "黑色", "trắng": "白色", "be": "米色", "nâu": "棕色", "hồng": "粉色",
}


def build_map(cfg: dict | None = None) -> dict[str, str]:
    m = {norm(k): v for k, v in BASE_MAP.items()}
    for k, v in (cfg or {}).get("keyword_map", {}).items():
        m[norm(k)] = v
    return m


def to_chinese(keyword: str, cfg: dict | None = None) -> tuple[str, list[str]]:
    """Trả về (từ khóa tiếng Trung, các phần chưa dịch được)."""
    mapping = build_map(cfg)
    words = norm(keyword).split()
    out, missing, i = [], [], 0
    max_len = max(len(k.split()) for k in mapping)
    while i < len(words):
        for n in range(min(max_len, len(words) - i), 0, -1):
            phrase = " ".join(words[i : i + n])
            if phrase in mapping:
                out.append(mapping[phrase])
                i += n
                break
        else:
            missing.append(words[i])
            i += 1
    return "".join(out), missing


def expand_keywords(keywords: list[str], cfg: dict | None = None) -> list[dict]:
    rows = []
    for kw in keywords:
        zh, missing = to_chinese(kw, cfg)
        rows.append({"vi": kw, "zh": zh, "missing": missing})
    return rows
