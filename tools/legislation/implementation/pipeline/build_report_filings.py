#!/usr/bin/env python3
"""Attach real filing status to the tracker's report obligations.

The tracker says what a law requires. It cannot say whether the report ever
arrived. DORIS can: it keeps the official list of required reports and the
catalog of everything agencies have actually filed, and Charter section 1133(d)
(Local Law 29 of 2019) makes it post a Delinquent Report Notice when one is
late. Joining the two turns "agencies owe 864 annual reports" into "here is
which of them are showing up".

The status vocabulary and the rules behind it are Josh Greenman's, from the NYC
Overdue Reports tracker: https://joshgreenman1973.github.io/nyc-overdue-reports/
(code and methodology at https://github.com/joshgreenman1973/nyc-overdue-reports).
This script applies his approach to the subset of mandates created by local
laws enacted since 2014, which is what this tracker covers. For questions about
compliance across all of DORIS, including mandates older than 2014, his
dashboard is the better tool and should be cited alongside any figure here.

Sources, both NYC Open Data:
  9azj-tmjp  Government Publication - Required Reports  (the mandates)
  xip9-pe9k  Government Publications Listing            (79k filings)

Pulled as grouped aggregates rather than 79k rows: the latest filing per
(agency, report), and separately the latest Delinquent Report Notice.

Output: data/report_filings.json, keyed by obligation_id. extract_obligations.py
joins it onto each obligation at flatten time, the same way it joins the sunset
date, so every view gets the status without another fetch.

Usage:
    python3 pipeline/build_report_filings.py
    python3 pipeline/build_report_filings.py --check   # fail if the file is over 35 days old

No Anthropic API calls.
"""
from __future__ import annotations

import json
import re
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
SITE_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "CNAME").is_file())  # repo root by marker, safe across folder moves
DATA = HERE.parent / "data"
OUT = DATA / "report_filings.json"

sys.path.insert(0, str(SITE_ROOT / "pipeline"))
import agency_canon  # noqa: E402
from agency_canon import canonicalize  # noqa: E402

# DORIS names most agencies inverted, "Name, Department of (ABBR)", and puts
# the short form in a trailing parenthetical that is not always a clean
# 2-6 letter abbreviation ("NYC Aging", "H+H", "OIG-NYPD", "Sustainability").
# Capture whatever is inside the trailing parens verbatim and let
# canonicalize() judge it, rather than pre-filtering by shape.
_DORIS_TAIL = re.compile(r"\(([^()]+)\)\s*$")


def doris_canon(agency: str | None) -> str | None:
    """Resolve a DORIS agency string (e.g. 'Education, Department of (DOE)',
    'Aging, Department for the (NYC Aging)') to the same canonical code
    agency_canon.py uses for our obligations, so NYCPS/DOE and every other
    alias line up on one code."""
    if not agency:
        return None
    base = agency.strip()
    m = _DORIS_TAIL.search(base)
    stripped = _DORIS_TAIL.sub("", base).strip().rstrip(",").strip()
    candidates = []
    if m:
        candidates.append(m.group(1).strip())
    if stripped:
        candidates.append(stripped)
        # "Aging, Department for the" -> "Department for the Aging":
        # DORIS inverts "Head, Department of the Head" for alphabetizing;
        # un-invert on the first comma and try that too.
        if "," in stripped:
            head, _, tail = stripped.partition(",")
            candidates.append(f"{tail.strip()} {head.strip()}".strip())
    candidates.append(base)
    for cand in candidates:
        canon, _ = canonicalize(cand)
        if canon:
            return canon
    return None


