#!/usr/bin/env python3
"""Whole-corpus class sweep (Tal, Sep 28 2026): find every record in the error
classes audits keep finding, and write them in the reconcile diff shape so the
existing blind-judging path (verify_obligations.py --emit-packets / --ingest,
reconcile_protected.py apply) can judge each one on the Max plan.

Sampling fixes the 40 laws a round draws; this sweeps the whole dataset. The
judge sees each record as a yes/no question (A = right as stored, B = not a
real duty/power, neither = real with corrected fields) and is never told which
class flagged it.

    python3 sweep_candidates.py --out /path/sweep_diff.json [--classes ...]
Then:
    RECONCILE_DIFF=/path/sweep_diff.json RECONCILE_DECISIONS=/path/sweep_decisions.json \\
      python3 tools/legislation/implementation/pipeline/verify_obligations.py (from the repo root) --emit-packets DIR
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITE_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "CNAME").is_file())  # repo root by marker, safe across folder moves
LIT = SITE_ROOT / "tools/legislation/implementation"

MAY = re.compile(r"\bmay\b|\bneed not\b", re.I)
MANDATORY = re.compile(r"\bshall\b|\bmust\b|\bis required\b|\bare required\b", re.I)
STREET = re.compile(r"hereby (co-)?named|following street name|co-nam", re.I)
DEADLINE_WORDS = re.compile(r"\b(no later than|not later than|within \d+|by (january|february|march|april|may|june|"
                            r"july|august|september|october|november|december))", re.I)
MAYOR_DESIGNATED = re.compile(r"designated by the mayor|mayor shall designate", re.I)
MONTHS = r"(january|february|march|april|may|june|july|august|september|october|november|december)"
RECURRING_DATE = re.compile(r"\b" + MONTHS + r"\s+\d{1,2}(st|nd|rd|th)?,?\s+(of\s+)?(each|every)\b|\b(annually|each year|every year)\b[^.]{0,60}\b" + MONTHS, re.I)
DATE_WORDS = re.compile(r"\b" + MONTHS + r"\b|\bno later than\b|\bnot later than\b|\bwithin\b|\bdays?\b|\bmonths?\b|\byears?\b|\beffective\b|\bby\b", re.I)
DURATION = re.compile(r"\bfor (a period of )?\d+ (days|months|years)\b|\bfor (one|two|three|five|ten) (years|months)\b", re.I)
TRIGGERED = re.compile(r"\bupon (the )?(request|receipt|application|complaint|notice|referral|written request)\b|"
                       r"\bwithin \d+ (business )?(days|hours) (of|after|following) (the )?(receipt|request|submission|filing|notice)\b|"
                       r"\bwhenever\b|\bin the event\b|\beach time\b|\bon request\b", re.I)
EVERY_AGENCY = re.compile(r"\b(each|every|all|any|no)\s+(city\s+)?(agency|agencies)\b|\bcity agencies\b", re.I)
ESTABLISH = re.compile(r"\bhereby (established|created)\b|\bthere shall be (established|created)\b", re.I)

CLASSES = {
    "agency_unresolved": lambda o, kind: not o.get("agency_matched"),
    "discretion_as_duty": lambda o, kind: kind == "duty" and MAY.search(o.get("quote", ""))
                                          and not MANDATORY.search(o.get("quote", "")),
    "street_naming": lambda o, kind: kind == "duty" and STREET.search(o.get("quote", "")),
    "dated_kind_without_date": lambda o, kind: o.get("deadline_kind") in ("fixed_date", "on_effective_date")
                                               and not o.get("deadline_date"),
    "deadline_text_kind_none": lambda o, kind: kind == "duty" and o.get("deadline_kind") in (None, "none")
                                               and DEADLINE_WORDS.search(o.get("quote", "")),
    "quote_unverified": lambda o, kind: not o.get("quote_verified"),
    "mayor_designated": lambda o, kind: MAYOR_DESIGNATED.search(o.get("quote", ""))
                                        and o.get("agency") != "Mayor's Office",
    # audit 9 (Sep 28 2026)
    "effective_kind_other_date": lambda o, kind: o.get("deadline_kind") == "on_effective_date"
                                                 and o.get("deadline_date") and o.get("effective_date")
                                                 and o["deadline_date"] != o["effective_date"],
    # audit 10 (Sep 28 2026)
    "recurring_date_kind_none": lambda o, kind: kind == "duty" and o.get("deadline_kind") in (None, "none")
                                                and RECURRING_DATE.search(o.get("quote", "")),
    # Tal (Sep 29 2026, option a): a duty that begins when the law takes effect
    # keeps the effective date, ongoing or not; the defect is that date on a
    # request- or event-triggered duty, or a fixed date the quote never states
    "dated_kind_no_stated_deadline": lambda o, kind: (
        (o.get("deadline_kind") == "on_effective_date" and TRIGGERED.search(o.get("quote", "")))
        or (o.get("deadline_kind") == "fixed_date" and not DATE_WORDS.search(o.get("quote", "")))),
    "duration_as_deadline": lambda o, kind: o.get("deadline_date") and DURATION.search(o.get("quote", "")),
    "reprint_with_deadline": lambda o, kind: o.get("restated") and o.get("deadline_date"),
    "citywide_subset": lambda o, kind: o.get("agency") == "Citywide (all agencies)"
                                       and not EVERY_AGENCY.search(o.get("quote", "")),
    "establishment_clause": lambda o, kind: kind == "duty" and ESTABLISH.search(o.get("quote", ""))
                                            and not re.search(r"\bshall\b(?!\s+be\s+(established|created))",
                                                              o.get("quote", ""), re.I),
}
# --- Dec 3 2026 audit classes (whole-corpus packet mode, see emit_sweep below) ---
# Per-record classes C1 and C2 live in CLASSES so `--classes unresolved_actor
# restated_flag_mismatch` also works in the diff shape; the law-level classes
# C3-C6 are functions further down. SWEEP_ONLY keeps C1 and C2 out of the default
# diff run, which still judges records one by one through verify_obligations.py.
SWEEP_ONLY = {"unresolved_actor", "restated_flag_mismatch", "small_new_share"}
CLASSES["unresolved_actor"] = lambda o, kind: o.get("agency") == "Unspecified"
CLASSES["restated_flag_mismatch"] = lambda o, kind: bool(restated_mismatch(o))
# Ruling X-12 (Dec 22 2026): a reprinted sentence whose only new matter is a
# swapped term or restyling is existing code. Candidates are unflagged records
# whose quote is 30% new matter or less; a reader decides, since a new number
# or date is a real change. The 186 judged on Dec 22 are skipped.
_TERM_SWAP_JUDGED = None


def small_new_share(o) -> bool:
    global _TERM_SWAP_JUDGED
    if _TERM_SWAP_JUDGED is None:
        f = HERE / "term_swap_judged.json"
        _TERM_SWAP_JUDGED = {(str(j["matter_id"]), j["quote"])
                             for j in (json.loads(f.read_text())["judged"] if f.exists() else [])}
    if o.get("restated") or (str(o["matter_id"]), (o.get("quote") or "")[:120]) in _TERM_SWAP_JUDGED:
        return False
    f = marker_frac(o)
    return f is not None and 0 < f <= 0.30


CLASSES["small_new_share"] = lambda o, kind: small_new_share(o)
# Dec 25 2026 lead classes (implementation/pipeline/lead_classes.py): duties only.
# Class A is pair-based, so both records of each pair are flagged.
_LEADS = None


def _leads():
    """(module, ids in a repeated pair, report keys), from the committed duties table."""
    global _LEADS
    if _LEADS is None:
        import sys
        sys.path.insert(0, str(LIT / "pipeline"))
        import lead_classes as m
        duties = json.loads((LIT / "data/obligations.json").read_text())["obligations"]
        pairs = m.repeated_sentence_pairs(duties)
        _LEADS = (m, {o["obligation_id"] for _, a, b in pairs for o in (a, b)}, m.report_keys(duties))
    return _LEADS


LEAD_NAMES = ("repeated_sentence_same_agency", "report_named_typed_otherwise",
              "presentation_typed_report", "report_contents_typed_report")
SWEEP_ONLY |= set(LEAD_NAMES)
CLASSES["repeated_sentence_same_agency"] = lambda o, kind: kind == "duty" and o["obligation_id"] in _leads()[1]
CLASSES["report_named_typed_otherwise"] = lambda o, kind: (
    kind == "duty" and _leads()[0].report_named_typed_otherwise(o, _leads()[2]))
CLASSES["presentation_typed_report"] = lambda o, kind: kind == "duty" and _leads()[0].presentation_typed_report(o)
CLASSES["report_contents_typed_report"] = lambda o, kind: kind == "duty" and _leads()[0].report_contents_typed_report(o)
SHOWN = ("quote", "kind", "agency", "agency_unit", "actor_raw", "deadline_kind", "deadline_date",
         "recurrence", "citation", "action_summary")


# ---------------------------------------------------------------------------
# Dec 3 2026 audit: six whole-corpus classes and the blind judge packets
#   C1 unresolved_actor            every duty/power with agency "Unspecified"
#   C2 restated_flag_mismatch      reprint flags that disagree with the {{ }} markers
#   C3 street_naming_no_record     street naming laws and what each holds (report only)
#   C4 contract_clause_duty        "each ... contract shall provide/require" with no record
#   C5 under_extracted_long_section  laws with far more government-actor sentences than records
#   C6 civil_justice_coordinator   one office filed under two parents
# Run:  python3 sweep_candidates.py --emit-sweep /abs/sweep_dir   (counts print, packets written)
# ---------------------------------------------------------------------------
import hashlib
import random

PIPE = LIT / "pipeline"
TEXT_DIR = PIPE / "cache/text"
_RESTATED = None
_TEXTS: dict = {}
MAX_PACKET_TEXT = 200_000   # laws longer than this are windowed around the items (flagged in the packet)


def _rs():
    """Lazy import of the marker helpers (sweep_restated_duties imports requests)."""
    global _RESTATED
    if _RESTATED is None:
        import sys
        sys.path.insert(0, str(PIPE))
        import sweep_restated_duties as m
        _RESTATED = m
    return _RESTATED


def load_rows():
    rows = [(o, "duty") for o in json.loads((LIT / "data/obligations.json").read_text())["obligations"]]
    rows += [(o, "power") for o in json.loads((LIT / "data/powers.json").read_text())["powers"]]
    return rows


def load_laws():
    return {l["matter_id"]: l for l in json.loads((LIT / "data/laws.json").read_text())["laws"]}


def raw_text(mid):
    p = TEXT_DIR / f"{mid}.txt"
    return p.read_text(errors="ignore") if p.exists() else None


def law_marks(mid):
    """(raw, plain, flags, hay, idx, spans, has_markers) for a law, cached."""
    if mid not in _TEXTS:
        raw = raw_text(mid)
        if raw is None:
            _TEXTS[mid] = None
        else:
            m = _rs()
            plain, flags = m.split_markers(raw)
            hay, idx = m.condense(plain)
            _TEXTS[mid] = (raw, plain, flags, hay, idx, m.restated_spans(plain), "{{" in raw)
    return _TEXTS[mid]


def marker_frac(o):
    t = law_marks(o["matter_id"])
    if not t or not t[6]:
        return None
    return _rs().locate(t[3], t[4], t[2], o.get("quote") or "", t[5])


def restated_mismatch(o):
    """Why the reprint flag disagrees with the markers, or '' (C2).
    flags_disagree: `quotes_restated_text` true while `restated` is not (83 on Dec 3);
    flagged_but_new: restated, yet at least half the quote is underlined new matter;
    unflagged_reprint: no flag at all, yet the quote sits wholly outside {{ }} inside a restated block.
    Terms swapped inside a reprinted sentence (0 < new share <= 0.30) are existing code by rule and not flagged."""
    r, q = bool(o.get("restated")), bool(o.get("quotes_restated_text"))
    f = marker_frac(o)
    if f is None:
        return "flags_disagree" if (q and not r) else ""
    if q and not r:
        return "flags_disagree"
    if r and f >= 0.5:
        return "flagged_but_new"
    if not r and not q and f == 0:
        return "unflagged_reprint"
    return ""


# ---- sentences of new matter ---------------------------------------------
_SENT_SPLIT = re.compile(r"(?<=[a-z0-9\)\]”\"’\.]\.)\s+(?=[A-Z“\"(§0-9])|\n\s*\n")
_SEC_HEAD = re.compile(r"(?:^|\n)\s*(§+\s*[\d][\w\.\-]*|Section\s+\d+\.|§\s*\d+\.)", re.I)


def new_sentences(mid):
    """Operative (non-deleted) sentences of a law with the share of each that is new matter.
    In a law with markers new = underlined text or text outside a restated block (free-standing
    sections are new law Legistar never underlines). A law with no markers at all counts as all new."""
    t = law_marks(mid)
    if not t:
        return []
    raw, plain, flags, hay, idx, spans, has = t
    ops, newf, offs, depth = [], [], [], 0
    for i, ch in enumerate(plain):
        if ch == "[":
            depth += 1
            continue
        if ch == "]":
            depth = max(0, depth - 1)
            continue
        if depth:
            continue
        is_new = True if not has else (flags[i] or not any(a <= i < b for a, b in spans))
        ops.append(ch)
        newf.append(is_new)
        offs.append(i)
    op = "".join(ops)
    out, pos = [], 0
    for m in list(_SENT_SPLIT.finditer(op)) + [None]:
        end = m.start() if m else len(op)
        seg = op[pos:end]
        if seg.strip():
            ns = [newf[k] for k in range(pos, end) if not op[k].isspace()]
            if ns:
                out.append({"text": " ".join(seg.split()), "start": offs[pos], "new_share": sum(ns) / len(ns)})
        pos = m.end() if m else end
    return out


def section_of(mid, offset):
    t = law_marks(mid)
    if not t:
        return ""
    head = None
    for m in _SEC_HEAD.finditer(t[1][:offset + 1]):
        head = m.group(1)
    if head is None:
        return ""
    tail = t[1][t[1].find(head):][:140].replace("{{", "").replace("}}", "")
    return " ".join(tail.split())[:110]


def _cond(s):
    return "".join(c.lower() for c in s if c.isalnum())


def overlaps(sent_c, quote_c):
    if not sent_c or not quote_c:
        return False
    if sent_c in quote_c or quote_c in sent_c:
        return True
    if len(quote_c) >= 40 and (quote_c[:40] in sent_c or quote_c[-40:] in sent_c):
        return True
    return len(sent_c) >= 40 and (sent_c[:40] in quote_c or sent_c[-40:] in quote_c)


# ---- C4 and C5 candidate sentences ------------------------------------------
CONTRACT_A = re.compile(r"\b(each|every|any|all)\b[^.]{0,200}?\b(contracts?|agreements?|leases?|solicitations?|bids?)\b[^.]{0,200}?"
                        r"\bshall\s+(provide|require|include|contain)\b", re.I)
CONTRACT_B = re.compile(r"\bthe\s+(agency|department|commissioner)\b[^.]{0,60}?\bshall\s+(include|require)\b[^.]{0,40}?"
                        r"\bin\s+(each|every|any)\s+(contract|agreement|lease|solicitation)", re.I)
GOV_NOUN = (r"department|commissioner|office|director|mayor|council|board|agency|agencies|administrator|comptroller|"
            r"task force|committee|bureau|division|inspector general|borough president|public advocate|speaker|"
            r"chancellor|city clerk|chair(?:person)?|coordinator|commission|authority|corporation|sheriff|marshal")
GOV_SUBJECT = re.compile(r"^(?:[^.;:]{0,60}?\b(?:the|each|every|such|any)\s+)?(?:[\w’'\-]+\s+){0,5}?(?:" + GOV_NOUN +
                         r")\b[^.;]{0,140}?\b(shall|must|may)\b(?!\s+(?:be\s+(?:construed|deemed|interpreted|considered|"
                         r"subject|effective|applicable|liable|in addition)|take\s+effect|not\s+be\s+construed))", re.I)
GOV_NAMED = re.compile(r"\b(?:the\s+)?(?:department|office|commissioner|bureau|board|commission|mayor)\s+of\s+(?:the\s+)?[\w’'&, \-]{2,60}?"
                       r"\s+(shall|must|may)\b", re.I)


def gov_candidate(sentence: str) -> bool:
    s = sentence[:420]
    return bool(GOV_SUBJECT.search(s) or GOV_NAMED.search(s))


def quote_conds(mid, rows_by_law):
    return [_cond(o.get("quote") or "") for o, _k in rows_by_law.get(mid, [])]


def contract_candidates(laws, rows_by_law):
    """C4: new-matter sentences matching a contract-clause form with no overlapping record."""
    out = []
    for mid in laws:
        qs = quote_conds(mid, rows_by_law)
        for s in new_sentences(mid):
            if s["new_share"] < 0.5 or len(s["text"]) < 40:
                continue
            if not (CONTRACT_A.search(s["text"][:900]) or CONTRACT_B.search(s["text"][:900])):
                continue
            c = _cond(s["text"])
            if any(overlaps(c, q) for q in qs):
                continue
            out.append({"matter_id": mid, "sentence": s["text"], "start": s["start"],
                        "section": section_of(mid, s["start"]), "new_share": round(s["new_share"], 2)})
    return out


def under_extracted(laws, rows_by_law):
    """C5: laws whose count of government-actor new-matter sentences exceeds the record count by >= 5 and >= 50%."""
    res = []
    for mid in laws:
        recs = rows_by_law.get(mid, [])
        qs = [_cond(o.get("quote") or "") for o, _k in recs]
        cands = [s for s in new_sentences(mid) if s["new_share"] >= 0.5 and len(s["text"]) >= 40 and gov_candidate(s["text"])]
        n_rec = len(recs)
        if len(cands) >= n_rec + 5 and len(cands) >= 1.5 * n_rec:
            unmatched = [s for s in cands if not any(overlaps(_cond(s["text"]), q) for q in qs)]
            res.append({"matter_id": mid, "n_candidates": len(cands), "n_records": n_rec, "gap": len(cands) - n_rec,
                        "unmatched": [{"text": s["text"], "start": s["start"], "section": section_of(mid, s["start"])} for s in unmatched]})
    return sorted(res, key=lambda r: -r["gap"])


# ---- C3 street naming ----------------------------------------------------------
STREET_TITLE = re.compile(r"\b(naming|renaming|co-naming)\b", re.I)
STREET_PLACE = re.compile(r"thoroughfare|public place|street|avenue|\bway\b|\bplace\b|square|plaza|bridge|\broad\b|boulevard", re.I)


def street_naming_laws(laws, rows_by_law):
    out = []
    for mid, l in laws.items():
        t = l.get("title") or ""
        if STREET_TITLE.search(t) and STREET_PLACE.search(t):
            recs = rows_by_law.get(mid, [])
            out.append({"matter_id": mid, "law": l["law_number_display"], "title": t, "n_records": len(recs),
                        "records": [(o["obligation_id"], k, o.get("agency"), o.get("deliverable_type")) for o, k in recs]})
    return out


# ---- C6 civil justice coordinator ----------------------------------------------------
CIVIL_JUSTICE = re.compile(r"civil justice", re.I)


def civil_justice_records(rows):
    out = []
    for o, k in rows:
        blob = " ".join(str(o.get(f) or "") for f in ("actor_raw", "agency_unit", "agency_full"))
        if CIVIL_JUSTICE.search(blob) or re.search(r"26-130\d", o.get("citation") or ""):
            out.append((o, k))
    return out


# ---- C1 definitions index (code-chapter "means" sentences across every cached law) ----------------
DEF_RE = re.compile(r"(?:the\s+(?:term|word)s?\s+)?[\"“]([A-Za-z][^\"”]{1,70})[\"”]\s+(?:shall\s+)?(?:mean|means|includes?|shall\s+mean)\b[^.]{3,500}\.", re.I)
CODE_SEC = re.compile(r"§\s*(\d{1,2})-(\d{1,4})(?:\.\d+)?")
_DEFS = None


def _title_chapter(title, num):
    n = int(num)
    return (str(int(title)), str(n // 100))


def def_index():
    global _DEFS
    if _DEFS is None:
        _DEFS = defaultdict(list)
        for p in sorted(TEXT_DIR.glob("*.txt")):
            if p.stat().st_size > 1_500_000:
                continue
            txt = p.read_text(errors="ignore").replace("{{", "").replace("}}", "")
            secs = [(m.start(), m.group(1), m.group(2)) for m in CODE_SEC.finditer(txt)]
            if not secs:
                continue
            for m in DEF_RE.finditer(txt):
                prior = [s for s in secs if s[0] <= m.start()]
                if not prior:
                    continue
                _pos, ti, nu = prior[-1]
                _DEFS[_title_chapter(ti, nu)].append({"term": m.group(1).strip(), "sentence": " ".join(m.group(0).split()),
                                                      "matter_id": p.stem, "section": f"§ {ti}-{nu}"})
    return _DEFS


def chapter_of_citation(cit):
    m = re.search(r"§\s*(\d{1,2})-(\d{1,4})", cit or "")
    return _title_chapter(m.group(1), m.group(2)) if m else None


def chapter_definitions(o, laws, limit=4):
    ch = chapter_of_citation(o.get("citation"))
    if not ch:
        return []
    actor = (o.get("actor_raw") or "").lower()
    core = re.sub(r"^(the|such|a|an|each|every)\s+", "", actor).strip()
    seen, hits = set(), []
    for d in def_index().get(ch, []):
        t = d["term"].lower()
        rel = (core and (t == core or t in actor or core in t)) or t in ("department", "commissioner", "office", "agency",
                                                                         "director", "coordinator", "board", "responsible agency")
        if rel and d["sentence"] not in seen:
            seen.add(d["sentence"])
            l = laws.get(d["matter_id"], {})
            hits.append({**d, "law": l.get("law_number_display", d["matter_id"])})
    hits.sort(key=lambda d: (0 if d["term"].lower() in core or core in d["term"].lower() else 1, d["matter_id"]))
    return hits[:limit]


# ===========================================================================
# Packet writer
# ===========================================================================
ROOT_DEFAULT = "/Users/troded/.claude/jobs/1d78b345/tmp/sweep"

DEADLINE_RULE = ('Deadline convention (Tal, Sep 29 2026, option a): a duty that begins when the law takes effect keeps the law\'s '
                 'effective date as its deadline (`on_effective_date`), whether it is one-time setup or ongoing (post, maintain, '
                 'make available). Clear the deadline only for duties triggered by a request, receipt, complaint or other event '
                 '(`days_after_other` or none) and for reprinted Code. A stated recurring date ("by January 31 of each year") is '
                 '`fixed_date` at its first occurrence on or after the effective date; a period ("for 60 months after") is not a '
                 'deadline. Powers carry no deadline by design.')
EXISTING_RULE = ('Existing code (reprints, SKILL.md "Reprinted duties", Sep 25 2026): the law text marks new matter {{like this}} and '
                 'deleted matter [like this]. A record whose quote is 0% inside the {{...}} markers, within a block the law restates '
                 '(from "is amended to read as follows" to the start of the next bill section), is a reprint of existing Code: '
                 'existing_code = true. A sentence in a free-standing bill section outside any restated block is new law even when '
                 'it carries no marker, so existing_code = false. A quote that is mostly {{ }} new matter is new: existing_code = false.')
TERM_RULE = ('Term-substitution rule (SKILL.md "Tiebreak packets", extract_obligations.py TERM_SUBSTITUTION_FRAC_MAX = 0.30): a '
             'reprinted sentence whose only new matter is a swapped term is existing code. Concretely, every contiguous {{new}} run in '
             'the quote is the replacement half of a "[old] {{new}}" swap (not an addition of its own), the new matter is at most 30% of '
             'the quote, and no year or day-count was changed by the swap. Such a quote keeps existing_code = true. A quote with an added '
             'clause, a new duty verb, or a changed number is new matter: existing_code = false.')
SCOPE_RULE = ('Actor scope (Tal, Sep 27 2026): a real duty requires a city agency or official to do something; a power authorises one to '
              'act. A private party\'s obligation (an employer, landlord, contractor, vendor, covered entity) is neither: it appears only '
              'through the agency work the law assigns to enforce it. Consultation is not responsibility: only the lead agency holds the duty.')


def criteria_text():
    t = (HERE / "criteria.md").read_text()
    a = t.index("## Duties and powers")
    b = t.index("## Fiscal estimates")
    return t[a:b].strip()


def agency_list():
    c = Counter(o.get("agency") for o, _k in load_rows() if o.get("agency_matched"))
    return ", ".join(sorted(a for a in c if a))


def rules_block(kind_rules=True):
    parts = ["=== RULES (verbatim from the repo; judge only by these) ===", "", criteria_text(), "", DEADLINE_RULE, "",
             EXISTING_RULE, "", TERM_RULE, "", SCOPE_RULE, ""]
    return "\n".join(parts)


def law_header(l):
    return (f"{l.get('law_number_display')} | {l.get('file_number')} | enacted {l.get('enactment_date')} | effective "
            f"{l.get('effective_date')} | matter_id {l.get('matter_id')}\nTitle: {l.get('title')}")


def law_text_block(mid, anchors=()):
    raw = raw_text(mid) or ""
    note = ""
    if len(raw) > MAX_PACKET_TEXT:
        keep = []
        for a in anchors or [0]:
            keep.append((max(0, a - 60_000), min(len(raw), a + 60_000)))
        keep.sort()
        merged = []
        for a, b in keep:
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        raw_out = "\n\n[... text omitted ...]\n\n".join(raw[a:b] for a, b in merged)
        note = (f"NOTE: this law's text is {len(raw):,} characters; the packet carries the {len(raw_out):,} characters "
                f"around the items, cut at the [... text omitted ...] lines. Markers are intact.\n")
        raw = raw_out
    return f"{note}=== LAW TEXT BEGIN (markers kept: {{{{new}}}} and [deleted]) ===\n{raw}\n=== LAW TEXT END ==="


def footer(results_path, schema):
    return ("\n\n=== ANSWER FORMAT ===\nWrite ONLY a JSON object matching this schema (no prose) to this exact absolute path, with a python "
            f"heredoc via Bash:\n  {results_path}\nSchema:\n{schema}\nJudge from this packet alone. Do not open any other file. "
            "Do not guess: when the law text does not decide it, say so in the reason.\n")


def rec_view(o, kind, hide_agency=False):
    keys = ["obligation_id", "kind", "agency", "agency_unit", "actor_raw", "citation", "quote", "deadline_kind", "deadline_date",
            "recurrence", "action_summary"]
    d = {k: (kind if k == "kind" else o.get(k)) for k in keys}
    if hide_agency:
        d.pop("agency")
        d.pop("agency_unit")
    return d


def rec_lines(recs, hide_agency=False):
    return "\n".join(json.dumps(rec_view(o, k, hide_agency), ensure_ascii=False) for o, k in recs)


def build_c1(o_list, laws, mid, rows_by_law):
    l = laws[mid]
    items = []
    for o, k in o_list:
        defs = chapter_definitions(o, laws)
        d = "\n".join(f"  - {x['law']} ({x['section']}): {x['sentence']}" for x in defs) or "  (none found in the cached law texts)"
        items.append(f"--- record {o['obligation_id']} ---\n{json.dumps(rec_view(o, k, hide_agency=True), ensure_ascii=False)}\n"
                     f"Code-chapter definitions that may bear on this actor (from other cached laws, same Admin Code title and chapter as the citation):\n{d}")
    quotes = [o.get("quote") or "" for o, _k in o_list]
    anchors = []
    t = law_marks(mid)
    if t:
        for q in quotes:
            cq = _cond(q)[:40]
            j = t[3].find(cq) if cq else -1
            if j >= 0:
                anchors.append(t[4][j])
    return l, items, anchors


def packets(root, only=None, seed=20261203):
    """Build every class's candidates and write packet texts into root/_all (class -> list of dicts)."""
    laws = load_laws()
    rows = load_rows()
    rows_by_law = defaultdict(list)
    for o, k in rows:
        rows_by_law[o["matter_id"]].append((o, k))
    for v in rows_by_law.values():
        v.sort(key=lambda r: r[0]["obligation_id"])
    return laws, rows, rows_by_law


