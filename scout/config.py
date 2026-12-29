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


SECRET_SUFFIXES = ("_TOKEN", "_API_KEY", "_SECRET")


def is_secret(key: str) -> bool:
    """Khoá bí mật trong .env (API key, token) – lưu mã hoá DPAPI, không lưu dạng chữ."""
    return key.upper().endswith(SECRET_SUFFIXES)


def _read_raw(path: Path) -> dict:
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def read_env_file(path: Path | None = None) -> dict:
    """Đọc .env, tự giải mã khoá đã mã hoá. Khoá không giải mã được (vd copy từ máy khác) thì bỏ qua."""
    from .secretstore import unprotect
    out = {}
    for k, v in _read_raw(path or env_path()).items():
        try:
            out[k] = unprotect(v)
        except Exception:  # noqa: BLE001
            continue
    return out


def _write_env(path: Path, values: dict) -> None:
    from .secretstore import PREFIX_DPAPI, PREFIX_PLAIN, protect
    lines = []
    for k, v in values.items():
        if is_secret(k) and v and not v.startswith((PREFIX_DPAPI, PREFIX_PLAIN)):
            v = protect(v)
        lines.append(f"{k}={v}\n")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("".join(lines), encoding="utf-8")
    os.replace(tmp, path)


def secure_env_file(path: Path | None = None) -> bool:
    """Mã hoá các khoá còn lưu dạng chữ trong .env (bản cũ). True = đã ghi lại file."""
    from .secretstore import PREFIX_DPAPI, PREFIX_PLAIN
    path = path or env_path()
    raw = _read_raw(path)
    if not any(is_secret(k) and v and not v.startswith((PREFIX_DPAPI, PREFIX_PLAIN)) for k, v in raw.items()):
        return False
    _write_env(path, read_env_file(path))
    return True


def load_dotenv(path: Path | None = None, override: bool = False) -> None:
    """Nạp .env (KEY=VALUE). Mặc định không ghi đè biến đã có."""
    for k, v in read_env_file(path).items():
        if override:
            os.environ[k] = v
        else:
            os.environ.setdefault(k, v)


_ENV_AT = {"t": None}


def sync_env() -> None:
    """Khoá vừa đổi ở app kia trên cùng máy (MKT-TALLC ↔ KD-TALLC) → nạp lại. Gọi nhiều cũng nhẹ: chỉ xem giờ sửa file."""
    try:
        t = env_path().stat().st_mtime_ns
    except OSError:
        return
    if t != _ENV_AT["t"]:
        load_dotenv(override=_ENV_AT["t"] is not None)
        _ENV_AT["t"] = t


def save_env(values: dict, path: Path | None = None) -> None:
    """Ghi/cập nhật các khóa vào .env (giữ nguyên khóa khác). Giá trị rỗng = không đổi. Khoá bí mật được mã hoá."""
    path = path or env_path()
    cur = read_env_file(path)
    for k, v in values.items():
        if v is not None and str(v).strip() != "":
            cur[k] = str(v).strip()
    _write_env(path, cur)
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


ECONOMY = {"videos_per_keyword": 15, "comments_per_video": 0, "max_products_per_run": 5,
           "offers_per_product": 6, "listings_per_product": 8}


def apply_economy(cfg: dict) -> dict:
    """Chế độ tiết kiệm: hạ số lượng lấy về để vừa gói miễn phí Apify (5 USD/tháng)."""
    a = cfg.setdefault("auto", {})
    for k, v in ECONOMY.items():
        a[k] = min(int(a.get(k, v)), v)
    cfg.setdefault("run", {})["economy"] = True
    return cfg
