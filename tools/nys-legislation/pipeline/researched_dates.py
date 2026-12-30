"""Start dates proven outside the law's own text (Dec 30 2026).

Some clauses point at something the parser cannot look up: a constitutional amendment the voters approved, a chapter older than the API serves, a budget
chapter's one section. data/researched_dates.json holds the date for each, with the words and the page that prove it. An entry fills only a date the
parser left open, unless it says "replaces" with the wrong date the parser gives, so a better parser wins and a changed law text cannot be overwritten.
Keys: "<law>" for the whole act, "<law>|part:<Part>" for a Part or Subpart, "<law>|<applies_to of the entry>" for named sections."""
import json
from pathlib import Path

FILE = Path(__file__).resolve().parent.parent / "data" / "researched_dates.json"
_TABLE = [None]


def table():
    if _TABLE[0] is None:
        _TABLE[0] = json.load(open(FILE))["dates"] if FILE.exists() else {}
    return _TABLE[0]


def _set(entry, hit):
    if entry.get("effective_date") not in (None, hit.get("replaces")):
        return
    entry["effective_date"], entry["rule"] = hit["effective_date"], "researched"
    entry.pop("open_date", None)
    entry["researched_source"] = hit["source"]
    if hit.get("replaces"):
        entry["retroactive_to"] = None


def apply(key, e, tab=None):
    for k, hit in (table() if tab is None else tab).items():
        law, _, what = k.partition("|")
        if law != key:
            continue
        if not what:
            _set(e, hit)
        for x in (e.get("section_dates") or []) + (e.get("other_dates") or []) if what else []:
            if (what == "part:%s" % x.get("part")) or what.lower() == (x.get("applies_to") or "").lower():
                _set(x, hit)
    return e
