#!/usr/bin/env python3
"""Standing check on deadlines (Dec 30 2026), so the timeline never shows a date nobody settled. Two questions code cannot answer:
  stated   the deadline words name a full date after signing, yet the record has no deadline. Often right (a start, a window, a cutoff), sometimes a missed one.
  ends     a duty repeats on a schedule and the words near it, or the act's own effective clause, speak of an end. Does the schedule stop, and when?
  today    the timeline would list a duty whose words no longer stand in today's statute, or drop one whose end has passed, or a law signed since a reader last
           looked names the act it comes from (by chapter, or by bill number as an act amended in the same session is). Is it still in force, and on what date?
A reader answers from the law's words:
  a missed or wrong date goes into data/deadline_judged.json (law, obligation_id, quote, actor_raw, citation, summary, kind, date, recurrence, words, why);
  an answer about an end goes in with `end ID YYYY-MM-DD "words"` or `end ID none`, stored in data/deadline_ends.json;
  an answer about today goes in with `today ID yes|no [--date D] [--ends D|none] [--months N] [--by LAW] [--restated-in LAW] "words"`, stored in data/deadline_today.json;
  a duty that rightly has no deadline is settled with `ok ID [ID ...]`, stored in data/deadline_ok.json.
Usage: deadline_check.py list [--packet] | ok ID ... | end ID DATE|none [WORDS] | check --night N
Exit 0 for list; check exits 0 after adding one backlog item, so a later night cannot close without settling them."""
import argparse, datetime as dt, glob, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
T = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(T, "pipeline"))
import build_deadlines as bd  # noqa: E402
import deadline_rules as dr  # noqa: E402

END = re.compile(r"(?i)\buntil\b|\bthrough\b|\bexpire|\brepeal|\bterminat|\bsunset|\bcease|for (?:a|the) (?:period|term) (?:of|not)|for (?:the )?(?:next )?(?:two|three|four|five|six|seven|eight|ten|\d+)"
                 r"(?: succeeding| consecutive| additional)? (?:\(\d+\) )?(?:calendar |fiscal |school )?years|final report|no (?:longer|further)|each of the (?:next|following)|last (?:such )?report"
                 r"|\d{4},? and \w+ \w+,? (?:two thousand|\d{4})|two thousand [\w-]+,? and")
TAKES = re.compile(r"(?i)\b(?:shall|to) take effect|takes effect")


def duties(data):
    for p in sorted(glob.glob(os.path.join(data, "duties", "*.json"))):
        yield from json.load(open(p))["obligations"]


def key(r):
    return "%s|%s|%s|%s" % (r["matter_id"], dr.norm(r["quote"])[:160], dr.norm(r.get("actor_raw")), dr.norm(r.get("citation")))          # the same sentence in two provisions is two records


def plain(law, cache={}):
    if law not in cache:
        cache.clear()
        p = os.path.join(T, "pipeline", "cache", "text_marked", law + ".txt")
        cache[law] = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", open(p, encoding="utf-8").read())) if os.path.exists(p) else None
    return cache[law]


def context(r):
    """(words around the quote, the effective clauses that may govern it)."""
    t = plain(r["matter_id"])
    if t is None:
        return None, None
    q = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", r["quote"]))
    p = t.find(q)
    p = p if p >= 0 else t.lower().find(q[:60].lower())
    te = [m.start() for m in TAKES.finditer(t)]
    act = " [...] ".join(t[max(0, y - 120):y + 600] for y in sorted(set([y for y in te if y > p][:1] + te[-1:])))
    return (t[max(0, p - 900):p + len(q) + 1100] if p >= 0 else ""), act


def stated(r, ok):
    return r["deadline_kind"] in (None, "none") and key(r) not in ok and any(d >= r["enactment_date"][:10] for d in dr.full_dates(r.get("deadline_text")))


def may_end(r, read, today, table=()):
    f = bd.fields(r)
    if bd.end_key(r["matter_id"], r["quote"], r.get("citation")) in table:          # answered under "today", which wins
        return False
    if not f or "n" not in f or bd.group(f, today)[0] != "repeats" or bd.end_key(r["matter_id"], r["quote"], r.get("citation")) in read:
        return False
    near, act = context(r)
    return near is not None and bool(near == "" or END.search(near) or re.search(r"(?i)expire|repeal|terminat|until", act))


CHAPTER = re.compile(r"(?i)\bchapter (\d+) of the laws of (\d{4})")
BILLS = re.compile(r"(?i)as proposed in legislative bills? numbers? ((?:[SA]\. ?\d+(?:-[A-Z])?(?:,? and |, )?)+)")