# Duty agency vs. DORIS filer are formally distinct entities that are, in
# practice, the same office: a duty on the parent is filed under the
# division that actually runs the program. Naming variants of the *same*
# office (e.g. "Sustainability" for MOCEJ, "Office of Civil Justice" for
# HRA, DOB's building energy office) are fixed in agency_crosswalk.json
# instead, so doris_canon() and canonicalize() already agree on those
# without needing an entry here.
UMBRELLA: dict[str, set[str]] = {
    "DSS": {"HRA", "DHS"},   # HRA and DHS are divisions of DSS; DORIS often
                              # files their mandates under the division.
    "311": {"OTI"},          # NYC311 is run by OTI; DORIS files under OTI.
    "ONL": {"SBS"},          # the Office of Nightlife sits inside SBS (Local Law
                              # 152 of 2023); DORIS files its reports under SBS.
    # HRA and DHS share DSS's administration, and DORIS files some DHS
    # shelter reports under HRA (5534271-08, housing specialists) and back
    "DHS": {"HRA", "DSS"},
    "HRA": {"DHS", "DSS"},
}
# "Mayor's Office" is a catch-all our extraction uses when a law just says
# "the mayor" without naming a specific office. It may legitimately match
# any DORIS mayoral office, but only when the report name itself is a
# strong match -- unlike a real single-office duty, a generic "the mayor"
# duty gives no agency signal at all.
_MAYORS_OFFICE = "Mayor's Office"
_MAYORAL_MIN_SCORE = 0.5
_MAYORAL_CANONS = {
    a["canonical"] for a in agency_canon._cw["agencies"]
    if a.get("org_type") == "Mayoral Office"
}


def agency_ok(ours_canon: str, doris_c: str | None) -> bool:
    if not doris_c:
        return False
    if doris_c == ours_canon:
        return True
    if doris_c in UMBRELLA.get(ours_canon, ()):
        return True
    if ours_canon == _MAYORS_OFFICE and doris_c in _MAYORAL_CANONS:
        return True
    return False

MANDATES = "https://data.cityofnewyork.us/resource/9azj-tmjp.json"
FILINGS = "https://data.cityofnewyork.us/resource/xip9-pe9k.json"
LATE_NOTICE = "Delinquent Report Notice"

# Josh Greenman's conversion: month = 30.44 days, year = 365.25.
_UNIT_DAYS = {"day": 1, "week": 7, "month": 30.44, "year": 365.25}
_FREQ = re.compile(r"every\s+(\d+)\s+(day|week|month|year)s?", re.I)
_LL = re.compile(r"LL\s*(\d+)\s*/\s*(\d{4})", re.I)
_STOP = {"the", "of", "a", "an", "and", "or", "to", "for", "on", "in", "by",
         "report", "reports", "reporting", "annual", "annually", "each", "such",
         "shall", "submit", "publish", "post", "provide", "city", "new", "york",
         # Procedural/temporal filler that shows up across many unrelated
         # DORIS report names and inflates token overlap without saying
         # anything about the report's actual subject.
         "regarding", "immediately", "immediate", "preceding", "fiscal",
         "calendar", "during", "year", "years"}
# Cue words whose only job is to negate the phrase that follows. A shared
# cue alone is not evidence of a match (it is common boilerplate, "shall
# not include...", unrelated to the report's subject); what matters is
# whether it negates the SAME shared word in both texts. See _polarity().
_NEGATORS = {"not", "except", "excluding", "outside", "unless", "otherthan"}
_NEG_WINDOW = 6


def freq_days(freq: str | None) -> float | None:
    m = _FREQ.match((freq or "").strip())
    return int(m.group(1)) * _UNIT_DAYS[m.group(2).lower()] if m else None


