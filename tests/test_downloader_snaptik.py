"""snaptik.vn: trang có sẵn liên kết bài viết "Cách tải video TikTok không logo" – app không được nhầm là nút tải."""
import tempfile
from pathlib import Path

import pytest

from scout import downloader as dl

HTML = """<html><body><a href="#cach-tai-video-tiktok-khong-logo">Cách tải video TikTok không logo</a>
<input id="url"><button id="submit" onclick="setTimeout(()=>{document.getElementById('r').innerHTML=
'<div class=down><div class=left><p>Túi xinh #hot</p></div><a href=\\'#\\' onclick=&quot;downloadFile(this,\\'https://v16m.tiktokcdn-us.com/abc/?a=1\\',\\'x\\')&quot;>Tải MP4 (Không Logo)</a></div>'},800)">Tải</button>
<div id="r"></div></body></html>"""


def test_snaptik_ignores_article_link():
    pw = pytest.importorskip("playwright.sync_api")
    f = Path(tempfile.mkdtemp()) / "s.html"
    f.write_text(HTML, encoding="utf-8")
    old = dl.SITES["tiktok"]["page"]
    dl.SITES["tiktok"]["page"] = f.as_uri()
    try:
        with pw.sync_playwright() as p:
            try:
                b = p.chromium.launch()
            except Exception:  # noqa: BLE001
                pytest.skip("không có Chromium")
            page = b.new_page()
            video, title, _ = dl._snaptik(page, "https://www.tiktok.com/@a/video/123", 10000)
            b.close()
    finally:
        dl.SITES["tiktok"]["page"] = old
    assert video == "https://v16m.tiktokcdn-us.com/abc/?a=1"
    assert "Túi xinh" in title
