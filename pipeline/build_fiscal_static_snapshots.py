#!/usr/bin/env python3
"""
Pre-render the Fiscal Impacts Tracker's JS-built content as static HTML, so
crawlers that do not run JavaScript (most AI crawlers) read real numbers:

  overview/  stat pills, the four chart titles and the net-sign deck, the four bar/column charts
  hub        the "Showing N of N bills" line and the 10 most recent bills

Each block mirrors the page's own JS (same markup, labels and title templates,
ported from overview/index.html render() and index.html renderRow()) and sits
inside the element the JS fills, so the JS replaces it on load. Top-10 rows at
most; the trackers offer no downloads. Run after the data refresh:

    python3 pipeline/build_fiscal_static_snapshots.py      # from data_website/

refresh_fiscal_data.yml runs it after validate_fiscal_impacts.py.
"""

import json
import sys
from html import escape
from urllib.parse import quote
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "seo"))
from static_snapshot import inject  # noqa: E402

TRACKER = ROOT / "tools/legislation/fiscal"


def esc(s):
    return escape(str(s), quote=True)


def fmt(v):
    """overview fmt(): $1.2B / $3.4M / $56K."""
    if v is None:
        return "—"
    a, sign = abs(v), "−" if v < 0 else ""
    if a >= 1e9:
        return f"{sign}${a / 1e9:.1f}B"
    if a >= 1e6:
        return f"{sign}${a / 1e6:.1f}M"
    if a >= 1e3:
        return f"{sign}${a / 1e3:.0f}K"
    return f"{sign}${a:.0f}"


def short_money(v):
    a = abs(v)
    if a >= 1e9:
        return f"${a / 1e9:.0f}B" if a >= 1e10 else f"${a / 1e9:.1f}B"
    if a >= 1e6:
        return f"${round(a / 1e6)}M"
    if a >= 1e3:
        return f"${round(a / 1e3)}K"
    return f"${round(a)}"


def fmt_curr(v):
    """hub fmtCurr()."""
    if v is None:
        return None
    a = abs(v)
    if a == 0:
        return "$0"
    if a >= 1e9:
        return f"${v / 1e9:.2f}B"
    if a >= 1e6:
        return f"${v / 1e6:.1f}M"
    if a >= 1e3:
        return f"${v / 1e3:.0f}K"
    return f"${a:.0f}"


def annual_operating(r):
    """Matches the overview's cost pill (Tal, Oct 14 2026): expense only, zero for
    bills stored as a whole-program total."""
    return 0 if r.get("totals_basis") == "program_life_sum" else (r.get("total_expenditure") or 0)


def hbars(pairs, money, link=None, tail=""):
    if not pairs:
        return '<p class="loading-note">No data.</p>'
    mx = max(abs(p[1]) for p in pairs) or 0
    out = []
    for p in pairs:
        w = abs(p[1]) / mx * 100 if mx else 0
        label = p[2] if len(p) > 2 and p[2] else p[0]
        val = fmt(p[1]) if money else f"{p[1]:,}"
        name = (f'<a href="../?{link}={quote(str(p[0]), safe="")}{tail}">{esc(p[0])}</a>' if link else esc(p[0]))
        out.append(f'<div class="c-bar-row"><span class="c-bar-label" title="{esc(label)}">{name}</span>'
                   f'<div class="c-bar-track"><div class="c-bar-fill" data-w="{w:g}" style="width:{w:.1f}%"></div></div>'
                   f'<span class="c-bar-value">{val}</span></div>')
    return "".join(out)


def columns(pairs, raw):
    if not pairs:
        return '<p class="loading-note">No data.</p>'
    mx = max(p[1] for p in raw) or 0
    top = max(range(len(raw)), key=lambda i: raw[i][1])
    out = ['<div class="col-chart">']
    for i, p in enumerate(pairs):
        h = raw[i][1] / mx * 100 if mx else 0
        cls = "col-num" + (" col-num-alt" if i % 2 == 1 else "") + (" col-num-top" if i == top else "")
        out.append(f'<div class="col-item"><span class="{cls}">{short_money(raw[i][1])}</span>'
                   f'<div class="col-bar" data-h="{h:g}" style="height:{max(2, h):.1f}%"></div>'
                   f'<span class="col-label">{esc(p[0])}</span></div>')
    out.append("</div>")
    return "".join(out)


