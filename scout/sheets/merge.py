"""Hợp nhất bản ghi mới vào bảng đã có – không nhân bản dòng, không mất cột nhập tay.

Quy tắc:
- Khóa dòng = cột ID cố định của tab.
- Cột "manual" (nhập tay) và mọi cột lạ do người dùng tự thêm: luôn giữ nguyên.
- Cột tự động: chỉ ghi khi giá trị mới khác rỗng (lấy dữ liệu thất bại không xóa dữ liệu cũ).
- Dòng cũ không có trong lần chạy này: giữ nguyên (không xóa).
- Tab kiểu "append" (NHẬT KÝ): chỉ thêm dòng mới.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .schema import Tab


class Formula(str):
    """Công thức do công cụ tạo ra (không bị chặn như dữ liệu thô)."""


@dataclass(frozen=True)
class Link:
    url: str
    label: str = ""

    def __str__(self):
        return self.url


def is_blank(v) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "")


def _same(a, b) -> bool:
    if is_blank(a) and is_blank(b):
        return True
    a, b = _canon(a), _canon(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 1e-6
    return str(a) == str(b)


def _canon(v):
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M")
    if isinstance(v, Link):
        return v.url
    return v


def merge_table(tab: Tab, old_headers: list[str], old_rows: list[list], records: list[dict]):
    """Trả về (headers, rows, stats)."""
    schema = tab.names
    manual = {c.name for c in tab.cols if c.manual}
    first_only = {c.name for c in tab.cols if c.first}
    extra = [h for h in old_headers if h and h not in schema]          # cột người dùng tự thêm
    headers = schema + extra
    keep_cols = manual | set(extra)

    old: dict[str, dict] = {}
    order: list[str] = []
    orphan_rows: list[dict] = []
    for r in old_rows:
        d = {h: (r[i] if i < len(r) else None) for i, h in enumerate(old_headers) if h}
        key = d.get(tab.id_col)
        if is_blank(key):
            if any(not is_blank(v) for v in d.values()):
                orphan_rows.append(d)     # dòng không có ID (người dùng tự thêm) – giữ lại
            continue
        key = str(key)
        if key in old:                    # dòng trùng ID có sẵn → gộp, ưu tiên dòng đầu
            for h, v in d.items():
                if is_blank(old[key].get(h)) and not is_blank(v):
                    old[key][h] = v
            continue
        old[key] = d
        order.append(key)

    added = updated = unchanged = 0
    for rec in records:
        key = str(rec[tab.id_col])
        if tab.mode == "append" and key in old:
            continue
        prev = old.get(key)
        if prev is None:
            row = {h: None for h in headers}
            for h in schema:
                if h not in manual and not is_blank(rec.get(h)):
                    row[h] = rec[h]
            old[key] = row
            order.append(key)
            added += 1
            continue
        changed = False
        for h in schema:
            if h in keep_cols:
                continue
            nv = rec.get(h)
            if is_blank(nv):
                continue
            if h in first_only and not is_blank(prev.get(h)):
                continue
            if not _same(prev.get(h), nv):
                if h != "Cập nhật lúc":
                    changed = True
                prev[h] = nv
        if changed:
            updated += 1
        else:
            unchanged += 1

    keys = list(order)
    if tab.sort_by:
        def sk(k):
            v = old[k].get(tab.sort_by)
            if tab.sort_text:
                return str(v or "")
            try:
                return float(v)
            except (TypeError, ValueError):
                return float("-inf")
        keys.sort(key=sk, reverse=tab.sort_desc)
    rows = [[old[k].get(h) for h in headers] for k in keys]
    rows += [[d.get(h) for h in headers] for d in orphan_rows]
    return headers, rows, {"added": added, "updated": updated, "unchanged": unchanged, "total": len(rows)}
