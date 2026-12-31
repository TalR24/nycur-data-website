#!/usr/bin/env python3
"""
Send member alert emails for newly tracked legislation.

Runs in the monthly refresh Action after the data rebuild. Reads member alert
preferences and the already-announced state from a checkout of the PRIVATE
premium repo (subscriber emails are PII and never live in the public repo),
matches newly added records in all three trackers (obligations, powers,
fiscal impacts) against each subscriber's
watched trackers, agencies, council members, and keywords, and sends one
plain-text digest per subscriber via Gmail SMTP.

Inputs (public repo):
  tools/legislation/implementation/data/laws.json
  tools/legislation/implementation/data/obligations.json
  tools/legislation/implementation/data/powers.json
  tools/legislation/fiscal/data/fiscal_impacts.json
  tools/legislation/data/members.json

Inputs (premium checkout, path via PREMIUM_DIR):
  civic_reference/legislation_implementation_tracker/data/alert_subscriptions.csv
      columns: email,
               trackers  (semicolon-separated: "impl;powers;fiscal;deadlines";
                          blank = all four; "impl" = the obligations tracker,
                          duties only; "deadlines" = duties whose deadline is
                          coming up in the next 45 days, and reports that have
                          gone newly overdue),
               agencies  (semicolon-separated agency codes, either the
                          canonical abbrev used on the alerts page, e.g. "DOT",
                          or the agencies.json id used on the watchlist, e.g.
                          "dot"/"nyc-aging"; compared via build_agency_profiles
                          .slug() so either form matches),
               members   (semicolon-separated member slugs from members.json),
               laws      (semicolon-separated matter_ids pinned on the
                          watchlist; a pinned law's own new duties, powers,
                          upcoming deadlines and overdue reports each count
                          as a match within whichever trackers the
                          subscriber has selected)
               keywords  (semicolon-separated words/phrases, matched on word
                          boundaries against titles, summaries, obligation
                          text, and fiscal narratives),
               added     (date, informational)
               nys_agencies (semicolon-separated NYS agency ids, slug() of the
                          name in nys_legislation_trackers/data/site/agencies.json;
                          optional column, missing or blank = no NYS section.
                          Adds "New York State deadlines": NYS duties whose
                          next date on the deadline timeline falls in the next 45
                          days, for those agencies only; monthly duties left out)
               districts (semicolon-separated council district numbers 1-51;
                          optional column, missing = none. Each requested
                          district gets a "District N this month" section:
                          the current member, last month's 311 volume vs its
                          prior-11-month average, laws the member had enacted
                          in the last 31 days, and a count of overdue duties
                          from laws they sponsored or co-sponsored)
  civic_reference/legislation_implementation_tracker/data/alerts_state.json
      {"announced_matter_ids": [...], "announced_fiscal_ids": [...],
       "deadline_state_seeded": bool, "announced_upcoming_ids": [...],
       "announced_overdue_ids": [...], "announced_nys_upcoming_ids": [...]}  (the last one holds id@date)
      Seeded with the full backlog at launch so subscribers only hear about
      genuinely new records.

Env:
  PREMIUM_DIR   path to the premium repo checkout (required)
  GMAIL_USER    sending Gmail address (required unless DRY_RUN)
  GMAIL_APP_PASSWORD  app password (required unless DRY_RUN)
  DRY_RUN=1     print what would be sent, send nothing, do not update state

The caller commits the updated alerts_state.json in the premium checkout.

Usage:
    PREMIUM_DIR=/tmp/premium python3 pipeline/send_alerts.py
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITE_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "CNAME").is_file())  # repo root by marker, safe across folder moves
sys.path.insert(0, str(HERE))
from build_agency_profiles import slug  # noqa: E402
sys.path.insert(0, str(SITE_ROOT / "pipeline"))
from agency_canon import canonicalize  # noqa: E402
sys.path.insert(0, str(SITE_ROOT / "shared"))
import alert_engine  # noqa: E402

_IGNORE_AGENCY_CODES = {"n/a", "coordinator"}
BASE = HERE.parent
IMPL_DATA = SITE_ROOT / "tools/legislation/implementation/data"
FISCAL_JSON = SITE_ROOT / "tools/legislation/fiscal/data/fiscal_impacts.json"
MEMBERS_JSON = BASE / "data" / "members.json"
REPORT_FILINGS_JSON = IMPL_DATA / "report_filings.json"
MEMBER_CONTEXT_JSON = BASE / "data" / "member_context.json"

TRACKER_URL = "https://data.nycuriosity.com/tools/legislation/implementation"
FISCAL_URL = "https://data.nycuriosity.com/tools/legislation/fiscal/"
BACKFILL_DAYS = 120
ALERTS_URL = "https://premium.nycuriosity.com/civic_reference/legislation_implementation_tracker/alerts/"
MEMBER_PROFILE_URL = "https://data.nycuriosity.com/tools/legislation/council-members/?member="
DISTRICT_BRIEF_URL = "https://premium.nycuriosity.com/civic_reference/nyc_council_legislation_trackers/district-briefs/?district="

DEADLINE_WINDOW_DAYS = 45
NYS_SITE = SITE_ROOT / "tools/nys-legislation/data/site"
NYS_TIMELINE_URL = "https://data.nycuriosity.com/tools/nys-legislation/deadlines/"
NYS_DUTY_URL = "https://data.nycuriosity.com/tools/nys-legislation/duties/?id="


def load_premium_paths() -> tuple[Path, Path]:
    return alert_engine.premium_paths(
        ("civic_reference", "legislation_implementation_tracker", "data"),  # path-ok: premium path
        "alert_subscriptions.csv", "alerts_state.json")


def kw_hit(keywords: set[str], blob: str) -> list[str]:
    """Keywords found in blob on word boundaries, case-insensitive."""
    hits = []
    for kw in keywords:
        if re.search(r"\b" + re.escape(kw) + r"\b", blob, re.I):
            hits.append(kw)
    return sorted(hits)


def fmt_money(n) -> str:
    if n is None:
        return "n/a"
    a = abs(n)
    if a >= 1e9:
        return f"${a/1e9:.1f}B"
    if a >= 1e6:
        return f"${a/1e6:.1f}M"
    if a >= 1e3:
        return f"${round(a/1e3)}K"
    return f"${a:,.0f}"


def fiscal_line(r) -> str:
    """Net < 0 is a cost to the city, per the fiscal tracker's own sign
    convention; > 0 is revenue; 0 is no net impact."""
    n = r.get("net_fiscal_impact")
    if n is None:
        return "Net fiscal impact: n/a"
    if n < 0:
        return f"Net cost to the city: {fmt_money(n)}"
    if n > 0:
        return f"Net revenue for the city: {fmt_money(n)}"
    return "No net fiscal impact"


def fiscal_bill_url(r) -> tuple[str, str]:
    """(label, url) for a fiscal record: a per-bill deep link into the
    tracker (?intro=<digits>, the same param the tracker's own deep-link
    code reads) when the file number has digits to key on, else the plain
    tracker link."""
    fn = r.get("file_number") or ""
    m = re.search(r"\d+", fn)
    if m:
        return "Fiscal record", f"{FISCAL_URL}?intro={int(m.group())}"
    return "Fiscal tracker", FISCAL_URL


def agency_label(o) -> str:
    """Display name for an obligation/power's actor. Unresolved actors
    ("each covered agency", "not specified in the law text", "the
    administrating agency", ...) never show that raw text in an alert."""
    if o.get("agency_matched"):
        return o.get("agency_full") or o.get("agency") or "Agency not named in the law"
    return "Agency not named in the law"


def parse_ymd(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def parse_any_date(s: str | None) -> date | None:
    """YYYY-MM-DD (optionally followed by a time) or 'May 19, 2026'; None
    when the value is empty or unparseable."""
    s = (s or "").strip()
    if not s:
        return None
    d = parse_ymd(s[:10])
    if d:
        return d
    for fmt in ("%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def crosswalk_slug_names() -> dict[str, str]:
    """slug(canonical) -> canonical, from the crosswalk the alerts page reads:
    the page saves agency slugs, and a slug like 'nyc-aging' only resolves to
    its agency code (DFTA) through the crosswalk name."""
    path = IMPL_DATA / "agency_crosswalk.json"
    if not path.exists():
        return {}
    rows = json.loads(path.read_text()).get("agencies", [])
    return {slug(a["canonical"]): a["canonical"] for a in rows if a.get("canonical")}


def fmt_date(d: date) -> str:
    return f"{d:%b} {d.day}, {d.year}"


def month_label(ym: str) -> str:
    y, mo = ym.split("-")
    return f"{date(int(y), int(mo), 1):%B %Y}"


def agency_hits(want_ag_slugs: set[str], want_ag_canon: set[str], agency_codes) -> list[str]:
    """Original-cased agency codes that match a subscriber value, either by
    slug() (so "DOT" on the alerts page and "dot" on the watchlist both
    match) or by agency_canon.py's canonical code (so "DOE" and "NYCPS"
    match each other). A code like 'DOHMH, ACS, DSS' is split on commas
    first; 'N/A' and 'Coordinator' are not agencies and never match."""
    hits: list[str] = []
    seen: set[str] = set()
    for raw in agency_codes:
        for part in str(raw).split(","):
            part = part.strip()
            if not part or part.lower() in _IGNORE_AGENCY_CODES or part in seen:
                continue
            canon, _ = canonicalize(part)
            if slug(part) in want_ag_slugs or (canon and canon in want_ag_canon):
                hits.append(part)
                seen.add(part)
    return sorted(hits)


def load_nys_upcoming(today: date, cutoff: date) -> tuple[list, dict[str, str]]:
    """State duties whose next due date falls in [today, cutoff], from the deadline timeline's own file, plus {agency name: full name}.
    Each row carries `due` (the next date, which a repeating duty has every time it comes around) and `key` (id@date, so each date is announced once).
    Monthly duties are left out: they would fill every email (Tal, Dec 31 2026). Empty when the data is absent."""
    src = NYS_SITE / "deadlines_ahead.json"
    if not src.exists():
        return [], {}
    sys.path.insert(0, str(SITE_ROOT / "tools/nys-legislation/pipeline"))
    from build_deadlines import group          # the same arithmetic the timeline page uses
    full = {}
    ag_path = NYS_SITE / "agencies.json"
    if ag_path.exists():
        full = {a["name"]: a.get("full_name") or a["name"] for a in json.loads(ag_path.read_text())}
    out = []
    for r in json.loads(src.read_text())["rows"]:
        kind, due = group(r, today.isoformat())
        if kind in ("once", "repeats") and r.get("n") != 1 and today <= parse_ymd(due) <= cutoff:
            out.append({**r, "due": due, "key": f"{r['i']}@{due}"})
    return out, full


def nys_state(known: set, announced: list, today: date) -> list[str]:
    """The id@date keys to remember. A date that has passed cannot come up again, so its key is dropped."""
    keys = known | {r["key"] for r in announced}
    return sorted(k for k in keys if "@" not in k or k.rsplit("@", 1)[1] >= today.isoformat())


def all_sends_failed(sent: int, failed: int) -> bool:
    """True when at least one email was attempted and none went out."""
    return failed > 0 and sent == 0


def main() -> None:
    dry = alert_engine.is_dry()
    subs_path, state_path = load_premium_paths()

    laws = json.loads((IMPL_DATA / "laws.json").read_text())["laws"]
    obligations = json.loads((IMPL_DATA / "obligations.json").read_text())["obligations"]
    powers_path = IMPL_DATA / "powers.json"
    powers = json.loads(powers_path.read_text())["powers"] if powers_path.exists() else []
    fiscal = json.loads(FISCAL_JSON.read_text())["records"]
    members_doc = json.loads(MEMBERS_JSON.read_text())
    report_filings = (json.loads(REPORT_FILINGS_JSON.read_text())["filings"]
                       if REPORT_FILINGS_JSON.exists() else {})
    member_context = (json.loads(MEMBER_CONTEXT_JSON.read_text())
                       if MEMBER_CONTEXT_JSON.exists() else {})

    state = alert_engine.read_state(state_path, {})
    known_impl = set(state.get("announced_matter_ids", []))
    known_fiscal = set(state.get("announced_fiscal_ids", []))
    new_laws = [l for l in laws if l["matter_id"] not in known_impl]
    new_fiscal = [r for r in fiscal if r["matter_id"] not in known_fiscal]

    # Backfills (an audit or re-extraction adding old laws or statements) must
    # never reach members as news: an unannounced record whose own date is more
    # than BACKFILL_DAYS old is recorded as announced without being emailed.
    # A record with no date counts as old. The state update below records them.
    stale_date = date.today() - timedelta(days=BACKFILL_DAYS)
    def recent(*vals):
        ds = [d for d in (parse_any_date(v) for v in vals) if d]
        return bool(ds) and max(ds) >= stale_date
    backfill_laws = [l for l in new_laws if not recent(l.get("enactment_date"))]
    backfill_fiscal = [r for r in new_fiscal
                       if not recent(r.get("date_prepared"), r.get("hearing_date"))]
    if backfill_laws or backfill_fiscal:
        print(f"Backfill, recorded without alerting: {len(backfill_laws)} laws, "
              f"{len(backfill_fiscal)} fiscal records older than {BACKFILL_DAYS} days.")
    new_laws = [l for l in new_laws if l not in backfill_laws]
    new_fiscal = [r for r in new_fiscal if r not in backfill_fiscal]
    print(f"{len(new_laws)} new laws (implementation), "
          f"{len(new_fiscal)} new bills (fiscal).")

    # ── deadlines: upcoming duties and newly overdue reports ──────────────
    today = date.today()
    upcoming_cutoff = today + timedelta(days=DEADLINE_WINDOW_DAYS)

    def is_overdue(o) -> bool:
        status = (report_filings.get(o["obligation_id"]) or {}).get("status")
        dd = parse_ymd(o.get("deadline_date"))
        return status == "overdue" or (status == "never filed" and dd is not None and dd < today)

    upcoming_all, overdue_all = [], []
    for o in obligations:
        dd = parse_ymd(o.get("deadline_date"))
        if dd is not None and today <= dd <= upcoming_cutoff:
            upcoming_all.append(o)
        # Restated duties are existing code the law reprints, not a new
        # obligation the agency owes a report on: never count them overdue.
        if not o.get("restated") and is_overdue(o):
            overdue_all.append(o)

    deadline_seeded = bool(state.get("deadline_state_seeded"))
    known_upcoming = set(state.get("announced_upcoming_ids", []))
    known_overdue = set(state.get("announced_overdue_ids", []))
    # Duties of a backfilled law are recorded as announced, never emailed,
    # same as the law itself.
    backfill_ids = {l["matter_id"] for l in backfill_laws}
    known_upcoming |= {o["obligation_id"] for o in upcoming_all if o["matter_id"] in backfill_ids}
    known_overdue |= {o["obligation_id"] for o in overdue_all if o["matter_id"] in backfill_ids}
    if not deadline_seeded:
        known_upcoming = {o["obligation_id"] for o in upcoming_all}
        known_overdue = {o["obligation_id"] for o in overdue_all}
        new_upcoming: list = []
        new_overdue: list = []
        print(f"Deadline state seeded: {len(known_upcoming)} upcoming, "
              f"{len(known_overdue)} overdue ids stored without sending.")
    else:
        new_upcoming = [o for o in upcoming_all if o["obligation_id"] not in known_upcoming]
        new_overdue = [o for o in overdue_all if o["obligation_id"] not in known_overdue]
        print(f"{len(new_upcoming)} newly upcoming deadlines, "
              f"{len(new_overdue)} newly overdue reports.")

    # NYS deadlines: only read when some subscriber chose NYS agencies, so an
    # NYC-only run never touches the NYS data. Window duties not yet announced.
    nys_known = set(state.get("announced_nys_upcoming_ids", []))
    nys_new: list = []
    nys_full: dict[str, str] = {}

    new_law_ids = {l["matter_id"] for l in new_laws}
    agencies_by_law: dict[str, set] = {}
    impl_text: dict[str, list] = {}
    for o in obligations:
        mid = o["matter_id"]
        if mid not in new_law_ids:
            continue
        if o.get("restated"):     # existing code the law reprints, not new
            continue
        if o["agency_matched"]:
            agencies_by_law.setdefault(mid, set()).add(o["agency"])
        impl_text.setdefault(mid, []).append(
            f"{o.get('action_summary','')} {o.get('deliverable_type','')} "
            f"{o.get('agency_full','')} {o.get('quote','')}")
    impl_blob = {l["matter_id"]:
                 f"{l.get('title','')} {l.get('summary','')} "
                 + " ".join(impl_text.get(l["matter_id"], []))
                 for l in new_laws}

    # powers arrive with their law, so a new law is the unit here too, and the
    # announced-laws state covers them (no backlog of powers added to old laws)
    power_agencies_by_law: dict[str, set] = {}
    powers_by_law: dict[str, list] = {}
    for o in powers:
        mid = o["matter_id"]
        if mid not in new_law_ids:
            continue
        if o.get("restated"):     # existing code the law reprints, not new
            continue
        if o.get("agency_matched"):
            power_agencies_by_law.setdefault(mid, set()).add(o["agency"])
        powers_by_law.setdefault(mid, []).append(o)
    power_blob = {mid: " ".join(
        f"{o.get('action_summary','')} {o.get('deliverable_type','')} {o.get('agency_full','')} {o.get('quote','')}"
        for o in rows) for mid, rows in powers_by_law.items()}

    fiscal_blob = {}
    for r in new_fiscal:
        bits = [r.get("title") or "", r.get("impact_narrative_revenue") or "",
                r.get("impact_narrative_expenditure") or ""]
        for pb in r.get("program_breakdowns") or []:
            bits.append(f"{pb.get('program') or ''} {pb.get('description') or ''}")
        fiscal_blob[r["matter_id"]] = " ".join(bits)

    # member slug -> matter_ids per tracker
    impl_by_member: dict[str, set] = {}
    fiscal_by_member: dict[str, set] = {}
    member_names: dict[str, str] = {}
    members_by_district: dict[int, dict] = {}
    for m in members_doc["members"]:
        member_names[m["id"]] = m["full_name"]
        impl_by_member[m["id"]] = {
            x["k"].split(":", 1)[1] for x in m.get("legislation", [])
            if x["k"].startswith("impl:")}
        fiscal_by_member[m["id"]] = {
            x["k"].split(":", 1)[1] for x in m.get("legislation", [])
            if x["k"].startswith("fiscal:")}
        if m.get("current") and m.get("district"):
            members_by_district[m["district"]] = m

    obligations_by_matter: dict[str, list] = defaultdict(list)
    for o in obligations:
        obligations_by_matter[o["matter_id"]].append(o)
    laws_by_matter = {l["matter_id"]: l for l in laws}
    districts_311 = member_context.get("districts_311", {})

    district_cache: dict[int, list[str]] = {}

    def district_section(n: int) -> list[str]:
        if n in district_cache:
            return district_cache[n]
        member = members_by_district.get(n)
        lines = [f"District {n} this month", ""]
        if member:
            lines.append(
                f"Represented by {member['full_name']}: "
                f"{MEMBER_PROFILE_URL}{member['id']}")

        d311 = districts_311.get(str(n))
        monthly = (d311 or {}).get("monthly") or []
        if monthly:
            last = monthly[-1]["n"]
            label = month_label(monthly[-1]["month"])
            prior = [x["n"] for x in monthly[:-1]]
            if len(prior) >= 6:
                avg = sum(prior) / len(prior)
                pct = round(abs(last - avg) / avg * 100) if avg else 0
                direction = "above" if last >= avg else "below"
                lines.append(
                    f"District {n} residents filed {last:,} requests to 311 in {label}, "
                    f"{pct}% {direction} its monthly average for the "
                    f"prior 11 months.")
            else:
                lines.append(f"District {n} residents filed {last:,} requests to 311 in {label}.")

        if member:
            mid = member["id"]
            enacted = []
            for matter_id in impl_by_member.get(mid, set()):
                law = laws_by_matter.get(matter_id)
                if not law or not law.get("enactment_date"):
                    continue
                d = parse_ymd(law["enactment_date"])
                if d and d <= today and (today - d).days <= 31:
                    enacted.append((d, law, matter_id))
            for d, law, matter_id in sorted(enacted, key=lambda t: t[0], reverse=True):
                lines.append(
                    f"- {law.get('law_number_display') or law.get('file_number')}: "
                    f"{law['title']}, enacted {fmt_date(d)}. "
                    f"{TRACKER_URL}/law/?law={matter_id}")

            overdue_count = 0
            for matter_id in impl_by_member.get(mid, set()):
                for o in obligations_by_matter.get(matter_id, []):
                    if not o.get("restated") and is_overdue(o):
                        overdue_count += 1
            if overdue_count:
                lines.append(
                    f"{overdue_count} overdue duties from laws "
                    f"{member['full_name']} sponsored or co-sponsored: "
                    f"{DISTRICT_BRIEF_URL}{n}")

        lines.append("")
        district_cache[n] = lines
        return lines

    subscribers = alert_engine.read_subscribers(subs_path, "alert_subscriptions.csv")

    slug_names = crosswalk_slug_names()
    if any(alert_engine.splitfield(s_, "nys_agencies") for s_ in subscribers):
        nys_window, nys_full = load_nys_upcoming(today, upcoming_cutoff)
        nys_new = [r for r in nys_window if r["key"] not in nys_known]
        print(f"{len(nys_new)} newly upcoming NYS deadlines.")
    sent = 0
    failed = 0
    for sub_no, sub in enumerate(subscribers, 1):
        email = sub["email"].strip()

        def splitfield(name):
            return alert_engine.splitfield(sub, name)

        want_trackers = ({t.lower() for t in splitfield("trackers")}
                          or {"impl", "powers", "fiscal", "deadlines"})
        want_ag = splitfield("agencies")
        want_ag_slugs = {slug(a) for a in want_ag}
        want_ag_canon = {c for c in (canonicalize(a)[0] for a in want_ag) if c}
        # a saved slug that is not a canonical code ("nyc-aging") resolves
        # through the crosswalk name it was made from
        want_ag_canon |= {c for c in (canonicalize(slug_names[slug(a)])[0]
                                      for a in want_ag if slug(a) in slug_names) if c}
        want_mem = splitfield("members")
        want_laws = splitfield("laws")
        want_kw = {k.lower() for k in splitfield("keywords")}
        want_districts = []
        for x in splitfield("districts"):
            try:
                n = int(x)
            except ValueError:
                continue
            if 1 <= n <= 51:
                want_districts.append(n)

        impl_matches, power_matches, fiscal_matches = [], [], []
        if "impl" in want_trackers:
            for l in new_laws:
                mid = l["matter_id"]
                hit_ag = agency_hits(want_ag_slugs, want_ag_canon, agencies_by_law.get(mid, set()))
                hit_mem = sorted(s for s in want_mem if mid in impl_by_member.get(s, set()))
                hit_kw = kw_hit(want_kw, impl_blob[mid])
                if hit_ag or hit_mem or hit_kw or mid in want_laws:
                    impl_matches.append(l)
        if "powers" in want_trackers:
            for l in new_laws:
                mid = l["matter_id"]
                if mid not in powers_by_law:
                    continue
                hit_ag = agency_hits(want_ag_slugs, want_ag_canon, power_agencies_by_law.get(mid, set()))
                hit_mem = sorted(s for s in want_mem if mid in impl_by_member.get(s, set()))
                hit_kw = kw_hit(want_kw, f"{l.get('title','')} {power_blob[mid]}")
                if hit_ag or hit_mem or hit_kw or mid in want_laws:
                    power_matches.append(l)
        if "fiscal" in want_trackers:
            for r in new_fiscal:
                mid = r["matter_id"]
                hit_ag = agency_hits(want_ag_slugs, want_ag_canon, r.get("agencies_abbrev") or [])
                hit_mem = sorted(s for s in want_mem if mid in fiscal_by_member.get(s, set()))
                hit_kw = kw_hit(want_kw, fiscal_blob[mid])
                if hit_ag or hit_mem or hit_kw or mid in want_laws:
                    fiscal_matches.append(r)

        # One entry per law: merge the duties (impl) and powers sections.
        law_matches = []
        seen_law_ids: set[str] = set()
        for l in new_laws:
            mid = l["matter_id"]
            in_impl = any(x["matter_id"] == mid for x in impl_matches)
            in_powers = any(x["matter_id"] == mid for x in power_matches)
            if (in_impl or in_powers) and mid not in seen_law_ids:
                seen_law_ids.add(mid)
                law_matches.append(l)

        upcoming_matches, overdue_matches = [], []
        if "deadlines" in want_trackers:
            def deadline_hit(o):
                hit_ag = agency_hits(want_ag_slugs, want_ag_canon, {o["agency"]}) if o.get("agency_matched") else []
                hit_mem = {s for s in want_mem if o["matter_id"] in impl_by_member.get(s, set())}
                blob = (f"{o.get('action_summary','')} {o.get('quote','')} "
                        f"{o.get('law_number_display','')} {o.get('agency_full','')}")
                hit_kw = kw_hit(want_kw, blob)
                return bool(hit_ag or hit_mem or hit_kw or o["matter_id"] in want_laws)

            upcoming_matches = [o for o in new_upcoming if deadline_hit(o)]
            overdue_matches = [o for o in new_overdue if deadline_hit(o)]

        want_nys = {slug(a) for a in splitfield("nys_agencies")}
        nys_matches = []
        if want_nys:
            # agency match only (keywords are NYC-side), and only dates not announced
            # before: each due date is listed once, in the first monthly email after
            # it enters the window. A yearly duty comes back with its next date.
            nys_matches = [r for r in nys_new if slug(r.get("a") or "") in want_nys]

        district_lines: list[str] = []
        for n in sorted(want_districts):
            district_lines += district_section(n)

        if not law_matches and not fiscal_matches and not upcoming_matches \
                and not overdue_matches and not nys_matches and not district_lines:
            continue

        lines = ["New this month for what you follow:", ""]
        if law_matches:
            lines.append("New laws")
            lines.append("")
            for l in law_matches:
                mid = l["matter_id"]
                duties_n = len(impl_text.get(mid, []))
                powers_n = len(powers_by_law.get(mid, []))
                parts = []
                if duties_n:
                    parts.append(f"{duties_n} dut{'y' if duties_n == 1 else 'ies'}")
                if powers_n:
                    parts.append(f"{powers_n} power{'s' if powers_n != 1 else ''}")
                agencies = sorted(agencies_by_law.get(mid, set()) | power_agencies_by_law.get(mid, set()))
                # "CB" is the crosswalk code for community boards
                names = ["community boards" if a == "CB" else a for a in agencies]
                agency_str = (", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1
                              else names[0] if names else "agencies the law does not name")
                combo = " and ".join(parts) if parts else "no new duties or powers"
                lines += [
                    f"- {l['law_number_display'] or l['file_number']}: {l['title']}",
                    f"  {combo[0].upper() + combo[1:]} for {agency_str}",
                    f"  Law page: {TRACKER_URL}/law/?law={mid}",
                    ""]
        if fiscal_matches:
            lines.append("New fiscal estimates")
            lines.append("")
            for r in fiscal_matches:
                label, url = fiscal_bill_url(r)
                lines += [
                    f"- {r.get('file_number')}: {r.get('title')}",
                    f"  {fiscal_line(r)}",
                    f"  Bill on Legistar: {r.get('legistar_url')}",
                    f"  {label}: {url}",
                    ""]
        if upcoming_matches:
            lines.append("Deadlines in the next 45 days")
            lines.append("")
            for o in upcoming_matches:
                dd = parse_ymd(o["deadline_date"])
                lines.append(
                    f"- {agency_label(o)}: {o['action_summary']} "
                    f"({o['law_number_display']}), due {fmt_date(dd)}")
            lines.append("")
        if overdue_matches:
            lines.append("Reports now overdue")
            lines.append("")
            for o in overdue_matches:
                dd = parse_ymd(o.get("deadline_date"))
                filing = report_filings.get(o["obligation_id"]) or {}
                status = filing.get("status")
                due_part = f", due {fmt_date(dd)}" if dd else ""
                line = (f"- {agency_label(o)}: {o['action_summary']} "
                        f"({o['law_number_display']}){due_part}"
                        f" · DORIS status: {status}")
                lines.append(line)
                if filing.get("doris_url"):
                    lines.append(f"  {filing['doris_url']}")
            lines.append("")
        if want_nys:
            lines.append("New York State deadlines")
            lines.append("")
            if nys_matches:
                for r in sorted(nys_matches, key=lambda r: (r["due"], r["i"])):
                    ag = nys_full.get(r.get("a"), r.get("a") or "Agency not named in the law")
                    lines += [
                        f"- {ag}: {r.get('s')} ({r.get('ln') or r.get('l')}), due {fmt_date(parse_ymd(r['due']))}"
                        + (" (the day the law takes effect)" if r.get("dk") == "on_effective_date" else ""),
                        f"  Duty page: {NYS_DUTY_URL}{r['i']}"]
            else:
                lines.append("No new NYS deadlines for your public bodies this month.")
            lines.append(f"Duties that come around every month are left out. Every date is on the timeline: {NYS_TIMELINE_URL}")
            lines.append("")
        lines += district_lines
        lines += [
            "--",
            "You receive these alerts as an NYCuriosity member.",
            f"To change or stop these alerts, visit {ALERTS_URL} or reply to this email.",
        ]
        body = "\n".join(lines)

        n_laws = len(law_matches)
        n_fiscal = len(fiscal_matches)
        n_upcoming = len(upcoming_matches)
        n_overdue = len(overdue_matches)
        n_nys = len(nys_matches)
        total = n_laws + n_fiscal + n_upcoming + n_overdue + n_nys
        bits = []
        if n_laws:
            bits.append(f"{n_laws} new law{'s' if n_laws != 1 else ''}")
        if n_fiscal:
            bits.append(f"{n_fiscal} fiscal estimate{'s' if n_fiscal != 1 else ''}")
        if n_upcoming:
            bits.append(f"{n_upcoming} upcoming deadline{'s' if n_upcoming != 1 else ''}")
        if n_overdue:
            bits.append(f"{n_overdue} overdue report{'s' if n_overdue != 1 else ''}")
        if n_nys:
            bits.append(f"{n_nys} NYS deadline{'s' if n_nys != 1 else ''}")
        if bits:
            subject = "NYCuriosity alert: " + ", ".join(bits)
        elif district_lines:
            subject = "NYCuriosity alert: your district this month"
        else:
            subject = "NYCuriosity alert: your monthly legislation update"

        if not alert_engine.deliver(email, subject, body, sub_no, len(subscribers), total, dry):
            failed += 1
            continue
        sent += 1

    if not dry and all_sends_failed(sent, failed):
        # every send failed (the mail login, most likely): leave the state as it
        # was so the next run sends this month's items, and fail the step so the
        # workflow flags it (Tal, Dec 26 2026)
        print(f"All {failed} sends failed. State not updated.")
        sys.exit(1)

    if not dry:
        state["announced_matter_ids"] = sorted({l["matter_id"] for l in laws})
        state["announced_fiscal_ids"] = sorted({r["matter_id"] for r in fiscal})
        if not deadline_seeded:
            state["deadline_state_seeded"] = True
            state["announced_upcoming_ids"] = sorted(known_upcoming)
            state["announced_overdue_ids"] = sorted(known_overdue)
        else:
            state["announced_upcoming_ids"] = sorted(
                known_upcoming | {o["obligation_id"] for o in new_upcoming})
            state["announced_overdue_ids"] = sorted(
                known_overdue | {o["obligation_id"] for o in new_overdue})
        if nys_new:
            state["announced_nys_upcoming_ids"] = nys_state(nys_known, nys_new, today)
        alert_engine.write_state(state_path, state)
        print(f"State updated. {sent} emails sent.")


if __name__ == "__main__":
    main()
