"""Nơi ghi kết quả: Google Sheets (chính), file Excel cục bộ (chạy thử), bộ nhớ (kiểm thử)."""
from __future__ import annotations

import copy
import os
import re
from datetime import datetime
from pathlib import Path

from .merge import Formula, Link
from .schema import ALL_TABS, STATUS_COLORS, TAB_ORDER, Tab

DANGEROUS_PREFIX = ("=", "+", "-", "@")
HYPERLINK_RE = re.compile(r'^=HYPERLINK\("((?:[^"]|"")*)"\s*[,;]\s*"((?:[^"]|"")*)"\)$', re.I)
LOOKS_PARSED = re.compile(r"[\d\s.,:/\-+%]+")
DT_RE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")
NUM_FORMATS = {
    "vnd": '#,##0" ₫"', "cny": '#,##0.00" ¥"', "pct": "0.0%", "int": "#,##0", "num": "#,##0.##",
    "datetime": "yyyy-mm-dd hh:mm",
}


def _q(s: str) -> str:
    return str(s).replace('"', '""')


class MemoryBackend:
    """Mô phỏng một bảng tính trong bộ nhớ – dùng cho kiểm thử."""
    shared = True

    def __init__(self):
        self.tabs: dict[str, tuple[list, list]] = {}

    def read(self, name):
        h, r = self.tabs.get(name, ([], []))
        return list(h), copy.deepcopy(r)

    def write(self, tab: Tab, headers, rows):
        self.tabs[tab.name] = (list(headers), copy.deepcopy(rows))

    def finalize(self):
        pass

    def location(self):
        return "bộ nhớ"

    def tab_editors(self, name):
        return (getattr(self, "protected", {}) or {}).get(name)

    def protect_tab(self, name, editors):
        self.protected = getattr(self, "protected", {}) or {}
        self.protected[name] = sorted(e.lower() for e in editors)


class XlsxBackend:
    shared = False          # file Excel trên từng máy – lịch sử chỉ lưu trên máy

    def __init__(self, path: str | Path):
        import openpyxl  # noqa: F401
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        from openpyxl import Workbook, load_workbook
        if self.path.exists():
            self.wb = load_workbook(self.path)
        else:
            self.wb = Workbook()
            self.wb.remove(self.wb.active)

    def location(self):
        return str(self.path.resolve())

    def read(self, name):
        if name not in self.wb.sheetnames:
            return [], []
        ws = self.wb[name]
        rows = []
        for row in ws.iter_rows():
            vals = []
            for c in row:
                v = c.value
                if c.hyperlink is not None and c.hyperlink.target:
                    v = Link(c.hyperlink.target, str(c.value or ""))
                elif c.data_type == "f" and isinstance(v, str):
                    v = Formula(v)            # công thức thật do người dùng nhập – giữ nguyên
                vals.append(v)
            rows.append(vals)
        if not rows:
            return [], []
        headers = [str(h) if h is not None else "" for h in rows[0]]
        return headers, rows[1:]

    def write(self, tab: Tab, headers, rows):
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
        if tab.name in self.wb.sheetnames:
            self.wb.remove(self.wb[tab.name])
        ws = self.wb.create_sheet(tab.name)
        ws.append(headers)
        coldef = {c.name: c for c in tab.cols}
        for r_i, row in enumerate(rows, start=2):
            for c_i, v in enumerate(row, start=1):
                cell = ws.cell(row=r_i, column=c_i)
                if isinstance(v, Link):
                    cell.value = v.label or v.url
                    cell.hyperlink = v.url
                    cell.font = Font(color="1155CC", underline="single")
                elif isinstance(v, Formula):
                    cell.value = str(v)
                elif isinstance(v, str) and coldef.get(headers[c_i - 1]) and coldef[headers[c_i - 1]].type == "datetime" \
                        and DT_RE.fullmatch(v):
                    cell.value = datetime.strptime(v, "%Y-%m-%d %H:%M")
                elif isinstance(v, str):
                    cell.value = v
                    cell.data_type = "s"      # chặn chuỗi bắt đầu bằng '=' bị hiểu là công thức
                elif isinstance(v, datetime):
                    cell.value = v.replace(tzinfo=None)
                else:
                    cell.value = v
                col = coldef.get(headers[c_i - 1])
                if col and col.type in NUM_FORMATS:
                    cell.number_format = NUM_FORMATS[col.type]
                if col and col.color and isinstance(v, str) and v in STATUS_COLORS:
                    cell.fill = PatternFill("solid", fgColor=STATUS_COLORS[v].lstrip("#"))
        for c_i, h in enumerate(headers, start=1):
            col = coldef.get(h)
            ws.column_dimensions[get_column_letter(c_i)].width = (col.width if col else 140) / 7
            hc = ws.cell(row=1, column=c_i)
            hc.font = Font(bold=True)
            hc.alignment = Alignment(wrap_text=True, vertical="top")
            if col and col.manual:
                hc.fill = PatternFill("solid", fgColor="FFF2CC")   # cột nhập tay: nền vàng nhạt
            else:
                hc.fill = PatternFill("solid", fgColor="D9E2F3")
        ws.freeze_panes = "B2"
        if headers:
            ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(len(rows) + 1, 1)}"

    def finalize(self):
        order = [n for n in TAB_ORDER if n in self.wb.sheetnames]
        others = [n for n in self.wb.sheetnames if n not in order]
        self.wb._sheets = [self.wb[n] for n in order + others]
        for n in others:
            if n.startswith("_"):
                self.wb[n].sheet_state = "hidden"     # tab hệ thống (lịch sử, khóa)
        self.wb.active = 0
        self.wb.save(self.path)


