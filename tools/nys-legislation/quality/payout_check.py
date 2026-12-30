#!/usr/bin/env python3
"""Standing check (night 20261230): a new clause that orders the comptroller to pay out an appropriation or a fund, with no stored record. "Such moneys shall be payable on the audit and
warrant of the comptroller" is the comptroller's duty (Dec 1 ruling 3), and nine such clauses in five laws had been left out by the extraction.
A clause counts when its own words are new matter in {{ }}, or when it stands in an act section that opens "The sum of" and so amends nothing. A reprinted clause never counts.
Add a missing one to data/passage_additions.json (the entries tagged 20261230 show the form), or name the law and the reason in data/payout_ok.json.
Usage: payout_check.py list | check --night N       (check adds one backlog item, so a later night cannot close without settling it)"""
import argparse, collections, glob, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
T = os.path.dirname(HERE)
CLASS = "Payout clause of the comptroller without a record"
CLAUSE = re.compile(r"(?i)\b(?:such |the )?mon(?:ies|eys) shall be payable\b[^.]{0,420}?\baudit and warrant of the (?:state )?comptroller")
SECTION = re.compile(r"(?:§|\bSection) ?\d+[a-z-]*\. ")


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def clauses(text):
    """The payout clauses in new matter, as printed (deleted words left out)."""
    x = re.sub(r"\s+", " ", re.sub(r"\[[^\]]*\]", "", text))
    out = []
    for m in CLAUSE.finditer(x):
        pre = x[:m.start()]
        braced = pre.rfind("{{") > pre.rfind("}}")
        head = [s.end() for s in SECTION.finditer(pre)][-1:]
        if braced or (head and x[head[0]:].startswith("The sum of")):
            out.append(re.sub(r"\{\{|\}\}", "", m.group(0)))
    return out


def missing(text, quotes):
    """Clauses with no stored quote that holds their opening words; a sentence printed twice needs two records."""
    have, seen, out = [norm(q) for q in quotes], collections.Counter(), []
    for c in clauses(text):
        k = norm(c)[:60]
        seen[k] += 1
        if sum(1 for q in have if k in q or q in norm(c)) < seen[k]:
            out.append(c)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("list", "check")); ap.add_argument("--night"); ap.add_argument("--data-dir", default=os.path.join(T, "data"))
    a = ap.parse_args(argv)
    okf = os.path.join(a.data_dir, "payout_ok.json")
    ok = json.load(open(okf))["laws"] if os.path.exists(okf) else {}
    quotes = collections.defaultdict(list)
    for kind in ("duties", "powers"):
        for p in glob.glob(os.path.join(a.data_dir, kind, "*.json")):
            d = json.load(open(p))
            for r in d.get("obligations") or d.get("powers") or []:
                quotes[r["matter_id"]].append(r["quote"])
    rows, seen = [], 0
    for law in sorted(quotes):
        p = os.path.join(T, "pipeline", "cache", "text_marked", law + ".txt")
        text = open(p, encoding="utf-8").read() if os.path.exists(p) else ""
        if "warrant" not in text or law in ok:
            continue
        seen += len(clauses(text))
        rows += [(law, c) for c in missing(text, quotes[law])]
    print("payout clauses: %d in new matter, %d without a record" % (seen, len(rows)))
    if a.cmd == "list":
        for law, c in rows:
            print("### %s | %s" % (law, c))
        return 0
    if rows and a.night:
        sys.path.insert(0, HERE)
        import backlog
        path = os.path.join(HERE, "backlog.json")
        if not any(i.get("class", "").startswith(CLASS) and i.get("status") != "done" for i in backlog.load(path)["items"]):
            backlog.add(path, a.night, CLASS, [law for law, _ in rows], len(rows), "quality/payout_check.py says how: add the record to data/passage_additions.json, or name the law in data/payout_ok.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
