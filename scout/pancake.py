"""Mục "Khách Pancake": đọc hội thoại inbox của các Page trên Pancake, lọc theo thẻ + ngày khách nhắn cuối, xuất Excel.

CHỈ ĐỌC – không gửi tin, không gắn thẻ. Hai loại khoá (tự nhận ra khi dán):
- khoá tài khoản (access_token, tối đa ~90 ngày): đọc mọi Page tài khoản đó quản lý, đi API pages.fm/api/v1;
- khoá Page (page_access_token, mỗi Page một khoá): API công khai pages.fm/api/public_api.
Lưu ý API: lỗi thường trả HTTP 200 kèm success=false; giờ là UTC không ghi múi giờ; tối đa 5 lần gọi/giây/Page;
mỗi Page có bộ mã thẻ riêng nên phải so theo TÊN thẻ. Khoá lưu mã hoá ở <dữ liệu>/pancake.json, không nằm trong file
cấu hình xuất cho nhân viên. Danh sách khách chỉ giữ trong bộ nhớ, muốn giữ lại thì xuất Excel.
"""
from __future__ import annotations

import base64
import html
import http.client
import io
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from .paths import data_dir
from .secretstore import protect, unprotect
from .util import VN_TZ, fmt_vn, now_vn, strip_accents

BASE = "https://pages.fm/api"
GAP_S = 0.25                 # dưới 5 lần/giây/Page
WORKERS = 4
MAX_CALLS = 3000             # chặn lặp vô hạn: 3000 × 60 hội thoại mỗi Page
TOKEN_RE = re.compile(r"[A-Za-z0-9_\-.=]{20,4000}")
LOCK = threading.RLock()


class PancakeError(RuntimeError):
    pass


class BadToken(PancakeError):
    pass


class Stopped(Exception):
    pass


# ------------------------------------------------------------ gọi API
def _get(path: str, _sleep=time.sleep, **params) -> dict:
    url = f"{BASE}/{path}?" + urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=30) as r:
                raw = r.read().decode("utf-8", "replace")
            break
        except urllib.error.HTTPError as e:                     # không bao giờ đưa địa chỉ gọi (có khoá) vào lỗi
            if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                _sleep(2 ** attempt)
                continue
            if e.code in (401, 403):
                raise BadToken("Pancake từ chối khoá (sai, hết hạn hoặc đã bị tạo lại)") from None
            raise PancakeError(f"Pancake báo lỗi {e.code}") from None
        except (OSError, http.client.HTTPException):
            if attempt < 3:
                _sleep(2 ** attempt)
                continue
            raise PancakeError("Không kết nối được Pancake – kiểm tra mạng rồi thử lại") from None
    try:
        d = json.loads(raw)
    except ValueError:
        raise PancakeError("Pancake không trả dữ liệu cho loại khoá này – thử dùng khoá của từng Page") from None
    if not isinstance(d, dict):
        raise PancakeError("Pancake trả dữ liệu lạ")
    if d.get("success") is False:
        msg = str(d.get("message") or d.get("error_code") or "không rõ")[:200]
        if d.get("error_code") in (101, 102) or "access_token" in msg.lower():
            raise BadToken("Pancake báo khoá không đúng hoặc đã hết hạn")
        raise PancakeError(f"Pancake báo lỗi: {msg}")
    return d


def parse_time(s) -> datetime | None:
    """Giờ Pancake (UTC, thường không ghi múi giờ) → giờ Việt Nam."""
    try:
        t = datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(VN_TZ)


def norm(s) -> str:
    return " ".join(strip_accents(str(s or "")).lower().split())


# ------------------------------------------------------------ khoá đã lưu
def _file():
    return data_dir() / "pancake.json"


def _load() -> dict:
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    return {"account": d.get("account") or "", "pages": d.get("pages") or {}}


def _save(d: dict):
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    tmp.replace(_file())


