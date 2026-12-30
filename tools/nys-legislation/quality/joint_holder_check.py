#!/usr/bin/env python3
"""Standing check (Dec 30 2026): "each county, city, town and village shall" is one record for each group the law names, never for one of them alone.

Two blind readers found 87 records whose actor names several kinds of local government while only one was stored: 155 holders were missing. Code cannot add them
by itself, because the words after the first can belong to a place ("any town in the county"). A record is listed when its actor names two or more groups joined
by "or" or "and" and no record of that law with the same sentence is stored for one of them. A reader reads the sentence in the law, then either
  adds a finished record per missing group to data/judged_restores.json (a copy with the group's agency fields and a new number), or
  settles it with `ok ID [ID ...]`: the other groups are not holders. Stored in data/joint_holder_ok.json by law, sentence and actor.
Usage: joint_holder_check.py list | ok ID ... | check --night N
Exit 0 for list; check exits 0 after adding one backlog item, so a later night cannot close without settling them."""
import argparse, glob, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
T = os.path.dirname(HERE)
GROUP = {"county": "Counties", "counties": "Counties", "city": "Cities", "cities": "Cities", "town": "Towns", "towns": "Towns", "village": "Villages", "villages": "Villages"}
WORD = re.compile(r"(?i)\b(%s)\b" % "|".join(GROUP))


def alnum(s):
    return re.sub(r"[^a-z0-9]+", "", re.sub(r"\{\{|\}\}", "", s or "").lower())


def key(r):
    return "%s|%s|%s|%s" % (r["matter_id"], alnum(r["quote"])[:160], alnum(r.get("actor_raw")), alnum(r.get("citation")))


def place(r):
    """The same sentence in two provisions is two duties, each with its own holders."""
    return r["matter_id"], alnum(r["quote"])[:120], alnum(r.get("citation"))


def records(data):
    for kind in ("duties", "powers"):
        for p in sorted(glob.glob(os.path.join(data, kind, "*.json"))):
            d = json.load(open(p))
            yield from d.get("obligations") or d.get("powers") or []


def missing(recs, ok=()):
    """[(record, groups its actor names that no record with the same sentence holds)]"""
    recs, held = list(recs), {}
    for r in recs:
        held.setdefault(place(r), set()).add(r["agency"])
    out = []
    for r in recs:
        actor = r.get("actor_raw") or ""
        if r["agency"] not in GROUP.values() or r.get("agency_unit") or not re.search(r"(?i)\b(?:or|and)\b", actor):
            continue
        named = {GROUP[w.lower()] for w in WORD.findall(actor)}
        have = held[place(r)]
        if len(named) > 1 and named - have and "Municipalities (all)" not in have and key(r) not in ok:
            out.append((r, sorted(named - have)))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("list", "ok", "check")); ap.add_argument("ids", nargs="*")
    ap.add_argument("--night"); ap.add_argument("--data-dir", default=os.path.join(T, "data"))
    a = ap.parse_args(argv)
    f = os.path.join(a.data_dir, "joint_holder_ok.json")
    ok = set(json.load(open(f))["keys"]) if os.path.exists(f) else set()
    recs = list(records(a.data_dir))
    if a.cmd == "ok":
        by = {r["obligation_id"]: r for r in recs}
        ok |= {key(by[i]) for i in a.ids}
        json.dump({"keys": sorted(ok)}, open(f, "w"), indent=0)
        print("settled %d, %d in all" % (len(a.ids), len(ok)))
        return 0
    rows = missing(recs, ok)
    print("joint holders: %d record(s) name a local group no record holds" % len(rows))
    if a.cmd == "list":
        for r, more in rows:
            print("### %s | %s | stored for %s | also names %s\nACTOR: %s\nQUOTE: %s\n" % (r["obligation_id"], r.get("citation"), r["agency"], ", ".join(more), r["actor_raw"], r["quote"]))
        return 0
    if rows and a.night:
        sys.path.insert(0, HERE)
        import backlog
        path = os.path.join(HERE, "backlog.json")
        if not any(i.get("class", "").startswith("A named local group has no record") and i.get("status") != "done" for i in backlog.load(path)["items"]):
            backlog.add(path, a.night, "A named local group has no record", [r["obligation_id"] for r, _ in rows], len(rows), "quality/joint_holder_check.py says how: add the missing records to data/judged_restores.json, or its ok command")
    return 0


if __name__ == "__main__":
    sys.exit(main())
