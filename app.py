"""Điểm khởi động của ứng dụng MKT-TALLC.exe.

Bấm đúp → mở MKT-TALLC trong cửa sổ ứng dụng của Google Chrome (chỉ dùng Chrome), có biểu tượng ở khay.
  --tray     khởi động ẩn ở khay (dùng khi bật "Khởi động cùng Windows")
  --browser  mở giao diện trong một tab Google Chrome thường
Tham số khác → chạy dòng lệnh như run.py (vd: MKT-TALLC.exe --mode auto --keywords "túi xách nữ" --sink google).
"""
import sys


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = sys.argv[1:]
    if args and args[0] not in ("--web", "--browser", "--tray"):
        from run import main as cli
        from scout.paths import data_dir, ensure_user_files
        from scout import license as lic
        ensure_user_files()
        if sys.stdout is None:          # bản .exe dạng cửa sổ không có màn hình đen → ghi ra file
            sys.stdout = sys.stderr = open(data_dir() / "cli.log", "a", encoding="utf-8")  # noqa: SIM115
        if not lic.active():
            print("Chưa có mã kích hoạt còn hạn – mở app để nhập mã. Mã máy:", lic.machine_code())
            sys.exit(3)
        sys.exit(cli(args))
    try:
        if args and args[0] in ("--web", "--browser"):
            from scout.web import serve
            serve()
        else:
            from scout.desktop import run
            sys.exit(run(hidden=bool(args and args[0] == "--tray")))
    except SystemExit as e:
        if e.code not in (None, 0, 1):
            from scout.desktop import message
            message(str(e.code))
        raise


if __name__ == "__main__":
    main()