def _account_pages(token: str) -> dict:
    d = _get("v1/pages", access_token=token)
    g = d.get("categorized") or d.get("pages") or {}
    rows = g if isinstance(g, list) else (g.get("activated") or [])
    return {str(p["id"]): {"name": str(p.get("name") or p["id"])} for p in rows if isinstance(p, dict) and p.get("id")}


def _token_page(token: str) -> str:
    """Mã Page nằm trong phần giữa của khoá (JWT)."""
    try:
        part = token.split(".")[1]
        d = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        return str(d.get("page_id") or d.get("id") or "")
    except (IndexError, ValueError, AttributeError):
        return ""


def add_tokens(text: str, names: dict | None = None) -> dict:
    """Dán 1 hay nhiều khoá, mỗi dòng 1 khoá (khoá Page có thể ghi "mã_Page khoá"). Thử từng khoá trước khi lưu."""
    added, errors = 0, []
    for n, line in enumerate([x.split() for x in str(text or "").splitlines() if x.strip()], 1):
        tok, pid = line[-1], (line[0] if len(line) > 1 else "")
        if not TOKEN_RE.fullmatch(tok):
            errors.append(f"Dòng {n}: khoá chưa đủ hoặc có ký tự lạ")
            continue
        try:
            if not pid:
                try:
                    pages = _account_pages(tok)
                except BadToken:
                    pages = None                                 # không phải khoá tài khoản → thử như khoá Page
                if pages is not None:
                    if not pages:
                        errors.append(f"Dòng {n}: khoá đúng nhưng tài khoản chưa có Page nào đang bật trên Pancake")
                        continue
                    with LOCK:
                        d = _load()
                        d["account"] = protect(tok)
                        d["pages"] = {k: v for k, v in d["pages"].items() if v.get("token")}
                        for k, v in pages.items():
                            d["pages"].setdefault(k, {}).update(v)
                        _save(d)
                    added += len(pages)
                    continue
                pid = _token_page(tok)
            if not re.fullmatch(r"[A-Za-z0-9_\-]{1,80}", pid):
                errors.append(f"Dòng {n}: khoá sai, hoặc không đọc được mã Page – ghi mã Page trước khoá, cách nhau 1 dấu cách")
                continue
            _tags(pid, {"token": tok})
            with LOCK:
                d = _load()
                old = d["pages"].get(pid) or {}
                d["pages"][pid] = {"name": old.get("name") or (names or {}).get(pid) or pid, "token": protect(tok)}
                _save(d)
            added += 1
        except PancakeError as e:
            errors.append(f"Dòng {n}: {e}")
    return {"added": added, "errors": errors}


def clear_tokens():
    with LOCK:
        _file().unlink(missing_ok=True)
        _quick_file().unlink(missing_ok=True)
        from . import pancake_chat
        pancake_chat.reset()
        STATE.update(rows=[], pages=[], done_at="", query=None)


# ------------------------------------------------------------ đọc 1 Page
def _call(pid: str, auth: dict, what: str, **params) -> dict:
    q = urllib.parse.quote(pid, safe="")
    if auth.get("token"):
        ver = "v2" if what == "conversations" else "v1"
        return _get(f"public_api/{ver}/pages/{q}/{what}", page_access_token=auth["token"], **params)
    return _get(f"v1/pages/{q}/{'settings' if what == 'tags' else what}", access_token=auth["account"], **params)


def _tags(pid: str, auth: dict) -> dict:
    d = _call(pid, auth, "tags")
    rows = d.get("tags") if auth.get("token") else (d.get("settings") or {}).get("tags")
    return {str(t["id"]): str(t.get("text") or t.get("name") or "").strip() for t in rows or []
            if isinstance(t, dict) and t.get("id") is not None}


def _conv_tags(c: dict) -> list[str]:
    return [str(t.get("id") if isinstance(t, dict) else t) for t in c.get("tags") or [] if t is not None]


