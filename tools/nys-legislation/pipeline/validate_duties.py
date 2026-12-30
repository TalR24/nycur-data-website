#!/usr/bin/env python3
"""Regression checks for the NYS duties and powers, the same classes as the Council validate_obligations.py that apply
to state law (quote present in its law text and not drawn from deleted matter, kind sorted into the right file, deadline
sanity, unique ids, agency matched share). Offline, no model calls.

    python3 validate_duties.py [--duties F] [--powers F] [--strict]
Prints HARD FAILURES: N. Hard = structural problems with an objectively right answer; soft = counts to track.
"""
import argparse, json, re, sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITE_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "CNAME").is_file())  # repo root by marker, safe across folder moves
DATA = HERE.parent / "data"
COUNCIL = SITE_ROOT / "tools/legislation/implementation/pipeline"
sys.path.insert(0, str(COUNCIL))
import extract_obligations as eo  # noqa: E402

REPO = next(p for p in HERE.parents if (p / "CNAME").is_file())
TEXT = HERE / "cache" / "text_marked"
# actor_raw that is the grammatical subject of a passive or a thing, not a body: "moneys shall be paid", "no money may be"
PASSIVE_SUBJECT = re.compile(r"^(?:the |such |said |any |all |each )?(moneys?|monies|funds?|costs?|expenses?|all revenues|revenues?|the application|applications?|withdrawals?|no\b|the addition|additions?|payments?|appropriations?|sums?|amounts?|notices?|reports?|licenses?|permits?|requests?|claims?|petitions?|bonds?|notes?|assessments?|exemptions?|taxes?)\b", re.I)
GOV_NOUN = re.compile(r"\b(department|commissioner|office|officer|board|commission|authority|agency|agencies|governor|comptroller|attorney general|court|judge|council|legislature|senate|assembly|district|town|village|city|county|counties|municipalit\w*|director|superintendent|secretary|division|bureau|trustees?|assessors?|clerk|treasurer|mayor|supervisor|corporation|university|college|school|chair\w*|president|inspector|administrator|sheriff|attorney|state|government|governing body|boces|dasny|suny|cuny)\b", re.I)
JURISDICTIONS = {"state", "local", "nyc", None}


def page_header():
    import extract_duties as ed
    return ed.PAGE_HEADER


