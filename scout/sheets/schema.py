"""Định nghĩa các tab và cột trong Google Sheets / file Excel."""
from __future__ import annotations

from dataclasses import dataclass

TAB_SUMMARY = "TỔNG HỢP"
TAB_PRODUCTS = "SẢN PHẨM ĐỀ XUẤT"
TAB_CONFIG = "CẤU HÌNH"
TAB_VIDEOS = "VIDEO"
TAB_SOURCES = "NGUỒN 1688"
TAB_MARKET = "THỊ TRƯỜNG VN"
TAB_LOG = "NHẬT KÝ"
TAB_POSTS = "ĐĂNG BÀI"
TAB_AGENT = "AGENT"
TAB_ADS = "QUẢNG CÁO"
TAB_ORDER = [TAB_SUMMARY, TAB_POSTS, TAB_ADS, TAB_AGENT, TAB_PRODUCTS, TAB_CONFIG, TAB_VIDEOS, TAB_SOURCES, TAB_MARKET, TAB_LOG]

STATUS_COLORS = {  # màu nền theo trạng thái / nhãn
    "Ưu tiên test": "#b7e1cd", "Test nhỏ": "#d2e3fc", "Cần xác minh": "#fce8b2", "Tạm bỏ": "#f4c7c3",
    "Đã xác minh đúng mẫu": "#b7e1cd", "Mẫu tương tự": "#f4c7c3",
    "Đã đăng": "#b7e1cd", "Lỗi": "#f4c7c3", "Agent Đăng video": "#e8dcf5", "Đang chạy": "#b7e1cd", "Tạm dừng": "#eeeeee", "Bị từ chối": "#f4c7c3", "Agent Tìm kiếm": "#d9ead3",
    "OK": "#b7e1cd", "LỖI": "#f4c7c3", "BỎ QUA": "#eeeeee", "THÀNH CÔNG SAU THỬ LẠI": "#fce8b2",
}


@dataclass(frozen=True)
class Col:
    name: str
    type: str = "text"      # text | link | vnd | cny | pct | int | num | datetime
    manual: bool = False    # cột người dùng nhập tay – công cụ không bao giờ ghi đè
    width: int = 120
    color: bool = False     # tô màu theo STATUS_COLORS
    first: bool = False     # chỉ ghi lần đầu (vd "Người tìm" = người tìm ra đầu tiên), không ghi đè


@dataclass(frozen=True)
class Tab:
    name: str
    id_col: str
    cols: tuple
    mode: str = "upsert"    # upsert | append
    sort_by: str | None = None
    sort_desc: bool = True
    sort_text: bool = False  # sắp theo chữ (vd ID bắt đầu bằng ngày giờ) thay vì theo số

    @property
    def names(self):
        return [c.name for c in self.cols]


MANUAL_PRODUCT = (
    Col("Quyết định test", manual=True, width=130), Col("Ngày test", manual=True, width=110),
    Col("Ngân sách thực tế", "vnd", manual=True, width=130), Col("Kết quả test", manual=True, width=180),
    Col("Ghi chú", manual=True, width=200),
)