def _pages_of(pid: str, auth: dict, tag: str, cancel, sleep):
    """Lần lượt từng loạt hội thoại inbox; tag = nhờ Pancake lọc sẵn 1 mã thẻ ("" = lấy hết)."""
    seen: set[str] = set()
    cursor, got = "", 0
    for _ in range(MAX_CALLS):
        if cancel.is_set():
            raise Stopped
        if auth.get("token"):
            p = {"type": "INBOX", "tags": tag, "order_by": "updated_at", "last_conversation_id": cursor}
        else:                                                    # đúng kiểu web Pancake gửi: tags là JSON, mã thẻ dạng số
            ids = [int(tag) if re.fullmatch(r"-?\d+", tag) else tag] if tag else "ALL"
            p = {"unread_first": "false", "mode": "OR", "tags": json.dumps(ids), "except_tags": "[]", "from_platform": "web",
                 "current_count": got}
        rows = _call(pid, auth, "conversations", **p).get("conversations")
        if not isinstance(rows, list):
            raise PancakeError("Pancake không trả danh sách hội thoại")
        rows = [c for c in rows if isinstance(c, dict) and c.get("id")]
        new = [c for c in rows if str(c["id"]) not in seen]
        if not new:
            return
        seen.update(str(c["id"]) for c in new)
        got += len(rows)
        cursor = str(rows[-1]["id"])
        yield new
        sleep(GAP_S)
    raise PancakeError("quá nhiều hội thoại, chưa đọc hết")


def _phones(c: dict) -> list[str]:
    out = []
    for p in c.get("recent_phone_numbers") or []:
        v = str((p.get("phone_number") or p.get("captured") or "") if isinstance(p, dict) else p).strip()
        if v and v not in out:
            out.append(v)
    return out


def _wanted(names: dict, words: list[str]) -> set[str]:
    return {i for i, n in names.items() if any(w in norm(n) for w in words)}


def scan_page(pid: str, name: str, auth: dict, q: dict, cancel, on_count=None, sleep=time.sleep, now=None) -> dict:
    """q: include/exclude = danh sách tên thẻ đã chuẩn hoá, until = hết ngày này (giờ VN)."""
    now = now or now_vn()
    st = {"page_id": pid, "page": name, "read": 0, "found": 0, "unsure": 0, "note": "", "error": "", "tags": [], "tags_out": []}
    rows: dict[str, dict] = {}
    try:
        tags = _tags(pid, auth)
        inc, exc = _wanted(tags, q["include"]), _wanted(tags, q["exclude"])
        inc -= exc
        st.update(tags=sorted(tags[i] for i in inc), tags_out=sorted(tags[i] for i in exc))
        if q["include"] and not inc:
            st["note"] = "Page không có thẻ cần lọc"
            return {"st": st, "rows": []}
        if q["exclude"] and not exc:
            st["note"] = "Page không có thẻ loại trừ"
        seen: set[str] = set()

        def take(batch):
            for c in batch:
                cid = str(c["id"])
                if cid in seen or str(c.get("type") or "INBOX") != "INBOX":
                    continue
                seen.add(cid)
                st["read"] += 1
                mine = _conv_tags(c)
                if (q["include"] and not inc & set(mine)) or exc & set(mine):
                    continue
                exact = parse_time(c.get("last_customer_interactive_at"))
                last = exact or parse_time(c.get("updated_at"))
                if last is None or last > q["until"]:
                    if exact is None:            # không biết khách nhắn lúc nào, chỉ biết hội thoại mới có động tĩnh
                        st["unsure"] += 1
                    continue
                cus = next((x for x in c.get("customers") or [] if isinstance(x, dict)), {})
                rows[cid] = {"page": name, "name": str((c.get("from") or {}).get("name") or cus.get("name") or "(không rõ tên)"),
                             "phones": _phones(c), "last": f"{last:%Y-%m-%d %H:%M}", "days": max(0, (now - last).days),
                             "approx": exact is None, "tags": [tags.get(i, f"#{i}") for i in mine],
                             "snippet": re.sub(r"<[^>]+>", " ", str(c.get("snippet") or "")).strip()[:300],
                             "url": "https://pancake.vn/" + urllib.parse.quote(pid, safe="") + "?c_id=" + urllib.parse.quote(cid, safe="")}
                st["found"] = len(rows)
            if on_count:
                on_count(st)

        full = not inc
        for tag in sorted(inc):
            first = True
            try:
                for batch in _pages_of(pid, auth, tag, cancel, sleep):
                    # Pancake có thật sự lọc theo thẻ không? Loạt đầu lẫn hội thoại không có thẻ → đọc hết cho chắc
                    if first and any(tag not in _conv_tags(c) for c in batch):
                        full = True
                        break
                    first = False
                    take(batch)
            except BadToken:
                raise
            except PancakeError:                                 # nhờ Pancake lọc bị lỗi → đọc hết rồi tự lọc
                full = True
            if first:
                full = True
            if full:
                break
        if full:
            for batch in _pages_of(pid, auth, "", cancel, sleep):
                take(batch)
    except PancakeError as e:
        st["error"] = str(e)
    return {"st": st, "rows": list(rows.values())}


