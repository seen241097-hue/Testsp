import shutil
import tempfile
import unittest
from pathlib import Path

from scout.auth import Auth, AuthError, perm_for
from scout.sheets.backends import MemoryBackend


class AuthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.sheet = MemoryBackend()
        self.t = [1000.0]
        self.mk = lambda d=None: Auth(backend_factory=lambda: self.sheet, data_dir=d or self.tmp, clock=lambda: self.t[0])

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_flow(self):
        owner = self.mk()
        self.assertFalse(owner.enabled())
        self.assertTrue(owner.can("ads"))                       # chưa bật đăng nhập → dùng như cũ
        owner.setup_owner("Chu@Shop.vn", "Xuân Anh", "matkhau1")
        self.assertTrue(owner.enabled())
        self.assertNotIn("matkhau1", str(self.sheet.tabs))     # không lưu mật khẩu dạng chữ
        owner.save_user("nv1@shop.vn", "Lan", ["post", "s1688", "bogus"], True, "123456")
        with self.assertRaises(ValueError):
            owner.save_user("nv2@shop.vn", "B", [], True, "12")   # mật khẩu quá ngắn
        # máy nhân viên (thư mục khác, cùng Google Sheet)
        d2 = self.tmp / "nv"
        d2.mkdir()
        staff = self.mk(d2)
        self.assertTrue(staff.state()["need_login"])
        with self.assertRaises(AuthError):
            staff.login("nv1@shop.vn", "sai")
        u = staff.login("NV1@shop.vn", "123456", remember=True)
        self.assertEqual(u["perms"], ["post", "s1688"])
        self.assertTrue(staff.can("post") and not staff.can("ads") and not staff.can("set"))
        with self.assertRaises(AuthError):
            staff.list_users()                                  # nhân viên không quản lý tài khoản
        again = self.mk(d2)                                     # mở lại app → nhớ đăng nhập
        self.assertTrue(again.restore())
        self.assertEqual(again.user["email"], "nv1@shop.vn")
        owner.save_user("nv1@shop.vn", "Lan", ["post"], False)  # chủ khoá tài khoản
        self.t[0] += 200
        self.assertFalse(again.can("post"))                     # tự làm mới → bị đăng xuất
        self.assertIsNone(again.user)
        with self.assertRaises(AuthError):
            staff.login("nv1@shop.vn", "123456")
        owner.save_user("nv1@shop.vn", "Lan", ["post", "ads"], True, "moi12345")
        staff.login("nv1@shop.vn", "moi12345")
        staff.change_password("moi12345", "abcdef")
        self.assertTrue(self.mk(d2).login("nv1@shop.vn", "abcdef"))
        owner.delete_user("nv1@shop.vn")
        with self.assertRaises(AuthError):
            owner.delete_user("chu@shop.vn")                    # không xoá chủ
        self.assertEqual([u["email"] for u in owner.list_users()], ["chu@shop.vn"])

    def test_perm_map(self):
        self.assertEqual(perm_for("/api/fb/batch"), "post")
        self.assertEqual(perm_for("/api/fb/browser/show"), "fb")
        self.assertEqual(perm_for("/api/fb/staff/add"), "staff")
        self.assertEqual(perm_for("/api/fb"), "post")
        self.assertEqual(perm_for("/api/ads/objects"), "ads")
        self.assertEqual(perm_for("/api/1688/search"), "s1688")
        self.assertEqual(perm_for("/api/img/jobs?x=1"), "imged")
        self.assertEqual(perm_for("/api/settings"), "set")
        self.assertIsNone(perm_for("/api/config"))


if __name__ == "__main__":
    unittest.main()
