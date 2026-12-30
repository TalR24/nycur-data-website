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
data/deadline_today.json holds what readers found in today's law for a duty whose words no longer stand as enacted, or whose end has passed (Dec 30 2026, 422
read): still in force or not, and the date, schedule and end a later law gave it. A reader's answer wins over everything worked out here. A duty that is no
longer in force is left out, and when several laws restate one duty only the latest is listed.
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


@functools.lru_cache(None)
def standing(path=str(HERE / "data" / "deadline_today.json")):
    p = Path(path)
    return {end_key(e["law"], e["quote"], e.get("citation")): e for e in json.load(open(p))["records"]} if p.exists() else {}


def settled(o, read):
    """The dated fields as a reader found them in today's law, or None when the duty is no longer in force. y: the later law that changed them; j: a reader settled the row."""
    if not o or not read:
        return o
    if not read["live"]:
        past = [d for d in o.get("ds") or [o["dd"]] if d < read.get("dead_since", read["checked"])]          # one-time dates that had already passed stay in the list of passed dates
        if o.get("n") or not past:
            return None
        if o.get("ds"):
            o["ds"] = past
        return o
    o["j"] = 1
    if "months" in read:
        o.pop("n", None); o.pop("ds", None)
        if read["months"]:
            o["n"] = read["months"]
    if read.get("date"):
        o["dd"] = read["date"]; o.pop("ds", None)
        if o["dk"] == "on_effective_date":
            o["dk"] = "fixed_date"          # a day a reader found is a due date, not the day the law took effect
    if o.get("e") and o["e"] < read["checked"]:
        o["x"] = o["e"]
    o.pop("own", None)
    if "ends" in read or o.get("e", "9") < read["checked"]:          # an end still ahead stays unless the answer speaks of it (None: the law sets none)
        o.pop("e", None)
    if read.get("ends"):
        o["e"] = read["ends"]
    if read.get("by"):
        o["y"] = read["by"]
    if read.get("restated_in"):
        o["w"] = read["restated_in"]
    return o


ONLY_YEAR = re.compile(r"(?i)(?:two thousand|\b20\d\d\b)")
FINER = re.compile(r"(?i)january|february|march|april|\bmay\b|june|july|august|september|october|november|december|\bdays?\b|month|quarter|week|fiscal|calendar|school|academic|end of|session|budget")


def only_year(r):
    """The deadline's own words name a year and nothing finer ("Beginning in the year two thousand fifteen"), so the stored January 1 is not a due date."""
    x = r.get("deadline_text") or ""
    return r["deadline_kind"] == "fixed_date" and bool(ONLY_YEAR.search(x)) and not FINER.search(x) and not FINER.search(ONLY_YEAR.split(r["quote"])[0][-60:])


def note_end(r, now, today):
    """The day the State's own note in the current statute ends the duty (current_text.py), when it is still ahead. A note whose day has passed on text the State
    still prints is a question for a reader (deadline_check.py)."""
    from current_text import mark
    return now[4] if now and len(now) > 4 and now[3] == mark(r["quote"]) and now[4] >= today else None


def fields(r, note=None):
    """note: the end the State's note gives, which wins over the end the law first set and gives way to a reader's answer.
    dk, dd, n (months between dates), ds (several stated dates), e (last day) and own (the last day the duty's own words set) of one full record, or
    None when it has no date to show."""
    import deadline_rules
    from build_site_data import waits
    answer = standing().get(end_key(r["matter_id"], r["quote"], r.get("citation")))
    o, n = {"dk": r.get("deadline_kind"), "dd": r.get("deadline_date")}, step(r.get("recurrence"))
    if not r.get("deadline_date") or r["deadline_kind"] == "none" or waits(r) or only_year(r):
        if not (answer and answer["live"] and answer.get("date")):
            return None
        o, n = {"dk": "fixed_date", "dd": answer["date"]}, None          # a reader found the day
    elif (r.get("recurrence") or "") == "multiple schedules":
        ds = sorted(set(deadline_rules.full_dates(r.get("deadline_text"))))
        if len(ds) < 2:
            return None
        o["ds"] = ds
    if n:
        o["n"] = n
    if n or answer and answer["live"] and answer.get("months"):          # the schedule can come from the record or from the reader
        read = ends().get(end_key(r["matter_id"], r["quote"], r.get("citation"))) or {}
        by_law = not read.get("words") or bool(LAW_END.search(read["words"]))
        own = read.get("ends") if not by_law else None
        e = [x for x in (r.get("law_expires_date"), read.get("ends")) if x]
        if e:
            o["e"] = min(e)
        if own:
            o["own"] = own
        if note:
            o["e"] = min(note, own) if own else note
            if own and note < own:
                o.pop("own")
    return settled(o, answer)


