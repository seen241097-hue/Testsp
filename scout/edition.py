"""Bản đóng gói: nội bộ (mặc định) hay bản bán cho khách (app_khach.py đặt CUSTOMER = True trước khi mở app)."""
CUSTOMER = False


def app_id() -> str:
    """Tên nhận dạng – bản khách và bản nội bộ chạy song song trên một máy không lẫn nhau."""
    return "MKT-TALLC-Khach" if CUSTOMER else "MKT-TALLC"


def data_folder() -> str:
    return "MKT-TALLC-Khach" if CUSTOMER else "ProductScout"
