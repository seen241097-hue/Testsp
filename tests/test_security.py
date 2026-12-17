"""Khoá dùng chung cho nhân viên, xuất cấu hình, quyền chủ."""
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from scout import auth as _auth
from scout import teamkeys
from scout.sheets.backends import MemoryBackend

ENV_KEYS = ["PRODUCT_SCOUT_DATA", "GOOGLE_SERVICE_ACCOUNT_FILE", "GOOGLE_STAFF_SA_FILE", "GOOGLE_SHEET_ID", "APIFY_TOKEN",
            "GEMINI_API_KEY", "SCOUT_USER", "OPENAI_API_KEY"]


def sa(email, key="-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n", kid="k1"):
    return json.dumps({"type": "service_account", "client_email": email, "private_key": key, "private_key_id": kid})


class EnvCase(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.get(k) for k in ENV_KEYS}
        for k in ENV_KEYS:
            os.environ.pop(k, None)
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["PRODUCT_SCOUT_DATA"] = str(self.tmp)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def main_key(self, email="chinh@proj.iam.gserviceaccount.com"):
        p = self.tmp / teamkeys.MAIN_REL
        teamkeys.write_sa_text(p, sa(email, kid="main"))
        os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"] = teamkeys.MAIN_REL


class TeamKeysTest(EnvCase):
    def test_staff_key_and_protect(self):
        self.main_key()
        with self.assertRaises(ValueError):
            teamkeys.save_staff_sa("không phải json")
        with self.assertRaises(ValueError):                       # không được dùng chính khoá chính
            teamkeys.save_staff_sa(sa("CHINH@proj.iam.gserviceaccount.com"))
        em = teamkeys.save_staff_sa(sa("nv@proj.iam.gserviceaccount.com", kid="staff"))
        self.assertEqual(em, "nv@proj.iam.gserviceaccount.com")
        self.assertEqual(teamkeys.staff_email(), em)
        mem = MemoryBackend()
        self.assertTrue(teamkeys.protect_accounts(mem)["ok"])
        self.assertEqual(mem.tab_editors(_auth.TAB_NAME), ["chinh@proj.iam.gserviceaccount.com"])
        c = teamkeys.check(mem, mem)
        self.assertTrue(c["protected"] and c["staff_read"], c)
        mem.protect_tab(_auth.TAB_NAME, ["chinh@proj.iam.gserviceaccount.com", em])     # khoá sai → báo lỗi
        self.assertFalse(teamkeys.check(mem, mem)["protected"])

    def test_export_never_contains_main_key(self):
        from scout import web
        self.main_key()
        os.environ["GOOGLE_SHEET_ID"] = "abc"
        os.environ["APIFY_TOKEN"] = "apify_tok_123456"
        out = web.export_config()
        self.assertEqual(out["config"]["service_account_json"], "")
        self.assertTrue(out["warnings"])
        self.assertNotIn("main", json.dumps(out))
        teamkeys.save_staff_sa(sa("nv@proj.iam.gserviceaccount.com", kid="staff"))
        out = web.export_config(["sheet", "apify"])
        self.assertEqual(out["config"]["values"]["APIFY_TOKEN"], "apify_tok_123456")
        self.assertIn("nv@proj", out["config"]["service_account_json"])
        self.assertNotIn("chinh@", json.dumps(out))
        self.assertFalse(out["warnings"])

    def test_staff_cannot_change_password_when_tab_locked(self):
        class Locked(MemoryBackend):
            locked = False

            def write(self, tab, headers, rows):
                if self.locked:
                    raise PermissionError("The caller does not have permission")
                super().write(tab, headers, rows)

        mem = Locked()
        a = _auth.Auth(backend_factory=lambda: mem, data_dir=self.tmp)
        a.setup_owner("chu@shop.vn", "Chủ", "matkhau1")
        a.save_user("nv@shop.vn", "Lan", ["post"], True, "123456")
        mem.locked = True
        (self.tmp / "nv").mkdir()
        b = _auth.Auth(backend_factory=lambda: mem, data_dir=self.tmp / "nv")
        b.login("nv@shop.vn", "123456")                          # đăng nhập vẫn được dù không ghi được giờ đăng nhập
        with self.assertRaises(_auth.AuthError) as cm:
            b.change_password("123456", "abcdef")
        self.assertIn("nhờ chủ", str(cm.exception))
        b.login("nv@shop.vn", "123456")                          # mật khẩu cũ vẫn đúng