# Matches two blind readers rejected (Dec 22 2026), keyed by matter id, the
# start of the duty's quote and the DORIS report name, so a re-extraction that
# renumbers records cannot bring them back.
REJECTED_MATCHES = {
    # Jan 2 2027: the task force's advice to the commissioner, not the commissioner's annual report
    ("2939936", "such task force shall from time to time on its own initiative", "report on implementation of section 3321 of the building code (regarding site safety training)"),
    ("6555128", "no later than january 15, 2027, and in consultation with", "plan for the truth and reconciliation process"),
    ("3136796", "every two years, the department shall review the technical", "report on open data compliance"),
    ("2867876", "the commissioner shall present to the mayor and the speaker", "division of economic and financial opportunity annual report for entities contracted to provide economic development benefits"),
    ("6509496", "within 15 days of january 1, 2025, and no later than 90 days", "quarterly demographic data for detention placements"),
    ("3343761", "no later than december 31, 2011 and no later than december 31", "report on all-electric school bus requirements"),
    # pairings the matcher fell back to once the five above were closed, read against the law text
    ("1812831", "the department shall report to the council no later than 18 months", "report on investigations of indoor allergen hazards in dwellings of persons with medically diagnosed moderate persistent or severe persistent asthma"),
    ("2949779", "where the interagency coordinating council fails to hold such meetings", "annual report of public hearing"),
    ("6509496", "within 60 days after the end of each fiscal year, acs shall post", "quarterly demographic data for detention placements"),
    ("6555128", "no later than 1 year following the conclusion of the truth and reconciliation", "plan for the truth and reconciliation process"),
    # second blind sample of 40 (Dec 22 2026), both readers
    ("5971636", "each disaggregated by community school district, eligibility for the f", "annual report on special education services"),
    ("2170478", "the commissioner shall post a report every 60 days, on the department ", "quarterly report on inmates awaiting transfer"),
    # a one-time assessment that took the three-year plan once its own duty moved to the annual report
    ("2735477", "by may 15, 2017, the office of the language services coordinator shall", "language access implementation plan/local law 30 of 2017 report"),
}


# Pairings read against the law text and pinned, for duties whose wording
# shares too few words with the DORIS name for the token score to find them
# (Dec 22 2026: the school demographics reports of one law open with the
# same sentence, and the interagency encampment report is named for a word
# its sentence never uses). Same key as REJECTED_MATCHES.
PINNED_MATCHES = {
    ("3927504", "the department shall submit to the speaker of the council and post on its website a report regarding the following: a. for each community school district, school within s", "report on student demographics in grades k - 8"),
    ("3927504", "the department shall submit to the speaker of the council and post on its website a report regarding the following: a. for each public high school, the total number of st", "annual report on student demographics in high schools"),
    ("3927504", "the department shall submit to the speaker of the council and post on its website a report regarding the following: a. for each school that offers a pre-kindergarten prog", "annual report on demographics of students in pre-kindergarten programs operated by the department"),
    ("6305639", "no later than 1 month after the effective date of the local law that added this section, and quarterly thereafter, the commissioner, in consultation with the police commi", "quarterly interagency reporting on encampment cleanups and aided removals"),
}


def _keyed(o: dict, name: str | None, table: set) -> bool:
    q = " ".join((o.get("quote") or "").lower().split())
    n = " ".join((name or "").lower().split())
    return any(str(o.get("matter_id")) == mid and q.startswith(pre) and n == nm
               for mid, pre, nm in table)


def pinned_match(o: dict, name: str | None) -> bool:
    return _keyed(o, name, PINNED_MATCHES)


_RECURRENCE_DAYS = {"monthly": 30, "quarterly": 91, "semiannual": 182,
                    "annual": 365, "biennial": 730}


def same_frequency(recurrence: str | None, freq: str | None) -> bool:
    """The duty's cadence equals the DORIS schedule (annual and "Every 1
    Year"). Used only to break near ties between two reports of one law
    (Dec 22 2026: an annual and a biannual transport report of one section
    were each held by the other's duty)."""
    d, want = freq_days(freq), _RECURRENCE_DAYS.get(recurrence or "")
    return bool(d and want and abs(d - want) <= 0.1 * want)


def rejected_match(o: dict, name: str | None) -> bool:
    q = " ".join((o.get("quote") or "").lower().split())
    n = " ".join((name or "").lower().split())
    return any(str(o.get("matter_id")) == mid and q.startswith(pre) and n == nm
               for mid, pre, nm in REJECTED_MATCHES)


_EITHER_CADENCE = {"as-needed", "multiple schedules"}
_MISMATCH_MIN_SCORE = 0.8


