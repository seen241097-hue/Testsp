"""Thông báo qua Telegram: bài đăng lỗi / Story lỗi → gửi tin kèm nút "🔁 Đăng lại" bấm ngay trên Telegram.

Cách liên kết (làm trong app, không cần gửi mã cho ai):
  1. Tạo bot bằng @BotFather trên Telegram → dán mã bot (token) vào app → Lưu.
  2. App tạo mã liên kết 6 số + nút "Mở Telegram để liên kết" (t.me/<bot>?start=<mã>) → bấm Start trong Telegram.
  3. App nhận /start <mã> → ghi nhớ đúng tài khoản Telegram đó. Chỉ tài khoản đã liên kết mới bấm được nút Đăng lại.

Dùng getUpdates hỏi ngắn (không cần máy chủ / tên miền). Dữ liệu lưu trong settings của kho Facebook trên máy
(tg_token – mã hoá DPAPI, tg_chat, tg_name, tg_code, tg_offset, tg_on). Mã bot đi theo file "Xuất cấu hình" để nhân viên dùng chung bot:
mỗi máy liên kết Telegram riêng bằng mã 6 số của máy đó.

Kết nối một chạm (tg_mode = "relay"): mã bot nằm ở trạm Cloudflare (site/tram), máy chỉ có khoá ngẫu nhiên riêng (tg_rkey).
Bấm Kết nối → mở bot → Start. Trạm chuyển nút bấm về đúng máy; máy chỉ gửi được tới đúng người đã bấm Start.
"""
from __future__ import annotations

import json
import os
import queue
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import license, updates

API = os.environ.get("SCOUT_TG_API", "https://api.telegram.org")
TOKEN_RE = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{30,}$")


class TgError(RuntimeError):
    pass


def _protect(token: str) -> str:
    from .secretstore import protect
    return protect(token)


