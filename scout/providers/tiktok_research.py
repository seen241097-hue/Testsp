"""TikTok Research API (API chính thức của TikTok).

Yêu cầu: tài khoản được TikTok duyệt quyền Research API (https://developers.tiktok.com/products/research-api/).
Lưu ý: TikTok chỉ cấp quyền này cho nhà nghiên cứu phi lợi nhuận ở một số khu vực (Mỹ, châu Âu,
Canada, Brazil) – doanh nghiệp thương mại thường không đủ điều kiện; khi đó dùng videos.csv.
Biến môi trường: TIKTOK_CLIENT_KEY, TIKTOK_CLIENT_SECRET.
Giới hạn quan trọng: mỗi truy vấn tối đa 30 ngày; API trả số liệu video và bình luận
nhưng KHÔNG nhận diện sản phẩm – cần gán sản phẩm qua video_products.csv.
"""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from datetime import timedelta

from ..models import Comment, Video, video_id
from ..util import now_vn, parse_dt

BASE = "https://open.tiktokapis.com/v2"
FIELDS = "id,video_description,create_time,region_code,share_count,view_count,like_count,comment_count,username"


class NotConfigured(Exception):
    pass


class TikTokResearchProvider:
    name = "TikTok VN (Research API)"

    def __init__(self, timeout: int = 30):
        self.key = os.environ.get("TIKTOK_CLIENT_KEY")
        self.secret = os.environ.get("TIKTOK_CLIENT_SECRET")
        self.timeout = timeout
        self._token = None

    @property
    def configured(self) -> bool:
        return bool(self.key and self.secret)

    def _post(self, url: str, data: bytes, headers: dict) -> dict:
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            body = json.loads(r.read().decode("utf-8"))
        err = body.get("error") or {}
        if err.get("code") not in (None, "ok"):
            raise RuntimeError(f"TikTok API lỗi {err.get('code')}: {err.get('message')}")
        return body

    def token(self) -> str:
        if not self.configured:
            raise NotConfigured("Chưa đặt TIKTOK_CLIENT_KEY / TIKTOK_CLIENT_SECRET – dùng videos.csv thay thế")
        if not self._token:
            data = urllib.parse.urlencode({"client_key": self.key, "client_secret": self.secret,
                                           "grant_type": "client_credentials"}).encode()
            body = self._post(f"{BASE}/oauth/token/", data, {"Content-Type": "application/x-www-form-urlencoded"})
            self._token = body["access_token"]
        return self._token

    def _auth(self) -> dict:
        return {"Authorization": f"Bearer {self.token()}", "Content-Type": "application/json"}

    def search(self, keyword: str, days_back: int, category: str = "", max_count: int = 100) -> list[Video]:
        end = now_vn()
        start = end - timedelta(days=min(days_back, 30))
        payload = {
            "query": {"and": [
                {"operation": "IN", "field_name": "region_code", "field_values": ["VN"]},
                {"operation": "IN", "field_name": "keyword", "field_values": [keyword]},
            ]},
            "start_date": start.strftime("%Y%m%d"), "end_date": end.strftime("%Y%m%d"), "max_count": max_count,
        }
        body = self._post(f"{BASE}/research/video/query/?fields={FIELDS}", json.dumps(payload).encode(), self._auth())
        out = []
        for it in body.get("data", {}).get("videos", []):
            user = it.get("username", "")
            url = f"https://www.tiktok.com/@{user}/video/{it['id']}"
            out.append(Video(
                id=video_id("tiktok_vn", url), platform="tiktok_vn", url=url, channel=user,
                posted_at=parse_dt(it.get("create_time")), fetched_at=now_vn(),
                views=it.get("view_count"), likes=it.get("like_count"), comments=it.get("comment_count"),
                shares=it.get("share_count"), description=it.get("video_description", ""),
                category=category, keyword=keyword, data_label="TikTok Research API",
            ))
        return out

    def comments(self, video: Video, max_count: int = 100) -> list[Comment]:
        native = video.id.rsplit("-", 1)[-1]
        payload = {"video_id": int(native), "max_count": max_count}
        body = self._post(f"{BASE}/research/video/comment/list/?fields=id,text", json.dumps(payload).encode(), self._auth())
        return [Comment(video_id=video.id, text=c.get("text", "")) for c in body.get("data", {}).get("comments", [])]