# ------------------------------------------------------------ lần quét
STATE = {"running": False, "error": "", "pages": [], "rows": [], "done_at": "", "query": None, "stopped": False}
CANCEL = threading.Event()


def words(text) -> list[str]:
    out = []
    for w in re.split(r"[,;\n]+", str(text or "")):
        w = norm(w)
        if w and w not in out:
            out.append(w)
    return out[:20]


def start(body: dict) -> None:
    """Kiểm tra yêu cầu rồi chạy nền. Sai → PancakeError."""
    try:
        day = datetime.strptime(str(body.get("until") or ""), "%Y-%m-%d").replace(tzinfo=VN_TZ)
    except ValueError:
        raise PancakeError("Chọn ngày trước đã") from None
    d = _load()
    want = {str(x) for x in body.get("pages") or []}
    pages = {k: v for k, v in d["pages"].items() if k in want}
    if not d["pages"]:
        raise PancakeError("Chưa có khoá Pancake – dán khoá vào ô phía trên trước đã")
    if not pages:
        raise PancakeError("Chọn ít nhất 1 Page")
    q = {"include": words(body.get("include")), "exclude": words(body.get("exclude")),
         "until": day + timedelta(days=1) - timedelta(microseconds=1)}
    try:
        account = unprotect(d["account"])
        jobs = [(k, v.get("name") or k, {"token": unprotect(v.get("token")), "account": account}) for k, v in pages.items()]
    except (OSError, ValueError):
        raise PancakeError("Không mở được khoá Pancake đã lưu trên máy này – bấm Xoá khoá rồi dán lại") from None
    with LOCK:
        if STATE["running"]:
            raise PancakeError("Đang lọc, chờ xong đã")
        CANCEL.clear()
        STATE.update(running=True, error="", stopped=False, rows=[], done_at="", pages=[],
                     query={"include": str(body.get("include") or ""), "exclude": str(body.get("exclude") or ""),
                            "until": f"{day:%d/%m/%Y}"})
    threading.Thread(target=_run, args=(jobs, q), daemon=True, name="pancake").start()


def _run(jobs: list, q: dict):
    live = {pid: {"page_id": pid, "page": name, "read": 0, "found": 0, "unsure": 0, "note": "đang chờ", "error": "", "tags": [],
                  "tags_out": [], "wait": True} for pid, name, _ in jobs}

    def show():
        with LOCK:
            STATE["pages"] = [dict(x) for x in live.values()]

    def one(job):
        pid, name, auth = job
        if CANCEL.is_set():
            raise Stopped

        def count(st):
            live[pid] = {**st, "wait": True}
            show()
        r = scan_page(pid, name, auth, q, CANCEL, count)
        live[pid] = r["st"]
        with LOCK:
            STATE["rows"] = sorted(STATE["rows"] + r["rows"], key=lambda x: x["last"], reverse=True)
        show()

    show()
    err, stopped = "", False
    try:
        with ThreadPoolExecutor(WORKERS) as ex:
            for f in [ex.submit(one, j) for j in jobs]:
                try:
                    f.result()
                except Stopped:
                    stopped = True
                except Exception as e:  # noqa: BLE001 – 1 Page lỗi không làm hỏng Page khác
                    err = f"Lỗi khi lọc: {type(e).__name__}"
    finally:
        for x in live.values():
            if x.pop("wait", None):
                x["note"], x["error"] = "", "chưa đọc xong"
        show()
        with LOCK:
            STATE.update(running=False, error=err, stopped=stopped, done_at=fmt_vn(now_vn()))


