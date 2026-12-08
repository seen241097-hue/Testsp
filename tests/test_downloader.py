"""Tải video TikTok/Douyin không logo: lọc link, tự động trên trang tải giả lập (Chrome/Playwright), lưu file + .txt."""
import http.server
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout import downloader as dlm  # noqa: E402
from scout.facebook import browser as fbb  # noqa: E402

MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 60000

SNAP = """<html><body><input id="url" type="text"><button id="submit">TẢI XUỐNG</button><div id="out"></div>
<script>document.getElementById('submit').onclick=()=>{const u=document.getElementById('url').value;
 setTimeout(()=>{ if(u.includes('private')){document.getElementById('out').innerHTML='<div class="error">Video riêng tư</div>';return}
  document.getElementById('out').innerHTML='<div class="down clear"><div class="left"><img alt="Túi kẹp nách #tuixach"><p>Túi kẹp nách xinh 😍 #tuixach #fyp</p></div>'+
  '<div class="right"><ul class="downloads"><li><a href="#" onclick="downloadFile(this,\\''+location.origin+'/cdn/nowm.mp4?a=1&b=2\\',\\'x.mp4\\',\\'Tải MP4 (Không Logo)\\');return false;">Tải MP4 (Không Logo)</a></li>'+
  '<li><a href="#" onclick="downloadFile(this,\\''+location.origin+'/cdn/wm.mp4\\',\\'x_wm.mp4\\',\\'c\\');return false;">Tải MP4 (Có Logo)</a></li></ul></div></div>'},700)}</script></body></html>"""

FDOWN = """<html><body><input id="dy-url"><button id="btn-dy-download">Tải xuống</button><section id="dy-result" style="display:none"></section>
<script>document.getElementById('btn-dy-download').onclick=()=>setTimeout(()=>{const r=document.getElementById('dy-result');r.style.display='block';
 r.innerHTML='<h3 class="tk-result__title">夏日燃脂舞 #宝藏歌曲</h3><div class="tk-formats"><a href="/media/douyin-stream/abc" download class="tk-format-row"><span>MP4 (không logo)</span></a></div>'},600)</script></body></html>"""


class H(http.server.BaseHTTPRequestHandler):
    hits = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        H.hits.append((self.path, self.headers.get("Referer")))
        if self.path.startswith("/snap"):
            body, ct = SNAP.encode(), "text/html; charset=utf-8"
        elif self.path.startswith("/fdown"):
            body, ct = FDOWN.encode(), "text/html; charset=utf-8"
        elif self.path.startswith("/cdn/nowm.mp4") or self.path.startswith("/media/douyin-stream/abc"):
            body, ct = MP4, "video/mp4"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class TestLinks(unittest.TestCase):
    def test_extract_and_keys(self):
        text = ("5.38 复制打开抖音，看看【小美的作品】夏日 https://v.douyin.com/iRNBho6u/ aBc:/ 03/12\n"
                "https://www.douyin.com/video/7120040375749741860, https://www.tiktok.com/@a/video/7106594312292453675")
        self.assertEqual(dlm.extract_links("douyin", text), ["https://v.douyin.com/iRNBho6u/", "https://www.douyin.com/video/7120040375749741860"])
        self.assertEqual(dlm.extract_links("tiktok", text), ["https://www.tiktok.com/@a/video/7106594312292453675"])
        self.assertEqual(dlm.video_key("tiktok", "https://www.tiktok.com/@a/video/7106594312292453675?x=1"), "tiktok:7106594312292453675")
        self.assertTrue(dlm.video_key("douyin", "https://v.douyin.com/iRNBho6u/").startswith("douyin:"))
        self.assertEqual(dlm.safe_title('Túi "xinh" / đẹp #tag @me'), "Túi xinh đẹp")


def _can_launch():
    if fbb.available():
        return False
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch().close()
        return True
    except Exception:  # noqa: BLE001
        return False


@unittest.skipUnless(_can_launch(), "Không có Chromium cho Playwright trên máy kiểm thử")
class TestDownload(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{cls.srv.server_port}"
        cls.saved = {k: dict(v) for k, v in dlm.SITES.items()}
        dlm.SITES["tiktok"]["page"], dlm.SITES["douyin"]["page"] = f"{base}/snap", f"{base}/fdown"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        dlm.SITES.update(cls.saved)

    def wait(self, d, n):
        for _ in range(240):
            jobs = d.public()["jobs"]
            if len([j for j in jobs if j["status"] not in (dlm.ST_WAIT, dlm.ST_RUN)]) >= n:
                return jobs
            time.sleep(0.25)
        self.fail("tải quá lâu")

    def test_tiktok_douyin_and_dedupe(self):
        tmp = Path(tempfile.mkdtemp())
        os.environ["PRODUCT_SCOUT_DATA"] = str(tmp)
        try:
            d = dlm.Downloader(worker=fbb.BrowserWorker(channel="auto"), history_path=tmp / "dl.json")
            out = tmp / "out"
            d.add("tiktok", "https://www.tiktok.com/@shop/video/7106594312292453675\nhttps://www.tiktok.com/@x/video/1111111111private",
                  str(out))
            jobs = {j["url"]: j for j in self.wait(d, 2)}
            ok = jobs["https://www.tiktok.com/@shop/video/7106594312292453675"]
            self.assertEqual(ok["status"], dlm.ST_DONE, ok["error"])
            f = Path(ok["file"])
            self.assertEqual(f.name, "Túi kẹp nách xinh 😍 7106594312292453675.mp4")
            self.assertEqual(f.read_bytes(), MP4)
            self.assertEqual(f.with_suffix(".txt").read_text(encoding="utf-8"), "Túi kẹp nách xinh 😍 #tuixach #fyp")
            self.assertIn(("/cdn/nowm.mp4?a=1&b=2", "https://www.tiktok.com/"), H.hits)       # bản không logo
            bad = jobs["https://www.tiktok.com/@x/video/1111111111private"]
            self.assertEqual(bad["status"], dlm.ST_ERR)
            self.assertIn("Video riêng tư", bad["error"])
            d.add("tiktok", "https://www.tiktok.com/@shop/video/7106594312292453675", str(out))   # đã tải → bỏ qua
            self.assertEqual(d.public()["jobs"][0]["status"], dlm.ST_SKIP)
            d.add("douyin", "复制打开抖音 https://www.douyin.com/video/7120040375749741860 看看", str(out))
            dj = self.wait(d, 4)[0]
            self.assertEqual(dj["status"], dlm.ST_DONE, dj["error"])
            self.assertTrue(dj["file"].endswith("夏日燃脂舞 7120040375749741860.mp4"))
            self.assertEqual(Path(dj["file"]).with_suffix(".txt").read_text(encoding="utf-8"), "夏日燃脂舞 #宝藏歌曲")
        finally:
            os.environ.pop("PRODUCT_SCOUT_DATA", None)


if __name__ == "__main__":
    unittest.main()