def counts_report(laws, rows, rows_by_law):
    c1 = [(o, k) for o, k in rows if CLASSES["unresolved_actor"](o, k)]
    c2 = [(o, k, restated_mismatch(o)) for o, k in rows if restated_mismatch(o)]
    c3 = street_naming_laws(laws, rows_by_law)
    c4 = contract_candidates(laws, rows_by_law)
    c5 = under_extracted(laws, rows_by_law)
    c6 = civil_justice_records(rows)
    return c1, c2, c3, c4, c5, c6



# ---------------------------------------------------------------------------
# Packet emission (C1, C2, C4, C5, C6 packets; C3 is counted and reported only)
# ---------------------------------------------------------------------------
BIG_LAW = 1_000_000          # laws longer than this (two Code recodifications) are not packeted
NAMED_C5 = ("8170174", "6496460")   # LL 160 of 2026, LL 54 of 2024: always packeted
MODAL = re.compile(r"\b(shall|must|may)\b", re.I)

SCHEMA_C1 = ('{"results": [{"obligation_id": "<id>", "agency": "<canonical abbreviation from the list, or \\"undetermined\\">", '
             '"agency_unit": "<office/body the law names inside the agency, or null>", '
             '"proof_sentence": "<verbatim sentence from the law text or the definitions that proves it; empty when undetermined>"}]}')