class GoogleSheetsBackend:
    """Ghi vào Google Sheets qua service account (gspread). Nhiều người có thể ghi chung một file.

    Biến môi trường: GOOGLE_SHEET_ID, GOOGLE_SERVICE_ACCOUNT_FILE (đường dẫn file JSON).
    Nếu không có GOOGLE_SHEET_ID, công cụ sẽ tạo bảng tính mới tên GOOGLE_SHEET_TITLE
    (cần chia sẻ lại cho bạn – xem README).
    """
    shared = True

    def __init__(self, sheet_id: str | None = None, creds_file: str | None = None, client=None):
        if client is None:
            try:
                import gspread
            except ImportError as e:
                raise RuntimeError("Chưa cài gspread. Chạy: pip install -r requirements.txt") from e
            creds_file = creds_file or os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE")
            if creds_file and not Path(creds_file).is_absolute():
                from ..paths import data_dir
                creds_file = str(data_dir() / creds_file)
            if not creds_file or not Path(creds_file).exists():
                raise RuntimeError("Chưa có file service account Google")
            import json as _json

            from ..teamkeys import read_sa_text
            text = read_sa_text(Path(creds_file))                  # file khoá lưu mã hoá DPAPI
            if not text:
                raise RuntimeError("Không đọc được file service account Google trên máy này – chọn lại file ở Cài đặt")
            client = gspread.service_account_from_dict(_json.loads(text))
        self.client = client
        sheet_id = sheet_id or os.environ.get("GOOGLE_SHEET_ID")
        if not sheet_id and not os.environ.get("GOOGLE_SHEET_TITLE"):
            raise RuntimeError("Chưa có link Google Sheets")
        if sheet_id:
            self.ss = client.open_by_key(sheet_id)
        else:
            self.ss = client.create(os.environ.get("GOOGLE_SHEET_TITLE", "Nghiên cứu sản phẩm"))
            share = os.environ.get("GOOGLE_SHARE_WITH_EMAIL")
            if share:
                self.ss.share(share, perm_type="user", role="writer")
        self._written: dict[str, tuple[Tab, int, int]] = {}

    def location(self):
        return f"https://docs.google.com/spreadsheets/d/{self.ss.id}"

    def _ws(self, name, create=False, rows=100, cols=26):
        import gspread
        try:
            return self.ss.worksheet(name)
        except gspread.WorksheetNotFound:
            if not create:
                return None
            return self.ss.add_worksheet(title=name, rows=rows, cols=cols)

    def read(self, name):
        ws = self._ws(name)
        if ws is None:
            return [], []
        values = ws.get(value_render_option="FORMULA", date_time_render_option="FORMATTED_STRING")
        if not values:
            return [], []
        out = []
        for row in values:
            conv = []
            for v in row:
                if isinstance(v, str) and v.startswith("="):
                    m = HYPERLINK_RE.match(v)
                    v = Link(m.group(1).replace('""', '"'), m.group(2).replace('""', '"')) if m else Formula(v)
                conv.append(v)
            out.append(conv)
        headers = [str(h) for h in out[0]]
        return headers, out[1:]

    @staticmethod
    def _cell(v, col=None):
        if v is None:
            return ""
        if isinstance(v, Link):
            # Ghi link dạng chữ: Sheets tự nhận thành link bấm được, không phụ thuộc ngôn ngữ của file
            # (công thức HYPERLINK dùng dấu "," sẽ lỗi #ERROR! ở file đặt ngôn ngữ Tiếng Việt).
            return v.url
        if isinstance(v, Formula):
            return str(v)
        if isinstance(v, datetime):
            return v.strftime("%Y-%m-%d %H:%M")
        if isinstance(v, str) and v.startswith(DANGEROUS_PREFIX):
            return "'" + v                      # chặn chèn công thức từ dữ liệu thu thập
        if isinstance(v, str) and col is not None and col.type == "text" and not col.manual and LOOKS_PARSED.fullmatch(v):
            return "'" + v                      # giữ nguyên dạng chữ (vd "00:05", "3/4") – không để Sheets đổi thành ngày/số
        return v

    def write(self, tab: Tab, headers, rows):
        from gspread.utils import rowcol_to_a1
        n_rows, n_cols = len(rows) + 1, len(headers)
        ws = self._ws(tab.name, create=True, rows=max(n_rows + 50, 100), cols=max(n_cols, 26))
        if ws.row_count < n_rows or ws.col_count < n_cols:
            ws.resize(rows=max(ws.row_count, n_rows + 50), cols=max(ws.col_count, n_cols))
        cols = [{c.name: c for c in tab.cols}.get(h) for h in headers]
        data = [headers] + [[self._cell(v, cols[i]) for i, v in enumerate(r)] for r in rows]
        ws.batch_clear([f"A1:{rowcol_to_a1(ws.row_count, ws.col_count)}"])
        ws.update(values=data, range_name="A1", value_input_option="USER_ENTERED")
        self._written[tab.name] = (tab, n_rows, n_cols)

    # ------------------------------------------------------------ khoá tab (chỉ tài khoản được chỉ định mới sửa)
    PROTECT_DESC = "MKT-TALLC: chỉ máy quản lý được sửa"

    def _sheet_meta(self, sheet_id):
        for s in self.ss.fetch_sheet_metadata().get("sheets", []):
            if s.get("properties", {}).get("sheetId") == sheet_id:
                return s
        return {}

    def tab_editors(self, name) -> list[str] | None:
        """Email được sửa tab (khoá cả tab do app đặt); None = tab chưa khoá."""
        ws = self._ws(name)
        if ws is None:
            return None
        for pr in self._sheet_meta(ws.id).get("protectedRanges", []):
            rng = pr.get("range", {})
            if pr.get("warningOnly") or set(rng) - {"sheetId"}:
                continue                    # chỉ tính khoá thật trên cả tab
            return sorted(e.lower() for e in pr.get("editors", {}).get("users", []))
        return None

    def protect_tab(self, name, editors: list[str]):
        """Khoá cả tab: chỉ các email trong editors (và chủ file Google Sheet) được sửa; ẩn tab cho gọn."""
        ws = self._ws(name, create=True, rows=50, cols=len(editors) + 10)
        meta = self._sheet_meta(ws.id)
        reqs = [{"deleteProtectedRange": {"protectedRangeId": pr["protectedRangeId"]}}
                for pr in meta.get("protectedRanges", []) if pr.get("description") == self.PROTECT_DESC]
        reqs.append({"addProtectedRange": {"protectedRange": {
            "range": {"sheetId": ws.id}, "description": self.PROTECT_DESC, "warningOnly": False,
            "editors": {"users": list(editors)}}}})
        if not meta.get("properties", {}).get("hidden"):
            reqs.append({"updateSheetProperties": {"properties": {"sheetId": ws.id, "hidden": True}, "fields": "hidden"}})
        self.ss.batch_update({"requests": reqs})

    def finalize(self):
        requests = [{"updateSpreadsheetProperties": {
            "properties": {"timeZone": "Asia/Ho_Chi_Minh"}, "fields": "timeZone"}}]
        sheets = {ws.title: ws for ws in self.ss.worksheets()}
        index = 0
        for name in TAB_ORDER:
            if name in sheets:
                requests.append({"updateSheetProperties": {
                    "properties": {"sheetId": sheets[name].id, "index": index}, "fields": "index"}})
                index += 1
        meta = {s["properties"]["sheetId"]: s for s in self.ss.fetch_sheet_metadata()["sheets"]}
        for name, ws in sheets.items():
            # tab hệ thống (lịch sử chung, khóa ghi) – ẩn đi cho gọn; tab đã ẩn thì bỏ qua
            # (tab tài khoản bị khoá: máy nhân viên không có quyền đổi thuộc tính tab đó)
            if name.startswith("_") and not meta.get(ws.id, {}).get("properties", {}).get("hidden"):
                requests.append({"updateSheetProperties": {
                    "properties": {"sheetId": ws.id, "hidden": True}, "fields": "hidden"}})
        for name, (tab, n_rows, n_cols) in self._written.items():
            sid = sheets[name].id
            requests += self._format_requests(sid, tab, n_rows, n_cols, meta.get(sid, {}))
        self.ss.batch_update({"requests": requests})

    def _format_requests(self, sid, tab: Tab, n_rows, n_cols, sheet_meta: dict):
        old_filter = sheet_meta.get("basicFilter", {})
        new_filter = {"range": {"sheetId": sid, "startRowIndex": 0, "endRowIndex": n_rows,
                                "startColumnIndex": 0, "endColumnIndex": n_cols}}
        for k in ("sortSpecs", "filterSpecs"):   # giữ điều kiện lọc/sắp xếp người dùng đã đặt
            if old_filter.get(k):
                new_filter[k] = old_filter[k]
        req = [
            {"updateSheetProperties": {"properties": {"sheetId": sid, "gridProperties": {"frozenRowCount": 1, "frozenColumnCount": 1}},
                                       "fields": "gridProperties.frozenRowCount,gridProperties.frozenColumnCount"}},
            {"setBasicFilter": {"filter": new_filter}},
            {"repeatCell": {"range": {"sheetId": sid, "startRowIndex": 0, "endRowIndex": 1},
                            "cell": {"userEnteredFormat": {"textFormat": {"bold": True}, "wrapStrategy": "WRAP",
                                                           "backgroundColor": _rgb("#d9e2f3")}},
                            "fields": "userEnteredFormat(textFormat,wrapStrategy,backgroundColor)"}},
        ]
        # Chỉ xóa các quy tắc tô màu do công cụ tạo (TEXT_EQ trạng thái), giữ quy tắc của người dùng
        ours = []
        for i, rule in enumerate(sheet_meta.get("conditionalFormats", [])):
            cond = rule.get("booleanRule", {}).get("condition", {})
            vals = [v.get("userEnteredValue") for v in cond.get("values", [])]
            if cond.get("type") == "TEXT_EQ" and len(vals) == 1 and vals[0] in STATUS_COLORS:
                ours.append(i)
        for i in sorted(ours, reverse=True):
            req.append({"deleteConditionalFormatRule": {"sheetId": sid, "index": i}})
        for i, col in enumerate(tab.cols):
            rng = {"sheetId": sid, "startRowIndex": 1, "endRowIndex": max(n_rows, 2), "startColumnIndex": i, "endColumnIndex": i + 1}
            req.append({"updateDimensionProperties": {"range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1},
                                                      "properties": {"pixelSize": col.width}, "fields": "pixelSize"}})
            if col.manual:
                req.append({"repeatCell": {"range": {**rng, "startRowIndex": 0, "endRowIndex": 1},
                                           "cell": {"userEnteredFormat": {"backgroundColor": _rgb("#fff2cc")}},
                                           "fields": "userEnteredFormat.backgroundColor"}})
            if col.type in NUM_FORMATS:
                t = "DATE_TIME" if col.type == "datetime" else ("PERCENT" if col.type == "pct" else "NUMBER")
                req.append({"repeatCell": {"range": rng, "cell": {"userEnteredFormat": {"numberFormat": {"type": t, "pattern": NUM_FORMATS[col.type]}}},
                                           "fields": "userEnteredFormat.numberFormat"}})
            if col.color:
                for value, color in STATUS_COLORS.items():
                    req.append({"addConditionalFormatRule": {"index": 0, "rule": {
                        "ranges": [rng],
                        "booleanRule": {"condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": value}]},
                                        "format": {"backgroundColor": _rgb(color)}}}}})
        return req


def _rgb(hex_color: str) -> dict:
    h = hex_color.lstrip("#")
    return {"red": int(h[0:2], 16) / 255, "green": int(h[2:4], 16) / 255, "blue": int(h[4:6], 16) / 255}


def make_backend(cfg: dict, override: str | None = None):
    kind = (override or cfg.get("sink", {}).get("type", "xlsx")).lower()
    if kind == "google":
        return GoogleSheetsBackend()
    if kind == "memory":
        return MemoryBackend()
    from ..paths import data_dir
    path = Path(cfg.get("sink", {}).get("xlsx_path", "output/ket_qua.xlsx"))
    return XlsxBackend(path if path.is_absolute() else data_dir() / path)


__all__ = ["MemoryBackend", "XlsxBackend", "GoogleSheetsBackend", "make_backend", "ALL_TABS"]
