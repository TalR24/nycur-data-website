#!/usr/bin/env python3
"""Standing check (night 20261230): one sentence of a law stored more often than the law prints it. Since Dec 30 2026 the same sentence in two provisions is two records, so a copy
that cites its provision another way ("Section 1 of the act" for "Tax Law § 210-B(26)(g)(iii)") survives the merge. Code cannot tell such a copy from one quote that covers two
list items or two courts, so a reader settles each group:
  a copy is dropped through data/recheck_record_fixes.json (law, quote, actor_raw, citation, drop, why);
  a group that is right goes in with `ok ID [ID ...]` (any one record of the group), stored in data/copies_ok.json.
Usage: copies_check.py list | ok ID ... | check --night N       (check adds one backlog item when groups are open, so a later night cannot close without settling them)"""
import argparse, collections, glob, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
T = os.path.dirname(HERE)
CLASS = "Sentence stored more often than printed"


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def records(data):
    for kind in ("duties", "powers"):
        for p in sorted(glob.glob(os.path.join(data, kind, "*.json"))):
            d = json.load(open(p))
            yield from d.get("obligations") or d.get("powers") or []


def printed(quote, text):
    """How often the law prints the quote, read with the deleted words and without them (page headers can hide a printing, which only adds a group to read)."""
    q = norm(quote)
    return max(norm(t).count(q) for t in (text, re.sub(r"\[[^\]]*\]", "", text)))


def key(law, quote, agency):
    return "%s|%s|%s" % (law, norm(quote)[:160], agency)


def groups(recs, text_of, ok=()):
    """Groups of one law, sentence and body with more records than printings and at least two citations. text_of(law) gives the marked text, or None."""
    by = collections.defaultdict(list)
    for r in recs:
        by[r["matter_id"], norm(r["quote"]), r["agency"]].append(r)
    out = []
    for (law, _q, agency), v in sorted(by.items(), key=lambda x: x[0]):
        if len(v) < 2 or len({norm(r["citation"]) for r in v}) < 2 or key(law, v[0]["quote"], agency) in ok:
            continue
        text = text_of(law)
        n = printed(v[0]["quote"], text) if text else 0
        units = {r.get("agency_unit") for r in v}
        most = max(sum(1 for r in v if r.get("agency_unit") in (u, None)) for u in units)          # two named villages are two holders; a record that names no unit can copy either
        if n and most > n:
            out.append((n, v))
    return out


def text_of(law, cache={}):
    if law not in cache:
        cache.clear()
        p = os.path.join(T, "pipeline", "cache", "text_marked", law + ".txt")
        cache[law] = open(p, encoding="utf-8").read() if os.path.exists(p) else None
    return cache[law]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("list", "ok", "check")); ap.add_argument("ids", nargs="*")
    ap.add_argument("--night"); ap.add_argument("--data-dir", default=os.path.join(T, "data"))
    a = ap.parse_args(argv)
    okf = os.path.join(a.data_dir, "copies_ok.json")
    ok = set(json.load(open(okf))["keys"]) if os.path.exists(okf) else set()
    recs = list(records(a.data_dir))
    if a.cmd == "ok":
        by = {r["obligation_id"]: r for r in recs}
        ok |= {key(by[i]["matter_id"], by[i]["quote"], by[i]["agency"]) for i in a.ids}
        with open(okf, "w") as f:
            json.dump({"note": "groups a reader found right: one quote that covers several items, bodies or provisions (quality/copies_check.py)", "keys": sorted(ok)}, f, indent=0, ensure_ascii=False)
        print("settled %d, %d in all" % (len(a.ids), len(ok)))
        return 0
    rows = groups(recs, text_of, ok)
    print("copies: %d sentence(s) stored more often than the law prints them" % len(rows))
    if a.cmd == "list":
        for n, v in rows:
            print("### %s | printed %d, stored %d | %s | %s" % (v[0]["matter_id"], n, len(v), v[0]["agency"], re.sub(r"\s+", " ", v[0]["quote"])))
            for r in v:
                print("    %s | %s | %s | %s | %s" % (r["obligation_id"], r["kind"], r.get("actor_raw"), r["citation"], r["action_summary"]))
        return 0
    if rows and a.night:
        sys.path.insert(0, HERE)
        import backlog
        path = os.path.join(HERE, "backlog.json")
        if not any(i.get("class", "").startswith(CLASS) and i.get("status") != "done" for i in backlog.load(path)["items"]):
            backlog.add(path, a.night, CLASS, [r["obligation_id"] for _, v in rows for r in v], len(rows), "quality/copies_check.py says how: drop the copy in data/recheck_record_fixes.json, or run its ok command")
    return 0


if __name__ == "__main__":
    sys.exit(main())