def public(limit: int = 300) -> dict:
    d = _load()
    with LOCK:
        st = dict(STATE, rows=STATE["rows"][:limit], total=len(STATE["rows"]),
                  with_phone=sum(1 for r in STATE["rows"] if r["phones"]))
    st["quick"] = {**quick(), **QSTATE}
    st["saved"] = [{"id": k, "name": v.get("name") or k} for k, v in sorted(d["pages"].items(), key=lambda x: norm(x[1].get("name")))]
    return st


# ------------------------------------------------------------ câu trả lời nhanh + thẻ (cho AI trực Page)
QUICK_KEY = re.compile(r"quick|repl|shortcut|template|sample", re.I)
QSTATE = {"running": False, "error": ""}


def _text_of(v, depth: int = 0) -> str:
    """Nội dung chữ của 1 câu mẫu, dù Pancake để thẳng chữ hay lồng nhiều tin."""
    if isinstance(v, str):
        v = re.sub(r"(?i)<br\s*/?>|</(p|div)>", "\n", v)
        return html.unescape(re.sub(r"<[^>]+>", "", v)).strip()
    if depth > 4:
        return ""
    if isinstance(v, list):
        return "\n".join(t for t in (_text_of(x, depth + 1) for x in v) if t)
    if isinstance(v, dict):
        for k in ("message", "messages", "text", "content", "contents", "body", "value"):
            t = _text_of(v.get(k), depth + 1)
            if t:
                return t
    return ""


def _count_photos(v, depth: int = 0) -> int:
    if depth > 5:
        return 0
    if isinstance(v, list):
        return sum(_count_photos(x, depth + 1) for x in v)
    if isinstance(v, dict):
        return sum(len(x) if k in ("photos", "images", "attachments", "files") and isinstance(x, list) else _count_photos(x, depth + 1)
                   for k, x in v.items())
    return 0


def _photo_urls(v, depth: int = 0, inside: bool = False) -> list[str]:
    """Địa chỉ ảnh kèm câu trả lời nhanh. Pancake không ghi tài liệu nên dò: ưu tiên trường url gốc, không có thì địa chỉ https đầu tiên."""
    if depth > 6:
        return []
    if isinstance(v, str):
        return [v] if inside and v.startswith("https://") else []
    if isinstance(v, list):
        return [u for x in v for u in _photo_urls(x, depth + 1, inside)]
    if isinstance(v, dict):
        if inside:
            keys = [k for k in ("url", "content_url", "original_url", "image_url", "src", "preview_url", "thumbnail_url") if str(v.get(k) or "").startswith("https://")]
            got = [str(v[k]) for k in keys[:1]] or [u for x in v.values() for u in _photo_urls(x, depth + 1, True)][:1]
            return got
        return [u for k, x in v.items() for u in _photo_urls(x, depth + 1, k in ("photos", "images", "attachments", "files"))]
    return []


def _photo_items(v, depth: int = 0, inside: bool = False) -> list[dict]:
    """Ảnh kèm câu trả lời nhanh, đủ để gửi lại cho khách: {id, url, w, h}. Bỏ video và file khác."""
    if depth > 6:
        return []
    if isinstance(v, list):
        return [p for x in v for p in _photo_items(x, depth + 1, inside)]
    if isinstance(v, str) and inside:                            # có nơi Pancake ghi thẳng địa chỉ ảnh
        v = {"url": v}
    if not isinstance(v, dict):
        return []
    if not inside:
        return [p for k, x in v.items() for p in _photo_items(x, depth + 1, k in ("photos", "images", "attachments", "files"))]
    url = next((u for u in _photo_urls(v, depth, True)), "")
    kind = f"{v.get('type') or ''} {v.get('mime_type') or ''}".lower()
    if not url or "video" in kind or "audio" in kind or re.search(r"\.(mp4|mov|webm|pdf|docx?|xlsx?)(\?|$)", url, re.I):
        return []
    dim = v.get("image_data") if isinstance(v.get("image_data"), dict) else v
    size = lambda k: int(dim[k]) if isinstance(dim.get(k), (int, float)) else 0  # noqa: E731
    return [{"id": str(v.get("id") or ""), "url": url, "w": size("width"), "h": size("height")}]


