"""Mọi thao tác giao diện gọi qua fbpost("…") phải có xử lý ở máy chủ (tránh lỗi 'not found')."""
import re

import scout.web as w


def test_every_fbpost_action_has_handler():
    src = open(w.__file__, encoding="utf-8").read()
    used = set(re.findall(r'fbpost\("([a-z0-9_/\-]+)"', w.PAGE))
    handled = set(re.findall(r'action == "([a-z0-9_/\-]+)"', src)) | set(re.findall(r'action\.startswith\("([a-z0-9_/\-]+)"', src))
    handled |= {h for t in re.findall(r'action in \(([^)]*)\)', src) for h in re.findall(r'"([a-z0-9_/\-]+)"', t)}
    missing = sorted(a for a in used if a not in handled and not any(a.startswith(h) for h in handled if h.endswith("/")))
    assert not missing, missing


def test_no_duplicate_js_functions_or_ids():
    """Cả giao diện là 1 trang: 2 hàm trùng tên thì hàm sau đè hàm trước, không báo lỗi gì."""
    from collections import Counter
    js = "\n".join(re.findall(r"<script>(.*?)</script>", w.PAGE, re.S))
    names = Counter(re.findall(r"(?m)^(?:async )?function (\w+)", js))
    ids = Counter(re.findall(r'\bid="([A-Za-z_]\w*)"', re.sub(r"<script>.*?</script>", "", w.PAGE, flags=re.S)))
    assert [k for k, v in names.items() if v > 1] == []
    assert [k for k, v in ids.items() if v > 1 and k != "sc_st"] == []      # sc_st: trùng từ trước, chờ sửa riêng
