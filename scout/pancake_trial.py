"""Chạy thử AI trực Page: mỗi tin mới của khách, AI chọn để bot / tự trả lời / cần người. CHỈ GHI LẠI, không gửi tin, không gắn thẻ.

- Chờ SETTLE_S giây sau tin cuối của khách để Botcake trả lời và khách nhắn hết ý, rồi mới hỏi AI (Claude Haiku) đúng 1 lần cho lượt đó.
- Sau đó lấy câu nhân viên trả lời thật để người quản lý so sánh, chấm đúng/sai.
- File pancake_chay_thu.json chỉ giữ nội dung đã che SĐT, địa chỉ; không giữ tên khách.
"""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import claude, pancake as pk, pancake_chat as pc, pancake_learn as pl, pancake_products as pp
from .paths import data_dir
from .util import fmt_vn, now_vn

SETTLE_S = 25
TICK_S = 10
STAFF_S = 2 * 3600           # nhân viên vừa chat trong 2 giờ → khi chạy thật AI không chen vào
REAL_S = 24 * 3600           # chờ câu trả lời thật của nhân viên tối đa 24 giờ
PAUSE_S = 300                # khoá sai, hết tiền → nghỉ rồi thử lại
KEEP = 1500
VND = 26300                  # 1 USD, tạm tính
ACTS = ("bot", "reply", "human")
LOCK = threading.RLock()
STOP = threading.Event()
STATE = {"running": False, "error": "", "until": 0.0, "since": 0.0, "gen": 0}
SEEN: dict[tuple, float] = {}
TRIED: dict[tuple, int] = {}
DATA: dict = {}


def _file():
    return data_dir() / "pancake_chay_thu.json"


def _blank() -> dict:
    return {"on": False, "pages": [], "cap": 100, "days": {}, "rows": [], "usd": 0.0, "turns": 0}


def data() -> dict:
    with LOCK:
        if not DATA:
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


def reset():
    STOP.set()
    with LOCK:
        STATE.update(running=False, error="", until=0.0, since=0.0, gen=STATE["gen"] + 1)
        SEEN.clear()
        TRIED.clear()
        DATA.clear()


# ------------------------------------------------------------ một lượt khách hỏi
def _who(m: dict) -> str:
    if not m["me"]:
        return "Khách"
    return "Nhân viên" if m["who"] and pk.norm(m["who"]) != "botcake" else "Bot"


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


def judge(pid: str, cid: str) -> bool:
    """Hỏi AI 1 lượt rồi ghi lại. False = chưa tới lúc hoặc không có tin mới."""
    key = (pid, cid)
    p = pc._page(pid)
    pl._pace(pid)
    see, real, at = split(pc.messages(pid, cid))
    if at <= max(SEEN.get(key, 0), STATE["since"]):
        SEEN[key] = max(at, _asked(pc._conv(pid, cid)), SEEN.get(key, 0))                    # khách chỉ bấm/xem, không có tin mới
        return False
    if time.time() - at < SETTLE_S:
        return False
    m, c, names = pc.meta(pid, p["auth"]), pc._conv(pid, cid), pc._names(pid)
    t0 = time.time()
    seen, usd = pp.notes(pid, m["quick"], see)
    with LOCK:                                                   # tiền xem ảnh tính ngay, kể cả khi bước sau lỗi
        _spend(usd)
    a = pc.compose(pid, c["page"], c["name"], [_line(x, seen) for x in see], m, [names[t]["name"] for t in c["tags"] if t in names], triage=True)
    row = {"id": f"{pid}|{cid}|{at:.0f}", "pid": pid, "cid": cid, "page": c["page"], "t": at, "at": fmt_vn(now_vn()), "act": a["action"],
           "chat": [pl.mask(_line(x, seen))[:400] for x in see[-6:]], "text": pl.mask(a["text"])[:1500], "why": pl.mask(a["why"])[:300], "warn": a["warn"],
           "tag": (a["tag"] or {}).get("name", ""), "real": _real(real), "sec": round(time.time() - t0, 1), "usd": a["usd"] + usd, "mark": "",
           "staff": any(_who(x) == "Nhân viên" and at - x["at"] < STAFF_S for x in see)}
    with LOCK:
        d = data()
        SEEN[key] = at
        TRIED.pop(key, None)
        d["rows"] = [*d["rows"], row][-KEEP:]
        d["turns"] += 1
        _spend(a["usd"])
        _save()
    return True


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
        msgs = pc.messages(pid, cid)
        for r in rows:
            end = min((m["at"] for m in msgs if not m["me"] and m["at"] > r["t"] + 1), default=float("inf"))
            got = [m for m in msgs if r["t"] < m["at"] < end and _who(m) == "Nhân viên" and (m["text"] or m["att"])]
            with LOCK:
                r.update(chk=up, real=_real(got) if got else "")
    if todo:
        _save()