def _photo_shape(v, depth: int = 0) -> list[str]:
    """Tên các trường của 1 ảnh (không kèm giá trị) để biết vì sao không lấy được ảnh."""
    if depth > 6:
        return []
    if isinstance(v, list):
        return next((s for x in v if (s := _photo_shape(x, depth + 1))), [])
    if isinstance(v, dict):
        for k, x in v.items():
            if k in ("photos", "images", "attachments", "files") and isinstance(x, list) and x:
                return sorted(map(str, x[0]))[:20] if isinstance(x[0], dict) else [type(x[0]).__name__]
        return next((s for x in v.values() if (s := _photo_shape(x, depth + 1))), [])
    return []


def find_quick(settings: dict, photos_too: bool = False) -> list[dict]:
    """Câu trả lời nhanh trong phần cài đặt Page. Tài liệu Pancake không ghi tên trường nên dò theo tên."""
    out = []
    for key, v in settings.items():
        if not QUICK_KEY.search(str(key)) or str(key).endswith(("types", "topics")):      # types/topics = tên nhóm câu mẫu
            continue
        for x in v if isinstance(v, list) else v.values() if isinstance(v, dict) else []:
            if not isinstance(x, dict):
                continue
            text, photos = _text_of(x), _count_photos(x)
            if text or photos:
                name = next((str(x[k]) for k in ("shortcut", "short_cut", "title", "name", "key") if isinstance(x.get(k), (str, int))), "")
                out.append({"shortcut": name.strip()[:200], "text": text[:5000], "photos": photos})
                if photos_too and photos:
                    out[-1].update(imgs=list(dict.fromkeys(_photo_urls(x)))[:8], pics=_photo_items(x)[:8], shape=_photo_shape(x))
    return out


def _quick_file():
    return data_dir() / "pancake_tra_loi_nhanh.json"


