#!/usr/bin/env python3
"""Standing check (night 20261231; B311, B312): six kinds of stored record that are right only part of the time, so a reader settles each new one.
  deletion:  extends_existing, and every place the law prints the quote holds deleted words and no new ones. Real when the deletion widens the body's own duty or power;
             not a record when it only drops a consulted body, tidies wording, narrows the duty or widens a private person's right (54 of the first 178 were not).
  reference: a power whose quote names an official only in "approved by the", "prescribed by the" and the like, with no may, shall, must, power or authority of its own.
             Real when a lead-in such as "the board shall have power to" governs it; not a record when it is a definition, a condition or a private party's act.
  co-holder: extends_existing, a sentence stored for several bodies whose new words name another of them and not this one. Real when the new words also change this body's own act;
             not a record when it already held the duty (Dec 17 ruling; 11 of the first 32 were not).
  form:      a sentence that names its stored body only as the one whose form, manner or format is used ("the registration shall be in such form as the superintendent prescribes").
             Real when a public body files the paper, or the sentence orders the body to do more, or its subject is the form itself; not a record when a private party files it
             (X-23, Tal, Dec 31 2026; 95 of the first 248 were not).
  coverage:  a line of the Medicaid coverage list (Social Services Law 365-a (2), (3), (5) or (6)) that names no body acting. Not a record when it only adds or limits a covered service
             (Tal, Dec 31 2026, B322; 23 were dropped); real when it orders a process or spending.
  filing:    "such other information as the superintendent may require", the last item of a list of what a paper holds, with no other order in the quote. Not a record when a private party
             files the paper (X-23; 7 of the first 7 on Jan 2 2027); real when a public body files it.
A wrong one is dropped through data/recheck_record_fixes.json (law, quote, actor_raw, citation, drop, why); a right one goes in with `ok ID [ID ...]`, stored in data/bare_reference_ok.json.
Usage: bare_reference_check.py list | ok ID ... | check --night N       (check adds one backlog item when records are open, so a later night cannot close without settling them)"""
import argparse, collections, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
T = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from copies_check import norm, records, text_of

CLASS = "A record that rests on a deletion or a reference"
REFERENCE = re.compile(r"\b(?:promulgated|authorized|approved|prescribed|adopted|established) by the\b", re.I)
OWN_WORDS = re.compile(r"\b(?:may|shall|must|powers?|authority|authorized to)\b", re.I)


FORM = re.compile(r"\b(?:on|in|upon|using|with)\s+(?:such\s+|the\s+|an?\s+)?(?:standard\s+)?(?:forms?|manner|format)\b.{0,60}?"
                  r"\b(?:prescrib|provid|approv|promulgat|furnish|specif|requir|determin|designat|direct|deem|develop|acceptab|satisfact)", re.I | re.S)
VOUCHER = re.compile(r"\b(?:audit and warrant|vouchers?)\b", re.I)     # a payment on the comptroller's warrant is no private party's paper
ARTICLE = re.compile(r"^(?:the|such|said|all|each|any)\s+")
BODY_FORM = re.compile(r"\b(?:prescrib|provid|approv|promulgat|furnish|specif|requir|determin|designat|establish|set\s+forth|creat|develop)\w*(?:,?\s+(?:and|or)\s+\w+)?,?\s+(?:by|in\s+(?:the\s+)?rules)\b|\b(?:acceptable|satisfactory)\s+to\b"
                       r"|\b(?:may|shall)\s+(?:be\s+)?(?:\w+\s+)?(?:prescrib|specif|requir|determin|designat|direct|establish)"
                       r"|\bas\s+(?:the|such|said)\s+[\w ,'-]{3,80}?\s(?:prescribes|requires|determines|specifies|directs|designates|approves)\b", re.I)
ABOUT_FORM = re.compile(r"prescrib|form|content", re.I)


