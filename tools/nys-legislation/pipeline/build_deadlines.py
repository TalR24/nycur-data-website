#!/usr/bin/env python3
"""Build data/site/deadlines_ahead.json and deadlines_passed.json for the State deadline timeline (Dec 30 2026), and the page's static blocks.

A row is one duty with a date. Three groups:
  once     due one time. Ahead when the date is today or later, passed when it is not. A duty due only because its law took effect (deadline_kind
           on_effective_date) is listed while that day is ahead and left out afterwards, repeating or not: the law states no date for it.
  repeats  due on a schedule (annual, every 2 years ...). The page shows the next date, counted forward from the first one in whole steps.
           A duty with several stated dates ("April 15, 2013 and ... December 15, 2013") is due once on each: the next one ahead, else the last. One on an
           irregular schedule with no such list ("every three, then every four, months") is left out, because its next date cannot be worked out.
  ended    a repeating duty whose last date has passed: the law expired, or the text limits it (data/deadline_ends.json, set by readers).
New York often extends an expiry in a later law. When the end a law set has passed but its words still stand in today's statute, the duty keeps repeating and
the row carries the old end as x (Dec 30 2026: 59 of 62 such sections printed a later repeal date).
A limit in the duty's own words ("for tax years 2016 to 2019") still ends it, and a section that waits for an event has no date yet.
The page works the groups out again in the browser from the same fields, so a date moves to "passed" on its own day.
Usage: python3 pipeline/build_deadlines.py [--today YYYY-MM-DD]. No network, no model calls."""
import datetime as dt
import functools
import glob
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "pipeline"))
MONTHLY = {"annual": 12, "semiannual": 6, "quarterly": 3, "monthly": 1, "biennial": 24, "triennial": 36, "bimonthly": 2}


def step(rc):
    """Months between two due dates, or None when the duty does not repeat on a fixed schedule."""
    rc = (rc or "").strip().lower()
    if rc in MONTHLY:
        return MONTHLY[rc]
    m = re.fullmatch(r"every (\d+) (year|month)s?", rc)
    return int(m.group(1)) * (12 if m.group(2) == "year" else 1) if m else None


def add_months(iso, n):
    """The same day n months on, counted from the first date; the 31st falls back to the last day of a shorter month. A schedule shorter than a year that
    starts on the last day of a month stays on month ends: June 30, September 30, December 31."""
    y, m, d = map(int, iso.split("-"))
    if n % 12 and (dt.date(y, m, d) + dt.timedelta(days=1)).day == 1:
        d = 31
    m0 = m - 1 + n
    y, m = y + m0 // 12, m0 % 12 + 1
    while True:
        try:
            return dt.date(y, m, d).isoformat()
        except ValueError:
            d -= 1


