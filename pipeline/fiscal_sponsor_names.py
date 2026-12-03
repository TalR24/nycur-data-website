"""One display name per prime sponsor for the fiscal pages (Dec 3 2026 audit).

Fiscal impact statements write sponsors inconsistently ("Adams" and "Adams (Speaker)", "Farías" and "Farias",
"Sanchez" and "P. Sanchez", "Landers"), and one string can cover two members ("Williams": Jumaane Williams
2015-2017 and Nantasha Williams 2022-). The statement's own string stays untouched in fiscal_impacts.json.
This module resolves each record's prime sponsor to a roster member with the same matcher the Council Members
page uses (service years, typo aliases, initials), and returns the name the fiscal pages group and filter by:
the member's last name, with a first initial when two resolved members share it.

Not resolved, so the cleaned statement string is kept: Public Advocate strings, State legislation resolutions
(their sponsors can be state legislators), and anything the matcher cannot place in a single member.

Used by regenerate_agency_data.py, which writes the names into agency-fiscal-impact/data.json (read by the
chart pages) and into fiscal/data/prime_sponsors.json (read by the Bill Table and the static snapshot).
"""
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TRACKERS = REPO_ROOT / "tools/legislation"
sys.path.insert(0, str(TRACKERS / "pipeline"))
import build_member_stats as bms  # noqa: E402

PA = re.compile(r"public advocate", re.I)


def _title_alias(cleaned):
    n = bms.norm_name(cleaned)
    alias = bms.TYPO_ALIASES.get(n)
    return alias.title() if alias and alias != n else cleaned


def sponsor_display_map(records):
    """{str(matter_id): display name} for every record with a prime sponsor, plus a report dict."""
    roster = json.loads((TRACKERS / "data" / "council_members.json").read_text(encoding="utf-8"))["members"]
    laws_path = TRACKERS / "implementation" / "data" / "laws.json"
    laws = json.loads(laws_path.read_text(encoding="utf-8"))
    laws = {str(l["matter_id"]): l for l in (laws["laws"] if isinstance(laws, dict) else laws)}
    matcher = bms.Matcher(roster)
    resolved, kept = {}, {}
    for rec in records:
        raw = (rec.get("prime_sponsor") or "").strip()
        if not raw:
            continue
        mid = str(rec.get("matter_id"))
        cleaned = bms.clean_sponsor(raw)
        if PA.search(raw) or bms.is_state_legislation(rec):
            kept[mid] = raw if PA.search(raw) else _title_alias(cleaned)
            continue
        year = bms.fiscal_year_of(rec)
        mfy = re.search(r"-(20\d\d)\b", rec.get("legistar_file") or "")
        alt = int(mfy.group(1)) if mfy else None
        m = matcher.match_last(cleaned, year if year is not None else alt, raw=cleaned, alt_year=alt) if (year or alt) else None
        if m is None:
            law = laws.get(mid)
            if law and law.get("prime_sponsor"):
                m = matcher.match_full(law["prime_sponsor"], year or alt)
        if m is None:
            kept[mid] = _title_alias(cleaned)
        else:
            resolved[mid] = m
    by_last = {}
    for m in resolved.values():
        by_last.setdefault(m.get("last_name") or m["full_name"].split()[-1], {})[m["full_name"]] = m
    out = dict(kept)
    for mid, m in resolved.items():
        last = m.get("last_name") or m["full_name"].split()[-1]
        out[mid] = (m["full_name"].split()[0][0] + ". " + last) if len(by_last[last]) > 1 else last
    report = {"resolved": len(resolved), "kept_as_written": len(kept),
              "shared_last_names": sorted(k for k, v in by_last.items() if len(v) > 1)}
    return out, report


if __name__ == "__main__":
    recs = json.loads((TRACKERS / "fiscal" / "data" / "fiscal_impacts.json").read_text(encoding="utf-8"))["records"]
    names, rep = sponsor_display_map(recs)
    print(rep, "distinct display names:", len(set(names.values())), "raw strings:", len({(r.get("prime_sponsor") or "").strip() for r in recs} - {""}))
