#!/usr/bin/env python3
"""
NYC Legislation Implementation Tracker — Step 2: extract agency obligations.

For every law in data/laws.json (text cached by fetch_enacted_laws.py), asks
Claude to list each concrete action the law requires of a NYC government
entity: who must act, what they must produce, by when, and the exact statutory
language imposing the duty.

Safeguards:
  - Every quoted passage is mechanically verified as a substring of the source
    text (whitespace/punctuation-normalized). Unverified quotes are flagged and
    the law is retried once with a corrective message.
  - Deadline arithmetic happens in Python, not in the model: Claude returns
    relative components ("90 days after the effective date"), and this script
    computes absolute dates from the Legistar enactment date.
  - Agency names are normalized through data/agency_crosswalk.json (built from
    NYC Open Data t3jq-9nkf), so "DOT", "Dept of Transportation", and
    "Department of Transportation" all resolve to one canonical agency.

Outputs data/obligations.json (duties) and data/powers.json (powers, split by is_power()). Per-law raw extractions checkpoint to
cache/extracted/{matter_id}.json so interrupted runs resume for free.

Usage:
    export ANTHROPIC_API_KEY=sk-ant-...
    python3 pipeline/extract_obligations.py                    # all laws
    python3 pipeline/extract_obligations.py --limit 10         # test batch
    python3 pipeline/extract_obligations.py --matters 7681684  # specific laws
    python3 pipeline/extract_obligations.py --incremental      # skip cached
"""
from __future__ import annotations

import array, functools
import argparse
import difflib
import json
import logging
import os
import re
import sys
import time
from datetime import date, datetime, timedelta

from calendar_dates import recalendar_law
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITE_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "CNAME").is_file())  # repo root by marker, safe across folder moves
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SITE_ROOT / "pipeline"))  # claude_batch.py
from claude_batch import cached_content, run_batch, clear_state, Usage, message_text  # noqa: E402
DATA = HERE.parent / "data"
TEXT_CACHE = HERE / "cache" / "text"
EXTRACT_CACHE = HERE / "cache" / "extracted"
LAWS_JSON = DATA / "laws.json"
CROSSWALK_JSON = DATA / "agency_crosswalk.json"
OUT_JSON = DATA / "obligations.json"
POWERS_JSON = DATA / "powers.json"
BATCH_STATE_NEW = HERE / "batch_state_new.json"          # extract_obligations.py (new laws)
BATCH_STATE_REEXTRACT = HERE / "batch_state_reextract.json"  # reextract_queued.py
# Repo-root pipeline/, shared with the fiscal tracker's own routine (keys
# per tracker: "fiscal", "obligations"), not LIT/pipeline/ (Sep 28 2026).
MAX_REFRESH_PATH = SITE_ROOT / "pipeline" / "max_refresh.json"


def load_max_refresh() -> dict:
    return json.loads(MAX_REFRESH_PATH.read_text()) if MAX_REFRESH_PATH.exists() else {}


def gate_done_ids(marker: dict, tracker: str) -> set[str]:
    """Ids the Max-plan routine already finished for THIS calendar month.
    A marker from a prior month never gates anything (a new month always
    needs its own extraction, on Max or as the API fallback)."""
    if marker.get("month") != date.today().strftime("%Y-%m"):
        return set()
    return set(marker.get(tracker, {}).get("done", []))


def validate_against_schema(value, schema: dict) -> bool:
    """Minimal JSON Schema check covering the features OBLIGATIONS_SCHEMA
    uses (required, enum, type, additionalProperties, items, anyOf/nullable);
    jsonschema is not a project dependency (requirements.txt), so this is
    hand-written rather than adding one for a single caller."""
    if "anyOf" in schema:
        return any(validate_against_schema(value, s) for s in schema["anyOf"])
    t = schema.get("type")
    if t == "object":
        if not isinstance(value, dict):
            return False
        for k in schema.get("required", []):
            if k not in value:
                return False
        if schema.get("additionalProperties") is False:
            if set(value) - set(schema.get("properties", {})):
                return False
        for k, v in value.items():
            sub = schema.get("properties", {}).get(k)
            if sub is not None and not validate_against_schema(v, sub):
                return False
        return True
    if t == "array":
        if not isinstance(value, list):
            return False
        items_schema = schema.get("items")
        return items_schema is None or all(validate_against_schema(v, items_schema) for v in value)
    if t == "string":
        if not isinstance(value, str):
            return False
        return "enum" not in schema or value in schema["enum"]
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "null":
        return value is None
    return True  # no "type" declared: permissive


def emit_packets(d: Path, todo: list[tuple[dict, str]],
                 fixed_prompt: str | None = None, render=None,
                 schema: dict | None = None) -> None:
    """One prompt file per law (one per WINDOW for a long law), for the
    Max-plan routine to run itself: no Anthropic key, no call. Shared by
    extract_obligations.py's own laws and reextract_queued.py's queued laws,
    so both write the SAME packet/manifest shape --ingest reads.
    `fixed_prompt` and `render` default to the Council wording; the NYS
    tracker (nys_legislation_trackers/pipeline/extract_duties.py) passes its
    own instead of forking this function (Oct 7 2026)."""
    fixed_prompt = _FIXED_PROMPT if fixed_prompt is None else fixed_prompt
    render = render or render_variable_prompt
    schema = schema or OBLIGATIONS_SCHEMA
    manifest = {}
    for law, text in todo:
        mid = law["matter_id"]
        windows = split_for_extraction(text)
        manifest[mid] = {"windows": len(windows)}
        for wi, window in enumerate(windows, 1):
            variable_prompt = render(law, window)
            name = f"{mid}__w{wi}" if len(windows) > 1 else mid
            (d / f"{name}.txt").write_text(
                fixed_prompt + variable_prompt +
                f"\n\nANSWER FORMAT: write ONLY a JSON object matching this "
                f"schema to the exact path {Path(d).resolve() / 'results' / (name + '.json')} (never any other folder):\n"
                + json.dumps(schema))
    (d / "manifest.json").write_text(json.dumps(manifest, indent=1))
    (d / "schema.json").write_text(json.dumps(schema, indent=1))
    log.info(f"wrote {len(todo)} packets ({sum(m['windows'] for m in manifest.values())} "
             f"prompt files) to {d}")


def _default_packet_writer(mid: str, res: dict) -> None:
    EXTRACT_CACHE.mkdir(parents=True, exist_ok=True)
    (EXTRACT_CACHE / f"{mid}.json").write_text(json.dumps(res, indent=1))


def ingest_packets(d: Path, todo: list[tuple[dict, str]], lookup: dict,
                   agencies_by_canon: dict, model: str,
                   writer=None, prepare=None, schema: dict | None = None) -> tuple[list[str], list[str]]:
    """Validates and finalizes each law's packet result(s) the SAME way a
    synchronous or batch call is finalized (finalize_extraction /
    merge_window_finalized; no second copy). By default writes
    cache/extracted/<id>.json exactly as extract_obligations.py's own run
    does; reextract_queued.py passes `writer=write_result` instead, so a
    packet-ingested RE-extraction goes through the SAME guard_reextraction +
    truncated-flag handling the sync/batch re-extraction path uses (review,
    Sep 28 2026: this used to write the cache file directly, skipping both).
    `prepare(law, raw)`, when given, edits a validated raw result in place
    after the offset conversion (the NYS tracker replaces the model's
    effective clause with its deterministic parse). Returns (done, left)
    matter ids."""
    writer = writer or _default_packet_writer
    manifest = json.loads((d / "manifest.json").read_text())
    by_mid = {law["matter_id"]: (law, text) for law, text in todo}
    done, left = [], []
    for mid, info in manifest.items():
        if mid not in by_mid:
            continue
        law, text = by_mid[mid]
        n = info.get("windows", 1)
        windows = split_for_extraction(text) if n > 1 else [text]
        subs, ok = [], True
        for wi in range(1, n + 1):
            name = f"{mid}__w{wi}" if n > 1 else mid
            rp = d / "results" / f"{name}.json"
            if not rp.exists():
                ok = False
                break
            try:
                raw = json.loads(rp.read_text())
            except json.JSONDecodeError:
                ok = False
                break
            if not validate_against_schema(raw, schema or OBLIGATIONS_SCHEMA):
                ok = False
                break
            # Same conversion _parse_obligations_message() runs on a sync or
            # batch response: {"amount", "unit"} -> "offset_days", in place,
            # BEFORE finalize_extraction (which reads offset_days, not the
            # raw offset). Skipping this left a stray "offset" key and no
            # date on every ingested deadline (review, Sep 28 2026).
            _offset_to_days(raw.get("effective_clause"))
            for o in raw.get("obligations", []):
                _offset_to_days(o.get("deadline"))
            if prepare:
                prepare(law, raw)
            window_text = windows[wi - 1]
            subs.append(finalize_extraction(raw, law, window_text, operative_text(window_text),
                                            lookup, agencies_by_canon, model))
        if not ok:
            left.append(mid)
            continue
        res = subs[0] if n == 1 else merge_window_finalized(law, text, subs)
        writer(mid, res)
        done.append(mid)
    return done, left


def update_max_refresh(tracker: str, done: list[str], left: list[str]) -> None:
    marker = load_max_refresh()
    month = date.today().strftime("%Y-%m")
    if marker.get("month") != month:
        marker = {"month": month}
    t = marker.setdefault(tracker, {"done": [], "left": []})
    t["done"] = sorted(set(t.get("done", [])) | set(done))
    t["left"] = sorted((set(t.get("left", [])) | set(left)) - set(done))
    MAX_REFRESH_PATH.write_text(json.dumps(marker, indent=1))


DEFAULT_MODEL = "claude-sonnet-5"   # Tal, Sep 26 2026, after the pilot-2 blind A/B

DELIVERABLE_TYPES = [
    "rulemaking", "report", "study or audit", "plan or strategy",
    "program or service", "database or data publication",
    "signage or installation", "outreach or education", "training",
    "enforcement or inspection", "monitoring or testing",
    "notice or posting", "designation or staffing", "other",
]

# Aliases that reach a record through paths the schema enum does not guard (an
# override `add` or `set`, a hand-written packet answer). Dec 3 2026: 'notice',
# 'publication' and 'program' sat on 5 records, and 38 override adds carried no
# type at all. Unknown non-empty values fall to "other", the same default
# finalize_extraction uses; a missing type stays missing so the validator's
# deliverable_type_off_taxonomy check catches it.
DELIVERABLE_TYPE_ALIASES = {
    "notice": "notice or posting", "notices": "notice or posting", "posting": "notice or posting",
    "publication": "database or data publication", "data publication": "database or data publication",
    "database": "database or data publication",
    "program": "program or service", "service": "program or service", "programs": "program or service",
    "study": "study or audit", "audit": "study or audit",
    "plan": "plan or strategy", "strategy": "plan or strategy",
    "signage": "signage or installation", "installation": "signage or installation",
    "outreach": "outreach or education", "education": "outreach or education",
    "enforcement": "enforcement or inspection", "inspection": "enforcement or inspection",
    "monitoring": "monitoring or testing", "testing": "monitoring or testing",
    "designation": "designation or staffing", "staffing": "designation or staffing",
    "reports": "report", "rules": "rulemaking", "rule": "rulemaking",
}


def normalize_deliverable_type(v):
    """Taxonomy value for v: exact match, alias, else "other"; None/blank stays None."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    k = str(v).strip().lower()
    if k in DELIVERABLE_TYPES:
        return k
    return DELIVERABLE_TYPE_ALIASES.get(k, "other")


# Duty / power / neither, as the model is asked to judge it. The same wording
# the blind reviewers applied in the Sep 2026 audit (methodology page).
KIND_DEFINITIONS = """- duty: the provision REQUIRES a NYC government agency, office, board or official to do something, or to refrain from something ("shall", "must", "is required to"). A prohibition on the government actor ("no agency may purchase", "the board may not approve") is a duty. "Shall have the power and duty to" is a duty. A provision that requires anything of the government actor is a duty even if it also grants discretion ("shall inspect and may impose a fee"). A street co-naming designation ("the following street name is hereby designated") is neither: it directs no agency.
- power: the provision AUTHORIZES a NYC government agency, office, board or official to act, and it may choose not to ("may", "is authorized to", "is empowered to", "shall have the power/authority to").
- neither: a right, option, duty or prohibition of a private party ("a tenant may elect", "the owner shall post", "no person shall"), a definition, or text that neither requires nor authorizes a government actor.
Judge the provision the quote comes from: the clause it sits in (an "except that" or "provided that" clause is its own provision), its full sentence, and for a bare list item the list's lead-in. If the quote spans several sentences or clauses and any imposes a duty on a named government actor, it is a duty."""
KINDS = ["duty", "power", "neither"]
# How the code rule and the model label combine into `kind`, chosen by
# measurement against the 350 blind reviewer labels (Sep 24 2026): the model
# decides (85 of 90 on the round neither was tuned on, rule 78), except for a
# provision with no verb of its own (a list item, a report-content fragment),
# where the rule reads the lead-in ("the report shall include: ... the number
# of ...") and the model tends to call the item neither (86 of 90 with this
# exception; 327 of 350 overall, 287 of 294 high-confidence).


def final_kind(rule: str | None, model: str | None, list_item: bool = False) -> str:
    """The published kind: the model label, except the rule for a bare list item."""
    if list_item and rule in KINDS:
        return rule
    if model in KINDS:
        return model
    return rule or "duty"


RECURRENCES = [
    "one-time", "ongoing", "daily", "weekly", "monthly", "every 2 months",
    "quarterly", "three times a year", "semiannual", "annual", "biennial",
    "every 3 years", "every 4 years", "every 5 years", "every 6 years",
    "every 8 years", "every 10 years", "as-needed", "multiple schedules",
]
OFFSET_UNIT_DAYS = {"days": 1, "months": 30, "years": 365}   # first pass only: calendar_dates.recalendar_law puts months and years on the calendar after overrides (Dec 12 2026)


def _nullable(schema: dict) -> dict:
    return {"anyOf": [schema, {"type": "null"}]}


_OFFSET = _nullable({
    "type": "object",
    "properties": {"amount": {"type": "integer"},
                   "unit": {"type": "string", "enum": list(OFFSET_UNIT_DAYS)}},
    "required": ["amount", "unit"], "additionalProperties": False})

# Enforces the option lists the prompt describes. Off-list values used to reach
# the data unchecked (33 invented deadline kinds that silently lost their date,
# the "every N years" placeholder); an enum makes them impossible.
OBLIGATIONS_SCHEMA = {
    "type": "object",
    "properties": {
        "effective_clause": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["immediate", "days_after_enactment", "fixed_date", "other"]},
                "offset": _OFFSET,
                "fixed_date": _nullable({"type": "string"}),
                "text": {"type": "string"},
            },
            "required": ["kind", "offset", "fixed_date", "text"], "additionalProperties": False,
        },
        "obligations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "actor_raw": {"type": "string"},
                    "actor_resolved": {"type": "string"},
                    "actor_unit": _nullable({"type": "string"}),
                    "action_summary": {"type": "string"},
                    "deliverable_type": {"type": "string", "enum": DELIVERABLE_TYPES},
                    "citation": {"type": "string"},
                    "quote": {"type": "string"},
                    "deadline": {
                        "type": "object",
                        "properties": {
                            "kind": {"type": "string", "enum": [
                                "none", "fixed_date", "days_after_effective", "days_after_enactment",
                                "on_effective_date", "days_after_other"]},
                            "fixed_date": _nullable({"type": "string"}),
                            "offset": _OFFSET,
                            "text": _nullable({"type": "string"}),
                        },
                        "required": ["kind", "fixed_date", "offset", "text"], "additionalProperties": False,
                    },
                    "recurrence": {"type": "string", "enum": RECURRENCES},
                    "provision_kind": {"type": "string", "enum": ["duty", "power", "neither"]},
                    "affected_groups": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["actor_raw", "actor_resolved", "actor_unit", "action_summary", "deliverable_type", "provision_kind",
                             "citation", "quote", "deadline", "recurrence", "affected_groups"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["effective_clause", "obligations"], "additionalProperties": False,
}


def _offset_to_days(block: dict | None) -> None:
    """Downstream code reads offset_days; derive it here from the law's own unit."""
    if not isinstance(block, dict):
        return
    off = block.pop("offset", None)
    block["offset_days"] = (off["amount"] * OFFSET_UNIT_DAYS[off["unit"]]) if off else None

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("extract_obligations")
USAGE = Usage()  # totals across every sync + batch call this run (main() logs .line())

EXTRACTION_PROMPT = """You are analyzing the full text of an enacted New York City local law. Extract every concrete obligation the law imposes on, and every power it grants to, a NYC GOVERNMENT entity (an agency, department, office, commission, board, or officer such as "the commissioner", "the mayor", "the department", "the office"). This is for a public implementation-tracking dashboard.

Return a JSON object with this structure (the API enforces the schema; the notes below say what each field means):

{
 "effective_clause": {
   "kind": "immediate" | "days_after_enactment" | "fixed_date" | "other",
   "offset": {"amount": <integer>, "unit": "days" | "months" | "years"} or null,
   "fixed_date": "YYYY-MM-DD" or null,
   "text": "<the effective-date sentence, verbatim>"
 },
 "obligations": [
   {
     "actor_raw": "<the responsible entity exactly as the law names it, e.g. 'the department of transportation', 'the commissioner of health and mental hygiene', 'the mayor', 'a designated agency'>",
     "actor_resolved": "<the actual agency name. Laws almost always define generic references: check the definitions section ('the term department means...'), the administrative code title being amended, and 'established within the department of X' phrasing. NEVER return a bare generic like 'the department', 'the center', 'the office', 'the commission', 'the task force' - resolve it to the specific agency, or to the full name of the body the law creates (e.g. 'center for older workforce development'), or if genuinely undeterminable (e.g. 'an agency designated by the mayor') return exactly 'unspecified'>",
     "actor_unit": "<null, unless the duty-holder is an office, division, bureau, board, council, task force, working group or other body that sits inside a city agency or that a city agency convenes or staffs: then its proper name as the law writes it (e.g. 'office of labor standards', 'shelter accessibility advisory board'), and actor_resolved is that PARENT or CONVENING agency (read the establishing sentence and who appoints, chairs or staffs the body; the mayor's office when the mayor creates or appoints it and no agency is named)>",
     "action_summary": "<one plain-English sentence: what must be done. Start with a verb, e.g. 'Establish a cultural passport program encouraging visitation to participating sites in each borough.'>",
     "deliverable_type": <one of: {deliverable_types}>,
     "citation": "<where the duty lives, e.g. 'NYC Admin. Code § 20-563.2(b)' if the law adds/amends that section, else 'Section 3 of the local law'>",
     "quote": "<verbatim contiguous excerpt from the law text containing the operative language imposing this duty, 10-60 words, copied EXACTLY character-for-character including capitalization>",
     "deadline": {
       "kind": "none" | "fixed_date" | "days_after_effective" | "days_after_enactment" | "on_effective_date" | "days_after_other",
       "fixed_date": "YYYY-MM-DD" or null,
       "offset": {"amount": <integer>, "unit": "days" | "months" | "years"} or null (the number and unit exactly as the law states them),
       "text": "<the deadline phrase verbatim, e.g. 'no later than 180 days after the effective date of this local law', or null if none stated>"
     },
     "recurrence": one of {recurrences} ("semiannual" = twice a year, which Council drafting calls "biannual"; "biennial" = every two years),
     "affected_groups": ["<who benefits or is regulated, e.g. 'tenants', 'small businesses', 'older adults'>", ...],
     "provision_kind": "duty" | "power" | "neither"
   }
 ]
}

RULES:
- Include ONLY duties of NYC government entities. Obligations the law imposes on private parties (employers, landlords, businesses) are NOT obligations records — but if the law directs an agency to enforce, administer, or write rules for those private-party requirements, THOSE agency duties are included.
- Record both kinds of provision: duties the law imposes ("shall", "must", "is required to") and powers it grants ("may", "is authorized to", "shall have the power to"). Quote the sentence that actually imposes or grants it, and do not describe a power as a duty in action_summary.
- provision_kind sorts each record for the public tables, by these definitions:
{kind_definitions}
- One record per distinct duty. A recurring report is ONE record with the appropriate recurrence, not one record per year.
- A duty shared by multiple named agencies: create one record per named agency, same quote allowed.
- "Ongoing" recurrence is for continuous operational duties (maintain, enforce, operate, post and keep updated). "One-time" is for single deliverables.
- The quote must be copied character-for-character from the law text — it will be mechanically checked, and paraphrased quotes are rejected.
- deliverable_type: rulemaking = promulgating rules; report = periodic/one-time reporting to mayor/council/public; "database or data publication" includes websites, dashboards, posting datasets; "notice or posting" = required notices, translations, distributions of information; "monitoring or testing" = required sampling, testing, or ongoing measurement.
- Naming laws: a clause that designates or renames a street, thoroughfare, park, playground or facility ("the following street name is hereby designated") requires nothing of an agency. Record NO obligation for it, and no implied signage duty. Record only a sentence that itself directs an agency to act.
- {{Double braces}} mark NEW matter: text this law actually adds to the code, taken from Legistar's underline styling. When a section is introduced by "is amended to read as follows", everything OUTSIDE the braces is pre-existing law being reprinted, and you must NOT extract an obligation from it, however clearly it states a duty. Extract only duties whose operative language sits inside braces. If a law's text carries no braces at all, fall back to the amendment rule below.
- QUOTE THE LAW AS IT READS AFTER THE AMENDMENT. In an amended section, copy the text with the bracketed matter left out and the braced matter left in. Do not stitch a deleted word to its replacement: "[fourteen] {{14}} of whom" is quoted as "14 of whom", never as "fourteen 14 of whom".
- Square brackets mark DELETED matter. In NYC Council drafting, text enclosed in [brackets] is being struck from the code by this law. NEVER extract an obligation from text inside brackets: that duty is being repealed, not created. A bracketed span can run for several sentences, so check whether an unclosed "[" precedes the passage you are quoting. If the law strikes a duty and re-enacts it elsewhere in the same law, quote the re-enacted (unbracketed) copy.
- Deadlines anchored to an event the law does not date are NOT effective-date deadlines. This covers recurring or per-case events (each application received, each hearing held, each review completed, the occurrence of a vacancy) AND one-time future events (the conclusion of a pilot, the commencement of a program, the completion of a study, the formation of a body, the filing of construction documents). Use kind=days_after_other with no offset, even when the clause says "within 60 days". Only a clock the law expressly ties to enactment or the effective date gets days_after_enactment or days_after_effective.
- Amendment texts ("is amended to read as follows"): the restated body of the amended section is PRE-EXISTING law. Only newly added matter (in Legistar's published text, the underlined portions) can create obligations for this law. Never extract a duty whose operative language exists unchanged in the prior law.
- "In consultation with X" or "in coordination with X" does not make X a duty-holder. Record the obligation only for the lead agency; list consulted agencies nowhere.
- If the actor is genuinely undetermined (e.g. "an agency designated by the mayor"), set actor_resolved to "unspecified" and keep the phrase in actor_raw; do not guess.
- Deadlines: if the law says "within 18 months of the effective date", use kind=days_after_effective, offset={"amount": 18, "unit": "months"}. If no deadline is stated: a one-time setup duty the law needs in place when it takes effect (promulgate rules or procedures, create a program, form, pamphlet, curriculum or office, designate an officer) uses kind=on_effective_date; a duty that recurs or is triggered by events or requests (issue orders, inspect, respond, post as received) uses kind=none.
- Do not invent obligations from the bill summary or title; use only the enacted text ("Be it enacted...").

LAW METADATA (for context only):
{metadata}

DEFINING AND ESTABLISHING SENTENCES IN THIS LAW (use them to resolve generic titles such as "the director", "the board", "the coordinator", "the administering agency"; empty when none were found):
{definitions}

LAW TEXT:
{law_text}
"""