SCHEMA_C2 = ('{"results": [{"obligation_id": "<id>", "existing_code": true | false, '
             '"reason": "<one line citing the {{ }} / [ ] markers or the restated block>"}]}')
SCHEMA_C4 = ('{"results": [{"sentence_id": "<id>", "verdict": "real_duty" | "real_power" | "private_party_requirement" | '
             '"already_covered" | "not_a_provision", "covered_by": "<obligation_id or null>", '
             '"record": {"agency": "<canonical abbreviation>", "agency_unit": null, "kind": "duty" | "power", '
             '"quote": "<verbatim quote>", "action_summary": "<one sentence>", "deadline_kind": "<per the deadline convention>", '
             '"deadline_date": null, "recurrence": "<one-time|annual|ongoing|as-needed>", "citation": "<section>"} | null, '
             '"reason": "<one line>"}]}')
SCHEMA_C5 = ('{"results": [{"candidate_id": "<id>", "verdict": "missed_duty" | "missed_power" | "not_a_provision" | '
             '"already_covered", "covered_by": "<obligation_id or null>", "record": <same record object as the sentence schema '
             'for a miss, else null>, "reason": "<one line>"}]}')
SCHEMA_C6 = ('{"parent_agency": "<canonical abbreviation>", "agency_unit": "<unit name>", "records_to_change": ["<obligation_id>"], '
             '"proof_sentence": "<verbatim establishing sentence>", "reason": "<one line>"}')


