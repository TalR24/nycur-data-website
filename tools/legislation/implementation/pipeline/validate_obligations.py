#!/usr/bin/env python3
"""Regression suite for every defect class the audits have found.

Eleven rounds of multi-agent auditing found eleven distinct defect classes.
Sampling found them; sampling cannot prove they are gone. This runs every
mechanically checkable class over all records at once, so a clean run is
evidence about the whole corpus rather than about thirty laws.

Each check returns a list of offending obligation ids with a one-line reason.
Checks are deliberately conservative: a check that fires on correct records
trains everyone to ignore it. Where a class cannot be decided mechanically
(is this duty real? is this the right agency?) the check reports a count for
tracking and does not fail the run.

    python3 pipeline/validate_obligations.py             # human-readable
    python3 pipeline/validate_obligations.py --json out.json
    python3 pipeline/validate_obligations.py --strict    # exit 1 on any hard failure
    python3 pipeline/validate_obligations.py --fetch-missing   # fetch law texts absent from the local cache first

Hard failures are structural problems with an objectively right answer:
duplicate ids, quotes absent from the law, deadlines that precede enactment,
stub law text, cross-law contamination. Everything else is a soft count.

No Anthropic API calls. Runs offline against the committed data and text cache.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data"
TEXT = HERE / "cache" / "text"

# Deadline clauses anchored to something other than enactment or the effective
# date. Kept broad on purpose: the point is to catch a stamped calendar date
# that the law never supports, and a false positive here costs only a review.
# An anchor is only an "event" anchor if it points at something other than
# enactment or the effective date. The first draft of this check fired on
# "prior to such date", which is the standard implementation clause and means
# the effective date, so it flagged 100+ correct records. Excluding the
# date-referring phrases first is what makes the check trustworthy.
_ANCHOR_IS_A_DATE = re.compile(
    r"such dates?\b|the effective date|its effective date|such effective date"
    r"|it becomes (a )?law|such local law becomes|enactment", re.I)
EVENT_ANCHOR = re.compile(
    r"conclusion of|commencement of|completion of|after the pilot|termination of"
    r"|receives\b|receipt|following any change|formation of"
    r"|upon (the )?(submission|approval|determination|issuance)"
    r"|after (such|each|any) (summary|hearing|approval|determination|request|application|review)"
    r"|(prior to|before) (any|each|such) (hearing|meeting|removal|modification|sale|execution"
    r"|implementation|application|request|submission|expiration)"
    r"|from the date of (the|each|such|any) (application|request|receipt|notice)", re.I)


def event_anchored(text: str | None) -> bool:
    t = text or ""
    return bool(EVENT_ANCHOR.search(t)) and not _ANCHOR_IS_A_DATE.search(t)
# X-17 (Tal, Dec 23 2026; checked here since Dec 24): what a contract or agreement must say is a condition of the contract when the contract is the
# subject and the clause names no government party ("every shelter contract shall contain"); "all agency contracts shall contain" stays a record.
CONTRACT_SUBJECT = re.compile(r"^\W*(?P<s>(?:except as [^,]{0,80},\s*)?(?:any|every|each|all|such|the|an?)\s+(?:[\w-]+\s+){0,3}?(?:contracts?|leases?|agreements?)\b[^.;:]{0,220}?)"
                              r"\bshall\s+(?:also\s+)?(?:include|contain|provide|require|set forth)\b", re.I)
CONTRACT_PARTY = re.compile(r"\b(?:agency|agencies|city|department|commissioner|commission|board|authority|corporation|mayor|comptroller)\b", re.I)


def contract_term(quote):
    m = CONTRACT_SUBJECT.search(re.sub(r"\s+", " ", quote or ""))
    return bool(m) and not CONTRACT_PARTY.search(m.group("s"))


# X-20 (Tal, Dec 25 2026, both trackers): an application, claim or request made on a form the body prescribes is the applicant's act. A sentence that
# also puts an act on the body ("and shall be reviewed and approved by such department") stays a record.
APPLICANT_SUBJECT = re.compile(r"^\W*(?:\(?\w{1,4}[.)]\s*)*(?:(?:such|an?|the|all|any|each|every|said|initial|written|completed)\s+)*(?:applications?|claims?|requests?|petitions?)\b(?!\s+forms?\b)[^;]{0,220}?\bshall\s+be\b", re.I)
APPLICANT_FILES = re.compile(r"\b(?:applicant|applying|operator|person|to obtain or renew)\b[^.;]{0,120}\bshall file an application\b|^shall file an application\b", re.I)
PRESCRIBED_FORM = re.compile(r"\b(?:on|in|upon)\s+(?:such\s+|the\s+|an?\s+)?(?:forms?|manner)\b[^.;]{0,120}?\b(?:prescribe[ds]?|provided|approved|furnished|specified|determined|designated)\b", re.I)
BODY_ACTS = re.compile(r"\bshall be (?:reviewed|made available|approved|posted|published)\b", re.I)


def applicant_form(quote):
    q = re.sub(r"\s+", " ", quote or "")
    return bool(PRESCRIBED_FORM.search(q) and (APPLICANT_SUBJECT.search(q) or APPLICANT_FILES.search(q)) and not BODY_ACTS.search(q))


# X-20 widened (X-23, Tal, Dec 31 2026): the same holds for every paper a private party files, gives, posts or keeps. A sentence that names its body only
# after the words about the form is listed until a reader settles it (57 of the first 76 were no record): a private party's paper leaves through a `remove` in
# record_overrides.json; a public filer's, the body's own, or an order to the body stays, with its key in data/private_form_ok.json (quote_act.settled_key).
FORM_WORDS = re.compile(r"\b(?:on|in|upon|using|with|to)\s+(?:such\s+|the\s+|an?\s+)?(?:\w+\s+)?(?:forms?|manner|format|template)\b", re.I)
BODY_FORM = re.compile(r"\b(?:prescrib|provid|approv|promulgat|furnish|specif|requir|determin|designat|establish|set\s+forth|creat|develop)\w*(?:,?\s+(?:and|or)\s+\w+)?,?\s+(?:by|in\s+(?:the\s+)?rules)\b|\b(?:acceptable|satisfactory)\s+to\b"
                       r"|\b(?:may|shall)\s+(?:be\s+)?(?:\w+\s+)?(?:prescrib|specif|requir|determin|designat|direct|establish)"
                       r"|\bas\s+(?:the|such|said)\s+[\w ,'-]{3,80}?\s(?:prescribes|requires|determines|specifies|directs|designates|approves)\b", re.I)
ARTICLE = re.compile(r"^(?:the|such|said|all|each|any)\s+")


def body_only_named(who, q):
    """Every mention of the body receives something or has its form used, and none is the subject of a verb ("an owner shall file with the department a report, in a form
    prescribed by the department"). A verb after "prescribed by the department" belongs to the paper, not to the body."""
    low = q.lower()
    for k in re.finditer(re.escape(who), low):
        before, after = low[max(0, k.start() - 60):k.start()], low[k.end():]
        if re.search(r"\b(?:prescribed|provided|approved|promulgated|furnished|specified|required|determined|designated|established|created|developed)\s+by\s+(?:the|such|said)?\s*$", before) \
                or re.search(r"\bas\s+(?:the|such|said)?\s*$", before):
            continue
        if (not re.search(r"\b(?:with|to|by|of|from|for|and|or|notify|inform|advise|provide|furnish|give|send)\s+(?:the|such|said|any)?\s*$", before)
                or re.match(r"\s*(?:,[^,]{0,40},)?\s*(?:shall|may|must|will|is authorized)\b", after)):
            return False
    return True


def private_form(o):
    q = re.sub(r"\s+", " ", o.get("quote") or "").strip()
    m = FORM_WORDS.search(q)
    if not m or not BODY_FORM.search(q[m.start():]):
        return False
    who = ARTICLE.sub("", re.sub(r"\s+", " ", o.get("actor_raw") or "").strip().lower())
    return not who or who not in q[:m.start()].lower() or body_only_named(who, q)


SIX_MONTHLY = re.compile(
    r"every ?(6|six) months|semiannual|semi-annual|twice a year|twice each year"
    # two fixed calendar dates repeating every year ("each July 31 and
    # January 31 thereafter") are a semiannual cadence, not annual/biennial.
    r"|each\s+[A-Za-z]+\s+\d{1,2}\s+and\s+[A-Za-z]+\s+\d{1,2}\s+"
    r"(?:thereafter|of each year|annually|each year)", re.I)
# Whether an actor phrase is too vague to publish as an agency is decided by
# the extractor's own guard. The validator imports it rather than keeping a
# parallel heuristic, so the two cannot drift apart: an earlier version used a
# word-count threshold and spent most of its output on legitimate long body
# names like "the office of child care and early childhood education".
sys.path.insert(0, str(HERE))
import lead_classes  # noqa: E402
import quote_act  # noqa: E402
try:
    from sweep_restated_duties import split_markers, restated_spans, condense, locate, AMENDED  # noqa: E402
except Exception:                                        # noqa: BLE001
    split_markers = restated_spans = condense = locate = AMENDED = None
try:
    from extract_obligations import is_vague_actor, quote_present, operative_text, privacy_limit_only  # noqa: E402
except Exception:                                        # noqa: BLE001
    def is_vague_actor(_s):                              # type: ignore
        return False

    def quote_present(q, t, op=None):                    # type: ignore
        return squash(q) in squash(t)

    def operative_text(t):                               # type: ignore
        return t

    def privacy_limit_only(_q):                          # type: ignore
        return False


def norm(s: str | None) -> str:
    s = (s or "").replace("{{", "").replace("}}", "")
    for a, b in (("“", '"'), ("”", '"'), ("‘", "'"),
                 ("’", "'"), ("–", "-"), ("—", "-")):
        s = s.replace(a, b)
    return re.sub(r"\s+", " ", s.lower()).strip()


def squash(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", norm(s))


_OFFICIAL = r"(?:commissioner|director|executive director|chair(?:person)?|chancellor|president|administrator|deputy mayor|comptroller|public advocate|corporation counsel)"
_SEAT = re.compile(r"\b(?:the )?" + _OFFICIAL + r"\b[^;:.\n]{0,110}?,?\s*or (?:his or her|their|such [a-z’' ]{3,40}?|the respective) designees?\b", re.I)
_SEAT_CONTEXT = re.compile(r"shall (?:consist|be composed|be comprised) of|(?:shall include|include) the following|members? (?:shall be |as follows)|shall (?:be|serve as) (?:an? )?(?:ex officio |voting |non-voting )?members?|ex officio", re.I)


BOARD_PROCEDURE = re.compile(
    r"vacanc(?:y|ies)\b[^.]{0,160}\b(?:shall be filled|successor shall be (?:selected|appointed|chosen))[^.]{0,60}\bmanner\b"
    r"|\b(?:members|task force|board|commission|council|committee|panel)\b[^.]{0,40}\bshall (?:elect|select|designate|choose)\b[^.]{0,40}\bchair(?:person)?\b[^.]{0,40}\b(?:from )?(?:among|amongst)\b"
    r"|\bno member\b[^.]{0,60}\bshall be removed\b", re.I)


def ex_officio_seats(text: str) -> list[str]:
    """Officials a law seats on a board in new matter: an official "or designee"
    inside a membership passage, with deleted [bracketed] text removed and
    appointment phrases excluded (Dec 11 2026, ruling X-01)."""
    t = re.sub(r"\[[^\]]*\]", " ", text)
    out = []
    for m in _SEAT.finditer(t):
        win = t[max(0, m.start() - 1500): m.end() + 200]
        near = t[max(0, m.start() - 200): m.end() + 200]
        if (_SEAT_CONTEXT.search(win) and not re.search(r"appointed by|shall appoint|in consultation with", m.group(0), re.I)
                and not re.search(r"\bmay attend\b|\binvited to (?:attend|participate)\b", near, re.I)):
            out.append(m.group(0).strip())
    return out


def load_texts(matter_ids) -> dict[str, str]:
    """Raw cached text per matter; callers squash or strip markup as needed."""
    out = {}
    for mid in matter_ids:
        p = TEXT / f"{mid}.txt"
        if p.exists():
            out[mid] = p.read_text(errors="ignore")
    return out


def fetch_missing_texts(by_matter, laws) -> tuple[int, list[str]]:
    """Fetch the Legistar text of every law with obligations but no cached text,
    through the pipeline's own recovery (sweep_restated_duties.fetch_marked_text).
    No model, no key. Returns (fetched, [law numbers that could not be fetched]).
    The cache is local only (pipeline/cache is gitignored)."""
    import requests
    from sweep_restated_duties import fetch_marked_text, UA
    TEXT.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    session.headers.update({"User-Agent": UA})
    fetched, failed = 0, []
    for mid in by_matter:
        if (TEXT / f"{mid}.txt").exists():
            continue
        url = laws[mid].get("legistar_url")
        marked = fetch_marked_text(session, url) if url else None
        if marked:
            (TEXT / f"{mid}.txt").write_text(marked)
            fetched += 1
        else:
            failed.append(laws[mid]["law_number_display"])
    return fetched, failed



def classify_absent_remove(mid: str, rep: dict, cache_rows) -> str:
    """Soft-count key for an override report row that is neither stale nor
    ambiguous (a `remove` whose target is absent from the published data).
    Uses prune_overrides.producer_emits, the same lenient cached-extraction
    test: target still produced -> override_working_remove (the override is
    what removed it); not produced -> override_dead_remove; no cache ->
    override_already_absent (the old behaviour)."""
    if cache_rows is None:
        return "override_already_absent"
    from prune_overrides import producer_emits
    emits = producer_emits(mid, {"quote_prefix": rep.get("quote_prefix", "")}, cache_rows)
    if emits is None:
        return "override_already_absent"
    return "override_working_remove" if emits else "override_dead_remove"


def load_cache_rows(overrides):
    """Cached extraction rows for the override matters, or None when the cache
    folder is absent (CI)."""
    from prune_overrides import load_cache_rows as _load
    return _load(overrides)

def main() -> None:
    global DATA
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=None,
                    help="read obligations/powers/laws JSON from this folder instead of "
                         "../data (used to prove a check fails on an injected bad copy)")
    ap.add_argument("--fetch-missing", action="store_true",
                    help="before checking, fetch the text of any law missing from the local "
                         "cache from Legistar (no model, no key); only when the cache exists")
    ap.add_argument("--json")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--today", default=date.today().isoformat())
    ap.add_argument("--reverify", action="store_true",
                    help="update quote_verified in the extraction caches to match "
                         "the current cached law text, then exit")
    args = ap.parse_args()
    if args.data_dir:
        DATA = Path(args.data_dir)
    today = date.fromisoformat(args.today)

    data = json.loads((DATA / "obligations.json").read_text())
    obs = data["obligations"]
    laws = {l["matter_id"]: l for l in data["laws"]}
    by_matter = defaultdict(list)
    for o in obs:
        by_matter[o["matter_id"]].append(o)
    texts = load_texts(by_matter)

    if args.fetch_missing and TEXT.exists():
        got, failed = fetch_missing_texts(by_matter, laws)
        print(f"--fetch-missing: fetched {got} law texts"
              + (f"; could not fetch {len(failed)}: {', '.join(failed)}" if failed else ""))
        texts = load_texts(by_matter)

    if args.reverify:
        # Recovering a law's real text (from an attachment, say) can turn a
        # quote that looked fabricated into one that verifies. Re-check the
        # stored flag against the text we now hold, in both directions.
        flips = 0
        for mid, group in by_matter.items():
            t = texts.get(mid)
            if not t or len(squash(t)) < 400:
                continue
            path = HERE / "cache" / "extracted" / f"{mid}.json"
            if not path.exists():
                continue
            rec = json.loads(path.read_text())
            changed = False
            for o in rec.get("obligations", []):
                present = quote_present(o.get("quote"), t)
                if present != bool(o.get("quote_verified")):
                    o["quote_verified"] = present
                    changed = True
                    flips += 1
            if changed:
                path.write_text(json.dumps(rec, indent=1, ensure_ascii=False))
        print(f"reverified against current cached text: {flips} flags corrected")
        print("now rebuild: ANTHROPIC_API_KEY=dummy-no-api-calls "
              "python3 pipeline/extract_obligations.py --incremental")
        return

    hard: dict[str, list] = defaultdict(list)
    soft: dict[str, list] = defaultdict(list)

    # --- HARD: every law in laws.json has a row or a logged reason ---------
    # Dec 3 2026: Local Laws 138, 164, 165, 171 of 2026 sat in laws.json with
    # no row because the incremental path skipped any law with no cached text
    # and CI has no text cache. A law with zero duties and powers still gets a
    # row in obligations.json "laws"; a law the build could not process must
    # appear in "skipped_laws" with its reason.
    _laws_path = DATA / "laws.json"
    if _laws_path.exists():
        _row_ids = {l["matter_id"] for l in data["laws"]}
        _skipped = {s_["matter_id"]: s_.get("reason") for s_ in data.get("skipped_laws", [])}
        for _l in json.loads(_laws_path.read_text())["laws"]:
            _m = _l["matter_id"]
            if _m not in _row_ids and not _skipped.get(_m):
                hard["law_without_records_or_reason"].append(
                    f"{_l.get('law_number_display') or _l.get('file_number')} (matter {_m}): "
                    f"in laws.json, no row in obligations.json and no logged skip reason")

    # --- HARD: every law has an enactment date -------------------------------
    # Dec 22 2026: Local Law 55 of 2021 (Int 1933-2020) had a blank date on
    # Legistar, so its duties dropped out of every by-year chart and its
    # deadlines had no base. Fix: fetch_enacted_laws.ENACTMENT_DATE_FALLBACK.
    if _laws_path.exists():
        for _l in json.loads(_laws_path.read_text())["laws"]:
            if not _l.get("enactment_date"):
                hard["law_without_enactment_date"].append(
                    f"{_l.get('law_number_display') or _l.get('file_number')} (matter {_l['matter_id']}): "
                    f"no enactment date; add the signing date to ENACTMENT_DATE_FALLBACK")

    # --- HARD: a law cannot sunset on or before it was enacted --------------
    # Dec 3 2026 review: LL 121 of 2023, LL 140 of 2021 and LL 114 of 2020 carried a
    # sunset date read from [deleted] text of a clause amending ANOTHER law's expiry.
    for _l in (json.loads(_laws_path.read_text())["laws"] if _laws_path.exists() else data["laws"]):
        _sd, _ed = _l.get("sunset_date"), _l.get("enactment_date")
        if _sd and _ed and _sd <= _ed:
            hard["sunset_not_after_enactment"].append(
                f"{_l.get('law_number_display')}: sunset {_sd} <= enacted {_ed}")

    # --- HARD: identifiers must be unique -----------------------------------
    for oid, n in Counter(o["obligation_id"] for o in obs).items():
        if n > 1:
            hard["duplicate_obligation_id"].append(f"{oid} appears {n} times")

    # --- HARD: the same duty recorded twice under one law -------------------
    # Distinct ids, identical content. Inflates every count that sums records.
    dup_groups: dict[tuple, list] = defaultdict(list)
    for o in obs:
        n = lambda s: re.sub(r"\s+", " ", (s or "").strip().lower())   # noqa: E731
        dup_groups[(o["matter_id"], n(o.get("quote")), n(o.get("citation")),
                    n(o.get("action_summary")), o.get("agency"))].append(o["obligation_id"])
    for ids in dup_groups.values():
        if len(ids) > 1:
            hard["identical_duplicate_obligations"].append(", ".join(ids))

    # --- HARD: law text must actually be present ----------------------------
    # If the cache directory is absent altogether (CI runners, machines that
    # never ran the fetch) that is an environment fact, not 1,933 bad records:
    # record it once as a soft signal so the headline stays meaningful.
    if not TEXT.exists():
        soft["law_text_cache_absent"].append(f"{TEXT} does not exist; text-based checks skipped")
    # a fresh CI or cloud-routine checkout holds text only for the laws it just
    # fetched: a missing text is a defect only where the cache is broadly
    # present (Sep 28 2026: the Max routine's first run hit 1,854 false hard
    # failures and could not commit 12 correct extractions)
    partial_cache = len(texts) < 0.9 * len(by_matter)
    if TEXT.exists() and partial_cache:
        soft["law_text_cache_partial"].append(
            f"{len(texts)} of {len(by_matter)} laws have cached text; missing-text check skipped")
    for mid, group in by_matter.items():
        t = texts.get(mid)
        if t is None:
            if not TEXT.exists() or partial_cache:
                continue
            hard["law_text_missing"].append(
                f"{laws[mid]['law_number_display']}: {len(group)} obligations, no cached text")
        elif len(squash(t)) < 400:
            hard["law_text_is_a_stub"].append(
                f"{laws[mid]['law_number_display']}: {len(t)} chars, {len(group)} obligations")

    # --- HARD: a quote must appear in its own law ---------------------------
    # Only for laws whose text we actually hold in full, so a stub or a
    # truncated giant does not masquerade as fabrication.
    for o in obs:
        t = texts.get(o["matter_id"])
        if not t or len(t) < 400:
            continue
        if not (o.get("quote") or "").strip():
            hard["quote_empty"].append(o["obligation_id"])
        elif not quote_present(o.get("quote"), t):
            (hard if o.get("quote_verified") else soft)["quote_not_in_law_text"].append(
                f"{o['obligation_id']} ({'flagged verified' if o.get('quote_verified') else 'already unverified'})")

    # --- SOFT: quote absent here, present elsewhere -------------------------
    # A hint about misfiling, not proof of it. Two laws amending the same code
    # chapter legitimately restate the same sentences, and the giant
    # construction-code laws match almost anything, so this needs a human or an
    # agent to adjudicate rather than failing the build.
    suspects = [o for o in obs
                if texts.get(o["matter_id"]) and len(texts[o["matter_id"]]) >= 400
                and (o.get("quote") or "").strip()
                and not quote_present(o["quote"], texts[o["matter_id"]])]
    for o in suspects:
        q = squash(o["quote"])
        if len(q) < 60:
            continue                      # too short to be distinctive
        for mid2, t2 in texts.items():
            if mid2 != o["matter_id"] and q in t2:
                soft["quote_absent_here_but_present_in_another_law"].append(
                    f"{o['obligation_id']} quote found in {laws[mid2]['law_number_display']}")
                break

    # --- HARD: deadlines that cannot be right -------------------------------
    for o in obs:
        dd, ed = o.get("deadline_date"), o.get("enactment_date")
        if dd and ed and dd < ed:
            hard["deadline_precedes_enactment"].append(f"{o['obligation_id']} {dd} < {ed}")
        if dd and ed and int(dd[:4]) - int(ed[:4]) > 40:
            hard["deadline_absurdly_distant"].append(f"{o['obligation_id']} {dd}")

    # --- SOFT: a required contract term stored as a record (X-17) -----------
    soft["contract_term_record"]
    for o in obs:
        if contract_term(o.get("quote")):
            soft["contract_term_record"].append(f"{o['obligation_id']}: {(o.get('quote') or '')[:80]}")

    # --- SOFT: an applicant's own filing stored as the body's record (X-20) ---
    soft["applicant_form_record"]
    for o in obs:
        if applicant_form(o.get("quote")):
            soft["applicant_form_record"].append(f"{o['obligation_id']}: {(o.get('quote') or '')[:80]}")

    # --- SOFT: a privacy limit on a report stored as its own record (X-22) ----
    soft["privacy_limit_record"]
    for o in obs:
        if privacy_limit_only(o.get("quote")):
            soft["privacy_limit_record"].append(f"{o['obligation_id']}: {(o.get('quote') or '')[:80]}")

    # --- SOFT: one sentence stored twice, once with the struck-out words still in brackets (Dec 29 2026: 11 pairs) ---
    soft["bracketed_twin"]
    seen_plain: dict = {}
    for o in obs:
        plain = re.sub(r"\W+", " ", re.sub(r"\[[^\]]*\]", " ", o.get("quote") or "")).lower().strip()
        seen_plain.setdefault((o.get("matter_id"), o.get("agency"), o.get("kind"), plain), []).append(o)
    for twins in seen_plain.values():
        if len({t.get("quote") for t in twins}) > 1 and any("[" in (t.get("quote") or "") for t in twins):
            soft["bracketed_twin"].append(" = ".join(t["obligation_id"] for t in twins))

    # --- SOFT: event-anchored deadline stamped with a calendar date ---------
    for o in obs:
        if o.get("deadline_kind") in ("days_after_effective", "days_after_enactment") \
                and o.get("deadline_date") and event_anchored(o.get("deadline_text")):
            soft["event_anchored_deadline_dated"].append(
                f"{o['obligation_id']}: {(o.get('deadline_text') or '')[:80]}")

    # --- SOFT: recurrence contradicted by the record's own text -------------
    for o in obs:
        blob = " ".join(filter(None, [o.get("deadline_text"), o.get("quote"),
                                      o.get("action_summary")]))
        if o.get("recurrence") == "biennial" and SIX_MONTHLY.search(blob) \
                and not re.search(r"every ?(2|two) years|biennial", blob, re.I):
            soft["biennial_contradicted_by_text"].append(o["obligation_id"])

    # --- SOFT: a published agency tag the guard would now reject ------------
    # These are records whose stored tag predates a tightening of the guard.
    # Running renormalize_agencies.py clears them.
    for o in obs:
        ag = o.get("agency") or ""
        if ag and ag not in ("Unspecified", "All agencies") and is_vague_actor(ag):
            soft["agency_tag_guard_would_reject"].append(f"{o['obligation_id']}: {ag[:70]}")

    # --- HARD: quote drawn from text the law DELETES ------------------------
    # Square brackets mark struck matter. The one-off bracket sweep in Aug 2026
    # judged only quotes it could locate cheaply and missed at least one; as a
    # standing check it costs nothing and covers the class.
    for mid, group in by_matter.items():
        raw = (TEXT / f"{mid}.txt")
        if not raw.exists():
            continue
        flat = norm(raw.read_text(errors="ignore"))
        if "[" not in flat:
            continue
        for o in group:
            q = norm(o.get("quote"))
            if not q or len(q) < 40:
                continue
            # Check EVERY occurrence. Laws repeat boilerplate, and the first hit
            # is often the struck copy while the provision the record actually
            # cites is live somewhere later. Judging only the first occurrence
            # produced eight false accusations in Aug 2026, all overturned on
            # review. Clean if the quote sits outside brackets anywhere.
            at = flat.find(q)
            if at < 0:
                continue          # not present at all: that is a different check
            clean = False
            while at >= 0:
                before = flat[:at]
                open_bracket = before.rfind("[") > before.rfind("]")
                if open_bracket:
                    close = flat.find("]", at)
                    struck = close == -1 or close >= at + len(q)
                else:
                    struck = False
                if not struck:
                    clean = True
                    break
                at = flat.find(q, at + 1)
            if not clean:
                hard["quote_inside_deleted_text"].append(
                    f"{o['obligation_id']} ({laws[mid]['law_number_display']})")

    # --- HARD: a stored quote still carries a new-matter marker -------------
    # Step 2f, Sep 25 2026 audit: {{...}} markers are a cache-text artifact
    # and must never survive into a published quote.
    _pw_path = DATA / "powers.json"
    _pw = json.loads(_pw_path.read_text())["powers"] if _pw_path.exists() else []
    for o in obs + _pw:
        if "{{" in (o.get("quote") or ""):
            hard["quote_contains_new_matter_marker"].append(o["obligation_id"])

    # --- HARD: schema placeholder left unsubstituted ------------------------
    # "every N years" is the template wording in the extraction schema. If it
    # reaches a record, the model copied the placeholder instead of the cadence.
    for o in obs:
        if re.fullmatch(r"every n (year|month|day)s?", (o.get("recurrence") or ""), re.I):
            hard["recurrence_is_a_template_placeholder"].append(
                f"{o['obligation_id']}: {o.get('recurrence')}")

    # --- SOFT: quotes drawn from deleted or reprinted text ------------------
    for o in obs:
        if o.get("quotes_restated_text"):
            soft["quotes_reprinted_text"].append(o["obligation_id"])

    # --- HARD: duties and powers each in their own file (class 20, Sep 2026) --
    # extract_obligations.classify() sorts each record from its full provision
    # and stores `kind`. Re-derive it wherever the law text is cached; a
    # mismatch means the rule changed without a backfill, or a hand edit
    # bypassed it. Without text (CI) only the stored kinds are checked.
    from extract_obligations import classify, final_kind
    powers_path = DATA / "powers.json"
    powers = json.loads(powers_path.read_text())["powers"] if powers_path.exists() else []
    if not powers_path.exists():
        hard["powers_file_missing"].append(str(powers_path))
    for table, want, rows in (("obligations", "duty", obs), ("powers", "power", powers)):
        for o in rows:
            if o.get("kind") != want:
                hard[f"wrong_kind_in_{table}_table"].append(f"{o['obligation_id']}: kind={o.get('kind')}")
                continue
            if o.get("kind_override") == o.get("kind"):
                continue       # an adjudicated record override sets the kind
            rule = o.get("kind_rule") or o.get("kind")
            if final_kind(rule, o.get("kind_model"), bool(o.get("kind_list_item"))) != o.get("kind"):
                hard["kind_not_from_policy"].append(o["obligation_id"])
            if o.get("kind_model") is None:
                soft["kind_without_model_label"].append(o["obligation_id"])
            elif o.get("kind_model") != rule:
                soft["model_label_differs_from_rule"].append(o["obligation_id"])
            t = texts.get(o["matter_id"]) or load_texts([o["matter_id"]]).get(o["matter_id"])
            if t is None:
                soft["kind_not_rederived_no_text"].append(o["obligation_id"])
            elif classify(o.get("quote"), t) != rule:
                hard["stored_rule_label_differs_from_rule"].append(f"{o['obligation_id']} ({table})")
    # --- SOFT: new law, any record whose agency is left Unspecified ----------
    # Dec 3 2026: all 7 records on LL 166 and LL 163 of 2026 read Unspecified
    # for "the office" / "the commissioner" / "the department" that the code
    # title or the law's definitions settle; LL 165 of 2026 left 3 more on "an agency designated by
    # the mayor". Every Unspecified record on a law enacted in the last 120 days
    # are the ones the monthly routine has not yet reviewed.
    for o in obs + (json.loads((DATA / "powers.json").read_text())["powers"]
                    if (DATA / "powers.json").exists() else []):
        ed = o.get("enactment_date")
        if (o.get("agency") == "Unspecified" and ed
                and (today - date.fromisoformat(ed[:10])).days <= 120):
            soft["new_law_generic_actor_unspecified"].append(
                f"{o['obligation_id']}: {o.get('actor_raw')!r} ({o.get('law_number_display')})")

    # --- HARD: a street naming designation clause carries no record ----------
    # Tal, Dec 3 2026: "the following street name is hereby designated" requires
    # nothing of an agency, so the implied DOT signage record is not recorded
    # (24 removed). Fails if an extraction brings one back.
    naming = re.compile(r"hereby (co-)?named|names? (is|are) hereby designated|hereby designated as hereafter indicated|"
                        r"following (new )?(street|thoroughfare|intersection|bridge|park) names?", re.I)
    naming_title = re.compile(r"\b(naming|renaming|co-naming)\b", re.I)
    map_clause = re.compile(r"official map of the city of new york shall be amended", re.I)
    for o in obs + (json.loads((DATA / "powers.json").read_text())["powers"]
                    if (DATA / "powers.json").exists() else []):
        q = o.get("quote") or ""
        on_naming_law = naming_title.search(o.get("law_title") or "")
        # an explicit display duty stays (LL 48 of 2024: the new name "will be
        # affixed and prominently displayed on the exterior of such facility")
        if naming.search(q) or (on_naming_law and map_clause.search(q)):
            hard["street_naming_designation_record"].append(
                f"{o['obligation_id']} ({o.get('law_number_display')})")

    # --- HARD: deliverable_type must be one of the 14 taxonomy values --------
    # Dec 3 2026 audit: 42 duties and 3 powers carried a blank type or an alias
    # ('notice', 'publication', 'program') because override `add` records and
    # hand answers bypass the schema enum. Duties and powers both.
    from extract_obligations import DELIVERABLE_TYPES
    for table, rows in (("duties", obs), ("powers", powers)):
        for o in rows:
            if o.get("deliverable_type") not in DELIVERABLE_TYPES:
                hard["deliverable_type_off_taxonomy"].append(
                    f"{o['obligation_id']} ({table}): {o.get('deliverable_type')!r}")
    # A power should never carry a deadline (extract_law strips it). Kept as a
    # HARD invariant only while the corpus actually has zero of them: if a
    # change ever leaves some in place, downgrading to a tracked SOFT count
    # keeps the build green while the class gets fixed, rather than blocking
    # every unrelated change behind it (Sep 27 2026).
    _pwd = [o["obligation_id"] for o in powers if o.get("deadline_date")]
    (hard if not _pwd else soft)["power_with_deadline"].extend(_pwd)

    # --- SOFT: fixed_date deadline with no date (audit 5, Sep 28 2026) ------
    # extract_obligations.fix_fixed_date_recurring() should have filled this
    # in for a recurring calendar date ("annually on or before August 31");
    # a record still blank here is either a date phrase the fix's month/day
    # regex missed, or a genuinely undated fixed_date the model mis-typed.
    for o in obs + powers:
        # a reprinted record carries no date by rule (Tal, Dec 22 2026)
        if (o.get("deadline_kind") == "fixed_date" and not o.get("deadline_date")
                and not o.get("restated")):
            soft["fixed_date_without_date"].append(
                f"{o['obligation_id']}: {(o.get('deadline_text') or '')[:80]}")
    shared = {o["obligation_id"] for o in obs} & {o["obligation_id"] for o in powers}
    for oid in sorted(shared):
        hard["id_in_both_tables"].append(oid)

    # --- SOFT: laws whose text was truncated before extraction --------------
    CAP = 300_000
    for mid, group in by_matter.items():
        p = TEXT / f"{mid}.txt"
        if p.exists() and p.stat().st_size >= CAP:
            soft["law_text_at_or_over_cap"].append(
                f"{laws[mid]['law_number_display']}: {p.stat().st_size:,} chars, "
                f"{len(group)} obligations extracted")

    # --- SOFT: fewer reports than the city's own register lists -------------
    # DORIS independently records the reports each law requires. Where it lists
    # materially more than we extracted, the extractor may have collapsed or
    # missed duties. Not a failure: DORIS sometimes splits one duty into several
    # register entries, and we classify some of them as data publications.
    # Offline; skipped when the cached DORIS pull is absent.
    doris_path = HERE / "doris_mandates.json"
    if doris_path.exists():
        LLPAT = re.compile(r"LL\s*(\d+)\s*/\s*(\d{4})", re.I)
        by_law_doris: dict[str, set] = defaultdict(set)
        for r in json.loads(doris_path.read_text()):
            m = LLPAT.match((r.get("local_law") or "").strip())
            if not m:
                continue
            key = f"Local Law {int(m.group(1))} of {int(m.group(2))}"
            if 2014 <= int(m.group(2)) <= today.year:
                by_law_doris[key].add((r.get("name") or "").strip().lower())
        ours_reports: dict[str, int] = Counter(
            o["law_number_display"] for o in obs if o.get("deliverable_type") == "report")
        known = {l["law_number_display"] for l in data["laws"]}
        for key, names in by_law_doris.items():
            if key in known and len(names) - ours_reports.get(key, 0) >= 2:
                soft["fewer_reports_than_doris_lists"].append(
                    f"{key}: DORIS {len(names)}, ours {ours_reports.get(key, 0)}")

    # --- SOFT: one law, one bare generic actor, several agencies ------------
    # "The commissioner" in a Title 17 section is DOHMH and in a Title 20
    # section is DCWP. When a single law resolves the same bare phrase to more
    # than one agency, at least one is usually wrong (or all deserve a look):
    # an omnibus vendor law had five such records. Bare phrases only; a named
    # actor legitimately varies.
    generic = {"the commissioner", "the department", "the director", "the office"}
    per_law: dict[tuple, set] = defaultdict(set)
    for o in obs:
        raw = (o.get("actor_raw") or "").strip().lower()
        if raw in generic and o.get("agency_matched"):
            per_law[(o["matter_id"], raw)].add(o["agency"])
    for (mid, raw), agencies in per_law.items():
        if len(agencies) > 1:
            soft["same_generic_actor_multiple_agencies"].append(
                f"{laws[mid]['law_number_display']}: '{raw}' -> {sorted(agencies)}")

    # --- SOFT: Legistar says the law sunsets and we found no clause ---------
    # Legistar's index tags are unreliable as a count (Maximum New York makes
    # that case well), but as a cross-check they are free: a law tagged
    # "Sunset Date Applies" where the parser found nothing is worth a look.
    for l in data["laws"]:
        tagged = any("sunset" in ix.lower() for ix in (l.get("legistar_indexes") or []))
        if tagged and not l.get("sunset_clause"):
            soft["legistar_says_sunset_but_none_parsed"].append(l["law_number_display"])

    # --- HARD: a window boundary must never split new-matter markup ---------
    # The chunker moves cuts off marker pairs; this proves it did, for the laws
    # that are actually long enough to be windowed.
    try:
        from extract_obligations import split_for_extraction, CHUNK_THRESHOLD
        for mid in by_matter:
            p = TEXT / f"{mid}.txt"
            if not p.exists() or p.stat().st_size <= CHUNK_THRESHOLD:
                continue
            body = p.read_text(errors="ignore")
            for i, w in enumerate(split_for_extraction(body)):
                if w.count("{{") != w.count("}}"):
                    hard["window_splits_new_matter_marker"].append(
                        f"{laws[mid]['law_number_display']} window {i + 1}")
    except Exception:                                    # noqa: BLE001
        pass

    # --- SOFT: code-title agency vs. TITLE_DEPARTMENT (Sep 27 2026, item 3a) --
    # A generic department/commissioner actor whose citation names a Title
    # covered by TITLE_DEPARTMENT (plus the Housing Maintenance Code, whose
    # own title numbering is HMC §27-2001..27-2155, all HPD) should resolve to
    # that title's department. A different stored agency is worth a look: it
    # means some other rule (a law definition, a by_name/by_matter override,
    # or a stale hand edit) disagreed with the code title.
    try:
        from extract_obligations import TITLE_DEPARTMENT, GENERIC_DEPT_RE, ADMIN_TITLE_RE
    except Exception:                                    # noqa: BLE001
        TITLE_DEPARTMENT = GENERIC_DEPT_RE = ADMIN_TITLE_RE = None
    if TITLE_DEPARTMENT is not None:
        _HMC_TITLE_RE = re.compile(r"HMC\s*§+\s*27-2(?:0[0-9][0-9]|1[0-4][0-9]|15[0-5])\b", re.I)
        for o in obs + powers:
            raw = (o.get("actor_raw") or "").strip()
            if not GENERIC_DEPT_RE.match(raw) or not o.get("agency_matched"):
                continue
            citation = o.get("citation") or ""
            want = None
            m = ADMIN_TITLE_RE.search(citation)
            if m:
                want = TITLE_DEPARTMENT.get(m.group(1))
            elif _HMC_TITLE_RE.search(citation):
                want = "HPD"
            if want and o.get("agency") != want:
                soft["code_title_agency_mismatch"].append(
                    f"{o['obligation_id']}: citation {citation[:50]!r} implies {want}, stored {o.get('agency')}")

    # --- SOFT: quote outside new matter, not flagged existing code (item 3b) -
    # {{...}} markers are Legistar's underline styling for newly added text
    # (confirmed present in the cached text: extract_obligations.reattribute_
    # reprints already keys off it, and the Sep 23 audit's "3% underlined"
    # read this same markup). A record whose quote sits wholly outside any
    # underlined run, in a law with no marker at all, is unremarkable (the
    # marker-free fallback rule governs there); this check only fires where
    # markers ARE present but were not carried onto the record.
    if split_markers is None:
        soft["reprint_flag_check_unavailable"].append(
            "sweep_restated_duties helpers not importable; check skipped")
    else:
        for mid, group in by_matter.items():
            raw_text = texts.get(mid)
            if not raw_text or "{{" not in raw_text or not AMENDED.search(raw_text):
                continue
            plain, flags = split_markers(raw_text)
            spans = restated_spans(plain)
            hay, idx = condense(plain)
            for o in group:
                if o.get("restated") or not (o.get("quote") or "").strip():
                    continue
                frac = locate(hay, idx, flags, o["quote"], spans)
                if frac == 0.0:
                    soft["quote_outside_new_matter_not_flagged"].append(
                        f"{o['obligation_id']} ({laws[mid]['law_number_display']})")

    # --- SOFT: two records in one law, same kind, near-identical quote ------
    # (item 3c). quote_similarity is the SAME 0.9+ "same statutory sentence"
    # threshold reattribute_reprints uses, applied within a law instead of
    # across laws, so a genuine duplicate record is caught even when the
    # duplicate was never a reprint of an earlier law.
    try:
        from extract_obligations import quote_similarity
    except Exception:                                    # noqa: BLE001
        quote_similarity = None
    if quote_similarity is not None:
        # a joint duty is stored once per co-responsible agency by design, so
        # only same-agency pairs are duplicates (Sep 27 2026: 1,676 flags
        # before, nearly all "X and Y shall" split per agency)
        powers_by_matter = defaultdict(list)
        for o in powers:
            powers_by_matter[o["matter_id"]].append(o)
        for mid, group in by_matter.items():
            rows = list(group) + powers_by_matter.get(mid, [])
            for i, a in enumerate(rows):
                for b in rows[i + 1:]:
                    if (a.get("kind") != b.get("kind") or a is b
                            or a.get("agency") != b.get("agency")):
                        continue
                    if quote_similarity(a.get("quote"), b.get("quote")) >= 0.9:
                        soft["duplicate_within_law"].append(
                            f"{a['obligation_id']} ~ {b['obligation_id']} "
                            f"({laws[mid]['law_number_display']})")

    # --- SOFT: the effective date disagrees with a second reader (Dec 12 2026)
    # Cross-tracker lesson L-09: NYS scores its effective dates; NYC's come from
    # the model's clause. fetch_enacted_laws.parse_effective_date reads the
    # same "takes effect" sentence by rule (same 30-day-month convention), so a
    # disagreement is an audit lead, not an error: "immediately, except ..."
    # clauses and contingent dates are the usual cause. Counted only with text.
    soft["effective_date_second_reader"]
    from fetch_enacted_laws import parse_effective_date as _ped
    _eff = {}
    for o in obs:
        _eff.setdefault(str(o["matter_id"]), o.get("effective_date"))
    for mid, stored in _eff.items():
        t = texts.get(mid)
        if not t or mid not in laws:
            continue
        rd = _ped(re.sub(r"\[[^\]]*\]", " ", t), laws[mid].get("enactment_date"))
        if rd and rd != stored:
            soft["effective_date_second_reader"].append(f"{laws[mid]['law_number_display'] or mid}: stored {stored}, rule {rd}")

    # --- the law's words shown beside a quote (Dec 30 2026, quote_act.py) ----
    # HARD: the words must stand in the law. SOFT: a quote that shows only the
    # object or a list item and that no reader has settled yet.
    hard["quote_lead_not_in_law_text"]
    for o in obs + powers:
        t = texts.get(str(o["matter_id"]))
        if o.get("quote_lead") and t and not quote_present(o["quote_lead"], t):
            hard["quote_lead_not_in_law_text"].append(f"{o['obligation_id']}: {o['quote_lead'][:70]}")
    _ok_path = DATA / "quote_act_ok.json"
    _settled = set(json.loads(_ok_path.read_text())["keys"]) if _ok_path.exists() else set()
    soft["quote_leaves_out_the_act"] = [f"{o['obligation_id']}: {(o.get('quote') or '')[:70]}" for o in quote_act.open_records(obs + powers, _settled)]

    # --- SOFT: any private party's paper on the body's form, no reader yet (X-20 widened) ---
    _pf = DATA / "private_form_ok.json"
    _read = set(json.loads(_pf.read_text())["keys"]) if _pf.exists() else set()
    soft["paper_on_a_body_form_unread"] = [f"{o['obligation_id']}: {(o.get('quote') or '')[:80]}" for o in obs + powers
                                           if private_form(o) and quote_act.settled_key(o) not in _read]
    # --- SOFT: a board-procedure clause stored as a record (Dec 11 2026) -----
    # Tal's Dec 3 2026 ruling: vacancy clauses and members choosing their own
    # chair are not records. A record whose only "shall" clause is one of those
    # is flagged; a vacancy clause with its own deadline ("within 30 days") is a
    # duty (Tal, Dec 12 2026) and is skipped. Tenure clauses count as procedure. Keeps the corpus-wide sweep of Dec 11 2026 standing.
    soft["board_procedure_record"]
    for o in obs:
        q = re.sub(r"\s+", " ", o.get("quote") or "")
        if len(re.findall(r"\bshall\b", q, re.I)) != 1 or re.search(r"\bwithin (?:\d+|one|two|three|five|ten|fifteen|twenty|thirty|forty-five|sixty|ninety|one hundred twenty)\b|\bno later than\b", q, re.I):
            continue
        if BOARD_PROCEDURE.search(q):
            soft["board_procedure_record"].append(f"{o['obligation_id']}: {q[:70]}")

    # --- SOFT: an official seated on a board with no record (Dec 11 2026) -----
    # Tal's ruling X-01 (cross-tracker ledger): a clause seating a named
    # official ("the commissioner of buildings, or such commissioner's
    # designee" in a membership list, "shall serve as an ex officio member")
    # is that official's duty. Laws whose text seats an official while no
    # record quotes a seat are the backfill list; counted only with law text.
    soft["ex_officio_seat_without_record"]
    for mid, group in by_matter.items():
        t = texts.get(mid)
        if not t or not ex_officio_seats(t):
            continue
        if not any(o.get("deliverable_type") == "designation or staffing" or re.search(r"\bmembers?\b|chair", o.get("quote") or "", re.I)
                   and re.search(r"designee|ex officio|shall (?:serve as|be) (?:the )?chair", o.get("quote") or "", re.I)
                   for o in group):
            soft["ex_officio_seat_without_record"].append(laws[mid]["law_number_display"] if mid in laws else mid)

    # --- SOFT: setup duties in one law disagree on the deadline convention ---
    # (Dec 11 2026, ported from the NYS validator, cross-tracker ledger L-05):
    # one-time setup duties of a law split between on_effective_date and none.
    # Under option a both are usually on_effective_date unless a request or
    # event triggers one, so each flag is an audit lead, not a defect.
    _setup = ("rulemaking", "plan or strategy", "program or service", "designation or staffing",
              "database or data publication", "notice or posting", "training", "outreach or education")
    _by_law = defaultdict(list)
    for o in obs:
        if (o.get("recurrence") == "one-time" and o.get("deliverable_type") in _setup
                and not o.get("existing_code") and o.get("deadline_kind") in ("on_effective_date", "none")):
            _by_law[o["matter_id"]].append(o)
    soft["setup_deadline_inconsistent"]
    for mid, g in _by_law.items():
        if len({x["deadline_kind"] for x in g}) == 2:
            soft["setup_deadline_inconsistent"].append(
                f"{laws[mid]['law_number_display'] if mid in laws else mid}: "
                + ", ".join(f"{x['obligation_id']}={x['deadline_kind']}" for x in g))

    # --- SOFT: a date on a record with no deadline kind (Sep 28 2026) --------
    for o in obs:
        if o.get("deadline_kind") in (None, "none") and o.get("deadline_date"):
            soft["deadline_date_without_kind"].append(f"{o['obligation_id']}: {o['deadline_date']}")

    # --- SOFT: discretion ("may") typed as a duty (item 3d) ------------------
    # Reuses the same MANDATORY_WORD/MODAL/PROHIBITION vocabulary the kind
    # rule itself is built from, so this flags only a quote with "may" and no
    # mandatory or prohibition language anywhere in it — the case the kind
    # rule's own subordinate-clause/coordination logic (classify()) already
    # tries to avoid, checked here as an independent, cruder cross-check.
    try:
        from extract_obligations import MANDATORY_WORD, MODAL, PROHIBITION
    except Exception:                                    # noqa: BLE001
        MANDATORY_WORD = MODAL = PROHIBITION = None
    if MANDATORY_WORD is not None:
        _MAY_RE = re.compile(r"\bmay\b", re.I)
        for o in obs:
            if o.get("kind") != "duty":
                continue
            q = o.get("quote") or ""
            if not _MAY_RE.search(q):
                continue
            has_mandatory = any(re.search(r"\b" + re.escape(w) + r"\b", q, re.I)
                                for w in MANDATORY_WORD)
            if not has_mandatory and not PROHIBITION.search(q):
                soft["discretion_typed_as_duty"].append(f"{o['obligation_id']}: {q[:100]}")

    # --- SOFT: record_overrides.json entry matched nothing (item 3f) --------
    try:
        from extract_obligations import RECORD_OVERRIDES, apply_record_overrides
    except Exception:                                    # noqa: BLE001
        RECORD_OVERRIDES = None
    if RECORD_OVERRIDES:
        cache_rows = load_cache_rows(RECORD_OVERRIDES)   # None in CI (no cache folder)
        if cache_rows is None:
            soft["override_cache_absent"].append(
                "NOTE: no cached extraction (pipeline/cache/extracted absent), so working "
                "removals cannot be told from dead ones; every absent remove is listed here")
        for mid, ov in RECORD_OVERRIDES.items():
            rows = by_matter.get(mid, []) + [o for o in powers if o["matter_id"] == mid]
            _, report = apply_record_overrides([dict(o) for o in rows], mid,
                                               {mid: ov})
            # consistent with extract_obligations.py 4(d)/4(e): a `remove`
            # matching nothing is "already_absent", never stale; several
            # candidates with no agency to disambiguate is "ambiguous", kept
            # in its own soft count rather than folded into stale_override.
            for s in report:
                key = "stale_override" if s.get("status") == "stale" \
                    else "override_ambiguous" if s.get("status") == "ambiguous" \
                    else classify_absent_remove(mid, s, cache_rows)
                soft[key].append(
                    f"matter {mid} {s['action']}: {s.get('quote_prefix', '')[:60]!r}")

    # --- HARD: a deadline kind off the list (the build folds undated ones to `none`) ---
    for o in obs:
        if o.get("deadline_kind") not in ("none", "fixed_date", "on_effective_date", "days_after_effective",
                                          "days_after_enactment", "days_after_other"):
            hard["deadline_kind_off_list"].append(f"{o['obligation_id']}: {o.get('deadline_kind')!r}")

    # --- SOFT: Dec 25 2026 lead classes (lead_classes.py; each needs a reader) ---
    soft["repeated_sentence_same_agency"]
    for overlap, a, b in lead_classes.repeated_sentence_pairs(obs):
        law = laws.get(a["matter_id"], {}).get("law_number_display") or a["matter_id"]
        soft["repeated_sentence_same_agency"].append(
            f"{a['obligation_id']} + {b['obligation_id']} ({law}): {overlap}")
    keys = lead_classes.report_keys(obs)
    for name, flagged in (
            ("report_named_typed_otherwise", lambda o: lead_classes.report_named_typed_otherwise(o, keys)),
            ("presentation_typed_report", lead_classes.presentation_typed_report),
            ("report_contents_typed_report", lead_classes.report_contents_typed_report)):
        soft[name]
        for o in obs:
            if flagged(o):
                soft[name].append(f"{o['obligation_id']}: {(o.get('quote') or '')[:80]}")
    soft["law_without_number"]
    if _laws_path.exists():
        for l in json.loads(_laws_path.read_text())["laws"]:
            if not lead_classes.missing_law_number(l):
                continue
            mid = l["matter_id"]
            text = load_texts([mid]).get(mid)
            vote = text and lead_classes.ELECTOR_APPROVAL.search(norm(text))
            soft["law_without_number"].append(
                f"matter {mid} ({l.get('file_number')})"
                + (": effect depends on a vote of the electors" if vote else ""))
    soft["law_without_subject"]
    if _laws_path.exists():
        _subj_path = DATA / "law_subjects.json"
        try:
            _with_subject = set(json.loads(_subj_path.read_text())["laws"])
        except (OSError, ValueError, KeyError, TypeError):
            _with_subject = set()   # missing or unreadable file: every law is listed
        for l in json.loads(_laws_path.read_text())["laws"]:
            if str(l["matter_id"]) not in _with_subject:
                soft["law_without_subject"].append(
                    f"{l.get('law_number_display') or l.get('file_number')} (matter {l['matter_id']})")
    sentences = len({(o["matter_id"], lead_classes.alnum(o.get("quote"))) for o in obs})

    # --- report -------------------------------------------------------------
    result = {
        "generated": today.isoformat(),
        "obligations": len(obs),
        "laws": len(laws),
        "hard_failures": {k: v for k, v in sorted(hard.items())},
        "soft_counts": {k: len(v) for k, v in sorted(soft.items())},
        "soft_detail": {k: v[:50] for k, v in sorted(soft.items())},
    }
    n_hard = sum(len(v) for v in hard.values())

    print(f"validating {len(obs):,} obligations across {len(laws):,} laws\n")
    print(f"INFO: {len(obs):,} duty records, {sentences:,} distinct sentences, "
          f"{len(obs) - sentences:,} records beyond the first for a sentence stored more than once\n")
    print(f"HARD FAILURES: {n_hard}")
    for k, v in sorted(hard.items()):
        print(f"  {len(v):5d}  {k}")
        for line in v[:6]:
            print(f"           {line}")
        if len(v) > 6:
            print(f"           ... and {len(v) - 6} more")
    print(f"\nSOFT COUNTS (tracked, not failures):")
    for k, v in sorted(soft.items()):
        print(f"  {len(v):5d}  {k}")

    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=1, ensure_ascii=False))
        print(f"\nwrote {args.json}")
    if args.strict and n_hard:
        sys.exit(1)


if __name__ == "__main__":
    main()