PART = re.compile(r"(?i)\b(?:sub)?part ([a-z]{1,4}(?:-\d)?)\b(?! of (?:the|this|such) (?:article|title))")
SECTION = re.compile(r"(?i)(?:sections?|\u00a7+) ?(\d[\w.:-]*\w|\d)")


def about(t, a, b):
    """(part named right before the chapter, sections named around it, whether the words speak of an end)."""
    near = t[max(0, a - 700):b + 500]
    p = re.search(r"(?i)\bpart ([a-z]{1,4}(?:-\d)?) of (?:a )?$", t[max(0, a - 20):a])
    return p and p[1].upper(), frozenset(s.lower() for s in SECTION.findall(near)), bool(re.search(r"(?i)expire|repeal|extend|full force", near))


def touches(r, part, sections, end):
    """Could this mention of the record's act be about the record? A budget act's chapter is named every year, mostly for its other parts."""
    c = r.get("citation") or ""
    own = PART.search(c)
    if own and part:
        return own[1].upper() == part
    mine = {s.lower() for s in SECTION.findall(c)}
    if mine & sections:
        return True
    return end and bool(part is None or r.get("law_expires_date"))


def naming(data):
    """{(chapter, year) or (print number, year): [(date signed, law, part, sections, end)]} of every signed law that names an earlier act."""
    signed, out = {}, {}
    for p in glob.glob(os.path.join(data, "signed", "*.json")):          # every signed law, since a law with no records of its own can repeal or extend a duty
        for r in json.load(open(p)):
            signed[r["key"]] = r["signed_date"][:10]
    for p in glob.glob(os.path.join(T, "pipeline", "cache", "text_marked", "*.txt")):
        law = os.path.basename(p)[:-4]
        if law not in signed:
            continue
        t = re.sub(r"\s+", " ", open(p, encoding="utf-8", errors="ignore").read())
        for m in CHAPTER.finditer(t):
            out.setdefault((int(m[1]), int(m[2])), set()).add((signed[law], law, *about(t, m.start(), m.end())))
        for m in BILLS.finditer(t):
            y = re.findall(r"laws of (\d{4})", t[max(0, m.start() - 900):m.start()])
            for a, n in re.findall(r"([SA])\. ?(\d+)", m[1]):
                if y:
                    out.setdefault((a + n, int(y[-1])), set()).add((signed[law], law, None, *about(t, m.start(), m.end())[1:]))
    return out


def later_laws(r, names):
    """Laws signed after this one that name the act the record comes from, or the uncodified act its citation names."""
    y = int(r["chapter_year"])
    acts = [(r["chapter"], y), (r["matter_id"].split("-")[1], y)] + [(int(a), int(b)) for a, b in CHAPTER.findall(r.get("citation") or "")]
    return sorted({x[:2] for a in acts for x in names.get(a, ()) if x[0] > r["enactment_date"][:10] and x[1] != r["matter_id"] and touches(r, *x[2:])})


MONTH = "january|february|march|april|may|june|july|august|september|october|november|december"
THEN = re.compile(r"(?i)(?:annually|each year|every|thereafter|each (?:succeeding|following))[^|]{0,60}?\b(%s)\b|\b(%s)\b[^,;|]{0,30}(?:of each|of every|each|every|annually|thereafter)" % (MONTH, MONTH))


MONTH_DAY = re.compile(r"(?i)\b(%s)\b(?:\s+(?:%s)\b)?" % (MONTH, dr._DAY))


def other_day_after(r, f, today):
    """"by January first of 2026, and annually on or before September thirtieth thereafter": the schedule counts from the first date, but the later ones fall on another day."""
    g, when = bd.group(f, today)
    if g != "repeats" or f["n"] % 12:
        return False
    s = (r.get("deadline_text") or "") + " | " + r["quote"]
    m, names = THEN.search(s), MONTH.split("|")

    def day(d):          # (month, day of the month or None)
        return names.index(d[1].lower()) + 1, int(d[2]) if d[2] else dr._ORD.get(re.sub(r"\s", "-", (d[3] or "").lower()))
    if not m or len({day(d) for d in MONTH_DAY.finditer(s)}) < 2:
        return False
    k, d = day(MONTH_DAY.match(s, m.start(1) if m[1] else m.start(2)))
    return k != int(when[5:7]) or d is not None and d != int(when[8:10])