def _recs_all(rows_by_law, mid):
    return rec_lines(rows_by_law.get(mid, []))


def make_c1(laws, rows_by_law, c1):
    by = defaultdict(list)
    for o, k in c1:
        by[o["matter_id"]].append((o, k))
    out = []
    for mid, lst in sorted(by.items()):
        l, items, anchors = build_c1(lst, laws, mid, rows_by_law)
        body = (f"CLASS: actor resolution.\nTASK: each record below is a duty or power whose acting agency is not resolved in the "
                f"tracker (the stored agency is withheld). Read the full law text and the code-chapter definition sentences, and name the "
                f"one city agency that holds it, using a canonical abbreviation from the list; add agency_unit when the law names an office "
                f"or body inside the agency (criterion 3: offices inside a department count under the department; task forces and boards "
                f"under the agency that convenes them; Mayor's Office only when the law has the mayor create or designate it; "
                f"\"Citywide (all agencies)\" only for duties on every/each/all/any agency). Answer \"undetermined\" when no sentence "
                f"in the law or the definitions names or defines the actor. Quote the sentence that proves it.\n\n"
                f"{law_header(l)}\n\nCANONICAL AGENCY ABBREVIATIONS: {agency_list()}\n\n" + "\n\n".join(items) + "\n\n"
                + law_text_block(mid, anchors))
        out.append({"cls": "C1", "name": f"C1_{mid}", "mid": mid, "body": body, "schema": SCHEMA_C1,
                    "items": [o["obligation_id"] for o, _k in lst]})
    return out


