#!/usr/bin/env python3
"""Standing check (night 20270102, B327): one provision of a law stored twice with quotes that only partly overlap, or with one inside the other. It happens when a law is read twice
(a long law read whole and then in windows, a re-ask merged with the first answer) and the two readers cut the sentence differently, so copies_check.py (equal sentences) misses it.
A pair is listed when both records have one kind and one body (or one side has no named body), their quotes cover the same place in the text, the two summaries share most of their
words, and the citations do not name sibling items. Two duties that share a lead-in, two appointments and two bodies under one sentence look the same to code, so a reader settles each pair:
  a copy is dropped through data/recheck_record_fixes.json (law, quote, actor_raw, citation, drop, why);
  a pair that is right goes in with `ok ID ID`, stored in data/overlap_ok.json.
Usage: overlap_check.py list | ok ID ID [ID ID ...] | check --night N       (check adds one backlog item when pairs are open)"""
import argparse, collections, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
T = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from copies_check import norm, records          # noqa: E402

CLASS = "One provision stored twice with quotes that partly overlap"
MIN_OVERLAP, MIN_SUMMARY = 0.3, 0.3
STOP = set("the a an of to and or in for on by with any that is be as at from its their may shall each it this".split())


def words(s):
    return {w[:5] for w in re.findall(r"[a-z0-9$]+", (s or "").lower()) if w not in STOP}


def alike(a, b):
    a, b = words(a), words(b)
    return len(a & b) / max(1, len(a | b))


def path(citation):
    """'Education Law § 2590-h(2-a)(D-1)' -> ('2590-h', '2-a', 'd-1'); () when the citation has no section sign."""
    m = re.search(r"§\s*([\w.-]+)((?:\s*\([\w-]+\))*)", citation or "")
    return (m.group(1).lower(),) + tuple(x.lower() for x in re.findall(r"\(([\w-]+)\)", m.group(2))) if m else ()


def siblings(a, b):
    """True when two citations name two items of one list ('(2)(a)' and '(2)(b)')."""
    a, b = path(a), path(b)
    return bool(a and b) and a[0] == b[0] and any(x != y for x, y in zip(a, b))


def same_provision(a, b):
    """True when two citations name one provision, or one names the unit that holds the other ('§ 376-a(4)' and '§ 376-a(4)(E)')."""
    p, q = path(a), path(b)
    if p and q:
        return all(x == y for x, y in zip(p, q))
    nums = [set(re.findall(r"\b\d+[a-z-]*\b|\b[A-Z]{1,3}\b", c or "")) for c in (a, b)]
    return bool(nums[0]) and nums[0] == nums[1]


def places(quote, texts):
    """Where the law prints the quote: {(reading, start, end)}, first in the text without its deleted words, then as printed."""
    q = norm(quote)
    for k, t in enumerate(texts):
        out, i = set(), t.find(q) if q else -1
        while i >= 0:
            out.add((k, i, i + len(q)))
            i = t.find(q, i + 1)
        if out:
            return out
    return set()


def overlap(a, b):
    """Share of the shorter quote that covers the same place as the other."""
    return max([(min(e, h) - max(s, g)) / min(e - s, h - g) for k, s, e in a for m, g, h in b if k == m] or [0])


def key(x, y):
    return "%s|%s" % (x["matter_id"], "|".join(sorted("%s~%s" % (norm(r["quote"])[:120] + norm(r["quote"])[-40:], norm(r["action_summary"])[:60]) for r in (x, y))))


def pairs(recs, text_of, ok=()):
    by = collections.defaultdict(list)
    for r in recs:
        by[r["matter_id"], r["kind"]].append(r)
    out = []
    for (law, _k), v in sorted(by.items()):
        hits = [(x, y) for i, y in enumerate(v) for x in v[:i]
                if (x["agency"] == y["agency"] or "Unspecified" in (x["agency"], y["agency"])) and norm(x["quote"]) != norm(y["quote"])
                and not siblings(x["citation"], y["citation"]) and alike(x["action_summary"], y["action_summary"]) >= MIN_SUMMARY] if len(v) > 1 else []
        text = text_of(law) if hits else None
        if not text:
            continue
        texts, seen = (norm(re.sub(r"\[[^\]]*\]", "", text)), norm(text)), {}
        for x, y in hits:
            a, b = (seen.setdefault(r["quote"], places(r["quote"], texts)) for r in (x, y))
            if overlap(a, b) < MIN_OVERLAP or not (len(a) == len(b) == 1 or same_provision(x["citation"], y["citation"])):
                continue          # a sentence printed in several sections is several provisions unless the two citations agree
            if key(x, y) not in ok:
                out.append((x, y))
    return out


def text_of(law):
    p = os.path.join(T, "pipeline", "cache", "text_marked", law + ".txt")
    return open(p, encoding="utf-8").read() if os.path.exists(p) else None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("list", "ok", "check")); ap.add_argument("ids", nargs="*")
    ap.add_argument("--night"); ap.add_argument("--data-dir", default=os.path.join(T, "data"))
    a = ap.parse_args(argv)
    okf = os.path.join(a.data_dir, "overlap_ok.json")
    ok = set(json.load(open(okf))["keys"]) if os.path.exists(okf) else set()
    recs = list(records(a.data_dir))
    if a.cmd == "ok":
        by = {r["obligation_id"]: r for r in recs}
        new = {key(by[i], by[j]) for i, j in zip(a.ids[::2], a.ids[1::2])}
        with open(okf, "w") as f:
            json.dump({"note": "pairs a reader found to be two records: a shared lead-in, two appointments, two bodies (quality/overlap_check.py)", "keys": sorted(ok | new)}, f, indent=0, ensure_ascii=False)
        print("settled %d, %d in all" % (len(new), len(ok | new)))
        return 0
    rows = pairs(recs, text_of, ok)
    print("overlaps: %d pair(s) of records with one place in the law and like summaries" % len(rows))
    if a.cmd == "list":
        for x, y in rows:
            print("### %s %s" % (x["matter_id"], x["kind"]))
            for r in (x, y):
                print("    %s | %s / %s | %s | %s | %s || %s" % (r["obligation_id"], r["agency"], r.get("agency_unit"), r.get("actor_raw"), r["citation"], r["action_summary"], re.sub(r"\s+", " ", r["quote"])))
    elif rows and a.night:
        import backlog
        bp = os.path.join(HERE, "backlog.json")
        if not any(i.get("class", "").startswith(CLASS) and i.get("status") != "done" for i in backlog.load(bp)["items"]):
            backlog.add(bp, a.night, CLASS, [r["obligation_id"] for p in rows for r in p][:40], len(rows), "quality/overlap_check.py says how: drop the copy in data/recheck_record_fixes.json, or run its ok command")
    return 0


if __name__ == "__main__":
    sys.exit(main())
