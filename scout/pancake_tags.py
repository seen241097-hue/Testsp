"""Thẻ AI được gắn trong chat Pancake: đúng 3 loại do chủ shop quy định, không dùng thẻ nào khác.

- chot: "Chưa chốt đơn"          – khách muốn mua rõ ràng, hoặc cần người tự tay tư vấn
- don:  "Đơn chưa lên Data"      – đã chốt, đủ số điện thoại + địa chỉ + màu + số lượng
- mkt:  thẻ tên người phụ trách  – việc khó, gấp (khiếu nại, huỷ, đổi trả…)
Tên thẻ mỗi Page viết một kiểu nên so theo chữ không dấu. Tên người phụ trách do người dùng nhập, lưu ở pancake_the.json, không ghi trong mã.
"""
from __future__ import annotations

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor

from . import pancake as pk, pancake_chat as pc
from .paths import data_dir

KINDS = {"chot": "Chưa chốt đơn", "don": "Đơn chưa lên Data", "mkt": "Tên MKT"}
LOCK = threading.RLock()

RULES = """- "tag": chỉ được chọn 1 trong 3 loại dưới đây hoặc để trống, KHÔNG dùng thẻ nào khác dù tài liệu hay cách nhân viên chat có nhắc tới:
  "don" = khách đã chốt mua VÀ đã cho đủ số điện thoại, địa chỉ, màu, số lượng.
  "mkt" = việc khó hoặc gấp phải có người phụ trách xử lý: khiếu nại, huỷ đơn, đổi trả, đơn đang giao có vấn đề, cọc, mua sỉ, khách bực, đòi gặp người.
  "chot" = khách có nhu cầu rõ (nói muốn mua, muốn lấy mẫu nào đó, đang cho thông tin đặt hàng nhưng chưa đủ), hoặc cần nhân viên tự tay tư vấn.
  Để trống = khách mới hỏi giá, hỏi thông tin, chưa tỏ ý mua."""


def _file():
    return data_dir() / "pancake_the.json"


def load() -> dict:
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
        return {"names": [str(x) for x in d.get("names") or []], "mkt": {str(k): str(v) for k, v in (d.get("mkt") or {}).items()}}
    except (OSError, ValueError, AttributeError):
        return {"names": [], "mkt": {}}


def _save(d: dict):
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    tmp.replace(_file())


def flat(s) -> str:
    return re.sub(r"[^a-z0-9]", "", pk.norm(s))


def _people(tags: list[dict], names: list[str]) -> list[dict]:
    """Thẻ tên người: đúng tên đã nhập, có hoặc không có chữ "page" / "mkt" phía trước."""
    want = {flat(n) for n in names if flat(n)}
    return [t for t in tags if t["name"] and re.sub(r"^(page|mkt)", "", flat(t["name"])) in {re.sub(r"^(page|mkt)", "", w) for w in want}]


def find(pid: str, kind: str, tags: list[dict]) -> dict | None:
    """Thẻ thật của Page ứng với loại thẻ; không có hoặc không chắc (nhiều tên người) thì None."""
    if kind == "chot":
        got = [t for t in tags if flat(t["name"]) == "chuachotdon"] or [t for t in tags if "chuachot" in flat(t["name"])]
        return got[0] if got else None
    if kind == "don":
        return next((t for t in tags if "chualen" in flat(t["name"]) and "data" in flat(t["name"])), None)
    if kind == "mkt":
        d = load()
        own = d["mkt"].get(pid)
        if own:
            return next((t for t in tags if t["name"] == own), None)
        got = _people(tags, d["names"])
        return got[0] if len(got) == 1 else None
    return None


def choose(kind, act: str, lock: bool, order: dict | None) -> str:
    """Loại thẻ cuối cùng: AI chọn, app chỉnh lại theo quy định."""
    kind = str(kind or "").strip().lower()
    kind = kind if kind in KINDS else ""
    if kind == "don" and (not order or order["missing"]):        # chưa đủ thông tin thì chưa phải đơn
        kind = "chot"
    if act == "human" and kind != "don":                         # để cho người: việc khó → tên MKT, còn lại → cần tư vấn tay
        kind = "mkt" if lock else kind or "chot"
    return kind


def needed(kind: str, tag: dict | None, has: list[str]) -> bool:
    """Có cần gắn thêm không: đang có rồi thì thôi; khách đã lên đơn / nhận hàng thì không gắn lại "Chưa chốt đơn"."""
    if not tag or pk.norm(tag["name"]) in {pk.norm(x) for x in has}:
        return False
    return not (kind == "chot" and any("data" in flat(x) or "danhanhang" in flat(x) for x in has))


# ------------------------------------------------------------ cài đặt trên màn hình
def settings(body: dict) -> dict:
    """Lưu tên MKT / thẻ riêng của Page (nếu có gửi lên) rồi trả tình trạng thẻ của các Page được hỏi."""
    with LOCK:
        d = load()
        if isinstance(body.get("names"), str):
            d["names"] = list(dict.fromkeys(x.strip()[:60] for x in re.split(r"[,;\n]", body["names"]) if flat(x)))[:60]
            _save(d)
        if isinstance(body.get("mkt"), dict):
            for k, v in body["mkt"].items():
                d["mkt"].pop(str(k), None)
                if v:
                    d["mkt"][str(k)] = str(v)[:200]
            _save(d)
    pages = pc._pages()
    want = [p for p in map(str, body.get("pages") or []) if p in pages]

    def one(pid):
        row = {"id": pid, "name": pages[pid]["name"], "error": "", "tags": [], "own": d["mkt"].get(pid, "")}
        try:
            tags = pc.meta(pid, pages[pid]["auth"])["tags"]
            row.update({k: (find(pid, k, tags) or {}).get("name", "") for k in KINDS}, tags=[t["name"] for t in tags if t["name"]])
        except pk.PancakeError as e:
            row["error"] = str(e)
        return row
    with ThreadPoolExecutor(6) as ex:
        return {"names": ", ".join(d["names"]), "pages": list(ex.map(one, want))}