def make_c2(laws, rows_by_law, c2):
    by = defaultdict(list)
    for o, k, why in c2:
        by[o["matter_id"]].append((o, k))
    out = []
    for mid, lst in sorted(by.items()):
        t = law_marks(mid)
        anchors = []
        for o, _k in lst:
            cq = _cond(o.get("quote") or "")[:40]
            j = t[3].find(cq) if (t and cq) else -1
            if j >= 0:
                anchors.append(t[4][j])
        body = (f"CLASS: existing code.\nTASK: for each record below decide existing_code under criterion 6 and the existing-code and "
                f"term-substitution rules above. Locate the quote in the full law text (markers kept), read the {{{{ }}}} and [ ] markers "
                f"and the restated block around it, and answer true (the law only reprints existing Code, including a reprint whose only "
                f"new matter is a swapped term) or false (the quote is new matter or sits in a free-standing section). Give the reason.\n\n"
                f"{law_header(laws[mid])}\n\nRECORDS:\n{rec_lines(lst)}\n\n" + law_text_block(mid, anchors))
        out.append({"cls": "C2", "name": f"C2_{mid}", "mid": mid, "body": body, "schema": SCHEMA_C2,
                    "items": [o["obligation_id"] for o, _k in lst]})
    return out


def _c4_body(laws, rows_by_law, mid, sents):
    """sents: [(sid, sentence, section, start)] for one law."""
    lines = "\n\n".join(f"SENTENCE {sid} (section: {sec or 'unknown'}):\n{txt}" for sid, txt, sec, _st in sents)
    return (f"CLASS: contract clause.\nTASK: each sentence below sits in new matter of this law and no existing record's quote overlaps "
            f"it. Decide for each: real_duty or real_power (a government actor must or may act: give the full record, with the actor's "
            f"canonical abbreviation, kind, deadline fields per the deadline convention, and a verbatim quote); private_party_requirement "
            f"(it only binds a contractor, landlord, employer or other private party, so neither); already_covered (an existing record "
            f"below holds it: give its id); or not_a_provision. A clause that makes a government contract carry a term is a duty on the "
            f"agency that signs the contract when the law names it or says every agency.\n\n{law_header(laws[mid])}\n\n"
            f"CANONICAL AGENCY ABBREVIATIONS: {agency_list()}\n\n{lines}\n\n"
            f"EXISTING RECORDS FOR THIS LAW ({len(rows_by_law.get(mid, []))}):\n{_recs_all(rows_by_law, mid) or '(none)'}\n\n"
            + law_text_block(mid, [st for *_a, st in sents]))


def make_c4(laws, rows_by_law, c4):
    by = defaultdict(list)
    for x in sorted(c4, key=lambda r: (r["matter_id"], r["start"])):
        by[x["matter_id"]].append(x)
    out = []
    for mid, xs in by.items():
        sents = [(f"s{i + 1}", x["sentence"], x["section"], x["start"]) for i, x in enumerate(xs)]
        out.append({"cls": "C4", "name": f"C4_{mid}", "mid": mid, "schema": SCHEMA_C4, "items": [s[0] for s in sents],
                    "body": _c4_body(laws, rows_by_law, mid, sents)})
    return out


