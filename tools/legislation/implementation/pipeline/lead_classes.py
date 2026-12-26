"""Lead classes from the Dec 25 2026 audit, shared by validate_obligations.py and quality/sweep_candidates.py; all are SOFT screens that need a reader, over the duties table only. Class A (repeated_sentence_same_agency) is one sentence stored twice for one agency in one law, as identical quotes or one inside the other. Class B (report_named_typed_otherwise) is a sentence that submits a report to the mayor, council, speaker or another official but is typed as something else, leaving out the posting twin of a submit-and-post sentence. Class C (presentation_typed_report) is a presentation, testimony or briefing typed as a report. Class D (report_contents_typed_report) is a sentence that adds contents to a report, without itself ordering one submitted, typed as a report. law_without_number is a law in laws.json with no local law number."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path


def alnum(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


# Records a blind reader judged right as stored (quality/leads_judged.json). A screen
# skips them so its count is the unread ones. The key holds the stored type, so a
# record whose type later changes is screened again.
_JUDGED_PATH = Path(__file__).resolve().parents[2] / "quality" / "leads_judged.json"
_JUDGED: dict | None = None


def record_key(o) -> str:
    return "|".join((str(o.get("matter_id")), o.get("agency") or "", o.get("deliverable_type") or "", alnum(o.get("quote"))[:160]))


def pair_key(a, b) -> str:
    return "|".join([str(a.get("matter_id")), a.get("agency") or ""] + sorted((alnum(a.get("quote"))[:160], alnum(b.get("quote"))[:160])))


def judged(cls: str, key: str, table: dict | None = None) -> bool:
    global _JUDGED
    if table is None:
        if _JUDGED is None:
            _JUDGED = ({k: set(v) for k, v in json.loads(_JUDGED_PATH.read_text())["judged"].items()}
                       if _JUDGED_PATH.exists() else {})
        table = _JUDGED
    return key in table.get(cls, ())


def repeated_sentence_pairs(records) -> list[tuple]:
    """(overlap, a, b) for each pair with the same matter_id and agency whose quotes repeat."""
    groups = defaultdict(list)
    for o in records:
        groups[(o["matter_id"], o["agency"])].append(o)
    pairs = []
    for g in groups.values():
        for i, a in enumerate(g):
            qa = alnum(a["quote"])
            for b in g[i + 1:]:
                qb = alnum(b["quote"])
                if not qa or not qb:
                    continue
                if judged("repeated_sentence_same_agency", pair_key(a, b)):
                    continue
                if qa == qb:
                    pairs.append(("identical", a, b))
                elif (qa in qb or qb in qa) and min(len(qa), len(qb)) >= 40:
                    pairs.append(("contained", a, b))
    return pairs


_SUBJ = r"(?:submit|transmit|deliver|issue|provide|present|furnish|file)"
_TO = r"to the (?:mayor|speaker|council|city council|public advocate|comptroller|borough president)"
_SUBMITS_TO = re.compile(r"\bshall\b[^.;]{0,120}?\b" + _SUBJ + r"\b[^.;]{0,220}?\b" + _TO + r"\b[^.;]{0,260}?\b(?:a|an|its|annual|written|quarterly)\s+(?:\w+\s+){0,3}?report\b", re.I)
_SUBMITS_REPORT = re.compile(r"\bshall\b[^.;]{0,120}?\b" + _SUBJ + r"\s+(?:a|an|its)\s+(?:\w+\s+){0,3}?report\b[^.;]{0,220}?\b" + _TO, re.I)
_COPY_OF_REPORT = re.compile(r"copy of (the|such|any) report", re.I)


def report_keys(records) -> set:
    """(matter_id, sentence, agency) of every report record, for the twin rule."""
    return {(o["matter_id"], alnum(o["quote"]), o["agency"]) for o in records if o["deliverable_type"] == "report"}


def report_named_typed_otherwise(o, report_keys) -> bool:
    q = o["quote"]
    if judged("report_named_typed_otherwise", record_key(o)):
        return False
    return (o["deliverable_type"] != "report" and not o.get("quotes_restated_text")
            and bool(_SUBMITS_TO.search(q) or _SUBMITS_REPORT.search(q))
            and not _COPY_OF_REPORT.search(q)
            and (o["matter_id"], alnum(q), o["agency"]) not in report_keys)


_PRESENTATION = re.compile(r"\bmake a presentation\b|\bshall present to\b|\bshall testify\b|\bprovide testimony\b|\bshall brief\b|\bbriefing\b", re.I)


def presentation_typed_report(o) -> bool:
    return (o["deliverable_type"] == "report" and bool(_PRESENTATION.search(o["quote"]))
            and not re.search(r"\breport\b", o["quote"], re.I))


_ACT = re.compile(r"\b(submit|transmit|deliver|publish|issue|post|file|furnish)\w*\b|\breport(s|ed)?\s+(to|annually|quarterly|monthly)\b|\bshall\s+(\w+\s+){0,2}report\b|\bprovide\w*\s+to\s+the\b", re.I)
_CONTENTS = re.compile(r"\b(report|assessment|plan|statement|study)\b[^.;]{0,80}?\bshall\s+(also\s+|further\s+)?(include|contain|set forth|identify|describe|be disaggregated|be presented)\b|\bas part of\b|\b(shall|to)\s+(also\s+)?include\w*\s+in\s+(the|such|each|its|any)\b|\bshall be included in\b|\bdisaggregated by\b", re.I)
_MODAL = re.compile(r"\b(shall|must)\b", re.I)


def report_contents_typed_report(o) -> bool:
    if o["deliverable_type"] != "report" or presentation_typed_report(o):
        return False
    if o.get("amends_existing_report"):   # read twice and flagged: stays a report, counted apart
        return False
    if judged("report_contents_typed_report", record_key(o)):
        return False
    q = o["quote"]
    if not _MODAL.search(q):          # a bare list item or fragment
        return True
    return bool(_CONTENTS.search(q)) and not _ACT.search(q)


ELECTOR_APPROVAL = re.compile(r"submitted for (the )?approval (by|of) the (qualified )?electors|approved by the electors|approval of the electors", re.I)


def missing_law_number(law) -> bool:
    return not law.get("law_number") or not law.get("law_number_display")
