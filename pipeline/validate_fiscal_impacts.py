#!/usr/bin/env python3
"""
Regression suite for the NYC Council Fiscal Impacts Tracker data
(tools/legislation/fiscal/data/fiscal_impacts.json).

Sibling of the implementation tracker's validate_obligations.py, written Sep 2
2026 after two defects sat in the live table for months because every earlier
check verified that the pipeline RAN, never that its output was right:
  - 184 historical records linked to Legistar with REST MatterIds, which the
    website rejects as "Invalid parameters!";
  - the Bill # column showed whatever the fiscal statement printed (or the raw
    matter ID when it printed nothing), and there was not a single bill dated
    2024 because Legistar's attachment search caps at ~317 matters.

HARD failures are objectively wrong records (the pipeline's own filters or
invariants violated). SOFT counts are tracked month over month; a rising count
is the signal to look. The COVERAGE section compares the table against an
independent universe: the implementation tracker's list of enacted local laws.

Offline by default. `--links` re-fetches Legistar pages (source-grounded
check of the fields that sit above the document text: link validity, File #,
title). Usage:

    python3 pipeline/validate_fiscal_impacts.py                 # offline
    python3 pipeline/validate_fiscal_impacts.py --links 40      # + 40 random pages
    python3 pipeline/validate_fiscal_impacts.py --links all --json out.json --strict
"""
from __future__ import annotations

import argparse
import difflib
import json
import random
import re
import sys
import time
from collections import Counter, defaultdict

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from fetch_fiscal_impacts import is_proposed_bill  # noqa: E402  (one rule, shared with the pipeline)
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
TRACKER = REPO / "tools/legislation/fiscal"
DATA = TRACKER / "data" / "fiscal_impacts.json"
AGENCY_DATA = TRACKER / "agency-fiscal-impact" / "data.json"
SKIP = HERE / "no_impact_matters.json"
LAWS = REPO / "tools/legislation/implementation/data/laws.json"

sys.path.insert(0, str(HERE))
from agency_canon import canonicalize  # noqa: E402

FIRST_YEAR = 2014


def label(r: dict) -> str:
    return f"{r.get('legistar_file') or r.get('file_number') or '?'} [{r.get('matter_id')}]"


def year_of(r: dict) -> int | None:
    m = re.search(r"-(20\d{2})$", r.get("legistar_file") or "")
    if m:
        return int(m.group(1))
    if r.get("date_prepared"):
        return int(str(r["date_prepared"])[:4])
    return None


def later_column_dwarfs_total(r: dict, overrides: dict | None = None) -> bool:
    """SOFT rule (Oct 12 2026, Int 1557-2019): the totals came from one column
    (full_impact_column or last_year_column) while another column's net is at
    least 3x the stored net and at least $10M, and no override in
    fiscal_overrides.json pins the figure for this same statement (keyed on
    attachment_id, so a stale `audited` stamp or a newer statement never hides
    a record). A statement pricing a multi-year plan looks like this."""
    if r.get("totals_basis") not in ("full_impact_column", "last_year_column"):
        return False
    ov = (overrides or {}).get(str(r.get("matter_id")))
    if ov and str(ov.get("attachment_id")) == str(r.get("attachment_id")):
        return False
    net = abs(r.get("net_fiscal_impact") or 0)
    return any(abs(c.get("net") or 0) >= max(3 * net, 10_000_000)
               for c in (r.get("fiscal_table_columns") or []))


_COUNT = (r"(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
          r"sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|[2-9]|[1-9]\d+)")
_OVER_YEARS = rf"\bover (?:the (?:next|first|following) |a |an |the )?(?:{_COUNT}[- ](?:fiscal )?years?\b|(?:fiscal )?years\b)"
_MULTI_AMOUNT = re.compile(r"\$\s?\d[\d.,]*\s*(?:million|billion|thousand)?[^.]{0,80}" + _OVER_YEARS, re.I)
_MULTI_TOTAL = re.compile(r"\btotal(?:ing|s)?\b[^.]{0,60}" + _OVER_YEARS + r"[^.]{0,40}", re.I)
# a per-unit amount ("For each megawatt ... $4.6 million over 20 years") is a rate,
# not the bill's total: checked against the whole sentence, since the unit
# usually comes before the dollar figure
_PER_UNIT = re.compile(r"\bfor each\b|\bper (?:megawatt|MW|unit|vehicle|household|building|person|license|permit)\b", re.I)
# an annual figure, or the pension actuarial wording, is not a multi-year total
_NOT_A_TOTAL = re.compile(r"per (?:fiscal )?year|per annum|annual(?:ly)?|each (?:fiscal )?year|every (?:fiscal )?year|"
                          r"a year|yearly|amortiz|recogni[sz]ed|unfunded|\bUAL\b", re.I)