def quick() -> dict:
    try:
        d = json.loads(_quick_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    return {"at": d.get("at") or "", "items": d.get("items") or [], "pages": d.get("pages") or []}


def quick_start(pages) -> None:
    d = _load()
    want = {str(x) for x in pages or []}
    jobs = [(k, v.get("name") or k) for k, v in d["pages"].items() if k in want]
    if not d["account"]:
        raise PancakeError("Cần khoá tài khoản Pancake (Cài đặt tài khoản → Access token). Khoá riêng từng Page không đọc được câu trả lời nhanh")
    if not jobs:
        raise PancakeError("Chọn ít nhất 1 Page")
    try:
        auth = {"account": unprotect(d["account"])}
    except (OSError, ValueError):
        raise PancakeError("Không mở được khoá Pancake đã lưu trên máy này – bấm Xoá khoá rồi dán lại") from None
    with LOCK:
        if QSTATE["running"]:
            raise PancakeError("Đang lấy, chờ xong đã")
        QSTATE.update(running=True, error="")
    threading.Thread(target=_quick_run, args=(jobs, auth), daemon=True, name="pancake-quick").start()


def _quick_run(jobs: list, auth: dict):
    def one(job):
        pid, name = job
        st = {"page_id": pid, "page": name, "count": 0, "tags": [], "error": "", "fields": []}
        try:
            cfg = _call(pid, auth, "settings").get("settings")
            if not isinstance(cfg, dict):
                raise PancakeError("Pancake không trả phần cài đặt của Page")
            got = find_quick(cfg)
            st["count"] = len(got)
            st["tags"] = [str(t.get("text") or t.get("name") or "").strip() for t in cfg.get("tags") or [] if isinstance(t, dict)]
            if not got:                                         # chỉ ghi TÊN mục, không ghi nội dung (có thể chứa thông tin riêng)
                st["fields"] = sorted(str(k) for k in cfg)[:200]
            return st, got
        except PancakeError as e:
            st["error"] = str(e)
        except Exception as e:  # noqa: BLE001 – 1 Page dữ liệu lạ không làm hỏng Page khác
            st["error"] = f"dữ liệu lạ ({type(e).__name__})"
        return st, []

    err = ""
    try:
        with ThreadPoolExecutor(WORKERS) as ex:
            res = list(ex.map(one, jobs))
        box: dict = {}
        for st, got in res:
            for x in got:                                       # câu giống hệt nhau ở nhiều Page → gộp 1 dòng
                it = box.setdefault((x["shortcut"], x["text"], x["photos"]), {**x, "pages": []})
                if st["page"] not in it["pages"]:
                    it["pages"].append(st["page"])
        if any(not st["error"] for st, _ in res):
            tmp = _quick_file().with_suffix(".tmp")
            tmp.write_text(json.dumps({"at": fmt_vn(now_vn()), "items": sorted(box.values(), key=lambda x: (-len(x["pages"]), norm(x["shortcut"]))),
                                       "pages": [st for st, _ in res]}, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(_quick_file())
        else:
            err = f"Không đọc được Page nào: {res[0][0]['error']}"
    except Exception as e:  # noqa: BLE001
        err = f"Lỗi khi lấy: {type(e).__name__}"
    finally:
        with LOCK:
            QSTATE.update(running=False, error=err)


def quick_xlsx() -> bytes:
    d = quick()
    return _book([("Tra loi nhanh", ["Tên / phím tắt", "Nội dung", "Số ảnh", "Số Page", "Page"],
                   [[x["shortcut"], x["text"], x["photos"], len(x["pages"]), ", ".join(x["pages"])] for x in d["items"]], (26, 90, 10, 10, 60)),
                  ("Theo Page", ["Page", "Số câu", "Các thẻ", "Ghi chú"],
                   [[p["page"], p["count"], ", ".join(p["tags"]), p["error"]] for p in d["pages"]], (34, 10, 90, 50))])


def export_xlsx() -> bytes:
    with LOCK:
        rows, pages = list(STATE["rows"]), [dict(p) for p in STATE["pages"]]
    head = ["Page", "Khách", "Số điện thoại", "Khách nhắn lần cuối", "Số ngày trước", "Thẻ", "Tin cuối", "Mở trên Pancake"]
    w = (30, 26, 18, 24, 14, 30, 60, 50)
    return _book([
        ("Khach", head, [[r["page"], r["name"], ", ".join(r["phones"]), r["last"] + (" (ước tính)" if r["approx"] else ""), r["days"],
                          ", ".join(r["tags"]), r["snippet"], r["url"]] for r in rows], w),
        ("Theo Page", ["Page", "Đã đọc", "Lọc được", "Không rõ ngày khách nhắn", "Thẻ đã lọc", "Thẻ loại trừ", "Ghi chú"],
         [[p["page"], p["read"], p["found"], p["unsure"], ", ".join(p["tags"]), ", ".join(p["tags_out"]),
           ("LỖI: " + p["error"]) if p["error"] else p["note"]] for p in pages], w)])


def _book(sheets: list) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    wb.remove(wb.active)
    for title, header, data, widths in sheets:
        sheet = wb.create_sheet(title)
        for r_i, vals in enumerate([header, *data], 1):
            for c_i, v in enumerate(vals, 1):
                c = sheet.cell(row=r_i, column=c_i)
                if isinstance(v, str):
                    c.value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", v)
                    c.data_type = "s"         # tên/tin của khách bắt đầu bằng "=" không bị hiểu là công thức
                else:
                    c.value = v
        for c in sheet[1]:
            c.font = Font(bold=True)
        sheet.freeze_panes = "A2"
        for col, w in zip("ABCDEFGH", widths):
            sheet.column_dimensions[col].width = w
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