PRODUCTS = Tab(TAB_PRODUCTS, "ID sản phẩm", (
    Col("ID sản phẩm", width=130), Col("Tên sản phẩm", width=220), Col("Ngành hàng"),
    Col("Trạng thái", color=True, width=120), Col("Điểm (100)", "num", width=90),
    Col("Giá vốn về kho", "vnd"), Col("Giá bán dự kiến", "vnd"),
    Col("CPA hòa vốn – Thận trọng", "vnd", width=150), Col("CPA hòa vốn – Cơ sở", "vnd", width=150),
    Col("CPA hòa vốn – Lạc quan", "vnd", width=150),
    Col("Lãi sau QC – Thận trọng", "vnd", width=150), Col("Lãi sau QC – Cơ sở", "vnd", width=150),
    Col("Lãi sau QC – Lạc quan", "vnd", width=150),
    Col("Lý do đề xuất", width=320), Col("Rủi ro chính", width=300), Col("Cần kiểm tra trước khi nhập", width=300),
    Col("Góc quảng cáo thử", width=300), Col("Chi tiết chấm điểm", width=360),
    Col("Điều kiện sản phẩm", width=260),
    Col("Nguồn 1688 khớp nhất", "link", width=160), Col("Nhãn nguồn", color=True, width=150),
    Col("Video tốt nhất", "link", width=140), Col("Số video TikTok / Douyin", width=150),
    Col("ID video liên quan", width=200),
    Col("ID nguồn 1688", width=200), Col("ID listing VN", width=200),
    Col("Thị trường VN (quan sát)", width=300), Col("Giả định đang dùng", width=300),
    Col("Nhãn dữ liệu", width=130), Col("Người tìm", first=True, width=120), Col("Người đã gặp", width=160),
    Col("Mới / Đã gặp", width=110),
    Col("Lần đầu tìm thấy", "datetime", width=130), Col("Số lần xuất hiện", "int", width=110),
    Col("Cập nhật lúc", "datetime", width=130),
) + MANUAL_PRODUCT, sort_by="Điểm (100)")

VIDEOS = Tab(TAB_VIDEOS, "ID video", (
    Col("ID video", width=200), Col("Nền tảng"), Col("Link", "link"), Col("Kênh"),
    Col("Ngày đăng", "datetime"), Col("Thời điểm lấy số liệu", "datetime", width=150),
    Col("Lượt xem", "int"), Col("Thích", "int"), Col("Bình luận", "int"), Col("Chia sẻ", "int"),
    Col("Tỷ lệ tương tác", "pct"), Col("Xem TB/ngày", "int"), Col("Cách tính / chỉ số thiếu", width=300),
    Col("BL đã phân tích", "int"), Col("BL ý định mua", "int"), Col("Chi tiết ý định", width=220),
    Col("Đạt ngưỡng lọc", width=200), Col("Từ khóa"), Col("Ngành hàng"),
    Col("ID sản phẩm", width=130), Col("Tên sản phẩm trong video", width=200),
    Col("Đặc điểm nhận dạng", width=300), Col("Mốc thời gian thấy SP", width=140),
    Col("Nhãn dữ liệu", width=130), Col("Người tìm", first=True, width=120), Col("Ghi chú", manual=True, width=200),
))

SOURCES = Tab(TAB_SOURCES, "ID nguồn", (
    Col("ID nguồn", width=200), Col("ID sản phẩm", width=130), Col("Vai trò"), Col("Link 1688", "link"),
    Col("Nhà cung cấp", width=160), Col("Tiêu đề", width=220), Col("Mã mẫu"), Col("Biến thể", width=150),
    Col("Giá theo biến thể & SL (CNY)", "cny", width=150), Col("Cách lấy giá", width=260),
    Col("MOQ", "int"), Col("Ship nội địa TQ (CNY)", "cny"), Col("Cân nặng (kg)", "num"),
    Col("Mức độ khớp", color=True, width=160), Col("Điểm khớp", "pct"), Col("Điều kiện", width=240),
    Col("Bằng chứng đối chiếu", width=360),
    Col("Thời điểm kiểm tra", "datetime"), Col("Nhãn dữ liệu", width=130), Col("Người tìm", first=True, width=120),
    Col("Ghi chú", manual=True, width=200),
))

MARKET = Tab(TAB_MARKET, "ID listing", (
    Col("ID listing", width=200), Col("ID sản phẩm", width=130), Col("Sàn"), Col("Link", "link"),
    Col("Tiêu đề", width=240), Col("Shop"), Col("Biến thể"), Col("Giá (VND)", "vnd"),
    Col("Đã bán", "int"), Col("Đánh giá (sao)", "num"), Col("Số đánh giá", "int"),
    Col("Loại", width=100), Col("Thời điểm lấy số liệu", "datetime", width=150),
    Col("Nhãn dữ liệu", width=130), Col("Người tìm", first=True, width=120), Col("Ghi chú", manual=True, width=200),
))