def make_c5(laws, rows_by_law, c5, c5_skipped):
    out = []
    for r in c5:
        mid = r["matter_id"]
        raw = raw_text(mid) or ""
        if len(raw) > BIG_LAW:
            c5_skipped.append((mid, len(raw), r["gap"]))
            continue
        cands = r["unmatched"]
        lines = "\n".join(f"c{i + 1} (section: {c['section'] or 'unknown'}): {c['text']}" for i, c in enumerate(cands))
        body = (f"CLASS: under-extracted section.\nTASK: this law has {r['n_records']} records but {r['n_candidates']} new-matter sentences "
                f"whose subject looks like a government actor with shall/must/may; the {len(cands)} below overlap no record. For each "
                f"candidate decide: missed_duty or missed_power (give the full record: actor in canonical abbreviation, agency_unit if any, "
                f"kind, a verbatim quote, summary, deadline fields per the convention, recurrence, citation), not_a_provision (definition, "
                f"penalty or construction clause, a private party's duty, a procedural court step, or a restatement of a record's own "
                f"sentence), or already_covered (say which record id). One record per distinct duty: several sentences that make up one "
                f"duty are one miss, so mark the later ones already_covered by the first candidate id.\n\n{law_header(laws[mid])}\n\n"
                f"CANONICAL AGENCY ABBREVIATIONS: {agency_list()}\n\nEXISTING RECORDS ({r['n_records']}):\n{_recs_all(rows_by_law, mid)}\n\n"
                f"CANDIDATE SENTENCES:\n{lines}\n\n" + law_text_block(mid, [c["start"] for c in cands]))
        out.append({"cls": "C5", "name": f"C5_{mid}", "mid": mid, "schema": SCHEMA_C5, "body": body,
                    "items": [f"c{i + 1}" for i in range(len(cands))]})
    return out


def named_c5(laws, rows_by_law, mid):
    """LL 160 of 2026 and LL 54 of 2024: the audit found misses the government-actor regex cannot see, so every unmatched
    shall/must/may sentence of new matter is a candidate (definitions excluded)."""
    qs = quote_conds(mid, rows_by_law)
    cands = [s for s in new_sentences(mid) if s["new_share"] >= 0.5 and len(s["text"]) >= 40 and MODAL.search(s["text"])
             and not re.match(r"(?:\(\w+\)\s*)?The terms?\b", s["text"]) and not any(overlaps(_cond(s["text"]), q) for q in qs)]
    return {"matter_id": mid, "n_candidates": len(cands) + 0, "n_records": len(rows_by_law.get(mid, [])), "gap": 0,
            "unmatched": [{"text": s["text"], "start": s["start"], "section": section_of(mid, s["start"])} for s in cands]}


def make_c6(laws, rows_by_law, c6):
    recs = sorted(c6, key=lambda r: r[0]["obligation_id"])
    est = []
    for p in sorted(TEXT_DIR.glob("*.txt")):
        if p.stat().st_size > BIG_LAW:
            continue
        txt = p.read_text(errors="ignore").replace("{{", "").replace("}}", "")
        for m in re.finditer(r"[^.]{0,250}\bcivil justice\b[^.]{0,250}\.", txt, re.I):
            est.append((p.stem, " ".join(m.group(0).split())))
    seen, est_lines = set(), []
    for mid, sent in est:
        if sent in seen:
            continue
        seen.add(sent)
        l = laws.get(mid, {})
        est_lines.append(f"- {l.get('law_number_display', mid)} (matter {mid}): {sent}")
    mids = sorted({o["matter_id"] for o, _k in recs})
    texts = "\n\n".join(f"##### FULL TEXT of {laws[m]['law_number_display']} (matter {m})\n" + law_text_block(m, [0]) for m in mids
                        if m in laws and len(raw_text(m) or "") < 120_000)
    body = (f"CLASS: one office filed two ways.\nTASK: the tracker files the records below that the civil justice coordinator or the "
            f"Office of Civil Justice holds under different parents: agency_units.json maps \"office of the civil justice coordinator\" to "
            f"Mayor's Office, while other records carry HRA (and one DSS). Decide the single correct parent agency under criterion 3 "
            f"(offices inside a department count under the department; Mayor's Office only when the law has the mayor create or "
            f"designate it) from the establishing sentences below and the law texts. Give the parent, the unit name to display, the "
            f"records whose agency or unit must change, and the proof sentence.\n\nCANONICAL AGENCY ABBREVIATIONS: {agency_list()}\n\n"
            f"RECORDS ({len(recs)}), as stored:\n{rec_lines(recs)}\n\nEVERY SENTENCE IN THE CACHED LAW TEXTS THAT MENTIONS "
            f"CIVIL JUSTICE, including the one that creates the office (all {len(est_lines)} found):\n" + ("\n".join(est_lines) or "(none)") + "\n\n" + texts)
    return [{"cls": "C6", "name": "C6_civil_justice", "mid": None, "schema": SCHEMA_C6, "body": body,
             "items": ["civil_justice"], "both": True}]


# ---- calibration (10 gold records, unmarked) ----------------------------------------------
def pick_calibration(laws, rows_by_law, used_laws, seed):
    rng = random.Random(seed)
    gold = json.loads((HERE / "gold_obligations.json").read_text())

    def find(mid, quote):
        qc = _cond(quote)[:40]
        for o, k in rows_by_law.get(mid, []):
            if qc and qc in _cond(o.get("quote") or ""):
                return o, k
        return None

    def size(mid):
        p = TEXT_DIR / f"{mid}.txt"
        return p.stat().st_size if p.exists() else 10 ** 9

    p1, p2t, p2f, pm, pc = [], [], [], [], []
    for e in gold:
        mid, fe = e["matter_id"], e.get("fields_expected") or {}
        if mid not in laws:
            continue
        if e["verdict"] == "correct" and str(e.get("source", "")).startswith("audit"):
            r = find(mid, e["quote"])
            if not r:
                continue
            o, k = r
            ag = fe.get("agency")
            if mid in used_laws["C1"]:
                pass
            elif isinstance(ag, str) and ag != "Unspecified" and o["agency"] == ag and size(mid) < 25_000 and re.match(
                    r"^(the|such)\s+(department|office|commissioner|director|board|agency)\b", (o.get("actor_raw") or "").lower()):
                p1.append((e, o, k))
            ec = fe.get("existing_code")
            t = law_marks(mid)
            if mid not in used_laws["C2"] and ec is not None and t and t[6] and size(mid) < 40_000 and bool(o.get("restated")) == bool(ec):
                (p2t if ec else p2f).append((e, o, k))
            if mid not in used_laws["C4"] and size(mid) < 40_000 and k == "duty" and len(o.get("quote") or "") > 80:
                pc.append((e, o, k))
        elif e["verdict"] == "missed" and mid not in used_laws["C4"] and size(mid) < 120_000 and law_marks(mid):
            pm.append(e)
    rng.shuffle(p1); rng.shuffle(p2t); rng.shuffle(p2f); rng.shuffle(pm); rng.shuffle(pc)
    cal = {"C1": [], "C2": [], "C4": []}
    seen_laws, seen_c4 = set(), set()
    for tag, pool, n in (("C1", p1, 3), ("C2", p2t, 2), ("C2", p2f, 1)):
        for e, o, k in pool:
            if n == 0:
                break
            if e["matter_id"] in seen_laws:
                continue
            seen_laws.add(e["matter_id"])
            cal[tag].append((e, o, k))
            n -= 1
    # C4-format items: gold-missed sentences that no record holds (expected real), one covered missed, one correct record
    c4_items = []
    unc, cov = [], []
    for e in pm:
        mid = e["matter_id"]
        if mid in seen_c4:
            continue
        qs = quote_conds(mid, rows_by_law)
        (cov if any(overlaps(_cond(e["quote"]), q) for q in qs) else unc).append(e)
    for e in unc[:2] + cov[:3 - len(unc[:2]) - 0]:
        if e["matter_id"] in seen_c4:
            continue
        seen_c4.add(e["matter_id"])
        c4_items.append((e, e["matter_id"], "uncovered" if e in unc else "covered"))
    for e, o, k in pc:
        if e["matter_id"] in seen_c4:
            continue
        seen_c4.add(e["matter_id"])
        c4_items.append((e, e["matter_id"], "record"))
        break
    cal["C4"] = c4_items
    return cal