# ------------------------------------------------------------ vòng chạy
def _asked(c: dict) -> float:
    """Giờ khách nhắn gần nhất theo danh sách hội thoại."""
    return c["last_cus"] or (c["at"] if c["wait"] else 0.0)


def _over() -> bool:
    d = data()
    return d["days"].get(f"{now_vn():%Y-%m-%d}", 0) * VND >= d["cap"] * 1000


def tick():
    from .assistant import AssistantError
    now = time.time()
    if now < STATE["until"]:
        return
    if _over():
        STATE.update(error=f"Hôm nay đã dùng hết mức {data()['cap']}.000đ, mai chạy tiếp hoặc tăng mức tiền rồi bấm chạy lại", until=now + 60)
        return
    pages = set(data()["pages"])
    pc.refresh(only=pages)
    with LOCK:
        due = [(c["pid"], c["cid"]) for p in pages for c in (pc.CONVS.get(p) or {}).values()
               if max(SEEN.get((c["pid"], c["cid"]), 0), STATE["since"]) < _asked(c) <= now - SETTLE_S]

    def one(k):
        if STOP.is_set() or time.time() < STATE["until"] or _over():
            return
        try:
            judge(*k)
        except (AssistantError, pk.PancakeError) as e:
            stuck = next((s for x, s in (("Khoá Claude", PAUSE_S), ("hết tiền", PAUSE_S), ("quá tải", 60)) if x in str(e)), 0)
            with LOCK:
                STATE["error"] = str(e)
                if stuck:                                        # lỗi chung của AI: nghỉ, không tính là lỗi của đoạn này
                    STATE["until"] = time.time() + stuck
                    return
                TRIED[k] = TRIED.get(k, 0) + 1
                if TRIED[k] >= 3:                                # 1 đoạn lỗi mãi → bỏ qua, khỏi tốn tiền hỏi lại
                    SEEN[k] = _asked(pc._conv(*k))
                    TRIED.pop(k, None)
        else:
            STATE["error"] = ""
    with ThreadPoolExecutor(4) as ex:
        list(ex.map(one, due))
    try:
        fill()
    except pk.PancakeError as e:
        STATE["error"] = str(e)


def _run(gen: int):
    pl._awake(True)
    try:
        while STATE["gen"] == gen and not STOP.is_set():
            try:
                tick()
            except pk.PancakeError as e:
                STATE["error"] = str(e)
            except Exception as e:  # noqa: BLE001 – 1 vòng lỗi lạ không làm dừng cả buổi chạy thử
                STATE["error"] = f"Lỗi lạ ({type(e).__name__}), app sẽ thử lại"
            STOP.wait(TICK_S)
    finally:
        pl._awake(False)
        with LOCK:
            if STATE["gen"] == gen:
                STATE["running"] = False


def _launch():
    with LOCK:
        STOP.clear()
        STATE.update(running=True, error="", until=0.0, since=time.time(), gen=STATE["gen"] + 1)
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
        data().update(on=True, pages=pages, cap=cap)
        _save()
        _launch()
    return public(body)


def stop() -> dict:
    STOP.set()
    with LOCK:
        STATE.update(running=False, error="", gen=STATE["gen"] + 1)
        data()["on"] = False
        _save()
    return public({})


def resume():
    """Mở lại app: đang bật chạy thử thì chạy tiếp (chỉ tính tin mới từ lúc mở)."""
    with LOCK:
        if data()["on"] and not STATE["running"] and claude.ready():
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


def public(body: dict) -> dict:
    with LOCK:
        d = data()
        rows = d["rows"]
        kind = str(body.get("kind") or "all")
        show = [r for r in reversed(rows) if kind == "all" or r["act"] == kind or r["mark"] == kind or (kind == "todo" and not r["mark"])]
        ok, bad = (sum(r["mark"] == k for r in rows) for k in ("ok", "bad"))
        secs = sorted(r["sec"] for r in rows)
        return {"running": STATE["running"], "error": STATE["error"], "key": claude.ready(), "pages": len(d["pages"]), "cap": d["cap"],
                "taught": bool(pl.load()["book"]), "turns": d["turns"], "ok": ok, "bad": bad, "counts": {"all": len(rows), **{a: sum(r["act"] == a for r in rows) for a in ACTS}},
                "vnd": round(d["usd"] * VND), "today": round(d["days"].get(f"{now_vn():%Y-%m-%d}", 0) * VND), "each": round(d["usd"] * VND / d["turns"]) if d["turns"] else 0,
                "sec": secs[len(secs) // 2] if secs else 0, "total": len(show),
                "rows": [{k: r[k] for k in ("id", "pid", "cid", "page", "at", "act", "chat", "text", "why", "warn", "tag", "real", "sec", "staff", "mark")} for r in show[:150]]}


def api(act: str, body: dict) -> dict:
    if act == "start":
        return start(body)
    if act == "stop":
        return stop()
    if act == "mark":
        mark(str(body.get("id") or ""), str(body.get("mark") or ""))
    return public(body)
