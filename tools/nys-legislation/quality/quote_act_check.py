#!/usr/bin/env python3
"""Standing check for B307 (Dec 30 2026): every record's page shows the law's words for the act, not only the words the law changed.

A quote trimmed to 60 words around the new matter can lose "the commissioner may sell". Such a record needs an entry in data/quote_leads.json: a `lead`
(the law's own words for the act, word for word, at most 48 words, never cut right after "no", "not", "unless" or "except"), or `outside` (the act prints
only a list item), or a line in `no_lead` with the reason. A second model checks each lead against the summary before it is stored.
Usage: quote_act_check.py list [--packet]     the records that still need one (--packet prints what a reader needs)
       quote_act_check.py check --night N     adds one backlog item when any do, so a later night cannot close without settling them
Exit 0 always for list; check exits 0 after adding the item."""
import argparse, glob, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
T = os.path.dirname(HERE)
LEADS = os.path.join(T, "data", "quote_leads.json")
MODAL = re.compile(r"\b(?:shall|must|may|will|authoriz\w+|empower\w*|direct\w+|requir\w+|responsib\w+|entitled|permitted|is to|are to|expire\w*|repeal\w*|appropriated|hereby|duty|effect|effective)\b", re.I)


def stem(w):
    return re.sub(r"(?:ing|ed|es|s|e|y|ies|ion|ation)$", "", w.lower())[:6]


def toks(s):
    return [stem(w) for w in re.findall(r"[A-Za-z]{3,}", re.sub(r"\{\{|\}\}", "", s or ""))]


STOP = set(toks("the and for with that this from its their any such now through not under other than each into until upon"))


def lacks_act(r):
    """No word of command or grant in the quote, and neither of the summary's first two words (its verb) anywhere in it. A quote that opens with the act ('issue a certificate') passes."""
    q = re.sub(r"\{\{|\}\}", "", r.get("quote") or "")
    if MODAL.search(q):
        return False
    words = [x for x in toks(r.get("action_summary"))[:4] if x not in STOP]
    opening = toks(" ".join(re.sub(r"^\W*(?:\(?[a-z0-9ivx]{1,4}[).]\s*)+", "", q).split()[:7]))
    return bool(words) and not set(words[:3]) & set(opening) and not set(words[:2]) & set(toks(q))


def records(data):
    for kind in ("duties", "powers"):
        for p in sorted(glob.glob(os.path.join(data, kind, "*.json"))):
            d = json.load(open(p))
            yield from d.get("obligations") or d.get("powers") or []


def todo(recs, leads):
    done = {(v["obligation_id"].rsplit("-", 1)[0], v["quote"]) for v in leads.get("no_lead", [])}
    return [r for r in recs if lacks_act(r) and not r.get("quote_lead") and r.get("quote_lead_place") != "outside" and (r["matter_id"], r["quote"]) not in done]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("list", "check"))
    ap.add_argument("--packet", action="store_true"); ap.add_argument("--night"); ap.add_argument("--data-dir", default=os.path.join(T, "data"))
    a = ap.parse_args(argv)
    rows = todo(records(a.data_dir), json.load(open(LEADS)) if os.path.exists(LEADS) else {})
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
            backlog.add(path, a.night, "Quote leaves out the act", [r["obligation_id"] for r in rows], len(rows), "quality/quote_act_check.py says how: add a lead, outside or no_lead entry to data/quote_leads.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