def cal_packets(laws, rows_by_law, cal, used_names):
    out, keys = [], []
    for e, o, k in cal["C1"]:
        mid = e["matter_id"]
        l, items, anchors = build_c1([(o, k)], laws, mid, rows_by_law)
        pk = make_c1_from(laws, rows_by_law, mid, [(o, k)])
        out.append(pk)
        keys.append({"packet": pk["name"], "class": "C1", "item": o["obligation_id"],
                     "expected": {"agency": e["fields_expected"]["agency"], "gold_source": e["source"]}})
    for e, o, k in cal["C2"]:
        mid = e["matter_id"]
        pk = make_c2_from(laws, mid, [(o, k)])
        out.append(pk)
        keys.append({"packet": pk["name"], "class": "C2", "item": o["obligation_id"],
                     "expected": {"existing_code": bool(e["fields_expected"]["existing_code"]), "gold_source": e["source"]}})
    for e, mid, how in cal["C4"]:
        t = law_marks(mid)
        cq = _cond(e["quote"])[:40]
        j = t[3].find(cq) if cq else -1
        start = t[4][j] if j >= 0 else 0
        sent = next((s for s in new_sentences(mid) if cq and cq in _cond(s["text"])), None)
        text = sent["text"] if sent else e["quote"]
        sect = section_of(mid, sent["start"]) if sent else ""
        pk = {"cls": "C4", "name": f"C4_{mid}", "mid": mid, "schema": SCHEMA_C4, "items": ["s1"],
              "body": _c4_body(laws, rows_by_law, mid, [("s1", text, sect, start)])}
        out.append(pk)
        exp = {"verdict": "real_" + (e.get("kind_expected") or "duty"), "agency": (e.get("fields_expected") or {}).get("agency"), "gold_note": e.get("note")}
        if how != "uncovered":
            exp = {"verdict": "already_covered",
                   "covered_by_any_of": [o["obligation_id"] for o, _k in rows_by_law.get(mid, [])
                                         if overlaps(_cond(text), _cond(o.get("quote") or ""))]}
        keys.append({"packet": pk["name"], "class": "C4", "item": "s1",
                     "expected": {**exp, "gold_source": e["source"], "gold_verdict": e["verdict"]}})
    return out, keys


def make_c1_from(laws, rows_by_law, mid, lst):
    l, items, anchors = build_c1(lst, laws, mid, rows_by_law)
    pk = make_c1(laws, rows_by_law, lst)[0]
    return pk


def make_c2_from(laws, mid, lst):
    rbl = {}
    return make_c2(laws, rbl, [(o, k, "cal") for o, k in lst])[0]


def log_progress(root, msg):
    with open(Path(root) / "progress.md", "a") as f:
        f.write(msg.rstrip() + "\n")


def split_sets(pks, dup_frac, seed, cal_names):
    """Two sets balanced on characters: every class on both sides, 10% of non-calibration packets in both."""
    rng = random.Random(seed)
    A, B = [], []
    sizes = {"A": 0, "B": 0}
    by = defaultdict(list)
    for p in pks:
        by[p["cls"]].append(p)
    dup = set()
    for cls, lst in by.items():
        pool = [p for p in lst if p["name"] not in cal_names and not p.get("both")]
        k = max(1, round(dup_frac * len(pool))) if pool and cls != "C6" else 0
        for p in rng.sample(pool, min(k, len(pool))):
            dup.add(p["name"])
    for p in pks:
        if p.get("both") or p["name"] in dup:
            A.append(p)
            B.append(p)
            sizes["A"] += len(p["body"])
            sizes["B"] += len(p["body"])
    rest = sorted((p for p in pks if not p.get("both") and p["name"] not in dup), key=lambda p: -len(p["body"]))
    for p in rest:
        side = "A" if sizes["A"] <= sizes["B"] else "B"
        (A if side == "A" else B).append(p)
        sizes[side] += len(p["body"])
    return A, B, dup


def write_sets(root, A, B):
    root = Path(root)
    stats = {}
    for tag, lst in (("A", A), ("B", B)):
        pdir, rdir = root / f"judge_{tag}/packets", root / f"judge_{tag}/results"
        pdir.mkdir(parents=True, exist_ok=True)
        rdir.mkdir(parents=True, exist_ok=True)
        for old in pdir.glob("*.md"):
            old.unlink()
        total = 0
        for p in lst:
            res = rdir / f"{p['name']}.json"
            text = (f"PACKET {p['name']}  (blind judging packet; read only this file)\n\n" + rules_block() + "\n" + p["body"]
                    + footer(str(res), p["schema"]))
            (pdir / f"{p['name']}.md").write_text(text)
            total += len(text)
        stats[tag] = (len(lst), total)
    return stats