# Prompt caching (Sep 28 2026): everything before "LAW METADATA" is identical
# across every law, so it is the cached block; only the metadata/definitions/
# law text after it varies per document. deliverable_types/recurrences/
# kind_definitions are themselves fixed across every call, so they are filled
# in once here rather than per document. Splitting is a pure string split: the
# concatenation of the two parts, after the per-law placeholders are filled,
# is byte-identical to the old single EXTRACTION_PROMPT.format(...) string
# (proved for 3 real laws in scratch/A; see api_canary.py for a live check).
_PROMPT_FILLED = (EXTRACTION_PROMPT
                 .replace("{deliverable_types}", json.dumps(DELIVERABLE_TYPES))
                 .replace("{recurrences}", json.dumps(RECURRENCES))
                 .replace("{kind_definitions}", KIND_DEFINITIONS))
_SPLIT_MARKER = "LAW METADATA (for context only):"
_FIXED_PROMPT, _rest = _PROMPT_FILLED.split(_SPLIT_MARKER, 1)
_VARIABLE_PROMPT_TEMPLATE = _SPLIT_MARKER + _rest


def render_variable_prompt(law: dict, text: str) -> str:
    metadata = json.dumps({
        "file_number": law["file_number"],
        "law_number": law["law_number_display"],
        "title": law["title"],
        "committee": law["committee"],
        "enactment_date": law["enactment_date"],
        "legistar_indexes": law.get("legistar_indexes", []),
    }, indent=1)
    return (_VARIABLE_PROMPT_TEMPLATE
           .replace("{metadata}", metadata)
           .replace("{definitions}", law_definitions.defining_sentences(text) or "(none found)")
           .replace("{law_text}", text))


# ── Normalization helpers ─────────────────────────────────────────────────────

def norm_lookup_key(s: str) -> str:
    """Must match build_agency_crosswalk.norm()."""
    s = s.lower().strip()
    s = s.replace("&", "and")
    s = re.sub(r"[.,'’]", "", s)
    s = re.sub(r"\s+", " ", s)
    return s


# Legistar publishes an amended section with the deleted matter still visible in
# [square brackets]. A model quoting the operative post-amendment sentence
# correctly skips that struck text, which made the verifier call the quote
# unverified: an August 2026 diagnosis found 267 records failing this way, plus
# 40 differing only in punctuation and 25 carrying pypdf's spurious intra-word
# spaces ("the d epartment"). Verifying against a bracket-free copy of the law,
# on alphanumeric characters only, accepts all three and still REJECTS a quote
# drawn from deleted text, which is what we want it to catch.
_BRACKET_SPAN = re.compile(r"\[[^\[\]]{0,4000}?\]", re.S)


def operative_text(s: str) -> str:
    """The law with struck matter removed, i.e. what it says after amendment."""
    prev = None
    out = s or ""
    while out != prev:                       # nested brackets do occur
        prev = out
        out = _BRACKET_SPAN.sub(" ", out)
    return out