def body_only_named(who, q):
    """Every mention of the body receives something or has its form used, and none is the subject of a verb ("an owner shall file with the department a report, in a form
    prescribed by the department"). A verb after "prescribed by the department" belongs to the paper, not to the body."""
    low = q.lower()
    for k in re.finditer(re.escape(who), low):
        before, after = low[max(0, k.start() - 60):k.start()], low[k.end():]
        if re.search(r"\b(?:prescribed|provided|approved|promulgated|furnished|specified|required|determined|designated|established|created|developed)\s+by\s+(?:the|such|said)?\s*$", before) \
                or re.search(r"\bas\s+(?:the|such|said)?\s*$", before):
            continue
        if (not re.search(r"\b(?:with|to|by|of|from|for|and|or|notify|inform|advise|provide|furnish|give|send)\s+(?:the|such|said|any)?\s*$", before)
                or re.match(r"\s*(?:,[^,]{0,40},)?\s*(?:shall|may|must|will|is authorized)\b", after)):
            return False
    return True


def form_only(r):
    """The stored body stands only after the words about the form, or nowhere while the summary is about the form."""
    q = " ".join(r["quote"].split())
    m, who = FORM.search(q), ARTICLE.sub("", " ".join((r.get("actor_raw") or "").split()).lower())
    if not m or VOUCHER.search(q):
        return False
    if who and who in q[:m.start()].lower():
        return bool(BODY_FORM.search(q[m.start():])) and body_only_named(who, q)
    return bool(who and who in q[m.start():].lower() or ABOUT_FORM.search((r.get("action_summary") or "")[:60]))


FILING = re.compile(r"\bsuch\s+other\s+(?:information|data|documents?|documentation|materials?)\s+(?:as|that)\s+(?:the|such|said)\s+[\w ,'-]{3,60}?\s(?:may|shall)\s+(?:\w+\s+)?(?:require|request|prescribe)", re.I)


def filing_item(r):
    q = " ".join(r["quote"].split())
    return r.get("kind") == "power" and bool(FILING.search(q)) and len(re.findall(r"\b(?:may|shall|must|authorized)\b", q, re.I)) == 1


COVERAGE_LIST = re.compile(r"^Social Services Law § 365-a\s?\((?:2|3|5|6)\)")
BODY_ACTS = re.compile(r"\b(?:commissioners?|department|state|director|office|agency|agencies|district|districts)\b[^.;]{0,80}?\b(?:shall|may|must|will|is authorized|are authorized)\b", re.I)


def coverage_only(r):
    q = " ".join(r["quote"].split())
    # a body named after "by", "of", "in" or "to" approves or houses the service and is not the one the verb orders
    acts = any(not re.search(r"\b(?:by|of|in|to|from|with)\s+(?:the|a|an|any|such)?\s*(?:[\w-]+\s+){0,1}$", q[:m.start()], re.I) for m in BODY_ACTS.finditer(q))
    return r.get("kind") == "duty" and bool(COVERAGE_LIST.search(r.get("citation") or "")) and not acts


def key(r):
    return "%s|%s|%s" % (r["matter_id"], norm(r["quote"])[:160], r["agency"])


def index(text):
    """(the letters and digits of the law as amended, the place of each in the marked text)."""
    place = [m.start() for m in re.finditer(r"\[[^\]]*\]|[A-Za-z0-9]", text) if m.end() - m.start() == 1]
    return "".join(text[i].lower() for i in place), place


def spans(quote, idx, text):
    plain, place = idx
    q = norm(quote)
    out, p = [], plain.find(q) if q else -1
    while p >= 0:
        out.append((place[p], place[p + len(q) - 1] + 1))
        p = plain.find(q, p + 1)
    return out


def bare_deletion(quote, idx, text):
    """Every printing of the quote holds a deletion of words, and none holds new matter. A number that follows the deletion is a replaced amount (2009-2015 texts do not mark it as new)."""
    found = spans(quote, idx, text)
    hit = False
    for a, b in found:
        s = text[a:b]
        if "{{" in s or "}}" in s or text.rfind("{{", 0, a) > text.rfind("}}", 0, a):
            return False
        hit = hit or any(re.search(r"[A-Za-z0-9]", m.group()) and not re.match(r"\s*[$(]?\s*\d", s[m.end():]) for m in re.finditer(r"\[[^\]]*\]", s))
    return hit