def cadence_ok(recurrence: str | None, freq: str | None) -> bool:
    """A report DORIS expects once is not a duty that recurs, and a report
    DORIS expects on a schedule is not a one-time duty (Dec 22 2026: an
    annual progress report on the internet master plan held the plan's own
    one-time mandate). Unknown values on either side pass."""
    f = (freq or "").strip().lower()
    if not f or not recurrence or recurrence in _EITHER_CADENCE:
        return True
    doris_once = f == "once"
    if not doris_once and freq_days(freq) is None:
        return True
    return doris_once == (recurrence == "one-time")


def norm(s: str | None) -> str:
    s = re.sub(r"\([^)]*\)", " ", (s or ""))
    return re.sub(r"[^a-z0-9 ]+", " ", s.lower()).strip()


def key(agency: str | None, name: str | None) -> str:
    return f"{re.sub(r'  +', ' ', norm(agency))}|{re.sub(r'  +', ' ', norm(name))}"


def _destem(w: str) -> str:
    """Fold cadence adverbs onto their adjective ("triennially" ->
    "triennial", "quarterly" -> "quarter") so a duty phrased as a cadence
    ("every three years") can still line up with a DORIS name that uses
    the adjective form. Narrow on purpose: -ly only, and only for words
    long enough that the strip can't collide with something short."""
    if w.endswith("ly") and len(w) > 5:
        return w[:-2]
    return w


def tokens(s: str | None) -> set[str]:
    out = set()
    for w in norm(s).split():
        if len(w) <= 2:
            continue
        w = _destem(w)
        if w in _STOP:
            continue
        out.add(w)
    return out


def _polarity(raw: str | None, anchor: str) -> bool:
    """True if `anchor` appears in `raw` with a negator within a few words
    before it ("...jail other than a jail located on Rikers Island" negates
    "rikers"; "...jail on Rikers Island" does not). Used to keep a shared
    word from counting as a match when the two texts disagree on whether
    it is negated, e.g. "Jails on Rikers Island" vs "Jails Not on Rikers
    Island" sharing every other word."""
    words = norm(re.sub(r"other\s+than", "otherthan", raw or "", flags=re.I)).split()
    for idx, w in enumerate(words):
        if w == anchor:
            start = max(0, idx - _NEG_WINDOW)
            if any(x in _NEGATORS for x in words[start:idx]):
                return True
    return False


# DORIS files a few required reports under a later law that only amended the
# section, not the law that created the report (Dec 22 2026: Local Law 152 of
# 2023 only lets the Office of Nightlife sit inside Small Business Services,
# and DORIS files three nightlife reports under it). Each such report is read
# under the law that created it, so it can match its duty; a report with no
# traced creating law is left out of the law comparison, and the amending law
# is never counted as a coverage gap.
# Local Law 10 of 2020 (Jan 2 2027) is listed first on the site safety training
# report, which Local Law 196 of 2017 created (Admin. Code 28-103.29).
AMENDING_ONLY_LAWS = {"Local Law 152 of 2023", "Local Law 10 of 2020"}
# X-17 (Tal, Dec 23 2026): the report is a required term of a contract and the clause names no agency, so the law carries no record here
CONTRACT_TERM_LAWS = {"Local Law 104 of 2025"}
REPORT_LAW_ALIASES = {
    ("Local Law 152 of 2023", "annual report of the office of nightlife"): "Local Law 178 of 2017",
    ("Local Law 152 of 2023", "report on multi-agency response to community hotspots (march)"): "Local Law 220 of 2019",
    # The CURE report cites the same Charter section 20-d(e)(2) and Admin.
    # Code section 14-185 as the MARCH report: one duty, two DORIS names.
    ("Local Law 152 of 2023", "coordinating a united resolution with establishments (cure) report"): "Local Law 220 of 2019",
    ("Local Law 10 of 2020", "report on implementation of section 3321 of the building code (regarding site safety training)"): "Local Law 196 of 2017",
}