def alnum(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", normalize_quote(s))


_LOWER_BRACKET_RUN = re.compile(r"\[[a-z][^\[\]]{0,300}?\]")


def clean_stored_quote(quote: str, law_text: str | None) -> tuple[str, bool]:
    """Strip {{new-matter}} markers from a stored quote; if a lowercase-start
    [bracketed] run (deleted matter Legistar publishes in brackets) survived
    into the quote, drop that run when the remainder still verifies against
    the law. Returns (cleaned_quote, quote_has_deleted_text)."""
    q = (quote or "").replace("{{", "").replace("}}", "")
    if not _LOWER_BRACKET_RUN.search(q):
        return q, False
    candidate = _LOWER_BRACKET_RUN.sub("", q)
    candidate = re.sub(r"\s{2,}", " ", candidate).strip()
    if law_text and quote_present(candidate, law_text):
        return candidate, False
    return q, True


def quote_present(quote: str, law_text: str, operative: str | None = None) -> bool:
    """Is this quote in the law, allowing for markup, punctuation and PDF spacing?"""
    q = normalize_quote(quote or "")
    if not q:
        return False
    if q in _law_normalized(law_text):
        return True
    qa = alnum(quote)
    if not qa:
        return False
    return qa in (alnum(operative) if operative is not None else _law_alnum(law_text))


@functools.lru_cache(maxsize=4)
def _law_normalized(law_text):
    return normalize_quote(law_text)


@functools.lru_cache(maxsize=4)
def _law_alnum(law_text):
    return alnum(operative_text(law_text))


def normalize_quote(s: str) -> str:
    """Loosen whitespace/typography differences for quote verification.

    Also drops the {{...}} new-matter markers the fetcher preserves from
    Legistar's underline styling, so a quote verifies whether or not it spans
    a marker boundary.
    """
    s = s.replace("{{", "").replace("}}", "")
    s = s.lower()
    s = s.replace("“", '"').replace("”", '"')
    s = s.replace("‘", "'").replace("’", "'")
    s = s.replace("–", "-").replace("—", "-")
    s = re.sub(r"[\s ]+", " ", s)
    return s.strip()


ACTOR_PREFIXES = re.compile(
    r"^(the\s+)?(new\s+york\s+city\s+|nyc\s+|city\s+)?", re.I)

# ── Duty, power, or neither ───────────────────────────────────────────────────
# The obligations table tracks what a law REQUIRES of an agency. A law also
# grants powers ("the department may inspect", "shall have the power to
# impose penalties"); those go to powers.json and never carry a deadline.
# Options a law gives private parties ("an owner may apply") are neither and
# are published in no table. The sort is decided in code from the full
# provision the quote comes from (its sentence, the clause the quote sits in,
# and a list lead-in for a bare item), read from the cached law text at
# extraction time and stored on the record as `kind`, so CI (no text cache)
# reproduces it exactly. Rules, in order: the month "May" is ignored; a
# prohibition ("no agency may", "may not") is a duty; "power(s) and duty" is
# a duty; a grant ("shall have the power to", "is authorized to") with no
# other mandatory verb is a power; any mandatory verb outside a relative
# clause is a duty; "may" is a power unless its subject is a private party.
# Only the provision's main verb counts: a modal inside a subordinate or
# complement clause ("may determine that X shall") does not; "may" of
# possibility ("may have been", "as may be necessary") is ignored; a passive
# grant ("may be issued") is a power; definitions and a private party's own
# duty or option are neither.
# Validated Sep 24 2026 against two blind reviews, 170 records (methodology page).

MONTH_MAY = re.compile(r"\bMay\s+\d{1,2}(st|nd|rd|th)?\b|\bMay,?\s+\d{4}\b"
                       r"|\bMay\s+(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|"
                       r"twelfth|thirteenth|fourteenth|fifteenth|sixteenth|seventeenth|eighteenth|nineteenth|"
                       r"twentieth|twenty-\w+|thirtieth|thirty-first)\b"
                       r"|\b(of|in|by|before|after|until|through)\s+May\b")
# "may" of possibility or reference, not permission
EPISTEMIC = re.compile(r"\bmay\s+have\s+been\b|\bmay\s+(be|become)\s+(necessary|appropriate|applicable|needed|"
                       r"required|warranted|relevant|available|practicable|feasible|convenient|affected)\b"
                       r"|\b\w+s\s+or\s+may\s+\w+|\bas\s+may\b"
                       r"|\bas\s+(the\s+)?[\w']+(\s+[\w']+){0,3}\s+may\s+(deem|determine|consider|find|require|specify|prescribe|direct|approve)\b|\bsuch\s+(other\s+)?[^,;]{0,60}?\bas\s+(\w+\s+){0,5}?may\b", re.I)
DEFINITION = re.compile(r"\b(the term|as used in this)\b.{0,300}?\bmeans?\b|\bshall mean\b"
                        r"|^\W*[\"“][^\"”]{1,80}[\"”]\s+(shall\s+)?means?\b", re.I | re.S)
READER_NOTE = re.compile(r"^\W*(refer to|see)\b", re.I)
POWER_AND_DUTY = re.compile(r"\bpowers?\s+and\s+(the\s+)?dut(y|ies)\b|\bdut(y|ies)\s+and\s+(the\s+)?powers?\b", re.I)
GRANT = re.compile(r"\b(shall|is|are)\s+(hereby\s+)?(have|has|be|been)?\s*(all\s+(of\s+)?)?(the\s+)?"
                   r"(powers?|authority|authorized|empowered)\b"
                   r"|\b(is|are)\s+(hereby\s+)?(authorized|empowered)\b", re.I)
MODAL = re.compile(r"\b(shall|must|is required|are required|is hereby required|may)\b", re.I)
MANDATORY_WORD = {"shall", "must", "is required", "are required", "is hereby required"}
# a modal inside a subordinate clause does not govern the provision
# ...unless the relative pronoun has its own verb ("each agency that employs
# covered employees shall ensure"): then the modal belongs to the main clause
SUBORDINATE = re.compile(r"(?<!except )(?<!provided )(?<!so )(?<!however )(?<!however, )(?<!further )\b(that|which|who|whom|how|whether|where|when|if)\b"
                         r"(?!\s+(is|are|was|were|has|have|had|(?!the\b|such\b|a\b|an\b|any\b|each\b|this\b|its\b|his\b|her\b|their\b)\w+(s|ed))\b)"
                         r"[^;:,]{0,150}?\b(shall|must|may)\b", re.I)
COMPLEMENT = re.compile(r"\b(ensure|determine|require|provide|find|certify|decide|direct)s?\s+(that\s+)?"
                        r"[^;:]{0,150}?\b(shall|must)\b", re.I)
COORDINATED_MANDATORY = re.compile(r"(,\s*|\s)(and|but|or)\s+((the|such|said)\s+[\w\s]{1,40}?\s+)?(shall|must)\b"
                                   r"(?!\s+(have|has)\s+(all\s+)?(the\s+)?(powers?|authority)\b|\s+be\s+(authorized|empowered)\b)", re.I)
PROHIBITION = re.compile(r"\bmay not\b|\bshall not\b|\bmust not\b|\b(no|neither|nor)\b[^.;:]{0,120}?\b(may|shall)\b", re.I)
GOV_VERB_PASSIVE = re.compile(r"may\s+be\s+(issued|designated|established|imposed|granted|approved|promulgated|"
                              r"adopted|revoked|suspended|waived|extended|modified|added|deleted|amended|"
                              r"assessed|collected|enforced|inspected|audited|charged|awarded|certified|"
                              r"licensed|permitted|registered|appointed|removed|seized|recovered|made|set|"
                              r"determined|prescribed|authorized|required|renewed|denied|reduced|increased|"
                              r"deferred|forgiven|compromised|remitted|abated|closed|sealed|towed|impounded)\b", re.I)
AGENT_GOV = re.compile(r"\bby\s+(rule\s+of\s+|rules\s+of\s+|any\s+authorized\s+(employee|officer|agent)s?\s+(or\s+agent\s+)?of\s+|a\s+determination\s+(by|of)\s+)?(the\s+)?(department|commissioner|agency|office|board|"
                       r"mayor|city|commission|director|council|comptroller|administrator|chair|"
                       r"police|fire|corporation counsel|chancellor|authority|coordinator)\b", re.I)
GOV = re.compile(r"\b(department|commissioner|agency|agencies|office|board|mayor|city|commission|"
                 r"director|council|borough president|comptroller|administrator|chair(person)?|"
                 r"police|fire|corporation counsel|chancellor|authority|coordinator|advocate|"
                 r"task force|secretary|division|bureau|court|center|311|public advocate|trust|corporation of the city|"
                 r"district attorneys?|sheriff|marshal|panel|committee|mayor's office|administration)\b", re.I)
PRIVATE = re.compile(r"\b(owners?|tenants?|persons?|applicants?|employers?|employees?|landlords?|"
                     r"members? of the public|residents?|contractors?|subcontractors?|operators?|"
                     r"licensees?|permittees?|registrants?|business(es)?|individuals?|occupants?|"
                     r"vendors?|drivers?|retail stores?|stores?|delivery services?|cafes?|restaurants?|establishments?|"
                     r"shops?|not-for-profits?|nonprofits?|organizations?|developers?|lessees?|licensed \w+|"
                     r"companies|company|corporations?|providers?|carriers?|"
                     r"urinals?|devices?|vehicles?|signs?)\b", re.I)
NOUN_ITEM = re.compile(r"^\W*(\(?[0-9ivxa-z]{1,4}[.)]\s*)?(a|an|the|any|each|all)?\s*(list|number|description|copy|"
                       r"copies|summary|statement|breakdown|explanation|total|percentage|analysis|"
                       r"identification|records?|information|data|documentation|documents?|name|names|"
                       r"amount|date|dates|status|results?|recommendations?|assessment|procedures?|process|policy|policies|"
                       r"steps|methods?|criteria|types?|sources?|reasons?)\b", re.I)

_BOUND = re.compile(r"(?<=[.;])\s+(?=[A-Z(\d])|\n\s*\n")
_ITEM_AT_END = re.compile(r"(^|[\s;:])\(?[0-9ivxa-z]{1,4}[.)]\s*$", re.I)
_ITEM_AT_START = re.compile(r"^\s*\(?[0-9ivxa-z]{1,4}[.)]\s", re.I)
# provisos, "except that", and enumerated sub-items are separate provisions
CLAUSE_SPLIT = re.compile(r"[;,]?\s+(?=provided(,)?\s+(that|however|further)\b)|,?\s+(?=except that\b)"
                          r"|(?<=[;:])\s*(?=(and\s+|or\s+)?\([ivx]{1,4}\)\s|(and\s+|or\s+)?\([a-z0-9]{1,3}\)\s)", re.I)


def _norm(s):
    s = s.replace("{{", "").replace("}}", "")
    return re.sub(r"\s+", " ", s)


@functools.lru_cache(maxsize=4)
def _context_index(text):
    """(normalized text, its letters and digits, their offsets). Kept for the last few laws: a budget bill of a million characters was re-indexed for every record (Dec 24 2026)."""
    t = _norm(re.sub(r"\[[^\[\]]{0,4000}?\]", " ", text))
    keep, low = array.array("L"), []
    for i, c in enumerate(t):
        if c.isalnum():
            keep.append(i); low.append(c.lower())
    return t, "".join(low), keep


def provision_context(quote, text):
    """(lead_in, sentence, offset_of_quote_in_sentence) or None."""
    if not quote or not text:
        return None
    t, hay, keep = _context_index(text)
    q = "".join(c.lower() for c in _norm(re.sub(r"\[[^\[\]]{0,400}?\]", " ", quote)) if c.isalnum())
    if len(q) < 12:
        return None
    at = -1
    for n in (240, 120, 60, 30):       # longest unambiguous prefix first
        at = hay.find(q[:n])
        if at >= 0:
            break
    if at < 0:
        return None
    pos = keep[at]
    qend = keep[min(at + len(q) - 1, len(keep) - 1)]
    start = 0
    for m in _BOUND.finditer(t, 0, min(len(t), pos + 1)):
        start = m.end()
    end_m = re.search(r"[.;](\s|$)", t[pos:])
    end = pos + end_m.end() if end_m else len(t)
    raw = t[start:end]
    sentence = raw.strip()
    lpad = len(raw) - len(raw.lstrip())
    offset = pos - start - lpad
    qend_in = min(len(sentence), qend - start - lpad)
    lead = ""
    before = t[max(0, start - 4000):start].rstrip()
    if before.endswith(":") or _ITEM_AT_END.search(before) or _ITEM_AT_START.match(sentence):
        colon = before.rfind(":")
        if colon >= 0:
            seg = before[:colon + 1]
            ls = max(seg.rfind(". ", 0, colon - 1), seg.rfind("; ", 0, colon - 1))
            cand = seg[ls + 1:].strip() if ls >= 0 else seg[-400:].strip()
            if (len(cand) < 600 and not re.search(r"read as follows|be it enacted|following meanings", cand, re.I)
                    and not DEFINITION.search(cand)):
                lead = cand
    more = []
    cur = end
    while cur < qend and len(more) < 4:
        nxt = re.search(r"[.;](\s|$)", t[cur:])
        stop = cur + nxt.end() if nxt else len(t)
        piece = t[cur:stop].strip()
        if piece:
            more.append(piece)
        cur = stop
    # clauses of this sentence after the first one the quote covers
    cuts = [0] + [m.end() for m in CLAUSE_SPLIT.finditer(sentence)] + [len(sentence)]
    later = [sentence[a:b] for a, b in zip(cuts, cuts[1:]) if a > offset and a < qend_in]
    return lead, sentence, max(0, offset), later + more


def _clause(sentence, offset):
    cuts = [0] + [m.end() for m in CLAUSE_SPLIT.finditer(sentence)] + [len(sentence)]
    for a, b in zip(cuts, cuts[1:]):
        if a <= offset < b:
            return sentence[a:b]
    return sentence


def _subject_is_private(window):
    window = re.split(r"[;:]|,\s", window)[-1]
    return bool(PRIVATE.search(window)) and not GOV.search(window)


def _strip_subordinate(t, after):
    """Remove modals that sit in a subordinate or complement clause after position `after`."""
    head, tail = t[:after], t[after:]
    tail = SUBORDINATE.sub(lambda m: m.group(0)[:m.start(3) - m.start(0)], tail)
    tail = COMPLEMENT.sub(lambda m: m.group(0)[:m.start(3) - m.start(0)], tail)
    return head + tail


def classify_text(t):
    t = MONTH_MAY.sub(" ", t or "")
    t = EPISTEMIC.sub(" ", t)
    if READER_NOTE.match(t):
        return "neither"
    if DEFINITION.search(t) and not re.search(r"\b(shall|must)\s+(not\s+)?(\w+\s+){0,2}(establish|provide|submit|post|report|maintain|issue|develop|create|conduct|notify)\b", t, re.I):
        return "neither"
    if POWER_AND_DUTY.search(t):
        return "duty"
    t = _strip_subordinate(t, 0)
    # "permits that are authorized to be issued" describes, it grants nothing
    t = re.sub(r"\b(that|which|who)\s+(is|are)\s+(hereby\s+)?(authorized|empowered)\b", " ", t, flags=re.I)
    g = GRANT.search(t)
    m = MODAL.search(t)
    if g and (m is None or g.start() <= m.start()):
        rest = _strip_subordinate(t, g.end())[g.end():]
        return "duty" if COORDINATED_MANDATORY.search(rest) else "power"
    if m is None:
        return "duty"
    # everything after the main modal: drop modals in subordinate/complement clauses
    main = _strip_subordinate(t, m.end())
    word = m.group(1).lower()
    before = main[max(0, m.start() - 160):m.start()]
    p = PROHIBITION.search(main, max(0, m.start() - 125))
    if p and p.start() <= m.end():
        return "neither" if _subject_is_private(main[max(0, p.start() - 160):p.start()]) else "duty"
    if word in MANDATORY_WORD:
        if re.match(r"(shall|must)\s+be\s+\w+ed\b", main[m.start():m.start() + 60], re.I) and AGENT_GOV.search(main[m.start():m.start() + 140]):
            return "duty"
        return "neither" if _subject_is_private(before) else "duty"
    # "may" is the main verb
    if COORDINATED_MANDATORY.search(main[m.end():]):
        return "duty"
    after = main[m.start():m.start() + 200]
    if GOV_VERB_PASSIVE.match(after) or (re.match(r"may\s+be\s+\w+ed\b", after, re.I)
                                           and AGENT_GOV.search(after[:120])):
        return "power"
    if re.match(r"may\s+be\s+\w+ed\b", after, re.I) and not GOV.search(main):
        return "neither"
    if _subject_is_private(before):
        return "neither"
    return "power"


def _gov_duty(x):
    """A later sentence counts only as a duty a named government actor carries."""
    if classify_text(x) != "duty":
        return False
    t = _strip_subordinate(EPISTEMIC.sub(" ", MONTH_MAY.sub(" ", x)), 0)
    m = MODAL.search(t)
    return bool(m) and m.group(1).lower() in MANDATORY_WORD and bool(
        GOV.search(re.split(r"[;:]|,\s", t[max(0, m.start() - 160):m.start()])[-1] or t[:m.start()]))


def classify(quote, text=None):
    ctx = provision_context(quote, text) if text else None
    if not ctx:
        return classify_text(quote)
    lead, sentence, offset, more = ctx
    clause = _clause(sentence, offset)
    own = MODAL.search(_strip_subordinate(EPISTEMIC.sub(" ", MONTH_MAY.sub(" ", clause)), 0))
    if lead and (not own or NOUN_ITEM.match(clause)):
        kinds = [classify_text(lead + " " + clause)]
    else:
        kinds = [classify_text(clause)]
    # a quote that runs into later sentences covers them too; a duty in any wins
    kinds += ["duty" for x in more if _gov_duty(x)]
    for k in ("duty", "power", "neither"):
        if k in kinds:
            return k

def is_list_item(quote, text=None) -> bool:
    """A provision with no verb of its own: a bare list item under a lead-in, or a
    verbless fragment ("the number of complaints ...") that is content some duty
    requires. The rule, not the model, sorts these (needs the law text)."""
    ctx = provision_context(quote, text) if text else None
    if not ctx:
        return False
    lead, sentence, offset, _more = ctx
    clause = _clause(sentence, offset)
    own = MODAL.search(_strip_subordinate(EPISTEMIC.sub(" ", MONTH_MAY.sub(" ", clause)), 0))
    return not own or (bool(lead) and bool(NOUN_ITEM.match(clause)))


def is_power(quote, text=None):
    return classify(quote, text) == "power"


def _kind(o: dict) -> str:
    """Published kind from the stored rule and model labels (quote-only rule
    as a last resort). `kind_override` (record_overrides.json `set`, Sep 27
    2026) wins over everything: it is the only way a hand override can move a
    record between the duties and powers tables, since the tables are
    rebuilt from `kind` right after overrides are applied."""
    if o.get("kind_override") in KINDS:
        return o["kind_override"]
    rule = o.get("kind_rule") or o.get("kind") or classify(o.get("quote"))
    return final_kind(rule, o.get("kind_model"), bool(o.get("kind_list_item")))


# Bare generic actor references that must never surface as agency tags.
# When one of these survives unmatched, the record is labeled "Unspecified"
# (the raw phrase stays visible as actor_raw in the row detail).
VAGUE_ACTOR = re.compile(
    r"^(the|a|an|each|every|any|such|all)?\s*"
    r"(city\s+)?(center|department|office|commission|commissioner|agency|"
    r"agencies|board|director|division|administrator|coordinator|"
    r"task\s*force|taskforce|committee|panel|unit|entity|organization|"
    r"chair|city|speaker|working\s+group|unspecified)s?$", re.I)

# Phrases that describe an undetermined actor without naming one:
# "the administering agency", "an office or agency designated by the mayor",
# "the head of each agency", "each such agency".
UNDETERMINED_PHRASES = re.compile(
    r"^(the|an?|each|every|any)\s+"
    r"((administering|supervising|designated|responsible|relevant|"
    r"appropriate|applicable|implementing|contracted|lead)\s+"
    r"(agency|office|entity|department|body)|"
    r"(agency|office|entity|department|body)"
    r"(,?\s+(office|entity|department)s?)*"
    r"(\s+or\s+(agency|office|entity|department|entities|offices|agencies))*"
    r"\s+(designated|selected|responsible|established|charged)\b|"
    r"head\s+of\s+(each|every|the|any|such)\s+(city\s+)?agency|"
    r"such\s+(city\s+)?(agency|office|department|entity))", re.I)


# Actor phrases the law leaves open-ended even though they run long enough to
# escape the patterns above: mayoral-designation constructions ("the department
# or another agency designated by the mayor"), class references ("each agency
# that provides the survey form"), and sentence fragments the extractor
# occasionally lifts in place of an actor ("all solicitations for contracts...").
OPEN_ENDED_ACTOR = re.compile(
    # "designated by X" leaves the actor to be named later, whoever X is. The
    # first version of this only matched "designated by the mayor", so
    # "any other department designated by the department of sanitation"
    # survived as an agency tag.
    r"(designated\s+by\s+(the|such|a|an)\b|as\s+(the\s+\w+(\s+\w+)?\s+)?(shall|may)\s+designate|"
    r"as\s+may\s+be\s+designated|"
    r"or\s+(another|other|such\s+other)\s+(agency|office|department|entity))", re.I)

CLASS_ACTOR = re.compile(
    r"^(each|every|any|all)\s+(city\s+)?"
    r"(agency|agencies|office|offices|department|departments|entity|entities|"
    r"person|website|websites|solicitation|solicitations|copies|owner|owners|"
    r"animal\s+shelter|temporary\s+location|participating\s+agency|"
    r"other\s+agencies|providers)\b", re.I)

# An agency described only by what it does ("an agency that issues a notice of
# violation") names no institution, and some phrases are not actors at all
# ("Copies of any reports submitted to...", "There shall be an interagency
# task force").
DESCRIBED_AGENCY = re.compile(
    r"^(an?|the|relevant|city)\s*(city\s+)?agenc(y|ies)\b.*\b(that|which|to\s+which|"
    r"responsible\s+for|including)\b", re.I)

NOT_AN_ACTOR = re.compile(
    r"^(copies\s+of|for\s+city-owned|there\s+shall\s+be|all\s+solicitations)\b"
    # audit 5 (Sep 28 2026), matter 3927506: the body appointing a member, or
    # the members themselves, are not a government agency.
    r"|^(the\s+)?appointing\s+authority$|^(the\s+|each\s+)?members?$", re.I)


# A duty the law places on every city agency (Charter s 1150 defines "agency"
# to include community boards and other city bodies). This is a specific class,
# not an undetermined actor, so it gets its own tag instead of "Unspecified" —
# otherwise a citywide duty is invisible to every agency that has to do it.
ALL_AGENCIES = re.compile(
    r"^(the\s+)?(each|every|all)\s+(city\s+|nyc\s+|new\s+york\s+city\s+)?"
    r"(government\s+|mayoral\s+)?agenc(y|ies)$", re.I)


def is_all_agencies(s: str) -> bool:
    return bool(ALL_AGENCIES.match(re.sub(r"\s*\([^)]*\)", "", (s or "")).strip()))


# "X, in consultation with Y" names one duty-holder, X. The prompt already says
# to record only the lead agency; this makes the resolver agree when the model
# hands back the whole phrase.
CO_ACTOR = re.compile(r",?\s+(in\s+(consultation|coordination|conjunction|partnership)\s+with|"
                      r"together\s+with|jointly\s+with)\b.*$", re.I)


def lead_actor(s: str) -> str:
    return CO_ACTOR.sub("", (s or "")).strip().rstrip(",")


def is_vague_actor(s: str) -> bool:
    s = re.sub(r"\s*\([^)]*\)", "", (s or "")).strip()
    if VAGUE_ACTOR.match(s) or UNDETERMINED_PHRASES.match(s):
        return True
    # A phrase that names no institution but describes one by role or class,
    # or that is not an actor at all, must not surface as an agency tag.
    return bool(OPEN_ENDED_ACTOR.search(s) or CLASS_ACTOR.match(s)
                or DESCRIBED_AGENCY.match(s) or NOT_AN_ACTOR.match(s))


# Curated per-law actor resolutions (pipeline/actor_overrides.json):
# {matter_id: {actor_phrase: "resolved name" | "resolved | parent: X" | null}}
# Built from a context pass that read each law's definitions. null means the
# law genuinely leaves the actor undetermined -> tag Unspecified.
# Obligations whose verbatim quote sits in text a law only reprints (see
# pipeline/sweep_restated_duties.py). Flagged rather than deleted: a spot check
# put the sweep at ~86% precision, and the misses are laws that did touch the
# provision (renumbering it, or amending the same duty), so deleting on the
# signal alone would drop real duties.
# DORIS filing status per report obligation, built by build_report_filings.py.
# Joined here so every view gets it without a second fetch. Method and status
# vocabulary follow Josh Greenman's NYC Overdue Reports tracker.
_FILINGS_PATH = HERE.parent / "data" / "report_filings.json"
REPORT_FILINGS: dict = {}
if _FILINGS_PATH.exists():
    REPORT_FILINGS = json.loads(_FILINGS_PATH.read_text()).get("filings", {})

_RESTATED_PATH = HERE / "restated_candidates.json"
RESTATED_IDS: set = set()
if _RESTATED_PATH.exists():
    RESTATED_IDS = {
        c["obligation_id"]
        for c in json.loads(_RESTATED_PATH.read_text()).get("candidates", [])
    }

_OVERRIDES_PATH = HERE / "actor_overrides.json"
ACTOR_OVERRIDES: dict = (json.loads(_OVERRIDES_PATH.read_text())
                         if _OVERRIDES_PATH.exists() else {})

# Sep 27 2026: hand-fixed records that do not fit the actor/unit resolution
# rules above (a one-off correction to a field, a record that should not
# exist, a record the extractor missed). pipeline/record_overrides.json:
# {matter_id: {"set": [...], "remove": [...], "add": [...]}}. Applied LAST,
# after every other agency rule, by apply_record_overrides() below. Starts
# empty; reconcile_protected.py apply is the intended writer.
_RECORD_OVERRIDES_PATH = HERE / "record_overrides.json"
RECORD_OVERRIDES: dict = (json.loads(_RECORD_OVERRIDES_PATH.read_text())
                          if _RECORD_OVERRIDES_PATH.exists() else {})


# laws that take effect only on a later condition (Dec 25 2026): matter_id -> the
# condition, written to every duty and power record as law_contingent
_CONTINGENT_PATH = HERE / "contingent_laws.json"
CONTINGENT_LAWS: dict = (json.loads(_CONTINGENT_PATH.read_text())
                         if _CONTINGENT_PATH.exists() else {})


def contingent_fields(matter_id) -> dict:
    c = CONTINGENT_LAWS.get(str(matter_id))
    return {"law_contingent": c} if c else {}


def report_counts(records) -> tuple[int, int]:
    """(new report duties, report records that only add contents to an earlier law's report)."""
    reports = [o for o in records if o.get("deliverable_type") == "report"]
    amending = sum(1 for o in reports if o.get("amends_existing_report"))
    return len(reports) - amending, amending


DEADLINE_KINDS = ("none", "fixed_date", "on_effective_date", "days_after_effective",
                  "days_after_enactment", "days_after_other")


def normalize_deadline_kind(o) -> bool:
    """A deadline kind off the list with no date becomes `none` (Dec 25 2026: 122
    duties carried a blank, `annual`, `event` or `ongoing` kind, where the cycle
    belongs in recurrence and the wording stays in deadline_text). A record that
    holds a date is left for a reader (validator: deadline_kind_off_list)."""
    if o.get("deadline_kind") in DEADLINE_KINDS or o.get("deadline_date"):
        return False
    o["deadline_kind"] = "none"
    return True


def reports_without_filing(records) -> int:
    """New report duties (the reports_total side of report_counts) with no DORIS
    mandate of any status. Counted directly: subtracting the matched totals was
    off by every matched record that is not a counted report (Dec 25 2026)."""
    return sum(1 for o in records if o.get("deliverable_type") == "report"
               and not o.get("amends_existing_report") and not o.get("filing"))


def _quote_prefix_match(prefix: str, quote: str) -> bool:
    if not prefix or not quote:
        return False
    return normalize_quote(quote).startswith(normalize_quote(prefix))


def _find_candidates(records: list[dict], prefix: str, agency: str | None,
                     exact: bool = False) -> list[dict]:
    """Records matching an override's quote_prefix (normalize_quote prefix,
    falling back to quote_similarity >= 0.9 when no prefix match exists),
    narrowed to `agency` when the override entry names one (item 4e: an entry
    may carry "agency" to disambiguate a prefix several records share)."""
    hits = [o for o in records if _quote_prefix_match(prefix, o.get("quote") or "")]
    # "exact": true on an entry turns the similarity fallback off: once a
    # duplicate is removed, its near-identical survivor is the best fuzzy
    # match, and the same remove deleted it on the next rebuild (Dec 25 2026)
    if not hits and not exact:
        best, best_sim = None, 0.0
        for o in records:
            sim = quote_similarity(prefix, o.get("quote") or "")
            if sim > best_sim:
                best, best_sim = o, sim
        hits = [best] if best is not None and best_sim >= 0.9 else []
    if agency:
        narrowed = [o for o in hits if o.get("agency") == agency]
        if narrowed:
            return narrowed
    return hits


_OVERRIDE_CW: dict | None = None


def _resolve_override_agency(o: dict) -> None:
    """An override that sets the agency must also set agency_matched and
    agency_full, as extraction does (Sep 28 2026 sweep: 455 records carried a
    canonical code with agency_matched false and the old full name)."""
    global _OVERRIDE_CW
    if _OVERRIDE_CW is None:
        cw = json.loads(CROSSWALK_JSON.read_text())
        _OVERRIDE_CW = {"lookup": cw["lookup"], "by": {a["canonical"]: a for a in cw["agencies"]}}
    canon, full = match_agency(o.get("agency") or "", _OVERRIDE_CW["lookup"], _OVERRIDE_CW["by"])
    o["agency_matched"] = canon is not None
    if canon:
        o["agency"], o["agency_full"] = canon, full


def _deadline_fields(fields: dict, target: dict) -> dict:
    """Reconciliation verdicts name the deadline kind `deadline_type`; records
    call it `deadline_kind` (Sep 28 2026: 27 kind corrections landed in an
    unused field and 169 date corrections left the kind at none, putting 90
    dates on records with no deadline). Map the name, and give a date that an
    override sets a kind when the record would otherwise have none."""
    if "deadline_type" in fields:
        fields["deadline_kind"] = fields.pop("deadline_type")
    # the site marks reprinted Code with `restated`; verdicts arrive as
    # existing_code, which nothing displays (audit 8, Sep 28 2026: 2524277's
    # 28 judged reprints still showed as new matter)
    if fields.get("existing_code") is not None and fields.get("restated") is None:
        fields["restated"] = bool(fields["existing_code"])
    if fields.get("restated") is not None:
        fields["restated_source"] = "verdict"   # reattribute_reprints keeps it
    # a verdict that clears the date without naming a kind means no deadline
    # (Sep 28 2026 sweep 3: ~50 reprinted or ongoing duties lost their date)
    if "deadline_date" in fields and fields["deadline_date"] is None and "deadline_kind" not in fields:
        fields["deadline_kind"] = "none"
    date = fields.get("deadline_date")
    kind = fields.get("deadline_kind", target.get("deadline_kind"))
    if date and kind in (None, "none"):
        fields["deadline_kind"] = ("on_effective_date"
                                   if date == target.get("effective_date") else "fixed_date")
    return fields


# X-22 (Tal, Dec 29 2026, both trackers): a limit on what a body may reveal when it reports, posts, releases or furnishes something counts only as
# part of the duty it limits, never as a record of its own: "no report shall contain personally identifiable information", a small number replaced with
# a symbol, names redacted before posting. An order to keep something confidential (a complainant's identity) limits no release and stays a duty.
_PII = (r"(?:personal(?:ly)?[ -]+identif\w+|identifying\s+information|identif(?:y|ies|iable)\b|personal\s+information|social\s+security\s+number|"
        r"names?\s+(?:and|or|of)\b|(?:address|telephone)\b)")
_RELEASE = r"(?:reports?|data|website|database|directory|publishing|publication|disclosure|information\s+collected)"
_LEAD = r"^\W*(?:(?:\(?\w{1,3}[.)]|\(\w{1,4}\))\s+)*(?:(?:except|unless|provided)\b[^.;]{0,100},\s*(?:that\s+)?)?"     # "d. ", "(2) ", "Except as otherwise provided, "
PRIVACY_LIMITS = [re.compile(p, re.I) for p in (
    # "No information that is required to be reported ... shall be reported in a manner that would violate ... privacy", whole or cut at its "shall"
    _LEAD + r"no\s+(?:such\s+)?(?:information|data)\b[^.;]{0,160}\breported\b[^.;]{0,160}\bshall\s+be\s+(?:collected\s+and\s+)?(?:reported|posted|published)\b[^.]{0,120}\b(?:violate|jeopardi[sz]e|reveal)\b",
    r"^\W*shall\s+be\s+reported\b[^.;]{0,60}\bin\s+a\s+manner\s+that\s+would\s+violate\b[^.;]{0,120}\bprivacy\b",
    # "No report required by this section shall contain ..." and "Such annual report shall not contain ..."
    _LEAD + r"no\s+(?:\w+\s+){0,2}" + _RELEASE + r"\b[^.;]{0,140}?\bshall\s+(?:contain|include|reveal|name|identify|use)\b[^.]{0,160}" + _PII,
    _LEAD + r"(?:(?!no\b)[\w'\u2019]+\s+){0,4}?" + _RELEASE + r"\b[^.;]{0,200}?\b(?:shall|must)\s+(?:not\s+(?:contain|include|reveal|name|identify|use)|only\s+(?:contain|include))\b[^.]{0,160}(?:" + _PII + r"|contracting\s+entity)",
    _LEAD + r"(?:any|no)\s+(?:individual\s+|personal(?:ly)?[ -]+)identifying\s+information\b[^.;]{0,160}\bshall\s+(?:not\s+)?be\s+(?:included|posted|published|disclosed|redisclosed)\s+(?:on|in)\s+(?:a|the|any)\s+(?:website|report|course\s+of\s+the\s+tabulation)",
    r"\b(?:database|report|data|website)\s+shall\s+exclude\s+all\s+personal\s+information\b",
    r"\bshall\s+ensure\s+that\s+any\s+release\s+to\s+the\s+public\b[^.;]{0,260}\bdoes\s+not\s+include\s+" + _PII,
    r"\bshall\s+report\s+information\s+required\s+by\b[^.;]{0,80}\bin\s+a\s+manner\s+that\s+does\s+not\s+jeopardi[sz]e\b",
    # redact or remove before release
    r"\b(?:prior\s+to|before)\s+(?:submitting|posting|making|furnishing|publishing|releasing|publication)\b[^;]{0,240}?\bshall\s+(?:redact|remove)\b[^;]{0,200}?(?:" + _PII + r"|\bdisclosure\b|\bfederal\s+return\b)",
    r"\bshall\s+redact\b[^;]{0,260}?\bprior\s+to\s+disclosing\s+such\s+records?\b",
    r"\bshall\s+redact\s+(?:any|all)\s+(?:personal(?:ly)?\s+)?identif\w+\s+information\b",
    r"\bshall\s+be\s+redacted\s+from\s+any\s+such\b",
    r"\bshall\s+be\s+subject\s+to\s+redaction\s+or\s+shall\s+be\s+withheld\b",
    # names kept off a posting, figures released only in the aggregate
    r"\bshall\s+not\s+(?:post|publish)\s+the\s+names?\b",
    r"\bshall\s+not\s+display\s+the\s+surname\b",
    r"\bshall\s+not\s+include\s+(?:any\s+)?personal(?:ly)?[ -]+identif\w+\s+information\s+in\s+(?:any|such|the)\s+report\b",
    r"\bnames\b[^.;]{0,80}\bshall\s+not\s+appear\s+in\s+(?:any|such|the)\s+report\b",
    r"\bsubject\s+of\s+such\s+appeal\s+shall\s+not\s+be\s+made\s+public\b",
    r"^\W*provided,?\s+(?:however,?\s+)?that\s+the\s+\w+\s+shall\s+not\s+disclose\s+social\s+security\s+numbers\b",
    r"^\W*shall\s+not\s+disclose\s+any\s+identifying\s+information,\s+as\s+defined\b",
    r"\bshall\s+not\s+release\s+the\s+information\b[^.;]{0,120}\bcompromise\s+the\s+confidentiality\b",
    r"\bdata\s+shall\s+be\s+aggregated\s+in\s+order\s+to\s+protect\s+the\s+identity\b",
    r"\bshall\s+be\s+published\s+in\s+the\s+aggregate\s+so\s+that\s+it\s+is\s+impossible\s+to\s+identify\b",
    r"\bredisclosure\b[^.;]{0,160}\bshall\s+be\s+limited\s+to\s+tabulation\s+and\s+publication\b",
    # how a small number is masked
    r"\b(?:number|category|categories)\b[^.]{0,260}\bshall\s+be\s+(?:replaced\s+with\s+a\s+symbol|reported\s+as\s+(?:0|zero))\b")]
# the limit's own verbs, taken out before looking for another act the quote orders or allows
_LIMIT_VERBS = re.compile(r"\b(?:shall|must)\s+(?:not|only)\b|\bnor\s+shall\s+such\s+publishing\s+include\b|\bshall\s+(?:redact|remove|exclude|be\s+redacted|be\s+withheld|be\s+subject\s+to\s+redaction|be\s+aggregated)\b"
                          r"|\bshall\s+be\s+(?:replaced\s+with\s+a\s+symbol|reported\s+as\s+(?:0|zero)|limited\s+to\s+tabulation|published\s+in\s+the\s+aggregate)"
                          r"|\bshall\s+ensure\s+that\s+any\s+release\s+to\s+the\s+public\b|\bshall\s+report\s+information\s+required\s+by\b"
                          r"|\breport\s+may\s+include\s+de-identified\b|\b(?:that|which|as|and)\s+may\b|\bmay\s+(?:not\s+be\s+released|be\s+used\s+to\s+identify|result\s+in)\b", re.I)
_OWN_SHALL = re.compile(r"^(?P<a>\W*(?:(?:\(?\w{1,3}[.)]|\(\w{1,4}\))\s+)*(?:(?:except|unless|provided)\b[^.;]{0,100},\s*(?:that\s+)?)?(?:no\b[^.;]{0,340}?|(?=shall\s+be\s+reported\b)))\bshall\b", re.I)   # "No report ... shall contain"
_ANOTHER_ACT = re.compile(r"\b(?:shall|must|may|will|and\s+(?:post|publish|submit|notify|provide|deliver|make|send|report|transmit|update|release|furnish|issue|maintain)|(?:is|are)\s+(?:required|authorized|directed|empowered)\s+to(?!\s+be\b))\b", re.I)          # not "information that is required to be reported"


def privacy_limit_only(quote: str | None) -> bool:
    """True when every sentence of the quote is a privacy limit on a report or release and none orders or allows another act."""
    q = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", " ", quote or "")).strip()
    parts = [p for p in re.split(r"(?<=[\w)][.;])\s+(?=[A-Z(])", q) if p]
    if len(parts) > 1 and len(parts[-1].split()) < 5 and not re.search(r"[.;]\W*$", parts[-1]):
        parts.pop()                                         # a sentence the quote cuts off after a few words ("The secretary shall report")
    found = False
    for p in parts:
        limit = any(rx.search(p) for rx in PRIVACY_LIMITS)
        rest = _LIMIT_VERBS.sub(" ", p)
        if limit:
            found, rest = True, _OWN_SHALL.sub(lambda m: m.group("a"), rest, count=1)
        if _ANOTHER_ACT.search(rest):
            return False
    return found


def clear_reprint_dates(records: list[dict]) -> int:
    """A record a law only reprints carries no deadline_date, even when the
    reprinted sentence states one (Tal, Dec 22 2026). Run last, because the
    reprint flag is settled after the overrides (Dec 29 2026: 34 had a date)."""
    hit = [o for o in records if o.get("restated") and o.get("deadline_date")]
    for o in hit:
        o["deadline_date"] = None
    return len(hit)


def is_override_add_product(o: dict, matter_id: str, overrides: dict | None = None) -> bool:
    """True when `o` is the record a record_overrides.json `add` entry creates
    (same normalized quote prefix, same agency). Its fields are the judge's, so
    neither the per-record agency rules nor a `set`/`remove` for the same quote
    may rewrite it (Nov 2 2026: 3331734's NYCPS add was retagged DOT by the
    code-title rule on every rebuild and re-added as a new -ovNN)."""
    ov = (overrides if overrides is not None else RECORD_OVERRIDES).get(str(matter_id)) or {}
    if not ov.get("add"):
        return False
    q = normalize_quote(o.get("quote", ""))
    for e in ov["add"]:
        pre = normalize_quote(e.get("quote", ""))[:80]
        if pre and q.startswith(pre) and o.get("agency") == e.get("agency"):
            return True
    return False


def apply_record_overrides(records: list[dict], matter_id: str,
                           overrides: dict | None = None
                           ) -> tuple[list[dict], list[dict]]:
    """Apply record_overrides.json's set/remove/add for one law's records.

    `records` is the law's flattened obligations+powers (mutated in place for
    `set`; `remove` entries are filtered out; `add` entries are returned as
    new records to append, idempotently: an `add` matching an existing record
    by normalized quote prefix + agency is skipped, so a CI rebuild from
    committed data that already contains it does not duplicate it).

    Returns (added_records, report). `report` entries have a `status` of
    "stale" (matched nothing, and it was not a `remove`), "already_absent"
    (a `remove` that matched nothing: item 4d, not stale), or "ambiguous"
    (more than one candidate and no `agency` field to disambiguate: item 4e).
    Reported by the caller and by validate_obligations.py's stale check."""
    ov = (overrides if overrides is not None else RECORD_OVERRIDES).get(str(matter_id))
    if not ov:
        return [], []
    added: list[dict] = []
    report: list[dict] = []

    # records an `add` entry produces are left alone by `set` and `remove`
    # (Nov 2 2026): a set that retags agency A -> B, next to an add that
    # creates an A record for the same quote, retagged the previous build's
    # added record on every rebuild, so the add never found it and minted a
    # new -ovNN each month (5534259, 4908135, 3331734 churned ov04 -> ov07)
    def _is_add_product(o: dict) -> bool:
        return is_override_add_product(o, matter_id, overrides)

    for entry in ov.get("set", []):
        prefix = entry.get("quote_prefix", "")
        all_cands = _find_candidates(records, prefix, entry.get("agency"))
        # "where": {field: value} narrows a set to the records that carry those
        # stored values, for two duties cut from one sentence (Dec 25 2026:
        # a meeting duty and a hearing duty of 6874681 share quote and agency).
        # Name a field the set itself does not change, so a rerun still finds it.
        if entry.get("where"):
            all_cands = [c for c in all_cands
                         if all(c.get(k) == v for k, v in entry["where"].items())]
        cands = [c for c in all_cands if not _is_add_product(c)]
        if all_cands and not cands:
            continue          # only the add's own record matches: nothing to set
        if not cands:
            report.append({"matter_id": matter_id, "action": "set",
                          "status": "stale", **entry})
            continue
        if (len(cands) > 1 and "agency" in entry.get("fields", {})
                and not entry.get("all")):
            # an agency change on a quote shared by several records cannot
            # pick its record: report it (`"all": true` says the judge meant
            # every record sharing the quote, Nov 10 2026)
            report.append({"matter_id": matter_id, "action": "set",
                          "status": "ambiguous",
                          "candidates": [c.get("obligation_id") for c in cands],
                          **entry})
            continue
        # any other correction (deadline, recurrence, kind, reprint flag) holds
        # for every record sharing the quote: a joint duty is stored once per
        # agency (Sep 28 2026: ~46 verdicts were skipped as ambiguous)
        for target in cands:
            fields = _deadline_fields(dict(entry.get("fields", {})), target)
            if "deliverable_type" in fields:
                fields["deliverable_type"] = normalize_deliverable_type(fields["deliverable_type"])
            if "kind" in fields:
                target["kind_override"] = fields["kind"]
            target.update(fields)
            if "agency" in fields:
                target["agency_source"] = "record_override"
                _resolve_override_agency(target)
    for entry in ov.get("remove", []):
        prefix = entry.get("quote_prefix", "")
        all_cands = _find_candidates(records, prefix, entry.get("agency"),
                                     exact=bool(entry.get("exact")))
        cands = [c for c in all_cands if not _is_add_product(c)]
        if all_cands and not cands:
            continue          # the matching record is one an add creates: keep it
        if not cands:
            report.append({"matter_id": matter_id, "action": "remove",
                          "status": "already_absent", **entry})
            continue
        keep = entry.get("keep")
        if keep and len(cands) == 1:
            # a keep-one entry with one record left has nothing to remove: the
            # duplicate went on an earlier build (Dec 25 2026: "keep": 2 fell
            # through to the plain remove on the second rebuild from committed
            # data and deleted the survivor of three pairs)
            continue
        if keep and 1 <= keep <= len(cands):
            # "keep": N keeps the Nth candidate (1-based, record order) and
            # removes the other duplicates (Nov 10 2026: keep-one verdicts on
            # records sharing an identical quote and agency)
            for c in cands[:keep - 1] + cands[keep:]:
                records.remove(c)
            continue
        if len(cands) > 1:
            report.append({"matter_id": matter_id, "action": "remove",
                          "status": "ambiguous",
                          "candidates": [c.get("obligation_id") for c in cands],
                          **entry})
            continue
        records.remove(cands[0])
    for entry in ov.get("add", []):
        fields = _deadline_fields({k: v for k, v in entry.items() if k not in ("why", "source", "distinct", "type_judged")}, {})
        if "deliverable_type" in fields:
            fields["deliverable_type"] = normalize_deliverable_type(fields["deliverable_type"])
        full = normalize_quote(fields.get("quote", ""))
        prefix = full[:80]
        agency = fields.get("agency")
        # Two adds of one law and agency that share their first 80 characters
        # are two records when their whole quotes differ, so between them the
        # whole quote decides (Dec 22 2026: ten judged records in eight laws
        # had been merged into a sibling since September, among them the
        # section 467-b transfer notice of 6860235; two blind readers found
        # every one a separate duty in its own section). "distinct": true on
        # an add forces the same comparison against an extracted record.
        twins = bool(entry.get("distinct")) or sum(
            1 for e in ov.get("add", [])
            if e.get("agency") == agency
            and normalize_quote(e.get("quote", ""))[:80] == prefix) > 1

        def _same(o):
            q = normalize_quote(o.get("quote", ""))
            if not prefix or not q.startswith(prefix) or o.get("agency") != agency:
                return False
            n = min(len(q), len(full))
            return not twins or q[:n] == full[:n]
        match = next((o for o in records + added if _same(o)), None)
        if match is not None:
            # the judged record already exists: apply the judged values to it
            # instead of dropping them (Sep 28 2026: 2524277's 27 judged
            # reprints were skipped this way and still showed as new matter)
            for k in ("kind", "agency_unit", "deadline_kind", "deadline_date",
                      "recurrence", "existing_code", "restated", "restated_source",
                      "deliverable_type", "amends_existing_report"):
                # a judged type only fills a missing or off-taxonomy one; it never
                # overwrites a type the extraction already assigned, unless the
                # entry says two readers judged the type ("type_judged": true,
                # Dec 25 2026: a retype of an override-added record was lost on
                # every rebuild from committed data)
                if (k == "deliverable_type" and match.get("deliverable_type") in DELIVERABLE_TYPES
                        and not entry.get("type_judged")):
                    continue
                if k in fields:
                    if k == "kind":
                        match["kind_override"] = fields[k]
                    match[k] = fields[k]
            # the add wrote this record's summary, so a corrected summary on the add reaches it on a rebuild from committed data (Dec 30 2026)
            if fields.get("action_summary") and re.search(r"-ov\d+$", str(match.get("obligation_id") or "")) and _is_add_product(match):
                match["action_summary"] = fields["action_summary"]
            if fields.get("citation") and not match.get("citation"):
                match["citation"] = fields["citation"]   # a judged citation fills a blank one
            continue
        # next free -ovNN: counting records reused an id already in the
        # committed data on a rebuild (2 duplicate ids, Sep 28 2026)
        used = {o.get("obligation_id") for o in records + added}
        n = max([int(m.group(1)) for i in used
                 if (m := re.search(r"-ov(\d+)$", str(i or "")))] + [0]) + 1
        while f"{matter_id}-ov{n:02d}" in used:
            n += 1
        added.append({
            "obligation_id": f"{matter_id}-ov{n:02d}",
            "matter_id": matter_id,
            "agency_source": fields.get("agency_source", "record_override"),
            **fields,
        })
    return added, report

# Sep 27 2026: offices, divisions, task forces and advisory boards that sit
# inside a department count under the parent agency, tagged with the unit's
# own name (Tal's decision). pipeline/agency_units.json: {by_name: {lowercased
# actor name: {agency, unit}}, by_matter: {"<matter_id>|<lowercased name>":
# {agency, unit}}}.
_UNITS_PATH = HERE / "agency_units.json"
_UNITS: dict = (json.loads(_UNITS_PATH.read_text())
                if _UNITS_PATH.exists() else {"by_name": {}, "by_matter": {}})
UNITS_BY_NAME: dict = _UNITS.get("by_name", {})
UNITS_BY_MATTER: dict = _UNITS.get("by_matter", {})

# Duties/powers still unmatched after fix_actor whose text designates whatever
# agency or office the mayor names, rather than a fixed one.
MAYOR_DESIGNATED_RE = re.compile(
    r"\b(office or agency|agency or office|agency|office|entity)\s+designated\s+by\s+the\s+mayor"
    r"|\bthe mayor shall designate\b|\bdesignated by the mayor\b", re.I)
# Duties/powers a law gives every city agency, or every agency of a kind.
CITYWIDE_ALL_AGENCIES_RE = re.compile(
    # only duties on every agency (audit 4, Sep 27 2026: "the city shall" and
    # "participating agencies" name a specific agency or a listed set)
    r"\b(each|every|all|any|no)\s+(city\s+)?(agency|agencies)\b"
    r"|\bcity agencies\s+(shall|may|must)\b",
    re.I)


def apply_agency_units(o: dict, matter_id: str, lookup: dict,
                       agencies_by_canon: dict, stage: str = "all") -> bool:
    """Assign a secondary unit label (office, division, task force, advisory
    board) to the parent agency already resolved for this record, or resolve
    an agency for a curated actor phrase the crosswalk alone cannot match.

    `stage` splits the two curated maps so the caller can enforce the
    precedence order (agency_units.json by_matter > law_definitions.py >
    TITLE_DEPARTMENT > agency_units.json by_name; Sep 27 2026):
      "by_matter": only the per-law UNITS_BY_MATTER map.
      "by_name": only the generic UNITS_BY_NAME map (fills an unmatched
        record, or re-parents an already-matched one that names a unit).
      "all" (default): original combined behavior, kept for compatibility.
    Returns True on a hit."""
    # keys: the stored agency and the law's own wording, each also without a
    # leading article ("The urban agriculture advisory board", audit 4)
    keys = []
    for raw in (o.get("agency"), o.get("actor_raw")):
        k = (raw or "").strip().lower()
        if k:
            k2 = re.sub(r"^(the|a|an|such|said)\s+", "", k)
            # "coordinator of the X" / "director of X": also try the body itself
            k3 = re.sub(r"^(coordinator|director|commissioner|head|chair(person)?|chief|executive director)\s+of\s+(the\s+)?", "", k2)
            keys += [k, k2, k3]
    if not keys:
        return False
    hit = None
    if stage in ("by_matter", "all"):
        # a per-law correction applies even to a record the crosswalk matched
        # ("the council" in a DFTA law is its advisory council, not the Council)
        hit = next((UNITS_BY_MATTER[f"{matter_id}|{k}"] for k in keys if f"{matter_id}|{k}" in UNITS_BY_MATTER), None)
    if stage == "by_matter":
        if not hit:
            return False
    elif stage in ("by_name", "all"):
        if not hit and o.get("agency_matched"):
            # a crosswalk entry that is itself an office inside another body (MOUA,
            # a Division) is re-parented when the curated map names a different
            # parent and a unit label; ordinary matches are left alone
            cand = next((UNITS_BY_NAME[k] for k in keys if k in UNITS_BY_NAME), None)
            if not (cand and cand.get("unit") and cand["agency"] != o.get("agency")):
                return False
            hit = cand
        hit = hit or next((UNITS_BY_NAME[k] for k in keys if k in UNITS_BY_NAME), None)
    if not hit:
        return False
    canon = hit["agency"]
    info = agencies_by_canon.get(canon)
    o["agency"] = canon
    o["agency_full"] = (info or {}).get("full_name", canon)
    o["agency_matched"] = True
    if hit.get("unit"):
        o["agency_unit"] = hit["unit"]
    return True


def apply_unspecified_agency_rules(o: dict, agencies_by_canon: dict) -> bool:
    """For a record still unmatched with agency 'Unspecified' or empty, catch
    the two recurring quote patterns Tal identified (Sep 27 2026): duties
    left to whichever agency the mayor designates, and duties given to every
    city agency. Returns True on a hit."""
    if o.get("agency_matched") or o.get("agency") not in (None, "", "Unspecified"):
        return False
    quote = o.get("quote") or ""
    # the designation can sit in the actor phrase rather than the quoted sentence
    # ("An agency or agencies to be designated by the mayor" ... "Such plan shall be
    # submitted"): LL 165 of 2026 records -02 to -04 stayed Unspecified (Dec 3 2026)
    if MAYOR_DESIGNATED_RE.search(quote + " " + (o.get("actor_raw") or "")):
        canon = "Mayor's Office"
        o["agency"] = canon
        o["agency_full"] = agencies_by_canon.get(canon, {}).get("full_name", canon)
        o["agency_matched"] = True
        o["agency_unit"] = "Agency designated by the mayor"
        return True
    if CITYWIDE_ALL_AGENCIES_RE.search(quote):
        canon = "Citywide (all agencies)"
        o["agency"] = canon
        o["agency_full"] = agencies_by_canon.get(canon, {}).get("full_name", canon)
        o["agency_matched"] = True
        return True
    return False


# ── Sep 25 2026: build-time re-attribution of reprinted duties ──────────────
# A law that amends a code section reprints the whole section, with the parts
# it actually changes underlined ({{...}} in cache/text). A duty whose quote
# sits entirely OUTSIDE the underlined runs is text this law only reprints,
# not text it enacts. Computed fresh from cache/text every rebuild (not from
# the one-off restated_candidates.json a prior sweep wrote), via the same
# split_markers/restated_spans/condense/locate logic sweep_restated_duties.py
# uses to find these blocks in the first place.
import judged_additions  # noqa: E402
import law_definitions  # noqa: E402
import lead_classes  # noqa: E402
from sweep_restated_duties import (  # noqa: E402
    split_markers, restated_spans, condense, locate, AMENDED, _squash,
)


def _sim_norm(s: str) -> str:
    """Normalize a quote for similarity comparison (marker/case/space-blind)."""
    s = (s or "").replace("{{", "").replace("}}", "")
    for a, b in (("“", '"'), ("”", '"'), ("‘", "'"),
                 ("’", "'"), ("–", "-"), ("—", "-")):
        s = s.replace(a, b)
    return re.sub(r"\s+", " ", s.lower()).strip()


_SECTION_RE = re.compile(r"§+\s*([0-9]+(?:-[0-9]+)?(?:\.[0-9]+)?)")


def _code_section(citation: str | None) -> str | None:
    """The code section a citation names ('... Code § 19-160(b)(1)' -> '19-160')."""
    m = _SECTION_RE.search(citation or "")
    return m.group(1) if m else None


def _subdivision(citation: str | None) -> str | None:
    """The subdivision path after the section ('§ 28-202.1(2)' -> '(2)';
    '§ 28-202.1, item 1' -> '(1)'), or None when the citation names none."""
    c = citation or ""
    m = _SECTION_RE.search(c)
    if not m:
        return None
    rest = c[m.end():]
    item = re.match(r"\s*,?\s*(?:item|paragraph|subdivision)\s+([0-9a-z]+)", rest, re.I)
    if item:
        return f"({item.group(1).lower()})"
    parts = re.match(r"((?:\([0-9a-z]+\))+)", rest.strip(), re.I)
    return parts.group(1).lower() if parts else None


def _same_provision(a: dict, b: dict) -> bool:
    """Same section, and the same subdivision whenever both name one."""
    sa, sb = _subdivision(a.get("citation")), _subdivision(b.get("citation"))
    return not (sa and sb and sa != sb)


def _same_actor(a: dict, b: dict) -> bool:
    """Same duty holder: identical labels (case-blind), or one side not matched
    to a known agency (a label variant such as "the chief privacy officer" for
    OIP). Two DIFFERENT matched agencies are a transfer of the duty, not a
    duplicate, so the reprint stays as existing code under the new agency."""
    la, lb = (a.get("agency") or "").lower(), (b.get("agency") or "").lower()
    if la and la == lb:
        return True
    return not (a.get("agency_matched") and b.get("agency_matched"))


def quote_similarity(a: str, b: str) -> float:
    """Normalized text similarity: difflib.SequenceMatcher ratio on quotes
    stripped of new-matter markers, case-folded, and whitespace-collapsed.
    0.9+ is treated as "the same statutory sentence"."""
    a, b = _sim_norm(a), _sim_norm(b)
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


# Audit 6 (Sep 28 2026): measured against the 247 gold-set existing_code=
# False, verdict=correct records with markup (genuinely new duties, some with
# a short reprinted lead-in) before picking this: 0 false positives up to
# 0.30 once the digit exclusion below is in place (without it, 0.2 already
# had 3: a year and a day-count changed via the same "[old] {{new}}" shape).
# 0.30 is needed to catch every named term-substitution example.
TERM_SUBSTITUTION_FRAC_MAX = 0.30
_SUBSTITUTION_LOOKBACK = 40


def _is_pure_term_substitution(plain: str, idx: list[int], flags: list[bool],
                               quote: str, hay: str) -> bool:
    """True if every contiguous run of new-matter chars in the quote's
    located span is immediately preceded (past whitespace) by a `]` - i.e.
    the new matter is only the replacement half of a "[old] {{new}}" term
    swap, never an addition of its own. Re-locates the same span
    sweep_restated_duties.locate() finds (its match loop is small enough to
    mirror here rather than change that module, which is out of scope)."""
    needle = "".join(c for c in _squash(quote) if not c.isspace())
    at = hay.find(needle)
    if at < 0:
        return False
    span = idx[at:at + len(needle)]
    if not span:
        return False
    i, n, found = 0, len(span), False
    while i < n:
        pos = span[i]
        if flags[pos]:
            found = True
            j = i
            while j < n and flags[span[j]]:
                j += 1
            before = plain[max(0, pos - _SUBSTITUTION_LOOKBACK):pos]
            if not before.rstrip().endswith("]"):
                return False
            # A run that changes a NUMBER (a year, a day count) changes the
            # provision's substance, not just its wording ("[2017] {{2019}}",
            # "[upon the] {{within 10 days of}}": both audit 6 false
            # positives on the gold set) - but a citation renumbering
            # ("subdivision k of section 16-305" -> "subdivision b of
            # section 16-316.5", 5570512) is exactly the cosmetic rename
            # this rule should still catch, so only a BARE number, a 4-digit
            # year, or a day/month/year count is rejected, not any digit.
            run_text = plain[pos:span[j - 1] + 1]
            if (re.fullmatch(r"\s*\d+\s*", run_text)
                    or re.search(r"\b(19|20)\d{2}\b", run_text)
                    or re.search(r"\d+\s*(day|month|year)s?\b", run_text, re.I)):
                return False
            i = j
        else:
            i += 1
    return found


def reattribute_reprints(flat: list[dict], powers: list[dict],
                         law_by_id: dict) -> tuple[list, dict]:
    """Split every duty/power whose quote is 100% reprinted (new-matter
    fraction 0) into a dropped duplicate (an earlier-enacted tracked law
    already records the same duty for the same agency) or a kept
    `existing code` record. Returns (dropped_ids, restated_links)."""
    marked_text: dict[str, str] = {}
    for mid in {o["matter_id"] for o in flat + powers}:
        p = TEXT_CACHE / f"{mid}.txt"
        if p.exists():
            t = p.read_text(errors="ignore")
            if "{{" in t and AMENDED.search(t):
                marked_text[mid] = t

    parsed: dict[str, tuple] = {}          # matter_id -> (plain, hay, idx, flags, spans)
    for mid, marked in marked_text.items():
        plain, flags = split_markers(marked)
        spans = restated_spans(plain)
        hay, idx = condense(plain)
        parsed[mid] = (plain, hay, idx, flags, spans)

    # Bucket every record by the code section its citation names. A reprint
    # only duplicates a record for the SAME section: boilerplate sentences
    # recur across chapters (a courier duty in 20-1507 read like a Fair
    # Workweek duty in 20-1207; Sep 25 2026 review found 9 such false links).
    # Records with no parsable section are never dropped.
    buckets: dict[str, list[dict]] = {}
    for o in flat + powers:
        sec = _code_section(o.get("citation"))
        if sec:
            buckets.setdefault(sec, []).append(o)

    reprint_candidates = []
    for o in flat + powers:
        mid = o["matter_id"]
        if mid not in parsed:
            continue                 # no text here (CI): keep prior flags
        if o.get("restated_source") == "verdict":
            continue                 # a judged verdict outranks the text heuristic
        o.pop("restated", None)
        o.pop("origin", None)
        plain, hay, idx, flags, spans = parsed[mid]
        frac = locate(hay, idx, flags, o.get("quote") or "", spans)
        if frac == 0.0:
            reprint_candidates.append(o)
        # Audit 6 (Sep 28 2026): a term substitution ("recycling" -> "zero
        # waste", "inmate" -> "incarcerated individual") underlines only the
        # new word, so frac is a small nonzero number and the record above
        # never gets flagged, even though the sentence is reprinted code.
        # Reuses the SAME located span `locate()` finds; only the acceptance
        # threshold and the substitution check are new.
        elif frac is not None and 0 < frac <= TERM_SUBSTITUTION_FRAC_MAX and \
                _is_pure_term_substitution(plain, idx, flags, o.get("quote") or "", hay):
            reprint_candidates.append(o)

    dropped_ids: set = set()
    links: dict[str, list] = {}
    for o in reprint_candidates:
        mid = o["matter_id"]
        law = law_by_id.get(mid, {})
        my_enacted = law.get("enactment_date") or ""
        sec = _code_section(o.get("citation"))
        best = None
        for other in (buckets.get(sec, []) if sec else []):
            if other["matter_id"] == mid or not _same_actor(o, other) or not _same_provision(o, other):
                continue
            other_law = law_by_id.get(other["matter_id"], {})
            other_enacted = other_law.get("enactment_date") or ""
            if not other_enacted or not my_enacted or other_enacted >= my_enacted:
                continue          # not earlier-enacted
            sim = quote_similarity(o.get("quote"), other.get("quote"))
            if sim >= 0.9 and (best is None or other_enacted < best[1]):
                best = (other, other_enacted, sim)
        if best:
            origin, _, sim = best
            dropped_ids.add(o["obligation_id"])
            links.setdefault(mid, []).append({
                "obligation_id": o["obligation_id"],
                "kind": o.get("kind") or "duty",
                "quote": o.get("quote"),
                "agency": o.get("agency"),
                "origin_obligation_id": origin["obligation_id"],
                "origin_matter_id": origin["matter_id"],
                "origin_law": origin.get("law_number_display"),
            })
        else:
            o["restated"] = True
            o["origin"] = "existing code"

    return dropped_ids, links


def resolve_actor(matter_id: str, actors: list[str], lookup: dict,
                  agencies_by_canon: dict) -> tuple[str | None, str | None, str]:
    """Resolve an actor through overrides, then the crosswalk.

    `actors` are candidate phrasings in priority order (actor_raw first, then
    the model's actor_resolved / a previously stored agency string).
    Returns (canon, full, display_actor): canon/full are None when unmatched;
    display_actor is what the agency tag falls back to ("Unspecified" for
    vague or override-null actors, a created body's proper name otherwise)."""
    ov = ACTOR_OVERRIDES.get(str(matter_id), {})
    candidates = []
    for a in actors:
        if not a:
            continue
        candidates.append(a)
        trimmed = lead_actor(a)
        if trimmed and trimmed != a:
            candidates.append(trimmed)
    for a in candidates:
        if a in ov:
            resolved = ov[a]
            if resolved is None:
                return None, None, "Unspecified"
            main, _, parent = resolved.partition(" | parent: ")
            canon, full = match_agency(main, lookup, agencies_by_canon)
            if canon is None and parent:
                canon, full = match_agency(parent, lookup, agencies_by_canon)
            if canon:
                return canon, full, main
            # a created body with no matchable parent: keep its proper name
            return None, None, main[:1].upper() + main[1:]
    for a in candidates:
        canon, full = match_agency(a, lookup, agencies_by_canon)
        if canon:
            return canon, full, a
    if any(is_all_agencies(a) for a in candidates):
        return None, None, "All agencies"
    fallback = next((a for a in candidates if not is_vague_actor(a)), None)
    return None, None, (fallback if fallback else "Unspecified")


def match_agency(actor: str, lookup: dict[str, str],
                 agencies_by_canon: dict[str, dict]) -> tuple[str | None, str | None]:
    """Resolve a free-text actor name to (canonical_abbrev, full_name)."""
    if not actor:
        return None, None
    raw_actor = actor
    # an exact canonical code or crosswalk name wins before any stripping:
    # "Citywide (all agencies)" is itself a canonical code, and removing its
    # parenthetical left 149 records with a valid code marked unmatched
    # (profiles audit A1, Sep 30 2026)
    if actor in agencies_by_canon:
        return actor, agencies_by_canon[actor].get("full_name") or actor
    exact = lookup.get(actor.strip().lower())
    if exact:
        return exact, agencies_by_canon.get(exact, {}).get("full_name") or exact
    # drop parenthetical asides the model sometimes appends
    actor = re.sub(r"\s*\([^)]*\)", "", actor).strip()
    if not actor:
        return None, None
    candidates = [actor]
    # "the fire commissioner" / "the police commissioner"
    m = re.match(r"(?:the\s+)?(\w[\w\s]*?)\s+commissioner$", actor, re.I)
    if m:
        candidates.append(f"{m.group(1)} department")
        candidates.append(f"department of {m.group(1)}")
    # "the division of X within the department of Y" -> try the parent agency
    m = re.match(r".*\bwithin\s+(?:the\s+)?(.+)$", actor, re.I)
    if m:
        candidates.append(m.group(1))
    # "the commissioner of/for X", "the commissioner of the department of X"
    m = re.match(r"(?:the\s+)?commissioner\s+(?:of|for)\s+(.+)", actor, re.I)
    if m:
        rest = m.group(1)
        candidates.append(rest)
        if not re.search(r"\bdepartment\b", rest, re.I):
            candidates.append(f"department of {rest}")
    # "the office of X"
    m = re.match(r"(?:the\s+)?(?:mayor'?s\s+)?office\s+of\s+(.+)", actor, re.I)
    if m:
        candidates.append(f"mayor's office of {m.group(1)}")
        candidates.append(f"office of {m.group(1)}")
    # every candidate also tries with leading the/NYC/city prefixes stripped
    expanded = []
    for cand in candidates:
        expanded.append(cand)
        stripped = cand
        for _ in range(3):
            new = ACTOR_PREFIXES.sub("", stripped).strip()
            if new == stripped:
                break
            stripped = new
        if stripped and stripped != cand:
            expanded.append(stripped)
    for cand in expanded:
        canon = lookup.get(norm_lookup_key(cand))
        if canon:
            full = agencies_by_canon.get(canon, {}).get("full_name", canon)
            return canon, full

    # Last resort: an actor like "the enforcing agency (Department of
    # Consumer and Worker Protection or designated agency)" names a concrete
    # agency inside a parenthetical or an "X or Y" alternative. Match the
    # parts; accept only when exactly ONE distinct agency emerges.
    parts = []
    for m in re.finditer(r"\(([^)]+)\)", raw_actor):
        parts += re.split(r"\s+or\s+|,", m.group(1))
    parts += re.split(r"\s+or\s+|,", re.sub(r"\([^)]*\)", "", raw_actor))
    canons = set()
    for p in parts:
        p = p.strip()
        if not p or is_vague_actor(p):
            continue
        for cand in (p, ACTOR_PREFIXES.sub("", p).strip()):
            c = lookup.get(norm_lookup_key(cand))
            if c:
                canons.add(c)
                break
    if len(canons) == 1:
        canon = canons.pop()
        return canon, agencies_by_canon.get(canon, {}).get("full_name", canon)
    return None, None


def compute_date(base: str | None, offset_days: int | None) -> str | None:
    if not base:
        return None
    try:
        d = datetime.strptime(base, "%Y-%m-%d").date()
    except ValueError:
        return None
    if offset_days:
        d = d + timedelta(days=offset_days)
    return d.isoformat()


def resolve_effective_date(clause: dict, enactment_date: str | None) -> str | None:
    kind = (clause or {}).get("kind")
    if kind == "immediate":
        return enactment_date
    if kind == "days_after_enactment":
        return compute_date(enactment_date, clause.get("offset_days"))
    if kind == "fixed_date":
        return clause.get("fixed_date")
    return None


# The model phrases the same cadence several ways; collapse synonyms so the
# recurrence filters stay short and their frequency ordering meaningful.
RECURRENCE_ALIASES = {
    "every 2 years": "biennial",
    # Council drafting uses "biannual" to mean twice-yearly (verified against
    # laws pairing it with two dates per year, e.g. "each January 31 and July
    # 31"; Aug 2026 data audit). Never map it to biennial.
    "biannual": "semiannual",
    "biannually": "semiannual",
    "three times annual": "three times a year",
    "three times annually": "three times a year",
    "every 6 months": "semiannual",
    "every 180 days": "semiannual",
    "semi-annual": "semiannual",
    "twice a year": "semiannual",
    "every 90 days": "quarterly",
    "every 60 days": "every 2 months",
    "monthly and annual": "multiple schedules",
    "quarterly, semi-annual, and annual": "multiple schedules",
}


def normalize_recurrence(r: str | None) -> str:
    r = (r or "one-time").strip().lower()
    return RECURRENCE_ALIASES.get(r, r)


def sanitize_deadline(deadline_date: str | None,
                      enactment_date: str | None) -> str | None:
    """Reject impossible deadline dates.

    A law cannot set a deadline earlier than its own enactment: such dates
    are extraction artifacts (usually a historical date mentioned in the code
    section being amended) or clauses that lapsed before signing. Also rejects
    malformed dates ("12-01") and anything more than 40 years out. The
    deadline clause text is preserved on the record either way.
    """
    if not deadline_date:
        return None
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", deadline_date):
        return None
    try:
        datetime.strptime(deadline_date, "%Y-%m-%d")
    except ValueError:
        return None
    if enactment_date and deadline_date < enactment_date:
        return None
    if enactment_date and int(deadline_date[:4]) > int(enactment_date[:4]) + 40:
        return None
    return deadline_date


def resolve_deadline(dl: dict, enactment_date: str | None,
                     effective_date: str | None) -> str | None:
    kind = (dl or {}).get("kind")
    if kind == "fixed_date":
        return dl.get("fixed_date")
    if kind == "days_after_enactment":
        return compute_date(enactment_date, dl.get("offset_days"))
    if kind == "days_after_effective":
        return compute_date(effective_date, dl.get("offset_days"))
    if kind == "on_effective_date":
        return effective_date
    return None


# Sep 25 2026 audit fix: `days_after_enactment` is only right when the
# deadline text actually names enactment/"becomes law"/the effective date. A
# clause anchored to an EVENT ("receives", "receipt", "after the/such/each
# <event>") has no fixed date, no matter what the model computed one from.
_ENACT_ANCHOR = re.compile(r"enact|becomes?\s+(a\s+)?law|effective date", re.I)
# Audit 6 (Sep 28 2026): widened from "receives/receipt/after the X" to the
# other event nouns the same audit found stored as enactment/effective clocks
# ("within 7 business days of such request", 75 days "of such appointment"
# instead of enactment) - a clock the law ties to a request, receipt,
# appointment, notice, application, submission, or determination has no fixed
# date, same as the events already caught here.
_EVENT_TEXT_ANCHOR = re.compile(
    r"receives\b|receipt|after (the|such|each) [a-z]|"
    r"of (such|the|a|an) (request|receipt|appointment|notice|application|"
    r"submission|determination|complaint)\b", re.I)


def fix_event_anchored_deadline(o: dict) -> bool:
    """Downgrade a wrongly-dated event-anchored deadline in place.
    Returns True if the record changed."""
    if o.get("deadline_kind") not in ("days_after_enactment", "days_after_effective"):
        return False
    text = o.get("deadline_text") or ""
    if _ENACT_ANCHOR.search(text):
        return False
    if not _EVENT_TEXT_ANCHOR.search(text):
        return False
    # days_after_other: no fixed date, the standard enum value for a clock
    # tied to something other than enactment/effectiveness (audit 6, Sep 28
    # 2026, replacing the "event" value this fix used to write: the schema
    # and validator both already expect days_after_other for this case).
    o["deadline_kind"] = "days_after_other"
    o["deadline_date"] = None
    return True


# Two fixed calendar dates a law repeats every year ("no later than each July
# 31 and January 31 thereafter") is a semiannual cadence, not the placeholder
# "biennial"/"annual" the model sometimes stores. Only fires when BOTH dates
# recur ("thereafter"/"each year"/"annually") so a one-time two-date range
# ("between March 1 and March 15, 2025") is not mistaken for a schedule.
_TWO_FIXED_DATES = re.compile(
    r"each\s+([A-Za-z]+\s+\d{1,2})\s+and\s+([A-Za-z]+\s+\d{1,2})"
    r"\s+(?:thereafter|of each year|annually|each year)", re.I)


def fix_two_fixed_dates_semiannual(o: dict) -> bool:
    text = " ".join(filter(None, [o.get("deadline_text"), o.get("quote")]))
    if not _TWO_FIXED_DATES.search(text):
        return False
    if o.get("recurrence") == "semiannual":
        return False
    o["recurrence"] = "semiannual"
    return True


_MONTHS = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
          "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
          "december": 12}
