"""Tự thay file nội bộ trên Google Drive: chỉ thay đúng một file có sẵn, dừng khi quyền chia sẻ không an toàn."""
import contextlib
import hashlib
import importlib.util
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


D, U = load("day_len_drive"), load("up_trang_tai")


class R:
    def __init__(self, body=None, code=200, headers=None):
        self.status_code, self.body, self.headers = code, body or {}, headers or {}

    def json(self):
        return self.body


class Fake:
    """Google Drive giả: một danh sách file, ghi lại mọi lệnh."""
    def __init__(self, files, busy=0, drop=False):
        self.files, self.busy, self.drop, self.calls = files, busy, drop, []

    def request(self, method, url, **kw):
        self.calls.append(method)
        if self.busy:
            self.busy -= 1
            return R(code=503)
        if method == "PATCH":
            return R(headers={"Location": "https://up/1"})
        if method == "PUT":
            if not self.drop:
                self.files[0]["md5Checksum"] = hashlib.md5(kw["data"]).hexdigest()
            return R()
        return R({"files": self.files}) if url == D.API else R(self.files[0])


def f(**kw):
    return {"id": "1", "name": D.NAME, "md5Checksum": "cu", "capabilities": {"canEdit": True},
            "permissions": [{"type": "anyone", "role": "reader"}, {"type": "user", "role": "writer"}], **kw}


class DriveTest(unittest.TestCase):
    def test_kd_file(self):
        """KD-TALLC.exe chưa có trên Drive thì chỉ nhắc; có rồi thì thay như bản tổng, không lẫn tên."""
        with tempfile.TemporaryDirectory() as t, mock.patch.dict(os.environ, {"DRIVE_KEY": "{}"}):
            exe = Path(t) / "KD-TALLC.exe"
            exe.write_bytes(b"moi")
            for files, code in (([], 0), ([f(name=D.KD)], 0), ([f()], 1)):
                with mock.patch.object(D, "session", lambda raw, files=files: Fake(files)), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(D.main(["x", str(exe), "1.3.1"]), code)
            (Path(t) / "MKT-TALLC-Khach.exe").write_bytes(b"x")
            with self.assertRaises(D.Loi):
                D.push(Fake([f()]), Path(t) / "MKT-TALLC-Khach.exe", "1")

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.exe = Path(t.name) / D.NAME
        self.exe.write_bytes(b"ban moi")

    def push(self, s, exe=None):
        return D.push(s, exe or self.exe, "1.3.126", wait=lambda _: None)

    def test_replaces_same_file(self):
        s = Fake([f()], busy=2)
        self.assertEqual(self.push(s), hashlib.md5(b"ban moi").hexdigest())
        self.assertEqual(s.calls, ["GET", "GET", "GET", "PATCH", "PUT", "GET"])
        s.calls.clear()
        self.push(s)                                       # chạy lại: đã đúng bản thì không tải lên nữa
        self.assertEqual(s.calls, ["GET", "GET"])

    def test_stops_before_upload(self):
        bad = {"chưa thấy": [], "2 file": [f(), f(id="2")], "quyền xem": [f(capabilities={"canEdit": False})],
               "Người xem": [f(permissions=[{"type": "anyone", "role": "writer"}])]}
        for msg, files in bad.items():
            s = Fake(files)
            with self.assertRaisesRegex(D.Loi, msg):
                self.push(s)
            self.assertEqual(s.calls, ["GET"])
        s = Fake([f()])
        with self.assertRaises(D.Loi):
            self.push(s, self.exe.with_name("MKT-TALLC-Khach.exe"))
        self.assertEqual(s.calls, [])

    def test_mismatch_and_bad_key(self):
        with self.assertRaisesRegex(D.Loi, "chưa khớp"):
            self.push(Fake([f()], drop=True))
        for raw in ("", "BI-MAT-123", '{"private_key": "BI-MAT-123"}'):
            out = io.StringIO()
            with mock.patch.dict(os.environ, DRIVE_KEY=raw), contextlib.redirect_stdout(out):
                self.assertEqual(D.main(["", str(self.exe), "1.3.126"]), 1)
            self.assertNotIn("BI-MAT", out.getvalue())

    def test_site_waits_for_drive(self):
        yml = (ROOT / ".github/workflows/build-exe.yml").read_text(encoding="utf-8")
        self.assertIn(f"- name: {U.DRIVE_STEP}\n", yml)
        for concl, ok in (("success", True), ("skipped", False), ("failure", False)):
            ans = ['{"workflow_runs": [{"id": 9, "run_number": 126, "path": ".github/workflows/build-exe.yml"}]}',
                   '{"jobs": [{"steps": [{"name": "%s", "conclusion": "%s"}]}]}' % (U.DRIVE_STEP, concl)]
            with mock.patch.object(U, "sh", side_effect=ans):
                self.assertEqual(U.drive_ok("1.3.126"), ok)


if __name__ == "__main__":
    unittest.main()
