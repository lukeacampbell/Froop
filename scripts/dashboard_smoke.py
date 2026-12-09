"""OPS-T19: a headless-browser smoke of the dashboard on dev (SYS-TC-20, WEB-TC-15).

OPS-T14's smoke run (`scripts/smoke_dev.py`) calls `browse` with its throwaway student once that
student has a rendered match. In a real browser it signs in through the hosted UI, opens the
Resume, Sources, Matches, Match and Settings screens, and follows the match's PDF link. Any console
error, uncaught page error, failed request or HTTP error fails it (criteria 1 and 2).

It runs only when `SMOKE_BROWSER` is set, which only OPS-T15's workflow does (criterion 2). Playwright
is imported only then, so the unit tests and CI need no browser. It prints and returns no URLs,
addresses, tokens or page text: only screen names and counts.
"""
from urllib.parse import quote, urlsplit

SCREENS = (("Resume", "#/resume"), ("Sources", "#/sources"), ("Matches", "#/matches"), ("Settings", "#/settings"))
PDF_LINK = "Open resume (PDF)"


class BrowserSmokeFailed(Exception):
    pass


class Problems:
    """What the page reported: console errors, page errors, failed requests and HTTP errors.
    Keeps only the kind and the request path's first segment, never a full URL or message text."""

    def __init__(self):
        self.items = []

    def watch(self, page):
        page.on("console", lambda msg: self.items.append("console error") if msg.type == "error" else None)
        page.on("pageerror", lambda err: self.items.append("uncaught page error"))
        page.on("requestfailed", lambda req: self.items.append(f"failed request {_where(req.url)}"))
        page.on("response", lambda res: self.items.append(f"HTTP {res.status} {_where(res.url)}")
                if res.status >= 400 else None)

    def check(self, where):
        if self.items:
            found, self.items = sorted(set(self.items)), []
            raise BrowserSmokeFailed(f"{where}: {', '.join(found)}")


def _where(url):
    """The host's first label and the path's first segment: enough to tell API from CDN from sign-in."""
    parts = urlsplit(url)
    first = parts.path.strip("/").split("/", 1)[0]
    return f"{parts.hostname.split('.', 1)[0] if parts.hostname else '?'}/{first}"


def browse(page, dashboard_url, username, password, posting_key, *, timeout_ms=30_000):
    """Drive one signed-in visit. `page` is a Playwright page (or a fake with the same methods)."""
    problems = Problems()
    problems.watch(page)
    base = dashboard_url.rstrip("/") + "/"

    page.goto(base, wait_until="networkidle", timeout=timeout_ms)
    page.locator("input[name=username]:visible").fill(username)
    page.locator("input[name=password]:visible").fill(password)
    page.locator("input[name=signInSubmitButton]:visible").click()
    page.wait_for_url(base + "**", timeout=timeout_ms)
    page.wait_for_load_state("networkidle", timeout=timeout_ms)
    problems.check("sign-in")

    visited = []
    for name, hash_ in SCREENS + (("Match", f"#/matches/{quote(posting_key, safe='')}"),):
        page.goto(base + hash_, wait_until="networkidle", timeout=timeout_ms)
        page.wait_for_load_state("networkidle", timeout=timeout_ms)
        if not page.locator("main").inner_text(timeout=timeout_ms).strip():
            raise BrowserSmokeFailed(f"the {name} screen rendered nothing")
        problems.check(f"the {name} screen")
        visited.append(name)

    link = page.get_by_role("link", name=PDF_LINK)
    href = link.get_attribute("href", timeout=timeout_ms)
    if not href:
        raise BrowserSmokeFailed("the Match screen has no PDF link")
    reply = page.request.get(href, timeout=timeout_ms)
    if reply.status != 200 or not reply.body().startswith(b"%PDF"):
        raise BrowserSmokeFailed(f"the PDF link returned {reply.status}")
    problems.check("the PDF link")
    return f"{len(visited)} screens ({', '.join(visited)}) with no console error or failed request; PDF link opens"


def run_in_chromium(dashboard_url, username, password, posting_key):
    """Launch headless Chromium for one `browse`. Needs `pip install playwright` and
    `python -m playwright install chromium` (the smoke workflow does both)."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            return browse(browser.new_page(), dashboard_url, username, password, posting_key)
        finally:
            browser.close()