def transfer_checks(allrec, text_of, hard, soft):
    """L-06 and L-11 (Dec 24 2026): checks the Council validator had and this one lacked. Text checks skip a law whose marked text is not on disk (CI)."""
    import extract_duties as ed
    sys.path.insert(0, str(REPO / "tools" / "legislation" / "implementation" / "pipeline"))
    from validate_obligations import event_anchored
    norm = ed._hv_norm
    same, kept = defaultdict(list), {}
    for o, fk in allrec:
        same[(o["matter_id"], fk, norm(o.get("quote")), o.get("agency"), o.get("agency_unit"), o.get("jurisdiction"), norm(o.get("actor_raw")), o.get("citation"), norm(o.get("action_summary")))].append(o["obligation_id"])
        if o.get("deadline_date") and o.get("enactment_date") and str(o["deadline_date"])[:10] < str(o["enactment_date"])[:10]:
            hard["deadline_before_signing"].append("%s %s" % (o["obligation_id"], o["deadline_date"]))
        if o.get("deadline_kind") in ("days_after_effective", "days_after_enactment") and o.get("deadline_date") and event_anchored(o.get("deadline_text")):
            soft["event_anchored_deadline_dated"].append("%s: %s" % (o["obligation_id"], (o.get("deadline_text") or "")[:70]))
        t, q = text_of(o), norm(o.get("quote"))
        if not t or not q:
            continue
        if o["matter_id"] not in kept:
            kept[o["matter_id"]] = (norm(re.sub(r"(?<!\{)\[[^\]]*\]", " ", t)), norm(t))
        live, every = kept[o["matter_id"]]
        # Dec 25 2026: a deleted expiry clause is the change itself (the authority becomes permanent), when two blind readers confirmed the record
        made_permanent = o.get("restored_by") == "two_blind_readers" and o.get("extends_existing") and re.search(r"\[[^\]]*\b(?:expire|repealed|remain in full force)\b", o.get("quote") or "", re.I)
        if q[:120] not in live and q[:120] in every and not made_permanent:
            hard["quote_inside_deleted_text"].append(o["obligation_id"])
    for ids in same.values():
        if len(ids) > 1:
            hard["identical_duplicate_records"].append(", ".join(ids))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--duties", default=None, help="a single duties file (tests); default: the per-session store data/duties/*.json")
    ap.add_argument("--powers", default=None, help="a single powers file (tests); default: data/powers/*.json")
    ap.add_argument("--text", default=str(TEXT))
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--per-session", action="store_true", help="(default when no --duties/--powers) read data/duties/*.json and data/powers/*.json, the single store")
    a = ap.parse_args()
    single = a.duties is not None or a.powers is not None
    duties = json.loads(Path(a.duties).read_text())["obligations"] if a.duties and Path(a.duties).exists() else []
    powers = json.loads(Path(a.powers).read_text())["powers"] if a.powers and Path(a.powers).exists() else []
    if a.per_session or not single:       # data/duties/{session}.json, data/powers/{session}.json (the full-scale run)
        for f in sorted((DATA / "duties").glob("*.json")):
            duties += json.loads(f.read_text())["obligations"]
        for f in sorted((DATA / "powers").glob("*.json")):
            powers += json.loads(f.read_text())["powers"]
    allrec = [(o, "duty") for o in duties] + [(o, "power") for o in powers]
    texts = {}
    hard, soft = defaultdict(list), defaultdict(list)

    def text_of(o):
        k = o["matter_id"]
        if k not in texts:
            p = Path(a.text) / (k + ".txt")
            texts[k] = p.read_text() if p.exists() else ""
        return texts[k]

    if not single:      # the per-session stores must cover the same sessions (an ingest of one session must not drop another's)
        sets = {d: {f.stem for f in (DATA / d).glob("*.json")} for d in ("duties", "powers", "reask", "dropped")}
        for d, st in sets.items():
            if st != sets["duties"]:
                hard["per_session_files_mismatch"].append("data/%s has %s, data/duties has %s" % (d, sorted(st), sorted(sets["duties"])))
        if (DATA / "duties.json").exists() or (DATA / "powers.json").exists():
            hard["legacy_pilot_file_present"].append("data/duties.json or powers.json (the per-session files are the single store)")
    for oid, n in Counter(o["obligation_id"] for o, _ in allrec).items():
        if n > 1:
            hard["duplicate_obligation_id"].append(oid)
    for o, filekind in allrec:
        oid, t = o["obligation_id"], text_of(o)
        if o.get("kind") != filekind:
            hard["kind_in_wrong_file"].append("%s kind=%s in %s file" % (oid, o.get("kind"), filekind))
        if not t.strip():            # missing or empty file only: a short special act (a few hundred characters) is a real law
            hard["law_text_missing"].append(oid)
        elif not (o.get("quote") or "").strip():
            hard["quote_empty"].append(oid)
        elif not eo.quote_present(o["quote"], t) and not (o.get("header_removed") and eo.quote_present(o["header_removed"], t) and eo.alnum(page_header().sub("", o["header_removed"])) == eo.alnum(o["quote"])):          # Dec 29 2026: a page header inside the bill text was cut from the quote
            (hard if o.get("quote_verified") else soft)["quote_not_in_law_text"].append("%s (%s)" % (oid, "flagged verified" if o.get("quote_verified") else "already unverified"))
        if o.get("quote_lead") and (not eo.quote_present(o["quote_lead"], t) or re.search(r"\{\{|\}\}|[\[\]]", o["quote_lead"])):
            hard["quote_lead_not_in_law_text"].append(oid)
        if "{{" in (o.get("quote") or "") or "}}" in (o.get("quote") or ""):
            hard["quote_carries_marker"].append(oid)
        if o.get("quote_has_deleted_text"):
            soft["quote_had_deleted_text_stripped"].append(oid)
        dd, ed = o.get("deadline_date"), o.get("enactment_date")
        if dd and ed and dd < ed and o.get("deadline_kind") != "on_effective_date":
            hard["deadline_precedes_enactment"].append("%s %s < %s" % (oid, dd, ed))
        if dd and ed and int(dd[:4]) - int(ed[:4]) > 40:
            hard["deadline_absurdly_distant"].append("%s %s" % (oid, dd))
        if filekind == "power" and (dd or o.get("deadline_kind") not in (None, "none")):
            hard["power_with_deadline"].append(oid)
        if o.get("jurisdiction") not in JURISDICTIONS:
            hard["bad_jurisdiction"].append("%s %s" % (oid, o.get("jurisdiction")))
        if re.search(r"<[^>]{3,}>", o.get("action_summary") or "") and o.get("action_summary", "").startswith("<"):
            hard["schema_placeholder_left"].append(oid)
        if o.get("effective_date") and not re.match(r"^\d{4}-\d{2}-\d{2}$", o["effective_date"]):
            hard["bad_effective_date"].append(oid)
        if o.get("holder_unnamed") and o.get("agency") == "Unspecified":      # B43: a sunset extension whose law names no holder; stored as Unspecified on purpose
            soft["holder_unnamed_sunset_extension"].append(oid)
        elif not o.get("agency_matched") and not GOV_NOUN.search(o.get("actor_raw") or ""):
            if o.get("agency") == "Unspecified" and (o.get("actor_unresolved") or re.search(r"\b(?:police|peace) officers?\b", o.get("actor_raw") or "", re.I)):      # kept as Unspecified and sent to re-ask
                soft["actor_unresolved_reasked"].append("%s: %s" % (oid, (o.get("actor_raw") or "")[:50]))
            else:
                hard["passive_subject_actor_unmatched"].append("%s: %s" % (oid, (o.get("actor_raw") or "")[:60]))
        if PASSIVE_SUBJECT.match((o.get("actor_raw") or "").strip()):
            soft["passive_subject_actor"].append("%s: %s" % (oid, (o.get("actor_raw") or "")[:60]))
        q = o.get("quote") or ""
        if filekind == "duty" and re.search(r"\b(authorized|empowered|may)\b", q, re.I) and not re.search(r"\bshall\b", q, re.I) and not re.search(r"\bmay not\b", q, re.I):
            soft["grant_wording_but_duty"].append("%s: %s" % (oid, q[:70]))
        if o.get("deadline_kind") == "on_effective_date" and not o.get("deadline_date"):
            soft["on_effective_date_null_date"].append(oid)
        if o.get("agency") == "DTF" and not re.search(r"\b(state|department of taxation and finance|commissioner of taxation|tax commission)\b", q + " " + (o.get("actor_raw") or ""), re.I):
            soft["dtf_without_state_marker"].append(oid)
        if not o.get("holder_unnamed") and not GOV_NOUN.search(o.get("actor_raw") or ""):
            soft["actor_raw_no_government_noun"].append("%s: %s" % (oid, (o.get("actor_raw") or "")[:50]))
        ag = o.get("agency") or ""
        if not o.get("agency_matched") and ag not in ("Unspecified", "All agencies"):
            soft["agency_unmatched"].append("%s: %s" % (oid, ag[:60]))
        if ag and ag not in ("Unspecified", "All agencies") and eo.is_vague_actor(ag):
            soft["agency_tag_vague"].append("%s: %s" % (oid, ag[:60]))
    transfer_checks(allrec, text_of, hard, soft)
    bylaw = defaultdict(list)
    for o, fk in allrec:
        if fk == "duty" and o.get("recurrence") == "one-time" and o.get("deliverable_type") in ("rulemaking", "plan or strategy", "program or service", "designation or staffing", "database or data publication", "notice or posting", "training", "outreach or education"):
            bylaw[o["matter_id"]].append(o)
    for mid, g in bylaw.items():
        kinds = {x.get("deadline_kind") for x in g if x.get("deadline_kind") in ("on_effective_date", "none")}
        if len(kinds) == 2:
            soft["setup_deadline_inconsistent"].append("%s: %s" % (mid, ", ".join("%s=%s" % (x["obligation_id"].rsplit("-", 1)[1], x["deadline_kind"]) for x in g)))
    # soft: a law whose only new matter is digits, dates, amounts or a place name, yet no record is an extension
    import extract_duties as ed
    byl = defaultdict(list)
    for o, _ in allrec:
        byl[o["matter_id"]].append(o)
    for mid, g in byl.items():
        t = text_of(g[0])
        blocks = [m.group(1) for m in re.finditer(r"\{\{(.*?)\}\}", t, re.S)]
        if blocks and all(ed._only_extension(b) for b in blocks) and not any(o.get("extends_existing") for o in g):
            soft["numbers_only_law_without_extends_record"].append(mid)
    ext = [o["obligation_id"] for o, _ in allrec if o.get("extends_existing")]
    n = len(allrec)
    matched = sum(1 for o, _ in allrec if o.get("agency_matched"))
    print("records: %d duties, %d powers" % (len(duties), len(powers)))
    if n:
        print("agency matched: %d of %d (%.1f%%)" % (matched, n, 100.0 * matched / n))
        print("extends_existing: %d of %d" % (len(ext), n))
        print("jurisdiction:", dict(Counter(o.get("jurisdiction") for o, _ in allrec)))
    for title, d in (("HARD", hard), ("SOFT", soft)):
        for k, v in sorted(d.items()):
            print("%5d  %s: %s" % (len(v), k, "; ".join(v[:3] if k != "passive_subject_actor" else v)))
    n_hard = sum(len(v) for v in hard.values())
    print("HARD FAILURES: %d" % n_hard)
    sys.exit(1 if (a.strict and n_hard) else 0)


if __name__ == "__main__":
    main()