_FIGURE_FIELDS = ("total_revenue", "total_expenditure", "total_capital", "net_fiscal_impact", "fiscal_table_columns")


def _pins_figures(r: dict, overrides: dict | None) -> bool:
    """An override for this statement that sets a figure (or removes the bill).
    One that only sets a basis, agency or note leaves the figures unaudited, so
    the figure checks still read them (Dec 11 2026 audit: 42 such records)."""
    ov = (overrides or {}).get(str(r.get("matter_id")))
    if not (ov and str(ov.get("attachment_id")) == str(r.get("attachment_id"))):
        return False
    return bool(ov.get("remove")) or any(f in (ov.get("set") or {}) for f in _FIGURE_FIELDS)


def _pinned_by_override(r: dict, overrides: dict | None) -> bool:
    ov = (overrides or {}).get(str(r.get("matter_id")))
    return bool(ov and str(ov.get("attachment_id")) == str(r.get("attachment_id")))


def narrative_multi_year_total(r: dict, overrides: dict | None = None) -> str | None:
    """SOFT rule (Oct 14 2026, Int 0198-2014 and Int 0697-2024): the cost or
    revenue narrative states a money amount totalled over several years ("$12
    million over the next ten fiscal years", "$12,500,000 ... over five years")
    but the stored figure is not a whole-program total. Returns the matching
    text, or None. Not flagged: program_life_sum and package records, an
    override for the same statement, annual wording inside the match ("$1
    million per year over the next five years"), and pension actuarial text
    ("would amortize over six years")."""
    if r.get("totals_basis") in ("program_life_sum", "package") or r.get("package_note"):
        return None
    if _pinned_by_override(r, overrides):
        return None
    for fld in ("impact_narrative_expenditure", "impact_narrative_revenue"):
        text = re.sub(r"\s+", " ", r.get(fld) or "")
        for pat in (_MULTI_AMOUNT, _MULTI_TOTAL):
            for m in pat.finditer(text):
                span = m.group(0)
                if _NOT_A_TOTAL.search(span):
                    continue
                cut = text.rfind(". ", 0, m.start())
                start = cut + 2 if cut >= 0 else 0
                end = text.find(". ", m.end())
                if _PER_UNIT.search(text[start:end if end >= 0 else len(text)]):
                    continue
                if pat is _MULTI_TOTAL and "$" not in span:
                    continue
                return span.strip()
    return None


# "capital funding" and "capital expenditure(s)" added Dec 20 2026 (Int 0862-2026:
# "$36.5 million in capital funding" sat under expenditure and passed the check).
_CAPITAL_PHRASE = re.compile(r"capital\s+(?:budget|costs?|funding|funds|expenditures?)\b", re.I)
# A sentence that names capital and a dollar figure but prices no capital cost:
# the cost "cannot be determined" (the dollar figure is a project threshold,
# Int 0910-2024) or is quoted per unit ("ranges from $160 for stop signs",
# Int 0009-2018), Dec 11 2026, or the figure is OMB's estimate, which the
# Council's own figure replaces (Int 0910-2024, Dec 20 2026).
_CAPITAL_NOT_PRICED = re.compile(r"cannot be (?:determined|estimated)|undeterminable|\bOMB[\u2019']s estimate\b|ranges? from \$[\d,.]+(?:\s*(?:million|billion|thousand))? for |\bper (?:unit|sign|signal|device)\b", re.I)


