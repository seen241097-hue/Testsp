"""Đưa một bản đã phát hành ở Testsp lên trang tải app (kho mkt-tallc) và bật cảnh báo cập nhật.

  python scripts/up_trang_tai.py 1.3.120 --ghi-chu "Sửa lỗi A" --ghi-chu "Thêm B"      # bắt buộc cập nhật
  python scripts/up_trang_tai.py 1.3.120 --khong-bat-buoc --ghi-chu "…"                  # chỉ nhắc
Nhân viên tải bản nội bộ từ Google Drive: script dừng nếu GitHub chưa tự thay file Drive cho đúng bản này.
  --drive-da-thay   chủ app đã xác nhận tự thay file trên Drive bằng tay (Quản lý phiên bản)
Cần gh đã đăng nhập và có quyền ghi kho mkt-tallc. Chỉ đưa file bản KHÁCH lên kho công khai này.
"""
import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

SRC, WEB = "seen241097-hue/Testsp", "seen241097-hue/mkt-tallc"
DRIVE_STEP = "Thay bản nội bộ trên Google Drive"      # đúng tên bước trong build-exe.yml
ROOT = Path(__file__).resolve().parent.parent


def sh(*a, cwd=None):
    r = subprocess.run(a, cwd=cwd, text=True, capture_output=True)
    if r.returncode:
        raise SystemExit(f"Lỗi: {' '.join(a[:4])}\n{r.stderr[-600:]}")
    return r.stdout.strip()


def drive_ok(ban: str) -> bool:
    """Bước thay file trên Drive của lần đóng gói này đã chạy xong tốt đẹp chưa (bị bỏ qua = chưa)."""
    n = int(ban.rsplit(".", 1)[1])
    for page in range(1, 6):
        runs = json.loads(sh("gh", "api", f"repos/{SRC}/actions/runs?per_page=100&page={page}"))["workflow_runs"]
        for r in runs:
            if r["run_number"] == n and r["path"].endswith("build-exe.yml"):
                jobs = json.loads(sh("gh", "api", f"repos/{SRC}/actions/runs/{r['id']}/jobs"))["jobs"]
                return any(s["name"] == DRIVE_STEP and s["conclusion"] == "success" for j in jobs for s in j["steps"])
        if len(runs) < 100:
            break
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ban")
    ap.add_argument("--ghi-chu", action="append", default=[])
    ap.add_argument("--khong-bat-buoc", action="store_true")
    ap.add_argument("--drive-da-thay", action="store_true")
    a = ap.parse_args()
    if not a.drive_da_thay and not drive_ok(a.ban):
        raise SystemExit(f"Dừng: file trên Google Drive chưa được thay bằng bản {a.ban}. Nhờ chủ app thay tay rồi chạy lại với --drive-da-thay")
    tag, exe = f"v{a.ban}", "MKT-TALLC-Khach.exe"
    with tempfile.TemporaryDirectory() as t:
        rel = json.loads(sh("gh", "api", f"repos/{SRC}/releases/tags/{tag}"))
        aid = next(x["id"] for x in rel["assets"] if x["name"] == exe)
        with open(Path(t) / exe, "wb") as f:           # dùng REST để chạy được cả khi kho mã nguồn đã riêng tư
            subprocess.run(["gh", "api", "-H", "Accept: application/octet-stream", f"repos/{SRC}/releases/assets/{aid}"], stdout=f, check=True)
        want = next(x["size"] for x in rel["assets"] if x["name"] == exe)
        if (Path(t) / exe).stat().st_size != want:
            raise SystemExit("File tải về không đủ dung lượng – chạy lại")
        sha = hashlib.sha256((Path(t) / exe).read_bytes()).hexdigest()
        w = Path(t) / "web"
        sh("git", "clone", "-q", "--depth", "1", f"https://github.com/{WEB}.git", str(w))
        for f in ("index.html", "logo.png", "favicon.ico", ".nojekyll"):
            shutil.copy(ROOT / "site" / f, w / f)
        shutil.copytree(ROOT / "site" / "tram", w / "tram", dirs_exist_ok=True)
        for name in ("khach.json", "noi-bo.json"):
            old = json.loads((w / name).read_text(encoding="utf-8")) if (w / name).exists() else {}
            base = json.loads((ROOT / "site" / name).read_text(encoding="utf-8"))
            d = {"latest": a.ban, "min": old.get("min", "") if a.khong_bat_buoc else a.ban, "date": datetime.now().strftime("%d/%m/%Y"),
                 "notes": a.ghi_chu, "url": old.get("url") or base["url"]}
            if old.get("tg_relay"):
                d["tg_relay"] = old["tg_relay"]
            if name == "khach.json":
                d["sha256"] = sha
            (w / name).write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        if (Path(t) / exe).stat().st_size > 99_000_000:
            raise SystemExit("File quá 100 MB, GitHub không nhận – cần chỗ chứa khác")
        shutil.copy(Path(t) / exe, w / exe)            # file và thông tin bản mới lên trang cùng một lúc
        sh("git", "add", "-A", cwd=w)
        sh("git", "commit", "-qm", f"Bản {a.ban}", cwd=w)
        sh("git", "push", "-q", "origin", "HEAD:main", cwd=w)
        print("Xong:", a.ban, sha)


if __name__ == "__main__":
    main()