def unsettled_today(r, cur, table, names, today, moved=()):
    now = cur.get(r["obligation_id"])
    f = bd.fields(r, bd.note_end(r, now, today))
    e = table.get(bd.end_key(r["matter_id"], r["quote"], r.get("citation")))
    label = (now or ["none"])[0]
    if e:          # settled once: again when a law signed since names the act, or when the end the reader found has passed
        if any(l not in e.get("seen", ()) for _, l in later_laws(r, names)):          # by name and not by date: a law can reach the tracker weeks after its signing
            return "a law the reader had not seen names this act"
        if not e["live"]:
            return None
        if any(d and e["checked"] <= d < today for d in (e.get("ends"), (f or {}).get("e"), now[4] if len(now or ()) > 4 else None)):
            return "the end found has passed"
        return "the words have left the statute since a reader looked" if label == "gone" and e.get("label", "gone") != "gone" else None
    if f and len(now or ()) > 4 and now[4] < today and bd.group(bd.extended(dict(f), 1, today), today)[0] in ("once", "repeats"):
        return "the State's note in the statute says it ended on " + now[4]
    if label in ("gone", "reworded") and (dt.date.fromisoformat(today) - dt.date.fromisoformat(r["enactment_date"][:10])).days < 90:
        label = "same"          # the State's own copy of the statute runs some weeks behind a new law
    f = bd.extended(f, {"same": 1, "close": 2}.get(label), today)
    g = bd.group(f, today)[0] if f else None
    if g == "repeats" and other_day_after(r, f, today):
        return "after the first date the law names another day of the year"
    if g in ("once", "repeats"):
        if label in ("gone", "reworded", "moved", "close"):
            return "the words no longer stand as enacted"
        if r["obligation_id"] in moved:
            return "the words that set the date no longer stand in the section"
        if label == "none" and later_laws(r, names):
            return "a later law names this act"
    return "its end has passed" if g == "ended" and f["e"] < today and later_laws(r, names) else None


def todo(recs, ok, read, today, cur=None, table=None, names=None, moved=()):
    rows = [("stated", r) for r in recs if stated(r, ok)] + [("ends", r) for r in recs if may_end(r, read, today, table or ())]
    if names is not None:
        rows += [("today", dict(r, asked=why)) for r in recs for why in [unsettled_today(r, cur, table, names, today, moved)] if why]
    return rows


