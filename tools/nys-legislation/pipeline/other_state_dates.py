"""Acts that start only when another state enacts a matching law (B288, Dec 25 2026).

"This act shall take effect upon the enactment into law by the state of New Jersey of legislation having an identical effect with this act, but if the
state of New Jersey shall have already enacted such legislation, this act shall take effect immediately" has no start date of its own. The general
reader took the "immediately" of its second half. Here the date is the later of New York's signing and the other state's enactment when
data/other_state_laws.json holds a proven enactment for the law, else it stays open (rule "on_other_state").
Four forms: the whole act, sections it names, one Part of a budget law, and one body ("with respect to the Port Authority ...")."""
import json, re
from pathlib import Path

FILE = Path(__file__).resolve().parent.parent / "data" / "other_state_laws.json"
_WHEN = r"shall take effect (?:only )?(?:up)?on the enactment into law by the state of ([A-Z]\w+(?: (?:Jersey|Hampshire|Mexico|Carolina|Dakota|Island|Virginia))?)"
ACT = re.compile(r"(?<!Jersey, )\b[Tt]his act " + _WHEN)
SECTIONS = re.compile(r"\b(sections? [\w,\s-]+? of this act) " + _WHEN, re.I)
WITH_THEM = re.compile(r"\b(sections? (?:(?!shall\b)[\w,\s-])+? of this act) shall take effect when sections? [\w,\s-]+? of this act take effect", re.I)
BODY = re.compile(r"\bwith respect to the port authority of New York and New Jersey, this act " + _WHEN, re.I)
NOT_SUBJECT = re.compile(r"\bport authority of New York and New Jersey shall not be subject to the provisions of this act until the date of enactment into law by the state of ([A-Z]\w+(?: Jersey)?)", re.I)
_TABLE = [None]


def table():
    if _TABLE[0] is None:
        _TABLE[0] = json.load(open(FILE))["laws"] if FILE.exists() else {}
    return _TABLE[0]


def _flat(s):
    return re.sub(r"\s+", " ", (s or "").replace("{{", "").replace("}}", "")).strip()


def own_clause(raw, text):
    """The act's closing section in full: the reader keeps only the last lettered paragraph of a clause that opens with '(a)' (2019-A8126)."""
    c = _flat(raw)
    if re.match(r"\([a-z]\) ", c):
        t = _flat((text or "")[-9000:])
        heads = [m.start() for m in re.finditer(r"§ \d+\. ", t)]
        if heads and t.find(c[:80]) > heads[-1]:
            return t[heads[-1]:]
    return c


def start(key, signed, part=None, tab=None):
    """(date, rule, note) once the other state's law is proven, else (None, "on_other_state", None)."""
    hit = (table() if tab is None else tab).get(key + (":" + part if part else ""))
    if hit and hit.get("enacted"):
        return max(str(signed)[:10], hit["enacted"]), "other_state_enacted", hit.get("citation")
    return None, "on_other_state", None


def read(clause):
    """What the clause makes wait: {"act": state} | {"sections": [names], "state"} | {"body": "PANYNJ", "state"} | None."""
    m = BODY.search(clause) or NOT_SUBJECT.search(clause)
    if m:
        return {"body": "PANYNJ", "state": m.group(1)}
    m = SECTIONS.search(clause)
    if m:
        return {"sections": [m.group(1)] + [w.group(1) for w in WITH_THEM.finditer(clause)], "state": m.group(2)}
    m = ACT.search(clause)
    return {"act": True, "state": m.group(1)} if m else None


def _mark(entry, what, key, signed, part=None, tab=None):
    d, rule, note = start(key, signed, part, tab)
    dep = "enactment of a matching law by the state of %s" % what["state"]
    if what.get("body"):
        entry["body_condition"] = {"agency": what["body"], "effective_date": d, "rule": rule, "depends_on": dep}
        return
    if what.get("sections"):
        rows = [{"applies_to": s, "effective_date": d, "rule": rule if d else "on_event", "depends_on": dep, **({} if d else {"open_date": True})} for s in what["sections"]]
        if part:
            entry["sections"] = [x for x in entry.get("sections") or [] if x["applies_to"].lower() not in {s.lower() for s in what["sections"]}] + rows
        else:
            entry["section_dates"] = [x for x in entry.get("section_dates") or [] if x["applies_to"].lower() not in {s.lower() for s in what["sections"]}] + rows
        return
    entry["effective_date"], entry["rule"], entry["depends_on"] = d, rule, dep
    if note:
        entry["other_state_law"] = note
    if not d and entry.get("retroactive_to"):
        entry["retroactive_to"] = None


def apply(key, text, e, signed, tab=None):
    parts = [x for x in e.get("section_dates") or [] if x.get("part")]
    for x in parts:
        what = read(_flat(x.get("raw_clause")))
        if what:
            _mark(x, what, key, signed, x["part"], tab)
    if not parts:
        what = read(own_clause(e.get("raw_clause"), text))
        if what:
            _mark(e, what, key, signed, None, tab)
    return e


def for_body(cond, o):
    """(date, source) for a record of the body the condition names, else None."""
    if o.get("agency") != cond["agency"]:
        return None
    return (cond["effective_date"], "body") if cond["effective_date"] else (None, "open")