def overview(all_records):
    page = TRACKER / "overview" / "index.html"
    # Default view: enacted laws and adopted resolutions only (the page's "Enacted only" button).
    records = [r for r in all_records if r.get("status_bucket") == "enacted"]
    total = len(records)
    # annual pills hold annual operating figures only; whole-program totals and capital get their own line
    # (Tal, Oct 13 and 14 2026). A whole-program bill's expense goes in the first sentence, its capital in the second.
    annual = [r for r in records if r.get("totals_basis") != "program_life_sum"]
    multi = [r for r in records if r.get("totals_basis") == "program_life_sum"]
    capital = [r for r in records if r.get("total_capital")]
    total_cost = sum(r.get("total_expenditure") or 0 for r in annual)
    total_rev = sum(r.get("total_revenue") or 0 for r in annual)
    rev_bills = sum(1 for r in records if (r.get("net_fiscal_impact") or 0) > 0)
    blocks = {"sp-bills": f"{total:,}", "sp-cost": fmt(total_cost), "sp-revenue": fmt(total_rev),
              "sp-rev-bills": f"{rev_bills:,}", "hero-multi": f"{len(multi):,}"}

    def bill_link(r, amount):
        return f'<a href="../?bill={r["matter_id"]}">{esc(r.get("legistar_file") or r.get("file_number") or "a bill")}</a> ({fmt(amount)})'

    parts = []
    if multi:
        m_cost = sum(r.get("total_expenditure") or 0 for r in multi)
        m_rev = sum(r.get("total_revenue") or 0 for r in multi)
        top = sorted(multi, key=lambda r: r.get("total_expenditure") or 0, reverse=True)[:3]
        parts.append(f"Not counted in the annual figures: {len(multi):,} bills whose statement prices the whole life of a program or plan, totalling "
                     f"{fmt(m_cost)} in cost" + (f" and {fmt(m_rev)} in revenue" if m_rev else "")
                     + " over their full runs. The largest: " + ", ".join(bill_link(r, r.get("total_expenditure") or 0) for r in top) + ".")
    if capital:
        c_total = sum(r.get("total_capital") or 0 for r in capital)
        top_c = sorted(capital, key=lambda r: r.get("total_capital") or 0, reverse=True)[:3]
        parts.append("Capital spending is " + ("also " if multi else "") + "kept separate " + ("" if multi else "from the annual figures ")
                     + f"because it is a one-time outlay: {len(capital):,} bills carry {fmt(c_total)} in capital, the largest "
                     + ", ".join(bill_link(r, r.get("total_capital") or 0) for r in top_c) + ".")
    blocks["sp-multi"] = " ".join(parts)

    sc = {"enacted": 0, "awaiting_mayor": 0, "in_progress": 0, "lapsed": 0, "unknown": 0}
    for r in all_records:
        sc[r.get("status_bucket") if r.get("status_bucket") in sc else "unknown"] += 1
    link = lambda k: f'<a href="../?status={k}">{sc[k]:,}</a>'  # noqa: E731
    blocks["sp-status"] = (f"The figures above cover the {sc['enacted']:,} enacted laws and adopted resolutions. "
                           f"Across all {len(all_records):,} bills with a statement, {link('enacted')} are enacted or adopted, "
                           f"{link('awaiting_mayor')} passed the Council and await the mayor's signature, "
                           f"{link('in_progress')} are still moving through the Council, "
                           f"{'and ' if not sc['unknown'] else ''}{link('lapsed')} lapsed or failed"
                           + (f", and {sc['unknown']:,} resolutions on State bills have no matched Legistar page" if sc["unknown"] else "") + ".")

    by_agency, votes = {}, {}
    for r in records:
        abbrevs = r.get("agencies_abbrev") or []
        fulls = r.get("agencies_full") or []
        for i, a in enumerate(abbrevs):
            if not a:
                continue
            by_agency[a] = by_agency.get(a, 0) + annual_operating(r)
            f = fulls[i] if len(fulls) == len(abbrevs) else None
            if f and f != a:
                votes.setdefault(a, {})
                votes[a][f] = votes[a].get(f, 0) + 1
    full = {a: max(v, key=v.get) for a, v in votes.items()}
    agency = sorted(([k, v, full.get(k, k)] for k, v in by_agency.items()), key=lambda p: -p[1])
    # The live chart shows 12 agencies plus "All other agencies"; the static copy stops at 10.
    blocks["chart-agency"] = hbars(agency[:10], True, "agency", "&status=enacted")
    if agency:
        blocks["title-agency"] = esc(f"{agency[0][2]} is attached to {fmt(agency[0][1])} in annual operating costs, "
                                     f"more than any other agency")

    by_sponsor = {}
    for r in records:
        if r.get("prime_sponsor"):
            by_sponsor[r["prime_sponsor"]] = by_sponsor.get(r["prime_sponsor"], 0) + annual_operating(r)
    sponsor = sorted(([k, v] for k, v in by_sponsor.items()), key=lambda p: -p[1])[:10]
    blocks["chart-sponsor"] = hbars(sponsor, True, "sponsor", "&status=enacted")
    if sponsor:
        blocks["title-sponsor"] = esc(f"{sponsor[0][0]} sponsored bills with the largest combined annual operating cost: "
                                      f"{fmt(sponsor[0][1])}")

    by_year = {}
    for r in records:
        if r.get("intro_year"):
            by_year[r["intro_year"]] = by_year.get(r["intro_year"], 0) + annual_operating(r)
    years = sorted(([k, v] for k, v in by_year.items()), key=lambda p: int(p[0]))
    blocks["chart-year"] = columns([["'" + str(p[0])[2:], p[1]] for p in years], years)
    if years:
        ty = max(years, key=lambda p: p[1])
        blocks["title-year"] = esc(f"Bills from {ty[0]} carry the largest combined annual operating cost: {fmt(ty[1])}")

    with_net = [r for r in records if r.get("net_fiscal_impact") is not None]
    cost_b = sum(1 for r in with_net if r["net_fiscal_impact"] < 0)
    rev_b = sum(1 for r in with_net if r["net_fiscal_impact"] > 0)
    zero_b = sum(1 for r in with_net if r["net_fiscal_impact"] == 0)
    pairs = [["Cost the city", cost_b], ["Raise revenue", rev_b]] + ([["Net zero", zero_b]] if zero_b else [])
    blocks["chart-cost-rev"] = hbars(pairs, False)
    pkg = len(records) - len(with_net)
    blocks["deck-cost-rev"] = esc(f"Bills by the sign of their net fiscal impact. {pkg:,} bills share a package "
                                  f"statement counted once on another bill and carry no figure of their own.")
    blocks["title-cost-rev"] = esc(f"{cost_b:,} of {len(records):,} bills cost the city money while {rev_b:,} raise revenue")

    changed = [bid for bid, html in blocks.items() if inject(page, bid, html)]
    return page, changed