class SlimExportRotateTest(EnvCase):
    def setUp(self):
        super().setUp()
        self._tg = teamkeys.tg_token
        teamkeys.tg_token = lambda: "123456:" + "A" * 35

    def tearDown(self):
        teamkeys.tg_token = self._tg
        super().tearDown()

    def test_slim_export_and_rotation_status(self):
        self.main_key()
        teamkeys.save_staff_sa(sa("nv@proj.iam.gserviceaccount.com", kid="staff"))
        os.environ.update(GOOGLE_SHEET_ID="abc", APIFY_TOKEN="apify_tok_123456", GEMINI_API_KEY="gem_key_123456")
        cfg = teamkeys.build_export()["config"]                 # mặc định: chỉ Google Sheet
        self.assertEqual(cfg["values"].get("GOOGLE_SHEET_ID"), "abc")
        self.assertNotIn("APIFY_TOKEN", cfg["values"])
        self.assertNotIn("GEMINI_API_KEY", cfg["values"])
        self.assertEqual(cfg["telegram_bot_token"], "")
        cfg = teamkeys.build_export(["sheet", "gemini", "telegram"])["config"]
        self.assertEqual(cfg["values"]["GEMINI_API_KEY"], "gem_key_123456")
        self.assertTrue(cfg["telegram_bot_token"])
        self.assertNotIn("APIFY_TOKEN", cfg["values"])
        log = (self.tmp / teamkeys.LOG_FILE).read_text()
        self.assertNotIn("gem_key_123456", log)                  # nhật ký chỉ lưu dấu vân tay
        st = {k["id"]: k for k in teamkeys.keys_state()}
        self.assertEqual(st["GEMINI_API_KEY"]["level"], "given")
        self.assertEqual(st["staff_sa"]["level"], "given")
        self.assertEqual(st["APIFY_TOKEN"]["level"], "old")
        self.assertEqual(st["main_sa"]["level"], "old")
        with self.assertRaises(ValueError):
            teamkeys.rotate("GEMINI_API_KEY", "gem_key_123456")   # giống khoá cũ
        teamkeys.rotate("GEMINI_API_KEY", "gem_key_new_999")
        self.assertEqual(os.environ["GEMINI_API_KEY"], "gem_key_new_999")
        with self.assertRaises(ValueError):                       # khoá chính phải cùng service account
            teamkeys.rotate("main_sa", sa("khac@proj.iam.gserviceaccount.com", kid="m2"))
        teamkeys.rotate("main_sa", sa("chinh@proj.iam.gserviceaccount.com", kid="m2"))
        st = {k["id"]: k for k in teamkeys.keys_state()}
        self.assertEqual(st["GEMINI_API_KEY"]["level"], "ok")
        self.assertEqual(st["main_sa"]["level"], "ok")


class EncryptAtRestTest(EnvCase):
    def test_env_secrets_encrypted_and_migrated(self):
        from scout import config
        env = self.tmp / ".env"
        env.write_text("APIFY_TOKEN=apify_plain_123456\nGOOGLE_SHEET_ID=sheet123\nSCOUT_USER=Lan\n", encoding="utf-8")
        self.assertEqual(config.read_env_file(env)["APIFY_TOKEN"], "apify_plain_123456")   # file bản cũ vẫn đọc được
        self.assertTrue(config.secure_env_file(env))
        raw = env.read_text(encoding="utf-8")
        self.assertNotIn("apify_plain_123456", raw)
        self.assertIn("GOOGLE_SHEET_ID=sheet123", raw)                 # giá trị không bí mật giữ nguyên
        self.assertFalse(config.secure_env_file(env))                  # lần 2 không cần ghi lại
        config.save_env({"GEMINI_API_KEY": "gem_secret_999"}, env)
        raw = env.read_text(encoding="utf-8")
        self.assertNotIn("gem_secret_999", raw)
        self.assertNotIn("apify_plain_123456", raw)
        d = config.read_env_file(env)
        self.assertEqual((d["APIFY_TOKEN"], d["GEMINI_API_KEY"], d["SCOUT_USER"]), ("apify_plain_123456", "gem_secret_999", "Lan"))
        self.assertEqual(os.environ["GEMINI_API_KEY"], "gem_secret_999")

    def test_service_account_file_encrypted(self):
        p = self.tmp / teamkeys.MAIN_REL
        p.parent.mkdir(parents=True)
        p.write_text(sa("chinh@x.iam.gserviceaccount.com"), encoding="utf-8")       # file bản cũ dạng chữ
        os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"] = teamkeys.MAIN_REL
        self.assertEqual(teamkeys.main_email(), "chinh@x.iam.gserviceaccount.com")
        self.assertEqual(teamkeys.secure_sa_files(), 1)
        raw = p.read_text(encoding="utf-8")
        self.assertNotIn("PRIVATE KEY", raw)
        self.assertNotIn("chinh@", raw)
        self.assertEqual(teamkeys.main_email(), "chinh@x.iam.gserviceaccount.com")
        self.assertEqual(teamkeys.secure_sa_files(), 0)

    def test_telegram_token_encrypted(self):
        from scout import telegram as tgm

        class St:
            def __init__(self):
                import threading as _t
                self.lock, self.data, self.saved = _t.RLock(), {"settings": {}}, 0

            def save(self):
                self.saved += 1

        st = St()
        tok = "123456789:" + "B" * 35
        st.data["settings"]["tg_token"] = tok                            # bản cũ lưu dạng chữ
        t = tgm.Telegram(st, lambda: None)
        self.assertEqual(t.token(), tok)
        self.assertNotIn(tok, json.dumps(st.data))                       # tự mã hoá lại
        self.assertEqual(t.token(), tok)
        t.api = lambda method, token="", **k: {"username": "shop_bot"}
        t.start = lambda: None
        t.set_token("987654321:" + "C" * 35)
        self.assertNotIn("C" * 35, json.dumps(st.data))
        self.assertEqual(t.token(), "987654321:" + "C" * 35)


