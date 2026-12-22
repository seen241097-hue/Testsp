"""Mã kích hoạt cho bản khách: ký/kiểm tra, đúng máy, hết hạn, lùi đồng hồ, khoá API và lịch đăng, tạo mã, sao lưu khoá ký."""
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import timedelta
from unittest import mock

from scout import edition, issuer, web
from scout import license as lic


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.day = lic.today()
        for p in (mock.patch.dict(os.environ, PRODUCT_SCOUT_DATA=self.tmp, SCOUT_AUTH_MEMORY=""),
                  mock.patch.object(lic, "today", lambda: self.day), mock.patch.object(lic, "_cache", {"at": 0.0, "st": None}),
                  mock.patch.object(lic, "_machine_seed", lambda: "may-khach")):
            p.start()
            self.addCleanup(p.stop)
        self.pub = issuer.create_key()
        p = mock.patch.object(lic, "PUBLIC_KEYS", (self.pub,))
        p.start()
        self.addCleanup(p.stop)

    def customer(self):
        p = mock.patch.object(edition, "CUSTOMER", True)
        p.start()
        self.addCleanup(p.stop)

    def code(self, days=30, machine=None, name="Shop Lan"):
        return issuer.issue(machine or lic.machine_code(), name, days)["code"]


class TestCode(Base):
    def test_internal_edition_needs_no_code(self):
        self.assertTrue(lic.active())

    def test_activate_and_expire(self):
        code = self.code(30)
        self.customer()
        self.assertFalse(lic.active())
        pretty = "Mã của bạn:\n" + code[:50].lower() + "\n " + code[50:]           # Zalo xuống dòng, đổi chữ thường
        st = lic.activate(pretty)
        self.assertEqual((st["active"], st["days_left"], st["name"]), (True, 30, "Shop Lan"))
        self.day += timedelta(days=29)
        self.assertEqual(lic.state(True)["days_left"], 1)
        self.day += timedelta(days=1)
        st = lic.state(True)
        self.assertEqual((st["active"], st["reason"]), (False, "expired"))
        self.day -= timedelta(days=20)                                            # vặn lùi đồng hồ
        self.assertFalse(lic.state(True)["active"])
        with self.assertRaises(lic.LicenseError):
            lic.activate(code)

    def test_wrong_machine_tampered_and_foreign_key(self):
        other = lic.machine_code(b"\x01\x02\x03\x04\x05")
        foreign, good = self.code(machine=other), self.code()
        self.customer()
        with self.assertRaisesRegex(lic.LicenseError, "máy khác"):
            lic.activate(foreign)
        raw = bytearray(lic._unb32(good.split("-")[1]))
        raw[9] ^= 1                                                               # sửa ngày hết hạn
        for bad in ("", "abc", good[:-8], "MKT1-" + lic._b32(bytes(raw))):
            with self.assertRaisesRegex(lic.LicenseError, "không đúng"):
                lic.activate(bad)
        with mock.patch.object(lic, "PUBLIC_KEYS", ("11" * 32,)), self.assertRaises(lic.LicenseError):
            lic.activate(good)
        self.assertFalse(lic.active())

    def test_copied_license_file_does_not_work_elsewhere(self):
        code = self.code()
        self.customer()
        lic.activate(code)
        with mock.patch.object(lic, "_machine_seed", lambda: "may-khac"):
            self.assertEqual(lic.state(True)["reason"], "machine")

    def test_clock_once_in_future_is_fixed_by_new_code(self):
        a, b = self.code(30), self.code(30)
        self.customer()
        lic.activate(a)
        self.day += timedelta(days=400)
        self.assertFalse(lic.state(True)["active"])
        self.day -= timedelta(days=400)
        self.assertTrue(lic.activate(b)["active"])

    def test_machine_code_typo(self):
        mc = lic.machine_code()
        self.assertEqual(lic.parse_machine(mc.lower().replace("-", " ")), lic.machine_bytes())
        wrong = ("A" if mc[0] != "A" else "B") + mc[1:]
        for bad in (wrong, "ABCD", ""):
            with self.assertRaises(lic.LicenseError):
                lic.parse_machine(bad)


