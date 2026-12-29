"""AI trực Page: mỗi tin mới của khách, AI chọn để bot / tự trả lời / cần người.

- Page chạy thử: CHỈ GHI LẠI. Page nằm trong "auto" (chủ bật từng Page, mặc định trống): câu "tự trả lời" được gửi thật cho khách, và gắn thật 3 loại thẻ ở pancake_tags.
- Trước khi gửi thật luôn đọc lại đoạn chat (_block + _auto); nghi ngờ gì thì giữ lại cho người. Mỗi lượt gửi đúng 1 lần, lỗi không gửi lại.

- Chờ SETTLE_S giây sau tin cuối của khách để Botcake trả lời và khách nhắn hết ý, rồi mới hỏi AI (Claude Haiku) đúng 1 lần cho lượt đó.
- Sau đó lấy câu nhân viên trả lời thật để người quản lý so sánh, chấm đúng/sai.
- File pancake_chay_thu.json chỉ giữ nội dung đã che SĐT, địa chỉ; không giữ tên khách.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from . import applock, claude, edition, pancake as pk, pancake_chat as pc, pancake_learn as pl, pancake_products as pp, pancake_tags as tg
from .applock import AppLock
from .paths import data_dir
from .util import fmt_vn, now_vn

SETTLE_S = 25                # chạy thử: chờ đủ lâu để thấy cả câu Botcake
FAST_S = 8                   # Page đang tự trả lời: chờ ngắn; Botcake trả lời sau đó thì _block bắt được và xem lại
TICK_S = 2
RETRY_S = 10                 # 1 đoạn lỗi thì chờ rồi mới thử lại
WORKERS = 20                 # số khách AI lo cùng lúc: 20 khách ở 12 Page nhắn dồn thì AI xử lý xong trong dưới 10 giây (đo giả lập)
BACK_S = 30 * 60             # bật tự trả lời / mở lại app: lo luôn khách đang chờ trong 30 phút gần nhất
STAFF_S = 2 * 3600           # nhân viên vừa chat trong 2 giờ → khi chạy thật AI không chen vào
REAL_S = 24 * 3600           # chờ câu trả lời thật của nhân viên tối đa 24 giờ
PAUSE_S = 300                # khoá sai, hết tiền → nghỉ rồi thử lại
KEEP = 1500
MAX_DAY = 15                 # tối đa số tin AI tự gửi cho 1 khách trong 24 giờ (chặn 2 máy nói qua nói lại)
PIC_S = 90
WARM_S = 1800                # nửa giờ xem lại 1 lần, có câu trả lời nhanh mới thì đọc ảnh của câu đó
MAX_FAIL = 3                 # gửi lỗi liền mấy lần thì tự tắt tự trả lời
VND = 26300                  # 1 USD, tạm tính
ACTS = ("bot", "reply", "human")
LOCK = threading.RLock()
STOP = threading.Event()
OWN = AppLock("pancake_ai")   # MKT-TALLC và KD-TALLC mở cùng máy: chỉ 1 app được trả lời khách, app kia hỏi app đó
GUARD_S = 10
YIELD_S = 30                 # app tổng nhường việc xong thì chờ chừng này mới xem lại, để KD-TALLC kịp nhận
STATE = {"running": False, "error": "", "until": 0.0, "since": 0.0, "gen": 0, "fails": 0, "off": "", "from": {}, "on_at": 0.0, "busy": 0, "warm": 0.0, "file": None, "yield": 0.0}
SEEN: dict[tuple, float] = {}
TRIED: dict[tuple, int] = {}
LATER: dict[tuple, float] = {}      # đoạn vừa lỗi → giờ được thử lại
BUSY: set[tuple] = set()             # đoạn đang xử lý
DATA: dict = {}


def _file():
    return data_dir() / "pancake_chay_thu.json"


def _blank() -> dict:
    return {"on": False, "pages": [], "cap": 100, "days": {}, "rows": [], "usd": 0.0, "turns": 0, "auto": [], "mine": {}}


def _mtime():
    try:
        return _file().stat().st_mtime_ns
    except OSError:
        return None


def data() -> dict:
    with LOCK:
        if DATA and not STATE["running"] and not OWN.held and _mtime() not in (None, STATE["file"]):
            DATA.clear()                                         # app kia vừa ghi → đọc lại
        if not DATA:
            STATE["file"] = _mtime()
            DATA.update(_blank())
            try:
                d = json.loads(_file().read_text(encoding="utf-8"))
                if isinstance(d, dict) and isinstance(d.get("rows"), list):
                    DATA.update({k: d[k] for k in _blank() if k in d})
            except (OSError, ValueError):
                pass
        return DATA


def _save():
    with LOCK:
        tmp = _file().with_suffix(".tmp")
        tmp.write_text(json.dumps(data(), ensure_ascii=False), encoding="utf-8")
        tmp.replace(_file())
        STATE["file"] = _mtime()


def reset():
    STOP.set()
    OWN.release()
    with LOCK:
        STATE.update(running=False, error="", until=0.0, since=0.0, fails=0, off="", on_at=0.0, file=None, **{"yield": 0.0}, gen=STATE["gen"] + 1)
        STATE["from"] = {}
        SEEN.clear()
        TRIED.clear()
        LATER.clear()
        BUSY.clear()
        DATA.clear()


# ------------------------------------------------------------ một lượt khách hỏi
def _who(m: dict) -> str:
    if not m["me"]:
        return "Khách"
    if m.get("ai"):
        return "Shop"                                            # tin AI tự gửi: hiện dưới tên chủ khoá nhưng không phải nhân viên
    return "Nhân viên" if m["who"] and pk.norm(m["who"]) != "botcake" else "Bot"


def _sign(text: str) -> str:
    return hashlib.sha1(re.sub(r"\W+", "", pk.norm(text)).encode()).hexdigest()[:16]


def _read(pid: str, cid: str) -> list[dict]:
    """Đọc đoạn chat, đánh dấu tin do AI tự gửi."""
    msgs = pc.messages(pid, cid)
    with LOCK:
        mine = {x[0] for x in data()["mine"].get(f"{pid}|{cid}", [])}
    last = None
    for m in msgs:                                               # ảnh không có chữ: của AI nếu đi liền sau câu AI vừa gửi
        m["ai"] = m["me"] and (_sign(m["text"]) in mine if m["text"] else bool(last and last["ai"] and m["at"] - last["at"] < PIC_S))
        last = m
    return msgs


def _line(m: dict, seen: dict) -> str:
    return pp.line(_who(m), m, seen)


def split(msgs: list[dict]) -> tuple[list[dict], list[dict], float]:
    """→ (đoạn chat AI được thấy: tới câu cuối của khách + bot trả lời ngay sau, câu nhân viên trả lời thật, giờ câu cuối của khách)."""
    msgs = [m for m in msgs if not m["removed"] and (m["text"] or m["att"])]
    last = max((i for i, m in enumerate(msgs) if not m["me"]), default=-1)
    if last < 0:
        return [], [], 0.0
    after = msgs[last + 1:]
    n = next((i for i, m in enumerate(after) if _who(m) == "Nhân viên"), len(after))
    return msgs[:last + 1 + n][-24:], [m for m in after[n:] if _who(m) == "Nhân viên"], msgs[last]["at"]


def _real(msgs: list[dict]) -> str:
    return pl.mask("\n".join(m["text"] or "(gửi ảnh)" for m in msgs[:6]))[:900]


def _spend(usd: float):
    d, day = data(), f"{now_vn():%Y-%m-%d}"
    d["usd"] += usd
    d["days"] = {day: d["days"].get(day, 0) + usd}


def _settle(pid: str) -> float:
    return FAST_S if pid in data()["auto"] else SETTLE_S


def _gap(n: int) -> float:
    """Mấy giây đọc lại danh sách khách 1 lần: ít Page thì dày, nhiều Page thì giãn ra cho Pancake."""
    return min(max(5, n * .6), 30)


def _bots(msgs: list[dict], at: float) -> int:
    return sum(m["at"] >= at and _who(m) == "Bot" for m in msgs)


def judge(pid: str, cid: str) -> bool:
    """Hỏi AI 1 lượt rồi ghi lại. False = chưa tới lúc hoặc không có tin mới."""
    key = (pid, cid)
    p = pc._page(pid)
    pl._pace(pid)
    see, real, at = split(_read(pid, cid))
    if at <= max(SEEN.get(key, 0), _since(pid)):
        SEEN[key] = max(at, _asked(pc._conv(pid, cid)), SEEN.get(key, 0))                    # khách chỉ bấm/xem, không có tin mới
        return False
    if time.time() - at < _settle(pid):
        return False
    m, c, names = pc.meta(pid, p["auth"]), pc._conv(pid, cid), pc._names(pid)
    t0 = time.time()
    seen, usd = pp.notes(pid, m["quick"], see)
    with LOCK:                                                   # tiền xem ảnh tính ngay, kể cả khi bước sau lỗi
        _spend(usd)
    a = pc.compose(pid, c["page"], c["name"], [_line(x, seen) for x in see], m, [names[t]["name"] for t in c["tags"] if t in names], triage=True, auto=pid in data()["auto"])
    text = a["text"] or a.get("keep", "")
    row = {"id": f"{pid}|{cid}|{at:.0f}", "pid": pid, "cid": cid, "page": c["page"], "t": at, "at": fmt_vn(now_vn()), "act": a["action"],
           "chat": [pl.mask(_line(x, seen))[:400] for x in see[-6:]], "text": pl.mask(text)[:1500], "why": pl.mask(a["why"])[:300], "warn": a["warn"],
           "tag": (a["tag"] or {}).get("name", ""), "real": _real(real), "sec": round(time.time() - t0, 1), "usd": a["usd"] + usd, "mark": "",
           "staff": any(_who(x) == "Nhân viên" and at - x["at"] < STAFF_S for x in see),
           "order": bool(a["order"]) and not a["order"]["missing"], "sent": "", "hold": "",
           "whole": a.get("whole", False), "pics": len(a.get("pics") or []), "pic_err": "", "kind": a.get("kind", ""), "tagged": False, "keep": not a["text"] and bool(text), "tag_err": "", "took": 0, "bots": _bots(see, at), "lock": a.get("lock", True)}
    with LOCK:
        d = data()
        SEEN[key] = at
        TRIED.pop(key, None)
        d["rows"] = [*(r for r in d["rows"] if r["id"] != row["id"]), row][-KEEP:]
        d["turns"] += 1
        _spend(a["usd"])
        _save()
    if pid in data()["auto"]:
        _auto(row, text, a.get("pics") or [])
        _tag(row, a["tag"])
    return True


# ------------------------------------------------------------ tự trả lời khách (chỉ Page chủ đã bật)
def _block(row: dict, text: str, msgs: list[dict]) -> str:
    """Lý do KHÔNG gửi, rỗng = được gửi. msgs vừa đọc lại ngay trước khi gửi."""
    pid, cid, at, now = row["pid"], row["cid"], row["t"], time.time()
    msgs = [m for m in msgs if not m["removed"] and (m["text"] or m["att"])]
    cus = max((m["at"] for m in msgs if not m["me"]), default=0)
    if cus > at:
        return "Khách vừa nhắn thêm, AI trả lời ở lượt sau"
    if cus < at:
        return "Không đọc lại được tin của khách"
    if any(m["at"] >= at and _who(m) in ("Nhân viên", "Shop") for m in msgs):
        return "Đã có người trả lời trước"
    if _bots(msgs, at) > row["bots"]:
        return "Bot vừa trả lời, AI xem lại ở lượt sau"
    if any(_who(m) == "Nhân viên" and at - m["at"] < STAFF_S for m in msgs):
        return "Nhân viên vừa chat với khách này, AI không chen vào"
    if row["warn"]:
        return row["warn"]
    if not row["whole"] and re.search(r"https?://|www\.|[\[\]{}<>]", text):
        return "Câu trả lời có đường link hoặc ký hiệu lạ"
    with LOCK:
        d = data()
        if any(r["pid"] == pid and r["cid"] == cid and r["act"] == "human" and r.get("lock") and r["t"] < at and now - r["t"] < REAL_S
               and not any(_who(m) == "Nhân viên" and m["at"] > r["t"] for m in msgs) for r in d["rows"]):
            return "Khách này đang chờ nhân viên xử lý việc trước đó"
        if row["keep"] and any(r["pid"] == pid and r["cid"] == cid and r.get("keep") and r.get("sent") and r["t"] < at and now - r["t"] < REAL_S
                               and not any(_who(m) == "Nhân viên" and m["at"] > r["t"] for m in msgs) for r in d["rows"]):
            return "Đã nhắn giữ khách rồi, đang chờ nhân viên"
        if sum(now - x[1] < REAL_S for x in d["mine"].get(f"{pid}|{cid}", [])) >= MAX_DAY:
            return f"AI đã gửi {MAX_DAY} tin cho khách này trong 24 giờ, để người xem"
    return ""


def _auto(row: dict, text: str, pics: list[dict]):
    """Gửi thật câu AI vừa soạn. Không ném lỗi: lượt này đã ghi, không hỏi AI lại, không gửi lại."""
    if not text or row["act"] != "reply" and not row["keep"]:
        return
    pid, cid, gen, hold, sent, ids, err, took = row["pid"], row["cid"], STATE["gen"], "", "", [], "", 0
    try:
        if pics:
            try:
                ids = pc.load_photos(pid, pics)                  # nạp trước, chưa gửi gì
            except pk.PancakeError as e:
                err = str(e)
        if err and not row["whole"]:                             # câu trả lời hứa gửi hình mà không có hình
            hold = err
        hold = hold or _block(row, text, _read(pid, cid))
        if not hold:
            with LOCK:
                d = data()
                if STOP.is_set() or STATE["gen"] != gen or pid not in d["auto"]:
                    hold = "Đã tắt tự trả lời"
                else:                                            # ghi trước khi gửi: lỡ mất mạng vẫn nhận ra tin của mình
                    d["mine"][f"{pid}|{cid}"] = [*d["mine"].get(f"{pid}|{cid}", []), [_sign(text), time.time()]][-40:]
                    d["mine"] = {k: v for k, v in d["mine"].items() if time.time() - v[-1][1] < 7 * 24 * 3600}
                    _save()
                    STATE["busy"] += 1
            if not hold:
                try:
                    pc.send(pid, cid, text, by="AI tự trả lời", ai=True)
                    sent, took = fmt_vn(now_vn()), round(time.time() - row["t"])
                    if ids:
                        try:
                            pc.send_photos(pid, cid, pics, ids)
                        except pk.PancakeError as e:             # chữ đã tới khách, chỉ thiếu ảnh
                            err = f"Đã gửi chữ, ảnh chưa chắc đã gửi: {e}"
                finally:
                    with LOCK:
                        STATE["busy"] -= 1
                STATE["fails"] = 0
    except pk.PancakeError as e:
        hold = f"Gửi lỗi: {e}"
        with LOCK:
            STATE["fails"] += 1
            if STATE["fails"] >= MAX_FAIL and data()["auto"]:
                data()["auto"] = []
                STATE["off"] = f"Gửi lỗi {MAX_FAIL} lần liền nên app đã tự tắt tự trả lời. Lỗi: {e}"
    with LOCK:
        if hold.startswith("Bot vừa"):
            SEEN[pid, cid] = row["t"] - 1                        # soạn lại khi đã thấy câu của bot
        row.update(sent=sent, hold=hold, took=took, pic_err="" if hold else err)
        _save()


def _tag(row: dict, tag: dict | None):
    """Gắn thật thẻ AI chọn (chỉ thêm, không gỡ thẻ nào). Khách nhắn tiếp thì để lượt sau; nhân viên đang chat thì không đụng vào."""
    if not row["kind"] or row["staff"] or "lượt sau" in row["hold"] or "Nhân viên vừa chat" in row["hold"]:
        return
    pid, cid, err, done = row["pid"], row["cid"], "", False
    if not tag:
        err = f"Page này chưa rõ thẻ \"{tg.KINDS[row['kind']]}\" là thẻ nào, xem mục Thẻ AI gắn"
    else:
        with LOCK:
            if STOP.is_set() or pid not in data()["auto"]:
                return
            STATE["busy"] += 1
        try:
            if tag["id"] not in pc._conv(pid, cid)["tags"]:
                pc.set_tag(pid, cid, tag["id"], True)
            done = tag["id"] in pc._conv(pid, cid)["tags"]
            err = "" if done else "Pancake nhận lệnh nhưng thẻ chưa hiện trên khách"
        except pk.PancakeError as e:
            err = str(e).replace(pc.UNSURE, "Mất kết nối lúc gắn thẻ")
        finally:
            with LOCK:
                STATE["busy"] -= 1
    with LOCK:
        row.update(tagged=done, tag_err=err)
        _save()


def _warm(pages: list[str]):
    """Chuẩn bị trước cho Page vừa bật: đọc màu in trên ảnh, tải sẵn ảnh mẫu để khách đầu tiên gửi ảnh không phải chờ."""
    STATE["warm"] = time.time() + WARM_S
    go = lambda: not STOP.is_set() and not _over()  # noqa: E731
    def run():
        for p in pages:
            try:
                quick = pc.meta(p, pc._page(p)["auth"])["quick"]
                usd = pp.read_ink(quick, go)
                if usd:
                    with LOCK:
                        _spend(usd)
                        _save()
                pp.refs(p, quick)
            except Exception:  # noqa: BLE001 – chỉ để nhanh hơn, lỗi thì lúc cần sẽ tải lại
                pass
    threading.Thread(target=run, daemon=True, name="pancake-warm").start()


def _idle():
    """Chờ tin đang gửi dở xong rồi mới báo đã tắt."""
    end = time.time() + 40
    while STATE["busy"] and time.time() < end:
        time.sleep(.1)


def auto(body: dict) -> dict:
    """Bật/tắt gửi thật cho đúng các Page được chọn. Không có kiểu "mọi Page" ngầm."""
    if not body.get("on"):
        with LOCK:
            data()["auto"] = []
            STATE["off"] = ""
            _save()
        _idle()
        return public(body)
    known = pc._pages()
    want = body.get("pages") if isinstance(body.get("pages"), list) else []
    pages = [p for p in dict.fromkeys(map(str, want)) if p in known]
    if not pages:
        raise pk.PancakeError("Chọn Page ở ô chọn Page trước, rồi bật tự trả lời cho Page đó")
    if not pl.load()["book"]:
        raise pk.PancakeError("AI chưa học cách chat của nhân viên. Chạy 🎓 Dạy AI trước đã")
    with LOCK:
        run = STATE["running"]
        old = data()["pages"] if run else []
    if not run:
        start({"pages": pages, "cap": body.get("cap")})
    with LOCK:
        data().update(auto=pages, pages=list(dict.fromkeys([*old, *pages])))
        STATE.update(fails=0, off="")
        _warm(pages)
        done = {(r["pid"], r["cid"]) for r in data()["rows"] if r.get("sent")}
        for k in [k for k in SEEN if k[0] in pages and k not in done]:                           # đã xem lúc chạy thử nhưng chưa gửi → xem lại
            SEEN.pop(k)
        _lookback()
        _save()
    return public(body)


def fill():
    """Nhân viên trả lời sau đó → lấy câu thật vào dòng đã ghi."""
    now = time.time()
    with LOCK:
        todo = {}
        for r in data()["rows"]:
            c = (pc.CONVS.get(r["pid"]) or {}).get(r["cid"])
            if not r["real"] and c and now - r["t"] < REAL_S and c["at"] > r.get("chk", r["t"]):
                todo.setdefault((r["pid"], r["cid"]), []).append(r)
    for (pid, cid), rows in list(todo.items())[:12]:
        if STOP.is_set():
            return
        pl._pace(pid)
        up = pc._conv(pid, cid)["at"]
        msgs = _read(pid, cid)
        for r in rows:
            end = min((m["at"] for m in msgs if not m["me"] and m["at"] > r["t"] + 1), default=float("inf"))
            got = [m for m in msgs if r["t"] < m["at"] < end and _who(m) == "Nhân viên" and (m["text"] or m["att"])]
            with LOCK:
                r.update(chk=up, real=_real(got) if got else "")
    if todo:
        _save()


# ------------------------------------------------------------ vòng chạy
def _since(pid: str) -> float:
    """Chỉ tính tin khách nhắn sau mốc này: lúc bấm chạy, Page tự trả lời thì lùi lại BACK_S."""
    return STATE["from"].get(pid, STATE["since"])


def _asked(c: dict) -> float:
    """Giờ khách nhắn gần nhất theo danh sách hội thoại."""
    return c["last_cus"] or (c["at"] if c["wait"] else 0.0)


def _over() -> bool:
    d = data()
    return d["days"].get(f"{now_vn():%Y-%m-%d}", 0) * VND >= d["cap"] * 1000


def tick(pool=None):
    """1 vòng xem tin mới. Có pool: giao việc rồi đi ngay, khách nhắn sau không phải chờ khách trước xong."""
    from .assistant import AssistantError
    now = time.time()
    if now < STATE["until"]:
        return
    if _over():
        STATE.update(error=f"Hôm nay đã dùng hết mức {data()['cap']}.000đ, mai chạy tiếp hoặc tăng mức tiền rồi bấm chạy lại", until=now + 60)
        return
    pages = set(data()["pages"])
    pc.refresh(only=pages, gap=_gap(len(pages)))
    with LOCK:
        due = [(c["pid"], c["cid"]) for p in pages for c in (pc.CONVS.get(p) or {}).values()
               if max(SEEN.get((c["pid"], c["cid"]), 0), _since(p)) < _asked(c) <= now - _settle(p)
               and (c["pid"], c["cid"]) not in BUSY and LATER.get((c["pid"], c["cid"]), 0) <= now
               and (c["wait"] or _asked(c) > STATE["on_at"])]                                       # tin có trước lúc bật: chỉ lo khách chưa ai trả lời
        BUSY.update(due)

    def one(k):
        try:
            if STOP.is_set() or time.time() < STATE["until"] or _over():
                return
            judge(*k)
        except (AssistantError, pk.PancakeError) as e:
            stuck = next((s for x, s in (("Khoá Claude", PAUSE_S), ("hết tiền", PAUSE_S), ("quá tải", 60)) if x in str(e)), 0)
            with LOCK:
                STATE["error"] = str(e)
                if stuck:                                        # lỗi chung của AI: nghỉ, không tính là lỗi của đoạn này
                    STATE["until"] = time.time() + stuck
                    return
                TRIED[k] = TRIED.get(k, 0) + 1
                LATER[k] = time.time() + RETRY_S * TRIED[k]
                if TRIED[k] >= 3:                                # 1 đoạn lỗi mãi → bỏ qua, khỏi tốn tiền hỏi lại
                    SEEN[k] = _asked(pc._conv(*k))
                    TRIED.pop(k, None)
        except Exception as e:  # noqa: BLE001 – dữ liệu lạ ở 1 đoạn không làm hỏng đoạn khác
            with LOCK:
                LATER[k] = time.time() + 60
                STATE["error"] = f"Lỗi lạ ({type(e).__name__}), app sẽ thử lại"
        else:
            STATE["error"] = ""
        finally:
            with LOCK:
                BUSY.discard(k)

    def real():
        try:
            fill()
        except pk.PancakeError as e:
            STATE["error"] = str(e)
        finally:
            with LOCK:
                BUSY.discard("fill")
    if pool:
        for k in due:
            pool.submit(one, k)
        with LOCK:
            go = "fill" not in BUSY and not due                  # lúc rảnh mới lấy câu nhân viên trả lời để so
            if go:
                BUSY.add("fill")
        if go:
            pool.submit(real)
        return
    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(one, due))
    real()


def _run(gen: int):
    pl._awake(True)
    pool = ThreadPoolExecutor(WORKERS, thread_name_prefix="pancake-ai")
    try:
        while STATE["gen"] == gen and not STOP.is_set():
            try:
                tick(pool)
                if data()["auto"] and time.time() > STATE["warm"]:
                    _warm(list(data()["auto"]))
            except pk.PancakeError as e:
                STATE["error"] = str(e)
            except Exception as e:  # noqa: BLE001 – 1 vòng lỗi lạ không làm dừng cả buổi chạy thử
                STATE["error"] = f"Lỗi lạ ({type(e).__name__}), app sẽ thử lại"
            STOP.wait(TICK_S)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        pl._awake(False)
        with LOCK:
            if STATE["gen"] == gen:
                STATE["running"] = False
                OWN.release()


def _lookback():
    STATE.update(on_at=time.time())
    STATE["from"] = {p: time.time() - BACK_S for p in data()["auto"]}


def _launch():
    with LOCK:
        if not OWN.acquire():
            raise pk.PancakeError(f"AI đang chạy ở {(OWN.peer() or {}).get('app', 'app kia')}")
        STOP.clear()
        BUSY.clear()
        STATE.update(running=True, error="", until=0.0, since=time.time(), gen=STATE["gen"] + 1)
        for r in data()["rows"]:                                 # mở lại app: lượt đã xem thì thôi
            SEEN[r["pid"], r["cid"]] = max(SEEN.get((r["pid"], r["cid"]), 0), r["t"])
        _lookback()
        if data()["auto"]:
            _warm(list(data()["auto"]))
        threading.Thread(target=_run, args=(STATE["gen"],), daemon=True, name="pancake-trial").start()


def start(body: dict) -> dict:
    if not claude.ready():
        raise pk.PancakeError("Chưa có khoá Claude – vào Cài đặt, dán vào ô Anthropic (Claude) API key rồi bấm Lưu")
    known = pc._pages()
    want = body.get("pages") if isinstance(body.get("pages"), list) else []
    pages = [p for p in dict.fromkeys(map(str, want)) if p in known] or list(known)
    try:
        cap = max(5, min(int(body.get("cap") or 100), 5000))
    except (TypeError, ValueError):
        raise pk.PancakeError("Mức tiền mỗi ngày phải là số (nghìn đồng)") from None
    with LOCK:
        if STATE["running"]:
            raise pk.PancakeError("Đang chạy thử rồi")
        data().update(on=True, pages=pages, cap=cap, auto=[])
        _save()
        _launch()
    return public(body)


def stop() -> dict:
    STOP.set()
    with LOCK:
        STATE.update(running=False, error="", gen=STATE["gen"] + 1)
        data().update(on=False, auto=[])                         # chạy thử lại sau này không tự gửi nếu chưa bật lại
        _save()
    _idle()
    with LOCK:
        if not STATE["running"]:
            OWN.release()
    return public({})


# ------------------------------------------------------------ hai app trên cùng máy
def yield_() -> dict:
    """KD-TALLC vừa mở và nhận việc: app này ngừng trả lời, giữ nguyên cài đặt. KD-TALLC tắt thì _guard làm tiếp."""
    STATE["yield"] = time.time() + YIELD_S
    STOP.set()
    with LOCK:
        STATE.update(running=False, gen=STATE["gen"] + 1)
    _idle()
    OWN.release()
    return {"ok": True}


def _peer_call(peer: dict, act: str, body: dict) -> dict:
    if not peer["url"].startswith("http://127.0.0.1:"):
        raise pk.PancakeError(f"AI đang chạy ở {peer['app']}, mở app đó để chỉnh")
    req = urllib.request.Request(f"{peer['url']}/api/pancake/chat_trial_{act}", data=json.dumps(body).encode(), method="POST",
                                 headers={"X-Scout": "1", "Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=60) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            msg = str(json.loads(e.read().decode("utf-8"))["error"])
        except (ValueError, KeyError, TypeError):
            msg = f"lỗi {e.code}"
        raise pk.PancakeError(f"{peer['app']}: {msg}") from None
    except (OSError, ValueError):
        raise pk.PancakeError(f"AI đang chạy ở {peer['app']} nhưng app đó chưa trả lời, thử lại") from None


def _old_main() -> str:
    """KD-TALLC: MKT-TALLC bản cũ (chưa biết nhường việc) đang mở thì không được chạy AI, kẻo khách nhận tin đúp."""
    from . import __version__, updates, web
    if not edition.KD or updates.is_dev():
        return ""
    url = web.find_running(ids=("MKT-TALLC", "ProductScout"))
    if not url:
        return ""
    try:
        with urllib.request.urlopen(url + "/api/ping", timeout=3) as r:
            v = str(json.loads(r.read().decode()).get("version") or "")
    except (OSError, ValueError):
        return ""
    if (updates.parse(v) or (0,)) < updates.parse(__version__):
        return f"MKT-TALLC bản cũ ({v}) đang mở nên AI chưa chạy ở đây, để khách không nhận tin đúp. Cập nhật MKT-TALLC lên bản mới hoặc thoát hẳn app đó"
    return ""


def guard_step():
    """Đang bật mà chưa app nào chạy → app này chạy. KD-TALLC được ưu tiên: đang có MKT-TALLC chạy thì nhận việc về."""
    from .config import sync_env
    sync_env()
    if STATE["running"] or not data()["on"] or not claude.ready() or time.time() < STATE["yield"]:
        return
    old = _old_main()
    if old:
        STATE["error"] = old
        return
    peer = OWN.peer()
    if peer:
        if not edition.KD or peer["app"] != "MKT-TALLC":
            return
        _peer_call(peer, "yield", {})
    resume()


def start_guard():
    def loop():
        for _ in range(60):                                      # chờ cổng của app mở xong để ghi đúng địa chỉ
            if applock.URL["v"]:
                break
            time.sleep(.5)
        while True:
            try:
                guard_step()
            except pk.PancakeError as e:
                STATE["error"] = str(e)
            except Exception as e:  # noqa: BLE001 – vòng canh không được chết
                print("Canh AI trực Page:", type(e).__name__)
            time.sleep(GUARD_S)
    threading.Thread(target=loop, daemon=True, name="pancake-guard").start()


def resume():
    """Mở lại app: đang bật chạy thử thì chạy tiếp (tin mới từ lúc mở; Page tự trả lời thì cả khách đang chờ trong BACK_S)."""
    from .config import load_dotenv
    load_dotenv()                                                # lúc app vừa mở, khoá Claude trong .env chưa được nạp
    with LOCK:
        if data()["on"] and not STATE["running"] and claude.ready() and time.time() >= STATE["yield"]:
            _launch()


def mark(rid: str, v: str) -> dict:
    if v not in ("", "ok", "bad"):
        raise pk.PancakeError("Không hiểu cách chấm này")
    with LOCK:
        r = next((r for r in data()["rows"] if r["id"] == rid), None)
        if not r:
            raise pk.PancakeError("Dòng này không còn")
        r["mark"] = v
        _save()
    return public({})


def _need(r: dict) -> bool:
    """Người cần xem: AI chuyển người, hoặc Page tự trả lời mà AI giữ lại không gửi."""
    return not r["real"] and (r["act"] == "human" or bool(r.get("pic_err")) or bool(r.get("hold")) and "lượt sau" not in r["hold"])


def _names(ids: list) -> list[str]:
    try:
        known = pc._pages()
    except pk.PancakeError:
        known = {}
    return [(known.get(p) or {}).get("name") or p for p in ids]


def public(body: dict) -> dict:
    if not STATE["running"] and data()["on"] and not _old_main():                                # đang bật mà không chạy (vd mới dán khoá Claude) → chạy lại
        try:
            resume()
        except pk.PancakeError as e:                             # app kia vừa nhận việc
            STATE["error"] = str(e)
    with LOCK:
        d = data()
        rows = d["rows"]
        kind = str(body.get("kind") or "all")
        show = [r for r in reversed(rows) if kind == "all" or r["act"] == kind or r["mark"] == kind or (kind == "sent" and r.get("sent")) or (kind == "order" and r.get("order")) or (kind == "need" and _need(r)) or (kind == "todo" and not r["mark"])]
        ok, bad = (sum(r["mark"] == k for r in rows) for k in ("ok", "bad"))
        secs = sorted(r["sec"] for r in rows[-100:])
        took = sorted(r["took"] for r in rows[-100:] if r.get("took"))
        return {"running": STATE["running"], "host": edition.app_id(), "error": STATE["error"], "key": claude.ready(), "pages": len(d["pages"]), "cap": d["cap"],
                "auto": _names(d["auto"]), "auto_ids": d["auto"], "off": STATE["off"], "sent": sum(bool(r.get("sent")) for r in rows), "taught": bool(pl.load()["book"]), "turns": d["turns"], "ok": ok, "bad": bad, "counts": {"all": len(rows), **{a: sum(r["act"] == a for r in rows) for a in ACTS},
                           "sent": sum(bool(r.get("sent")) for r in rows), "order": sum(bool(r.get("order")) for r in rows), "need": sum(map(_need, rows))},
                "vnd": round(d["usd"] * VND), "today": round(d["days"].get(f"{now_vn():%Y-%m-%d}", 0) * VND), "each": round(d["usd"] * VND / d["turns"]) if d["turns"] else 0,
                "sec": secs[len(secs) // 2] if secs else 0, "took": took[len(took) // 2] if took else 0, "total": len(show),
                "rows": [{k: r.get(k, "") for k in ("id", "pid", "cid", "page", "at", "act", "chat", "text", "why", "warn", "tag", "real", "sec", "staff", "mark", "order", "sent", "hold", "whole", "pics", "pic_err", "kind", "tagged", "tag_err", "took", "keep")} for r in show[:150]]}


def api(act: str, body: dict) -> dict:
    if act == "tags":
        return tg.settings(body)
    if act == "yield":
        return yield_()
    peer = OWN.peer()
    if peer:                                                     # AI đang chạy ở app kia → xem, bật, tắt ngay trên app đó
        return _peer_call(peer, act, body)
    if act in ("start", "auto") and body.get("on", True):
        old = _old_main()
        if old:
            raise pk.PancakeError(old)
    if act == "start":
        return start(body)
    if act == "stop":
        return stop()
    if act == "auto":
        return auto(body)
    if act == "mark":
        mark(str(body.get("id") or ""), str(body.get("mark") or ""))
    return public(body)