def narrative_says_capital_but_capital_null(r: dict) -> str | None:
    """SOFT rule (Dec 3 2026, Int 0846-2026): the expenditure narrative prices a
    cost on the capital budget ("an impact on the City's capital budget of $8
    million over four fiscal years") while total_capital is null or 0, so the
    cost sits under expenditure or nowhere. Returns the sentence, or None. A
    sentence counts only when it names "capital budget" or "capital cost(s)"
    AND a dollar figure; "no impact on the capital budget" does not."""
    if r.get("package_note") or (r.get("total_capital") or 0) != 0:
        return None
    text = re.sub(r"\s+", " ", r.get("impact_narrative_expenditure") or "")
    for sent in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text):
        if _CAPITAL_PHRASE.search(sent) and re.search(r"\$\s*\d", sent) and not _CAPITAL_NOT_PRICED.search(sent):
            return sent.strip()
    return None


_MONEY = r"\$\s?([\d,]+(?:\.\d+)?)\s*(million|billion|thousand)?"
_RANGE = re.compile(r"(?:between\s+)?" + _MONEY + r"\s*(?:to|and|-|–)\s*" + _MONEY, re.I)


def _usd(n: str, unit: str | None) -> float:
    return float(n.replace(",", "")) * {"million": 1e6, "billion": 1e9, "thousand": 1e3}.get((unit or "").lower(), 1)


_BY_CHOICE = re.compile(
    r"(?:in the event (?:that )?|if |should |were )(?:the )?(?:City|Administration|Department|Mayor|agency|(?-i:[A-Z]{2,6}))(?: to)?"
    r"\s+(?:elects?|chooses?|decides?|opts?|were to)\b(?!\s+not\b)|subject to (?:appropriation|available appropriations)", re.I)


def narrative_cost_by_choice(r: dict, overrides: dict | None = None) -> str | None:
    """SOFT rule (Tal, Dec 11 2026, Int 1447-2017): a narrative sentence prices
    a cost the City takes on only by choice ("in the event that the City elects
    to provide funding ... $4 million to $5 million") while the record stores
    a non-zero figure. Such a cost is not the bill's, so the figure may hold it.
    Returns the sentence, or None. A sentence counts only with a dollar figure,
    so "subject to appropriation" alone (Int 0553-2026, Int 0673-2022) passes;
    an override for the same statement exempts the record."""
    if not (r.get("net_fiscal_impact") or r.get("total_expenditure") or r.get("total_revenue") or r.get("total_capital")):
        return None
    if _pins_figures(r, overrides):
        return None
    totals = {r.get(f) for f in ("total_revenue", "total_expenditure", "total_capital")} - {None, 0}
    for fld in ("impact_narrative_expenditure", "impact_narrative_revenue"):
        text = re.sub(r"\s+", " ", r.get(fld) or "")
        for sent in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text):
            if _BY_CHOICE.search(sent) and re.search(r"\$\s*\d", sent):
                # flag only when a stored figure IS the conditional amount (or a
                # range's midpoint): Int 0385-2014 stores its required costs and
                # leaves the elective $1.9M out, which is right
                amounts = {_usd(n, u) for n, u in re.findall(_MONEY, sent)}
                amounts |= {(_usd(a, b or d) + _usd(c, d)) / 2 for a, b, c, d in _RANGE.findall(sent)}
                if totals & amounts:
                    return sent.strip()
    return None


_PLAN_ALREADY = re.compile(
    r"(?:(?:Preliminary|Executive|Adopted|Financial|Capital Commitment)\s+(?:Plan|Budget)[^.]{0,40}?\s(?:already\s+)?(?:included|includes|reflected|reflects|assumed|assumes)\b[^.]*?\$\s*\d"
    r"|already (?:accounts|accounted) for (?:the )?\$\s*\d|already (?:allocated|budgeted|appropriated) \$\s*\d)", re.I)


_ONE_TIME_LINE = re.compile(r"one-time|\bfor (?:Fiscal|FY)\s?\d{2,4} only\b", re.I)