class TestIssuer(Base):
    def test_renew_adds_to_old_expiry(self):
        mc = lic.machine_code()
        self.code(30)
        self.day += timedelta(days=20)
        r = issuer.issue(mc, "Shop Lan", 30, "ck 22/12")
        self.assertEqual((r["days_left"], r["extended"]), (40, True))
        rows = issuer.public()["rows"]
        self.assertEqual([x["latest"] for x in rows], [True, False])
        self.assertTrue(issuer.public()["embedded"])

    def test_bad_input(self):
        for m, n, d in (("x", "A", 30), (lic.machine_code(), "", 30), (lic.machine_code(), "A", 0), (lic.machine_code(), "A", "x")):
            with self.assertRaises(lic.LicenseError):
                issuer.issue(m, n, d)

    def test_long_unicode_name(self):
        self.assertTrue(lic.decode(self.code(name="Cửa hàng túi xách " * 5))["name"].startswith("Cửa hàng"))

    def test_backup_restore(self):
        with self.assertRaises(lic.LicenseError):
            issuer.create_key()                                                   # không ghi đè khoá đang có
        with self.assertRaises(lic.LicenseError):
            issuer.backup("ngan")
        pem = issuer.backup("mat-khau-dai")
        self.assertIn("ENCRYPTED", pem)
        os.remove(os.path.join(self.tmp, issuer.KEY_FILE))
        with self.assertRaises(lic.LicenseError):
            issuer.restore(pem, "sai-mat-khau")
        self.assertEqual(issuer.restore(pem, "mat-khau-dai"), self.pub)

    def test_broken_list_is_not_overwritten(self):
        p = os.path.join(self.tmp, issuer.LIST_FILE)
        with open(p, "w", encoding="utf-8") as f:
            f.write("{hỏng")
        with self.assertRaises(ValueError):
            self.code()
        with open(p, encoding="utf-8") as f:
            self.assertEqual(f.read(), "{hỏng")


class TestApi(Base):
    def setUp(self):
        super().setUp()
        self.srv, _ = web.make_server(port=0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def call(self, path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.srv.server_address[1]}{path}", data=None if body is None else json.dumps(body).encode(),
                                     headers={"X-Scout": "1", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_customer_locked_until_activated(self):
        code = self.code()
        self.customer()
        for path, body in (("/api/fb", None), ("/api/config", None), ("/api/fb/batch", {}), ("/api/settings", {}), ("/api/auth/state", None),
                           ("/api/license/../fb", None), ("/api/desktop", None)):
            self.assertEqual(self.call(path, body)[0], 402, path)
        self.assertEqual(self.call("/api/ping")[1]["app"], "MKT-TALLC-Khach")
        self.assertEqual(self.call("/api/license")[1]["machine"], lic.machine_code())
        self.assertEqual(self.call("/api/license/activate", {"code": "x"})[0], 400)
        self.assertEqual(self.call("/api/license/activate", {"code": code})[1]["days_left"], 30)
        self.assertEqual(self.call("/api/config")[0], 200)
        self.assertEqual(self.call("/api/issuer")[0], 404)                        # bản khách không tạo được mã
        self.assertEqual(self.call("/api/issuer/issue", {})[0], 404)

    def test_expired_stops_posting(self):
        from scout.facebook.poster import Poster
        code = self.code()
        fake = mock.Mock()
        fake.store.data = {"settings": {}}
        self.customer()
        self.assertTrue(Poster.paused(fake))
        lic.activate(code)
        self.assertFalse(Poster.paused(fake))

    def test_issuer_api_owner_only_and_hides_private_key(self):
        code, r = self.call("/api/issuer/issue", {"machine": lic.machine_code(), "name": "A", "days": "30"})
        self.assertEqual((code, r["row"]["days_left"]), (200, 30))
        with open(os.path.join(self.tmp, issuer.KEY_FILE), encoding="utf-8") as f:
            self.assertNotIn(json.load(f)["priv"], json.dumps(self.call("/api/issuer")[1]))
        with mock.patch.object(web._auth, "auth") as a:
            a.return_value.enabled.return_value = True
            a.return_value.user = {"role": "staff"}
            a.return_value.can.return_value = True
            for path, body in (("/api/issuer", None), ("/api/issuer/issue", {}), ("/api/issuer/backup", {"password": "x" * 9})):
                self.assertEqual(self.call(path, body)[0], 403)


if __name__ == "__main__":
    unittest.main()
