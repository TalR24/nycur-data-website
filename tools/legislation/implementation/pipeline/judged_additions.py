"""Two things readers settled that the extraction cannot (Dec 30 2026), added to the finished records on every build.

data/quote_leads.json: the law's own words for the act, for a quote that holds only its object or a list item (quote_act.py says which quotes need one).
data/researched_effective_dates.json: the start date of a record whose law points at another local law or starts its sections on different days, where the
rule reader leaves the date blank. It never replaces a start date. Both match on the law, the whole quote and the summary, so an answer cannot outlive the record it was given for."""
import json
from pathlib import Path

from quote_act import settled_key

DATA = Path(__file__).resolve().parent.parent / "data"


def _load(name, key):
    p = DATA / name
    return json.loads(p.read_text())[key] if p.exists() else []


def _by_key(entries):
    """One answer per key: two sections of a law can share a quote and summary, and an answer for one must never reach the other unseen."""
    by = {}
    for e in entries:
        old = by.setdefault(e["key"], e)
        if any(old.get(k) != e.get(k) for k in ("lead", "place", "outside", "effective_date", "deadline_date")):
            raise ValueError("two answers disagree for one record key %s (%s, %s): give the records different summaries" % (e["key"], old.get("id"), e.get("id")))
    return by


def clear_researched_dates(laws):
    """A rebuild from committed data loads the law's saved date first; one this file gave is taken back, so a corrected or deleted entry takes effect."""
    for s in laws:
        if s.pop("effective_date_source", None) == "researched":
            s["effective_date"] = None


def add_quote_leads(records, entries=None):
    by = _by_key(_load("quote_leads.json", "records") if entries is None else entries)
    n = 0
    for o in records:
        o.pop("quote_lead", None)
        o.pop("quote_lead_place", None)
        e = by.get(settled_key(o))
        if not e:
            continue
        n += 1
        if e.get("outside"):
            o["quote_lead_place"] = "outside"
        else:
            o["quote_lead"] = e["lead"]
            if e.get("place"):
                o["quote_lead_place"] = e["place"]
    return n


def add_effective_dates(records, law_summaries, entries=None):
    by = _by_key(_load("researched_effective_dates.json", "records") if entries is None else entries)
    n, laws = 0, {}
    for o in records:
        e = by.get(settled_key(o))
        if e and o.get("effective_date") in (None, "", e["effective_date"]):   # a rebuild from committed data already holds the date: the deadline is set again
            o["effective_date"] = e["effective_date"]
            n += 1
            if o.get("deadline_kind") == "on_effective_date":
                o["deadline_date"] = e["effective_date"]
            elif e.get("deadline_date"):          # counted from the start date the reader found, so it replaces one counted from another day
                o["deadline_date"] = e["deadline_date"]
        laws.setdefault(o["matter_id"], set()).add(o.get("effective_date"))
    for s in law_summaries:          # the law's own date only when every record of it starts on one day
        d = laws.get(s["matter_id"]) or set()
        if not s.get("effective_date") and len(d) == 1 and None not in d:
            s["effective_date"] = next(iter(d))
            s["effective_date_source"] = "researched"
    return n
