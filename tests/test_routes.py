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