def _esc(s) -> str:
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class Telegram:
    def __init__(self, store, poster_fn):
        """store: kho Facebook (settings + hàng chờ); poster_fn(): trả về Poster để đăng lại."""
        self.st = store
        self.poster_fn = poster_fn
        self.q: "queue.Queue[tuple[str, dict]]" = queue.Queue()
        self._started = False
        self._poll_gen = 0
        self._polling = None
        self.last_error = ""
        self.bot_name = ""

    # ------------------------------------------------------------ cài đặt
    @property
    def S(self) -> dict:
        return self.st.data["settings"]

    def token(self) -> str:
        """Mã bot lưu mã hoá DPAPI (secretstore). Mã bản cũ còn dạng chữ → tự mã hoá lại."""
        if self.relay():
            return ""
        from .secretstore import PREFIX_DPAPI, PREFIX_PLAIN, protect, unprotect
        raw = (self.S.get("tg_token") or "").strip()
        if not raw:
            return ""
        if not raw.startswith((PREFIX_DPAPI, PREFIX_PLAIN)):
            try:
                self._save(tg_token=protect(raw))
            except Exception:  # noqa: BLE001
                pass
            return raw
        try:
            return unprotect(raw).strip()
        except Exception:  # noqa: BLE001 – dữ liệu copy từ máy khác: không giải mã được
            return ""

    # ------------------------------------------------------------ kết nối một chạm qua trạm
    def relay(self) -> bool:
        return self.S.get("tg_mode") == "relay"

    def _relay_key(self) -> str:
        from .secretstore import unprotect
        try:
            return unprotect(self.S.get("tg_rkey") or "").strip()
        except Exception:  # noqa: BLE001 – dữ liệu copy từ máy khác
            return ""

    def _relay(self, path: str, body: dict, key: str = "", timeout: int = 25) -> dict:
        url, key = updates.tg_relay() or self.S.get("tg_rurl") or "", key or self._relay_key()
        if not url or not key:
            raise TgError("Chưa kết nối Telegram – bấm Kết nối Telegram")
        req = urllib.request.Request(f"{url}/v1/{path}", data=json.dumps(body, ensure_ascii=False).encode(), method="POST",
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "MKT-TALLC"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read().decode() or "{}").get("error")
            except Exception:  # noqa: BLE001
                msg = ""
            raise TgError(msg or f"Trạm Telegram đang bận (lỗi {e.code}) – thử lại sau") from None
        except (OSError, ValueError) as e:
            raise TgError(f"Không kết nối được trạm Telegram: {e}") from None

    def connect(self) -> dict:
        """Xin trạm link kết nối. Chỉ bỏ bot riêng đang dùng khi trạm đã trả lời."""
        import secrets
        key = self._relay_key() if self.relay() else ""
        key = key or secrets.token_urlsafe(32)
        r = self._relay("link", {}, key=key)
        self._save(tg_mode="relay", tg_rkey=_protect(key), tg_rurl=updates.tg_relay() or self.S.get("tg_rurl") or "", tg_token="",
                   tg_bot=str(r.get("bot") or ""), tg_chat=str(r.get("chat") or ""), tg_name=str(r.get("name") or ""),
                   tg_code=str(r.get("code") or ""))
        self.last_error = ""
        self._poll_gen += 1
        self.start()
        return self.state()

    def _poll_relay(self, gen: int):
        ack = 0
        while gen == self._poll_gen and self.relay():
            if not license.active():
                time.sleep(30)
                continue
            if not self.S.get("tg_chat") and not self.S.get("tg_code"):
                return                                 # đã huỷ kết nối → chờ người dùng bấm lại
            try:
                was = bool(self.S.get("tg_chat"))
                t0 = time.time()
                r = self._relay("poll", {"ack": ack, "wait": int(os.environ.get("SCOUT_TG_WAIT", "50")), "linked": was}, timeout=75)
                if gen != self._poll_gen:
                    return
                if r.get("linked") and not was:
                    self._save(tg_chat=str(r.get("chat") or ""), tg_name=str(r.get("name") or ""), tg_code="")
                elif was and not r.get("linked"):      # người dùng gõ /huy hoặc chặn bot
                    self.last_error = "Đã ngừng kết nối từ phía Telegram – bấm Kết nối lại nếu muốn nhận thông báo"
                    self._save(tg_chat="", tg_name="", tg_code="")
                    return
                elif r.get("gone"):                    # mã kết nối hết hạn mà chưa bấm Start
                    self._save(tg_code="")
                    return
                if self.last_error.startswith(("Không kết nối được trạm", "Trạm Telegram")):
                    self.last_error = ""
                for x in r.get("updates") or []:
                    if x["id"] <= ack:
                        continue
                    ack = x["id"]
                    try:
                        self.handle(x["u"])
                    except Exception as e:  # noqa: BLE001
                        self.last_error = str(e)[:200]
                if not r.get("updates") and time.time() - t0 < 1:
                    time.sleep(2)                      # trạm trả lời ngay mà không có tin → đừng hỏi dồn dập
            except TgError as e:
                self.last_error = str(e)[:200]
                time.sleep(60)
            except Exception as e:  # noqa: BLE001
                self.last_error = str(e)[:200]
                time.sleep(60)

    def linked(self) -> bool:
        return bool((self.relay() or self.token()) and self.S.get("tg_chat"))

    def enabled(self) -> bool:
        return self.linked() and self.S.get("tg_on", True)

    def state(self) -> dict:
        tok = self.token()
        if self.relay():
            bot, code, wait = self.S.get("tg_bot", ""), self.S.get("tg_code", ""), not self.linked()
            return {"has_token": False, "relay": True, "relay_ready": True, "bot": bot, "linked": self.linked(), "name": self.S.get("tg_name", ""),
                    "code": code if wait else "", "link": f"https://t.me/{bot}?start={code}" if wait and code else "",
                    "applink": f"tg://resolve?domain={bot}&start={code}" if wait and code else "",
                    "on": self.S.get("tg_on", True), "story": self.S.get("tg_story", True), "ok_retry": self.S.get("tg_ok", True),
                    "ads": self.S.get("tg_ads", True), "error": self.last_error}
        return {"relay": False, "relay_ready": bool(updates.tg_relay()), "has_token": bool(tok), "token_hint": (tok.split(":")[0] + ":…" + tok[-4:]) if tok else "",
                "bot": self.S.get("tg_bot", ""), "linked": self.linked(), "name": self.S.get("tg_name", ""),
                "code": self.S.get("tg_code", "") if tok and not self.linked() else "",
                "link": (f"https://t.me/{self.S.get('tg_bot')}?start={self.S.get('tg_code')}"
                         if tok and self.S.get("tg_bot") and not self.linked() else ""),
                "on": self.S.get("tg_on", True), "story": self.S.get("tg_story", True),
                "ok_retry": self.S.get("tg_ok", True), "ads": self.S.get("tg_ads", True), "error": self.last_error,
                "avatar": (self.S.get("tg_avatar") or "").split(":")[0], "avatar_error": getattr(self, "avatar_error", "")}

    def _save(self, **kw):
        with self.st.lock:
            self.S.update(kw)
            self.st.save()

    def set_token(self, token: str) -> dict:
        token = (token or "").strip()
        if not TOKEN_RE.match(token):
            raise TgError("Mã bot không đúng dạng (ví dụ 123456789:AAH…). Lấy ở @BotFather → /newbot hoặc /token")
        me = self.api("getMe", token=token)
        code = f"{random.randint(0, 999999):06d}"
        self._leave_relay()
        self._save(tg_token=_protect(token), tg_bot=me.get("username", ""), tg_chat="", tg_name="", tg_code=code, tg_offset=0)
        self.last_error = ""
        self._poll_gen += 1                       # khởi động lại vòng nhận tin với mã bot mới
        self._avatar_tried = False
        self.start()
        return self.state()

    def rotate_token(self, token: str) -> dict:
        """Đổi mã bot (sau khi /revoke ở @BotFather). Cùng bot → giữ liên kết Telegram đang có."""
        token = (token or "").strip()
        if not TOKEN_RE.match(token):
            raise TgError("Mã bot không đúng dạng (ví dụ 123456789:AAH…). Lấy ở @BotFather → /revoke")
        me = self.api("getMe", token=token)
        if not self.S.get("tg_bot") or me.get("username", "") != self.S.get("tg_bot"):
            return self.set_token(token)
        self._save(tg_token=_protect(token), tg_offset=0)
        self.last_error = ""
        self._poll_gen += 1
        self.start()
        return self.state()

    def _leave_relay(self):
        if self.relay():
            try:
                self._relay("unlink", {})
            except TgError:
                pass                                   # trạm không trả lời: máy vẫn ngừng dùng khoá này
            self._save(tg_mode="", tg_rkey="", tg_bot="", tg_chat="", tg_name="", tg_code="")
            self._poll_gen += 1

    def unlink(self) -> dict:
        if self.relay():
            self._leave_relay()
            return self.state()
        self._save(tg_chat="", tg_name="", tg_code=f"{random.randint(0, 999999):06d}")
        return self.state()

    def remove(self) -> dict:
        self._leave_relay()
        self._save(tg_token="", tg_bot="", tg_chat="", tg_name="", tg_code="", tg_offset=0)
        self._poll_gen += 1
        return self.state()

    # ------------------------------------------------------------ gọi API
    def api(self, method: str, token: str = "", http_timeout: int = 20, **params) -> dict:
        if not token and self.relay():
            return self._relay("api", {"method": method, "params": params}).get("result") or {}
        token = token or self.token()
        if not token:
            raise TgError("Chưa có mã bot Telegram")
        data = urllib.parse.urlencode({k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
                                       for k, v in params.items()}).encode()
        req = urllib.request.Request(f"{API}/bot{token}/{method}", data=data)
        try:
            with urllib.request.urlopen(req, timeout=http_timeout) as r:
                out = json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            try:
                out = json.loads(e.read().decode() or "{}")
            except Exception:  # noqa: BLE001
                out = {}
            if e.code == 401:
                raise TgError("Mã bot Telegram sai hoặc đã bị thu hồi – lấy mã mới ở @BotFather") from None
            if e.code == 409:
                raise TgError("Bot đang được máy khác hỏi tin cùng lúc – thử lại ngay") from None
            raise TgError(out.get("description") or f"Telegram lỗi {e.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise TgError(f"Không kết nối được Telegram: {e}") from None
        if not out.get("ok"):
            raise TgError(out.get("description") or "Telegram từ chối")
        return out.get("result") or {}

    # ------------------------------------------------------------ gửi
    def send(self, text: str, buttons: list | None = None, chat: str = "") -> dict:
        kw = {"chat_id": chat or self.S.get("tg_chat"), "text": text[:4000], "parse_mode": "HTML",
              "disable_web_page_preview": "true"}
        if buttons:
            kw["reply_markup"] = {"inline_keyboard": buttons}
        return self.api("sendMessage", **kw)

    def notify(self, kind: str, item: dict):
        """Gọi từ kho Facebook khi bài chuyển sang Lỗi / Story lỗi hẳn – chỉ xếp hàng, không chặn."""
        if kind in ("text", "raw"):
            if self.linked() and (kind == "raw" or self.enabled()):
                self.q.put((kind, dict(item)))
            return
        if self.enabled() and (kind != "story" or self.S.get("tg_story", True)):
            self.q.put((kind, dict(item)))

    def _page(self, item) -> str:
        return (self.st.data["pages"].get(item.get("page_id")) or {}).get("name", item.get("page_id", ""))

    def _msg(self, kind: str, it: dict) -> tuple[str, list]:
        page, f = _esc(self._page(it)), _esc(it.get("file"))
        when = it.get("scheduled_at") or ""
        if kind == "text":
            return it.get("text", ""), []
        if kind == "raw":
            return it.get("text", ""), it.get("buttons") or []
        if kind == "story":
            err = _esc((it.get("story") or {}).get("err") or "")
            return (f"⚠️ <b>Story lỗi</b>\n📄 Page: <b>{page}</b>\n🎬 {f}\n❗ {err[:600]}",
                    [[{"text": "🔁 Đăng lại Story", "callback_data": f"s:{it['id']}"}]])
        if kind == "ok":
            url = it.get("url") or ""
            return (f"✅ <b>Đã đăng lại thành công</b>\n📄 Page: <b>{page}</b>\n🎬 {f}" + (f"\n🔗 {_esc(url)}" if url else ""), [])
        err = _esc(it.get("error") or "")
        warn = "\n\n⚠️ Có thể bài đã lên/đã hẹn – kiểm tra Business Suite trước khi bấm Đăng lại để tránh trùng." \
            if "Không rõ" in (it.get("error") or "") else ""
        return (f"❌ <b>Bài đăng lỗi</b>\n📄 Page: <b>{page}</b>\n🎬 {f}"
                + (f"\n⏰ Giờ hẹn: {_esc(when[11:16])} {_esc(when[8:10])}/{_esc(when[5:7])}" if when else "")
                + f"\n❗ {err[:700]}{warn}",
                [[{"text": "🔁 Đăng lại ngay", "callback_data": f"r:{it['id']}"},
                  {"text": "🙈 Bỏ qua", "callback_data": f"x:{it['id']}"}]])

    def _sender(self):
        while True:
            kind, it = self.q.get()
            try:
                text, btns = self._msg(kind, it)
                self.send(text, btns)
                self.last_error = ""
            except Exception as e:  # noqa: BLE001
                self.last_error = str(e)[:200]
            time.sleep(0.4)                            # Telegram: ~1 tin/giây/cuộc trò chuyện

    # ------------------------------------------------------------ nhận tin / bấm nút
    # Nhiều máy (chủ + nhân viên) có thể dùng CHUNG 1 bot: mỗi máy hỏi tin ngắn (không giữ kết nối dài → không tranh
    # nhau), tự xét tin nào của mình (mã liên kết của máy, chat đã liên kết, bài có trong máy), chỉ xác nhận "đã đọc"
    # với Telegram các tin cũ hơn CONFIRM_S để máy khác kịp thấy.
    CONFIRM_S = 600
    POLL_EVERY = 3

    def _poll(self, gen: int):
        seen: dict[int, float] = {}
        done = set(int(x) for x in (self.S.get("tg_seen") or []))
        while gen == self._poll_gen and self.token():
            if not license.active():
                time.sleep(30)
                continue
            try:
                ups = self._get_updates()
                now = time.time()
                new_done = False
                for u in ups or []:
                    uid = int(u["update_id"])
                    seen.setdefault(uid, now)
                    if uid in done:
                        continue
                    done.add(uid)
                    new_done = True
                    try:
                        self.handle(u)
                    except Exception as e:  # noqa: BLE001
                        self.last_error = str(e)[:200]
                old = [k for k, t in seen.items() if now - t > self.CONFIRM_S]
                if old:
                    off = max(old) + 1
                    if off > int(self.S.get("tg_offset") or 0):
                        self._save(tg_offset=off)
                    for k in old:
                        seen.pop(k, None)
                if new_done:
                    self._save(tg_seen=sorted(done)[-400:])
                    done = set(sorted(done)[-400:])
                self.last_error = "" if self.last_error.startswith(("Không kết nối", "Bot đang")) else self.last_error
                time.sleep(self.POLL_EVERY)
            except TgError as e:
                self.last_error = str(e)[:200]
                time.sleep(30 if "sai" in str(e) else (2 if "máy khác" in str(e) else 8))
            except Exception as e:  # noqa: BLE001
                self.last_error = str(e)[:200]
                time.sleep(8)

    def _get_updates(self) -> list:
        token = self.token()
        params = {"offset": int(self.S.get("tg_offset") or 0), "timeout": int(os.environ.get("SCOUT_TG_POLL", "0")),
                  "allowed_updates": ["message", "callback_query"], "limit": 100}
        res = self.api("getUpdates", token=token, http_timeout=params["timeout"] + 15, **params)
        return res if isinstance(res, list) else []

    def handle(self, u: dict):
        if "callback_query" in u:
            return self._callback(u["callback_query"])
        m = u.get("message") or {}
        chat = str((m.get("chat") or {}).get("id") or "")
        text = (m.get("text") or "").strip()
        if not chat or not text:
            return
        mine = chat == str(self.S.get("tg_chat") or "")
        cmd = text.split()[0].split("@")[0].lower()
        if cmd == "/start":
            arg = text.split()[1] if len(text.split()) > 1 else ""
            if mine and not arg:
                return self.send("Bạn đã liên kết với MKT-TALLC rồi. Gõ /loi để xem các bài đang lỗi.", chat=chat)
            if not self.S.get("tg_chat") and arg and arg == self.S.get("tg_code"):
                fr = m.get("from") or {}
                name = " ".join(x for x in (fr.get("first_name"), fr.get("last_name")) if x) or fr.get("username") or chat
                self._save(tg_chat=chat, tg_name=name, tg_code="")
                return self.send(f"✅ Đã liên kết MKT-TALLC với <b>{_esc(name)}</b>.\nTừ giờ bài đăng lỗi sẽ được báo về đây, "
                                 f"kèm nút <b>🔁 Đăng lại</b>.\nGõ /loi để xem các bài đang lỗi.", chat=chat)
            return                                 # mã của máy khác dùng chung bot → máy đó trả lời
        if not mine:
            return
        if cmd in ("/loi", "/errors"):
            errs = [q for q in self.st.data["queue"] if q["status"] == "Lỗi"][-15:]
            if not errs:
                return self.send("👍 Không có bài nào đang lỗi.")
            self.send(f"Có <b>{len([q for q in self.st.data['queue'] if q['status'] == 'Lỗi'])}</b> bài đang lỗi"
                      + (" (hiện 15 bài mới nhất)" if len(errs) == 15 else "") + ":",
                      [[{"text": "🔁 Đăng lại TẤT CẢ bài lỗi", "callback_data": "R:all"}]])
            for q in errs:
                text, btns = self._msg("err", q)
                self.send(text, btns)
            return
        if cmd in ("/help", "/trogiup"):
            return self.send("/loi – xem các bài đang lỗi và đăng lại\nBấm 🔁 dưới mỗi thông báo để đăng lại bài đó.")

    def _answer(self, cq, text):
        try:
            self.api("answerCallbackQuery", callback_query_id=cq["id"], text=text[:190])
        except TgError:
            pass

    def _edit(self, cq, extra: str):
        m = cq.get("message") or {}
        try:
            self.api("editMessageText", chat_id=(m.get("chat") or {}).get("id"), message_id=m.get("message_id"),
                     text=(_esc(m.get("text") or "") + "\n\n" + extra)[:4000], parse_mode="HTML")
        except TgError:
            pass

    def _callback(self, cq: dict):
        chat = str(((cq.get("message") or {}).get("chat") or {}).get("id") or (cq.get("from") or {}).get("id") or "")
        if chat != str(self.S.get("tg_chat") or ""):
            return                                 # nút của máy khác dùng chung bot
        act, _, iid = (cq.get("data") or "").partition(":")
        if act == "ap":                               # tắt 1 quảng cáo từ cảnh báo QC
            ad_act, _, ad_id = iid.partition("|")
            try:
                from .ads import service as ads
                ads.set_status(ad_act, ad_id, False)
            except Exception as e:  # noqa: BLE001
                return self._answer(cq, f"Chưa tắt được: {str(e)[:150]}")
            self._answer(cq, "Đã tắt quảng cáo")
            return self._edit(cq, "⏸ <b>Đã tắt quảng cáo này</b> (bật lại trong app → Trình quản lý QC)")
        if act == "R":
            ids = [q["id"] for q in self.st.data["queue"] if q["status"] == "Lỗi"]
            n = sum(1 for i in ids if self.retry(i, quiet=True))
            self._answer(cq, f"Đã đưa {n} bài vào hàng đăng lại")
            return self._edit(cq, f"🔁 Đang đăng lại {n} bài – sẽ báo kết quả từng bài.")
        it = self.st.get_item(iid)
        if not it:
            return                                 # bài của máy khác (cùng tài khoản Telegram) – máy đó xử lý
        if act == "x":
            self._answer(cq, "Đã bỏ qua")
            return self._edit(cq, "🙈 <i>Đã bỏ qua</i>")
        if act == "s":
            st = it.get("story") or {}
            if st.get("st") == "done":
                return self._answer(cq, "Story đã đăng rồi")
            self.st.update_item(iid, story={"st": "wait", "due": st.get("due") or (it.get("posted_at") or "")[:16], "tries": 0, "force": True})
            self._bg(lambda: self.poster_fn().story_pending())
            self._answer(cq, "Đang đăng lại Story…")
            return self._edit(cq, "🔁 <i>Đang đăng lại Story…</i>")
        if act == "r":
            ok = self.retry(iid)
            self._answer(cq, "Đang đăng lại…" if ok else f"Không đăng lại được: bài đang ở trạng thái '{it['status']}'")
            if ok:
                self._edit(cq, "🔁 <i>Đang đăng lại… (sẽ báo kết quả)</i>")

    def retry(self, item_id: str, quiet: bool = False) -> bool:
        """Đưa bài lỗi về 'Đã duyệt' rồi đăng ngay (chờ đợt khác chạy xong nếu đang bận)."""
        it = self.st.get_item(item_id)
        if not it or it["status"] != "Lỗi":
            return False
        self.st.update_item(item_id, status="Đã duyệt", error="", scheduled_at="", fb_sched_fail="", tg_retry=True)
        self.st.set_step(item_id, "lich", "done", "Đăng lại từ Telegram")

        def run():
            p = self.poster_fn()
            with p.busy:
                cur = self.st.get_item(item_id)
                if cur and cur["status"] == "Đã duyệt":
                    p.publish(item_id)
        self._bg(run)
        return True

    AVATAR_VER = "ta-1"

    def set_avatar(self, force: bool = False) -> bool:
        """Đặt ảnh đại diện bot = logo của app (1 lần cho mỗi bot / mỗi bản logo)."""
        import sys
        from pathlib import Path
        tok = self.token()
        mark = f"{self.AVATAR_VER}:{tok.split(':')[0]}" if tok else ""
        if not tok or (not force and self.S.get("tg_avatar") == mark):
            return False
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
        img = base / "assets" / "tg_avatar.jpg"
        if not img.exists():
            return False
        boundary = "----mkt" + str(random.randint(10**9, 10**10))
        parts = [(f'--{boundary}\r\nContent-Disposition: form-data; name="photo"\r\n\r\n'
                  + json.dumps({"type": "static", "photo": "attach://logo"}) + "\r\n").encode(),
                 (f'--{boundary}\r\nContent-Disposition: form-data; name="logo"; filename="logo.jpg"\r\n'
                  "Content-Type: image/jpeg\r\n\r\n").encode() + img.read_bytes() + b"\r\n",
                 f"--{boundary}--\r\n".encode()]
        req = urllib.request.Request(f"{API}/bot{tok}/setMyProfilePhoto", data=b"".join(parts),
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                ok = json.loads(r.read().decode() or "{}").get("ok")
        except Exception as e:  # noqa: BLE001
            self.avatar_error = str(e)[:200]           # không phải lỗi gửi tin → không hiện thành lỗi bot
            return False
        if ok:
            self._save(tg_avatar=mark)
        return bool(ok)

    @staticmethod
    def _bg(fn):
        threading.Thread(target=fn, daemon=True, name="tg-job").start()

    def start(self):
        if not self._started:
            self._started = True
            threading.Thread(target=self._sender, daemon=True, name="tg-send").start()
        if self.token() and not getattr(self, "_avatar_tried", False):
            self._avatar_tried = True
            self._bg(self.set_avatar)
        if self.token() and getattr(self, "_polling", None) != self._poll_gen:
            self._polling = gen = self._poll_gen
            threading.Thread(target=self._poll, args=(gen,), daemon=True, name="tg-poll").start()
        if self.relay() and self._polling != self._poll_gen:
            self._polling = gen = self._poll_gen
            threading.Thread(target=self._poll_relay, args=(gen,), daemon=True, name="tg-relay").start()