# "annually on or before August 31", "by June 1 of each year": a calendar
# month/day the deadline recurs on, with no year of its own. Takes the LAST
# such date in the text (the recurring clause, e.g. "...2016, and annually
# thereafter on or before August 31" states the date twice; the second
# mention is the one with no year attached).
_RECURRING_CALENDAR_DATE = re.compile(
   r"\b(" + "|".join(_MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b(?!\s*,?\s*\d{4})", re.I)


def fix_fixed_date_recurring(o: dict, effective_date: str | None) -> bool:
    """Audit 5 (Sep 28 2026): deadline_kind fixed_date with a blank
    deadline_date, where the text states a recurring calendar date with no
    year ("annually on or before August 31") rather than a one-time date the
    model could read a year off of. Computes the first occurrence on or after
    the law's effective date. Returns True if the record changed."""
    if o.get("deadline_kind") != "fixed_date" or o.get("deadline_date") or not effective_date:
        return False
    text = o.get("deadline_text") or ""
    matches = list(_RECURRING_CALENDAR_DATE.finditer(text))
    if not matches:
        return False
    m = matches[-1]
    month, day = _MONTHS[m.group(1).lower()], int(m.group(2))
    try:
        eff = datetime.strptime(effective_date, "%Y-%m-%d").date()
        candidate = date(eff.year, month, day)
        if candidate < eff:
            candidate = date(eff.year + 1, month, day)
    except ValueError:
        return False
    o["deadline_date"] = candidate.isoformat()
    return True


def fix_recurring_last_date_to_first(o: dict, enactment_date: str | None,
                                     effective_date: str | None) -> bool:
    """Audit 6 (Sep 28 2026): "on or before May 15 each year until May 15,
    2025" stores the LAST year the recurring clause names as deadline_date;
    a recurring duty's due date is its FIRST occurrence, not its last. Only
    acts when the text names both a recurrence word and an end ("until"/
    "through"), so a genuinely one-time date is untouched. Reuses
    _RECURRING_CALENDAR_DATE (the year-less mention is always the first one:
    fix_fixed_date_recurring's regex excludes any date followed by a 4-digit
    year, which the stated end date always has)."""
    if o.get("deadline_kind") != "fixed_date" or not o.get("deadline_date"):
        return False
    text = o.get("deadline_text") or ""
    if not re.search(r"\b(each year|annually|annual|every year)\b", text, re.I):
        return False
    if not re.search(r"\buntil\b|\bthrough\b", text, re.I):
        return False
    matches = list(_RECURRING_CALENDAR_DATE.finditer(text))
    if not matches:
        return False
    month, day = _MONTHS[matches[0].group(1).lower()], int(matches[0].group(2))
    base = enactment_date or effective_date
    if not base:
        return False
    try:
        b = datetime.strptime(base, "%Y-%m-%d").date()
        candidate = date(b.year, month, day)
        if candidate < b:
            candidate = date(b.year + 1, month, day)
    except ValueError:
        return False
    new = candidate.isoformat()
    if new == o["deadline_date"]:
        return False
    o["deadline_date"] = new
    return True


# ── Sep 25 2026 data audit: actor fixes applied every build ────────────────
# Private parties are never government duty holders: an "approved agency" is
# a private special-inspection firm, an owner or design professional a private
# person. Their obligations are "neither" and stay out of both tables.
PRIVATE_ACTOR_RE = re.compile(
    r"^(?:the |an |a |each |any |such )?(?:approved (?:inspection )?agenc(?:y|ies)|approved third[- ]part(?:y|ies)|"
    r"(?:building |property )?owners?|registered design professionals?|design professionals?|"
    r"permit ?holders?|permittees?|licensees?|contractors?)\b", re.I)
# "the department" / "the commissioner" mean the department the amended code
# title defines (Admin Code 17-101: the department of health and mental hygiene).
TITLE_DEPARTMENT = {"16": "DSNY", "17": "DOHMH", "18": "DPR", "19": "DOT", "20": "DCWP",
                    "24": "DEP", "26": "HPD", "28": "DOB"}
GENERIC_DEPT_RE = re.compile(r"^(?:the |such |said )?(?:department|commissioner)$", re.I)
ADMIN_TITLE_RE = re.compile(r"Admin(?:istrative)?\.? Code\s*§+\s*(\d+)-", re.I)
ACTOR_ALIASES = {"the chancellor": "NYCPS", "chancellor": "NYCPS",
                 "department of human resources administration": "HRA",
                 "the department of human resources administration": "HRA"}


def fix_actor(o: dict, lookup: dict, agencies_by_canon: dict,
             stage: str = "all") -> str | None:
    """'private' when the actor is a private party; 'resolved' when the agency
    was set from the code title or an alias; None otherwise.

    `stage` lets the caller enforce the precedence order (Sep 27 2026):
      "private": only the private-actor check.
      "title": only the TITLE_DEPARTMENT/alias resolution (used AFTER a law's
        own definitions have had first shot at "the department"/"the
        commissioner", per the precedence order in the main loop).
      "all" (default): original combined behavior."""
    raw = (o.get("actor_raw") or "").strip()
    if stage in ("private", "all") and PRIVATE_ACTOR_RE.match(raw):
        return "private"
    if stage == "private":
        return None
    target = None
    if GENERIC_DEPT_RE.match(raw):
        m = ADMIN_TITLE_RE.search(o.get("citation") or "")
        if m:
            target = TITLE_DEPARTMENT.get(m.group(1))
    if not target and not o.get("agency_matched"):
        target = ACTOR_ALIASES.get(raw.lower())
    if target:
        canon, full = match_agency(target, lookup, agencies_by_canon)
        if canon and canon != o.get("agency"):
            o["agency"], o["agency_full"], o["agency_matched"] = canon, full, True
            return "resolved"
    return None


# Generic titles a law can define for itself (Sep 27 2026, audit 4): resolved
# through the SAME law's own definitions (law_definitions.definitions())
# before falling back to TITLE_DEPARTMENT or the crosswalk. "the council" is
# deliberately excluded from this generic set: unqualified it almost always
# means the City Council, which the crosswalk already matches; a law that
# means its OWN advisory council instead is handled by agency_units.json
# by_matter, which outranks this step.
GENERIC_TITLE_RE = re.compile(
    r"^(the\s+|such\s+)?(director|department|commissioner|office|board|advisory\s+board|"
    r"task\s+force|working\s+group|coordinator|executive\s+director|"
    r"administ(?:er|rat)ing\s+agency|coordinating\s+agency|designated\s+agency|"
    r"responsible\s+agency|chair(?:person)?|agency)$", re.I)


def apply_law_definitions(o: dict, defs: dict,
                          lookup: dict, agencies_by_canon: dict) -> bool:
    """Resolve a generic actor title (o['actor_raw']) through the SAME law's
    own definitions (established/defined entities found by law_definitions.
    definitions()). Only acts on a record whose actor is one of the generic
    titles GENERIC_TITLE_RE covers and that is not already matched by a
    per-law override (agency_units.json by_matter runs before this and wins).
    Sets agency_unit to the actor's own proper name when the law defines it
    as a body INSIDE or convened by the resolved agency (X's parent is Y:
    agency=Y, unit=X), rather than as a synonym for Y itself. Returns True on
    a hit."""
    if o.get("agency_matched"):
        return False
    raw = (o.get("actor_raw") or "").strip()
    if not GENERIC_TITLE_RE.match(raw):
        return False
    defs = defs or {}
    term = law_definitions.strip_articles(raw)
    entity = defs.get(term)
    if not entity:
        return False
    canon, full = match_agency(entity, lookup, agencies_by_canon)
    if not canon:
        # the definition itself may name another generic title ("the
        # department"): try the code-title path on the SAME citation once,
        # since Y is often "the department" whose meaning the amended Admin
        # Code title supplies.
        if GENERIC_DEPT_RE.match(law_definitions.strip_articles(entity)):
            m = ADMIN_TITLE_RE.search(o.get("citation") or "")
            if m:
                canon = TITLE_DEPARTMENT.get(m.group(1))
                full = agencies_by_canon.get(canon, {}).get("full_name", canon) if canon else None
        # audit 5 (Sep 28 2026): the law's OWN definition of a generic role
        # actor ("the coordinating agency", "the designated agency") often
        # reads "the agency designated by the mayor" instead of naming a real
        # agency, so match_agency finds nothing. Reuse the same signal and
        # target apply_unspecified_agency_rules already uses for this.
        if not canon and (MAYOR_DESIGNATED_RE.search(entity)
                          or re.search(r"designated by the mayor", entity, re.I)):
            canon = "Mayor's Office"
            full = agencies_by_canon.get(canon, {}).get("full_name", canon)
    if not canon:
        return False
    o["agency"], o["agency_full"], o["agency_matched"] = canon, full, True
    o["agency_source"] = "law_definition"
    # X is a body inside/convened by Y (agency != the bare generic word: the
    # law named a specific unit, not just a synonym for the parent agency)
    # the unit is the named office/body the definition points to ("the
    # coordinator of the office of civil justice" -> Office of Civil Justice),
    # never the bare title; a mayor-designated agency gets the shared label
    if MAYOR_DESIGNATED_RE.search(entity) or re.search(r"designated by the mayor", entity, re.I):
        o["agency_unit"] = "Agency designated by the mayor"
    else:
        named = re.search(r"\b((?:office|division|bureau|board|council|commission|task force|"
                          r"unit|center|centre)\s+(?:of|for|on)\s+[a-z][a-z' ,-]{2,80}?)"
                          r"(?=,|;|\s+(?:within|in|of the department|established|that|which)\b|$)",
                          entity, re.I)
        if named and match_agency(named.group(1), lookup, agencies_by_canon)[0] in (None, canon):
            _SMALL = {"of", "the", "and", "for", "on", "in", "to"}
            o["agency_unit"] = " ".join(
                w if w.lower() in _SMALL else w[:1].upper() + w[1:]
                for w in named.group(1).split())
    return True


LEFT_OUT_JSON = HERE / "left_out_log.json"


def log_left_out(rows, path=None):
    """Add this build's exclusions to the running log. A rebuild starts from the published records, so a record left out last month never
    comes back to be counted again: the log accumulates and is never rewritten from one build. Returns its size."""
    path = path or LEFT_OUT_JSON
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    seen = {(r["matter_id"], r["rule"], r["quote"]) for r in old}
    for r in rows:
        k = (r["matter_id"], r["rule"], r["quote"])
        if k not in seen:
            seen.add(k)
            old.append({**r, "first_left_out": date.today().isoformat()})
    path.write_text(json.dumps(old, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return len(old)


_CITE_SECTION = re.compile(r"\d[\w.\-]*(?:\([\w]+\))*")


def cites_differ(ca, cb) -> bool:
    """True when both citations name a section and neither names the other's
    (a prefix counts as the same: § 14-165 and § 14-165(c))."""
    sa = [x.lower() for x in _CITE_SECTION.findall(ca or "") if "-" in x or "(" in x or len(x) > 2]
    sb = [x.lower() for x in _CITE_SECTION.findall(cb or "") if "-" in x or "(" in x or len(x) > 2]
    if not sa or not sb:
        return False
    return not any(x.startswith(y) or y.startswith(x) for x in sa for y in sb)


def merge_split_list_duplicates(obs: list[dict]) -> int:
    """Merge duplicate list-item splits within one law: same agency, same
    deliverable type, one quote a sub-span of the other's sentence. Keeps the
    longest quote's record, drops the rest. Mutates `obs` in place and returns
    the number of records merged away."""
    groups: dict[tuple, list[dict]] = {}
    for o in obs:
        groups.setdefault((o.get("agency"), o.get("deliverable_type")), []).append(o)
    to_drop: set[int] = set()
    for group in groups.values():
        if len(group) < 2:
            continue
        for i, a in enumerate(group):
            if id(a) in to_drop:
                continue
            qa = alnum(a.get("quote") or "")
            if not qa:
                continue
            for b in group[i + 1:]:
                if id(b) in to_drop:
                    continue
                qb = alnum(b.get("quote") or "")
                if not qb:
                    continue
                # never merge records whose schedules differ: a semiannual
                # report and an annual one in the same sentence are two duties.
                # A date on only one side is not a difference (Dec 25 2026).
                if any((a.get(k) or None) != (b.get(k) or None)
                       for k in ("deadline_kind", "recurrence")):
                    continue
                da, db = a.get("deadline_date") or None, b.get("deadline_date") or None
                if da and db and da != db:
                    continue
                # a sentence the law prints in two sections is two duties (Dec 25
                # 2026: Local Law 5 of 2017 orders a CPR report in § 14-165(c) and
                # an AED report in (d) with the same lead-in)
                if cites_differ(a.get("citation"), b.get("citation")):
                    continue
                if qa in qb or qb in qa:
                    loser = a if len(qa) < len(qb) else b
                    keeper = b if loser is a else a
                    to_drop.add(id(loser))
                    if bool(da) != bool(db):
                        keeper["deadline_date"] = da or db
                        if not keeper.get("deadline_text") and loser.get("deadline_text"):
                            keeper["deadline_text"] = loser["deadline_text"]
                    if loser is a:      # a dropped record absorbs nothing further
                        break
    if not to_drop:
        return 0
    n = len(to_drop)
    obs[:] = [o for o in obs if id(o) not in to_drop]
    return n


# ── Claude call ───────────────────────────────────────────────────────────────

_JOINED_KEYS = {"file_number", "law_number_display", "law_title", "committee",
                "prime_sponsor", "enactment_date", "effective_date",
                "legistar_url", "law_sunset_date", "law_contingent", "quotes_restated_text", "filing"}


def committed_records(matter_id: str) -> list[dict]:
    """The law's records in the committed obligations.json + powers.json, with
    the joined law-level fields stripped (the inverse-flatten pattern)."""
    out = []
    for f, key in ((OUT_JSON, "obligations"), (POWERS_JSON, "powers")):
        if f.exists():
            out += [{k: v for k, v in o.items() if k not in _JOINED_KEYS}
                    for o in json.loads(f.read_text()).get(key, [])
                    if o.get("matter_id") == matter_id]
    return out


def guard_reextraction(res: dict, prior: list[dict]) -> dict:
    """Safety net for a re-extraction (pilot 1 recommendations, Sep 25 2026).
    1. A failed extraction, or 0 records where the committed data has some,
       keeps the prior records (flagged fallback_prior) instead of wiping them.
    2. Verified existing-code records (restated) the new pass omits are carried
       over, so re-extraction never silently loses a standing duty."""
    if not prior:
        return res
    if res.get("extraction_error") or not res.get("obligations"):
        res["fallback_prior"] = res.get("extraction_error") or "0 records"
        res["obligations"] = prior
        return res
    have = {normalize_quote(o.get("quote", ""))[:160] for o in res["obligations"]}
    n = max([len(res["obligations"])] + [int(o["obligation_id"].rsplit("-", 1)[-1])
             for o in res["obligations"]
             if str(o.get("obligation_id", "")).rsplit("-", 1)[-1].isdigit()])
    carried = 0
    for o in prior:
        if o.get("restated") and normalize_quote(o.get("quote", ""))[:160] not in have:
            n += 1
            res["obligations"].append({**o, "obligation_id": f"{res['matter_id']}-{n:02d}",
                                       "carried_over": True})
            carried += 1
    if carried:
        res["restated_carried_over"] = carried
    return res


OBLIGATIONS_MAX_TOKENS = 32000  # pilot 1 (Sep 25 2026) truncated one dense law at 16k


def _obligations_content(variable_prompt: str, retry_note: str | None = None,
                         ttl: str | None = None) -> list[dict]:
    """The fixed instructions as a cached block, then the per-law text, then
    (sync retry only) an uncached correction note."""
    content = cached_content(_FIXED_PROMPT, variable_prompt, ttl=ttl)
    if retry_note:
        content.append({"type": "text", "text": retry_note})
    return content


def _obligations_params(model: str, content: list[dict]) -> dict:
    """The request kwargs shared by the sync (messages.stream) and batch
    (messages.batches) paths, so a schema/model change only happens once."""
    return {"model": model, "max_tokens": OBLIGATIONS_MAX_TOKENS,
           "messages": [{"role": "user", "content": content}],
           "output_config": {"format": {"type": "json_schema", "schema": OBLIGATIONS_SCHEMA}}}


def _parse_obligations_message(msg) -> dict:
    USAGE.add(msg)
    if msg.stop_reason == "max_tokens":
        raise json.JSONDecodeError("output truncated at max_tokens", "", 0)
    result = json.loads(message_text(msg))
    _offset_to_days(result.get("effective_clause"))
    for o in result.get("obligations", []):
        _offset_to_days(o.get("deadline"))
    return result


def call_claude(client, model: str, variable_prompt: str, retry_note: str | None = None):
    content = _obligations_content(variable_prompt, retry_note)
    # Streamed: required for attachment-scale laws (the plain create() call
    # drops the connection on very large prompts) and harmless for normal ones.
    with client.messages.stream(**_obligations_params(model, content)) as stream:
        msg = stream.get_final_message()
    return _parse_obligations_message(msg)


# A law longer than the model can read in one pass used to be handled by
# keeping the head and the tail and dropping the middle, which silently lost
# every duty written in between. Splitting on the law's own section boundaries
# and extracting each window preserves them. The threshold is generous: only a
# dozen laws in the corpus are anywhere near it, so ordinary laws still make
# exactly one call and behave as before.
CHUNK_THRESHOLD = 400_000
CHUNK_TARGET = 350_000
CHUNK_OVERLAP = 5_000      # a duty straddling a cut must appear whole in one window
MAX_WINDOWS = 24           # beyond this, stop and shout rather than spend
_BILL_SECTION = re.compile(r"(?m)^\s*(?:§+\s*\d+|Section\s+\d+)\b")


def _safe_cut(text: str, pos: int) -> int:
    """Move a cut forward off any position that would split a {{...}} marker."""
    opened = text.rfind("{{", 0, pos)
    if opened != -1 and text.find("}}", opened) >= pos:
        closed = text.find("}}", opened)
        return closed + 2 if closed != -1 else pos
    return pos


def _safe_start(text: str, pos: int) -> int:
    """Move a window start back so it cannot begin inside a {{...}} marker.

    The overlap moves each start earlier, which can land it between "{{" and
    "}}" even when the cut itself was safe. That leaves a window holding a
    closing marker with no opening one, and the extractor then reads marked
    new matter as ordinary text.
    """
    if pos <= 0:
        return 0
    opened = text.rfind("{{", 0, pos)
    closed = text.rfind("}}", 0, pos)
    return opened if opened > closed else pos


def split_for_extraction(text: str, target: int = CHUNK_TARGET) -> list[str]:
    """Split a long law at its own section boundaries into overlapping windows.

    Windows overlap so a duty written across a cut still appears whole in one
    of them, and no cut is allowed to land inside a new-matter marker pair,
    which would strip the very signal the prompt relies on.
    """
    if len(text) <= (CHUNK_THRESHOLD if target == CHUNK_TARGET else target * 1.6):
        return [text]
    bounds = [m.start() for m in _BILL_SECTION.finditer(text)] or [0]
    if bounds[0] != 0:
        bounds.insert(0, 0)
    bounds.append(len(text))
    cuts, start = [], bounds[0]
    for i in range(1, len(bounds)):
        if bounds[i] - start >= target:
            cuts.append(_safe_cut(text, bounds[i]))
            start = bounds[i]
    chunks, prev = [], 0
    for c in cuts:
        chunks.append(text[_safe_start(text, max(0, prev - CHUNK_OVERLAP)):c])
        prev = c
    chunks.append(text[_safe_start(text, max(0, prev - CHUNK_OVERLAP)):])
    # a single section larger than the target still has to be broken up
    out = []
    for c in chunks:
        while len(c) > target * 1.6:
            cut = _safe_cut(c, target)
            start = _safe_start(c, max(0, cut - CHUNK_OVERLAP))
            if cut >= len(c) or start <= 0:
                # A new-matter block longer than the window (Sep 26 2026: 13
                # laws). Refusing to cut inside it left `c` unchanged, so this
                # loop never ended and ran the runner out of memory. Cut inside
                # the block instead, closing the marker at the end of this
                # window and reopening it at the start of the next, so both
                # still read the text as new matter.
                cut = target
                start = cut - CHUNK_OVERLAP
                out.append(c[:cut] + ("}}" if c.rfind("{{", 0, cut) > c.rfind("}}", 0, cut) else ""))
                c = ("{{" if c.rfind("{{", 0, start) > c.rfind("}}", 0, start) else "") + c[start:]
                continue
            out.append(c[:cut])
            c = c[start:]
        out.append(c)
    # every window must read as balanced new-matter markup: a window that
    # starts inside a {{...}} block gets an opening marker, one that ends
    # inside it gets a closing marker (3 windows in 3 laws, Sep 26 2026)
    fixed = []
    for c in out:
        opens, closes = c.count("{{"), c.count("}}")
        first_close, first_open = c.find("}}"), c.find("{{")
        if first_close != -1 and (first_open == -1 or first_close < first_open):
            c = "{{" + c
            opens += 1
        if opens > closes:
            c = c + "}}" * (opens - closes)
        fixed.append(c)
    return [c for c in fixed if c.strip()]


# A single pass that runs out of output tokens (pilot 2, Sep 25 2026: three
# 44-56k-char laws truncated at 32k) is retried in section windows this size.
RETRY_WINDOW_TARGET = 15_000


def extract_law(client, model: str, law: dict, text: str,
                lookup: dict, agencies_by_canon: dict,
                window_target: int | None = None) -> dict:
    variable_prompt = render_variable_prompt(law, text)

    # Long law: extract each section window, then merge. Every other law takes
    # the single-pass path below unchanged.
    windows = (split_for_extraction(text, window_target) if window_target
               else split_for_extraction(text))
    if len(windows) > 1:
        log.info(f"  long law ({len(text):,} chars): extracting in "
                 f"{len(windows)} section windows")
        if len(windows) > MAX_WINDOWS:
            log.error("%s needs %d windows, above MAX_WINDOWS=%d: refusing to "
                      "extract rather than spend unbounded tokens. Split the law "
                      "or raise the cap deliberately.",
                      law["matter_id"], len(windows), MAX_WINDOWS)
            return {"matter_id": law["matter_id"], "model": model,
                    "extracted_at": datetime.now().isoformat(timespec="seconds"),
                    "effective_clause": {"text": None},
                    "effective_date": law.get("effective_date"),
                    "windows_refused": len(windows), "obligations": []}
        subs = [extract_law(client, model, law, window, lookup, agencies_by_canon)
               for window in windows]
        return merge_window_finalized(law, text, subs)

    return _extract_law_single(client, model, law, text, variable_prompt,
                              lookup, agencies_by_canon, window_target)


def merge_window_finalized(law: dict, text: str, subs: list[dict]) -> dict:
    """Merge each window's ALREADY-FINALIZED result (finalize_extraction has
    run on each) into one law-level result. Shared by the sync windowed path
    above and --ingest (packet mode), which finalizes each window's packet
    result the same way before calling this."""
    merged, seen = [], set()
    eff_clause, eff_date = None, None
    window_errors = []
    for wi, sub in enumerate(subs, 1):
        if sub.get("extraction_error"):
            window_errors.append(f"window {wi}: {sub['extraction_error']}")
        if eff_clause is None:
            eff_clause = (sub.get("effective_clause") or {}).get("text")
        if eff_date is None:
            eff_date = sub.get("effective_date")
        for o in sub.get("obligations", []):
            key = (normalize_quote(o.get("quote", ""))[:160], o.get("citation", ""))
            if key in seen:
                continue
            seen.add(key)
            merged.append(o)
    for i, o in enumerate(merged, 1):
        o["obligation_id"] = f"{law['matter_id']}-{i:02d}"
        # labels were computed against the window's text, which can carry
        # markers the split added; recompute against the whole law
        o["kind_rule"] = classify(o.get("quote", ""), text)
        o["kind_list_item"] = is_list_item(o.get("quote", ""), text)
    return {"matter_id": law["matter_id"],
            "model": subs[0].get("model") if subs else DEFAULT_MODEL,
            "extracted_at": datetime.now().isoformat(timespec="seconds"),
            "effective_clause": {"text": eff_clause},
            "effective_date": eff_date or law.get("effective_date"),
            "windows": len(subs),
            # a failed window means records are missing: surfaced so
            # guard_reextraction keeps the prior records instead
            "extraction_error": "; ".join(window_errors) or None,
            "obligations": merged}


def _extract_law_single(client, model: str, law: dict, text: str, variable_prompt: str,
                        lookup: dict, agencies_by_canon: dict,
                        window_target: int | None) -> dict:
    """The single-pass (non-windowed) extraction: call, verify, retry once,
    finalize. Split out of extract_law() so packet mode can build the exact
    same prompt without a call, and --ingest can finalize a packet's result
    through the same path a synchronous or batch call uses."""
    op_text = operative_text(text)
    result = None
    for attempt in range(2):
        retry_note = None
        if attempt == 1 and result is not None:
            bad = [o["quote"] for o in result.get("obligations", [])
                   if not quote_present(o.get("quote", ""), text, op_text)]
            retry_note = (
                "IMPORTANT: On a previous attempt, these quotes were NOT found "
                "verbatim in the law text. Re-extract, copying each quote "
                "character-for-character from the LAW TEXT above:\n"
                + json.dumps(bad, indent=1))
        try:
            result = call_claude(client, model, variable_prompt, retry_note)
        except json.JSONDecodeError as e:
            log.warning(f"  JSON decode failed (attempt {attempt+1}): {e}")
            result = {"obligations": [], "extraction_error": str(e)}
            continue
        unverified = [o for o in result.get("obligations", [])
                      if not quote_present(o.get("quote", ""), text, op_text)]
        if not unverified:
            break
        log.warning(f"  {len(unverified)} unverified quotes (attempt {attempt+1})")

    finalized = finalize_extraction(result, law, text, op_text, lookup, agencies_by_canon, model)
    if ("max_tokens" in (result.get("extraction_error") or "") and window_target is None
            and len(text) > RETRY_WINDOW_TARGET * 1.6):
        log.info("  %s: output truncated; retrying in ~%d-char section windows",
                 law["matter_id"], RETRY_WINDOW_TARGET)
        return extract_law(client, model, law, text, lookup, agencies_by_canon,
                           window_target=RETRY_WINDOW_TARGET)
    return finalized


def finalize_extraction(result: dict, law: dict, text: str, op_text: str,
                        lookup: dict, agencies_by_canon: dict, model: str) -> dict:
    """The same post-processing for a raw model result, whatever path
    produced it (sync call_claude, or a succeeded batch item): resolve
    actors, compute deadlines, and shape the obligations list. Used by both
    the synchronous and the batch path so there is exactly one parser."""
    enactment = law.get("enactment_date") or None
    effective = resolve_effective_date(result.get("effective_clause", {}), enactment)
    obligations = []
    for i, o in enumerate(result.get("obligations", []), 1):
        quote_ok = quote_present(o.get("quote", ""), text, op_text)
        canon, full, actor = resolve_actor(
            law["matter_id"],
            [o.get("actor_raw") or "", o.get("actor_resolved") or ""],
            lookup, agencies_by_canon)
        dtype = normalize_deliverable_type(o.get("deliverable_type")) or "other"
        deadline_date = sanitize_deadline(
            resolve_deadline(o.get("deadline", {}), enactment, effective), enactment)
        obligations.append({
            "obligation_id": f"{law['matter_id']}-{i:02d}",
            "matter_id": law["matter_id"],
            "actor_raw": o.get("actor_raw", ""),
            "model_unit": (o.get("actor_unit") or "").strip() or None,
            "agency": canon or actor,
            "agency_full": full or (
                "Not specified in the law text" if actor == "Unspecified"
                else "Every city agency" if actor == "All agencies"
                else actor),
            "agency_matched": canon is not None,
            "action_summary": o.get("action_summary", ""),
            "deliverable_type": dtype,
            "citation": o.get("citation", ""),
            "quote": o.get("quote", ""),
            "quote_verified": quote_ok,
            "kind_rule": classify(o.get("quote", ""), text),
            "kind_list_item": is_list_item(o.get("quote", ""), text),
            "kind_model": o.get("provision_kind"),
            "deadline_kind": (o.get("deadline") or {}).get("kind", "none"),
            "deadline_text": (o.get("deadline") or {}).get("text"),
            "deadline_date": deadline_date,
            "recurrence": normalize_recurrence(o.get("recurrence")),
            "affected_groups": o.get("affected_groups", []),
        })
    return {
        "matter_id": law["matter_id"],
        "model": model,
        "extracted_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "effective_clause": result.get("effective_clause"),
        "effective_date": effective,
        "extraction_error": result.get("extraction_error"),
        "obligations": obligations,
    }


# ── Batch path (Sep 28 2026): one request per single-window law ─────────────
# A windowed (very long) law recurses through extract_law per window and is
# never batched: batching would need a second round-trip per window to merge,
# which defeats the point of a single overnight batch. Long laws are rare
# (MAX_WINDOWS guard) and always go through the synchronous path, batch mode
# or not.


def batchable(text: str) -> bool:
    return len(split_for_extraction(text)) <= 1


def prepare_batch_request(law: dict, text: str, model: str = DEFAULT_MODEL) -> tuple[str, dict]:
    """(custom_id, params) for one law, content cached with ttl=1h (batches
    run spread over up to an hour, longer than the default 5-minute cache)."""
    variable_prompt = render_variable_prompt(law, text)
    content = _obligations_content(variable_prompt, ttl="1h")
    return law["matter_id"], _obligations_params(model, content)


def run_extraction_batch(client, model: str, laws_and_texts: list[tuple[dict, str]],
                         lookup: dict, agencies_by_canon: dict,
                         state_path: Path, max_wait_s: int = 2 * 3600,
                         poll_s: int = 60) -> dict[str, dict] | None:
    """Batch-extract every batchable law in `laws_and_texts`; a windowed law,
    a batch item that errored or expired, or one whose result has an
    unverified quote (same standard the sync path's retry-with-note enforces),
    falls back to the synchronous extract_law() for that law only. Returns
    {matter_id: result} or None when run_batch timed out (nothing else is
    written; the state file carries the pending batch to the next run — the
    caller must call claude_batch.clear_state(state_path) once its own
    outputs are safely written, run_batch no longer does this itself)."""
    by_id = {law["matter_id"]: (law, text) for law, text in laws_and_texts}
    eligible = {mid: t for mid, (l, t) in by_id.items() if batchable(t)}
    requests = [prepare_batch_request(by_id[mid][0], t, model) for mid, t in eligible.items()]
    out = run_batch(client, requests, state_path, max_wait_s=max_wait_s, poll_s=poll_s) if requests else {}
    if out is None:
        return None
    results: dict[str, dict] = {}
    # BATCH_NO_SYNC_FALLBACK=1 (Sep 28 2026, after the API balance ran out
    # mid-fallback): collect the paid batch only. Unverified-quote results are
    # kept (the validator flags them), and every other law is left out of the
    # results so the caller keeps it queued. No synchronous call is made.
    no_fallback = os.environ.get("BATCH_NO_SYNC_FALLBACK") == "1"
    for mid, (law, text) in by_id.items():
        if mid in eligible:
            status, payload = out.get(mid, ("errored", None))
            if status == "succeeded":
                try:
                    parsed = _parse_obligations_message(payload)
                    op_text = operative_text(text)
                    unverified = [o for o in parsed.get("obligations", [])
                                 if not quote_present(o.get("quote", ""), text, op_text)]
                    if not unverified or no_fallback:
                        results[mid] = finalize_extraction(parsed, law, text, op_text,
                                                           lookup, agencies_by_canon, model)
                        continue
                    log.warning(f"  {mid}: {len(unverified)} unverified quotes in batch "
                               f"result; falling back to sync (same retry the sync path does)")
                except Exception as e:  # noqa: BLE001  fall back to sync below
                    log.warning(f"  {mid}: batch result unparseable ({e}); falling back to sync")
            else:
                log.warning(f"  {mid}: batch item {status}; falling back to sync")
        if no_fallback:
            log.warning(f"  {mid}: left queued (no sync fallback in this run)")
            continue
        results[mid] = extract_law(client, model, law, text, lookup, agencies_by_canon)
    return results


def ensure_law_text(law: dict) -> tuple[str | None, str | None]:
    """Law text for extraction: the cached file, else fetched from Legistar
    (no model, no key; same recovery as validate_obligations --fetch-missing).
    Returns (text, None) or (None, reason). CI has no text cache, so a law
    new since the last run used to be skipped silently here (Dec 3 2026: Local
    Laws 138, 164, 165, 171 of 2026 sat without records for weeks)."""
    tp = TEXT_CACHE / f"{law['matter_id']}.txt"
    if tp.exists():
        return tp.read_text(), None
    url = law.get("legistar_url")
    if not url:
        return None, "no cached text and no Legistar URL"
    try:
        import requests
        from sweep_restated_duties import fetch_marked_text, UA
        session = requests.Session()
        session.headers.update({"User-Agent": UA})
        marked = fetch_marked_text(session, url)
    except Exception as e:  # network or import failure must not abort the build
        return None, f"no cached text; Legistar fetch failed ({type(e).__name__})"
    if not marked or len(marked) < 400:
        return None, "no cached text; Legistar page carried no usable law text"
    TEXT_CACHE.mkdir(parents=True, exist_ok=True)
    tp.write_text(marked)
    log.info(f"fetched text for {law.get('law_number_display')} from Legistar ({len(marked)} chars)")
    return marked, None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--matters", nargs="+", default=None)
    ap.add_argument("--incremental", action="store_true")
    # Max-plan routine (Sep 28 2026): no API billing. --emit-packets writes
    # one prompt per law (one per WINDOW for a long law) for the routine to
    # run itself, no Anthropic key needed; --ingest decodes the routine's
    # results the same way a synchronous or batch call is decoded.
    ap.add_argument("--emit-packets", metavar="DIR", default=None)
    ap.add_argument("--ingest", metavar="DIR", default=None)
    args = ap.parse_args()

    packet_mode = args.emit_packets or args.ingest
    if not packet_mode and not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("ANTHROPIC_API_KEY not set")
    client = None
    if not packet_mode:
        import anthropic
        client = anthropic.Anthropic()

    EXTRACT_CACHE.mkdir(parents=True, exist_ok=True)
    laws = json.loads(LAWS_JSON.read_text())["laws"]
    cw = json.loads(CROSSWALK_JSON.read_text())
    lookup = cw["lookup"]
    agencies_by_canon = {a["canonical"]: a for a in cw["agencies"]}

    if args.matters:
        laws = [l for l in laws if l["matter_id"] in set(args.matters)]
    if args.limit:
        laws = laws[:args.limit]

    # Marker gate (Sep 28 2026): the Max-plan routine already extracted these
    # ids this month, so the API fallback must not call the model for them
    # again. It must NOT drop them from `laws`: that would drop their
    # records from obligations.json/powers.json/law summaries too (review,
    # Sep 28 2026). The gate only narrows select_todo()'s extraction
    # candidates below; the main per-law loop still processes every law,
    # falling back to cache/prior for a gated id exactly as it would for any
    # other already-extracted law.
    gate_ids: set[str] = set()
    if not packet_mode and os.environ.get("MAX_REFRESH_GATE") == "1":
        gate_ids = gate_done_ids(load_max_refresh(), "obligations")
        if gate_ids:
            log.info(f"MAX_REFRESH_GATE=1: {len(gate_ids)} ids done on Max "
                     f"this month will be excluded from extraction only")

    # Prior results let --incremental work in CI, where cache/ doesn't exist:
    # reconstruct per-law results from the committed obligations.json
    prior: dict[str, dict] = {}
    if args.incremental and OUT_JSON.exists():
        prev = json.loads(OUT_JSON.read_text())
        obs_by_matter: dict[str, list] = {}
        joined_keys = {"file_number", "law_number_display", "law_title",
                       "committee", "prime_sponsor", "enactment_date",
                       "effective_date", "legistar_url", "law_sunset_date",
                       "law_contingent", "quotes_restated_text", "filing"}
        # "restated"/"origin" are kept: in CI only newly fetched laws have
        # cached text, so every other law must keep its prior re-attribution
        # powers live in their own file; without them here, CI (no cache)
        # would drop every power on its next rebuild
        prev_powers = (json.loads(POWERS_JSON.read_text()).get("powers", [])
                       if POWERS_JSON.exists() else [])
        for o in prev.get("obligations", []) + prev_powers:
            obs_by_matter.setdefault(o["matter_id"], []).append(
                {k: v for k, v in o.items() if k not in joined_keys})
        judged_additions.clear_researched_dates(prev.get("laws", []))
        for l in prev.get("laws", []):
            prior[l["matter_id"]] = {
                "matter_id": l["matter_id"],
                "effective_clause": {"text": l.get("effective_clause_text")},
                "effective_date": l.get("effective_date"),
                "model": l.get("extraction_model", "unknown"),
                "obligations": obs_by_matter.get(l["matter_id"], []),
            }

    skipped_no_text: dict[str, str] = {}   # matter_id -> reason, written to obligations.json

    def select_todo() -> list[tuple[dict, str]]:
        """Laws this run would otherwise call extract_law() for: same skip
        conditions the main per-law loop below uses. Shared by packet mode
        and batch mode so there is exactly one selection rule."""
        out = []
        skipped_gated = 0
        for law in laws:
            cache_file = EXTRACT_CACHE / f"{law['matter_id']}.json"
            if args.incremental and (cache_file.exists() or law["matter_id"] in prior):
                continue
            if law["matter_id"] in gate_ids:
                skipped_gated += 1
                continue
            text, why = ensure_law_text(law)
            if text is None:
                skipped_no_text[law["matter_id"]] = why
                continue
            out.append((law, text))
        if skipped_gated:
            log.info(f"MAX_REFRESH_GATE=1: skipped {skipped_gated} ids done on Max this month")
        return out

    if packet_mode:
        d = Path(args.emit_packets or args.ingest)
        (d / "results").mkdir(parents=True, exist_ok=True)
        todo = select_todo()
        if args.emit_packets:
            emit_packets(d, todo)
            return
        done, left = ingest_packets(d, todo, lookup, agencies_by_canon, args.model)
        update_max_refresh("obligations", done, left)
        log.info(f"ingested {len(done)} laws, {len(left)} left (invalid or missing result); "
                 f"wrote {MAX_REFRESH_PATH}")
        return

    # Batch mode (CLAUDE_BATCH=1): pre-scan for the laws this run would
    # otherwise call extract_law() for (same skip conditions as the loop
    # below), submit them as ONE Message Batch, and use those results in the
    # loop instead of a per-law synchronous call. New laws (this script) and
    # the re-extraction queue (reextract_queued.py) both go through this.
    batch_results: dict[str, dict] = {}
    if os.environ.get("CLAUDE_BATCH") == "1":
        todo = select_todo()
        if todo:
            log.info(f"CLAUDE_BATCH=1: batching {len(todo)} laws")
            # 120 min: this step's share of the job's 360-min cap alongside
            # the re-extraction batch step's own 120 min wait, the DORIS/
            # member/agency rebuild steps, and the commit (workflow comment
            # has the full budget arithmetic).
            result = run_extraction_batch(client, args.model, todo, lookup,
                                          agencies_by_canon, BATCH_STATE_NEW,
                                          max_wait_s=120 * 60)
            if result is None:
                log.info("batch still pending; nothing else written this run")
                return
            batch_results = result
            for mid, res in batch_results.items():
                (EXTRACT_CACHE / f"{mid}.json").write_text(json.dumps(res, indent=1))
            clear_state(BATCH_STATE_NEW)  # only after the cache files above are safely written

    all_results = []
    for i, law in enumerate(laws, 1):
        cache_file = EXTRACT_CACHE / f"{law['matter_id']}.json"
        # cache first: renormalize_agencies.py updates the cache, so it is
        # fresher than the prior obligations.json
        if args.incremental and cache_file.exists():
            all_results.append(json.loads(cache_file.read_text()))
            continue
        if args.incremental and law["matter_id"] in prior:
            all_results.append(prior[law["matter_id"]])
            continue
        if law["matter_id"] in batch_results:
            all_results.append(batch_results[law["matter_id"]])
            continue
        text, why = ensure_law_text(law)
        if text is None:
            skipped_no_text[law["matter_id"]] = why
            log.warning(f"[{i}] SKIPPED {law['file_number']} {law.get('law_number_display')}: {why}")
            continue
        log.info(f"[{i}/{len(laws)}] {law['file_number']} "
                 f"{law['law_number_display']} ({len(text)} chars)")
        try:
            res = extract_law(client, args.model, law, text, lookup, agencies_by_canon)
        except Exception as e:
            log.error(f"  extraction failed: {e}")
            continue
        cache_file.write_text(json.dumps(res, indent=1))
        all_results.append(res)
        n = len(res["obligations"])
        nv = sum(1 for o in res["obligations"] if not o["quote_verified"])
        nm = sum(1 for o in res["obligations"] if not o["agency_matched"])
        log.info(f"  -> {n} obligations ({nv} unverified quotes, {nm} unmatched agencies)")
        time.sleep(0.5)

    # Flatten, joining law metadata the frontend needs on every record
    law_by_id = {l["matter_id"]: l for l in laws}
    excluded = []      # kind "neither": published nowhere
    left_out = []      # every record this build leaves out, with the rule that did it (L-03, Dec 24 2026)

    def leave_out(o, rule, matter_id):
        left_out.append({"matter_id": str(matter_id), "rule": rule, "agency": o.get("agency"), "quote": (o.get("quote") or "")[:300]})
    flat = []          # duties -> obligations.json
    powers = []        # powers -> powers.json
    law_summaries = []
    calendar_moved = 0
    quotes_cleaned = quotes_deleted_flagged = deadlines_event_fixed = 0
    semiannual_fixed = merged_away = recurring_dates_fixed = recurring_last_to_first_fixed = 0
    private_excluded = actors_resolved = 0
    units_applied = unspecified_resolved = definitions_applied = 0
    overrides_applied = 0
    stale_overrides: list[dict] = []
    _law_text_cache: dict[str, str] = {}
    _definitions_cache: dict[str, dict] = {}

    def definitions_by_matter(mid: str) -> dict:
        if mid not in _definitions_cache:
            if mid not in _law_text_cache:
                tp = TEXT_CACHE / f"{mid}.txt"
                _law_text_cache[mid] = tp.read_text(errors="ignore") if tp.exists() else ""
            _definitions_cache[mid] = law_definitions.definitions(_law_text_cache[mid])
        return _definitions_cache[mid]
    for res in all_results:
        law = law_by_id.get(res["matter_id"])
        if not law:
            continue
        law_summaries.append({
            **{k: law[k] for k in [
                "matter_id", "legistar_url", "file_number", "law_number",
                "law_number_display", "title", "summary", "committee",
                "sponsors", "prime_sponsor", "sponsor_count",
                "enactment_date", "legistar_indexes"]},
            "effective_date": res["effective_date"],
            "effective_clause_text": (res.get("effective_clause") or {}).get("text"),
            # which model extracted this law, kept on the row so rebuilds that
            # reconstruct a law from the committed data do not lose it
            "extraction_model": res.get("model", "unknown"),
            "obligation_count": sum(1 for o in res["obligations"] if _kind(o) == "duty"),
            "power_count": sum(1 for o in res["obligations"] if _kind(o) == "power"),
            "sunset_clause": law.get("sunset_clause"),
            "sunset_date": law.get("sunset_date"),
        })
        law_flat, law_powers = [], []
        for o in res["obligations"]:
            # guards also apply to previously cached extractions
            o["deadline_date"] = sanitize_deadline(
                o.get("deadline_date"), law.get("enactment_date"))
            o["recurrence"] = normalize_recurrence(o.get("recurrence"))
            if o.get("deliverable_type") is not None:
                o["deliverable_type"] = normalize_deliverable_type(o["deliverable_type"])
            # Step 2 mechanical fixes (Sep 25 2026 audit): quote cleanup,
            # event-anchored deadlines, two-fixed-dates-a-year recurrence.
            mid = res["matter_id"]
            # a quote stored with literal unicode escapes ("board\\u2019s") fails
            # verification; decode them and re-check (4 records, Sep 27 2026)
            if re.search(r"\\u[0-9a-fA-F]{4}", o.get("quote") or ""):
                o["quote"] = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), o["quote"])
                if mid not in _law_text_cache:
                    tp = TEXT_CACHE / f"{mid}.txt"
                    _law_text_cache[mid] = tp.read_text(errors="ignore") if tp.exists() else ""
                if _law_text_cache[mid]:
                    o["quote_verified"] = quote_present(o["quote"], _law_text_cache[mid])
                quotes_cleaned += 1
            if "{{" in (o.get("quote") or "") or re.search(r"\[[a-z]", o.get("quote") or ""):
                if mid not in _law_text_cache:
                    tp = TEXT_CACHE / f"{mid}.txt"
                    _law_text_cache[mid] = tp.read_text(errors="ignore") if tp.exists() else ""
                cleaned, has_deleted = clean_stored_quote(o.get("quote"), _law_text_cache[mid])
                if cleaned != o.get("quote"):
                    o["quote"] = cleaned
                    quotes_cleaned += 1
                if has_deleted:
                    o["quote_has_deleted_text"] = True
                    quotes_deleted_flagged += 1
            actor_fix = fix_actor(o, lookup, agencies_by_canon, stage="private")
            if actor_fix == "private":
                private_excluded += 1
                excluded.append(o["obligation_id"])
                leave_out(o, "private_party", res["matter_id"])
                continue
            o.setdefault("agency_source", "model" if o.get("agency_matched") else None)
            # resolved through pipeline/actor_overrides.json after the record was
            # stored without a source (LL 166 and LL 163 of 2026, Dec 3 2026)
            if (o.get("agency_matched") and o.get("agency_source") is None
                    and o.get("actor_raw") in ACTOR_OVERRIDES.get(str(res["matter_id"]), {})):
                o["agency_source"] = "actor_override"
            # a record an override `add` created keeps the judge's agency: the
            # rules below re-resolved it on every rebuild (Nov 2 2026, 3331734)
            if not is_override_add_product(o, mid):
                # Precedence (Sep 27 2026, audit 4): a per-law curated unit
                # (agency_units.json by_matter) outranks everything; then this
                # law's own definitions of a generic title; then the code-title
                # rule (TITLE_DEPARTMENT); then the generic curated unit map
                # (agency_units.json by_name); then the citywide/mayor rules.
                if apply_agency_units(o, mid, lookup, agencies_by_canon, stage="by_matter"):
                    units_applied += 1
                    o["agency_source"] = "unit_name"
                elif apply_law_definitions(o, definitions_by_matter(mid), lookup, agencies_by_canon):
                    definitions_applied += 1
                else:
                    title_fix = fix_actor(o, lookup, agencies_by_canon, stage="title")
                    if title_fix == "resolved":
                        actors_resolved += 1
                        o["agency_source"] = "code_title"
                if apply_agency_units(o, mid, lookup, agencies_by_canon, stage="by_name"):
                    units_applied += 1
                    if o.get("agency_source") in (None, "model"):
                        o["agency_source"] = "unit_name"
                if apply_unspecified_agency_rules(o, agencies_by_canon):
                    unspecified_resolved += 1
                    o["agency_source"] = "rule"
            # the extraction's own unit (actor_unit, Sep 27 2026 prompt) when
            # no curated rule named one and the unit is not itself an agency
            mu = o.pop("model_unit", None)
            if (mu and o.get("agency_matched") and not o.get("agency_unit")
                    and match_agency(mu, lookup, agencies_by_canon)[0] in (None, o.get("agency"))):
                o["agency_unit"] = " ".join(w if w.lower() in {"of", "the", "and", "for", "on", "in", "to"}
                                            else w[:1].upper() + w[1:] for w in mu.split())
            if fix_event_anchored_deadline(o):
                deadlines_event_fixed += 1
            if fix_two_fixed_dates_semiannual(o):
                semiannual_fixed += 1
            if fix_fixed_date_recurring(o, res.get("effective_date")):
                recurring_dates_fixed += 1
            if fix_recurring_last_date_to_first(o, law.get("enactment_date"), res.get("effective_date")):
                recurring_last_to_first_fixed += 1
            kind = _kind(o)
            if kind == "neither":        # a private party's option: in no table
                excluded.append(o["obligation_id"])
                leave_out(o, "neither_duty_nor_power", res["matter_id"])
                continue
            if kind == "power":          # a power is never due by a date
                o["deadline_kind"] = "none"
                o["deadline_date"] = None
            (law_powers if kind == "power" else law_flat).append({
                **o,
                "file_number": law["file_number"],
                "law_number_display": law["law_number_display"],
                "law_title": law["title"],
                "committee": law["committee"],
                "prime_sponsor": law["prime_sponsor"],
                "enactment_date": law["enactment_date"],
                "effective_date": res["effective_date"],
                "legistar_url": law["legistar_url"],
                "law_sunset_date": law.get("sunset_date"),
                **contingent_fields(res["matter_id"]),
                "quotes_restated_text": o["obligation_id"] in RESTATED_IDS,
                **({"filing": REPORT_FILINGS[o["obligation_id"]]}
                   if o["obligation_id"] in REPORT_FILINGS and kind == "duty" else {}),
                "kind": kind,
            })
        # record_overrides.json: applied LAST, after every agency rule above.
        # ALWAYS rebuild the duty/power split from the combined list next
        # (item 4a): `remove` mutates `combined` in place, and a `set` of
        # kind (via kind_override) can move a record between the two tables,
        # so keeping the pre-override law_flat/law_powers on a no-report run
        # would silently undo both.
        combined = law_flat + law_powers
        added, report = apply_record_overrides(combined, res["matter_id"])
        if report:
            stale_overrides.extend(report)
        for o in added:
            o["kind"] = _kind(o)
            # an added record never went through the per-record loop, so it
            # lacks the law-level fields every other record carries
            for k, v in {"matter_id": law["matter_id"], "file_number": law["file_number"],
                         "law_number_display": law["law_number_display"], "law_title": law["title"],
                         "committee": law["committee"], "prime_sponsor": law["prime_sponsor"],
                         "enactment_date": law["enactment_date"], "effective_date": res["effective_date"],
                         "legistar_url": law["legistar_url"], "law_sunset_date": law.get("sunset_date"),
                         "quotes_restated_text": False, **contingent_fields(law["matter_id"])}.items():
                o.setdefault(k, v)
            if "agency_matched" not in o:
                canon, full = match_agency(o.get("agency") or "", lookup, agencies_by_canon)
                o["agency_matched"] = canon is not None
                if canon:
                    o["agency"], o["agency_full"] = canon, full
                o.setdefault("agency_full", o.get("agency"))
                o.setdefault("agency_source", "record_override")
            tp = TEXT_CACHE / f"{law['matter_id']}.txt"
            ltext = tp.read_text(errors="ignore") if tp.exists() else None
            # an added record goes through the same quote cleaning and rule
            # label as an extracted one (Sep 28 2026: judges' quotes kept the
            # {{ }} markers, and adds carried no kind_rule); the judge's kind
            # stays the final kind through kind_override
            o["quote"], _ = clean_stored_quote(o.get("quote", ""), ltext)
            if not o.get("kind_rule"):
                o["kind_rule"] = classify(o["quote"], ltext)
            if o.get("kind") in ("duty", "power"):
                o["kind_override"] = o["kind"]
        # the remaining finalize_extraction gates (Dec 12 2026, cross-tracker
        # L-04), on EVERY record an add entry produces, including one carried
        # over from the last build (an incremental rebuild finds it already in
        # `combined`, so it never reaches the loop above): a stale
        # quote_verified or an off-list recurrence never survives, and judged
        # fields are normalized, never replaced
        _gate_text = None
        for o in combined + added:
            if not (o in added or is_override_add_product(o, res["matter_id"])):
                continue
            if _gate_text is None:
                tp = TEXT_CACHE / f"{law['matter_id']}.txt"
                _gate_text = tp.read_text(errors="ignore") if tp.exists() else ""
            if _gate_text:
                o["quote_verified"] = quote_present(o.get("quote", ""), _gate_text)
            else:
                o.setdefault("quote_verified", False)
            o.setdefault("kind_list_item", is_list_item(o.get("quote", ""), _gate_text or None))
            o.setdefault("deadline_text", None)
            if o.get("recurrence") is not None:
                o["recurrence"] = normalize_recurrence(o["recurrence"])
            if o.get("deadline_date"):
                o["deadline_date"] = sanitize_deadline(o["deadline_date"], law.get("enactment_date"))
        for o in combined:
            o["kind"] = _kind(o)
        law_flat = [o for o in combined + added if o["kind"] == "duty"]
        law_powers = [o for o in combined + added if o["kind"] == "power"]
        for o in law_powers:
            o["deadline_kind"], o["deadline_date"] = "none", None
        # calendar months and years (Tal, Dec 12 2026): a date the old 30-day
        # month / 365-day year produced from its own wording is recomputed on
        # the calendar; any other date is left alone (calendar_dates.py)
        _new_eff, _ = recalendar_law(res.get("effective_date"), (res.get("effective_clause") or {}).get("text"),
                                     law.get("enactment_date"), law_flat + law_powers)
        if _new_eff != res.get("effective_date"):
            calendar_moved += 1
            for _ls in law_summaries[::-1]:
                if _ls["matter_id"] == res["matter_id"]:
                    _ls["effective_date"] = _new_eff
                    break
            res["effective_date"] = _new_eff
        # a duty with no deadline kind keeps no date: the effective date left
        # on such records is an extraction artefact (audit 7, Sep 28 2026:
        # 2858175 R1, 5641331 R2, 5983600 R10/R12 and others)
        # dates set by overrides pass the same house rule as extracted ones
        # (Sep 28 2026 sweep: judges filled dates that precede enactment)
        for o in law_flat:
            if o.get("deadline_date"):
                o["deadline_date"] = sanitize_deadline(o["deadline_date"], law.get("enactment_date"))
        for o in law_flat:
            if (o.get("deadline_kind") in (None, "none") and o.get("deadline_date")
                    and o["deadline_date"] == o.get("effective_date")):
                o["deadline_date"] = None
        for o in law_flat:
            normalize_deadline_kind(o)
        overrides_applied += sum(len(RECORD_OVERRIDES.get(str(res["matter_id"]), {}).get(k, []))
                                 for k in ("set", "remove", "add")) if RECORD_OVERRIDES.get(str(res["matter_id"])) else 0
        merged_away += merge_split_list_duplicates(law_flat)
        merged_away += merge_split_list_duplicates(law_powers)
        flat.extend(law_flat)
        powers.extend(law_powers)

    # Sep 25 2026: re-attribute duties/powers a law only reprints from an
    # earlier tracked law (duplicates dropped, linked in restated_links.json)
    # or existing code the law carries forward (kept, flagged).
    dropped_ids, restated_links = reattribute_reprints(flat, powers, law_by_id)
    # a record an override `add` made was judged by a reader, so it is never dropped as a reprint; before Dec 29 2026 it left when cache/text held the law
    dropped_ids -= {o["obligation_id"] for o in flat + powers if o["obligation_id"] in dropped_ids and is_override_add_product(o, o["matter_id"])}
    for o in flat + powers:
        if o["obligation_id"] in dropped_ids:
            leave_out(o, "reprint_of_earlier_law", o["matter_id"])
    if dropped_ids:
        flat = [o for o in flat if o["obligation_id"] not in dropped_ids]
        powers = [o for o in powers if o["obligation_id"] not in dropped_ids]
    for o in flat + powers:
        if privacy_limit_only(o.get("quote")):
            leave_out(o, "privacy_limit_on_a_report", o["matter_id"])
    flat = [o for o in flat if not privacy_limit_only(o.get("quote"))]
    powers = [o for o in powers if not privacy_limit_only(o.get("quote"))]
    log.info("Judged additions: %d quotes given the law's words for the act, %d records given a researched effective date",
             judged_additions.add_quote_leads(flat + powers), judged_additions.add_effective_dates(flat + powers, law_summaries))
    clear_reprint_dates(flat + powers)
    restated_kept = sum(1 for o in flat + powers if o.get("restated"))
    # recomputed only for laws whose text is cached; every other law keeps
    # its saved links (CI has text only for the laws it just fetched)
    links_path = DATA / "restated_links.json"
    saved_links = json.loads(links_path.read_text()) if links_path.exists() else {}
    with_text = {mid for mid in {o["matter_id"] for o in flat + powers}
                 if (TEXT_CACHE / f"{mid}.txt").exists()}
    merged_links = {m: v for m, v in saved_links.items() if m not in with_text}
    merged_links.update(restated_links)
    restated_links = dict(sorted(merged_links.items()))   # stable order, clean diffs
    links_path.write_text(json.dumps(restated_links, indent=1, ensure_ascii=False))
    # Per-law counts exclude both dropped duplicates and kept existing-code
    # records: a law's checklist and count are what IT enacted, not what it
    # reprinted (Step 1, Sep 25 2026).
    _law_counts: dict[str, dict] = {}
    for o in flat:
        if o.get("restated"):
            continue
        _law_counts.setdefault(o["matter_id"], {"obligation_count": 0, "power_count": 0})
        _law_counts[o["matter_id"]]["obligation_count"] += 1
    for o in powers:
        if o.get("restated"):
            continue
        _law_counts.setdefault(o["matter_id"], {"obligation_count": 0, "power_count": 0})
        _law_counts[o["matter_id"]]["power_count"] += 1
    for ls in law_summaries:
        counts = _law_counts.get(ls["matter_id"], {"obligation_count": 0, "power_count": 0})
        ls["obligation_count"] = counts["obligation_count"]
        ls["power_count"] = counts["power_count"]

    log.info(f"Actor fixes: private parties excluded {private_excluded}, agencies resolved from code title or alias {actors_resolved}")
    log.info(f"Agency units: secondary-unit labels applied {units_applied}, "
             f"law definitions resolved {definitions_applied}, "
             f"unspecified-agency quote rules resolved {unspecified_resolved}")
    _stale_n = sum(1 for s in stale_overrides if s.get("status") == "stale")
    _amb_n = sum(1 for s in stale_overrides if s.get("status") == "ambiguous")
    _absent_n = sum(1 for s in stale_overrides if s.get("status") == "already_absent")
    log.info(f"Record overrides: {overrides_applied} entries applied, "
             f"{_stale_n} stale, {_amb_n} ambiguous, {_absent_n} already-absent removes")
    for s in stale_overrides[:10]:
        log.warning(f"  {s.get('status')} override: matter {s['matter_id']} action={s['action']} "
                   f"prefix={s.get('quote_prefix', '')[:60]!r}")
    log.info(f"Step 2 mechanical fixes: quotes cleaned {quotes_cleaned}, "
             f"quote_has_deleted_text {quotes_deleted_flagged}, "
             f"event-anchored deadlines fixed {deadlines_event_fixed}, "
             f"semiannual-from-two-dates {semiannual_fixed}, "
             f"recurring-calendar-dates computed {recurring_dates_fixed}, "
             f"recurring last-date corrected to first {recurring_last_to_first_fixed}, "
             f"list-item duplicates merged {merged_away}")
    log.info(f"Step 1 re-attribution: reprint candidates dropped as duplicates "
             f"{len(dropped_ids)}, kept as existing code {restated_kept}")

    # obligation_id must be unique: hand edits and cache syncs have twice
    # produced a matter with the same id on two records, which silently breaks
    # any join keyed on it (the restated-text flag, per-record links).
    from collections import Counter as _Counter
    _dupes = [i for i, c in _Counter(o["obligation_id"] for o in flat + powers).items() if c > 1]
    if _dupes:
        log.error("duplicate obligation_ids (fix the cache file, then rebuild): %s",
                  ", ".join(sorted(_dupes)))

    # Per-law model counts, not a single top-level label: a rebuild mid
    # re-extraction has laws on more than one model at once (Sep 26 2026).
    model_counts = dict(_Counter(res.get("model", "unknown") for res in all_results))

    out = {
        "generated_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "model_counts": model_counts,
        "law_count": len(law_summaries),
        "obligation_count": len(flat),
        "laws": sorted(law_summaries,
                       key=lambda l: (l.get("enactment_date") or "", l["file_number"]),
                       reverse=True),
        "obligations": flat,
        # laws in laws.json this build could not give a row (no text, no fetch);
        # the validator's law_without_records_or_reason check reads this list
        "skipped_laws": [
            {"matter_id": mid, "law_number_display": law_by_id[mid].get("law_number_display"),
             "reason": why}
            for mid, why in sorted(skipped_no_text.items()) if mid in law_by_id],
    }
    # compact separators: the file is large (8k+ obligations) and every
    # tracker page fetches it; GitHub Pages gzips it over the wire
    OUT_JSON.write_text(json.dumps(out, separators=(",", ":")))
    # small summary for pages that show headline counts (the methodology page
    # reads it instead of downloading the full obligations file)
    # DORIS counts come from the obligation records that carry a filing, the
    # same records the obligations table counts, not from report_filings.json
    # (which also lists ids that no longer exist in obligations.json).
    _filing_status = _Counter(o["filing"].get("status") for o in flat if o.get("filing"))
    # Dec 3 2026 audit: every headline count a page prints comes from here, so
    # pages carry no hardcoded numbers. Definitions:
    #   laws_in_scope          every law in laws.json (the denominator)
    #   laws_with_records      laws with at least one duty or power record
    #   doris_matched          duties whose DORIS filing status is known (unknown excluded)
    #   doris_unknown          duties matched to a DORIS mandate whose status is "unknown"
    #   reports_total          duty records typed report, less those flagged amends_existing_report
    #   reports_amending_existing  duty records typed report with that flag
    #   contingent_duties      duty records with law_contingent (contingent_laws.json)
    #   duty_distinct_sentences  distinct (law, sentence) pairs among duty records, the
    #                          figure validate_obligations.py prints in its INFO line
    #   reports_without_doris  counted reports (reports_total) with no DORIS mandate
    #                          (a report with a DORIS mandate of any status is "with")
    #   sunset_dates_passed    dated sunsets strictly before generated_at's date
    #   lapsed_recurring_duties  recurring duties (recurrence not one-time/as-needed,
    #                          the rule the timeline and workload pages use) whose
    #                          law_sunset_date is before generated_at's date
    #   dated_one_time         one-time duties with a deadline_date (the timeline's
    #                          Upcoming plus Overdue tabs)
    #   dated_all              every duty with a deadline_date (the table's count,
    #                          which adds the first due date of recurring duties)
    _today = (out.get("generated_at") or "")[:10]
    _doris_unknown = _filing_status.get("unknown", 0)
    _doris_matched = sum(_filing_status.values()) - _doris_unknown
    _reports_total, _reports_amending = report_counts(flat)
    _type_counts = _Counter(o.get("deliverable_type") for o in flat)
    _sunset_rows = [l for l in law_summaries if l.get("sunset_clause")]
    (DATA / "summary.json").write_text(json.dumps({
        "generated_at": out.get("generated_at"),
        "laws": len(law_summaries),
        "duties": len(flat),
        "powers": len(powers),
        "duty_quotes_verified": sum(1 for o in flat if o.get("quote_verified")),
        "reprinted_existing_code": sum(1 for o in flat + powers if o.get("restated")),
        "records_total": len(flat) + len(powers),
        "records_agency_matched": sum(1 for o in flat + powers if o.get("agency_matched")),
        "model_counts": out.get("model_counts"),
        "doris_matched": _doris_matched,
        "doris_unknown": _doris_unknown,
        "doris_status_counts": dict(sorted(_filing_status.items(), key=lambda x: -x[1])),
        "laws_in_scope": len(laws),
        "laws_with_records": len({o["matter_id"] for o in flat + powers}),
        "laws_with_duties": len({o["matter_id"] for o in flat}),
        "laws_with_powers": len({o["matter_id"] for o in powers}),
        "duties_agency_matched": sum(1 for o in flat if o.get("agency_matched")),
        "powers_agency_matched": sum(1 for o in powers if o.get("agency_matched")),
        "reports_total": _reports_total,
        "reports_amending_existing": _reports_amending,
        "contingent_duties": sum(1 for o in flat if o.get("law_contingent")),
        "duty_distinct_sentences": len({(o["matter_id"], lead_classes.alnum(o.get("quote"))) for o in flat}),
        "reports_without_doris": reports_without_filing(flat),
        "sunset_laws": len(_sunset_rows),
        "sunset_laws_dated": sum(1 for l in _sunset_rows if l.get("sunset_date")),
        "sunset_dates_passed": sum(1 for l in _sunset_rows
                                   if l.get("sunset_date") and l["sunset_date"] < _today),
        "lapsed_recurring_duties": sum(
            1 for o in flat
            if o.get("recurrence") not in ("one-time", "as-needed")
            and o.get("law_sunset_date") and o["law_sunset_date"] < _today),
        "type_counts": dict(sorted(((k, v) for k, v in _type_counts.items()),
                                   key=lambda kv: (-kv[1], str(kv[0])))),
        "crosswalk_variants": len(lookup),
        "dated_one_time": sum(1 for o in flat
                              if o.get("recurrence") == "one-time" and o.get("deadline_date")),
        "dated_all": sum(1 for o in flat if o.get("deadline_date")),
    }, indent=1) + "\n")
    POWERS_JSON.write_text(json.dumps({
        "generated_at": out["generated_at"],
        "model_counts": model_counts,
        "power_count": len(powers),
        "powers": powers,
    }, separators=(",", ":")))

    # Local-only analysis CSVs (gitignored). The trackers offer no data
    # downloads, members included (Tal, Sep 24 2026); these are not served.
    import csv as csvmod
    csv_path = DATA / "obligations.csv"
    csv_cols = ["law_number_display", "file_number", "agency", "agency_full",
                "agency_unit",
                "action_summary", "deliverable_type", "deadline_date",
                "deadline_text", "recurrence", "citation", "committee",
                "prime_sponsor", "enactment_date", "effective_date",
                "quote", "legistar_url",
                "filing_status", "filing_last_filed", "filing_days_late"]
    for row in flat:
        fil = row.get("filing") or {}
        row["filing_status"] = fil.get("status", "")
        row["filing_last_filed"] = fil.get("last_filed") or ""
        row["filing_days_late"] = fil.get("days_late") if fil.get("days_late") is not None else ""
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csvmod.DictWriter(f, fieldnames=csv_cols, extrasaction="ignore")
        w.writeheader()
        for o in flat:
            w.writerow(o)
    log.info(f"Wrote {csv_path}")
    powers_csv = DATA / "powers.csv"
    power_cols = [c for c in csv_cols if not c.startswith(("deadline", "filing"))]
    with open(powers_csv, "w", newline="", encoding="utf-8") as f:
        w = csvmod.DictWriter(f, fieldnames=power_cols, extrasaction="ignore")
        w.writeheader()
        for o in powers:
            w.writerow(o)
    log.info(f"Wrote {powers_csv}: {len(powers)} powers; "
             f"{len(excluded)} records classified neither (private parties' options) left out")
    n_log = log_left_out(left_out)
    log.info(f"left out of both tables this build: {len(left_out)} records; {n_log} in the log ({LEFT_OUT_JSON.name})")

    verified = sum(1 for o in flat if o["quote_verified"])
    matched = sum(1 for o in flat if o["agency_matched"])
    log.info(f"Wrote {OUT_JSON}: {len(flat)} obligations across "
             f"{len(law_summaries)} laws "
             f"({verified}/{len(flat)} quotes verified, "
             f"{matched}/{len(flat)} agencies matched)")
    log.info(USAGE.line())


if __name__ == "__main__":
    main()
