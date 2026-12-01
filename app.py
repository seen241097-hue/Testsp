"""Điểm khởi động của ứng dụng ProductScout.exe.

Bấm đúp → mở giao diện trong trình duyệt. Có tham số → chạy dòng lệnh như run.py
(ví dụ: ProductScout.exe --mode auto --keywords "túi xách nữ" --sink google).
"""
import sys


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if len(sys.argv) > 1 and sys.argv[1] != "--web":
        from run import main as cli
        from scout.paths import ensure_user_files
        ensure_user_files()
        sys.exit(cli(sys.argv[1:]))
    from scout.web import serve
    try:
        serve()
    except SystemExit as e:
        print(e)
        input("Nhấn Enter để đóng…")


if __name__ == "__main__":
    main()