# DORIS lists every law that touched a report and this tracker reads it under
# the first. A report whose submitting duty sits in a later-listed law is also
# read under that law (Dec 22 2026: the K-8 demographics report is listed
# under Local Law 57 of 2024, which added contents to it, while the duty to
# submit it is Local Law 223 of 2019's).
ALSO_UNDER = {
    "report on student demographics in grades k - 8": ("Local Law 223 of 2019",),
}


def law_of(local_law: str | None, name: str | None = None) -> str | None:
    m = _LL.match((local_law or "").strip())
    if not m:
        return None
    law = f"Local Law {int(m.group(1))} of {int(m.group(2))}"
    if law in AMENDING_ONLY_LAWS:
        return REPORT_LAW_ALIASES.get((law, " ".join((name or "").lower().split())))
    return law


def law_crosscheck(mandates: list, ours: dict, today: date) -> dict:
    """Law-by-law comparison with DORIS's mandate list, the figures the
    methodology page prints (same rules as validate_against_doris.py): the
    DORIS mandates traced to a 2014+ local law, the laws both hold, the laws
    DORIS names where this tracker extracted nothing, and the laws where it
    extracted a duty but none typed as a report."""
    our_laws = {l["law_number_display"] for l in ours["laws"]}
    got: dict[str, list] = defaultdict(list)
    for o in ours["obligations"]:
        got[o["law_number_display"]].append(o)
    doris: dict[str, int] = defaultdict(int)
    for m in mandates:
        law = law_of(m.get("local_law"), m.get("name"))
        if law and 2014 <= int(law.rsplit(" ", 1)[1]) <= today.year:
            doris[law] += 1
    shared = sorted(set(doris) & our_laws)
    return {
        "mandates_traced": sum(doris.values()),
        "laws_in_both": len(shared),
        # the freshness test re-reads these against the current duties on every push, so removing a law's last duty fails then, not on the 1st
        "laws_checked": [k for k in shared if k not in CONTRACT_TERM_LAWS],
        "coverage_gaps": [k for k in shared if not got.get(k) and k not in CONTRACT_TERM_LAWS],
        "relabelled_laws": sum(1 for k in shared if got.get(k)
                               and not any(o.get("deliverable_type") == "report" for o in got[k])),
    }


def parse_dt(v: str | None) -> date | None:
    if not v:
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "")).date()
    except ValueError:
        return None


MAX_AGE_DAYS = 35
RETRIES = 4  # attempts per request; waits 5, 15, 45 seconds between them
TOTAL_BUDGET_S = 600  # overall deadline for every request in one run
MAX_DROP = 0.20  # refuse to overwrite the file if matched falls more than this

_deadline: float | None = None


def set_budget(seconds: float | None, now=time.monotonic) -> None:
    """Start the overall clock: after this many seconds get_json stops retrying
    and raises, so a slow Socrata day cannot eat the job's time budget."""
    global _deadline
    _deadline = None if seconds is None else now() + seconds


def get_json(url: str, params: dict, session=None, sleep=time.sleep,
             retries: int = RETRIES, timeout: int = 180, now=time.monotonic):
    """GET a Socrata endpoint, retrying timeouts, connection errors, dropped
    streams, non-JSON 200 bodies, 429 and 5xx with backoff. Other 4xx responses
    are real errors and raise at once. The module deadline (set_budget) bounds
    the total time. A Nov 1 2026 ReadTimeout once left the file a month stale."""
    http = session or requests
    for attempt in range(1, retries + 1):
        remaining = None if _deadline is None else _deadline - now()
        if remaining is not None and remaining <= 0:
            raise TimeoutError(f"{url}: overall {TOTAL_BUDGET_S}s retry budget spent")
        try:
            r = http.get(url, params=params,
                         timeout=timeout if remaining is None else max(1, min(timeout, remaining)))
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.HTTPError(f"HTTP {r.status_code}", response=r)
            r.raise_for_status()
            return r.json()
        except (requests.Timeout, requests.ConnectionError, requests.HTTPError,
                requests.exceptions.ChunkedEncodingError, ValueError) as e:
            resp = getattr(e, "response", None)
            code = getattr(resp, "status_code", None)
            retryable = code is None or code == 429 or code >= 500
            wait = 5 * 3 ** (attempt - 1)
            out_of_time = _deadline is not None and now() + wait >= _deadline
            if not retryable or attempt == retries or out_of_time:
                raise
            print(f"::warning::{url} failed ({e.__class__.__name__}), retry "
                  f"{attempt}/{retries - 1} in {wait}s", file=sys.stderr)
            sleep(wait)