def bare_reference(r):
    return r.get("kind") == "power" and bool(REFERENCE.search(r["quote"])) and not OWN_WORDS.search(r["quote"])


def new_words(a, b, text):
    """The letters and digits of the new matter in text[a:b], deletions left out, a "|" between pieces."""
    new, out = text.rfind("{{", 0, a) > text.rfind("}}", 0, a), []
    for p in re.split(r"(\{\{|\}\}|\[[^\]]*\])", text[a:b]):
        if p in ("{{", "}}"):
            new = p == "{{"
        elif not p.startswith("["):
            out.append(norm(p) if new else "|")
    return "".join(out)


def unchanged_coholder(r, group, idx, text):
    """The quote is printed once, a sibling's actor phrase stands in its new words, and this record's does not."""
    if len({x["agency"] for x in group}) < 2:
        return False
    found = spans(r["quote"], idx, text)
    if len(found) != 1:
        return False
    new = new_words(*found[0], text)
    named = lambda x: bool(norm(x.get("actor_raw"))) and norm(x.get("actor_raw")) in new
    return not named(r) and any(named(x) for x in group)


def open_records(recs, text_of, ok=()):
    by, same = collections.defaultdict(list), collections.defaultdict(list)
    for r in recs:
        same[r["matter_id"], norm(r["quote"])].append(r)
        if (r.get("extends_existing") or bare_reference(r) or form_only(r) or coverage_only(r) or filing_item(r)) and key(r) not in ok:
            by[r["matter_id"]].append(r)
    out = []
    for law in sorted(by):
        text = text_of(law)
        idx = index(text) if text and any(r.get("extends_existing") for r in by[law]) else None
        for r in by[law]:
            if bare_reference(r):
                out.append(("reference", r))
            elif form_only(r):
                out.append(("form", r))
            elif filing_item(r):
                out.append(("filing", r))
            elif coverage_only(r):
                out.append(("coverage", r))
            elif idx and bare_deletion(r["quote"], idx, text):
                out.append(("deletion", r))
            elif idx and unchanged_coholder(r, same[law, norm(r["quote"])], idx, text):
                out.append(("co-holder", r))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("list", "ok", "check")); ap.add_argument("ids", nargs="*")
    ap.add_argument("--night"); ap.add_argument("--data-dir", default=os.path.join(T, "data"))
    a = ap.parse_args(argv)
    okf = os.path.join(a.data_dir, "bare_reference_ok.json")
    ok = set(json.load(open(okf))["keys"]) if os.path.exists(okf) else set()
    recs = list(records(a.data_dir))
    if a.cmd == "ok":
        by = {r["obligation_id"]: r for r in recs}
        ok |= {key(by[i]) for i in a.ids}
        with open(okf, "w") as f:
            json.dump({"note": "records a reader found right (quality/bare_reference_check.py)", "keys": sorted(ok)}, f, indent=0, ensure_ascii=False)
        print("settled %d, %d in all" % (len(a.ids), len(ok)))
        return 0
    rows = open_records(recs, text_of, ok)
    print("bare references: %d record(s) rest on a deletion, a reference, a co-holder, a form or a Medicaid coverage line and no reader has settled them" % len(rows))
    if a.cmd == "list":
        for kind, r in rows:
            print("%s | %s | %s | %s | %s | %s" % (kind, r["obligation_id"], r["kind"], r["agency"], r["citation"], re.sub(r"\s+", " ", r["quote"])))
        return 0
    if rows and a.night:
        import backlog
        path = os.path.join(HERE, "backlog.json")
        if not any(i.get("class", "").startswith(CLASS) and i.get("status") != "done" for i in backlog.load(path)["items"]):
            backlog.add(path, a.night, CLASS, [r["obligation_id"] for _, r in rows], len(rows), "quality/bare_reference_check.py says how: drop it in data/recheck_record_fixes.json, or run its ok command")
    return 0


if __name__ == "__main__":
    sys.exit(main())