def narrative_partly_in_plan(r: dict, overrides: dict | None = None) -> str | None:
    """SOFT rule (Tal, Dec 11 2026, Int 1002-2026): the narrative says a plan or
    budget already includes a dollar amount ("The Fiscal 2026 Preliminary Plan
    included $25 million in additional revenue") on a record that stores a
    figure. Only the remainder above the plan counts, so check the stored
    figure left the budgeted part out. Returns the matching text, or None. An
    override for the same statement exempts the record. Not flagged: a plan
    line that is one-time or for a single earlier year ("a one-time $40.5
    million investment", "$335,000 ... for Fiscal 2016 only"), where the
    stored recurring figure is the unbudgeted part (Int 2006-2020, Int
    0314-2014)."""
    if not (r.get("net_fiscal_impact") or r.get("total_expenditure") or r.get("total_revenue") or r.get("total_capital")):
        return None
    if _pins_figures(r, overrides) or r.get("costs_already_in_financial_plan"):
        return None
    for fld in ("impact_narrative_expenditure", "impact_narrative_revenue"):
        text = re.sub(r"\s+", " ", r.get(fld) or "")
        for sent in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text):
            if _PLAN_ALREADY.search(sent) and not _ONE_TIME_LINE.search(sent):
                return _PLAN_ALREADY.search(sent).group(0).strip()
    return None


def narrative_range_endpoint_stored(r: dict, overrides: dict | None = None) -> str | None:
    """SOFT rule (Tal, Dec 11 2026): a range in the narrative is stored at its
    midpoint ("$4 million to $5 million" is 4500000). Flags a record whose stored
    total equals the range's low or high end instead. "$4 to $5 million" takes
    the unit of the high end. Returns the range text, or None."""
    if _pins_figures(r, overrides):
        return None
    totals = {r.get(f) for f in ("total_revenue", "total_expenditure", "total_capital")} - {None, 0}
    for fld in ("impact_narrative_expenditure", "impact_narrative_revenue"):
        for m in _RANGE.finditer(re.sub(r"\s+", " ", r.get(fld) or "")):
            lo_n, lo_u, hi_n, hi_u = m.groups()
            lo, hi = _usd(lo_n, lo_u or hi_u), _usd(hi_n, hi_u)
            if hi > lo >= 1000 and (lo in totals or hi in totals) and (lo + hi) / 2 not in totals:
                return m.group(0)
    return None


def totals_differ_from_basis_column(r: dict, overrides: dict | None = None) -> str | None:
    """SOFT rule (Dec 12 2026): with totals_basis full_impact_column or
    last_year_column, the stored totals are that column's figures, after the
    one conversion the prompt makes (a revenue loss is stored as spending).
    Any other difference needs an override saying why (Int 1649-2017, Int
    0597-2014). Returns "stored vs column", or None."""
    b, cols = r.get("totals_basis"), r.get("fiscal_table_columns") or []
    if b not in ("full_impact_column", "last_year_column") or not cols or _pins_figures(r, overrides):
        return None
    col = cols[-1] if b == "last_year_column" else next((c for c in cols if re.match(r"full", c.get("label") or "", re.I)), None)
    if not col:
        return None
    st = tuple(r.get(k) or 0 for k in ("total_revenue", "total_expenditure", "total_capital"))
    co = tuple(col.get(k) or 0 for k in ("revenue", "expenditure", "capital"))
    if co[0] < 0:                                   # revenue loss counted as a cost
        co = (0, co[1] - co[0], co[2])
    if st != co:
        return f"stored {st} vs column {co}"
    return None


def _col_year(label_text: str) -> int | None:
    m = re.search(r"FY\s?(\d{2,4})\b", label_text or "")
    return int(m.group(1)) % 100 if m else None


