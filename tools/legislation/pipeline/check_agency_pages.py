#!/usr/bin/env python3
"""
Click through the agency pages in headless Chromium against a local server.

    python3 tools/legislation/pipeline/check_agency_pages.py

Exit code 1 when any check fails. Only localhost is loaded: the d3 script on the
CDN is answered with a small stand-in that lays the treemap out as a grid, so the
block click handler is the page's own.
"""

import json
import sys
from pathlib import Path

HUB = Path(__file__).resolve().parent.parent
SITE_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "CNAME").is_file())
sys.path.insert(0, str(SITE_ROOT / "shared"))
from verify_page import serve  # noqa: E402

PATH = "/tools/legislation/"
AG = PATH + "agencies/"
REGIONS = ["crumbLast", "heroUpdated", "heroTitle", "heroDesc", "profileMeta", "mainContent"]
RENDERED = "document.documentElement.dataset.rendered === '1'"
# the text and table sizes of the regions; the live page is first cut the way the
# static copy is (10 body rows a table, no laws pager)
READ_JS = """ids => {
  const rows = [], text = ids.map(i => {
    const c = document.getElementById(i).cloneNode(true);
    c.querySelectorAll('#lawsPager').forEach(e => e.remove());
    c.querySelectorAll('table').forEach(t => {
      t.querySelectorAll(':scope > tbody > tr').forEach((tr, n) => { if (n >= 10) tr.remove(); });
      rows.push(t.querySelectorAll('tbody tr').length);
    });
    return c.textContent.replace(/\\s+/g, ' ').trim();
  });
  return { text, rows, title: document.title,
    links: Array.from(document.querySelectorAll('.sponsor-chip a')).map(a => a.getAttribute('href')),
    canonical: document.querySelector('link[rel=canonical]').href,
    description: document.querySelector('meta[name=description]').content };
}"""
D3_STAND_IN = """
window.d3 = (function () {
  const NS = 'http://www.w3.org/2000/svg';
  function sel(nodes) {
    const s = {
      append(tag) { return sel(nodes.map(n => { const e = document.createElementNS(NS, tag);
        e.__data__ = n.__data__; n.appendChild(e); return e; })); },
      attr(k, v) { nodes.forEach(n => n.setAttribute(k, typeof v === 'function' ? v(n.__data__) : v)); return s; },
      style() { return s; },
      text(v) { nodes.forEach(n => n.textContent = typeof v === 'function' ? v(n.__data__) : v); return s; },
      on(type, fn) { nodes.forEach(n => n.addEventListener(type, ev => fn(ev, n.__data__))); return s; },
      selectAll() { return { data: list => ({ enter: () => ({ append: tag => sel(list.map(d => {
        const e = document.createElementNS(NS, tag); e.__data__ = d; nodes[0].appendChild(e); return e; })) }) }) }; }
    };
    return s;
  }
  return {
    select: q => sel([document.querySelector(q)]),
    hierarchy(data) {
      const root = { data, children: data.children.map(c => ({ data: c, children: c.children.map(l => ({ data: l })) })) };
      root.leaves = () => root.children.flatMap(c => c.children);
      root.sum = () => root; root.sort = () => root;
      return root;
    },
    treemap() { const t = root => { root.leaves().forEach((l, i) => { l.x0 = (i % 12) * 60; l.y0 = 20 + Math.floor(i / 12) * 24;
        l.x1 = l.x0 + 56; l.y1 = l.y0 + 22; });
        root.children.forEach((c, i) => { c.x0 = 0; c.x1 = 40; c.y0 = 0; c.y1 = 18; }); };
      t.size = t.padding = t.paddingTop = t.round = () => t; return t; }
  };
})();
"""

failures, passes = [], []


def ok(name, condition, detail=""):
    (passes if condition else failures).append(name)
    if not condition:
        print("FAIL", name, detail)


