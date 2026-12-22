"""Điểm khởi động của bản bán cho khách (MKT-TALLC-Khach.exe): phải có mã kích hoạt mới dùng được."""
from scout import edition

edition.CUSTOMER = True

from app import main  # noqa: E402

if __name__ == "__main__":
    main()
