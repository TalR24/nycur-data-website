#!/usr/bin/env python3
"""
Write one real page per agency at agencies/<id>/index.html, with the profile
already in the HTML and its own title, description and canonical.

    python3 tools/legislation/pipeline/build_static_agency_pages.py

The page content comes from agencies/agencies.js itself, run in headless
Chromium by shared/prerender_profiles.py from agencies/index.html (needs
Playwright: `pip install playwright && playwright install chromium`). The JS
runs again on load and re-renders from live data. Tables are cut to their first
10 rows in the static copy (paywall rule). Runs after build_agency_profiles.py
in refresh_implementation_data.yml and daily in static_snapshots_daily.yml,
because the open and passed deadline counts depend on the date.
"""

import html
import json
import re
import sys
from pathlib import Path

HUB = Path(__file__).resolve().parent.parent
SITE_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "CNAME").is_file())  # repo root by marker, safe across folder moves
sys.path.insert(0, str(SITE_ROOT / "shared"))
sys.path.insert(0, str(HUB / "implementation" / "pipeline"))
from prerender_profiles import SUFFIX, Profile, generated_comment, prerender  # noqa: E402
# the same money and count formats the directory snapshot uses (the page's fmtMoney / fmtNum)
from build_static_snapshots import fmt_money, num  # noqa: E402

AGENCY_DIR = HUB / "agencies"
URL_ROOT = "/" + AGENCY_DIR.relative_to(SITE_ROOT).as_posix() + "/"
GENERATOR = "tools/legislation/pipeline/build_static_agency_pages.py"
REGIONS = ("crumbLast", "heroUpdated", "heroTitle", "heroDesc", "profileMeta", "mainContent")
MAX_TITLE, MIN_DESC, MAX_DESC = 60, 110, 160


def counts(a):
    t = a.get("trackers") or {}
    return t.get("duties") or 0, t.get("powers") or 0


def title_body(a):
    """The first title form of at most 60 characters. A name longer than that
    is used alone. A form never names something the agency has none of."""
    name = a["name"]
    d, p = counts(a)
    has_budget = bool(a.get("budget")) and not a.get("public_body")
    if not d and not p:
        forms = [name + ": Budget and Staff"] if has_budget and a.get("headcount") else []
        forms += [name + ": Budget"] if has_budget else []
    else:
        forms = [name + ": Budget, Staff, Duties, and Powers"] if has_budget and a.get("headcount") and d and p else []
        forms += [name + ": Budget and Legal Duties"] if has_budget and d else []
        forms += [name + (": Duties and Powers" if d and p else ": Legal Duties" if d else ": Legal Powers")]
    return next((f for f in forms + [name] if len(f) <= MAX_TITLE), name)


def listed(items):
    if len(items) < 3:
        return " and ".join(items)
    return ", ".join(items[:-1]) + ", and " + items[-1]


def descriptions(a):
    """Every description form this agency has the data for, longest first
    within each family. A zero count is left out, never written as "0 powers"."""
    name = a["name"]
    d, p = counts(a)
    if not d and not p:
        lead = "No New York City Council law in the trackers gives %s a duty or a power." % name
        items = [label for label, key in (("budget", "budget"), ("staff", "headcount"),
                                          ("payroll", "payroll")) if a.get(key)]
        if (a.get("capital") or {}).get("projects"):  # the key exists with 0 projects for most
            items.append("capital projects")
        bills = (a.get("trackers") or {}).get("fiscal_bills") or 0
        if not items and bills:
            yield 4, lead + (" 1 bill with a fiscal estimate names it." if bills == 1
                             else " %s bills with fiscal estimates name it." % num(bills))
        elif not items:
            yield 4, lead + " It appears here because a tracked law or fiscal estimate names it."
        for n in range(len(items), 0, -1):
            part = items[:n]
            verb = "is" if len(part) == 1 and part[0] != "capital projects" else "are"
            yield 4, "%s Its %s %s listed." % (lead, listed(part), verb)
        yield 4, lead
        return
    parts = []
    if d:
        parts.append("%s %s" % (num(d), "duty" if d == 1 else "duties"))
    if p:
        parts.append("%s %s" % (num(p), "power" if p == 1 else "powers"))
    lead = "%s %s %s under New York City Council laws" % (name, "carries" if d else "holds", " and ".join(parts))
    budget = a["budget"][0] if a.get("budget") else None
    staff = a["headcount"][0] if a.get("headcount") else None
    if budget:
        money = "%s, with a %s adopted budget" % (lead, fmt_money(budget["adopted"]))
        if staff and staff["fy"] == budget["fy"]:
            yield 1, "%s and %s budgeted positions in FY%s." % (money, num(int(staff["total"] + 0.5)), budget["fy"])
        yield 2, "%s in FY%s." % (money, budget["fy"])
    if (a.get("trackers") or {}).get("fiscal_bills"):  # only an agency that has fiscal estimates
        yield 3, lead + ". Each law that names it is listed with its fiscal estimates."
    if (a.get("trackers") or {}).get("laws"):  # the laws table: law, title, enacted, duties, powers
        yield 3, lead + ". Each law that names it is listed with its enactment date and its count of duties and powers."
        yield 3, lead + ". Each law that names it is listed with its enactment date."
        yield 3, lead + ". Each law that names it is listed."
    yield 3, lead + "."


def describe(a):
    """(description, form number, in range). With no form in range, the longest
    one under the limit (else the shortest) is used and the test names it."""
    forms = list(descriptions(a))
    for number, text in forms:
        if MIN_DESC <= len(text) <= MAX_DESC:
            return text, number, True
    short = [f for f in forms if len(f[1]) <= MAX_DESC]
    number, text = max(short, key=lambda f: len(f[1])) if short else min(forms, key=lambda f: len(f[1]))
    return text, number, False


def profile(a):
    return Profile(a["id"], URL_ROOT + a["id"] + "/", title_body(a) + SUFFIX, describe(a)[0])


STUB = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
%(mark)s
<title>%(name)s%(suffix)s</title>
<meta name="robots" content="noindex">
<link rel="canonical" href="https://data.nycuriosity.com%(url)s">
<meta http-equiv="refresh" content="0; url=%(url)s">
<script>location.replace("%(url)s" + location.search + location.hash);</script>
</head>
<body>
<p><a href="%(url)s">%(name)s</a></p>
</body>
</html>
"""


def write_stubs(data):
    """A body folded into another (hra into dss) keeps its address: agencies/<old id>/
    forwards to the agency that absorbed it. Returns the stub paths."""
    names = {a["id"]: a["name"] for a in data["agencies"]}
    paths = []
    for old, to in sorted((data.get("redirects") or {}).items()):
        if old in names or to not in names or not re.fullmatch(r"[a-z0-9-]+", old):
            continue
        path = AGENCY_DIR / old / "index.html"
        text = STUB % {"mark": generated_comment(GENERATOR), "name": html.escape(names[to]), "suffix": SUFFIX,
                       "url": URL_ROOT + to + "/"}
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        paths.append(path)
    return paths


def main():
    data = json.loads((HUB / "data" / "agencies.json").read_text(encoding="utf-8"))
    agencies = data["agencies"]
    profiles = [profile(a) for a in agencies]
    result = prerender(SITE_ROOT, AGENCY_DIR / "index.html", profiles, REGIONS, GENERATOR, AGENCY_DIR,
                       drop=("#lawsPager",), keep=write_stubs(data))
    print("agency pages: %d agencies, %d written, %d unchanged, %d removed"
          % (len(profiles), len(result["written"]), result["unchanged"], len(result["removed"])))


if __name__ == "__main__":
    main()
