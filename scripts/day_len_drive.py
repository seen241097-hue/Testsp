"""Thay nội dung MKT-TALLC.exe trên Google Drive bằng bản vừa đóng gói (GitHub Actions chạy sau khi đăng bản phát hành).

  python scripts/day_len_drive.py dist/MKT-TALLC.exe 1.3.126
Khoá tài khoản máy của Google nằm trong biến DRIVE_KEY (GitHub Secrets), không ghi ra màn hình hay tệp.
Chỉ thay file có sẵn mà chủ app đã chia sẻ cho tài khoản máy, nên link không đổi; không tạo hay xoá file nào.
"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

NAME = "MKT-TALLC.exe"
KD = "KD-TALLC.exe"            # app trực chat; chủ app chưa đưa file lên Drive thì chỉ nhắc, không báo lỗi
API = "https://www.googleapis.com/drive/v3/files"
UP = "https://www.googleapis.com/upload/drive/v3/files"
FIELDS = "id,name,size,md5Checksum,capabilities(canEdit),permissions(type,role)"


class Loi(Exception):
    pass


class ChuaCo(Loi):
    pass


def session(raw: str):
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account
    try:
        cred = service_account.Credentials.from_service_account_info(json.loads(raw), scopes=["https://www.googleapis.com/auth/drive"])
    except (ValueError, KeyError, TypeError):
        raise Loi("DRIVE_KEY không đúng dạng – dán lại toàn bộ nội dung tệp khoá .json") from None
    return AuthorizedSession(cred)


def call(s, method, url, wait=time.sleep, **kw):
    """Gọi Google, thử lại khi Google bận. Lỗi thì chỉ báo mã và lý do của Google."""
    for i in range(4):
        r = s.request(method, url, timeout=600, **kw)
        if r.status_code < 400:
            return r
        if r.status_code not in (429, 500, 502, 503, 504) or i == 3:
            break
        wait(5 * 2 ** i)
    try:
        e = r.json()["error"]
        why = f'{e.get("message", "")} [{", ".join(x.get("reason", "") for x in e.get("errors", []))}]'
    except (ValueError, KeyError, TypeError, AttributeError):
        why = ""
    raise Loi(f"Google báo lỗi {r.status_code}: {why[:300]}")


def push(s, exe: Path, ver: str, wait=time.sleep) -> str:
    if exe.name not in (NAME, KD):
        raise Loi(f"Chỉ được đẩy {NAME} và {KD} (bản nội bộ), không đẩy {exe.name}")
    name = exe.name
    data = exe.read_bytes()
    md5 = hashlib.md5(data).hexdigest()
    fs = call(s, "GET", API, wait, params={"q": f"name = '{name}' and trashed = false", "fields": f"files({FIELDS})", "pageSize": 10}).json().get("files", [])
    if not fs:
        raise (ChuaCo if name == KD else Loi)(f"Tài khoản máy chưa thấy {name} trên Drive – kiểm tra tên file và đã chia sẻ file cho email của tài khoản máy chưa")
    if len(fs) > 1:
        raise Loi(f"Có {len(fs)} file {name} chia sẻ cho tài khoản máy – chỉ để lại một file")
    f = fs[0]
    if not (f.get("capabilities") or {}).get("canEdit"):
        raise Loi("Tài khoản máy chỉ có quyền xem – đổi thành Người chỉnh sửa cho riêng file này")
    if any(p.get("type") in ("anyone", "domain") and p.get("role") != "reader" for p in f.get("permissions") or []):
        raise Loi("Ai có link cũng sửa được file này – đổi 'Bất kỳ ai có đường liên kết' thành Người xem rồi chạy lại")
    if f.get("md5Checksum") != md5:
        r = call(s, "PATCH", f"{UP}/{f['id']}", wait, params={"uploadType": "resumable"}, json={"description": f"{name[:-4]} {ver}"},
                 headers={"X-Upload-Content-Type": "application/octet-stream", "X-Upload-Content-Length": str(len(data))})
        call(s, "PUT", r.headers["Location"], wait, data=data, headers={"Content-Type": "application/octet-stream"})
    got = call(s, "GET", f"{API}/{f['id']}", wait, params={"fields": FIELDS}).json()
    if got.get("md5Checksum") != md5 or got.get("name") != name:
        raise Loi("File trên Drive chưa khớp bản vừa đóng gói")
    return md5


def main(argv) -> int:
    try:
        push(session(os.environ.get("DRIVE_KEY", "")), Path(argv[1]), argv[2])
    except ChuaCo as e:
        print(f"::warning::{e}")
        return 0
    except Loi as e:
        print(f"::error::Chưa thay được file trên Drive: {e}")
        return 1
    print(f"Đã thay {Path(argv[1]).name} trên Drive bằng bản {argv[2]}, kiểm tra khớp.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