class GoogleProtectTest(unittest.TestCase):
    def test_protect_requests(self):
        from scout.sheets.backends import GoogleSheetsBackend

        class WS:
            id, title = 7, "_TAI_KHOAN"

        class SS:
            id = "x"
            reqs = []
            meta = {"sheets": [{"properties": {"sheetId": 7, "hidden": False},
                                "protectedRanges": [{"protectedRangeId": 3, "description": GoogleSheetsBackend.PROTECT_DESC,
                                                     "range": {"sheetId": 7}, "editors": {"users": ["cu@x"]}}]}]}

            def worksheet(self, name):
                return WS()

            def fetch_sheet_metadata(self, params=None):
                return self.meta

            def batch_update(self, body):
                self.reqs.extend(body["requests"])

        class Client:
            def open_by_key(self, k):
                return SS()

        b = GoogleSheetsBackend(sheet_id="x", client=Client())
        self.assertEqual(b.tab_editors("_TAI_KHOAN"), ["cu@x"])
        b.protect_tab("_TAI_KHOAN", ["chinh@x"])
        kinds = [list(r)[0] for r in SS.reqs]
        self.assertEqual(kinds, ["deleteProtectedRange", "addProtectedRange", "updateSheetProperties"])
        pr = SS.reqs[1]["addProtectedRange"]["protectedRange"]
        self.assertEqual(pr["editors"]["users"], ["chinh@x"])
        self.assertFalse(pr["warningOnly"])


class OwnerOnlyTest(EnvCase):
    def setUp(self):
        super().setUp()
        from scout import web
        self.mem = MemoryBackend()
        self._old_auth = _auth._auth
        _auth._auth = _auth.Auth(backend_factory=lambda: self.mem, data_dir=self.tmp)
        self.srv, self.url = web.make_server(port=18765)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        _auth._auth = self._old_auth
        super().tearDown()

    def post(self, path, body=None):
        req = urllib.request.Request(self.url + path, data=json.dumps(body or {}).encode(), method="POST",
                                     headers={"X-Scout": "1", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_staff_with_settings_perm_cannot_export(self):
        a = _auth.auth()
        a.setup_owner("chu@shop.vn", "Chủ", "matkhau1")
        a.save_user("nv@shop.vn", "Lan", ["set"], True, "123456")
        code, j = self.post("/api/export-config")
        self.assertEqual(code, 200, j)                           # chủ xuất được
        self.assertIn("config", j)
        a.login("nv@shop.vn", "123456")
        for path in ("/api/export-config", "/api/team/check", "/api/team/staff-key", "/api/team/keys", "/api/team/rotate"):
            code, j = self.post(path)
            self.assertEqual(code, 403, (path, j))


    def test_host_header_checked(self):
        import http.client
        port = self.srv.server_address[1]

        def get(host):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.putrequest("GET", "/api/ping", skip_host=True)
            if host is not None:
                c.putheader("Host", host)
            c.endheaders()
            r = c.getresponse()
            r.read()
            c.close()
            return r.status

        self.assertEqual(get(f"127.0.0.1:{port}"), 200)
        self.assertEqual(get(f"localhost:{port}"), 200)
        for bad in ("evil.example:%d" % port, "evil.example", f"127.0.0.1:{port + 1}", "", None):
            self.assertEqual(get(bad), 403, bad)
        req = urllib.request.Request(self.url + "/api/export-config", data=b"{}", method="POST",
                                     headers={"X-Scout": "1", "Host": f"attacker.test:{port}"})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(cm.exception.code, 403)


if __name__ == "__main__":
    unittest.main()