def next_due(first, months, today):
    if first >= today:
        return first
    y, m, _ = map(int, first.split("-"))
    ty, tm, _ = map(int, today.split("-"))
    k = max(0, ((ty - y) * 12 + tm - m) // months - 1)
    while add_months(first, k * months) < today:
        k += 1
    return add_months(first, k * months)


def group(r, today):
    """('once'|'repeats'|'passed'|'ended'|None, the date to show)."""
    dd, n = r["dd"], r.get("n")
    if r.get("ds"):
        nx = next((d for d in r["ds"] if d >= today), None)
        return ("once", nx) if nx else ("passed", r["ds"][-1])
    if r["dk"] == "on_effective_date":          # the law states no date: an anniversary of the start would be made up
        return ("once", dd) if dd >= today else (None, None)
    if n:
        nx = next_due(dd, n, today)
        if r.get("e") and nx > r["e"]:
            return "ended", None
        return "repeats", nx
    return ("once", dd) if dd >= today else ("passed", dd)


LAW_END = re.compile(r"(?i)expir|repeal|force and effect")          # an end the law's own clause sets, which a later law can extend


def end_key(law, quote, citation):
    return law, quote, re.sub(r"\W+", "", (citation or "").lower())


@functools.lru_cache(None)
def ends(path=str(HERE / "data" / "deadline_ends.json")):
    p = Path(path)
    return {end_key(e["law"], e["quote"], e.get("citation")): e for e in json.load(open(p))["records"]} if p.exists() else {}


def fields(r):
    """dk, dd, n (months between dates), ds (several stated dates), e (last day) and own (the last day the duty's own words set) of one full record, or
    None when it has no date to show."""
    import deadline_rules
    from build_site_data import waits
    if not r.get("deadline_date") or r["deadline_kind"] == "none" or waits(r):
        return None
    o, n = {"dk": r["deadline_kind"], "dd": r["deadline_date"]}, step(r.get("recurrence"))
    if (r.get("recurrence") or "") == "multiple schedules":
        ds = sorted(set(deadline_rules.full_dates(r.get("deadline_text"))))
        if len(ds) < 2:
            return None
        o["ds"] = ds
    if n:
        o["n"] = n
        read = ends().get(end_key(r["matter_id"], r["quote"], r.get("citation"))) or {}
        by_law = not read.get("words") or bool(LAW_END.search(read["words"]))
        own = read.get("ends") if not by_law else None
        e = [x for x in (r.get("law_expires_date"), read.get("ends")) if x]
        if e:
            o["e"] = min(e)
        if own:
            o["own"] = own
    return o


def extended(o, t, today):
    """Drops an end the law's own clause set, once it has passed, when the words still stand in today's statute (t 1 or 2). An end in the duty's own words stays."""
    if not o:
        return o
    own = o.pop("own", None)
    if o.get("e", today) < today and t in (1, 2) and o["e"] != own:
        o["x"] = o.pop("e")
        if own:
            o["e"] = own
    return o


def when(r, today, t=None):
    """The next date a full record is due, today or later, else None. t: its label in today's statute."""
    f = extended(fields(r), t, today)
    g, d = group(f, today) if f else (None, None)
    return d if g in ("once", "repeats") else None


def rows(data, today):
    from build_site_data import compact
    cur = json.load(open(data / "current_text.json")).get("records", {}) if (data / "current_text.json").exists() else {}
    out = []
    for path in sorted(glob.glob(str(data / "duties" / "*.json"))):
        for r in json.load(open(path))["obligations"]:
            f = fields(r)
            if not f:
                continue
            c = compact(r, "obligations", None, cur.get(r["obligation_id"]))
            o = {k: c[k] for k in ("i", "l", "a", "au", "s", "q", "ql", "qp", "c", "rc", "t", "tl") if k in c}
            o.update(extended(f, c.get("t"), today))
            out.append(o)
    return out


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    today = argv[argv.index("--today") + 1] if "--today" in argv else dt.date.today().isoformat()
    data = HERE / "data"
    laws = {x["key"]: x for x in json.load(open(data / "site" / "laws.json"))}
    ahead, passed, count = [], [], {}
    for r in rows(data, today):
        g, when = group(r, today)
        count[g] = count.get(g, 0) + 1
        if g is None:
            continue
        r["ln"] = laws[r["l"]]["law_number_display"]
        (passed if g == "passed" else ahead).append((when or r["dd"], r["i"], r))
    ahead.sort(key=lambda x: x[:2]); passed.sort(key=lambda x: x[1]); passed.sort(key=lambda x: x[0], reverse=True)
    for name, xs in (("deadlines_ahead", ahead), ("deadlines_passed", passed)):
        json.dump({"as_of": today, "rows": [x[2] for x in xs]}, open(data / "site" / (name + ".json"), "w"), separators=(",", ":"), ensure_ascii=False)
    print("deadlines:", {str(k): v for k, v in sorted(count.items(), key=lambda x: str(x[0]))})
    return count


if __name__ == "__main__":
    main()
