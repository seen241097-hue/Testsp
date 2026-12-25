"""Báo cáo quảng cáo gộp theo MÃ SẢN PHẨM (TT01, TDC08…) hoặc theo NHÓM người dùng tự đặt: số khách tiềm năng + số tiền đã chi trong khoảng ngày đã chọn.

Chỉ đọc số liệu. Mã lấy từ tên chiến dịch; tên chiến dịch không có mã (hoặc có nhiều mã) thì lấy từ tên nhóm QC, rồi tên QC.
"""
from __future__ import annotations

import io
import re
from datetime import date

from ..util import now_vn
from . import service as ads

# TT01, TDC08, TDCM21… (chữ liền số, có thể cách nhau 1 dấu cách / gạch)
CODE_RE = re.compile(r"(?<![^\W_])([A-Z]{2,5})[ -]?(\d{2,3})(?![\d.,/%]|[^\W_])", re.I)
NOT_CODE = {"BM", "DN", "CBO", "ABO", "QC", "TKQC", "TK", "VIA", "CP", "VN", "NGAY", "THANG", "TUOI", "TEST", "NHOM", "CAMP", "AD",
            "ADS", "LAL", "NAM", "NU", "TU", "SALE", "VIDEO", "VD", "KH", "CD", "MAX", "MIN"}
LANDING_RE = re.compile(r"landing|(?<![^\W_])(ldp|lp)(?![^\W_])", re.I)
METRICS = {"auto": "Tự động", "messages": "Tin nhắn", "leads": "Đăng ký / để lại thông tin", "purchases": "Lượt mua"}
STATE: dict = {"last": None}


def codes(text: str) -> list[str]:
    out = []
    for m in CODE_RE.finditer(text or ""):
        c = (m.group(1) + m.group(2)).upper()
        if m.group(1).upper() not in NOT_CODE and c not in out:
            out.append(c)
    return out


def label(row: dict) -> tuple[str, bool]:
    """(tên dòng trong báo cáo, có nhận ra mã không)."""
    names = [row.get("campaign_name") or "", row.get("adset_name") or "", row.get("ad_name") or ""]
    found = [codes(n) for n in names]
    pick = next((c[0] for c in found if len(c) == 1), None) or next((c[0] for c in found if c), None)
    land = bool(LANDING_RE.search(" ".join(names[:2])))
    if not pick:
        return names[0] or "(không tên)", False
    return pick + (" landingpage" if land else ""), True


def potential(row: dict, metric: str) -> int:
    """Số khách tiềm năng. auto: chiến dịch landing page → lượt đăng ký; còn lại → tin nhắn, không có tin nhắn thì lượt đăng ký."""
    msg, lead = int(row.get("messages") or 0), max(int(row.get("registrations") or 0), int(row.get("leads") or 0))
    if metric == "messages":
        return msg
    if metric == "leads":
        return lead
    if metric == "purchases":
        return int(row.get("purchases") or 0)
    land = LANDING_RE.search(f"{row.get('campaign_name') or ''} {row.get('adset_name') or ''}")
    return (lead or msg) if land else (msg or lead)


def group_of(row: dict, groups: list[dict]) -> str:
    """Mỗi chiến dịch chỉ tính vào 1 nhóm: nhóm được tick chọn trước, rồi nhóm theo chữ trong tên."""
    for g in groups:
        if str(row.get("campaign_id") or "") in (g.get("ids") or []):
            return g["name"]
    r = {"campaign_name": row.get("campaign_name")}
    return next((g["name"] for g in groups if ads._match(r, g.get("kw") or [])), "")