def regression_ok(old_matched: int | None, new_matched: int,
                  max_drop: float = MAX_DROP) -> tuple[bool, str]:
    """False when the new matched count is more than max_drop below the old
    file's: HTTP 200 with empty pages must not produce a fresh but hollow file."""
    if not old_matched:
        return True, "no previous count to compare"
    floor = old_matched * (1 - max_drop)
    if new_matched < floor:
        return False, (f"matched fell from {old_matched} to {new_matched} "
                       f"(more than {int(max_drop * 100)}% drop); file not overwritten")
    return True, f"matched {new_matched} vs {old_matched} before"


def check_fresh(path: Path = OUT, today: date | None = None,
                max_age: int = MAX_AGE_DAYS) -> tuple[bool, str]:
    """True when the file's `generated` date is at most max_age days old."""
    today = today or date.today()
    try:
        gen = date.fromisoformat(json.loads(path.read_text())["generated"])
    except (OSError, ValueError, KeyError) as e:
        return False, f"{path.name}: unreadable generated date ({e})"
    age = (today - gen).days
    if age > max_age:
        return False, f"{path.name} generated {gen} is {age} days old (limit {max_age})"
    return True, f"{path.name} generated {gen}, {age} days old"


def fetch_all(url: str, params: dict, get=None, page: int = 5000) -> list[dict]:
    """Page with $limit/$offset until an empty page."""
    rows_all: list[dict] = []
    offset = 0
    while True:
        rows = (get or get_json)(url, {**params, "$limit": page, "$offset": offset})
        if not rows:
            return rows_all
        rows_all.extend(rows)
        offset += page


def fetch_grouped(where: str, get=None) -> dict[str, date]:
    """latest date_published per (agency, required_report_name)."""
    out: dict[str, date] = {}
    for row in fetch_all(FILINGS, {
            "$select": "agency,required_report_name,max(date_published) as latest",
            "$group": "agency,required_report_name",
            "$where": where, "$order": "agency,required_report_name"}, get):
        d = parse_dt(row.get("latest"))
        if d:
            out[key(row.get("agency"), row.get("required_report_name"))] = d
    return out


def classify(m: dict, last_filed: date | None, today: date) -> tuple[str, int | None]:
    """Josh Greenman's status rules, in his precedence order."""
    desc = (m.get("description") or "")
    low = desc.lower()
    if "waiv" in low:
        return "waived", None
    if "(completed" in low or ((m.get("frequency") or "").strip().lower() == "once"
                               and last_filed):
        return "completed", None
    if any(w in low for w in ("repealed", "discontinued", "no longer required",
                              "superseded")):
        return "superseded", None
    if not last_filed:
        return "never filed", None
    days = freq_days(m.get("frequency"))
    if not days:
        return "unscheduled", None
    late = (today - last_filed).days - days
    return ("overdue", int(late)) if late > 0 else ("current", None)


