"""Calendar months and years for computed dates (Tal, Dec 12 2026).

The trackers used to count a month as 30 days and a year as 365, so "6 months
after it becomes law" from October 10 landed on April 8 instead of April 10.
Dates now follow the calendar: the same day of the month N months later (the
month's last day when that day does not exist, so August 31 + 6 months is
February 28 or 29).

`recalendar_law` runs on every build and touches only a date that equals the
old 30-day/365-day result for the wording it came from, so a date stated in the
law, set by a ruling, or computed any other way is never changed.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
          "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "eighteen": 18,
          "twenty-four": 24, "thirty-six": 36}
_N = r"(\d+|" + "|".join(sorted(_WORDS, key=len, reverse=True)) + r")"
# "6 months after it becomes law", "within two years of the effective date"
_OFFSET = re.compile(_N + r"(?:\s*\(\d+\))?\s+(days?|months?|years?)\s+(?:after|following|of|from)\s+([^.;,]{0,80})", re.I)


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _iso(s):
    try:
        return date.fromisoformat(str(s)[:10]) if s else None
    except ValueError:
        return None


def offset(text: str | None):
    """(months, base, old_days) for the first day/month/year offset in `text`, base being
    "enactment" or "effective"; days come back as a negative count (-N) so the
    callers can tell them apart. None when the text states none."""
    m = _OFFSET.search(text or "")
    if not m:
        return None
    n = int(m.group(1)) if m.group(1).isdigit() else _WORDS[m.group(1).lower()]
    base = "enactment" if re.search(r"becomes? (?:a )?law|enact", m.group(3), re.I) else "effective"
    if m.group(2).lower().startswith("day"):
        return -n, base, n
    if m.group(2).lower().startswith("year"):
        return n * 12, base, n * 365
    return n, base, n * 30                   # the old rule's day count, by the law's own unit


def recalendar(old_iso, text, enactment_iso, old_eff_iso, new_eff_iso):
    """The calendar date for a date computed by the old rule from `text`, or
    None to leave it as is."""
    off = offset(text)
    old = _iso(old_iso)
    if not off or not old:
        return None
    months, base, old_days = off
    b_old = _iso(enactment_iso) if base == "enactment" else _iso(old_eff_iso)
    b_new = _iso(enactment_iso) if base == "enactment" else _iso(new_eff_iso)
    if not b_old or not b_new or b_old + timedelta(days=old_days) != old:
        return None
    if months < 0 and b_old == b_new:
        return None                        # a day count from an unmoved base stays
    new = (b_new + timedelta(days=-months) if months < 0 else add_months(b_new, months)).isoformat()
    return new if new != old_iso else None


def recalendar_law(effective_iso, clause_text, enactment_iso, records) -> tuple[str | None, int]:
    """New law effective date and the records updated in place. A record's
    effective date follows the law's; a deadline on the effective date moves
    with it; a month/year deadline is recomputed from its own wording."""
    new_eff = recalendar(effective_iso, clause_text, enactment_iso, effective_iso, effective_iso) or effective_iso
    changed = 0
    for o in records:
        before = (o.get("effective_date"), o.get("deadline_date"))
        if o.get("effective_date") == effective_iso:
            o["effective_date"] = new_eff
        if o.get("deadline_date") and o.get("deadline_date") == effective_iso and o.get("deadline_kind") == "on_effective_date":
            o["deadline_date"] = new_eff
        elif o.get("deadline_date"):
            nd = recalendar(o["deadline_date"], o.get("deadline_text") or o.get("quote"), enactment_iso, effective_iso, new_eff)
            if nd:
                o["deadline_date"] = nd
        changed += (o.get("effective_date"), o.get("deadline_date")) != before
    return new_eff, changed