def emit_sweep(root):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / "progress.md").write_text("# Sweep progress (Dec 3 2026)\n")
    laws, rows, rbl = packets(root)
    c1, c2, c3, c4, c5, c6 = counts_report(laws, rows, rbl)
    c5names = {r["matter_id"] for r in c5}
    pks = []
    # C1
    print(f"C1 unresolved_actor: {len(c1)} records in {len({o['matter_id'] for o, k in c1})} laws")
    for o, k in c1[:3]:
        print("   e.g.", o["obligation_id"], o.get("actor_raw"), "|", o.get("citation"))
    p1 = make_c1(laws, rbl, c1)
    pks += p1
    log_progress(root, f"- C1 unresolved_actor: {len(c1)} records, {len(p1)} packets (one per law)")
    # C2
    kinds = Counter(w for *_x, w in c2)
    print(f"C2 restated_flag_mismatch: {len(c2)} records {dict(kinds)} in {len({o['matter_id'] for o, k, w in c2})} laws")
    for o, k, w in c2[:3]:
        print("   e.g.", o["obligation_id"], w, "restated=", o.get("restated"), "quotes_restated_text=", o.get("quotes_restated_text"))
    p2 = make_c2(laws, rbl, c2)
    pks += p2
    log_progress(root, f"- C2 restated_flag_mismatch: {len(c2)} records {dict(kinds)}, {len(p2)} packets (one per law)")
    # C3
    with_rec = [x for x in c3 if x["n_records"]]
    print(f"C3 street_naming_no_record: {len(c3)} street naming laws, {len(with_rec)} with a record, {len(c3) - len(with_rec)} without")
    for x in [y for y in c3 if not y["n_records"]][:3]:
        print("   e.g. no record:", x["law"], x["title"][:90])
    (root / "scratch").mkdir(exist_ok=True)
    (root / "scratch/street_naming_laws.json").write_text(json.dumps(c3, indent=1, ensure_ascii=False))
    log_progress(root, f"- C3 street_naming_no_record: {len(c3)} laws, {len(with_rec)} with a record, {len(c3) - len(with_rec)} without (report only, no packets)")
    # C4
    print(f"C4 contract_clause_duty: {len(c4)} sentences in {len({x['matter_id'] for x in c4})} laws")
    for x in c4[:3]:
        print("   e.g.", x["matter_id"], x["sentence"][:100])
    p4 = make_c4(laws, rbl, c4)
    pks += p4
    log_progress(root, f"- C4 contract_clause_duty: {len(c4)} sentences, {len(p4)} packets")
    # C5
    top = [r for r in c5]
    extra = [named_c5(laws, rbl, m) for m in NAMED_C5 if m not in c5names]
    skipped = []
    top_take = top[:30]
    p5 = make_c5(laws, rbl, top_take + extra, skipped)
    print(f"C5 under_extracted_long_section: {len(c5)} laws pass the gap rule; packets for {len(p5)} (top 30 + named); skipped as too large: {skipped}")
    for r in c5[:3]:
        print("   e.g.", r["matter_id"], "records", r["n_records"], "candidates", r["n_candidates"])
    pks += p5
    log_progress(root, f"- C5 under_extracted_long_section: {len(c5)} laws pass the rule, {len(p5)} packets incl. LL160/LL54; skipped too-large {skipped}")
    # C6
    print(f"C6 civil_justice_coordinator: {len(c6)} records; agencies {dict(Counter((o['agency']) for o, k in c6))}")
    p6 = make_c6(laws, rbl, c6)
    pks += p6
    log_progress(root, f"- C6 civil_justice_coordinator: {len(c6)} records, 1 packet (placed in both judge sets)")
    # calibration
    used = {c: {p["mid"] for p in pks if p["cls"] == c} for c in ("C1", "C2", "C4")}
    cal = pick_calibration(laws, rbl, used, 20261203)
    cp, keys = cal_packets(laws, rbl, cal, {p["name"] for p in pks})
    assert not ({p["name"] for p in cp} & {p["name"] for p in pks}), "calibration name collision"
    (root / "label_keys").mkdir(exist_ok=True)
    (root / "label_keys/calibration.json").write_text(json.dumps(keys, indent=1, ensure_ascii=False))
    pks += cp
    print(f"calibration: {len(cp)} packets, {len(keys)} items")
    A, B, dup = split_sets(pks, 0.10, 20261203, {p["name"] for p in cp})
    stats = write_sets(root, A, B)
    (root / "label_keys/duplicated_packets.json").write_text(json.dumps(sorted(dup), indent=1))
    (root / "label_keys/manifest.json").write_text(json.dumps(
        {p["name"]: {"class": p["cls"], "items": p["items"], "sets": [t for t, s in (("A", A), ("B", B)) if p in s]} for p in pks}, indent=1))
    print(f"packets: {len(pks)} unique; judge_A {stats['A']}, judge_B {stats['B']}; duplicated in both: {len(dup)} (+C6)")
    log_progress(root, f"- sets: A {stats['A']} (packets, chars), B {stats['B']}; dupes {len(dup)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None)
    ap.add_argument("--emit-sweep", metavar="DIR", default=None,
                    help="Dec 3 2026 audit: count C1-C6 over the whole corpus and write blind judge packets into DIR")
    ap.add_argument("--classes", nargs="+", default=[c for c in CLASSES if c not in SWEEP_ONLY] + ["restated_but_new_matter"])
    ap.add_argument("--exclude-judged", nargs="*", default=[], metavar="DIFF",
                    help="earlier sweep diff files: skip records already judged there (matter + quote)")
    args = ap.parse_args()
    if args.emit_sweep:
        emit_sweep(args.emit_sweep)
        return
    if not args.out:
        ap.error("--out is required unless --emit-sweep is given")
    judged = set()
    for f in args.exclude_judged:
        for mid, d in json.loads(Path(f).read_text()).items():
            for r in d.get("current_only", []):
                judged.add((mid, (r.get("quote") or "")[:120]))
    # reprint flag against the law's own new-matter markers (audit 9): a record
    # flagged reprinted whose quote is mostly underlined new matter
    import sys
    sys.path.insert(0, str(LIT / "pipeline"))
    from sweep_restated_duties import split_markers, condense, locate, restated_spans
    parsed: dict = {}

    def new_share(o):
        mid = o["matter_id"]
        if mid not in parsed:
            tp = LIT / "pipeline/cache/text" / f"{mid}.txt"
            if not tp.exists():
                parsed[mid] = None
            else:
                plain, flags = split_markers(tp.read_text(errors="ignore"))
                hay, idx = condense(plain)
                parsed[mid] = (hay, idx, flags, restated_spans(plain)) if "{{" in tp.read_text(errors="ignore") else None
        if not parsed[mid]:
            return None
        hay, idx, flags, spans = parsed[mid]
        return locate(hay, idx, flags, o.get("quote") or "", spans)

    if "restated_but_new_matter" in args.classes:
        CLASSES["restated_but_new_matter"] = lambda o, kind: o.get("restated") and (new_share(o) or 0) >= 0.5
    rows = [(o, "duty") for o in json.loads((LIT / "data/obligations.json").read_text())["obligations"]]
    rows += [(o, "power") for o in json.loads((LIT / "data/powers.json").read_text())["powers"]]
    diff: dict[str, dict] = defaultdict(lambda: {"disagreements": [], "snapshot_only": [], "current_only": []})
    by_class: Counter = Counter()
    for o, kind in rows:
        hit = [c for c in args.classes if CLASSES[c](o, kind)]
        if not hit or (o["matter_id"], (o.get("quote") or "")[:120]) in judged:
            continue
        for c in hit:
            by_class[c] += 1
        rec = {k: o.get(k) for k in SHOWN}
        rec["kind"] = kind
        rec["existing_code"] = bool(o.get("restated"))      # the flag the site shows
        rec["obligation_id"] = o["obligation_id"]
        diff[o["matter_id"]]["current_only"].append(rec)
    Path(args.out).write_text(json.dumps(diff, indent=1, ensure_ascii=False))
    n = sum(len(v["current_only"]) for v in diff.values())
    print(f"wrote {args.out}: {n} records in {len(diff)} laws; by class {dict(by_class)}")


if __name__ == "__main__":
    main()
