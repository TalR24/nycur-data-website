#!/usr/bin/env python3
"""Queue of fix items (quality/backlog.json). A night's builder gets at most 5 open items (`list --next`); the rest wait.
Usage: backlog.py add --night N --class TEXT [--instances ID,ID] [--count N] [--rule TEXT] [--id ID]
       backlog.py list [--all | --next]      backlog.py done ID [--night N] [--note TEXT]   [--file PATH]
       backlog.py carry ID --night N --note TEXT      backlog.py wait ID --night N --note TEXT      backlog.py reopen ID --night N --note TEXT
       backlog.py check --night N      exit 1 while an item from an earlier night is neither done, carried tonight nor waiting on Tal (night_close.py runs it)"""
import argparse
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
NEXT_LIMIT = 5
CARRY_LIMIT = 3          # after this many nights the close says so, and the log tells Tal


def load(path):
    if not os.path.exists(path):
        return {"items": []}
    with open(path) as f:
        return json.load(f)


def save(path, d):
    with open(path, "w") as f:
        json.dump(d, f, indent=1)
        f.write("\n")


def add(path, night, cls, instances=(), count=None, rule="", oid=None):
    d = load(path)
    ids = {i["id"] for i in d["items"]}
    oid = oid or "B%d" % (1 + max([int(i[1:]) for i in ids if i[1:].isdigit()] or [0]))
    if oid in ids:
        raise SystemExit(f"{oid} exists")
    item = {"id": oid, "added": night, "class": cls, "instances": list(instances),
            "count": count if count is not None else len(instances), "rule": rule, "status": "open"}
    d["items"].append(item)
    save(path, d)
    return item


def done(path, oid, night=None, note=None):
    d = load(path)
    for i in d["items"]:
        if i["id"] == oid:
            i["status"] = "done"
            if night:
                i["done"] = night
            if note:
                i["note"] = note
            save(path, d)
            return i
    raise SystemExit(f"{oid} not found")


def _set(path, oid, need=None, **kw):
    d = load(path)
    for i in d["items"]:
        if i["id"] == oid:
            if need and i["status"] not in need:
                raise SystemExit("%s is %s, not %s: check the id" % (oid, i["status"], " or ".join(need)))
            for k, v in kw.items():
                if v is not None:
                    i[k] = i.get(k, []) + v if isinstance(v, list) else v
            if kw.get("status") == "open":
                i.pop("done", None)
            save(path, d)
            return i
    raise SystemExit(f"{oid} not found")


def carry(path, oid, night, note):
    """Keep an item one more night, with what was tried and what is left."""
    if len((note or "").split()) < 5:
        raise SystemExit("carry needs --note: what was done tonight and what is left")
    return _set(path, oid, need=("open",), carried=[{"night": night, "note": note}])


def wait(path, oid, night, note):
    """Only for a question that is Tal's: a new ruling on what counts, or anything public, paid or about people."""
    if len((note or "").split()) < 5:
        raise SystemExit("wait needs --note: the question for Tal and the recommendation")
    return _set(path, oid, need=("open",), status="waiting", waiting_since=night, question=note)


def reopen(path, oid, night, note):
    """Back to open, dated from tonight: Tal answered, or the class came back."""
    if not (note or "").strip():
        raise SystemExit("reopen needs --note: Tal's answer, or where the class came back")
    return _set(path, oid, need=("waiting", "done"), status="open", reopened=[{"night": night, "note": note}])


def found(i):
    """The night an item is counted from: its last reopening, else the night it was found."""
    return str((i.get("reopened") or [{}])[-1].get("night") or i.get("added") or i.get("found") or "0")


def open_items(path):
    """Oldest first, then the largest: a found class is never overtaken by newer ones."""
    return sorted((i for i in load(path)["items"] if i["status"] == "open"), key=lambda i: (found(i), -(i.get("count") or 0), i["id"]))


def check(path, night):
    """Dec 28 2026 (Tal): every night clears the items earlier nights found. (failures, notes)."""
    fails, notes = [], []
    for i in open_items(path):
        if found(i)[:8] >= night[:8]:
            continue                                   # found tonight: due by the next night
        c = [x for x in i.get("carried") or [] if x["night"] >= found(i)]
        nights = {x["night"][:8] for x in c}
        if night[:8] not in nights:
            fails.append("FAIL %s (found %s) is still open: fix it, or `backlog.py carry` it with what was done, or `backlog.py wait` if only Tal can answer" % (i["id"], found(i)))
        elif len(nights) >= CARRY_LIMIT:
            notes.append("TELL TAL: %s has been carried %d nights: %s" % (i["id"], len(nights), c[-1]["note"]))
    for i in load(path)["items"]:
        if i["status"] == "waiting":
            notes.append("NEEDS TAL: %s since %s: %s" % (i["id"], i.get("waiting_since"), i.get("question")))
    return fails, notes


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["add", "list", "done", "carry", "wait", "reopen", "check"])
    ap.add_argument("id", nargs="?")
    ap.add_argument("--file", default=os.path.join(HERE, "backlog.json"))
    ap.add_argument("--id", dest="newid")
    ap.add_argument("--night")
    ap.add_argument("--class", dest="cls")
    ap.add_argument("--instances", default="")
    ap.add_argument("--count", type=int)
    ap.add_argument("--rule", default="")
    ap.add_argument("--note")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--next", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "add":
        if not (a.night and a.cls):
            ap.error("add needs --night and --class")
        r = add(a.file, a.night, a.cls, [x for x in a.instances.split(",") if x], a.count, a.rule, a.newid)
        print(json.dumps(r))
    elif a.cmd == "done":
        if not a.id:
            ap.error("done needs an id")
        print(json.dumps(done(a.file, a.id, a.night, a.note)))
    elif a.cmd in ("carry", "wait", "reopen"):
        if not (a.id and a.night):
            ap.error(a.cmd + " needs an id and --night")
        print(json.dumps({"carry": carry, "wait": wait, "reopen": reopen}[a.cmd](a.file, a.id, a.night, a.note)))
    elif a.cmd == "check":
        if not a.night:
            ap.error("check needs --night")
        fails, notes = check(a.file, a.night)
        print("\n".join(fails + notes + ["backlog: %s (%d open)" % ("FAIL" if fails else "OK", len(open_items(a.file)))]))
        return 1 if fails else 0
    else:
        items = load(a.file)["items"] if a.all else open_items(a.file)
        if a.next:
            items = items[:NEXT_LIMIT]
        for i in items:
            print(f"{i['id']:5} [{i['status']}] added {i.get('added') or i.get('found', '?')} count {i.get('count', '?')}: {i.get('class') or i.get('title')}\n      rule: {i.get('rule') or ' '.join(i.get('notes') or ['?'])[:300]}")
        print(f"{len(items)} shown, {len(open_items(a.file))} open")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