def full_impact_column_earlier_than_succeeding(r: dict, overrides: dict | None = None) -> str | None:
    """SOFT rule (Oct 14 2026, Int 1150-2016): a column labelled "Full Fiscal
    Impact FYxx" names an earlier year than the "FY Succeeding Effective FYyy"
    column, so the label cannot be right (the statement's Full column is its
    first year), the succeeding-year column is larger, and the stored figure
    is the Full column's figure. An override
    for the same statement exempts the record. Returns a description or None."""
    if _pinned_by_override(r, overrides):
        return None
    cols = r.get("fiscal_table_columns") or []
    succ_cols = [c for c in cols if re.search(r"succeeding", c.get("label") or "", re.I) and _col_year(c.get("label")) is not None]
    if not succ_cols:
        return None
    succ = min(_col_year(c["label"]) for c in succ_cols)
    succ_net = max(abs(c.get("net") or 0) for c in succ_cols)
    stored = tuple(r.get(k) or 0 for k in ("total_revenue", "total_expenditure", "total_capital"))
    for c in cols:
        lab = c.get("label") or ""
        y = _col_year(lab)
        if y is None or not re.search(r"full\s+fiscal\s+impact", lab, re.I) or y >= succ:
            continue
        # a one-time first year followed by a zero (or equal) succeeding year is
        # an ordinary statement; the defect is a later year that costs MORE
        if succ_net <= abs(c.get("net") or 0):
            continue
        if tuple(c.get(k) or 0 for k in ("revenue", "expenditure", "capital")) == stored:
            return (f"{lab!r} is earlier than the succeeding-year column (FY{succ}), which is larger, "
                    f"and equals the stored figure")
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", help="write the full result here")
    ap.add_argument("--strict", action="store_true", help="exit 1 on any hard failure")
    ap.add_argument("--links", metavar="N|all", help="re-fetch N random (or all) Legistar pages")
    ap.add_argument("--today", default=date.today().isoformat())
    ap.add_argument("--seed", type=int, default=None, help="random seed for --links sampling")
    args = ap.parse_args()

    records = json.loads(DATA.read_text())["records"]
    _ov_path = Path(__file__).resolve().parent / "fiscal_overrides.json"
    OVERRIDES_BY_MATTER = json.loads(_ov_path.read_text()) if _ov_path.exists() else {}
    skips = json.loads(SKIP.read_text()) if SKIP.exists() else {}
    laws = json.loads(LAWS.read_text())["laws"] if LAWS.exists() else []
    hard: dict[str, list[str]] = defaultdict(list)
    soft: dict[str, list[str]] = defaultdict(list)
    soft["later_column_dwarfs_total"]  # always reported, 0 included
    soft["narrative_multi_year_total"]  # Oct 14 2026
    soft["full_impact_column_earlier_than_succeeding"]  # Oct 14 2026
    soft["narrative_says_capital_but_capital_null"]  # Dec 3 2026
    soft["narrative_cost_by_choice"]  # Dec 11 2026
    soft["narrative_partly_in_plan"]  # Dec 11 2026
    soft["narrative_range_endpoint_stored"]  # Dec 11 2026
    soft["totals_differ_from_basis_column"]  # Dec 12 2026

    # --- HARD: identity ------------------------------------------------------
    seen: Counter = Counter(str(r.get("matter_id")) for r in records)
    for mid, n in seen.items():
        if n > 1:
            hard["duplicate_matter_id"].append(f"{mid} x{n}")
    for r in records:
        url = r.get("legistar_url") or ""
        m = re.search(r"[?&]ID=(\d+)", url)
        if url and (not m or m.group(1) != str(r.get("matter_id"))):
            hard["legistar_url_id_differs_from_matter_id"].append(label(r))
        # REST MatterIds are 5-digit; web IDs are 7 digits from about 2011 and
        # 6 digits before (Int 0172-2010 is ID=657987, Oct 6 2026). A 5-digit
        # ID in a web URL is the exact Aug 2026 defect.
        if m and len(m.group(1)) < 6:
            hard["legistar_url_uses_rest_id"].append(label(r))

    # --- HARD: one statement counted twice (fiscal audit, Oct 6 2026) ----------
    # the same statement under a REST id and a web id (4 pairs), or one
    # package statement carrying full figures on several bills (CityFHEPS,
    # $3.3B four times): same totals and the same expenditure narrative
    sig: dict = defaultdict(list)
    for r in records:
        narr = re.sub(r"\s+", " ", (r.get("impact_narrative_expenditure") or "")).strip().lower()
        tot = tuple(r.get(k) for k in ("total_revenue", "total_expenditure", "total_capital"))
        if len(narr) > 80 and any(tot) and not r.get("package_note"):
            sig[(narr, tot)].append(label(r))
    # parallel bills can share a narrative word for word (Int 1085/1086-2016,
    # each with its own $10,000 statement), so only two shapes are errors: a
    # copy with no Legistar link (a REST-id duplicate) or a package statement
    by_label = {label(r): r for r in records}
    for (narr, _tot), group in sig.items():
        if len(group) < 2:
            continue
        rest_copy = any(not by_label[g].get("legistar_url") for g in group)
        package = re.search(r"\bpackage\b|assessed collectively|costed together|would also be used to comply|same resources", narr)
        if rest_copy or package:
            hard["same_statement_counted_twice"].append(" = ".join(group))
    enacted = {str(l.get("matter_id")) for l in laws}
    for mid, why in skips.items():
        if why == "proposed" and str(mid) in enacted:
            hard["enacted_law_skipped_as_proposed"].append(str(mid))

    # --- HARD: the pipeline's own filters -----------------------------------
    for r in records:
        rev, exp, cap, net = (r.get(k) for k in ("total_revenue", "total_expenditure", "total_capital", "net_fiscal_impact"))
        if all(not v for v in (rev, exp, cap, net)) and not r.get("package_note"):
            # package_note: Finance costed several intros as one package and the
            # full cost sits on one of them; the others are deliberately null.
            hard["all_totals_zero"].append(label(r))
        if r.get("cost_estimable") is False:
            hard["cost_not_estimable_included"].append(label(r))
        if re.search(r"\bMN-\d+", (r.get("title") or "") + " " + (r.get("file_number") or "")):
            hard["budget_modification_included"].append(label(r))
        # units: a total under $10,000 while the narrative speaks in millions or
        # billions means the model wrote the figure in millions (Sep 24 2026)
        big = max(abs(r.get(k) or 0) for k in ("total_expenditure", "total_capital", "total_revenue"))
        narr = (r.get("impact_narrative_expenditure") or "") + " " + (r.get("impact_narrative_revenue") or "")
        if 0 < big < 10000 and re.search(r"million|billion", narr, re.I):
            hard["amount_not_in_whole_dollars"].append(label(r))
        # the pipeline's own rule: an enacted law's final statement is titled
        # "Proposed Int. No. X-A", so a title check alone flags enacted laws
        if is_proposed_bill(r, str(r.get("matter_id"))):
            hard["proposed_bill_included"].append(label(r))
        if None not in (rev, exp, net):
            expected = (rev or 0) - (exp or 0) - (cap or 0)
            if abs(expected - net) > 1:
                hard["net_differs_from_revenue_minus_costs"].append(
                    f"{label(r)}: net {net:,.0f} vs {expected:,.0f}")
        # a time-limited program with no end year is unconfirmed coverage
        # (program_end_fy() returned None): flag it rather than silently
        # trusting an annual figure with no known program life
        # Dec 5 2026: the Type filter matches exact values, so a free-text
        # label ("Other", "Preconsidered Introduction") hides the row from it
        if r.get("legislation_type") not in ("Introduction", "Pre-Considered Introduction", "State Legislation Resolution"):
            hard["legislation_type_off_list"].append(f"{label(r)}: {r.get('legislation_type')!r}")
        if r.get("time_limited_program") and not r.get("program_end_fy"):
            soft["time_limited_without_program_end_fy"].append(label(r))
        if later_column_dwarfs_total(r, OVERRIDES_BY_MATTER):
            soft["later_column_dwarfs_total"].append(label(r))
        if narrative_multi_year_total(r, OVERRIDES_BY_MATTER):
            soft["narrative_multi_year_total"].append(label(r))
        if full_impact_column_earlier_than_succeeding(r, OVERRIDES_BY_MATTER):
            soft["full_impact_column_earlier_than_succeeding"].append(label(r))
        if narrative_says_capital_but_capital_null(r):
            soft["narrative_says_capital_but_capital_null"].append(label(r))
        if narrative_cost_by_choice(r, OVERRIDES_BY_MATTER):
            soft["narrative_cost_by_choice"].append(label(r))
        if narrative_partly_in_plan(r, OVERRIDES_BY_MATTER):
            soft["narrative_partly_in_plan"].append(label(r))
        if narrative_range_endpoint_stored(r, OVERRIDES_BY_MATTER):
            soft["narrative_range_endpoint_stored"].append(label(r))
        _d = totals_differ_from_basis_column(r, OVERRIDES_BY_MATTER)
        if _d:
            soft["totals_differ_from_basis_column"].append(f"{label(r)}: {_d}")
        fy_first = r.get("fy_first_effective")
        end_fy = r.get("program_end_fy")
        if fy_first and end_fy is not None:
            m_fy = re.search(r"(\d{2,4})", str(fy_first))
            if m_fy:
                first_num = int(m_fy.group(1)) % 100
                if end_fy < first_num:
                    hard["program_end_fy_before_fy_first_effective"].append(
                        f"{label(r)}: end FY{end_fy} < first FY{first_num}")
        if (rev or exp or cap) and not r.get("agencies_abbrev") and not r.get("package_note"):
            soft["nonzero_totals_no_agencies"].append(label(r))

    # --- status and summary (Oct 8 2026) ---------------------------------------
    law_ids = {str(l.get("matter_id")) for l in laws}
    for r in records:
        sg = r.get("status_group")
        if sg not in ("passed", "in_progress", "lapsed", "unknown"):
            hard["status_group_missing_or_invalid"].append(f"{label(r)}: {sg!r}")
        sb = r.get("status_bucket")
        want = ({"passed": ("enacted", "awaiting_mayor")}.get(sg) or (sg,))
        if sb not in ("enacted", "awaiting_mayor", "in_progress", "lapsed", "unknown"):
            hard["status_bucket_missing_or_invalid"].append(f"{label(r)}: {sb!r}")
        elif sb not in want:
            hard["status_bucket_inconsistent_with_group"].append(f"{label(r)}: {sb!r} vs {sg!r}")
        if str(r.get("matter_id")) in law_ids and sg != "passed":
            hard["enacted_law_not_passed"].append(f"{label(r)}: {sg!r}")
        if not r.get("status"):
            soft["missing_status"].append(label(r))
        if not r.get("summary_of_legislation"):
            soft["missing_summary"].append(label(r))
        if sg == "lapsed":
            soft["status_lapsed"].append(label(r))
        elif sg == "in_progress":
            soft["status_in_progress"].append(label(r))

    # --- SOFT: fields the page depends on -----------------------------------
    for r in records:
        if not r.get("legistar_file"):
            soft["legistar_file_missing"].append(label(r))
        if not r.get("legistar_url"):
            soft["legistar_url_missing"].append(label(r))
        if not r.get("file_number"):
            soft["file_number_missing"].append(label(r))
        if not r.get("date_prepared"):
            soft["date_prepared_missing"].append(label(r))
        if not r.get("prime_sponsor"):
            soft["prime_sponsor_missing"].append(label(r))
        if not r.get("agencies_abbrev"):
            soft["no_agency_attributed"].append(label(r))
        for a in r.get("agencies_abbrev") or []:
            canon, _ = canonicalize(a)
            if canon != a:
                soft["agency_not_canonical"].append(f"{label(r)}: {a!r} -> {canon!r}")
        for pb in r.get("program_breakdowns") or []:
            if pb.get("amount") in (None, 0) and pb.get("cost_type"):
                soft["breakdown_line_without_amount"].append(f"{label(r)}: {pb.get('program')}")

    # --- SOFT: derived chart data in sync -----------------------------------
    if AGENCY_DATA.exists():
        n_chart = len(json.loads(AGENCY_DATA.read_text()).get("records", []))
        if n_chart != len(records):
            soft["agency_chart_data_out_of_sync"].append(
                f"agency-fiscal-impact/data.json has {n_chart} records, table has {len(records)}")
    else:
        soft["agency_chart_data_out_of_sync"].append("agency-fiscal-impact/data.json missing")

    # --- COVERAGE vs the enacted-law universe --------------------------------
    # Every enacted local law should be either in the table or in the skip
    # list (checked, no storable impact). Anything else was never looked at.
    in_table = {str(r.get("matter_id")) for r in records}
    in_skip = set(skips)
    coverage: dict[str, dict] = {}
    this_year = int(args.today[:4])
    for yr in range(FIRST_YEAR, this_year + 1):
        coverage[str(yr)] = {"laws": 0, "in_table": 0, "skipped": 0, "unchecked": 0, "records": 0}
    for law in laws:
        yr = str(law.get("enactment_date") or "")[:4]
        if yr not in coverage:
            continue
        c = coverage[yr]
        c["laws"] += 1
        mid = str(law.get("matter_id"))
        if mid in in_table:
            c["in_table"] += 1
        elif mid in in_skip:
            c["skipped"] += 1
        else:
            c["unchecked"] += 1
    for r in records:
        y = year_of(r)
        if y and str(y) in coverage:
            coverage[str(y)]["records"] += 1
    unchecked_total = sum(c["unchecked"] for c in coverage.values())
    if unchecked_total:
        soft["enacted_laws_never_checked"].extend(
            f"{yr}: {c['unchecked']} of {c['laws']}" for yr, c in coverage.items() if c["unchecked"])
    for yr, c in coverage.items():
        if int(yr) < this_year and c["records"] == 0:
            soft["year_with_zero_records"].append(yr)
    if not laws:
        soft["laws_json_unavailable"].append(str(LAWS))

    # --- LINKS: source-grounded re-check of the above-the-text fields --------
    link_stats = None
    if args.links:
        import requests
        pool = [r for r in records if r.get("legistar_url")]
        if args.links != "all":
            random.seed(args.seed)
            pool = random.sample(pool, min(int(args.links), len(pool)))
        s = requests.Session()
        s.headers["User-Agent"] = "Mozilla/5.0"
        link_stats = {"checked": 0, "dead": 0, "file_mismatch": 0, "title_mismatch": 0, "fetch_error": 0}
        for r in pool:
            link_stats["checked"] += 1
            try:
                html = s.get(r["legistar_url"], timeout=60).text
            except Exception as e:  # noqa: BLE001
                link_stats["fetch_error"] += 1
                soft["legistar_fetch_error"].append(f"{label(r)}: {e}")
                continue
            if "Invalid parameters" in html:
                link_stats["dead"] += 1
                hard["legistar_link_dead"].append(label(r))
                continue

            def lbl(name: str) -> str:
                m = re.search(rf'id="ctl00_ContentPlaceHolder1_{name}"[^>]*>(.*?)</span>', html, re.S)
                return re.sub(r"<[^>]+>", "", m.group(1)).strip() if m else ""

            page_file, page_title = lbl("lblFile2"), lbl("lblTitle2")
            if r.get("legistar_file") and page_file and page_file != r["legistar_file"]:
                link_stats["file_mismatch"] += 1
                hard["legistar_file_differs_from_page"].append(f"{label(r)}: page says {page_file}")
            sim = difflib.SequenceMatcher(None, (r.get("title") or "").lower()[:160], page_title.lower()[:160]).ratio()
            if page_title and sim < 0.5:
                link_stats["title_mismatch"] += 1
                soft["title_differs_from_page"].append(f"{label(r)}: {sim:.2f}")
            time.sleep(0.4)

    # --- report -------------------------------------------------------------
    result = {
        "generated": args.today,
        "records": len(records),
        "skip_list": len(skips),
        "hard_failures": {k: v for k, v in sorted(hard.items())},
        "soft_counts": {k: len(v) for k, v in sorted(soft.items())},
        "soft_detail": {k: v[:50] for k, v in sorted(soft.items())},
        "coverage_by_enactment_year": coverage,
        "links": link_stats,
    }
    n_hard = sum(len(v) for v in hard.values())

    print(f"validating {len(records):,} fiscal records ({len(skips):,} matters on the skip list)\n")
    print(f"HARD FAILURES: {n_hard}")
    for k, v in sorted(hard.items()):
        print(f"  {len(v):5d}  {k}")
        for line in v[:6]:
            print(f"           {line}")
        if len(v) > 6:
            print(f"           ... and {len(v) - 6} more")
    print("\nSOFT COUNTS (tracked, not failures):")
    for k, v in sorted(soft.items()):
        print(f"  {len(v):5d}  {k}")
    print("\nCOVERAGE vs enacted local laws (laws.json), by enactment year:")
    print("  year   laws  in_table  skipped  unchecked | records dated")
    for yr, c in coverage.items():
        print(f"  {yr}  {c['laws']:5d}  {c['in_table']:8d}  {c['skipped']:7d}  {c['unchecked']:9d} | {c['records']:7d}")
    if link_stats:
        print(f"\nLINKS: {link_stats}")

    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=1, ensure_ascii=False))
        print(f"\nwrote {args.json}")
    if args.strict and n_hard:
        sys.exit(1)


if __name__ == "__main__":
    main()
