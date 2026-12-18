import pytest
from scout.facebook.browser import BrowserWorker, BrowserError, APP_ERR_RE
from scout.facebook.poster import PERM_RE


def _bw(tokens):
    bw = BrowserWorker.__new__(BrowserWorker)
    bw._page_tokens = lambda page, pid, tok: iter(tokens)
    return bw


def test_tries_next_token_on_app_error():
    tried = []

    def start(tok):
        tried.append(tok)
        if tok != "good":
            raise BrowserError("Facebook từ chối: Error loading application")
        return {"video_id": "1"}
    tok, res = _bw(["stale", "other", "good", "never"])._with_tokens(None, "p", "", start, "đăng bài")
    assert tok == "good" and res["video_id"] == "1" and tried == ["stale", "other", "good"]


def test_other_errors_stop_immediately():
    def start(tok):
        raise BrowserError("Facebook từ chối: video quá dài")
    with pytest.raises(BrowserError, match="quá dài"):
        _bw(["a", "b"])._with_tokens(None, "p", "", start, "x")


def test_all_fail_reports_count():
    def start(tok):
        raise BrowserError("Facebook từ chối: Error loading application")
    with pytest.raises(BrowserError, match="2 mã quyền"):
        _bw(["a", "b"])._with_tokens(None, "p", "", start, "x")


def test_patterns():
    for m in ["Error loading application", "(#10) Permission Denied", "Invalid OAuth access token"]:
        assert APP_ERR_RE.search(m) and PERM_RE.search(m)


def test_working_token_remembered_per_page():
    bw = BrowserWorker.__new__(BrowserWorker)
    bw._with_tokens  # noqa: B018
    bw.__dict__["_tok_cache"] = {}
    gen_calls = []

    def fake_tokens(page, pid, tok):
        gen_calls.append(pid)
        hit = bw._tok_cache.get(pid)
        if hit:
            yield hit[0]
        yield "good"
    bw._page_tokens = fake_tokens
    bw._with_tokens(None, "P", "", lambda t: 1, "x")
    assert bw._tok_cache["P"][0] == "good"


INVALID = ("Facebook từ chối đọc tin nhắn: Error validating access token: The session has been invalidated because the "
           "user changed their password or Facebook has changed the session for security reasons.")


def test_invalidated_saved_token_tries_fresh_token():
    tried = []

    def start(tok):
        tried.append(tok)
        if tok == "saved":
            raise BrowserError(INVALID)
        return {"data": []}
    tok, _ = _bw(["saved", "fresh"])._with_tokens(None, "p", "saved", start, "đọc tin nhắn")
    assert tok == "fresh" and tried == ["saved", "fresh"]


def test_invalidated_everywhere_asks_relogin():
    def start(tok):
        raise BrowserError(INVALID)
    with pytest.raises(BrowserError, match="Đăng nhập lại"):
        _bw(["saved"])._with_tokens(None, "p", "saved", start, "đọc tin nhắn")
