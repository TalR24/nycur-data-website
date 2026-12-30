#!/usr/bin/env python3
"""Standing check for B307 (Dec 30 2026): every record's page shows the law's words for the act, not only the words the law changed.

A quote trimmed to 60 words around the new matter can lose "the commissioner may sell". Such a record needs an entry in data/quote_leads.json: a `lead`
(the law's own words for the act, word for word, at most 48 words, never cut right after "no", "not", "unless" or "except"), or `outside` (the act prints
only a list item), or a line in `no_lead` with the reason. A second model checks each lead against the summary before it is stored. A reader who finds that the
quote already shows the act settles it with `ok <record id> ...`, which stores the record's key in data/quote_act_ok.json. The rule for which quotes need a
reader is legislation/implementation/pipeline/quote_act.py, shared with the Council tracker.
Usage: quote_act_check.py list [--packet]     the records that still need one (--packet prints what a reader needs)
       quote_act_check.py ok ID [ID ...]      these quotes show the act by themselves: a reader said so
       quote_act_check.py check --night N     adds one backlog item when any do, so a later night cannot close without settling them
Exit 0 always for list; check exits 0 after adding the item."""
import argparse, glob, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
T = os.path.dirname(HERE)
LEADS = os.path.join(T, "data", "quote_leads.json")
OK = os.path.join(T, "data", "quote_act_ok.json")
sys.path.insert(0, os.path.join(T, "..", "legislation", "implementation", "pipeline"))
import quote_act  # noqa: E402  the rule both trackers share


def records(data):
    for kind in ("duties", "powers"):
        for p in sorted(glob.glob(os.path.join(data, kind, "*.json"))):
            d = json.load(open(p))
            yield from d.get("obligations") or d.get("powers") or []


def todo(recs, leads, ok=()):
    done = {(v["obligation_id"].rsplit("-", 1)[0], v["quote"]) for v in leads.get("no_lead", [])}
    return [r for r in quote_act.open_records(recs, set(ok)) if (r["matter_id"], r["quote"]) not in done]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("list", "check", "ok"))
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--packet", action="store_true"); ap.add_argument("--night"); ap.add_argument("--data-dir", default=os.path.join(T, "data"))
    a = ap.parse_args(argv)
    if a.cmd == "ok":
        have = json.load(open(OK)) if os.path.exists(OK) else {"keys": []}
        by = {r["obligation_id"]: r for r in records(a.data_dir)}
        have["keys"] = sorted(set(have["keys"]) | {quote_act.settled_key(by[i]) for i in a.ids})
        json.dump(have, open(OK, "w"), indent=0)
        print("settled %d, %d in all" % (len(a.ids), len(have["keys"])))
        return 0
    rows = todo(records(a.data_dir), json.load(open(LEADS)) if os.path.exists(LEADS) else {},
                json.load(open(OK))["keys"] if os.path.exists(OK) else ())
    print("quote act: %d record(s) whose quote leaves out the act" % len(rows))
    if a.cmd == "list":
        for r in rows:
            print("### %s | %s | %s | %s" % (r["obligation_id"], r["kind"], r["agency"], r.get("citation")))
            if a.packet:
                print("SUMMARY: %s\nQUOTE: %s\nLAW: pipeline/cache/text_marked/%s.txt\n" % (r["action_summary"], re.sub(r"\s+", " ", r["quote"]), r["matter_id"]))
        return 0
    if rows and a.night:
        sys.path.insert(0, HERE)
        import backlog
        path = os.path.join(HERE, "backlog.json")
        if not any(i.get("class", "").startswith("Quote leaves out the act") and i.get("status") != "done" for i in backlog.load(path)["items"]):
            backlog.add(path, a.night, "Quote leaves out the act", [r["obligation_id"] for r in rows], len(rows), "quality/quote_act_check.py says how: add a lead, outside or no_lead entry to data/quote_leads.json, or run its ok command")
    return 0


if __name__ == "__main__":
    sys.exit(main())