def extended(o, t, today):
    """Drops an end the law's own clause set, once it has passed, when the words still stand in today's statute (t 1 or 2). An end in the duty's own words stays."""
    if not o or o.get("j"):
        return o
    own = o.pop("own", None)
    if o.get("e", today) < today and t in (1, 2) and o["e"] != own:
        o["x"] = o.pop("e")
        if own:
            o["e"] = own
    return o


def when(r, today, t=None, now=None):
    """The next date a full record is due, today or later, else None. t: its label in today's statute. now: its entry in current_text.json."""
    f = extended(fields(r, note_end(r, now, today)), t, today)
    g, d = group(f, today) if f else (None, None)
    return d if g in ("once", "repeats") else None


def rows(data, today):
    from build_site_data import compact
    cur = json.load(open(data / "current_text.json")).get("records", {}) if (data / "current_text.json").exists() else {}
    out = []
    for path in sorted(glob.glob(str(data / "duties" / "*.json"))):
        for r in json.load(open(path))["obligations"]:
            f = fields(r, note_end(r, cur.get(r["obligation_id"]), today))
            if not f:
                continue
            c = compact(r, "obligations", None, cur.get(r["obligation_id"]))
            o = {k: c[k] for k in ("i", "l", "a", "au", "s", "q", "ql", "qp", "c", "rc", "t", "tl") if k in c}
            o.update(extended(f, c.get("t"), today))
            o["on"] = r["enactment_date"]
            out.append(o)
    return out


def paragraph(r):
    """The provision a citation names, without its history. None for "Section 1 of the act" and the like, which does not say which act."""
    c = re.split(r",? (?:as|relating|amending)\b", (r.get("c") or "").lower())[0]
    return re.sub(r"[^a-z0-9(]", "", c) if re.search(r"\b(?:law|act|code|charter|rules)\b,? (?:\u00a7|section)|\bchapter \d+ of", c) else None


def same_words(a, b):
    """Share of the shorter quote's three-word runs that the other one also has."""
    def runs(q):
        w = re.findall(r"[a-z0-9]+", q.lower())
        return {tuple(w[i:i + 3]) for i in range(max(1, len(w) - 2))}
    a, b = runs(a), runs(b)
    return len(a & b) / min(len(a), len(b))


def reprinted(rows, today):
    """Ids of duties a later law prints again in the same paragraph, for the same body: on the same day, or on another day when most of the words are the same
    (a yearly report made biennial). Among passed dates only the same day counts, since each was a due date of its own."""
    groups, gone, at = {}, set(), {}
    for r in rows:
        g = at[id(r)] = group(r, today)
        if g[0] and paragraph(r):
            groups.setdefault((r["a"], g if g[0] == "passed" else None), []).append(r)
    for xs in groups.values():
        xs.sort(key=lambda r: (r.get("on") or "", r["l"]))
        for k, r in enumerate(xs):
            for z in xs[k + 1:]:
                p, q = paragraph(r), paragraph(z)
                if at[id(z)][0] == "ended" != at[id(r)][0]:
                    continue          # a later copy that has ended does not stand for a duty that goes on
                if (r["l"] != z["l"] and (p == q or q.startswith(p + "(") or p.startswith(q + "("))
                        and r.get("au") == z.get("au") and same_words(r["q"], z["q"]) >= (0.4 if at[id(r)] == at[id(z)] else 0.7)):
                    gone.add(r["i"])
    return gone


def once_each(rows, today):
    """Lists a duty once: a duty a later law restates (w) or prints again in the same paragraph gives way to that law's own record."""
    at, gone = {}, reprinted(rows, today)
    for r in rows:
        at.setdefault((r["l"], r["a"]), []).append(r)

    def restated(r):          # on the same day, or on another one in much the same words
        g = group(r, today)
        return any(group(z, today) == g or group(z, today)[0] in ("once", "repeats") and same_words(r["q"], z["q"]) >= 0.4 for z in at.get((r.get("w"), r["a"]), ()))
    out = [r for r in rows if r.get("i") not in gone and not (r.get("w") and restated(r))]
    for r in out:
        r.pop("w", None); r.pop("on", None)
    return out


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    today = argv[argv.index("--today") + 1] if "--today" in argv else dt.date.today().isoformat()
    data = HERE / "data"
    laws = {x["key"]: x for x in json.load(open(data / "site" / "laws.json"))}
    number = {x["key"]: "Chapter %s of %s" % (x["chapter_number"], x["chapter_year"]) for p in (data / "signed").glob("*.json") for x in json.load(open(p))}          # laws with no records of their own too
    ahead, passed, count = [], [], {}
    for r in once_each(rows(data, today), today):
        r.pop("j", None)
        if r.get("y"):
            r["y"] = laws[r["y"]]["law_number_display"] if r["y"] in laws else number[r["y"]]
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