def main():
    from playwright.sync_api import sync_playwright
    data = json.loads((HUB / "data" / "agencies.json").read_text(encoding="utf-8"))
    agencies = data["agencies"]
    with serve(SITE_ROOT) as base, sync_playwright() as pw:
        browser = pw.chromium.launch()
        errors = []

        def context(**kw):
            ctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US", **kw)
            ctx.route(lambda u: not u.startswith(base), lambda r: r.abort())
            ctx.route("**/d3@7", lambda r: r.fulfill(body=D3_STAND_IN, content_type="application/javascript"))
            ctx.on("page", lambda p: p.on("pageerror", lambda e: errors.append("%s %s" % (p.url, e))))
            return ctx

        page = context().new_page()
        static = context(java_script_enabled=False).new_page()
        home = base + AG

        def lands(name, want, ready=True):
            try:
                page.wait_for_url(base + want, timeout=15000)
                if ready:
                    page.wait_for_function(RENDERED, timeout=15000)
                ok(name, True)
            except Exception as e:
                ok(name, False, "at %s: %s" % (page.url, str(e)[:100]))

        page.goto(home + "?agency=dcwp")
        lands("legacy ?agency= lands on the agency page", AG + "dcwp/")
        page.goto(home + "?agency=dcwp&utm_source=x#lawsTable")
        lands("legacy link keeps params and hash", AG + "dcwp/?utm_source=x#lawsTable")
        for old, new in sorted(data["redirects"].items()):
            page.goto(home + "?agency=" + old)
            lands("folded id %s lands on %s" % (old, new), AG + new + "/")
        page.goto(base + "/civic_reference/nyc_council_legislation_trackers/agencies/?agency=dot")
        lands("old civic_reference stub lands on the agency page", AG + "dot/")
        page.goto(home + "?agency=no-such-body")
        page.wait_for_selector("#mainContent >> text=No agency matches that link")
        ok("unknown id stays and says so", page.url.endswith("?agency=no-such-body")
           and page.locator("#agencyGrid a.agency-card").count() == len(agencies))

        page.goto(home)
        page.wait_for_selector("#fSearch")
        page.click("#agencyGrid a.agency-card >> nth=0")
        page.wait_for_function(RENDERED)
        ok("directory card click", page.url.startswith(home) and page.url != home and "?" not in page.url, page.url)
        page.goto(home)
        page.wait_for_selector("#fSearch")
        page.fill("#fSearch", "Department of Buildings")
        page.click("#agencyGrid a.agency-card:has-text('Department of Buildings')")
        lands("search result click", AG + "dob/")
        page.goto(home + "?view=treemap")
        page.wait_for_selector("#treemap-container g.cell rect")
        page.locator("#treemap-container g.cell", has_text="DCWP").locator("rect").click()
        lands("treemap block click", AG + "dcwp/")

        members = json.loads((HUB / "data" / "member_context.json").read_text(encoding="utf-8"))
        page.goto(base + PATH + "council-members/")
        page.wait_for_selector("#memberGrid a.member-card")
        page.click("#memberGrid a.member-card >> nth=0")
        page.wait_for_selector("a.agency-row")
        href = page.get_attribute("a.agency-row >> nth=0", "href")
        page.click("a.agency-row >> nth=0")
        page.wait_for_function(RENDERED)
        ok("council member agency row", page.url.startswith(home) and "?" not in page.url, (href, page.url, len(members)))

        page.goto(home + "dob/")
        page.wait_for_function(RENDERED)
        dob = next(a for a in agencies if a["id"] == "dob")
        total = len(dob["trackers"]["laws"])
        ok("laws table has 25 rows and a pager", page.locator("#lawsBody tr").count() == min(25, total)
           and page.locator("#lawsPager .pg-btn").count() > 2)
        first = page.locator("#lawsBody tr >> nth=0").inner_text()
        page.click("#lawsPager .pg-num:has-text('2')")
        ok("laws pager turns the page", page.locator("#lawsBody tr >> nth=0").inner_text() != first)
        page.click("#lawsBody tr a >> nth=0")
        page.wait_for_load_state("networkidle")
        ok("law link opens the Law Explorer", "/implementation/law/?law=" in page.url, page.url)
        page.goto(home + "dob/")
        page.wait_for_function(RENDERED)
        page.click(".sponsor-chip a >> nth=0")
        page.wait_for_load_state("networkidle")
        ok("sponsor link opens the member", "/council-members/?member=" in page.url, page.url)
        page.goto(home + "dob/")
        page.wait_for_function(RENDERED)
        page.click(".hero-actions a:has-text('All agencies')")
        lands("All agencies button", AG, ready=False)

        for a in agencies:
            url = home + a["id"] + "/"
            static.goto(url)
            before = static.evaluate(READ_JS, REGIONS)
            page.goto(url)
            page.wait_for_function(RENDERED)
            after = page.evaluate(READ_JS, REGIONS)
            laws = len(a["trackers"].get("laws") or [])
            full = page.locator("#lawsBody tr").count() == min(25, laws)
            ok("rendered equals static " + a["id"], before == after and full,
               [k for k in before if before[k] != after[k]] + ([] if full else ["laws rows"]))

        blocked = context()
        blocked.route("**/data/agencies.json", lambda r: r.abort())
        failed = context()
        failed.route("**/data/agencies.json", lambda r: r.fulfill(status=500, body="no"))
        no_members = context()
        no_members.route("**/data/members.json", lambda r: r.abort())
        for label, ctx in (("data blocked", blocked), ("data answered 500", failed),
                           ("members.json blocked", no_members)):
            # an agency whose sponsor chips need members.json, when there is one
            unmatched = [a["id"] for a in agencies
                         if any(not s.get("member_id") for s in a["trackers"].get("top_sponsors") or [])]
            for aid in ["dob", "dcwp"] + unmatched:
                p = ctx.new_page()
                url = home + aid + "/"
                static.goto(url)
                want = static.evaluate(READ_JS, REGIONS)
                p.goto(url)
                p.wait_for_load_state("networkidle")
                p.wait_for_timeout(500)
                got = p.evaluate(READ_JS, REGIONS)
                ok("%s %s: static content stays" % (label, aid),
                   got == want and "Data failed to load" not in p.inner_text("body"),
                   [k for k in want if got[k] != want[k]])
        ok("no page errors", not errors, errors[:3])
        browser.close()
    print("%d passed, %d failed" % (len(passes), len(failures)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
