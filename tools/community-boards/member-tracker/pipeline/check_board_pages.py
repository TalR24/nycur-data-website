#!/usr/bin/env python3
"""
Click through the board pages in headless Chromium against a local server.

    python3 pipeline/check_board_pages.py

Exit code 1 when any check fails. Only localhost is loaded.
"""

import json
import re
import sys
from pathlib import Path

MT = Path(__file__).resolve().parent.parent
SITE_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "CNAME").is_file())
sys.path.insert(0, str(SITE_ROOT / "shared"))
from verify_page import serve  # noqa: E402

PATH = "/tools/community-boards/member-tracker/"
REGIONS = ["headerTitle", "crumbBoard", "heroTitle", "heroDesc", "heroPills", "mainContent"]
RENDERED = "document.documentElement.dataset.rendered === '1'"
READ_JS = """ids => ({
  text: ids.map(i => document.getElementById(i).textContent.replace(/\\s+/g, ' ').trim()),
  rows: Array.from(document.querySelectorAll('#mainContent table')).map(t => t.querySelectorAll('tbody tr').length),
  title: document.title,
  canonical: document.querySelector('link[rel=canonical]').href,
  description: document.querySelector('meta[name=description]').content
})"""

failures, passes = [], []


def ok(name, condition, detail=""):
    (passes if condition else failures).append(name)
    if not condition:
        print("FAIL", name, detail)


def main():
    from playwright.sync_api import sync_playwright
    boards = json.loads((MT / "data" / "boards.json").read_text(encoding="utf-8"))["boards"]
    with serve(SITE_ROOT) as base, sync_playwright() as pw:
        browser = pw.chromium.launch()
        errors = []

        def context(**kw):
            ctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US", **kw)
            ctx.route(lambda u: not u.startswith(base), lambda r: r.abort())
            ctx.on("page", lambda p: p.on("pageerror", lambda e: errors.append("%s %s" % (p.url, e))))
            return ctx

        page = context().new_page()
        static = context(java_script_enabled=False).new_page()
        home = base + PATH

        def lands(name, want, ready=True):
            try:
                page.wait_for_url(base + want, timeout=15000)
                if ready:
                    page.wait_for_function(RENDERED, timeout=15000)
                ok(name, True)
            except Exception as e:
                ok(name, False, "at %s: %s" % (page.url, str(e)[:100]))

        page.goto(home + "board/?cd=106")
        lands("legacy ?cd= lands on the board page", PATH + "board/manhattan-cb-6/")
        page.goto(home + "board/?cd=106&q=an&utm_source=x#chart-box")
        lands("legacy link keeps params and hash", PATH + "board/manhattan-cb-6/?q=an&utm_source=x#chart-box")
        ok("q param filters the roster", page.locator("#rosterFilter").input_value() == "an"
           and page.locator("#rosterTable tbody tr:not([style*='none'])").count()
           < page.locator("#rosterTable tbody tr").count())
        page.goto(base + "/cb-tools/member-tracker/board/?cd=502")
        lands("old cb-tools stub lands on the board page", PATH + "board/staten-island-cb-2/")
        page.goto(home + "board/")
        lands("board/ with no cd goes to the tracker", PATH, ready=False)
        page.goto(home + "board/?cd=999")
        page.wait_for_selector("#heroTitle:has-text('Board not found')")
        ok("unknown cd stays and says so", page.url.endswith("board/?cd=999"))

        page.goto(home)
        page.wait_for_selector("#boardGrid .bc-chips")
        page.click("#boardGrid a.board-card:has-text('Brooklyn CB 6')")
        lands("board card click", PATH + "board/brooklyn-cb-6/")
        page.goto(home)
        page.wait_for_selector("#mapBox path.district-shape")
        page.locator('#mapBox text.district-label[data-cd="103"]').scroll_into_view_if_needed()
        box = page.locator('#mapBox path.district-shape[data-cd="103"]')
        box.dispatch_event("click")
        page.click("#mapPanel a.mp-cta")
        lands("map click then panel button", PATH + "board/manhattan-cb-3/")
        page.goto(home)
        page.wait_for_selector("#mapBox path.district-shape")
        chair = next(b for b in boards if b["cd"] == 103)["chair"]["name"]
        page.fill("#memberSearch", chair)
        page.click("#searchResults a.sr-row >> nth=0")
        lands("member search result", PATH + "board/manhattan-cb-3/")
        for sub, selector in (("openings/", "#bronxTable"), ("methodology/", "#covTable")):
            page.goto(home + sub)
            page.wait_for_load_state("networkidle")
            links = page.eval_on_selector_all("table a", "a => a.map(x => x.getAttribute('href'))")
            ok(sub + " table links use the new URLs",
               bool(links) and all(re.fullmatch(r"\.\./board/[a-z-]+-cb-\d+/", h) for h in links), links[:3])
            page.click("table a >> nth=0")
            page.wait_for_function(RENDERED)
            ok(sub + " link opens a board page", "-cb-" in page.url)

        for b in boards:
            url = home + "board/%s/" % b["slug"]
            static.goto(url)
            before = static.evaluate(READ_JS, REGIONS)
            page.goto(url)
            page.wait_for_function(RENDERED)
            after = page.evaluate(READ_JS, REGIONS)
            ok("rendered equals static " + b["slug"], before == after,
               [k for k in before if before[k] != after[k]])

        page.goto(home + "board/queens-cb-7/")
        page.wait_for_function(RENDERED)
        total = page.locator("#rosterTable tbody tr").count()
        first = page.locator("#rosterTable tbody tr td.nm >> nth=0").inner_text()
        page.fill("#rosterFilter", first)
        shown = page.locator("#rosterTable tbody tr:visible").count()
        ok("roster filter narrows", 0 < shown < total, "%d of %d" % (shown, total))
        ok("filter writes q", "?q=" in page.url, page.url)
        page.fill("#rosterFilter", "")
        ok("clearing the filter restores the URL", page.url == home + "board/queens-cb-7/", page.url)

        blocked = context()
        blocked.route("**/data/*.json", lambda r: r.abort())
        other = context()
        other.route("**/data/*.json", lambda r: r.fulfill(status=500, body="no"))
        for label, ctx in (("blocked", blocked), ("answered 500", other)):
            p = ctx.new_page()
            url = home + "board/manhattan-cb-3/"
            static.goto(url)
            want = static.evaluate(READ_JS, REGIONS)
            p.goto(url)
            p.wait_for_load_state("networkidle")
            p.wait_for_timeout(500)
            ok("data %s: static content stays" % label,
               p.evaluate(READ_JS, REGIONS) == want and "Data failed to load" not in p.inner_text("body"))
        ok("no page errors", not errors, errors[:3])
        browser.close()
    print("%d passed, %d failed" % (len(passes), len(failures)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
