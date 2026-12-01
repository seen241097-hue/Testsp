"""Đọc cấu hình (TOML) và biến môi trường (.env)."""
from __future__ import annotations

import copy
import os
import tomllib
from pathlib import Path

from .paths import RES, SRC_ROOT, data_dir

ROOT = SRC_ROOT


def env_path() -> Path:
    return data_dir() / ".env"


def read_env_file(path: Path | None = None) -> dict:
    path = path or env_path()
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def load_dotenv(path: Path | None = None, override: bool = False) -> None:
    """Nạp .env (KEY=VALUE). Mặc định không ghi đè biến đã có."""
    for k, v in read_env_file(path).items():
        if override:
            os.environ[k] = v
        else:
            os.environ.setdefault(k, v)


def save_env(values: dict, path: Path | None = None) -> None:
    """Ghi/cập nhật các khóa vào .env (giữ nguyên khóa khác). Giá trị rỗng = không đổi."""
    path = path or env_path()
    cur = read_env_file(path)
    for k, v in values.items():
        if v is not None and str(v).strip() != "":
            cur[k] = str(v).strip()
    path.write_text("".join(f"{k}={v}\n" for k, v in cur.items()), encoding="utf-8")
    load_dotenv(path, override=True)


def load_config(path: str | Path | None = None) -> dict:
    load_dotenv()
    if path is None:
        path = data_dir() / "config.toml"
        if not path.exists():
            path = RES / "config.example.toml"
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    cfg["_path"] = str(path)
    return cfg


def with_overrides(cfg: dict, **run_overrides) -> dict:
    """Tạo bản sao cấu hình với tham số chạy từ giao diện/CLI."""
    out = copy.deepcopy(cfg)
    for k, v in run_overrides.items():
        if v is not None:
            out.setdefault("run", {})[k] = v
    if run_overrides.get("days_back"):
        out.setdefault("filters", {}).setdefault("default", {})["max_age_days"] = run_overrides["days_back"]
    return out


def video_filter(cfg: dict, platform: str, category: str | None) -> dict:
    f = cfg.get("filters", {})
    merged = dict(f.get("default", {}))
    plat = f.get(platform, {})
    merged.update({k: v for k, v in plat.items() if k != "categories"})
    if category:
        merged.update(plat.get("categories", {}).get(category, {}))
    return merged


def is_assumption(cfg: dict, key: str) -> bool:
    return key not in set(cfg.get("costs", {}).get("verified_cost_keys", []))


ECONOMY = {"videos_per_keyword": 15, "comments_per_video": 10, "max_products_per_run": 5,
           "offers_per_product": 6, "listings_per_product": 8}


def apply_economy(cfg: dict) -> dict:
    """Chế độ tiết kiệm: hạ số lượng lấy về để vừa gói miễn phí Apify (5 USD/tháng)."""
    a = cfg.setdefault("auto", {})
    for k, v in ECONOMY.items():
        a[k] = min(int(a.get(k, v)), v)
    cfg.setdefault("run", {})["economy"] = True
    return cfg
