"""Đường dẫn tài nguyên (đóng gói trong .exe) và dữ liệu người dùng (ghi được).

- Khi chạy từ mã nguồn: mọi thứ nằm trong thư mục dự án.
- Khi chạy file .exe: tài nguyên nằm trong gói, dữ liệu người dùng (cấu hình, khóa API,
  lịch sử, file Excel, CSV nhập tay) nằm ở %APPDATA%\\ProductScout.
- Có thể đổi thư mục dữ liệu bằng biến môi trường PRODUCT_SCOUT_DATA.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from . import edition

SRC_ROOT = Path(__file__).resolve().parent.parent
FROZEN = getattr(sys, "frozen", False)
RES = Path(getattr(sys, "_MEIPASS", SRC_ROOT))


def data_dir() -> Path:
    env = os.environ.get("PRODUCT_SCOUT_DATA")
    if env:
        d = Path(env)
    elif FROZEN:
        base = os.environ.get("APPDATA") or str(Path.home())
        d = Path(base) / edition.data_folder()
    else:
        d = SRC_ROOT
    d.mkdir(parents=True, exist_ok=True)
    return d


def ensure_user_files() -> Path:
    """Lần đầu chạy .exe: tạo config.toml và thư mục input/ mẫu trong thư mục dữ liệu."""
    d = data_dir()
    if FROZEN or os.environ.get("PRODUCT_SCOUT_DATA"):
        cfg = d / "config.toml"
        if not cfg.exists():
            shutil.copy(RES / "config.example.toml", cfg)
        inp = d / "input"
        if not inp.exists() and (RES / "input").exists():
            shutil.copytree(RES / "input", inp)
    (d / "output").mkdir(exist_ok=True)
    return d
