"""Bản đóng gói: nội bộ (mặc định), bản bán cho khách (app_khach.py đặt CUSTOMER), hay KD-TALLC (app_kd.py đặt KD)."""
CUSTOMER = False
KD = False                     # chỉ phần chat Pancake; dùng chung thư mục dữ liệu với MKT-TALLC trên cùng máy
# KD-TALLC chỉ nhận các đường này: không bao giờ đụng tới đăng bài, quảng cáo… của app tổng
KD_PATHS = ("/api/pancake", "/api/auth/", "/api/update", "/api/license", "/api/ping", "/api/show", "/api/desktop",
            "/api/config", "/api/settings", "/api/import-config", "/api/user", "/api/open-folder")


def app_id() -> str:
    """Tên nhận dạng – các bản chạy song song trên một máy không lẫn nhau."""
    return "MKT-TALLC-Khach" if CUSTOMER else "KD-TALLC" if KD else "MKT-TALLC"


def known_ids() -> tuple:
    """Tên các bản được coi là "chính app này đang chạy"."""
    return ("MKT-TALLC", "ProductScout") if app_id() == "MKT-TALLC" else (app_id(),)


def data_folder() -> str:
    return "MKT-TALLC-Khach" if CUSTOMER else "ProductScout"


def allows(path: str) -> bool:
    return not KD or path == "/" or path.startswith(KD_PATHS)