def main() -> None:
    if "--check" in sys.argv:
        ok, msg = check_fresh()
        print(msg if ok else f"::error::{msg}")
        sys.exit(0 if ok else 1)
    today = date.today()
    set_budget(TOTAL_BUDGET_S)
    mandates = fetch_all(MANDATES, {"$order": ":id"})
    filed = fetch_grouped(f"report_type != '{LATE_NOTICE}'")
    notices = fetch_grouped(f"report_type = '{LATE_NOTICE}'")
    print(f"DORIS: {len(mandates)} mandates, {len(filed)} filed report groups, "
          f"{len(notices)} late-notice groups")

    ours = json.loads((DATA / "obligations.json").read_text())
    our_reports: dict[str, list] = defaultdict(list)
    for o in ours["obligations"]:
        if o.get("deliverable_type") == "report":
            our_reports[o["law_number_display"]].append(o)

    by_law: dict[str, list] = defaultdict(list)
    for m in mandates:
        law = law_of(m.get("local_law"), m.get("name"))
        if law:
            by_law[law].append(m)
            for extra in ALSO_UNDER.get(" ".join((m.get("name") or "").lower().split()), ()):
                if extra != law:
                    by_law[extra].append(m)

    out: dict[str, dict] = {}
    matched_mandates = 0
    for law, obs in our_reports.items():
        cands = by_law.get(law) or []
        if not cands:
            continue
        used: set[int] = set()
        # How many of this law's own report obligations belong to each
        # agency, so the "don't recheck a used mandate" rule below can be
        # scoped to that agency instead of every obligation on the law
        # (that mismatch let 5839385-15, LL 12/2023, escape it and steal a
        # mandate a same-agency sibling was also competing for).
        obs_by_agency: dict[str, int] = defaultdict(int)
        for o2 in obs:
            c2, _ = canonicalize(o2.get("agency"))
            if c2:
                obs_by_agency[c2] += 1
        # Strongest name match first (Dec 22 2026: a blind read of 40 matches
        # found sibling duties holding each other's reports, because the
        # first record in file order took the mandate a later one fit better).
        def _best_possible(o):
            oc, _ = canonicalize(o.get("agency"))
            if not oc:
                return 0.0
            ot = tokens(f"{o.get('action_summary') or ''} {o.get('quote') or ''}")
            best = 0.0
            for m in cands:
                mt = tokens(m.get("name"))
                if mt and agency_ok(oc, doris_canon(m.get("agency"))):
                    fit = cadence_ok(o.get("recurrence"), m.get("frequency"))
                    pin = 2.0 if pinned_match(o, m.get("name")) else 0.0
                    best = max(best, len(mt & ot) / len(mt) + (1.0 if fit else 0.0) + pin)
            return best
        obs = sorted(obs, key=_best_possible, reverse=True)   # stable: ties keep file order
        for o in obs:
            ours_canon, _ = canonicalize(o.get("agency"))
            if not ours_canon:
                # An obligation whose actor never resolved to a real agency
                # ("not specified in the law text", "each covered agency", ...)
                # gets no DORIS link and an explicit "unknown" status, never a
                # name-token guess.
                out[o["obligation_id"]] = {
                    "status": "unknown",
                    "days_late": None,
                    "last_filed": None,
                    "frequency": None,
                    "doris_agency": None,
                    "doris_name": None,
                    "doris_url": None,
                    "late_notice": None,
                    "match_confidence": None,
                }
                continue
            agency_cands = [i for i, m in enumerate(cands)
                            if agency_ok(ours_canon, doris_canon(m.get("agency")))]
            if not agency_cands:
                continue
            our_raw = f"{o.get('action_summary') or ''} {o.get('quote') or ''}"
            ours_tok = tokens(our_raw)
            own_obs = obs_by_agency.get(ours_canon, 0)
            best, best_score, best_fits, best_rank = None, 0.0, False, 0.0
            for i in agency_cands:
                m = cands[i]
                if i in used and len(agency_cands) >= own_obs:
                    continue
                mt = tokens(m.get("name"))
                if not mt or rejected_match(o, m.get("name")):
                    continue
                if pinned_match(o, m.get("name")):
                    best, best_score, best_fits = i, 1.0, True
                    break
                overlap = mt & ours_tok
                if not overlap:
                    continue
                name_raw = m.get("name") or ""
                if any(_polarity(name_raw, a) != _polarity(our_raw, a) for a in overlap):
                    continue
                score = len(overlap) / len(mt)
                # an exact cadence match settles a near tie, never a clear lead
                rank = score + (0.15 if same_frequency(o.get("recurrence"), m.get("frequency")) else 0.0)
                # A cadence-compatible mandate that clears the bar beats any
                # incompatible one. Incompatible ones stay as the fallback:
                # DORIS and the law disagree on cadence for some reports that
                # match by full name, and dropping those lost real matches.
                cad = cadence_ok(o.get("recurrence"), m.get("frequency"))
                fits = score >= 0.34 and cad
                # A once-versus-recurring mismatch is kept only on a near-full
                # name match (Dec 22 2026: in a second blind sample three of
                # six wrong pairs were a one-time plan held by a recurring
                # contents clause at a score of 0.5 or less).
                if not cad and score < _MISMATCH_MIN_SCORE:
                    continue
                if (fits, rank) > (best_fits, best_rank):
                    best, best_score, best_fits, best_rank = i, score, fits, rank
            # A single agency-matched mandate under a single-report law needs
            # no name evidence. Everywhere else demand real overlap: an audit
            # found a record paired with a same-law mandate it did not match,
            # which published a filing status for the wrong duty. A missing
            # status is honest; a wrong one is not. The "Mayor's Office"
            # catch-all carries no agency signal of its own, so it needs a
            # stronger name match before it borrows a mayoral office's record.
            solo = len(agency_cands) == 1 and len(obs) == 1
            min_score = _MAYORAL_MIN_SCORE if ours_canon == _MAYORS_OFFICE else 0.34
            if best is None or (not solo and best_score < min_score):
                continue
            # Never reuse a mandate for a second obligation when the law has
            # several: that is how one duty's filing date lands on another's.
            if best in used and len(cands) > 1:
                continue
            # Nor may a one-time duty borrow a recurring mandate another duty
            # of the law already took (Dec 22 2026: the nightlife advisory
            # board's one-time report took the director's annual report).
            if (best in used and o.get("recurrence") == "one-time"
                    and freq_days(cands[best].get("frequency"))):
                continue
            used.add(best)
            m = cands[best]
            k = key(m.get("agency"), m.get("name"))
            last = max([d for d in (parse_dt(m.get("last_published_date")), filed.get(k))
                        if d and d <= today] or [None], default=None)
            status, days_late = classify(m, last, today)
            notice = notices.get(k)
            out[o["obligation_id"]] = {
                "status": status,
                "days_late": days_late,
                "last_filed": last.isoformat() if last else None,
                "frequency": m.get("frequency"),
                "doris_agency": m.get("agency"),
                "doris_name": m.get("name"),
                "doris_url": (m.get("see_all_reports") or {}).get("url"),
                "late_notice": notice.isoformat() if notice else None,
                "match_confidence": round(best_score, 2),
            }
            matched_mandates += 1

    counts: dict[str, int] = defaultdict(int)
    for v in out.values():
        counts[v["status"]] += 1
    payload = {
        "generated": today.isoformat(),
        "source": "NYC Open Data 9azj-tmjp (mandates) + xip9-pe9k (filings), DORIS",
        "method_credit": {
            "name": "Josh Greenman, NYC Overdue Reports",
            "dashboard": "https://joshgreenman1973.github.io/nyc-overdue-reports/",
            "code": "https://github.com/joshgreenman1973/nyc-overdue-reports",
        },
        "matched": sum(v for k, v in counts.items() if k != "unknown"),
        "status_counts": dict(sorted(counts.items(), key=lambda x: -x[1])),
        "law_crosscheck": law_crosscheck(mandates, ours, today),
        "filings": out,
    }
    try:
        old_matched = json.loads(OUT.read_text()).get("matched")
    except (OSError, ValueError):
        old_matched = None
    ok, why = regression_ok(old_matched, payload["matched"])
    if not ok:
        print(f"::error::{why}")
        sys.exit(1)
    OUT.write_text(json.dumps(payload, separators=(",", ":")))
    print(f"matched {payload['matched']} of "
          f"{sum(len(v) for v in our_reports.values())} "
          f"report obligations to a DORIS mandate ({counts.get('unknown', 0)} unknown)")
    for k2, v in payload["status_counts"].items():
        print(f"  {k2:14s} {v:5d}")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
