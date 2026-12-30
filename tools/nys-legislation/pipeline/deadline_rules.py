"""The last step on every duty's deadline (Dec 30 2026). Two blind reading rounds of 1,049 dates found three patterns the earlier rules leave behind:
  D1  a duty with no deadline (kind none) that still carries a date: the date goes.
  D2  a yearless repeating date ("by February 1 of each year") counted from signing although its section starts later: the first such day once it is in effect.
  D3  a repeating date whose only stated year passed before signing ("by October 1, 2017 and annually thereafter", signed December 2017): the next one.
A yearly duty amended to list one more date ("June 15, 2025{{, and June 15, 2026}}") keeps the added date: only that one is new. Both readers saw the text without
its marks and chose the earlier one, so their answers on that pattern were set aside.
Then data/deadline_judged.json: dates settled by reading the law, matched by law, quote, actor and citation. A judged date always wins.
The clock part (steps between two dates) is shared with build_deadlines.py."""
import json
import re
from pathlib import Path

from build_deadlines import next_due, step

JUDGED_FILE = Path(__file__).resolve().parent.parent / "data" / "deadline_judged.json"
MONTHS = "january february march april may june july august september october november december".split()
_MON = r"(january|february|march|april|may|june|july|august|september|october|november|december)"
_ORD = {w: i for i, w in enumerate(("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth "
                                    "eighteenth nineteenth twentieth twenty-first twenty-second twenty-third twenty-fourth twenty-fifth twenty-sixth twenty-seventh "
                                    "twenty-eighth twenty-ninth thirtieth thirty-first").split(), 1)}
_NUM = {w: i for i, w in enumerate(("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen").split(), 1)}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40}
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?|(" + "|".join(sorted((w.replace("-", r"[-\s]") for w in _ORD), key=len, reverse=True)) + r")"
_YEAR = r"(\d{4})|two\s+thousand((?:\s+(?:and\s+)?[a-z]+(?:-[a-z]+)?)?)"
FULL = re.compile(r"\b(?:%s\s+(?:%s)|(?:the\s+)?(?:%s)\s+(?:day\s+)?of\s+%s),?\s+(?:%s)" % (_MON, _DAY, _DAY, _MON, _YEAR), re.I)


def _year(digits, words):
    if digits:
        return int(digits)
    w = re.sub(r"^and\s+", "", (words or "").strip().lower())
    if not w:
        return 2000
    a, _, b = w.partition("-")
    if a in _TENS:
        return 2000 + _TENS[a] + _NUM.get(b, 0)
    return 2000 + _NUM[a] if a in _NUM else 2000


def full_dates(text):
    """Every date with its year in the text, ISO, in the order written."""
    out = []
    for m in FULL.finditer(re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", text or ""))):
        g = m.groups()
        mon = g[0] or g[5]
        day = g[1] or g[3]
        word = (g[2] or g[4] or "").lower().replace(" ", "-")
        d, y = int(day) if day else _ORD.get(word), _year(g[6], g[7])
        if d and 1 <= d <= 31:
            out.append("%04d-%02d-%02d" % (y, MONTHS.index(mon.lower()) + 1, d))
    return out


def apply_rules(o, signed, effective, bump=lambda *_: None):
    kind, dd = o.get("deadline_kind"), o.get("deadline_date")
    if kind in (None, "none"):
        if dd:
            o["deadline_date"], o["deadline_fix"] = None, "d1_none_has_no_date"; bump("d1_none_has_no_date")
        return
    n = step(o.get("recurrence"))
    if kind != "fixed_date" or not n:
        return
    text = o.get("deadline_text") or ""
    stated = full_dates(text)
    start = max(signed, effective or signed)
    if dd and dd < start and not stated and not re.search(r"\d{4}|two\s+thousand", text, re.I) and text:
        o["deadline_date"], o["deadline_fix"] = next_due(dd, n, start), "d2_first_after_effective"; bump("d2_first_after_effective")
        return
    if not dd and len(stated) == 1 and stated[0] < signed:
        o["deadline_date"], o["deadline_fix"] = next_due(stated[0], n, start), "d3_next_after_signing"; bump("d3_next_after_signing")
        return


def norm(s):
    return re.sub(r"[^a-z0-9]+", "", re.sub(r"\{\{|\}\}", "", s or "").lower())


def load_judged(path=JUDGED_FILE):
    by = {}
    if Path(path).exists():
        for v in json.load(open(path))["records"]:
            by.setdefault(v["law"], []).append(v)
    return by


def apply_judged(key, duties, judged, bump=lambda *_: None):
    """Returns the judged entries that matched no record. Records that share quote, actor and citation are told apart by summary, else taken in order."""
    left = []
    used = set()
    for v in judged.get(key, []):
        same = [o for o in duties if id(o) not in used and norm(o.get("quote")) == norm(v["quote"]) and norm(o.get("actor_raw")) == norm(v["actor_raw"])
                and (o.get("citation") or "") == (v.get("citation") or "")]
        hit = next((o for o in same if o.get("action_summary") == v.get("summary")), same[0] if same else None)
        if hit is None:
            left.append(v)
            continue
        used.add(id(hit))
        hit["deadline_kind"], hit["deadline_date"], hit["deadline_fix"] = v["kind"], v["date"], "judged"
        if v.get("recurrence"):
            hit["recurrence"] = v["recurrence"]
        if v.get("words"):
            hit["deadline_text"] = v["words"]
        bump("judged_deadline")
    return left


def finish(key, duties, signed, law_effective, judged, bump=lambda *_: None):
    for o in duties:
        apply_rules(o, signed, o.get("effective_date") or law_effective, bump)
    left = apply_judged(key, duties, judged, bump)
    if left:
        bump("judged_deadline_unmatched", len(left))
    return left
