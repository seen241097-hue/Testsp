"""Facebook Graph API (chính thức) – chỉ những gì ProductScout cần:

- đổi token ngắn hạn → token dài hạn (60 ngày) bằng App ID/App Secret của app Meta của bạn;
- lấy thông tin tài khoản (/me) và danh sách Page tài khoản đó quản lý (/me/accounts) kèm Page token;
- tải video lên bằng Resumable Upload API rồi đăng lên Page (/PAGE_ID/videos).

Quyền cần cấp khi lấy token: pages_show_list, pages_read_engagement, pages_manage_posts.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .store import video_mime

VERSION = os.environ.get("SCOUT_GRAPH_VERSION", "v25.0")
BASE = f"https://graph.facebook.com/{VERSION}"
REQUIRED_PERMS = ["pages_show_list", "pages_read_engagement", "pages_manage_posts"]


class GraphError(RuntimeError):
    def __init__(self, msg, code=None, subcode=None):
        super().__init__(msg)
        self.code, self.subcode = code, subcode

    @property
    def token_expired(self) -> bool:
        return self.code == 190


def _explain(err: dict) -> str:
    code, sub, msg = err.get("code"), err.get("error_subcode"), err.get("message", "")
    hint = {
        190: "Token hết hạn hoặc bị thu hồi – vào tab Facebook, bấm 'Cập nhật token'",
        200: "Thiếu quyền – khi lấy token cần tick pages_show_list, pages_read_engagement, pages_manage_posts",
        10: "App chưa được cấp quyền này cho tài khoản – kiểm tra vai trò (Admin/Developer/Tester) trong app Meta",
        4: "Facebook đang giới hạn số lần gọi – thử lại sau ít phút",
        368: "Facebook tạm chặn đăng bài vì nghi spam – giảm tần suất đăng",
        6000: "Video tải lên bị lỗi – kiểm tra file .mp4",
    }.get(code, "")
    return f"Facebook lỗi {code}{'/' + str(sub) if sub else ''}: {msg}" + (f" → {hint}" if hint else "")


def request(method: str, url: str, params: dict | None = None, data=None, headers: dict | None = None,
            timeout: int = 120, opener=None) -> dict:
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    body = data
    if isinstance(data, dict):
        body = urllib.parse.urlencode(data).encode("utf-8")
        headers = {"Content-Type": "application/x-www-form-urlencoded", **(headers or {})}
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read().decode("utf-8")).get("error", {})
        except (json.JSONDecodeError, AttributeError):
            err = {"message": str(e), "code": e.code}
        raise GraphError(_explain(err), err.get("code"), err.get("error_subcode")) from e


class Graph:
    def __init__(self, transport=request):
        self.t = transport

    # ---- token & tài khoản
    def exchange_long_lived(self, app_id: str, app_secret: str, short_token: str) -> dict:
        return self.t("GET", f"{BASE}/oauth/access_token", params={
            "grant_type": "fb_exchange_token", "client_id": app_id, "client_secret": app_secret,
            "fb_exchange_token": short_token})

    def debug_token(self, app_id: str, app_secret: str, token: str) -> dict:
        d = self.t("GET", f"{BASE}/debug_token", params={"input_token": token,
                                                          "access_token": f"{app_id}|{app_secret}"})
        return d.get("data", {})

    def me(self, token: str) -> dict:
        return self.t("GET", f"{BASE}/me", params={"fields": "id,name,picture{url}", "access_token": token})

    def permissions(self, token: str) -> set:
        d = self.t("GET", f"{BASE}/me/permissions", params={"access_token": token})
        return {p["permission"] for p in d.get("data", []) if p.get("status") == "granted"}

    def pages(self, user_token: str) -> list[dict]:
        out, params = [], {"fields": "id,name,access_token,tasks,username,link,picture{url},category",
                           "limit": 100, "access_token": user_token}
        url = f"{BASE}/me/accounts"
        while url:
            d = self.t("GET", url, params=params)
            out += d.get("data", [])
            url, params = (d.get("paging") or {}).get("next"), None
        return out

    # ---- đăng video
    def upload_video(self, app_id: str, user_token: str, path: str | Path) -> str:
        """Resumable Upload API → trả về file handle."""
        p = Path(path)
        size = p.stat().st_size
        sess = self.t("POST", f"{BASE}/{app_id}/uploads", params={
            "file_name": p.name, "file_length": size, "file_type": video_mime(p), "access_token": user_token})
        sid = sess["id"]
        with open(p, "rb") as f:
            res = self.t("POST", f"{BASE}/{sid}", data=f, timeout=1800, headers={
                "Authorization": f"OAuth {user_token}", "file_offset": "0", "Content-Length": str(size)})
        if "h" not in res:
            raise GraphError(f"Tải video lên Facebook không trả về mã file: {res}")
        return res["h"]

    def publish_video(self, page_id: str, page_token: str, handle: str, title: str, description: str) -> str:
        data = {"access_token": page_token, "title": title[:250], "description": description,
                "fbuploader_video_file_chunk": handle}
        try:
            res = self.t("POST", f"{BASE}/{page_id}/videos", data=data, timeout=600)
        except GraphError as e:
            if e.code not in (None, 100):     # lỗi khác ngoài "sai endpoint" thì báo luôn
                raise
            res = self.t("POST", f"https://graph-video.facebook.com/{VERSION}/{page_id}/videos", data=data, timeout=600)
        if "id" not in res:
            raise GraphError(f"Facebook không trả về ID video: {res}")
        return res["id"]

    def publish_reel(self, page_id: str, page_token: str, path: str | Path, description: str) -> str:
        """Đăng Reels qua API (3 bước: start → tải file lên rupload → finish). Giới hạn ~30 Reels/Page/24h."""
        p = Path(path)
        start = self.t("POST", f"{BASE}/{page_id}/video_reels", data={"upload_phase": "start", "access_token": page_token})
        vid = start.get("video_id")
        if not vid:
            raise GraphError(f"Facebook không cấp mã tải Reels: {start}")
        with open(p, "rb") as f:
            up = self.t("POST", start.get("upload_url") or f"https://rupload.facebook.com/video-upload/{VERSION}/{vid}",
                        data=f, timeout=1800, headers={"Authorization": f"OAuth {page_token}", "offset": "0",
                                                       "file_size": str(p.stat().st_size)})
        if up and up.get("success") is False:
            raise GraphError(f"Tải Reels lên Facebook thất bại: {up}")
        fin = self.t("POST", f"{BASE}/{page_id}/video_reels", data={
            "upload_phase": "finish", "video_id": vid, "video_state": "PUBLISHED", "description": description,
            "access_token": page_token}, timeout=600)
        if fin.get("success") is False:
            raise GraphError(f"Facebook không nhận Reels: {fin}")
        return vid

    def publish_story(self, page_id: str, page_token: str, path: str | Path) -> str:
        """Đăng video lên Story của Page (/video_stories: start → rupload → finish). 3–90 giây, dọc 9:16."""
        p = Path(path)
        start = self.t("POST", f"{BASE}/{page_id}/video_stories", data={"upload_phase": "start", "access_token": page_token})
        vid = start.get("video_id")
        if not vid:
            raise GraphError(f"Facebook không cấp mã tải Story: {start}")
        with open(p, "rb") as f:
            up = self.t("POST", start.get("upload_url") or f"https://rupload.facebook.com/video-upload/{VERSION}/{vid}",
                        data=f, timeout=1800, headers={"Authorization": f"OAuth {page_token}", "offset": "0",
                                                       "file_size": str(p.stat().st_size)})
        if up and up.get("success") is False:
            raise GraphError(f"Tải video Story lên Facebook thất bại: {up}")
        fin = self.t("POST", f"{BASE}/{page_id}/video_stories", data={
            "upload_phase": "finish", "video_id": vid, "access_token": page_token}, timeout=600)
        if fin.get("success") is False:
            raise GraphError(f"Facebook không nhận Story: {fin}")
        return str(fin.get("post_id") or vid)

    def permalink(self, video_id: str, page_token: str) -> str:
        try:
            d = self.t("GET", f"{BASE}/{video_id}", params={"fields": "permalink_url", "access_token": page_token})
            url = d.get("permalink_url", "")
            return url if url.startswith("http") else (f"https://www.facebook.com{url}" if url else "")
        except GraphError:
            return ""


def messenger_link(page: dict) -> str:
    return f"https://m.me/{page.get('username') or page['id']}"