CONFIG = Tab(TAB_CONFIG, "Khóa", (
    Col("Nhóm"), Col("Khóa", width=220), Col("Giá trị", width=220), Col("Loại dữ liệu", width=160),
    Col("Mô tả", width=320), Col("Cập nhật lúc", "datetime"),
))

LOG = Tab(TAB_LOG, "ID dòng", (
    Col("ID dòng", width=200), Col("Thời điểm", "datetime"), Col("Lần chạy"), Col("Người chạy", width=120),
    Col("Nguồn / bước", width=200),
    Col("Kết quả", color=True, width=180), Col("Số lần thử", "int"), Col("Thêm mới", "int"),
    Col("Cập nhật", "int"), Col("Chi tiết lỗi / ghi chú", width=420),
), mode="append")

# Bảng chung: mỗi lần chạy thêm 1 dòng cho mỗi sản phẩm được xử lý; dòng mới nhất ở trên cùng.
SUMMARY = Tab(TAB_SUMMARY, "ID dòng", (
    Col("Ngày", "datetime", width=130), Col("Người chạy", width=120), Col("Tên sản phẩm", width=240),
    Col("Link sản phẩm (1688)", "link", width=220), Col("Giá nhập 1688 (¥)", "cny", width=120),
    Col("Giá bán dự kiến (₫)", "vnd", width=140),
    Col("Link video TikTok", "link", width=220), Col("Lượt xem TikTok", "int", width=120),
    Col("Link video Douyin", "link", width=220), Col("Lượt xem Douyin", "int", width=120),
    Col("Điểm đánh giá (100)", "num", width=130),
    Col("Trạng thái", color=True, width=120), Col("ID sản phẩm", width=150), Col("ID dòng", width=230),
    Col("Ghi chú", manual=True, width=200),
), mode="append", sort_by="ID dòng", sort_text=True)

POSTS = Tab(TAB_POSTS, "ID dòng", (
    Col("Thời điểm", "datetime", width=130), Col("Người đăng", width=120), Col("Page", width=180),
    Col("File video", width=200), Col("Link bài đăng", "link", width=220), Col("Tiêu đề", width=200),
    Col("Nội dung", width=360), Col("Sản phẩm", width=160), Col("Trạng thái", color=True, width=110),
    Col("Lỗi", width=260), Col("ID dòng", width=120), Col("Ghi chú", manual=True, width=200),
), mode="append", sort_by="ID dòng", sort_text=True)

AGENT = Tab(TAB_AGENT, "ID dòng", (
    Col("Thời điểm", "datetime", width=130), Col("Người dùng", width=120), Col("Agent", color=True, width=150),
    Col("Loại", width=90), Col("Kết quả", width=520), Col("Số thao tác", "int", width=90), Col("Lỗi", width=260),
    Col("ID dòng", width=150), Col("Ghi chú", manual=True, width=200),
), mode="append", sort_by="ID dòng", sort_text=True)

ADS = Tab(TAB_ADS, "ID dòng", (
    Col("Ngày xuất", "datetime", width=130), Col("Người xuất", width=110), Col("Khoảng thời gian", width=100),
    Col("Tài khoản QC", width=170), Col("Cấp", width=90), Col("Tên", width=300), Col("Trạng thái", color=True, width=110),
    Col("Ngân sách ngày", "money", width=110), Col("Chi tiêu", "money", width=110), Col("Hiển thị", "int", width=90),
    Col("CPM", "money", width=90), Col("CTR (%)", "float", width=70), Col("Lượt nhấp", "int", width=80),
    Col("Tin nhắn", "int", width=80), Col("Giá mỗi tin nhắn", "money", width=110), Col("Đơn mua", "int", width=80),
    Col("Giá mỗi đơn", "money", width=100), Col("ID", width=150), Col("ID dòng", width=220), Col("Ghi chú", manual=True, width=200),
), sort_by="ID dòng", sort_text=True)

ALL_TABS = {t.name: t for t in (SUMMARY, POSTS, ADS, AGENT, PRODUCTS, CONFIG, VIDEOS, SOURCES, MARKET, LOG)}