def type_badge(t):
    if not t:
        return '<span class="type-badge other">?</span>'
    if t == "Pre-Considered Introduction":
        return '<span class="type-badge intro">Pre-Consid.</span>'
    if t == "Introduction":
        return '<span class="type-badge intro">Int.</span>'
    if t == "State Legislation Resolution":
        return '<span class="type-badge res">State res.</span>'
    return f'<span class="type-badge other">{esc(t[:6])}</span>'


def net_label(r):
    if not r.get("cost_estimable"):
        return "net-unk", "unestimable"
    n = r.get("net_fiscal_impact")
    if r.get("package_note") and n is None:
        return "net-unk", "see package"
    if n is None:
        return "net-unk", "—"
    if n == 0:
        return "net-zero", "$0"
    if n < 0:
        return "net-cost", "−" + fmt_curr(abs(n))
    return "net-rev", "+" + fmt_curr(n)


def status_pill(r):
    g = r.get("status_bucket")
    if g not in ("enacted", "awaiting_mayor", "in_progress", "lapsed"):
        return ""
    if g == "in_progress":
        txt = "In progress"
    elif g == "lapsed":
        txt = "Lapsed"
    elif g == "awaiting_mayor":
        txt = "Passed, awaiting mayor"
    else:
        txt = "Enacted" if "Introduction" in (r.get("legislation_type") or "") else (r.get("status") or "Enacted")
    return f'<div><span class="status-pill status-{g}" title="{esc(r.get("status") or "")}">{esc(txt)}</span></div>'


