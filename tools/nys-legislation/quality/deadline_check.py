#!/usr/bin/env python3
"""Standing check on deadlines (Dec 30 2026), so the timeline never shows a date nobody settled. Two questions code cannot answer:
  stated   the deadline words name a full date after signing, yet the record has no deadline. Often right (a start, a window, a cutoff), sometimes a missed one.
  ends     a duty repeats on a schedule and the words near it, or the act's own effective clause, speak of an end. Does the schedule stop, and when?
A reader answers from the law's words:
  a missed or wrong date goes into data/deadline_judged.json (law, obligation_id, quote, actor_raw, citation, summary, kind, date, recurrence, words, why);
  an answer about an end goes in with `end ID YYYY-MM-DD "words"` or `end ID none`, stored in data/deadline_ends.json;
  a duty that rightly has no deadline is settled with `ok ID [ID ...]`, stored in data/deadline_ok.json.
Usage: deadline_check.py list [--packet] | ok ID ... | end ID DATE|none [WORDS] | check --night N
Exit 0 for list; check exits 0 after adding one backlog item, so a later night cannot close without settling them."""
import argparse, glob, json, os, re, sys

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


def may_end(r, read, today):
    f = bd.fields(r)
    if not f or "n" not in f or bd.group(f, today)[0] != "repeats" or bd.end_key(r["matter_id"], r["quote"], r.get("citation")) in read:
        return False
    near, act = context(r)
    return near is not None and bool(near == "" or END.search(near) or re.search(r"(?i)expire|repeal|terminat|until", act))


def todo(recs, ok, read, today):
    return [("stated", r) for r in recs if stated(r, ok)] + [("ends", r) for r in recs if may_end(r, read, today)]


def main(argv=None):
    import datetime
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("list", "check", "ok", "end"))
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--packet", action="store_true"); ap.add_argument("--night"); ap.add_argument("--data-dir", default=os.path.join(T, "data"))
    a = ap.parse_args(argv)
    okf, endf = os.path.join(a.data_dir, "deadline_ok.json"), os.path.join(a.data_dir, "deadline_ends.json")
    recs = list(duties(a.data_dir))
    ok = set(json.load(open(okf))["keys"]) if os.path.exists(okf) else set()
    ends = json.load(open(endf)) if os.path.exists(endf) else {"records": []}
    if a.cmd in ("ok", "end"):
        by = {r["obligation_id"]: r for r in recs}
    if a.cmd == "ok":
        ok |= {key(by[i]) for i in a.ids}
        json.dump({"keys": sorted(ok)}, open(okf, "w"), indent=0)
        print("settled %d, %d in all" % (len(a.ids), len(ok)))
        return 0
    if a.cmd == "end":
        r, day = by[a.ids[0]], None if a.ids[1] == "none" else datetime.date.fromisoformat(a.ids[1]).isoformat()
        ends["records"] = [e for e in ends["records"] if bd.end_key(e["law"], e["quote"], e.get("citation")) != bd.end_key(r["matter_id"], r["quote"], r.get("citation"))]
        ends["records"].append({"law": r["matter_id"], "obligation_id": r["obligation_id"], "quote": r["quote"], "citation": r.get("citation"), "ends": day, "words": a.ids[2] if len(a.ids) > 2 else None})
        ends["records"].sort(key=lambda e: e["obligation_id"])
        json.dump(ends, open(endf, "w"), indent=1, ensure_ascii=False)
        print("end of %s: %s" % (r["obligation_id"], day or "none"))
        return 0
    rows = todo(recs, ok, {bd.end_key(e["law"], e["quote"], e.get("citation")) for e in ends["records"]}, datetime.date.today().isoformat())
    n = sum(1 for k, _ in rows if k == "stated")
    print("deadlines: %d record(s) need a reader (%d with a stated date and no deadline, %d repeating ones that may end)" % (len(rows), n, len(rows) - n))
    if a.cmd == "list":
        for k, r in rows:
            print("### %s | %s | %s | %s | signed %s, effective %s" % (k, r["obligation_id"], r["agency"], r.get("citation"), r["enactment_date"][:10], r["effective_date"]))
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