def main(argv=None):
    import datetime
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("list", "check", "ok", "end", "today"))
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--packet", action="store_true"); ap.add_argument("--night"); ap.add_argument("--data-dir", default=os.path.join(T, "data"))
    ap.add_argument("--date"); ap.add_argument("--ends"); ap.add_argument("--months", type=int); ap.add_argument("--by"); ap.add_argument("--restated-in"); ap.add_argument("--on", default=datetime.date.today().isoformat())
    a = ap.parse_args(argv)
    todayf = os.path.join(a.data_dir, "deadline_today.json")
    table = json.load(open(todayf)) if os.path.exists(todayf) else {"records": []}
    okf, endf = os.path.join(a.data_dir, "deadline_ok.json"), os.path.join(a.data_dir, "deadline_ends.json")
    recs = list(duties(a.data_dir))
    ok = set(json.load(open(okf))["keys"]) if os.path.exists(okf) else set()
    ends = json.load(open(endf)) if os.path.exists(endf) else {"records": []}
    if a.cmd in ("ok", "end", "today"):
        by = {r["obligation_id"]: r for r in recs}
    if a.cmd == "ok":
        ok |= {key(by[i]) for i in a.ids}
        json.dump({"keys": sorted(ok)}, open(okf, "w"), indent=0)
        print("settled %d, %d in all" % (len(a.ids), len(ok)))
        return 0
    if a.cmd == "end":
        if any(bd.end_key(e["law"], e["quote"], e.get("citation")) == bd.end_key(by[a.ids[0]]["matter_id"], by[a.ids[0]]["quote"], by[a.ids[0]].get("citation")) for e in table["records"]):
            print("%s has an answer under today, which wins: use the today command with --ends" % a.ids[0])
            return 1
        r, day = by[a.ids[0]], None if a.ids[1] == "none" else datetime.date.fromisoformat(a.ids[1]).isoformat()
        ends["records"] = [e for e in ends["records"] if bd.end_key(e["law"], e["quote"], e.get("citation")) != bd.end_key(r["matter_id"], r["quote"], r.get("citation"))]
        ends["records"].append({"law": r["matter_id"], "obligation_id": r["obligation_id"], "quote": r["quote"], "citation": r.get("citation"), "ends": day, "words": a.ids[2] if len(a.ids) > 2 else None})
        ends["records"].sort(key=lambda e: e["obligation_id"])
        json.dump(ends, open(endf, "w"), indent=1, ensure_ascii=False)
        print("end of %s: %s" % (r["obligation_id"], day or "none"))
        return 0
    if a.cmd == "today":
        r, live = by[a.ids[0]], {"yes": True, "no": False}[a.ids[1]]
        e = {"law": r["matter_id"], "obligation_id": r["obligation_id"], "quote": r["quote"], "citation": r.get("citation"), "live": live, "checked": a.on,
             "words": a.ids[2] if len(a.ids) > 2 else None}
        k = bd.end_key(e["law"], e["quote"], e["citation"])
        old = next((x for x in table["records"] if bd.end_key(x["law"], x["quote"], x.get("citation")) == k), {})
        if live and old.get("live"):          # a second look keeps what the first one found unless it is given again
            e.update({f: old[f] for f in ("date", "months", "ends", "by") if f in old})
        curf = os.path.join(a.data_dir, "current_text.json")
        if not live and old and not old["live"]:
            e["dead_since"] = old.get("dead_since", old["checked"])          # a second "no" does not move the day the duty was found gone
        e["label"] = ((json.load(open(curf))["records"] if os.path.exists(curf) else {}).get(r["obligation_id"]) or ["none"])[0]
        e["seen"] = sorted({l for _, l in later_laws(r, naming(a.data_dir))})
        for f in ("date", "ends"):
            if getattr(a, f):
                e[f] = None if getattr(a, f) == "none" else datetime.date.fromisoformat(getattr(a, f)).isoformat()
        if live and (a.restated_in or old.get("restated_in")):
            e["restated_in"] = a.restated_in or old["restated_in"]
        if live and not a.ends and (bd.fields(r) or {}).get("e"):
            print("note: the stored last day %s stays; pass --ends DATE or --ends none to change it" % bd.fields(r)["e"])
        if a.months is not None:
            e["months"] = a.months
        if a.by:
            if a.by not in {x["key"] for p in glob.glob(os.path.join(a.data_dir, "signed", "*.json")) for x in json.load(open(p))}:
                print("no signed law %s; nothing stored" % a.by)
                return 1
            e["by"] = a.by
        table["records"] = sorted([x for x in table["records"] if bd.end_key(x["law"], x["quote"], x.get("citation")) != k] + [e], key=lambda x: x["obligation_id"])
        json.dump(table, open(todayf, "w"), indent=1, ensure_ascii=False)
        print("today, %s: %s" % (r["obligation_id"], "in force" if live else "no longer in force"))
        return 0
    curf = os.path.join(a.data_dir, "current_text.json")
    now = json.load(open(curf)) if os.path.exists(curf) else {}
    cur = now.get("records", {})
    settled = {bd.end_key(e["law"], e["quote"], e.get("citation")): e for e in table["records"]}
    rows = todo(recs, ok, {bd.end_key(e["law"], e["quote"], e.get("citation")) for e in ends["records"]}, a.on, cur, settled, naming(a.data_dir), set(now.get("date_words_gone", ())))
    n = [sum(1 for k, _ in rows if k == w) for w in ("stated", "ends", "today")]
    print("deadlines: %d record(s) need a reader (%d with a stated date and no deadline, %d repeating ones that may end, %d whose place in today's law is not settled)" % (len(rows), *n))
    if a.cmd == "list":
        for k, r in rows:
            print("### %s | %s | %s | %s | signed %s, effective %s" % (k, r["obligation_id"], r["agency"], r.get("citation"), r["enactment_date"][:10], r["effective_date"]))
            if k == "today":
                print("  why asked:", r["asked"])
            if a.packet:
                near, act = context(r)
                print("SUMMARY: %s\nQUOTE: %s\nSTORED: %s %s %s | %s\nLAW: %s\nEFFECTIVE CLAUSE: %s\n" % (r["action_summary"], r["quote"], r["deadline_kind"], r["deadline_date"], r["recurrence"], r["deadline_text"], near, act))
        return 0
    if rows and a.night:
        sys.path.insert(0, HERE)
        import backlog
        path = os.path.join(HERE, "backlog.json")
        if not any(i.get("class", "").startswith("Deadline needs a reader") and i.get("status") != "done" for i in backlog.load(path)["items"]):
            backlog.add(path, a.night, "Deadline needs a reader", [r["obligation_id"] for _, r in rows], len(rows), "quality/deadline_check.py says how: a judged date in data/deadline_judged.json, or its end or ok command")
    return 0


if __name__ == "__main__":
    sys.exit(main())
