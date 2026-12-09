"""OPS-T19 unit tests: the browser smoke against a fake Playwright page (no browser, no network)."""
from types import SimpleNamespace

import pytest

import dashboard_smoke as ds

BASE = "https://d111.cloudfront.net/"
PDF = "https://d111.cloudfront.net/resume/s/jobicy.42/g2.pdf?Signature=x"


class FakeLocator:
    def __init__(self, page, selector):
        self.page, self.selector = page, selector

    def fill(self, value):
        self.page.filled[self.selector] = value

    def click(self):
        self.page.url = BASE

    def inner_text(self, timeout=None):
        return self.page.texts.get(self.page.url, "Froop")

    def get_attribute(self, name, timeout=None):
        return self.page.pdf_href


class FakePage:
    """Records what the smoke did; `on_goto` lets a test raise events while a screen loads."""

    def __init__(self):
        self.url, self.visits, self.filled, self.handlers = None, [], {}, {}
        self.texts, self.pdf_href, self.on_goto = {}, PDF, {}
        self.pdf_reply = SimpleNamespace(status=200, body=lambda: b"%PDF-1.5 ...")
        self.request = SimpleNamespace(get=lambda url, timeout=None: self.pdf_reply)

    def on(self, event, handler):
        self.handlers.setdefault(event, []).append(handler)

    def emit(self, event, value):
        for handler in self.handlers.get(event, []):
            handler(value)

    def goto(self, url, wait_until=None, timeout=None):
        self.url = url
        self.visits.append(url.split("#", 1)[1] if "#" in url else "")
        for event, value in self.on_goto.get(self.visits[-1], []):
            self.emit(event, value)

    def wait_for_url(self, pattern, timeout=None):
        assert self.url.startswith(BASE)

    def wait_for_load_state(self, state, timeout=None):
        pass

    def locator(self, selector):
        return FakeLocator(self, selector)

    def get_by_role(self, role, name):
        assert (role, name) == ("link", ds.PDF_LINK)
        return FakeLocator(self, "pdf")


def test_ops_t19_criterion_1_signs_in_opens_every_screen_and_follows_the_pdf_link():
    page = FakePage()
    result = ds.browse(page, BASE, "student@example.com", "pw", "jobicy.42")
    assert page.visits == ["", "/resume", "/sources", "/matches", "/settings", "/matches/jobicy.42"]
    assert page.filled == {"input[name=username]:visible": "student@example.com",
                           "input[name=password]:visible": "pw"}
    assert result.startswith("5 screens (Resume, Sources, Matches, Settings, Match)")
    assert "example.com" not in result and "pw" not in result


@pytest.mark.parametrize("event,value,reported", [
    ("console", SimpleNamespace(type="error"), "console error"),
    ("pageerror", Exception("boom"), "uncaught page error"),
    ("requestfailed", SimpleNamespace(url="https://abc.execute-api.us-east-1.amazonaws.com/sources"),
     "failed request abc/sources"),
    ("response", SimpleNamespace(status=500, url="https://abc.execute-api.us-east-1.amazonaws.com/sources?x=1"),
     "HTTP 500 abc/sources"),
])
def test_ops_t19_criterion_2_any_console_error_or_failed_request_fails(event, value, reported):
    page = FakePage()
    page.on_goto["/sources"] = [(event, value)]
    with pytest.raises(ds.BrowserSmokeFailed) as err:
        ds.browse(page, BASE, "u", "p", "jobicy.42")
    assert str(err.value) == f"the Sources screen: {reported}"
    assert "?x=1" not in str(err.value)


def test_ops_t19_criterion_2_warnings_and_successful_responses_pass():
    page = FakePage()
    page.on_goto["/matches"] = [("console", SimpleNamespace(type="warning")),
                                ("response", SimpleNamespace(status=204, url=BASE))]
    assert ds.browse(page, BASE, "u", "p", "jobicy.42")


def test_ops_t19_criterion_1_an_empty_screen_fails():
    page = FakePage()
    page.texts[BASE + "#/settings"] = "  "
    with pytest.raises(ds.BrowserSmokeFailed, match="the Settings screen rendered nothing"):
        ds.browse(page, BASE, "u", "p", "jobicy.42")


@pytest.mark.parametrize("href,reply,message", [
    (None, None, "the Match screen has no PDF link"),
    (PDF, SimpleNamespace(status=403, body=lambda: b""), "the PDF link returned 403"),
    (PDF, SimpleNamespace(status=200, body=lambda: b"<html>"), "the PDF link returned 200"),
])
def test_ops_t19_criterion_1_the_pdf_link_must_open_a_pdf(href, reply, message):
    page = FakePage()
    page.pdf_href = href
    if reply:
        page.pdf_reply = reply
    with pytest.raises(ds.BrowserSmokeFailed, match=message):
        ds.browse(page, BASE, "u", "p", "jobicy.42")


def test_ops_t19_criterion_1_posting_keys_are_encoded_in_the_match_hash():
    page = FakePage()
    ds.browse(page, BASE, "u", "p", "jobicy.a/b")
    assert page.visits[-1] == "/matches/jobicy.a%2Fb"
