"""Chạy phân tích từ dòng lệnh.

Ví dụ:
  python run.py                          # chạy với config.toml (hoặc config.example.toml)
  python run.py --mode sample --sink xlsx
  python run.py --mode live --sink google --keywords "túi xách nữ,túi du lịch" --days 30
  python run.py --web                    # mở giao diện tại http://127.0.0.1:8765
"""
from __future__ import annotations

import argparse
import sys

from scout.config import load_config, with_overrides
from scout.pipeline import run_pipeline
from scout.sheets.backends import make_backend


def main(argv=None):
    ap = argparse.ArgumentParser(description="Nghiên cứu sản phẩm: TikTok/Douyin → 1688 → thị trường VN → Google Sheets")
    ap.add_argument("--config")
    ap.add_argument("--mode", choices=["sample", "live"])
    ap.add_argument("--sink", choices=["google", "xlsx"])
    ap.add_argument("--keywords", help="danh sách từ khóa, cách nhau bằng dấu phẩy")
    ap.add_argument("--categories", help="danh sách ngành hàng, cách nhau bằng dấu phẩy")
    ap.add_argument("--days", type=int)
    ap.add_argument("--data-dir", help="thư mục CSV nhập tay (mặc định: sample_data hoặc input)")
    ap.add_argument("--web", action="store_true", help="mở giao diện web")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args(argv)

    if a.web:
        from scout.web import serve
        serve(a.config, a.port)
        return 0

    cfg = with_overrides(
        load_config(a.config), mode=a.mode, days_back=a.days,
        keywords=[k.strip() for k in a.keywords.split(",")] if a.keywords else None,
        categories=[k.strip() for k in a.categories.split(",")] if a.categories else None,
    )
    if a.sink:
        cfg.setdefault("sink", {})["type"] = a.sink

    def progress(e):
        if e["type"] == "step":
            print(f"[{e['pct']:3d}%] {e['msg']}")
        elif e["result"] != "OK":
            print(f"      ⚠ {e['source']}: {e['result']} – {e['detail']}")

    backend = make_backend(cfg)
    s = run_pipeline(cfg, backend=backend, progress=progress, data_dir=a.data_dir)
    print(f"\nKết quả ghi tại: {s['location']}")
    print(f"{s['videos']} video · {s['products']} mẫu sản phẩm · {s['offers']} nguồn 1688 · {s['listings']} listing VN\n")
    for p in s["top"]:
        cpa = f"{p['cpa']:,.0f}đ" if p["cpa"] is not None else "—"
        print(f"  {p['score']:5.1f}  {p['status']:<13} CPA hòa vốn {cpa:>10}  {p['name']}")
    if s["errors"]:
        print("\nNguồn lỗi:")
        for e in s["errors"]:
            print(f"  - {e['source']}: {e['detail']}")
    return 0 if s["sink_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