def build(accounts: list[dict], since: str, until: str, metric: str = "auto", by: str = "code") -> dict:
    """accounts: [{id, name, currency}]"""
    d0, d1 = sorted((date.fromisoformat(since), date.fromisoformat(until)))
    if (d1 - d0).days > 92:
        raise ValueError("Chọn tối đa 93 ngày")
    if not accounts:
        raise ValueError("Chọn tài khoản quảng cáo trước")
    cur = {str(a.get("currency") or "VND") for a in accounts}
    if len(cur) > 1:
        raise ValueError("Các tài khoản dùng loại tiền khác nhau (" + ", ".join(sorted(cur)) + ") nên không cộng chung được, chọn từng tài khoản")
    metric = metric if metric in METRICS else "auto"
    by = by if by in ("code", "group") else "code"
    mine = ads.load().get("groups") or [] if by == "group" else []
    if by == "group" and not mine:
        raise ValueError("Chưa có nhóm nào. Ở tab Chiến dịch, tick chọn các camp rồi bấm \"Đặt tên nhóm\"")
    groups: dict[str, dict] = {}
    rest = {"camps": set(), "leads": 0, "spend": 0.0}          # camp chưa vào nhóm nào
    detail: dict[tuple, dict] = {}
    stale = []
    for a in accounts:
        rows, old = ads.ad_rows(a["id"], d0.isoformat(), d1.isoformat())
        if old:
            stale.append(f"{a.get('name') or a['id']}: số lúc {old}")
        for r in rows:
            n = potential(r, metric)
            if not n and not r["spend"]:
                continue
            name, ok = (group_of(r, mine), True) if by == "group" else label(r)
            if not name:
                rest["camps"].add((a["id"], r.get("campaign_id")))
                rest["leads"] += n
                rest["spend"] += r["spend"]
                continue
            for box, key, base in ((groups, name, {"code": name, "ok": ok}),
                                   (detail, (a["id"], r.get("campaign_id"), name),
                                    {"code": name, "campaign": r.get("campaign_name") or "", "account": a.get("name") or a["id"]})):
                g = box.setdefault(key, {**base, "leads": 0, "spend": 0.0})
                g["leads"] += n
                g["spend"] += r["spend"]

    def order(x):
        return not x.get("ok", True), -x["spend"], x["code"]
    rows = sorted(groups.values(), key=order)
    out = {"rows": rows, "detail": sorted(detail.values(), key=lambda x: (x["code"], -x["spend"])), "since": d0.isoformat(),
           "until": d1.isoformat(), "metric": metric, "by": by, "rest": {**rest, "camps": len(rest["camps"])}, "currency": cur.pop(), "at": f"{now_vn():%H:%M %d/%m/%Y}", "stale": stale,
           "accounts": [a.get("name") or a["id"] for a in accounts],
           "total": {"leads": sum(r["leads"] for r in rows), "spend": sum(r["spend"] for r in rows)}}
    STATE["last"] = out
    return out


def export_xlsx() -> tuple[bytes, str]:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    d = STATE["last"]
    if not d:
        raise ValueError("Bấm Xem báo cáo trước rồi mới tải file")
    wb = Workbook()
    first = "Nhóm" if d["by"] == "group" else "Mã sản phẩm"
    ws = wb.active
    ws.title = "Theo nhom" if d["by"] == "group" else "Theo ma SP"
    fmt = '#,##0" đ"' if d["currency"] == "VND" else "#,##0.00"
    side = Side(style="thin", color="999999")
    border = Border(left=side, right=side, top=side, bottom=side)

    def fill(sheet, head, rows, money_col, widths, center=True):
        for i, vals in enumerate([head, *rows], 1):
            for j, v in enumerate(vals, 1):
                c = sheet.cell(row=i, column=j)
                c.value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", v) if isinstance(v, str) else v
                if isinstance(v, str):
                    c.data_type = "s"                 # tên bắt đầu bằng "=" không bị hiểu là công thức
                c.border = border
                if center or i == 1:
                    c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=i == 1)
                if i == 1:
                    c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="00FF00")
                elif j == money_col:
                    c.number_format = fmt
        for col, w in zip("ABCDE", widths):
            sheet.column_dimensions[col].width = w
        sheet.freeze_panes = "A2"

    def amt(v):
        return round(v) if d["currency"] == "VND" else round(v, 2)
    fill(ws, [first, "Số KH tiềm năng", "Số $ đã chi tiêu"], [[r["code"], r["leads"], amt(r["spend"])] for r in d["rows"]], 3, (30, 18, 20))
    n = len(d["rows"]) + 2
    for j, v in enumerate(["Tổng", d["total"]["leads"], amt(d["total"]["spend"])], 1):
        c = ws.cell(row=n, column=j, value=v)
        c.font, c.alignment, c.border = Font(bold=True), Alignment(horizontal="center"), border
    ws.cell(row=n, column=3).number_format = fmt
    vn = "/".join(reversed(d["since"].split("-"))), "/".join(reversed(d["until"].split("-")))
    ws.cell(row=n + 2, column=1, value=f"Số liệu ngày {vn[0]}" + (f" đến {vn[1]}" if vn[0] != vn[1] else "") + f", lấy lúc {d['at']}")
    ws2 = wb.create_sheet("Chi tiet")
    fill(ws2, [first, "Chiến dịch", "Tài khoản QC", "Số KH tiềm năng", "Số $ đã chi tiêu"],
         [[r["code"], r["campaign"], r["account"], r["leads"], amt(r["spend"])] for r in d["detail"]], 5, (26, 60, 30, 18, 20), center=False)
    out = io.BytesIO()
    wb.save(out)
    span = d["since"] + (f"_den_{d['until']}" if d["until"] != d["since"] else "")
    return out.getvalue(), f"qc_theo_{'nhom' if d['by'] == 'group' else 'ma'}_{span}_luc_{now_vn():%Hh%M}.xlsx"