def row(r):
    cls, txt = net_label(r)
    amt = lambda k: fmt_curr(r[k]) if r.get(k) is not None else "—"  # noqa: E731
    ag = r.get("agencies_abbrev") or []
    tags = "".join(f'<span class="agency-tag">{esc(a)}</span>' for a in ag[:4])
    if len(ag) > 4:
        tags += f'<span class="agency-tag">+{len(ag) - 4}</span>'
    label = esc(r.get("legistar_file") or r.get("file_number") or "No number")
    bill = (f'<a href="{esc(r["legistar_url"])}" target="_blank" rel="noopener">{label}</a>' if r.get("legistar_url")
            else f'<span title="No Legistar page could be matched to this historical record">{label}</span>')
    return (f'<tr class="data-row" data-id="{esc(r.get("matter_id", ""))}"><td class="file-cell">{bill}{status_pill(r)}</td>'
            f'<td class="type-cell">{type_badge(r.get("legislation_type"))}</td>'
            f'<td class="title-cell"><div class="title-text">{esc(r.get("title") or "")}</div></td>'
            f'<td>{esc(r.get("committee") or "—")}</td><td>{esc(r.get("prime_sponsor") or "—")}</td>'
            f'<td><div class="agency-tags">{tags or "—"}</div></td>'
            f'<td style="white-space:nowrap;color:var(--text-faint);font-size:0.75rem">{esc(r.get("date_prepared") or "")}</td>'
            f'<td class="amount-cell {cls}">{txt}</td><td class="amount-cell">{amt("total_expenditure")}</td>'
            f'<td class="amount-cell">{amt("total_capital")}</td><td class="amount-cell">{amt("total_revenue")}</td>'
            f'<td style="text-align:center"><span class="expand-icon">›</span></td></tr>')


def hub(records):
    page = TRACKER / "index.html"
    # the Bill Table shows one display name per prime sponsor (data/prime_sponsors.json), as the page script does
    names_path = TRACKER / "data" / "prime_sponsors.json"
    names = json.loads(names_path.read_text(encoding="utf-8")).get("names", {}) if names_path.exists() else {}
    records = [dict(r, prime_sponsor=names.get(str(r.get("matter_id")), (r.get("prime_sponsor") or "").strip()) or None)
               for r in records]
    # Default view: date_prepared descending, undated bills last (index.html sort).
    recent = sorted(records, key=lambda r: r.get("date_prepared") or "", reverse=True)[:10]
    blocks = {
        "results-count": f"Showing <strong>{len(records)}</strong> of <strong>{len(records)}</strong> bills",
        "bill-rows": "\n".join(row(r) for r in recent),
    }
    changed = [bid for bid, html in blocks.items() if inject(page, bid, html)]
    return page, changed


def methodology(records):
    """Methodology numbers. "N of M" = laws that carry a non-zero fiscal impact statement / enacted laws in scope:
    M = len(implementation/data/laws.json) (every enacted local law since 2014), N = distinct fiscal records whose
    matter_id is one of those laws and whose expenditure, revenue, capital or net is not zero.
    State bills = fiscal records with no legistar_url (Albany bills and pre-considered introductions)."""
    page = TRACKER / "methodology" / "index.html"
    laws = json.loads((ROOT / "tools/legislation/implementation/data/laws.json").read_text(encoding="utf-8"))
    laws = laws["laws"] if isinstance(laws, dict) else laws
    ids = {str(l["matter_id"]) for l in laws}
    with_stmt = {str(r["matter_id"]) for r in records if str(r["matter_id"]) in ids and any(
        r.get(k) for k in ("total_expenditure", "total_revenue", "total_capital", "net_fiscal_impact"))}
    blocks = {"fm-laws-with": f"{len(with_stmt):,}", "fm-laws-scope": f"{len(ids):,}",
              "fm-state-bills": f"{sum(1 for r in records if not r.get('legistar_url')):,}"}
    # same scope as the overview pills: enacted laws and adopted resolutions, revenue bills = net above zero
    enacted = [r for r in records if r.get("status_bucket") == "enacted"]
    blocks["fm-enacted"] = f"{len(enacted):,}"
    blocks["fm-rev-bills"] = f"{sum(1 for r in enacted if (r.get('net_fiscal_impact') or 0) > 0):,}"
    changed = [bid for bid, html in blocks.items() if inject(page, bid, html)]
    return page, changed


def main():
    data = json.loads((TRACKER / "agency-fiscal-impact" / "data.json").read_text(encoding="utf-8"))
    hub_records = json.loads((TRACKER / "data" / "fiscal_impacts.json").read_text(encoding="utf-8"))["records"]
    for page, changed in (overview(data["records"]), hub(hub_records), methodology(hub_records)):
        rel = page.relative_to(ROOT)
        print(f"{'updated' if changed else 'unchanged'} {rel}" + (f": {', '.join(changed)}" if changed else ""))


if __name__ == "__main__":
    main()
