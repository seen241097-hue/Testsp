"""Điểm khởi động của KD-TALLC.exe: app riêng cho người trực chat Pancake, cùng mã nguồn và cùng dữ liệu với MKT-TALLC.exe."""
from scout import edition

edition.KD = True

from app import main  # noqa: E402

if __name__ == "__main__":
    main()
