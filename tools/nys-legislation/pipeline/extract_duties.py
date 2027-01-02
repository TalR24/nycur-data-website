#!/usr/bin/env python3
"""NYS Legislation Trackers, phase 2: duties and powers of State and local government from signed laws.

Runs on the Max plan as PACKETS, no API key and no model call:
    python3 extract_duties.py --emit-packets DIR   one prompt file per signed law (laws over 120,000 characters are
                                                   listed in data/deferred_long.json instead)
    (subagents answer each packet into DIR/results/<key>.json)
    python3 extract_duties.py --ingest DIR --session Y   validate, resolve agencies, write data/duties/Y.json, powers/Y.json, reask/Y.json, dropped/Y.json

Reuses the Council extractor (tools/legislation/implementation/pipeline/extract_obligations.py): its
schema, duty/power/neither definitions, quote checks, deadline arithmetic, packet emit/ingest and agency matcher. Only the
prompt wording (state and local government instead of NYC agencies) and the agency crosswalk are NYS-specific.
"""
import array, bisect, functools
import argparse, json, os, re, sys, time
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITE_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "CNAME").is_file())  # repo root by marker, safe across folder moves
DATA = HERE.parent / "data"
COUNCIL = SITE_ROOT / "tools/legislation/implementation"
sys.path.insert(0, str(COUNCIL / "pipeline"))
sys.path.insert(0, str(HERE))
import extract_obligations as eo  # noqa: E402
import law_definitions  # noqa: E402
from effective_date import parse_effective  # noqa: E402
import effective_date as efd  # noqa: E402
import chapter_lookup  # noqa: E402
import datetime as _dt  # noqa: E402
import deadline_rules  # noqa: E402
import other_state_dates  # noqa: E402
import researched_dates  # noqa: E402
import agency_resolve_nys
import parkland_conditions  # noqa: E402
from validate_duties import PASSIVE_SUBJECT  # noqa: E402  (J1 reuses the validator's detection)

MAX_CHARS = 120_000
REASK_MANUAL = HERE / "reask_manual.json"
REASK_MANUAL_DATA = DATA / "reask_manual.json"      # J7: confirmed audit misses by night, merged into data/reask on every ingest
TEXT_MARKED = HERE / "cache" / "text_marked"
EXTRACTED = HERE / "cache" / "extracted"
LOCAL_GROUPS = {"town": "Towns", "village": "Villages", "city": "Cities", "county": "Counties"}
NYC_MARKERS = re.compile(r"city of new york|new york city|\bnyc\b|mayor of the city|council of the city", re.I)


# ── Prompt: the Council prompt with NYC wording swapped for state and local government ─────────────────────────────
def _sub(s, old, new):
    if old not in s:
        raise SystemExit("Council prompt no longer contains: %r (update extract_duties.py)" % old[:60])
    return s.replace(old, new)


PROMPT_V2_RULES = HERE / "prompt_v2_rules.txt"


def build_prompt(version=1):
    """version 1 is the production prompt; version 2 adds the bullets of prompt_v2_rules.txt before '- Do not invent obligations'."""
    p = eo.EXTRACTION_PROMPT
    p = _sub(p, 'an enacted New York City local law. Extract every concrete obligation the law imposes on, and every power it grants to, a NYC GOVERNMENT entity (an agency, department, office, commission, board, or officer such as "the commissioner", "the mayor", "the department", "the office").',
             'an enacted New York State law (a chapter of the Laws of New York). Extract every concrete obligation the law imposes on, and every power it grants to, a NEW YORK GOVERNMENT entity: a State agency, department, division, office, board, commission or public authority; a statewide elected official (the governor, the comptroller, the attorney general); the courts; a LOCAL GOVERNMENT (a county, city, town, village, school district, or municipalities in general); or an officer of any of these, such as "the commissioner", "the director of the budget", "the superintendent", "the department", "the office". "The commissioner" means the State commissioner the law names or defines (for example the commissioner of health in the public health law).')
    p = _sub(p, "'the commissioner of health and mental hygiene', 'the mayor', 'a designated agency'", "'the commissioner of health', 'the governor', 'the town of hempstead', 'a designated agency'")
    p = _sub(p, "the administrative code title being amended", "the State law being amended (the public health law's 'department' is the department of health)")
    p = _sub(p, "sits inside a city agency or that a city agency convenes or staffs", "sits inside a State or local agency or that a State or local agency convenes or staffs")
    p = _sub(p, "the mayor's office when the mayor creates or appoints it and no agency is named", "the governor when the governor creates or appoints it and no agency is named")
    p = _sub(p, "e.g. 'NYC Admin. Code § 20-563.2(b)' if the law adds/amends that section, else 'Section 3 of the local law'", "e.g. 'Public Health Law § 2805-x(2)' if the act adds/amends that section, else 'Section 3 of the act'")
    p = _sub(p, "reporting to mayor/council/public", "reporting to the governor, the legislature or the public")
    p = _sub(p, "effective date of this local law", "effective date of this act")
    p = _sub(p, "Include ONLY duties of NYC government entities.", "Include ONLY duties of State government entities and local governments.")
    p = _sub(p, "(employers, landlords, businesses)", "(employers, landlords, businesses, insurers, hospitals and other private providers)")
    i = p.index("- Street co-naming laws:") if "- Street co-naming laws:" in p else p.index("- Naming laws:")          # Dec 4 2026: the Council prompt renamed this bullet (3170b488)
    j = p.index("\n", i)
    p = p[:i] + ("- Local governments and named entities: a duty or power of a local government is recorded with actor_resolved set to the group ('counties', 'cities', 'towns', 'villages', 'school districts', 'municipalities') or to the named unit exactly as the law names it ('town of hempstead'). A duty of the City of New York or of a New York City agency named in this State law (the mayor of the city of new york, the NYC department of education) is recorded too, under that name. A special act that only authorizes one named locality to do something (accept a tax-exemption application, elect a retirement provision) records a power of that locality.") + p[j:]
    p = _sub(p, "taken from Legistar's underline styling", "taken from the bill's underlined (new matter) text")
    p = _sub(p, "If a law's text carries no braces at all, fall back to the amendment rule below.", "If a law's text carries no braces at all, fall back to the amendment rule below. A section of the act that does not amend existing law (a study, a report, a local authorization, 'is hereby established', an appropriation, a free-standing finding or definition) is entirely new law: extract from it even though it carries no braces.")
    p = _sub(p, "In NYC Council drafting, text enclosed", "In New York State bill drafting, text enclosed")
    p = _sub(p, "(in Legistar's published text, the underlined portions)", "(the braced, underlined portions)")
    p = _sub(p, 'which Council drafting calls "biannual"', 'which State drafting calls "biannual"')
    p = _sub(p, 'Use kind=days_after_other with no offset, even when the clause says "within 60 days".', 'Use kind none, even when the clause says "within 60 days"; never use days_after_other without a stated period.')
    rules = [
        "- When the only new matter extends or changes an existing duty or power (a new expiry date, a changed amount or limit, an added place, district or class of things), still record it and set extends_existing true; otherwise false.",
        "- A deletion that widens an existing duty or power (striking '[born and]' or '[under the jurisdiction of the department]') is a record: set extends_existing true.",
        "- A bond cap or issuance cutoff ('shall not issue ... exceeding X', 'no bonds on or after DATE') is a duty with deadline kind none: a cutoff date is not a deadline.",
        "- actor_resolved is always the government body that holds the duty or power. In a passive sentence ('moneys may be withdrawn', 'the application shall be reviewed'), name the body that acts, usually the one the section empowers or the named locality; never the grammatical subject.",
        "- A named locality is written exactly as the law names it ('town of cornwall', 'copenhagen central school district'), without 'in the county of X'; its assessor, tax department, chief fiscal officer or governing body is that locality, never a State agency.",
        "- A duty that begins when the law takes effect (a setup duty with no stated deadline) uses deadline kind on_effective_date; a duty triggered by a request, event, precondition or 'promptly' uses kind none.",
        "- The act clause's early-rulemaking boilerplate ('rules and regulations necessary for the implementation of this act on its effective date are authorized to be made ... on or before such date') produces NO record.",
        "- Do NOT record: an exemption from a cap or residency rule that imposes nothing on a government actor, Local Finance Law useful-life entries, program goals or findings, or appropriation amount changes.",
    ]
    if version == 2:
        rules += [ln.rstrip() for ln in PROMPT_V2_RULES.read_text().splitlines() if ln.strip()]
    elif version != 1:
        raise SystemExit("unknown prompt version %r" % (version,))
    p = _sub(p, '- Do not invent obligations', "\n".join(rules) + '\n- Do not invent obligations')
    p = _sub(p, '- Do not invent obligations', '- A deadline counted from "the date this act shall have become a law" or from signing is days_after_enactment; one counted from "the effective date of this act" is days_after_effective.\n- Do not invent obligations')
    p = (p.replace("{deliverable_types}", json.dumps(eo.DELIVERABLE_TYPES))
          .replace("{recurrences}", json.dumps(eo.RECURRENCES))
          .replace("{kind_definitions}", eo.KIND_DEFINITIONS))
    p = _sub(p, "REQUIRES a NYC government agency, office, board or official", "REQUIRES a New York State or local government agency, office, board or official")
    p = _sub(p, "AUTHORIZES a NYC government agency, office, board or official", "AUTHORIZES a New York State or local government agency, office, board or official")
    p = p.replace(' Street co-naming ("the following street name is hereby designated") is a duty (DOT signage).', "")          # Dec 4 2026: the Council now calls naming 'neither' (3170b488), which also holds for State law, so its new sentence stays
    left = [m.group(0) for m in re.finditer(r"(?i:legistar)|\bNYC\b|Council|local law|\bcity agency|DOT\b", p)]
    left = [l for l in left if l.lower() != "nyc"]   # kept: my own text names the NYC department of education
    if left:
        raise SystemExit("Council wording left in the NYS prompt: %s" % sorted(set(left)))
    fixed, rest = p.split(eo._SPLIT_MARKER, 1)
    return fixed, eo._SPLIT_MARKER + rest


FIXED_PROMPT, VARIABLE_TEMPLATE = build_prompt()
import copy  # noqa: E402
SCHEMA = copy.deepcopy(eo.OBLIGATIONS_SCHEMA)       # Council schema plus one optional boolean (not required: older answers lack it)
SCHEMA["properties"]["obligations"]["items"]["properties"]["extends_existing"] = {"type": "boolean"}
SCHEMA_V2 = copy.deepcopy(SCHEMA)                   # prompt v2: optional top-level list of sentences the model judged not to be records
SCHEMA_V2["properties"]["excluded_sentences"] = {"type": "array", "items": {"type": "object", "properties": {"start": {"type": "string"}, "reason": {"type": "string"}},
                                                                            "required": ["start", "reason"], "additionalProperties": False}}
EXCLUDED_COUNT = {}                                 # law key -> number of excluded_sentences the model listed (stored on the cache file, otherwise ignored)


def render_variable_prompt(law, text):
    meta = json.dumps({k: law[k] for k in ("session", "print_no", "chapter_number", "chapter_year", "signed_date", "title", "act_clause", "law_section")}, indent=1)
    return (VARIABLE_TEMPLATE.replace("{metadata}", meta)
            .replace("{definitions}", law_definitions.defining_sentences(text) or "(none found)")
            .replace("{law_text}", text))


# ── Laws ────────────────────────────────────────────────────────────────────────────────────────────────────────
PILOT_SESSIONS = list(range(2009, 2026, 2))


def signed_laws(sessions=None):
    """Signed laws of the given sessions (default: the pilot's bills.json). Full sessions come from data/signed/{Y}.json."""
    import fetch_bills
    out = []
    if sessions is None:
        for b in json.load(open(DATA / "bills.json")):
            if b.get("chapter"):
                out.append(fetch_bills.law_record(b))
        return out
    pilot = None
    for y in sessions:
        sg = DATA / "signed" / ("%d.json" % y)
        if sg.exists():
            out += json.loads(sg.read_text())
        else:
            if pilot is None:
                pilot = signed_laws()
            out += [l for l in pilot if l["session"] == y]
    return out


# ── Long laws, answered window by window (Nov 12 2026) ──────────────────────────────────────────────────────────
# A law over MAX_CHARS, or one agents skipped as too long, is split on its section boundaries into windows
# (the shared eo.split_for_extraction with an NYS target, not a fork). Windows live in packets/{Y}/long/ with their
# own manifest and results/, so the session's ordinary packets, manifest and re-ask overlay are untouched.
LONG_TARGET = 12_000         # window text size; the fixed prompt and definitions add 20-30 KB, so a packet stays near 50 KB (agents skip packets over about 60 KB)
LONG_MIN = int(LONG_TARGET * 1.6)   # eo.split_for_extraction leaves a text this size or smaller whole
LONG_MAX_WINDOWS = 150       # Dec 23 2026 (Tal): was 60; the draw takes the fewest windows first, so the largest budget-policy bills come last. a law needing more waits (two 3.7 MB codification laws would need about 190 windows)
PACKETS_ROOT = HERE / "cache" / "packets"
LONG_NOTE = ("NOTE: the law text below is ONE WINDOW of a longer law. Extract only from this window; the other windows are answered "
             "separately and merged afterwards. The effective-date clause may not be in this window; leave it as the schema allows.\n\n")
LONG_MODEL = {}              # law key -> {normalised quote prefix: (extends_existing, actor_resolved)} gathered across windows


class long_windows:
    """Context manager: eo.split_for_extraction uses the NYS window target, so eo.emit_packets and eo.ingest_packets agree on the windows."""
    def __enter__(self):
        self._orig = eo.split_for_extraction
        orig = self._orig
        eo.split_for_extraction = lambda text, target=LONG_TARGET: orig(text, target)
        return self

    def __exit__(self, *exc):
        eo.split_for_extraction = self._orig


def split_long(text):
    with long_windows():
        return eo.split_for_extraction(text)


def long_dir(key, root=None):
    return Path(root or PACKETS_ROOT) / key.split("-")[0] / "long"


def window_names(key, n):
    return [key] if n == 1 else ["%s__w%d" % (key, i) for i in range(1, n + 1)]


def long_state(key, root=None, schema=None):
    """(windows, [answered window numbers]) of a long law from packets/{Y}/long/manifest.json; (0, []) when it has no windowed packets.
    An answer counts only when it parses and fits the schema."""
    d = long_dir(key, root)
    mf = d / "manifest.json"
    if not mf.exists():
        return 0, []
    n = json.loads(mf.read_text()).get(key, {}).get("windows", 0)
    done = []
    for i, name in enumerate(window_names(key, n), 1):
        rp = d / "results" / (name + ".json")
        if rp.exists():
            try:
                if eo.validate_against_schema(json.loads(rp.read_text()), schema or SCHEMA_V2):
                    done.append(i)
            except json.JSONDecodeError:
                pass
    return n, done


def long_answered(key, root=None):
    n, done = long_state(key, root)
    return n > 0 and len(done) == n


def render_window(law, text):
    return LONG_NOTE + render_variable_prompt(law, text)


def emit_long_packets(d, todo):
    """Windowed packets for (law, text) pairs into d (= packets/{Y}/long), footers made absolute, manifest merged with the existing entries.
    Returns {key: [window packet paths]}."""
    d = Path(d).resolve()
    (d / "results").mkdir(parents=True, exist_ok=True)
    mf = d / "manifest.json"
    before = json.loads(mf.read_text()) if mf.exists() else {}
    with long_windows():
        eo.emit_packets(d, todo, fixed_prompt=build_prompt(2)[0], render=render_window, schema=SCHEMA_V2)
    after = json.loads(mf.read_text())
    mf.write_text(json.dumps({**before, **after}, indent=1))
    out = {}
    for law, _ in todo:
        k = law["key"]
        out[k] = [d / (nm + ".txt") for nm in window_names(k, after[k]["windows"])]
        for f in out[k]:
            f.write_text(absolute_footer(f.read_text(), d / "results"))
    return out


def long_prepare(law, raw):
    """eo.ingest_packets' prepare for a window: the ordinary prepare, plus a record of each record's model fields by quote so the merged law keeps them."""
    prepare(law, raw)
    m = LONG_MODEL.setdefault(law["key"], {})
    for o in raw.get("obligations", []):
        m[eo.normalize_quote(o.get("quote", ""))[:160]] = (bool(o.get("extends_existing")), o.get("actor_resolved"))


def long_writer(mid, res):
    """write_cache for a merged long law: EXT_MODEL / ACTOR_MODEL rebuilt from the merged ids (prepare numbered them per window)."""
    m = LONG_MODEL.get(mid, {})
    ext, act = {}, {}
    for o in res.get("obligations", []):
        e, a = m.get(eo.normalize_quote(o.get("quote", ""))[:160], (False, None))
        ext[o["obligation_id"]], act[o["obligation_id"]] = e, a
    EXT_MODEL[mid], ACTOR_MODEL[mid] = ext, act
    write_cache(mid, res)


APPLY_B220 = False         # Dec 10 2026 (B220): OFF. Gold A/B better (strict 75.2->75.5) but a blind judge found 7 of 15 dropped window records real and not in the whole answer, and empty whole answers count as usable; rework as a merge
APPLY_LONG_KEEP_WHOLE = True          # Nov 20 2026: 2011-A55's five windows answered 15 obligations against 99 in its whole-law re-ask and replaced it
LONG_KEPT_WHOLE = []


def long_window_thinner(key, text, root=None):
    """True when a law short enough for one read (<= MAX_CHARS) has a valid whole-law re-ask answer with at least as many obligations as all its window answers together."""
    if len(text) > MAX_CHARS:
        return False
    yd = Path(root or PACKETS_ROOT) / key.split("-")[0]
    rp = yd / "results_reask" / (key + ".json")
    if APPLY_B220:
        # B220 (Dec 10 2026): windows lack the act's context; a law short enough for one read keeps its whole-law answer
        # (re-ask, else first answer) whenever one exists (gold: 2013-A4327 strict 97% -> 57%, 2013-A8113 real 100% -> 81% when windows replaced it)
        for cand in (rp, yd / "results" / (key + ".json")):
            if cand.exists():
                try:
                    if json.loads(cand.read_text()).get("obligations") is not None:
                        return True
                except (json.JSONDecodeError, AttributeError):
                    pass
        return False
    if not rp.exists():
        return False
    try:
        whole = len(json.loads(rp.read_text()).get("obligations") or [])
    except (json.JSONDecodeError, AttributeError):
        return False
    seen = set()          # Nov 24 2026: count unique quotes; overlapping windows repeat records (2011-S6732: 178 raw, 68 unique vs 95 whole)
    for f in (yd / "long" / "results").glob(key + "__w*.json"):
        try:
            for o in json.loads(f.read_text()).get("obligations") or []:
                seen.add(re.sub(r"[^a-z0-9]+", " ", (o.get("quote") or "").lower()).strip()[:120])
        except (json.JSONDecodeError, AttributeError):
            pass
    win = len(seen)
    return win <= whole          # Nov 23 2026: windows replace a whole-law re-ask only when they find more (2015-S5949: 103 vs 103, stored 68 vs 100)


def ingest_long(todo, root, lookup, by_canon, model, schema=None):
    """Merge the window answers of the long laws in todo (laws whose windowed answers are all present). Returns (done, left)."""
    done, left = [], []
    for law, text in todo:
        if not long_answered(law["key"], root):
            continue
        if APPLY_LONG_KEEP_WHOLE and long_window_thinner(law["key"], text, root):
            LONG_KEPT_WHOLE.append(law["key"])
            continue
        d = long_dir(law["key"], root)
        with long_windows():
            dn, lf = eo.ingest_packets(d, [(law, text)], lookup, by_canon, model, writer=long_writer, prepare=long_prepare, schema=schema or SCHEMA_V2)
        done += dn
        left += lf
    return done, left


def drop_from_deferred_skipped(keys, read_path, write_path):
    """Remove keys from deferred_skipped.json (written to write_path); returns the keys removed. Called only for laws whose windows were all ingested."""
    if not keys or not Path(read_path).exists():
        return []
    dj = json.load(open(read_path))
    gone = [x["key"] for x in dj["laws"] if x["key"] in set(keys)]
    if gone:
        dj["laws"] = [x for x in dj["laws"] if x["key"] not in set(gone)]
        dump_atomic(dj, write_path, indent=2, ensure_ascii=False)
    return gone


import contextlib


@contextlib.contextmanager
def shared_lock(folder):
    """Dec 23 2026: sessions are ingested in parallel, so the lists they share (deferred_long, deferred_skipped, reask_history) are read and rewritten under one lock."""
    import fcntl, tempfile
    name = re.sub(r"\W+", "_", str(Path(folder).resolve()))[-120:]
    with open(Path(tempfile.gettempdir()) / ("nys_ingest_%s.lock" % name), "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def dump_atomic(obj, path, **kw):
    """Write JSON to a temporary file and move it into place, so another session's ingest never reads half a file."""
    path = Path(path)
    tmp = path.with_name(".%s.%d.tmp" % (path.name, os.getpid()))
    with open(tmp, "w") as fh:
        json.dump(obj, fh, **kw)
    os.replace(tmp, path)


def merge_deferred_long(deferred, sessions, path):
    """Dec 23 2026 (B273): a per-session ingest keeps the other sessions' long laws in deferred_long.json. Until then every ingest wrote only its own
    session's list, so the nightly draw saw one session of the waiting laws (19 of 167) and the pages printed that count."""
    if not sessions or not Path(path).exists():
        return deferred
    ran = {int(y) for y in sessions}
    keep = [x for x in json.load(open(path))["laws"] if int(x["key"].split("-")[0]) not in ran]
    return sorted(keep + list(deferred), key=lambda x: (x["key"].split("-")[0], x["key"]))


def load_todo(sessions=None, packets_root=None):
    """Laws with marked text, split into (todo, deferred). A law over MAX_CHARS joins todo only when every window of its long packets is answered."""
    todo, deferred = [], []
    for law in signed_laws(sessions):
        tp = TEXT_MARKED / (law["key"] + ".txt")
        if not tp.exists():
            continue
        text = tp.read_text()
        if len(text) > MAX_CHARS and not long_answered(law["key"], packets_root):
            deferred.append({"key": law["key"], "chapter": law["chapter_number"], "year": law["chapter_year"], "chars": len(text), "title": law["title"]})
        else:
            todo.append((law, text))
    return todo, deferred


APPLY_B202 = True         # Dec 6 2026 (Tal ruling, criteria.md criterion 8): 'same date as chapter N' follows chapter N's AMENDED effective-date clause when this act amends it, even when this act is signed after N's original effective date (overrides D1 for this one case)


def b202_resolver(text, base=None):
    """B202: wrap a chapter resolver so a referenced chapter whose own act clause THIS act rewrites ('Section 4 of a chapter of the laws of 2024 ... is
    amended to read as follows: § 4. This act shall take effect [immediately] {{on the one hundred twentieth day after it shall have become a law}}')
    comes back with the amended clause computed from that chapter's signing date (effective_source amended_in_this_law)."""
    import effective_date as ed
    base = base or chapter_lookup.resolve

    def resolver(bills=None, chapter=None, year=None):
        ref = base(bills=bills, chapter=chapter, year=year)
        if not APPLY_B202 or not ref or not ref.get("effective_date") or not ref.get("signed_date") or ref.get("unresolved"):
            return ref
        for m in ed.AMENDS_CLAUSE.finditer(text or ""):
            if m.group(1):
                if int(m.group(1)) != ref.get("chapter") or int(m.group(2)) != ref.get("year"):
                    continue
            elif int(m.group(3)) != ref.get("year"):
                continue
            sent = re.sub(r"\s+", " ", re.sub(r"\[[^\]]*\]", " ", m.group(4)).replace("{{", "").replace("}}", "")).strip()
            eff, rule, _ = ed._single(sent, ed._d(ref["signed_date"]), None)
            if not eff or rule in ("same_as_chapter", "same_as_chapter_unresolved", "unparsed"):
                continue
            if eff.isoformat() == ref["effective_date"]:
                return ref
            return {**ref, "effective_date": eff.isoformat(), "original_effective_date": ref["effective_date"], "effective_source": "amended_in_this_law"}
        return ref
    resolver.b202 = APPLY_B202          # Dec 29 2026 (B297): effective_date.chapter_section_reference reads the rewritten clause under this ruling too
    return resolver


APPLY_B208 = True          # Dec 7 2026 (B208, Tal ruling): a referenced chapter already in force at signing gives the signing date + retroactive_to
APPLY_B203 = True          # Dec 7 2026 (B203): audit 20261207 A (2025-S759); 17 laws


B202_PARTIAL = re.compile(r"^\s*(?:§\s*\d+\.\s*)?This act shall take effect immediately\s*[,;]?\s*(?:provided(?:,?\s+however,?)?(?:\s+that)?:?|except\s+that|and)\s*,?\s*(?:\(a\)\s*)?"
                          r"((?:the\s+amendments?\s+.*?\s+made\s+by\s+)?sections?\s+.*?\s+of this act)\s+shall take effect on the same date", re.I | re.S)   # Dec 9 2026: 'except that', 'and', '(a)', 'the amendments ... made by section X' (2025-S8827)


B202_RETRO = re.compile(r"^\s*(?:§\s*\d+\.\s*)?This act shall take effect immediately\s*,?\s+and\s+shall\s+be\s+deemed\s+to\s+have\s+been\s+in\s+full\s+force\s+and\s+effect\s+on\s+the\s+same\s+date", re.I)


def b202_parse(text, signed_date, base=None):
    """parse_effective with B202. When the act's own clause is 'immediately; provided that section(s) X shall take effect on the same date as chapter N' and
    the amended chapter date was applied, the act keeps its own date (signing date) at the top and only section X carries the chapter's date."""
    import effective_date as ed_mod
    e = parse_effective(text, signed_date, resolver=b202_resolver(text, base) if APPLY_B202 else (base or chapter_lookup.resolve))
    ref = e.get("reference") or {}
    m = B202_PARTIAL.match(e.get("raw_clause") or "")
    if (APPLY_B202 and B202_RETRO.match(e.get("raw_clause") or "") and e.get("rule") == "same_as_chapter" and ref.get("effective_source") == "amended_in_this_law"
            and e.get("effective_date") and str(e["effective_date"]) <= str(signed_date)):          # Dec 6 2026: a chapter date after signing is a future start, not a retroactive one (2013-A8397)
        e["retroactive_to"], e["effective_date"], e["rule"] = e["effective_date"], signed_date, "immediately"      # retroactive clause: the chapter's date is only how far back it reaches
        return e
    if APPLY_B202 and m and e.get("rule") == "same_as_chapter" and (APPLY_B203 or ref.get("effective_source") == "amended_in_this_law"):
        # B203 (Dec 7 2026): the act's own "immediately" governs the rest of the act whether or not chapter N's date was amended (2025-S759, 17 laws)
        entry = {"applies_to": re.sub(r"\s+", " ", m.group(1)).strip(), "effective_date": e["effective_date"], "rule": "same_as_chapter", "effective_source": ref.get("effective_source") or "chapter_reference"}
        if ed_mod.APPLY_B234 and ref.get("partial_proviso_date"):
            entry["effective_date"], entry["effective_source"] = ref["partial_proviso_date"], "amended_in_this_law"      # B234 (Dec 21 2026): the chapter's own clause is partial; this act's sections take its proviso date (2025-S820)
        if ed_mod.APPLY_B305:          # Dec 29 2026: the same sections read from the clause by B305, with the date of the chapter that statement names (B297)
            own = next((x for x in e["section_dates"] if x.get("rule") == "same_as_chapter" and x.get("effective_date") and x["applies_to"] != entry["applies_to"] and ed_mod._entry_key(x) and ed_mod._entry_key(x) == ed_mod._entry_key(entry)), None) or \
                next((x for x in e["section_dates"] if x.get("applies_to") == entry["applies_to"] and x.get("rule") == "same_as_chapter" and x.get("effective_date")), None)
            entry = {**entry, **{k: own[k] for k in ("effective_date", "effective_source") if own and k in own}}
        e["effective_date"], e["rule"] = signed_date, "immediately"
        rest = [x for x in e["section_dates"] if x.get("applies_to") != entry["applies_to"]]
        single = [x for x in rest if ed_mod.APPLY_B297 and x.get("effective_source") == "chapter_section" and entry.get("effective_source") != "chapter_section"]      # Dec 29 2026 (B297): one section's own date is read before the date of the whole range (2025-S820)
        e["section_dates"] = single + [entry] + [x for x in rest if x not in single]
        e["other_dates"] = [entry] + [x for x in e["other_dates"] if x.get("applies_to") != entry["applies_to"]]
    if ed_mod.APPLY_B305 and m and e.get("rule") == "same_as_chapter_unresolved" and not e.get("effective_date"):
        # Dec 29 2026 (B305): 'immediately, provided however that <one provision> shall take effect on the same date as chapter 642 of 2004': the act starts at once, only that provision is open (2011-A3882)
        entry = {"applies_to": re.sub(r"\s+", " ", m.group(1)).strip(), "effective_date": None, "rule": "same_as_chapter_unresolved"}
        e["effective_date"], e["rule"] = signed_date, "immediately"
        e["section_dates"] = [entry] + [x for x in e["section_dates"] if x.get("applies_to") != entry["applies_to"]]
    if APPLY_B208 and signed_date:
        # B208 (Tal ruling, Dec 7 2026): "same as chapter N" where chapter N was already in force at signing takes the signing date;
        # chapter N's earlier date is kept as retroactive_to (how far back the law reaches). 464 laws.
        if e.get("rule") == "same_as_chapter" and e.get("effective_date") and str(e["effective_date"]) < str(signed_date) and not e.get("retroactive_to"):
            e["retroactive_to"], e["effective_date"] = e["effective_date"], signed_date
        for lst in ("section_dates", "other_dates"):
            for x in e.get(lst) or []:
                if x.get("rule") == "same_as_chapter" and x.get("effective_date") and str(x["effective_date"]) < str(signed_date) and not x.get("retroactive_to"):
                    x["retroactive_to"], x["effective_date"] = x["effective_date"], signed_date
    return e


def effective_table(laws):
    tab = {}
    for law in laws:
        text = (TEXT_MARKED / (law["key"] + ".txt")).read_text()
        if "take effect" not in text and (HERE / "cache" / "text" / (law["key"] + ".txt")).exists():       # M19: the marked text may end before the act clause
            full = (HERE / "cache" / "text" / (law["key"] + ".txt")).read_text()
            if "take effect" in full:
                text = full
        tab[law["key"]] = other_state_dates.apply(law["key"], text, b202_parse(text, law["signed_date"]), law["signed_date"])
        researched_dates.apply(law["key"], tab[law["key"]])
    for e in tab.values():          # Dec 29 2026: 'same date and manner as chapter N' reaches back as far as chapter N does (2015-S6002 with 2015-S5958)
        r = tab.get((e.get("reference") or {}).get("bill")) if e.get("rule") == "same_as_chapter" and not e.get("retroactive_to") else None
        if r and r.get("retroactive_to") and r.get("effective_date") == e.get("effective_date"):
            e["retroactive_to"] = r["retroactive_to"]
    return tab


def prepare(law, raw):
    """Replace the model's effective clause with the deterministic parse (the model still answers the schema field)."""
    if "excluded_sentences" in raw:
        EXCLUDED_COUNT[law["key"]] = EXCLUDED_COUNT.get(law["key"], 0) + len(raw["excluded_sentences"])
    ACTOR_MODEL[law["key"]] = {"%s-%02d" % (law["key"], i): o.get("actor_resolved") for i, o in enumerate(raw.get("obligations", []), 1)}
    EXT_MODEL[law["key"]] = {"%s-%02d" % (law["key"], i): bool(o.get("extends_existing")) for i, o in enumerate(raw.get("obligations", []), 1)}
    raw["effective_clause"] = parsed_clause(law["key"])


def parsed_clause(key):
    e = EFFECTIVE[key]
    if e["rule"] == "immediately":
        return {"kind": "immediate", "offset_days": None, "fixed_date": None, "text": e["raw_clause"]}
    if e["effective_date"]:
        return {"kind": "fixed_date", "offset_days": None, "fixed_date": e["effective_date"], "text": e["raw_clause"]}
    return {"kind": "other", "offset_days": None, "fixed_date": None, "text": e["raw_clause"]}


APPLY_PASSAGE_ADDITIONS = True        # Dec 25 2026 (B272): records a second reading of flagged passages found, appended after the law's own answer
APPLY_PARKLAND_CONDITIONS = True      # Dec 27 2026 (Tal): "effective only upon the condition that the town dedicate" is a duty of the town
PASSAGE_ADDITIONS = None
PASSAGE_CTX = {}          # key -> (law, marked text) of the laws being ingested


def add_passage_records(mid, res, additions=None):
    """Append the law's passage additions to its finalized answer. Existing records keep their place and number; a quote the answer already holds is skipped."""
    global PASSAGE_ADDITIONS
    if additions is None:
        if PASSAGE_ADDITIONS is None:
            f = DATA / "passage_additions.json"
            PASSAGE_ADDITIONS = json.load(open(f))["laws"] if f.exists() else {}
        additions = PASSAGE_ADDITIONS
    if not APPLY_PASSAGE_ADDITIONS or mid not in PASSAGE_CTX:
        return 0
    law, text = PASSAGE_CTX[mid]
    found = parkland_conditions.conditions(text, res["obligations"] + (additions.get(mid) or [])) if APPLY_PARKLAND_CONDITIONS else []      # Dec 27 2026: a dedication stated as a condition
    if not additions.get(mid) and not found:
        return 0
    have = {eo.alnum(o.get("quote", "")) for o in res["obligations"]}
    new = [json.loads(json.dumps(o)) for o in (additions.get(mid) or []) + found if eo.alnum(o["quote"]) not in have]
    for o in new:
        eo._offset_to_days(o.get("deadline"))
    fin = eo.finalize_extraction({"effective_clause": parsed_clause(mid), "obligations": new}, law, text, eo.operative_text(text), LOOKUP, BY_CANON, res.get("model"))["obligations"]
    last = max([int(o["obligation_id"].rsplit("-", 1)[1]) for o in res["obligations"]] or [0])
    for i, (raw, o) in enumerate(zip(new, fin), last + 1):
        o["obligation_id"] = "%s-%02d" % (mid, i)
        o["passage_reread"] = raw.get("tag") or True
        ACTOR_MODEL.setdefault(mid, {})[o["obligation_id"]] = raw.get("actor_resolved")
        EXT_MODEL.setdefault(mid, {})[o["obligation_id"]] = bool(raw.get("extends_existing"))
        res["obligations"].append(o)
    return len(fin)


# ── Agencies: NYS crosswalk first, then named local units, then (NYC markers only) the Council crosswalk ───────────
CW = json.loads((DATA / "agency_crosswalk_nys.json").read_text())
LOOKUP = CW["lookup"]
BY_CANON = {a["canonical"]: a for a in CW["agencies"]}
_NYC = json.loads((COUNCIL / "data" / "agency_crosswalk.json").read_text())
NYC_LOOKUP = _NYC["lookup"]
NYC_BY = {a["canonical"]: a for a in _NYC["agencies"]}
RESOLVE_DEPS = {"eo": eo, "LOOKUP": LOOKUP, "BY_CANON": BY_CANON, "NYC_LOOKUP": NYC_LOOKUP, "NYC_BY": NYC_BY, "NYC_MARKERS": NYC_MARKERS}
EFFECTIVE = {}
EXT_MODEL = {}
ACTOR_MODEL = {}


def _title(s):
    return agency_resolve_nys.title_case(s)


LOCALITY = [
    (re.compile(r"\b(town|village|city|county)\s+of\s+(?!the\b|new york\b)([a-z][a-z .'-]*?)(?=\s*(?:,|;|\(|\bin\s+the\b|\bwithin\b|\bwhich\b|\bthat\b|\bto\b|\band\b|\bor\b|\bis\b|\bare\b|\bshall\b|\bmay\b|\bhereby\b|$))", re.I), None),
    (re.compile(r"\b([A-Za-z][A-Za-z.'-]*(?:\s+[A-Za-z][A-Za-z.'-]*){0,3}?)\s+((?:central |union free |city |common )?school district)\b", re.I), "School districts"),
    (re.compile(r"\b([A-Za-z][A-Za-z.'-]*(?:\s+[A-Za-z][A-Za-z.'-]*){0,2}?)\s+(fire district)\b", re.I), "Fire districts"),
    (re.compile(r"\b([A-Z][A-Za-z.'-]*(?:\s+[A-Z][A-Za-z.'-]*){0,2})\s+(county)\b|\b([a-z]+)\s+(county)\b", re.I), "Counties"),
]
GENERIC_LEAD = re.compile(r"^(?:the|such|said|each|any|every|a|an|that|this|of|in|for|by|and|or|to|local|governing|county|city|town|village)$", re.I)
LOCAL_OFFICERS = re.compile(r"assessor|tax (?:office|department|receiver|collector)|governing body|board of (?:trustees|education|assessors)|town board|village board|city council|common council|county legislature|board of supervisors|mayor|supervisor|clerk|treasurer|comptroller of the (?:town|village|city|county)", re.I)


LOCAL_ACTOR_NOUN = re.compile(r"\b(?:town|city|village|county|counties|school district|district|municipalit\w*|local board|mayor|supervisors?|legislature|assessors?|clerk|treasurer)\b", re.I)
STATE_GENERIC_ACTOR = re.compile(r"^(?:the |such |said |each |any )?(?:authority|department|commissioner|division|office|superintendent)$", re.I)


OPERATIVE_CUT = re.compile(r"\s*,.*$|\s+(?:is\s+hereby|are\s+hereby|is\s+authorized|are\s+authorized|hereby|shall|may|is|are|has|have|will|authorized)\b.*$", re.I)


def trim_unit_name(name):
    """R4 (Oct 16 2026): a locality name stops before operative words and commas ('Nassau Is Hereby Authorized' -> 'Nassau')."""
    return OPERATIVE_CUT.sub("", name or "").strip(" .")


def named_locality(*texts):
    """(group, normalised unit name) for the first named locality in the texts, else None.
    'the town board of the town of cornwall, in the county of orange' -> ('Towns', 'Town of Cornwall')."""
    for t in texts:
        if not t or NYC_MARKERS.search(t):
            continue
        t = re.sub(r"\([^)]*\)", "", t)
        m = LOCALITY[0][0].search(t)
        if m:
            kind = m.group(1).lower()
            name = trim_unit_name(re.sub(r"\s+", " ", m.group(2)).strip(" ."))
            name = re.sub(r"(?:\s+(?:assessors?|board|clerk|treasurer|supervisor|tax|department|office|shall|may|is|has|will))+$", "", name, flags=re.I)
            name = re.sub(r"\s+" + kind + r"$", "", name, flags=re.I)        # "Town of Brookhaven Town"
            if APPLY_B147:          # B147 (Dec 18 2026): 'Town of Ballston on' keeps no trailing function word
                name = B147_TRAIL.sub("", name).strip()
            if kind == "county":          # S2: only New York's 62 counties
                name = agency_resolve_nys.county_name(name)
            if name and not GENERIC_LEAD.match(name.split()[0]):
                return LOCAL_GROUPS[kind], _title("%s of %s" % (kind, name))
        for rx, group in LOCALITY[1:3]:
            m = rx.search(t)
            if m:
                lead = m.group(1).strip()
                words = [w for w in lead.split() if not GENERIC_LEAD.match(w)]
                if words and not GENERIC_LEAD.match(lead.split()[-1]):
                    return group, _title(" ".join(words) + " " + m.group(2).lower())
        m = re.search(r"\b((?:[A-Z][A-Za-z.'-]*\s+){1,2})County\b", t) or re.search(r"\b([a-z]+(?:\s+[a-z]+)?)\s+county\b", t)
        if m:          # S2: '<Name> county' only when Name is one of the 62 counties ('any other entity county' is no locality)
            for k in range(len(m.group(1).split())):
                cn = agency_resolve_nys.county_name(" ".join(m.group(1).split()[k:]))
                if cn:
                    return "Counties", "County of " + cn
    return None


def attach_jurisdiction(o, quote_context=""):
    """Set agency (group, for filtering), agency_unit (the named locality), jurisdiction, org_type. Order: NYC markers,
    then a named locality, then the State crosswalk. Mutates the record."""
    names = [x for x in (o.get("actor_raw"), o.get("agency")) if x]
    o.setdefault("agency_unit", None)
    # 1. NYC first: "the New York city department of transportation" is the NYC agency, not NYSDOT
    for n in names:
        if NYC_MARKERS.search(n):
            canon, full = eo.match_agency(n, NYC_LOOKUP, NYC_BY)
            if canon:
                o.update(agency=canon, agency_full=full, agency_matched=True, jurisdiction="nyc", agency_org_type=NYC_BY[canon].get("org_type"), agency_group=None, agency_unit=None)
                return
    # 2. a named locality (or its assessor, tax office, governing body) resolves to the locality, never to a State agency
    state_hit = o.get("agency_matched") and o["agency"] in BY_CANON and BY_CANON[o["agency"]]["jurisdiction"] == "state"
    actor_text = [x for x in (o.get("actor_raw"), o.get("actor_resolved_model")) if x]
    raw_resolved = bool(o.get("agency_matched")) and o.get("agency") not in (None, "Unspecified")          # T2 (Oct 18): the actor_raw chain already resolved, so the model did not
    loc = named_locality(*actor_text)
    if not loc and (not o.get("agency_matched") or (state_hit and any(LOCAL_OFFICERS.search(x) for x in actor_text))):
        # M2 (Oct 10 2026): the quote's locality fills the actor only when the actor text names a local-government noun, or is unresolved
        # without a generic State officer noun; "the authority" / "the department" / "the commissioner" never takes a locality from the quote
        local_noun = any(LOCAL_OFFICERS.search(x) or LOCAL_ACTOR_NOUN.search(x) for x in actor_text)
        state_generic = bool(STATE_GENERIC_ACTOR.match(re.sub(r"\s+", " ", (o.get("actor_raw") or "").strip())))
        if local_noun or (not o.get("agency_matched") and not state_generic):
            loc = named_locality(o.get("quote") or "", o.get("action_summary") or "")
        elif state_generic:
            bump("m2_state_actor_keeps_state")
    if loc and (not state_hit or any(LOCAL_OFFICERS.search(x) for x in actor_text) or o["agency"] in ("DTF",)):
        group, unit = loc
        o.update(agency=group, agency_full=group, agency_matched=True, jurisdiction="local", agency_org_type="local government group", agency_group=group, agency_unit=unit)
        if (not raw_resolved and o.get("actor_raw") and not named_locality(o["actor_raw"]) and named_locality(o.get("actor_resolved_model") or "")):
            o["actor_source"] = "model_resolved"          # S1: the locality came from the model's actor, not the raw text
        return
    if o.get("agency_matched") and o["agency"] in BY_CANON:
        a = BY_CANON[o["agency"]]
        o["jurisdiction"], o["agency_org_type"] = a["jurisdiction"], a["org_type"]
        o["agency_group"] = o["agency"] if a["org_type"] == "local government group" else None
        return
    o["jurisdiction"], o["agency_org_type"], o["agency_group"] = None, None, None


LOCAL_BOE = re.compile(r"\bboards?\s+of\s+elections?\b", re.I)


def fix_local_board_of_elections(o):
    """F2 (Oct 9 2026). Election Law names the State body 'state board of elections'; a 'board of elections' or 'county/local board
    of elections' without 'state' in the actor text is the local board. Same convention as other local actors: agency = the group
    ('Boards of elections', or 'Counties' when a county is named), agency_unit = the named county, jurisdiction local."""
    if o.get("agency") != "Board of Elections":
        return False
    names = [x for x in (o.get("actor_raw"), o.get("actor_resolved_model")) if x]
    joined = " ".join(names)
    if not LOCAL_BOE.search(joined) or re.search(r"\bstate\b", joined, re.I) or NYC_MARKERS.search(joined):
        return False
    loc = named_locality(*names)
    if loc:
        group, unit = loc
        o.update(agency=group, agency_full=group, agency_matched=True, jurisdiction="local", agency_org_type="local government group", agency_group=group, agency_unit=unit)
    else:
        o.update(agency="Boards of elections", agency_full="Boards of elections", agency_matched=True, jurisdiction="local", agency_org_type="local government group", agency_group="Boards of elections", agency_unit=None)
    return True


PAREN_TAIL = re.compile(r"^(.*?)\s*\(([^()]+)\)\s*$")


def fix_parenthetical_actor(o):
    """F3 (Oct 9 2026). actor_raw 'voted ballots (board of elections)': the model annotated a passive subject with the acting body. When the
    text before the parenthesis does not itself resolve (crosswalk, named locality or a government noun) and the parenthetical does, the
    parenthetical becomes actor_raw (the model's text is kept in actor_raw_model) and the agency is resolved from it."""
    raw = (o.get("actor_raw") or "").strip()
    m = PAREN_TAIL.match(raw)
    if not m:
        return False
    pre, paren = m.group(1).strip(), m.group(2).strip()
    if not pre or not paren or len(paren.split()) > 8 or re.search(r"\d", paren):
        return False
    def resolves(x):
        return bool(eo.match_agency(x, LOOKUP, BY_CANON)[0]) or bool(named_locality(x)) or bool(GOV_ACTOR.search(x))
    if resolves(pre) or not resolves(paren):
        return False
    o["actor_raw_model"] = raw
    o["actor_raw"] = paren
    canon, full = eo.match_agency(paren, LOOKUP, BY_CANON)
    if canon:
        o.update(agency=canon, agency_full=full, agency_matched=True)
    else:
        o.update(agency=paren, agency_full=paren, agency_matched=False)
    return True


# ── extends_existing: the quote's braced new matter is only numbers, dates, number words or a place name ─────────────
_NUMW = set("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand million billion first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth twentieth thirtieth sixtieth ninetieth".split())
_DATEW = set("january february march april may june july august september october november december dollars dollar percent year years day days and".split())


def _only_extension(span):
    toks = re.findall(r"[A-Za-z0-9$%.,]+", span)
    toks = [t.strip(".,") for t in toks if t.strip(".,")]
    if not toks:
        return False
    if all(re.fullmatch(r"[$]?[\d,.]+%?", t) or t.lower() in _NUMW or t.lower() in _DATEW for t in toks) and any(not t.lower() == "and" for t in toks):
        return True
    return all(t[:1].isupper() and t.lower() not in ("the", "section", "act") for t in toks)        # a place name (HTML era keeps capitals)


@functools.lru_cache(maxsize=8)
def _new_matter_index(text):
    """(operative text, its letters and digits, each one's offset inside {{ }} new matter or -1), kept for the last few texts."""
    text = eo.operative_text(text)
    chars, flags, depth = [], array.array("l"), 0
    for m in re.finditer(r"\{\{|\}\}|[A-Za-z0-9]", text):
        g = m.group(0)
        if g == "{{": depth = 1
        elif g == "}}": depth = 0
        else:
            chars.append(g.lower()); flags.append(m.start() if depth else -1)
    return text, "".join(chars), flags


def extends_by_text(quote, text):
    """True when the quote has braced new matter and ALL of it is numbers, dates, number words or a place name."""
    q = eo.alnum(quote)
    if len(q) < 10:
        return False
    text, flat, flags = _new_matter_index(text)           # the quote omits [deleted] matter, so the search text must too
    i = flat.find(q)
    if i < 0:
        return False
    pos = [f for f in flags[i:i + len(q)] if f >= 0]
    if not pos:
        return False
    spans = []
    for m in re.finditer(r"\{\{(.*?)\}\}", text, re.S):
        if any(m.start() <= f < m.end() for f in pos):
            spans.append(m.group(1))
    return bool(spans) and all(_only_extension(sp) for sp in spans)


# ── Phase 2d mechanical rules ───────────────────────────────────────────────────────────────────────────────────────
STATS = {}


def bump(k, n=1):
    STATS[k] = STATS.get(k, 0) + n


def _mask_deleted(text):
    prev = None
    while prev != text:
        prev = text
        text = re.sub(r"\[[^\[\]]{0,4000}?\]", lambda m: " " * len(m.group(0)), text)
    return text


@functools.lru_cache(maxsize=8)
def _flat_index(text):
    """(letters and digits of the text without its [deleted] matter, their offsets), kept for the last few texts (Dec 24 2026: a law of a
    million characters was re-indexed for every record and every rule, and one close-out ran over an hour)."""
    masked = _mask_deleted(text)
    offs = array.array("L", (m.start() for m in re.finditer(r"[A-Za-z0-9]", masked)))
    return re.sub(r"[^A-Za-z0-9]+", "", masked).lower(), offs


def locate(quote, text):
    """Offset in `text` where the quote starts (ignoring markers, punctuation, case and [deleted] matter), else None."""
    q = eo.alnum(quote)
    if len(q) < 8:
        return None
    flat, offs = _flat_index(text)
    i = flat.find(q)
    return offs[i] if i >= 0 else None


APPLY_B216 = True          # Dec 21 2026 (B216 v2): act sections run 1, 2, 3 ... (also '§ 2 .' and '§ 7-a.'); a new article's own '§ 1524.' code headings are not act sections (2025-S8827, 2025-S10643, 2025-S3294)


def act_section_of(quote, text):
    """The act section a quote sits in: an int, or a string like '7-a' for a lettered act section."""
    pos = locate(quote, text)
    return None if pos is None else _section_at(pos, text)


def _section_at(pos, text):
    """The act section that offset pos of the text falls in."""
    last = None
    seq = 0
    for m in re.finditer(r"(?m)^(?:§|Section)\s*(\d+)(?:-([a-z]))?\s*\.", text):
        n, sfx = int(m.group(1)), m.group(2)
        if APPLY_B216:
            # B216 v2: the next act section is seq + 1, or a lettered one ('7-a') right after seq; anything else is a code heading inside an amendment
            if sfx:
                if n != seq:
                    continue
            elif n != seq + 1:
                continue
            else:
                seq = n
        if m.start() <= pos:
            last = "%d-%s" % (n, sfx) if sfx else n
    return last


APPLY_B215 = True          # Dec 9 2026 (B215): audits 20261209 A and B (2025-S8828)


def _section_set(applies_to):
    m = (re.match(r"\s*(?:the\s+provisions\s+of\s+)?sections?\s+(.*?)\s+of this act", applies_to, re.I | re.S) if APPLY_B215   # v2: whole act sections only; 'the amendments to X made by section N' dates one provision (judge 8/15 on v1)
         else re.match(r"\s*sections?\s+(.*?)\s+of this act", applies_to, re.I))   # B215 (Dec 9 2026): 'the provisions of sections one, two and four of this act' (2025-S8828)
    if not m:
        return set()
    out = set()
    from effective_date import words_to_int
    for part in re.split(r",|\band\b", m.group(1)):
        part = re.sub(r"^sections?\s+", "", part.strip(), flags=re.I)
        rng = re.match(r"^(.+?)\s+through\s+(.+)$", part)          # Dec 24 2026: 'one hundred ten through one hundred twelve'
        lo, hi = (words_to_int(rng.group(1)), words_to_int(rng.group(2))) if rng else (None, None)
        if lo and hi and lo < hi <= lo + 200:
            out |= set(range(lo, hi + 1))
            continue
        lm = re.match(r"^([\w\s-]+?)-([a-z])$", part) if APPLY_B216 else None        # B216 v2: 'seven-a' is act section '7-a'
        n = words_to_int(lm.group(1)) if lm else (words_to_int(part) if part else None)
        if n:
            out.add("%d-%s" % (n, lm.group(2)) if lm else n)
    return out


APPLY_SECTION_EXPIRY = True          # Dec 30 2026: 'sections three through ten, twelve, thirteen and fourteen of this act shall expire July 1, 2016 ... except that subdivisions 2 and 3 of section thirteen ... February 15, 2016' (2013-A9033)
_EXP_DATE = r"\s+shall\s+(?:be\s+deemed\s+to\s+)?expire(?:\s+and\s+be\s+deemed\s+repealed)?(?:\s+on)?\s+(" + efd.MONTH_RE + r")\s+(\d{1,2}),?\s+(\d{4})"
_EXP_SECTIONS = re.compile(r"(?:(?<!\bof )(?<!\bby )|(?<=provisions of ))\b(sections?\s+(?:(?!\bsection|\bshall\b)[\w,\s-])+?\s+of\s+this\s+act)" + _EXP_DATE, re.I)
_EXP_SUBDIVS = re.compile(r"\bsubdivisions?\s+([\w,\s-]+?)\s+of\s+section\s+([\w-]+(?:\s+[\w-]+)?)\s+of\s+this\s+act" + _EXP_DATE, re.I)
_EXP_STAYS = re.compile(r"\b(sections?\s+(?:(?!\bsection|\bshall\b)[\w,\s-])+?\s+of\s+this\s+act)\s+shall\s+continue\s+in\s+full\s+force\s+and\s+effect\b[^;.]*\bnotwithstanding\s+the\s+expiration", re.I)
_EXP_WHOLE = re.compile(r"(?:(?<!\bof )|(?<=provisions of ))this act shall (?:take effect\b[^;]*?(?<!section )\b(?:and|which|when it)\s+shall\s+(?:expire|remain)|expire|remain in (?:full force|effect))", re.I)


def section_expiries(clause):
    """[(set of act sections, set of subdivisions or None, iso date)] for the expiry statements that name act sections; [] when the clause also ends the whole act."""
    c = re.sub(r"\s+", " ", (clause or "").replace("{{", "").replace("}}", ""))
    iso = lambda m, k: "%s-%02d-%02d" % (m.group(k + 2), efd.MONTHS[m.group(k).lower()], int(m.group(k + 1)))
    out = [(_section_set(m.group(1)), None, iso(m, 2)) for m in _EXP_SECTIONS.finditer(c)]
    out = [x for x in out if x[0]]
    if not out or _EXP_WHOLE.search(c):
        return []
    for m in _EXP_STAYS.finditer(c):          # 'section eleven of this act shall continue in full force and effect ... notwithstanding the expirations' (2009-S7422)
        stays = _section_set(m.group(1))
        out = [(a - stays, b, d) for a, b, d in out]
    for m in _EXP_SUBDIVS.finditer(c):
        num = lambda w: int(w) if w.isdigit() else efd.words_to_int(w)
        subs = {num(w.strip()) for w in re.split(r",|\band\b", m.group(1)) if w.strip()} - {None}
        sec = num(m.group(2).strip())
        if subs and sec:
            out.append(({sec}, subs, iso(m, 3)))
    return out


def record_expiry(o, text, eff):
    """The expiry date of the act section a record sits in; the law's own date when the clause ends the whole act or the record cannot be placed."""
    law_date = eff.get("expires_date")
    said = section_expiries(eff.get("raw_clause")) if APPLY_SECTION_EXPIRY else []
    if not said or (law_date and law_date not in {d for _, _, d in said}):
        return law_date
    sec = act_section_of(o.get("quote") or "", text)
    if sec is None:
        return law_date
    cited = re.search(r"\((\d+)\)", o.get("citation") or "")
    sub = int(cited.group(1)) if cited else None
    hits = [d for secs, subs, d in said if sec in secs and subs and sub in subs] or [d for secs, subs, d in said if sec in secs and not subs]
    return hits[0] if hits else None


APPLY_B42 = True          # Dec 18 2026 (B42): 'subparagraph (ii) of paragraph (i) of subdivision 1 of section 440.10 ... shall take effect on the sixtieth day' reaches the record cited '§ 440.10(1)(i)(ii)' (2021-A459-01)
B42_CITE = re.compile(r"§\s*([\w.-]+)\s*\((\w+)\)\s*\((\w+)\)\s*\((\w+)\)")
B42_APPLIES = re.compile(r"(?i)\bsubparagraph\s*\(?(\w+)\)?\s+of\s+paragraph\s*\(?(\w+)\)?\s+of\s+subdivision\s*\(?(\w+)\)?\s+of\s+section\s+([\w.-]+)")


def _cited_position(o, text, eff, pos):
    """Dec 29 2026 (B305): a quote printed more than once in an act ('to be recoverable in a special proceeding ...' in Subparts B and C of 2013-A8555 Part H)
    is placed at the print whose act section amends the provision the record cites, when the first print amends another one."""
    cite = efd.citation_path(o.get("citation"))
    q = eo.alnum(o.get("quote") or "")
    flat, offs = _flat_index(text)
    if not cite or len(q) < 25 or flat.find(q, flat.find(q) + 1) < 0:
        return pos
    parts = [e for e in eff.get("section_dates") or [] if e.get("part") and e.get("span_start") is not None]

    def fits(p):
        e = next((e for e in parts if e["span_start"] <= p < e["span_end"]), None)
        a, b = (e["span_start"], e["span_end"]) if e else (0, len(text))
        own = [s for s in efd.act_sections(text[a:b]) if s["start"] <= p - a]
        return bool(own) and any(x[:len(cite)] == cite or cite[:len(x)] == x for x in own[-1]["paths"])
    if fits(pos):
        return pos
    i = flat.find(q)
    while i >= 0:
        if fits(offs[i]):
            return offs[i]
        i = flat.find(q, i + 1)
    return pos


LATE_SUBDIVISION = re.compile(r"^sections?\s+[\w,\s-]+?\s+of this act,?\s+and\s+subdivision\s+(\w+)\s+of\s+section\s+([\w.-]+)\s+of\s+the\b", re.I)


def section_effective(o, text, eff, provisions=True):
    """The effective date that governs this record: a paragraph-level entry matching its citation, else the entry for the act
    section its quote sits in, else the law's own date (D1 in effective_date.py decides the values)."""
    cit = re.search(r"§\s*([\w.-]+)\s*\((\w+)\)\s*\((\w)\)", o.get("citation") or "")
    secno = act_section_of(o.get("quote") or "", text)
    pos = locate(o.get("quote") or "", text)                  # omnibus Parts (Oct 16 2026): a record inside a Part takes that Part's own clause
    if pos is not None and not isinstance(pos, int):
        pos = pos[0] if isinstance(pos, (tuple, list)) else getattr(pos, "start", lambda: None)()
    if efd.APPLY_B305 and pos is not None:
        pos2 = _cited_position(o, text, eff, pos)
        if pos2 != pos:
            pos, secno = pos2, _section_at(pos2, text)
    for e in eff.get("section_dates") or []:
        if e.get("part") and pos is not None and e.get("span_start") is not None \
                and e["span_start"] <= pos < e["span_end"]:
            if e.get("sections"):          # Dec 24 2026: the Part's clause dates some of its own sections apart; section numbers restart in each Part
                sec = _section_at(pos - e["span_start"], text[e["span_start"]:e["span_end"]])
                x = efd.provision_entry(e["sections"], sec, text[e["span_start"]:e["span_end"]], efd.citation_path(o.get("citation"))) if provisions and efd.APPLY_B305 and sec else None
                if x:          # Dec 29 2026 (B305): 'the amendments to subparagraph (ii) of ... made by section twenty-six of this act shall take effect April 1, 2014' (2013-S2606-254)
                    return (None, "open") if not x.get("effective_date") else (x["effective_date"], "part_section")
                for x in e["sections"]:
                    if sec and sec in _section_set(x["applies_to"]):
                        return (None, "open") if not x.get("effective_date") else (x["effective_date"], "part_section")
            if e.get("body_condition"):
                hit = other_state_dates.for_body(e["body_condition"], o)
                if hit:
                    return hit
            return e["effective_date"], "part" if e["effective_date"] else "open"          # a Part whose clause turns on an event has no date; the act's own would be wrong
    if eff.get("body_condition"):
        hit = other_state_dates.for_body(eff["body_condition"], o)
        if hit:
            return hit
    for e in eff.get("section_dates") or []:                  # keyed to another law's expiration: the date is open, not the act's own
        if e.get("rule") in ("on_expiration_of_other_law", "on_event") and secno and secno in _section_set(e["applies_to"]):
            return None, "open"
    if efd.APPLY_B305 and secno:          # Dec 29 2026: a section that starts with a chapter whose date is not known has no known date either, unless another entry dates it
        own = [e for e in eff.get("section_dates") or [] if not e.get("part") and (secno in _section_set(e["applies_to"]) or efd.provision_entry([{**e, "rule": "on_event"}], secno, text, efd.citation_path(o.get("citation"))))]
        if any(e.get("rule") == "same_as_chapter_unresolved" for e in own) and not any(e.get("effective_date") for e in own):
            return None, "open"
    x = efd.provision_entry([e for e in eff.get("section_dates") or [] if not e.get("part")], secno, text, efd.citation_path(o.get("citation"))) if provisions and efd.APPLY_B305 and secno else None
    if x:          # Dec 29 2026 (B305)
        return (None, "open") if not x.get("effective_date") else (x["effective_date"], "paragraph")
    for e in (eff.get("section_dates") or []) if provisions else []:
        if not e.get("effective_date"):
            continue
        pm = re.search(r"paragraph (\w+) of subdivision (\w+) of section ([\w-]+)", e["applies_to"], re.I)
        if pm and cit and (cit.group(1).lower(), cit.group(2).lower(), cit.group(3).lower()) == (pm.group(3).lower(), pm.group(2).lower(), pm.group(1).lower()):
            return e["effective_date"], "paragraph"
    if APPLY_B42 and provisions:
        c4 = B42_CITE.search(o.get("citation") or "")
        for e in eff.get("section_dates") or []:
            pm4 = B42_APPLIES.search(e.get("applies_to") or "") if e.get("effective_date") and c4 else None
            if pm4 and [x.lower() for x in c4.groups()] == [x.lower() for x in (pm4.group(4), pm4.group(3), pm4.group(2), pm4.group(1))]:
                return e["effective_date"], "paragraph"
    for e in (eff.get("section_dates") or []) if provisions else []:          # Dec 26 2026: 'sections one and two of this act, and subdivision 2 of section 3556 of the public health law ... shall take effect' reaches '§ 3556(2)' (2017-S565)
        sm = LATE_SUBDIVISION.search(e.get("applies_to") or "") if e.get("effective_date") else None
        c1 = re.search(r"§\s*([\w.-]+)\s*\((\w+)\)", o.get("citation") or "") if sm else None
        if c1 and (c1.group(1).lower(), c1.group(2).lower()) == (sm.group(2).lower(), sm.group(1).lower()):
            return e["effective_date"], "paragraph"
    for e in eff.get("section_dates") or []:
        if e.get("effective_date") and secno and secno in _section_set(e["applies_to"]):
            return e["effective_date"], "section"
    return eff["effective_date"], "law"


def deadline_unit_date(o, text, eff, sec_date):
    """Dec 29 2026 (B305): the date a period in the deadline counts from. When a clause starts one subdivision apart, 'within one year of the effective date of
    this article' (or act, title, chapter, and 'this section' for a subdivision) counts from the act section's own date (2015-S5965-05, 2025-S9005-93)."""
    m = re.search(r"\beffective\s+date\s+of\s+(?:this|such)\s+(act|article|title|chapter|part|section)\b", o.get("deadline_text") or "", re.I)
    if not efd.APPLY_B305 or not m or not sec_date:
        return sec_date
    whole = section_effective(o, text, eff, provisions=False)[0]
    if not whole or whole == sec_date:
        return sec_date
    if m.group(1).lower() == "section":          # a statement that dates the whole new section keeps its date
        cite, entries = efd.citation_path(o.get("citation")), [y for x in eff.get("section_dates") or [] for y in [x] + (x.get("sections") or [])]
        if cite and any(efd._provision(x) and x.get("effective_date") == sec_date and any(len(u) == 1 and cite[:1] == u for u in efd._provision(x)[1]) for x in entries):
            return sec_date
    return whole


GRANT_WORD = re.compile(r"\b(?:is|are|hereby|further)\s+(?:hereby\s+)?(?:further\s+)?(?:authorized|empowered)\b|\bmay\b(?!\s+not)|\b(?:has|have) the power\b|\b(?:is|are) permitted\b", re.I)
VESTED_POWER = re.compile(r"\bshall\s+have\s+and\s+(?:is|are)\s+hereby\s+vested\s+with\b[^.;]{0,160}\b(?:jurisdiction|powers?|authority)\b", re.I)          # T5 (Oct 18 2026)
MANDATORY = re.compile(r"\b(shall|must|is required|are required|required to|is directed|are directed)\b", re.I)
GRANT_PHRASE = re.compile(r"\b(?:shall be|is|are) (?:hereby )?(?:further )?(?:authorized|empowered)(?: and (?:authorized|empowered))?\b|\bshall have (?:the )?(?:power|authority)\b", re.I)


# M35 (Oct 15 2026): 'authorized and directed' / 'empowered and directed' is a command to the actor, a duty, whatever the grant words around it.
AUTH_DIRECTED = re.compile(r"\b(?:authorized|empowered)\s+and\s+(?:directed|required)\b|\b(?:directed|required)\s+and\s+(?:authorized|empowered)\b", re.I)


APPLY_V2_NEG = True      # Nov 7 2026 (coordinator V2): 'No <body> may ...' / 'no such exceptions may be ...' is a prohibition or cap, never a grant; stays a duty
NEG_LEAD_MODAL = re.compile(r"^\W*(?:\{\{)?\s*no\b[^.;]{0,160}?\b(?:may|shall)\b", re.I)


APPLY_B25 = True          # Dec 19 2026 (B25): grant_only flips a duty to power only when the may / authorized governs the sentence subject, never a 'may' inside a quoted requirement ('the following statement in prominent type "... MAY ..."')
APPLY_B38 = False  # OFF Dec 18 2026, judge 0/2: "may do the following things" leads and applicant clauses;          # Dec 19 2026 (B38): 'as may be prescribed by' / 'as may be required' is not the main modal; kind comes from the main clause
B38_AS_MAY = re.compile(r"\bas\s+may\s+be\s+(?:so\s+)?(?:prescribed|required|determined|provided|specified|necessary|directed|established|designated|approved|appropriate|needed|deemed|authorized|permitted|set|requested)\b", re.I)
B25_QUOTED = re.compile(r'["\u201c][^"\u201d]*(?:["\u201d]|$)')


def grant_only_v(quote, b25, b38):
    if APPLY_V2_NEG and NEG_LEAD_MODAL.search(quote or ""):
        return False
    q = GRANT_PHRASE.sub(" ", quote or "")
    q = re.sub(r"\b(?:which|that|who|whom|whose)\s+(?:\w+\s+){0,3}?(?:shall|must)\b", " ", q)
    gq = quote or ""
    if b38:
        gq = B38_AS_MAY.sub(" ", gq)
    if b25:
        gq = B25_QUOTED.sub(" ", gq)
    return bool(GRANT_WORD.search(gq)) and not MANDATORY.search(q)


def grant_only(quote):
    """A grant with no 'shall' aimed at the actor ('is hereby further authorized and empowered to ...', 'may ...')."""
    return grant_only_v(quote, APPLY_B25, APPLY_B38)


def grant_flip_tag(quote, ctx):
    """B25 / B38: the rule that stopped grant_only from flipping this duty to a power (None when the legacy rule would not have flipped it either)."""
    old = grant_only_v(quote, False, False) or bool(ctx and grant_only_v(RELATIVE.sub(" ", ctx), False, False))
    if not old:
        return None
    new = grant_only(quote) or bool(ctx and grant_only(RELATIVE.sub(" ", ctx)))
    if new:
        return None
    if APPLY_B25 and not (grant_only_v(quote, True, False) or bool(ctx and grant_only_v(RELATIVE.sub(" ", ctx), True, False))):
        return "b25"
    return "b38"


CAP_RE = re.compile(r"\b(?:shall not|may not|must not)\b[^.;]{0,100}\b(?:issue|exceed)\b|\baggregate principal amount exceeding\b|\bno\b[^.;]{0,60}\b(?:bonds?|notes?|obligations?)\b[^.;]{0,120}\b(?:on or after|after)\b", re.I)
LIMIT_RE = re.compile(r"\b(?:shall|may|must) not (?:exceed|be (?:longer|greater|more|less|fewer|shorter)|extend beyond)\b|\bnot to exceed\b|\bno (?:longer|more|greater) than\b", re.I)
DEBT_WORDS = re.compile(r"\b(?:bonds?|notes?|obligations?|indebtedness|debt|borrow\w*)\b", re.I)
STATE_MARK = re.compile(r"\b(state|department of taxation and finance|commissioner of taxation|tax commission)\b", re.I)
TRIGGER = re.compile(r"\b(upon|whenever|when|promptly|as soon as|as needed|until|if|unless|in response to)\b|\breceipt of\b|\breceives?\b|\bat the request\b"
                     r"|\bon the (?:written )?requests?\b|\bupon (?:the )?(?:written )?requests?\b|\bat the date of\b|\b(?:at|on|upon) (?:the )?dissolution\b"
                     r"|\b(?:after|following) (?:the )?(?:receipt|filing|submission)\b|\bin the event\b|\bon the date of (?:its |the )?(?:dissolution|termination)\b"
                     r"|\b(?:prior to|before) submitting\b|\b(?:wants?|wish(?:es)?|seeks?|elects?|chooses?) to\b|\bthat applies\b|\bprior to (?:the )?(?:filing|approval|issuance)\b"
                     r"|\bafter (?:the |such |each |any )[\w ]{0,30}?(?:is|are|has been|have been) (?:received|filed|submitted)\b", re.I)          # T7 (Oct 18 2026): 'after the notice is received'
PROHIBITION = re.compile(r"\b(?:shall not|may not|must not)\b|^\s*no\b", re.I)
B16_EXTRA_TRIGGER = re.compile(r"\b(?:if|unless|in the event|at the request|prior to|appointed by|immediately)\b|\bafter\s+(?:the |such |each |any |an? )?[\w ]{1,40}", re.I)          # B16 (Oct 30 2026): triggers the TRIGGER regex lacks
OPERATION_OF_LAW = re.compile(r"\bshall (?:vest in and be possessed by|be transferred to and vested in)\b", re.I)          # B16: a transfer by operation of law binds no actor
IMPERATIVE_B17 = re.compile(r"^\W*(?:\{\{)?\s*(?:To\s+[a-z]+|(?:Provide|Reimburse|Contract|Establish|Develop|Submit|Prepare|Seek|Assess|Require|Review|Implement|Maintain|Conduct|Coordinate|Ensure|Report|Make|Enter)\b|[a-z]{3,}\b)", re.I)
B17_CONTENT_LEAD = re.compile(r"\b(?:report|study|plan|application)\b[^.:]{0,80}\bshall (?:include|contain)\b|\bat a minimum\b|\bshall include\b", re.I)
B17_LIST_ENTRY = re.compile(r"\b(?:finance|financing|refinanc\w+)\b[^.]{0,40}\b(?:acquisition|construction)\b|^\W*(?:Not-for-profit members|[A-Z][\w.,' -]{2,60}(?:Inc\.?|School|Corporation)\b)|\b(?:Alosa|shad|river|rivers)\b|^\W*(?:\(?[a-z0-9]{1,2}\)?\.?\s+)?(?:the period commencing)\b|\buntil (?:[A-Z]|[a-z]+ (?:first|thirty)\b)", re.I)
def b17_rescue(o, q, lead=None):
    """B17: a 'To <verb>' / imperative / lower-case verb quote under a section subdivision, model agency a government body, is a record. Returns 'power' or 'duty', or None."""
    if o.get("agency") in (None, "", "Unspecified"):
        return None
    cit = o.get("citation") or ""
    if not ("(" in cit or "subdivision" in cit.lower() or re.search(r"§\s*[\w.-]*\d[\w.-]*\s*[A-Za-z0-9]", cit)):
        return None
    if re.match(r"^\W*(?:\{\{)?\s*Prescribing\b", q) or B17_CONTENT_LEAD.search(lead or "") or re.match(r"^\W*(?:\{\{)?\s*Include\b", q):
        return None
    if "1676" in cit or B17_LIST_ENTRY.search(q) or not IMPERATIVE_B17.match(q):
        return None
    if re.match(r"^\W*(?:\{\{)?\s*To\s+[a-z]+", q, re.I):
        if lead:
            return "power" if not MANDATORY.search(lead) else "duty"
        return "power" if o.get("kind_model") == "power" else "duty"          # no lead-in found: the model's kind decides
    return "duty"
SETUP_TYPES = {"rulemaking", "plan or strategy", "program or service", "designation or staffing", "database or data publication", "notice or posting", "training", "outreach or education"}


def law_locality(text, title):
    """The single named locality of a local act (title and text), else None."""
    units = set()
    for t in (title or "", _mask_deleted(text)):
        for m in LOCALITY[0][0].finditer(re.sub(r"\([^)]*\)", "", t)):
            kind = m.group(1).lower()
            name = trim_unit_name(re.sub(r"\s+", " ", m.group(2)).strip(" ."))
            name = re.sub(r"(?:\s+(?:assessors?|board|clerk|treasurer|supervisor|tax|department|office|shall|may|is|has|will))+$", "", name, flags=re.I)
            name = re.sub(r"\s+" + kind + r"$", "", name, flags=re.I)        # "Town of Brookhaven Town"
            if kind == "county":          # S2: only New York's 62 counties
                name = agency_resolve_nys.county_name(name)
            if name and not GENERIC_LEAD.match(name.split()[0]):
                units.add((LOCAL_GROUPS[kind], _title("%s of %s" % (kind, name))))
    if len(units) > 1:
        units = {u for u in units if u[0] != "Counties"} or units
    return units.pop() if len(units) == 1 else None


def law_localities(text, title):
    """Every named locality of a local act (title and text) as {(group, unit)}."""
    units = set()
    for t in (title or "", _mask_deleted(text)):
        for m in LOCALITY[0][0].finditer(re.sub(r"\([^)]*\)", "", t)):
            kind = m.group(1).lower()
            name = trim_unit_name(re.sub(r"\s+", " ", m.group(2)).strip(" ."))
            name = re.sub(r"(?:\s+(?:assessors?|board|clerk|treasurer|supervisor|tax|department|office|shall|may|is|has|will))+$", "", name, flags=re.I)
            name = re.sub(r"\s+" + kind + r"$", "", name, flags=re.I)        # "Town of Brookhaven Town"
            if kind == "county":          # S2: only New York's 62 counties
                name = agency_resolve_nys.county_name(name)
            if name and not GENERIC_LEAD.match(name.split()[0]):
                units.add((LOCAL_GROUPS[kind], _title("%s of %s" % (kind, name))))
    return units


def _words(s):
    return re.findall(r"[a-z0-9]+", (s or "").lower())


def relocated(quote, text):
    """D4: True when every braced block of the quote (6+ words) matches 80%+ of its words, in order, a [deleted] span of the act."""
    pos = locate(quote, text)
    if pos is None:
        return False
    end = pos + int(len(quote) * 1.3) + 20
    blocks = []
    for m in re.finditer(r"\{\{(.*?)\}\}", text, re.S):
        w = _words(m.group(1))
        if len(w) >= 6 and m.start() <= end and m.end() >= pos:
            blocks.append(w)
    if not blocks:
        return False
    dels = [_words(m.group(1)) for m in re.finditer(r"\[([^\[\]]{20,40000}?)\]", text, re.S)]
    import difflib
    def frac(a, b):
        sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
        return sum(x.size for x in sm.get_matching_blocks()) / len(a)
    return all(any(frac(w, d) >= 0.8 for d in dels if len(d) >= 4) for w in blocks)


# Oct 15 2026 (prompt v2 go-live): the act's effective-date/sunset clause is never a record, and a government body that must pay a cost is a duty
def _act_words(s):
    return " ".join(re.findall(r"[a-z0-9]+", (s or "").lower()))


N2_ACT_PROVISO = re.compile(r"^provided,? (?:however,? )?that the provisions? of sections? [a-z0-9, ]{1,80}? of this act shall (?:remain in full force|be deemed to have been in full force|apply)")
ACT_CLAUSE_START = re.compile(r"^(?:this act shall take effect|this act shall expire|provided,? however,? that the amendments made by section"
                              r"|provided,? (?:however,? )?that the provisions? of sections? [a-z0-9, ]{1,80}? of this act shall (?:remain in full force|be deemed to have been in full force|apply))")      # N2 (Oct 31 2026)


def is_act_clause_quote(quote, act_clause=None):
    """True when the quote begins with the act clause's opening words or is contained in the law's own act_clause text."""
    q = _act_words(quote)
    if not q:
        return False
    if ACT_CLAUSE_START.match(" ".join(re.findall(r"[a-z0-9,]+", (quote or "").lower()))) or q.startswith(("this act shall take effect", "this act shall expire")):
        return True
    a = _act_words(act_clause)
    return len(q) >= 25 and q in a


AMENDED_READ = re.compile(r"\bis\s+(?:hereby\s+)?amended\s+to\s+read\s+as\s+follows\s*:?\s*$", re.I)


def in_amended_act_clause(span, text):
    """Q5 (Nov 1 2026): the 'This act shall take effect' paragraph holding span belongs to an EARLIER chapter this law amends: it follows an
    'is amended to read as follows:' line or carries [deleted] markup. This law's own act clause carries neither."""
    ps = text.rfind("\n", 0, span[0]) + 1
    pe = text.find("\n", span[0]); pe = len(text) if pe < 0 else pe
    para = text[ps:pe]
    if not re.match(r"\W*(?:§\s*[\d-]+[a-z]?\.\s*)?(?:\{\{)?\s*this act shall take effect", para, re.I):
        return False
    if re.search(r"\[[^\[\]]{2,}\]", para):
        return True
    prev = [x for x in text[:ps].split("\n") if x.strip()]
    return bool(prev) and bool(AMENDED_READ.search(prev[-1].strip()))


def own_act_clause_quote(quote, text, raw_clause=None, act_clause=None):
    """R1 (Oct 16 2026): drop an act-clause-looking quote only when it is the law's OWN clause: the located span lies outside {{ }}
    new matter AND (the quote overlaps the law's own raw_clause, or the span sits in the act's final section when that section
    is not itself an 'is amended' header). A sunset reprinted with new matter inside an earlier chapter's amended section is a
    real extends_existing record and is kept."""
    if not is_act_clause_quote(quote, act_clause):
        return False
    span = locate_span(quote, text)
    if span is None:
        return True
    if in_braces(span[0], span[1], text):
        ps = text.rfind("\n", 0, span[0]) + 1
        if APPLY_Q5 and in_amended_act_clause(span, text):
            return False          # Q5: an earlier chapter's amended clause is not this law's own
        if N2_ACT_PROVISO.match(" ".join(re.findall(r"[a-z0-9,]+", (quote or "").lower()))) and re.match(r"\W*(?:§\s*[\d-]+[a-z]?\.\s*)?this act shall take effect", text[ps:ps + 80], re.I):
            return True          # N2 (Oct 31 2026): 'provided, that the provisions of sections one and two of this act shall remain in full force ... June {{23}}' inside the act's own effective-date paragraph
        return False
    q, raw = _act_words(quote), _act_words(raw_clause)
    if raw and len(raw) >= 20 and (q in raw or raw in q or q[:60] == raw[:60]):
        return True
    heads = list(HDR.finditer(text))
    if not heads:
        return True
    last = heads[-1]
    eol = text.find("\n", last.start())
    header_para = text[last.start(): eol if eol >= 0 else len(text)]
    return span[0] >= last.start() and not AMENDED.search(header_para)


GOV_NOUN = r"(?:village|town|city|county|state|school district|district|municipality|authority|department|board|commissioner|comptroller|office|division|agency|corporation|governor|director|superintendent|treasurer|legislature|college|university)"
COST_DUTY = re.compile(r"\b" + GOV_NOUN + r"\b(?:(?!\bshall\b)[^.;]){0,80}?\bshall (?:pay|bear|reimburse|be borne by)\b", re.I)


# ── Phase 3b: hard ingest gates (apply to every model and every run; each drop is counted and listed) ─────────────────
DROPPED = []


DROPPED_ALL = []          # N1222_4: every (drop entry, record) pair, so an audit-confirmed miss can be put back
DROPPED_OBJS = {}          # N0102_5B: (matter_id, obligation_id) -> the record a duplicate_provision drop removed


def drop(o, rule, reason, law_key=None):
    if rule == "duplicate_provision":
        DROPPED_OBJS[(o.get("matter_id"), o.get("obligation_id"))] = o
    DROPPED.append({"obligation_id": o.get("obligation_id"), "matter_id": o.get("matter_id"), "rule": rule, "reason": reason,
                    "agency": o.get("agency"), "kind_model": o.get("kind_model"), "quote": (o.get("quote") or "")[:240]})
    DROPPED_ALL.append((DROPPED[-1], o))
    bump("drop_" + rule)


def locate_span(quote, text):
    """(start, end) offsets of the quote in `text` (markers, punctuation, case and [deleted] matter ignored), else None."""
    q = eo.alnum(quote)
    if len(q) < 8:
        return None
    flat, offs = _flat_index(text)
    i = flat.find(q)
    if i < 0:
        return None
    return offs[i], offs[i + len(q) - 1] + 1


def braced_intervals(text):
    return [(m.start(), m.end()) for m in re.finditer(r"\{\{.*?\}\}", text, re.S)]


def in_braces(a, b, text):
    """Does the text between offsets a and b overlap a {{ }} new-matter span?"""
    return any(x < b and y > a for x, y in braced_intervals(text))


BOUNDARY = r"(?<!\bSt)(?<!\bNo)(?<!\bCo)(?<!\bInc)(?<!\bMr)(?<!\bMrs)(?<!\bDr)(?<!\bJr)(?<!\bSr)(?<!\bAve)(?<!\bU\.S)[.;](?:\}\})?\s+(?=[A-Z{(\d\[])|\n\n"


BOUNDARY_RE = re.compile(BOUNDARY)


@functools.lru_cache(maxsize=8)
def _boundary_ends(text):
    """The end offset of every sentence boundary in the text, kept for the last few texts (Dec 24 2026)."""
    return array.array("L", (m.end() for m in BOUNDARY_RE.finditer(text)))


def context_sentence(span, text):
    """The sentence (or list item) around a span: from the previous '. ' / '; ' / paragraph break to the next one."""
    start, end = span
    ends = _boundary_ends(text)
    k = bisect.bisect_left(ends, start - 400)
    near = ends[k - 1] if k else 0          # a boundary well before the span: scanning from it gives the same answer as scanning from the top
    left = max((m.end() for m in BOUNDARY_RE.finditer(text, near, start + 1) if m.end() <= start), default=near)          # N4: one char of lookahead, or a span that opens a sentence is read as part of the previous one
    m = re.search(BOUNDARY, text[end:])
    right = end + m.start() + 1 if m else len(text)
    return text[left:right], (left, right)


PLACE_EXCEPTION = re.compile(r"^(?:\([\w-]{1,6}\)|\d+\.|\W)*notwithstanding the provisions of (?:paragraph|subdivision|section)\b[^,]{0,80},.*\bwithin (?:two hundred|200) feet\b", re.I | re.S)
STATE_UNIT_EXCLUDED = {"Counties", "Cities", "Towns", "Villages", "School districts", "Boards of elections", "Municipalities", "Municipalities (all)",
                       "Fire districts", "Library districts", "Public libraries", "Social services districts", "Sheriffs", "BOCES", "Local agencies and authorities"}
_UNIT_UPPER = {"ny": "NY", "nys": "NYS", "nyc": "NYC", "ii": "II", "iii": "III"}


def unit_title(s):
    """M5: the model's unit name in title case ('start-up ny approval board' -> 'Start-up NY Approval Board'); small words stay lower."""
    small = {"of", "the", "and", "in", "on", "for", "to", "a"}
    out = []
    for i, w in enumerate(re.sub(r"\s+", " ", (s or "").strip(" .,;")).split()):
        lw = w.lower()
        out.append(_UNIT_UPPER.get(lw) or (w if (i and lw in small) else w[:1].upper() + w[1:]))
    return " ".join(out)


def post_amendment(seg):
    """A text segment as the law reads after the amendment: [deleted] matter and {{ }} markers removed, spacing tidied."""
    seg = re.sub(r"\{\{|\}\}", "", _mask_deleted(seg))
    seg = re.sub(r"\s+", " ", seg).strip()
    return re.sub(r"\s+([,;.:])", r"\1", seg)


AMEND_INSTR = re.compile(r"\b(?:is|are) (?:hereby )?(?:amended|repealed|renumbered)\b|\bamended by (?:adding|inserting|striking|renumbering)\b", re.I)


EXEMPT_SENT = re.compile(r"\bshall\s+not\s+(?:apply|be\s+applicable|be\s+construed)\b|\bshall\s+not\s+apply\b|\bexcept\b|\bnothing\s+in\s+this\b|\b(?:does|do)\s+not\s+apply\b", re.I)
RELOC_MODAL = re.compile(r"\b(?:shall|may|must|is\s+authorized|are\s+authorized|is\s+hereby\s+authorized)\b", re.I)
_ACTOR_STOP = {"the", "of", "and", "new", "york", "state", "city", "such", "said", "each", "any", "a", "an", "office", "department"}


def _actor_head(actor_raw):
    return [w for w in re.findall(r"[a-z]+", (actor_raw or "").lower()) if w not in _ACTOR_STOP and len(w) > 3]


MAX_RELOC_WORDS = 60


def trim_to_window(new, a_char, b_char, max_words=MAX_RELOC_WORDS):
    """O3 (Oct 16 2026): a contiguous whole-word window of at most max_words words of `new` that holds the characters [a_char, b_char)
    (the braced new matter), centred on it, starting at a clause boundary (after ';' or ', and') when one fits. Verbatim slice of `new`."""
    ws = [(m.start(), m.end()) for m in re.finditer(r"\S+", new)]
    n = len(ws)
    if n <= max_words:
        return new
    idx = [i for i, (x, y) in enumerate(ws) if y > a_char and x < b_char] or [min(range(n), key=lambda i: abs(ws[i][0] - a_char))]
    a, b = idx[0], idx[-1] + 1
    if b - a >= max_words:
        s = a
    else:
        s = max(0, min(a - (max_words - (b - a)) // 2, n - max_words))
        cands = [i for i in range(max(0, b - max_words), a + 1)
                 if i == 0 or new[ws[i - 1][0]:ws[i - 1][1]].endswith(";") or (new[ws[i - 1][0]:ws[i - 1][1]].lower() == "and" and i >= 2 and new[ws[i - 2][0]:ws[i - 2][1]].endswith(","))]
        if cands:
            s = min(cands, key=lambda i: abs(i - s))
    e = min(n, s + max_words)
    if e < n:                                                 # end at a clause end when one lies after the new matter
        ends = [i + 1 for i in range(max(b, e - 20), e) if new[ws[i][0]:ws[i][1]].endswith((";", "."))]
        if ends:
            e = ends[-1]
    return new[ws[s][0]:ws[e - 1][1]]


def relocate_quote(quote, text, actor_raw=None, trim=False, stats=None):
    """M6 (Oct 10 2026). An extension record whose quote sits in reprinted unchanged text: returns the verbatim post-amendment sentence that
    holds the nearest {{ }} span of the same act section, or None (no marker, quote already overlaps new matter, or no braced span in the section)."""
    if "{{" not in text:
        return None
    sp = locate_span(quote, text)
    if not sp or in_braces(sp[0], sp[1], text):
        return None
    hdr, sec = section_of_span(sp, text)
    if not sec:
        return None
    start = text.find(sec)
    near = [(min(abs(x - sp[1]), abs(y - sp[0])), x, y) for x, y in braced_intervals(text) if start <= x < start + len(sec)]
    if not near:
        return None
    heads = _actor_head(actor_raw)
    for _, x, y in sorted(near):         # M23 (Oct 13 2026): nearest first, skipping a braced span inside an amending instruction
        sent, (sl, sr) = context_sentence((x, y), text)
        if AMEND_INSTR.search(sent):
            continue
        new = post_amendment(sent)
        new = re.sub(r"^(?:\d+(?:-\w+)?\.\s+)", "", new)
        # M26 (Oct 13 2026): never an exemption or applicability sentence; prefer one with a modal or the actor's head noun
        if EXEMPT_SENT.search(new) or not (RELOC_MODAL.search(new) or any(h in new.lower() for h in heads)):
            continue
        vm = re.search(r"\b(?:shall|may|must|is\s+authorized\s+to)\s+(?:not\s+)?(?:be\s+)?([a-z]{4,})", quote or "", re.I)
        if vm and vm.group(1).lower()[:5] not in new.lower():        # the original operative verb ('may deny') must survive in the new sentence
            continue
        if len(new) >= 20 and locate_span(new, text):
            if trim and len(new.split()) > MAX_RELOC_WORDS:
                num = len(new) - len(re.sub(r"^(?:\d+(?:-\w+)?\.\s+)", "", post_amendment(sent)))
                pre = post_amendment(text[sl:x])
                a_c = max(0, len(pre) + (1 if pre else 0) - num)
                b_c = max(a_c + 1, len(post_amendment(text[sl:y])) - num)
                t = trim_to_window(new, a_c, b_c)
                sp_t = locate_span(t, text) if len(t) >= 20 else None
                if stats is not None:
                    stats["before"] = stats.get("before", 0) + 1
                if sp_t and in_braces(sp_t[0], sp_t[1], text):      # quote_verified is rechecked on the trimmed text
                    return t
                if stats is not None:
                    stats["untrimmed"] = stats.get("untrimmed", 0) + 1
            return new
    return None


_DAY_W = r"(?:(?:twenty|thirty)[\s-]*)?(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|thirteenth|fourteenth|fifteenth|sixteenth|seventeenth|eighteenth|nineteenth)|twentieth|thirtieth|\d{1,2}(?:st|nd|rd|th)?"
SUBMIT_DATE = re.compile(r"\bshall\s+submit\s+(?:such|the\s+(?:final\s+)?)\s*(?:study|report|findings)\b[^.]*?(?:(?:on\s+or\s+before|no\s+later\s+than|not\s+later\s+than)\s+)((?:"
                         + efd.MONTH_RE + r")\s+(" + _DAY_W + r"),?\s+((?:two\s+thousand(?:\s+(?:and\s+)?[a-z-]+){0,2})|\d{4}))", re.I)
NEXT_SUBDIV = re.compile(r"\n\n\s*(?:\{\{)?(?:§|Section)\s*\d+\.|\n\n\s*(?:\{\{)?\d+(?:-\w+)?\.\s")


def _wordy_date(month, day, year):
    mo = efd.MONTHS.get(month.lower())
    d = int(re.sub(r"\D", "", day)) if day[0].isdigit() else efd.words_to_int(day)
    if year.isdigit():
        y = int(year)
    else:
        rest = re.sub(r"^two\s+thousand\s*(?:and\s+)?", "", year.lower()).strip()
        n = efd.words_to_int(rest) if rest else 0
        y = 2000 + n if n is not None else None
    try:
        return efd.date(y, mo, d).isoformat() if (mo and d and y) else None
    except (ValueError, TypeError):
        return None


def study_submission_date(o, text):
    """M29 (Oct 13 2026). A study or report record with no deadline whose own subdivision, in the following sentences (up to six, same subdivision), says 'The department
    shall submit such study to the governor ... on or before November first, two thousand sixteen': returns (ISO date, phrase) or None."""
    if o.get("deliverable_type") not in ("study or audit", "report") or o.get("deadline_kind") not in (None, "none"):
        return None
    sp = locate_span(o.get("quote") or "", text)
    if not sp:
        return None
    _, (sl, sr) = context_sentence(sp, text)
    tail = text[sr:sr + 4000]
    cut = NEXT_SUBDIV.search(tail)
    tail = post_amendment(tail[:cut.start()] if cut else tail)
    sents = re.split(r"(?<=[.;])\s+(?=[A-Z(])", tail)[:6]
    for sent in sents:
        m = SUBMIT_DATE.search(sent)
        if m:
            iso = _wordy_date(m.group(1).split()[0], m.group(2), m.group(3).strip())
            if iso:
                return iso, re.search(r"(?:on\s+or\s+before|no\s+later\s+than|not\s+later\s+than)\s+.*$", m.group(0), re.I).group(0)
    return None


HDR = re.compile(r"(?m)^(?:§|Section)\s*(\d+)\.")
AMENDED = re.compile(r"\b(?:is|are) (?:hereby )?amended\b|\bamended by (?:adding|inserting|striking)", re.I)


@functools.lru_cache(maxsize=4)
def _section_starts(text):
    """Night 20270101: a law's section headers, found once. Each record and each sentence of a long law used to search the whole text again."""
    return [m.start() for m in HDR.finditer(text)]


def section_of_span(span, text):
    """(header paragraph, section text) of the act section the span sits in, else (None, None)."""
    hs = _section_starts(text)
    cur = bisect.bisect_right(hs, span[0]) - 1
    if cur < 0:
        return None, None
    a = hs[cur]
    b = hs[cur + 1] if cur + 1 < len(hs) else len(text)
    sec = text[a:b]
    return sec.split("\n\n", 1)[0], sec


EXEMPT_RE = re.compile(
    r"\b(?:shall not|does not|do not|will not) apply\b|\bshall not be applicable\b|\bnot apply to\b"
    r"|\bshall not (?:prevent|prohibit|preclude)\b[^.;]{0,100}\bfrom (?:holding|serving|being|acting)\b"
    r"|\bexempt(?:ed)? from\b|\bnotwithstanding\b[^.;]{0,160}\bresiden"
    r"|\brequiring (?:a|an|any|the) [\w ]{0,30}to be (?:a )?residents?\b|\bresidency requirements?\b", re.I)
STRONG_EXEMPT_RE = re.compile(
    r"\bshall not (?:prevent|prohibit|preclude)\b[^.;]{0,100}\bfrom (?:holding|serving|being|acting)\b"
    r"|\bnotwithstanding\b[^.;]{0,160}\bresiden|\brequiring (?:a|an|any|the) [\w ]{0,30}to be (?:a )?residents?\b|\bresidency requirements?\b"
    r"|\bdetermination denying (?:such |the )?refund\b|\bapplication for (?:the )?refund\b[^.]{0,250}\bdenying\b", re.I)
CONDITION_RE = re.compile(r"^\W*(?:no\b[^.;]{0,160}\bunless\b|subject to\b|provided,? (?:that|however)\b|except (?:as|that)\b)|\bshall be subject to\b", re.I)
REVIEW_DUTY_RE = re.compile(r"\bshall be subject to (?:the )?(?:\w+ )?(?:review|audit)\b", re.I)         # "subject to review/audit by X" is X's review duty
APPROVAL_COND_RE = re.compile(r"\bsubject to (?:the )?(?:prior |written |advance )?(?:approval|consent|authorization)\b", re.I)
ITEM_LABEL = re.compile(r"^\W*(?:\{\{)?\(?[A-Za-z0-9]{1,3}[.)]\s")
ITEM_LABEL_ROMAN = re.compile(r"^\W*(?:\{\{)?\(?[ivxlc]{4,6}[.)]\s", re.I)
VERBISH = re.compile(r"\b(shall|must|may|required|authorized|empowered|directed|power|duty|responsible|is to|are to|shall be)\b", re.I)
RELATIVE = re.compile(r"\b(?:which|that|who|whom|whose)\s+(?:\w+\s+){0,3}?(?:shall|must)\b", re.I)
STOP_KEYWORDS = {"department", "commissioner", "effective", "provisions", "section", "subdivision", "program", "agency", "authority", "service", "services"}


def _wset(s):
    return set(re.findall(r"[a-z0-9]+", (s or "").lower()))


def _tail(q):
    m = re.search(r"\b(?:shall|must|may|is authorized|are authorized)\b", q or "", re.I)
    return (q or "")[m.end():] if m else None


def _head(q):
    m = re.search(r"\b(?:shall|must|may|is authorized|are authorized)\b", q or "", re.I)
    return (q or "")[:m.start()] if m else None


def same_provision(a, b):
    """70%+ overlap of the whole quote AND of what follows the modal verb (the action), so two provisions built on one template
    ('Upon application ... the department shall search' / 'Upon acceptance ... the department shall ...') stay separate."""
    if overlap(a, b) < 0.7:
        return False
    ta, tb = _tail(a), _tail(b)
    if ta is not None and tb is not None and overlap(ta, tb) < 0.7:
        return False
    ha, hb = _head(a), _head(b)           # the trigger before the modal: different triggers are different provisions
    if ha and hb and len(ha.split()) >= 5 and len(hb.split()) >= 5 and overlap(ha, hb) < 0.6:
        return False
    return True


def overlap(a, b):
    import difflib
    wa, wb = re.findall(r"[a-z0-9]+", (a or "").lower()), re.findall(r"[a-z0-9]+", (b or "").lower())
    if not wa or not wb:
        return 0.0
    sm = difflib.SequenceMatcher(None, wa, wb, autojunk=False)
    return sum(x.size for x in sm.get_matching_blocks() if x.size >= 4) / min(len(wa), len(wb))      # runs of 4+ shared words


DEADLINE_ONLY = re.compile(r"\b(?:shall|must)\s+(?:begin|commence|start|launch|be (?:established|implemented|completed|launched|operational|available|in place))\b[^.;]{0,60}\b(?:no later than|not later than|within|by|on or before)\b", re.I)


PAREN_ITEM = re.compile(r"^\W*(?:\{\{)?\(\w{1,4}\)\s")
TO_VERB = re.compile(r"(?:^|[\s.;:}])To (?:[a-z]{3,})\b|\bpowers? and duties\b|\bduties? and powers?\b")
INLINE_LABEL = re.compile(r"\(\w{1,4}\)\s")


def inline_lead_in(span, text):
    """A list run inside one paragraph ('... topics including: (a) ...; (e) {{new}} ...'): (lead-in text before the first inline
    label, True when that lead-in is existing unbraced text), else None."""
    a = text.rfind("\n", 0, span[0]) + 1
    para_to_span = text[a:span[0]]
    labels = list(INLINE_LABEL.finditer(para_to_span))
    if not labels:
        return None
    lead = para_to_span[:labels[0].start()]
    if not (VERBISH.search(lead) or TO_VERB.search(lead)):
        return None
    return lead, "{{" not in lead


APPLY_G1 = True          # Oct 30 2026: a lead-in search stops at the act-section marker or the amend instruction above the item


LEAD_SECTION_MARK = re.compile(r"^\s*(?:§|Section)\s*\d+\.")
LEAD_AMEND_LINE = re.compile(r"\b(?:is|are) (?:hereby )?amended\b[^\n]*\bto read as follows\b|\bamended by adding\b[^\n]*\bto read as follows\b", re.I)


def lead_floor(paras, idx, text):
    """G1 (Oct 30 2026): the first paragraph index a lead-in search from paragraph idx may reach. The nearest preceding act-section marker line
    ('§ 3.' / 'Section 3.', itself still a candidate) or amend instruction line ('is amended to read as follows:', itself excluded), whichever is closer."""
    if not APPLY_G1:
        return 0
    for k in range(idx - 1, -1, -1):
        t = text[paras[k][0]:paras[k][1]]
        if LEAD_AMEND_LINE.search(t):
            return k + 1
        if LEAD_SECTION_MARK.match(t):
            return k
    return 0


def list_lead_in(span, text):
    """For a lettered or numbered list entry: the lead-in paragraph above the list (ends with ':' or 'following'), else None."""
    paras = [(m.start(), m.end()) for m in re.finditer(r"[^\n]+", text)]
    idx = next((i for i, (a, b) in enumerate(paras) if a <= span[0] < b), None)
    if idx is None or not ITEM_LABEL.match(text[paras[idx][0]:paras[idx][1]]):
        return None
    j = idx - 1
    floor = lead_floor(paras, idx, text)
    # walk back over the other (parenthesised) list items; a numbered paragraph ("28. The center shall ...:") is the lead-in, not an item
    while j >= floor and (PAREN_ITEM.match(text[paras[j][0]:paras[j][1]]) or not text[paras[j][0]:paras[j][1]].strip()):
        j -= 1
    if j < floor:
        return None
    j0 = j
    if APPLY_AG14 or APPLY_B58:          # AG14 / B58: walk back over numbered sibling items that end in ';' to the real lead
        while j >= floor and ITEM_LABEL.match(text[paras[j][0]:paras[j][1]]) and re.search(r";\s*(?:\}\})?\s*$", text[paras[j][0]:paras[j][1]]):
            j -= 1
            while j >= floor and not text[paras[j][0]:paras[j][1]].strip():
                j -= 1
        if j < floor or not re.search(r":\s*(?:\}\})?\s*$", text[paras[j][0]:paras[j][1]]):
            j = j0          # AG14 only applies when the walk ends at a ':' lead; otherwise the old lead stands
    para = text[paras[j][0]:paras[j][1]]
    return para if re.search(r"(?:[:;]|\bfollowing|\bensuring|\bthat)\s*(?:\}\})?\s*$", para) else None


IMPERATIVE_ITEM = re.compile(r"^\W*(?:\{\{)?\s*(?:Work|Advise|Serve|Prepare|Review|Develop|Provide|Coordinate|Monitor|Establish|Make|Report|Conduct|Assist|Promote|Ensure|Maintain|Submit|Recommend|Oversee"
                             r"|Engage|Assure|Require|Determine|Furnish|Consider|Implement|Divide|Eliminate|Identify|Consult|Promulgate|Encourage)\b"
                             r"|^\W*(?:\{\{)?\s*To\s+(?!(?:the|such|any|each|all|an?|this|that|these|those|be|which|its|their|him|her|them|whom|what)\b)[a-z]+", re.I)      # S4: infinitive list items
GRANTING_LEAD = re.compile(r"\b(?:shall|may|must)\b|\b(?:is|are)\s+(?:hereby\s+)?(?:authorized|empowered)\s+to\b", re.I)
INFINITIVE_ITEM = re.compile(r"^\W*(?:\{\{)?\s*To\s+[a-z]+", re.I)
POWER_LEAD = re.compile(r"\bshall\s+have\s+(?:the\s+)?(?:following\s+|general\s+)?powers?\b(?!\s+and\s+(?:dut|respons))|\b(?:may|authorized|empowered|permitted)\b", re.I)
APPLY_B111 = True          # Nov 25 2026 (B111): a lead naming 'the following powers' / 'powers shall include' makes its items powers even after an earlier 'shall'
B111_POWERS_LEAD = re.compile(r"\b(?:including\s+)?the\s+following\s+powers\b(?!\s+and\s+(?:dut|respons))|\bpowers\s+shall\s+include\b", re.I)


def infinitive_lead_kind(lead, q=None):
    """S4: 'shall have the following powers:' / 'may:' / 'is authorized to:' make the infinitive items powers; 'shall:' and 'powers and duties' make them duties."""
    last = re.sub(r"\{\{|\}\}", "", lead or "")
    if b58_lead_power(lead, q):
        return "power"
    if APPLY_X3:          # X3 (Nov 2 2026): a lead paragraph that also holds item 1 ('... powers and duties: 1. to promulgate regulations ... which may be assigned') is judged on the clause before the first item only
        m3 = re.match(r"(.*?:)\s*(?:\d+|\([\w]{1,4}\))\.?\s", last, re.S)
        if m3:
            last = m3.group(1)
    last = last[-300:]
    if APPLY_B111 and B111_POWERS_LEAD.search(last):
        return "power"
    if POWER_LEAD.search(last):
        return "power"
    return "duty" if MANDATORY.search(last) else "power"
LEAD_SUBJECT = re.compile(r"(?:^|[.:;]\s+|\}\}\s*)((?:the|a|an|each|such)\s+[\w-]+(?:\s+[\w-]+){0,5}?)(?:['’]s\s+(?:responsibilit\w+|dut\w+|powers?|functions?))?\s+(?:shall|may|must)\b", re.I)


# X3 (Nov 2 2026): numbered item labels as they print in an amended list: '2.', '3.]', '[4] {{3}}.', '[6] {{5}}.'
NUM_LABEL_X3 = re.compile(r"^[\[\{\s]*\d+[\]\}\s]*(?:\{\{\s*\d+\s*\}\}|\d+)?[\]\}\s]*\.\]?\s")
NUM_OLD = re.compile(r"^\W*(?:\{\{)?\s*\d+\.\s")


def imperative_lead_in(span, text):
    """R2 (Oct 16 2026): the lead-in paragraph above a run of same-style list items ('1. {{Advise ...;}}' under 'The officer's
    responsibilities shall include the following:'), else None. Numbered runs are walked back too (list_lead_in only walks lettered ones)."""
    paras = [(m.start(), m.end()) for m in re.finditer(r"[^\n]+", text)]
    idx = next((i for i, (a, b) in enumerate(paras) if a <= span[0] < b), None)
    if idx is None:
        return None
    first = text[paras[idx][0]:paras[idx][1]]
    if not ITEM_LABEL.match(first) and not (NUM_LABEL_X3 if APPLY_X3 else NUM_OLD).match(first):
        return None
    paren = bool(PAREN_ITEM.match(first))
    j = idx - 1
    floor = lead_floor(paras, idx, text)
    while j >= floor:
        t = text[paras[j][0]:paras[j][1]]
        if not t.strip() or (PAREN_ITEM.match(t) if paren else (NUM_LABEL_X3 if APPLY_X3 else NUM_OLD).match(t) and not re.search(r":\s*(?:\}\})?\s*$", t)):
            j -= 1
        else:
            break
    if j < floor:
        return None
    lead = text[paras[j][0]:paras[j][1]]
    if re.search(r"(?:[:;]|\bfollowing|\binclude|\bensuring)\s*(?:\}\})?\s*$", lead) and GRANTING_LEAD.search(lead) and not AMEND_INSTR.search(lead):
        return lead
    return None


SCAN_LEAD_END = re.compile(r":\s*(?:\}\})?\s*$")
SCAN_LEAD_WORDS = re.compile(r"\b(?:shall|may|powers?|duties)\b", re.I)
NUMBERED_ITEM = re.compile(r"^\W*(?:\{\{)?\s*\d+\.\s")


def scan_back_lead_in(span, text, max_paras=80):
    """U4 (Oct 19 2026): the lead-in of a list item that neither list_lead_in nor imperative_lead_in found ('2. Evaluate the centers ...' under
    '1. Monitor ...' under '{{§ 212. Reporting. The department shall:}}'). Scans back, past the other list items and blank lines, to the nearest paragraph that
    ends with ':' and holds shall, may, powers or duties; a prose paragraph in between ends the scan. Returns the paragraph, else None."""
    paras = [(m.start(), m.end()) for m in re.finditer(r"[^\n]+", text)]
    idx = next((i for i, (a, b) in enumerate(paras) if a <= span[0] < b), None)
    if idx is None:
        return None
    first = text[paras[idx][0]:paras[idx][1]]
    if not (ITEM_LABEL.match(first) or NUMBERED_ITEM.match(first)):
        return None
    floor = lead_floor(paras, idx, text)
    for j in range(idx - 1, max(floor - 1, idx - max_paras), -1):
        t = text[paras[j][0]:paras[j][1]]
        if not t.strip():
            continue
        if SCAN_LEAD_END.search(t) and SCAN_LEAD_WORDS.search(t) and not AMEND_INSTR.search(t):
            return t
        if ITEM_LABEL.match(t) or NUMBERED_ITEM.match(t) or SCAN_LEAD_END.search(t):
            continue
        return None
    return None


NOMODAL_LEAD = re.compile(r"^\W*(?:\{\{)?\s*(?:\d+(?:-\w+)?\.\s*)?(?:\{\{)?\s*(?:the\s+)?(?:(?:powers?\s+and\s+)?(?:duties|functions|responsibilities|powers)(?:\s+and\s+(?:duties|functions|responsibilities|powers))?)\s+of\s+(?:the\s+)?((?:[\w-]+\s+){0,5}?(?:board|office|department|commission|council|committee|agency|authority|commissioner|director|division|bureau|task force|corporation|secretary|superintendent|institute|center|program|panel))\b[^.;:]{0,60}:\s*(?:\}\})?\s*$", re.I)


def nomodal_lead_actor(lead):
    m = NOMODAL_LEAD.match(re.sub(r"\s+", " ", lead or ""))
    return ("the " + m.group(1).strip()) if m else None


def nomodal_actor_lead_in(span, text, max_paras=80):
    """B2 (Oct 27 2026): the nearest ':' paragraph above an imperative list run that names a government actor and holds no modal ('The duties of the
    board:', 'Functions of the office:'). A prose paragraph in between, or any shall / may / must in the lead, ends the scan and the item stays flagged."""
    paras = [(m.start(), m.end()) for m in re.finditer(r"[^\n]+", text)]
    idx = next((i for i, (a, b) in enumerate(paras) if a <= span[0] < b), None)
    if idx is None:
        return None
    first = text[paras[idx][0]:paras[idx][1]]
    if not (ITEM_LABEL.match(first) or NUMBERED_ITEM.match(first)):
        return None
    floor = lead_floor(paras, idx, text)
    for j in range(idx - 1, max(floor - 1, idx - max_paras), -1):
        t = text[paras[j][0]:paras[j][1]]
        if not t.strip():
            continue
        if SCAN_LEAD_END.search(t):
            if GRANTING_LEAD.search(t) or AMEND_INSTR.search(t):
                return None
            return t if nomodal_lead_actor(t) else None
        if ITEM_LABEL.match(t) or NUMBERED_ITEM.match(t):
            continue
        return None
    return None


def lead_in_subject(lead):
    """The actor a granting lead-in names ('The chief diversity officer's responsibilities shall include' -> 'the chief diversity officer')."""
    clean = re.sub(r"\{\{|\}\}", "", lead)
    ms = list(LEAD_SUBJECT.finditer(clean))
    return ms[-1].group(1).strip() if ms else None


BENEFIT_RE = re.compile(r"\b(?:shall|will)\s+(?:also\s+)?(?:receive|be eligible to receive|be eligible for|be entitled to|be exempt(?:ed)?)\b", re.I)


PASSIVE_BENEFIT = re.compile(r"\binterest\s+shall\s+be\s+allowed\b|\bshall\s+not\s+be\s+required\s+to\s+pay\b|\bshall\s+be\s+credited\s+(?:with|for)\b|\bshall\s+be\s+reimbursed\b", re.I)


AWARDED_BENEFIT = re.compile(r"\bshall\s+be\s+awarded\b(?!\s+(?:by|pursuant|in\s+accordance))", re.I)


SALARY_INCREASE = re.compile(r"\b(?:salary|salaries|compensation|wages?)\b[^.;]{0,200}?\bshall\s+be\s+increased\b|\bshall\s+receive\s+an?\s+(?:\w+\s+)?salary\s+increase\b", re.I)
CONDITION_PRECEDENT = re.compile(r"\bshall\s+not\s+be\s+(?:implemented|paid|effective|operative)\b[^.;]{0,60}?\buntil\b[^.;]{0,400}?\b(?:shall|have|has)\s+(?:have\s+)?(?:delivered|certified|approved|filed|submitted|received|issued)\b", re.I)
# M36 (Oct 15 2026): 'No expenditure may be made ... until a certificate ...', 'shall not occur until', 'shall not take place until' are conditions on another provision
CONDITION_PRECEDENT_M36 = re.compile(r"\bno\s+(?:expenditure|payment|disbursement)s?\s+(?:may|shall)\s+be\s+made\b[^.;]{0,300}?\buntil\b|\bshall\s+not\s+(?:occur|take\s+place)\s+until\b"
                                  r"|\bshall\s+not\s+(?:proceed\s+with|commence)\b[^.;]{0,200}?\buntil\b", re.I)      # O5 (Oct 16 2026)


BENEFIT_WINDOW = re.compile(r"\bbenefits?\s+of\s+this\s+(?:sub)?(?:paragraph|section|subdivision|title|article|clause)\s+shall\s+be\s+available\b|\bshall\s+be\s+(?:eligible|entitled)\s+(?:for|to)\s+(?:the\s+)?(?:benefits|exemption)\b", re.I)


BOARD_SALARY = re.compile(r"^\W*(?:the\s+)?(?:chairman|chairperson|chair|members?)\b[^.;]{0,140}?\bshall\s+receive\s+an?\s+(?:annual\s+)?(?:salary|stipend)\b", re.I)


def salary_entitlement(q):
    """M32 (Oct 14 2026): 'the basic annual salary of officers and employees ... shall be increased by two percent': the salary is the
    subject, no government actor precedes the modal and none is named as the one who increases it."""
    if BOARD_SALARY.search(q or ""):          # H1 (Oct 28 2026): 'the chairman and the members of the authority ... shall receive a salary' (2009-A4687-02)
        return True
    m = SALARY_INCREASE.search(q or "")
    if not m or GOV_ACTOR.search(q[:m.start()]) or GOV_ACTOR.search(q[m.start():m.end()].replace("officers", "").replace("employees", "")):
        return False
    return not re.match(r"\s*by\s+(?:the|such|said)\s", q[m.end():m.end() + 20], re.I)


PAID_ENTITLEMENT = re.compile(r"\b(?:lump[\s-]sum(?:\s+payment)?|(?:uniform\s+|clothing\s+|longevity\s+)?allowance|stipend)\b[^.;]{0,100}?\bshall\s+be\s+paid\b", re.I)


def paid_entitlement(o, q):
    """R5 (Oct 16 2026): 'a lump sum shall be paid each year to an employee', 'a uniform allowance shall be paid': the amount is the
    subject and the payee is the employee. The actor is only 'the state' or Unspecified, so no government body acts in the sentence."""
    m = PAID_ENTITLEMENT.search(q or "")
    if not m or GOV_ACTOR.search(q[:m.start()]):
        return False
    actor = re.sub(r"^(?:the|a|an)\s+", "", (o.get("actor_raw") or "").strip().lower())
    return o.get("agency") in (None, "Unspecified") or actor in ("", "state", "unspecified")


PAYMENT_TIMING = re.compile(r"\b(?:amounts?|aid|grants?|apportionments?|reimbursements?|payments?)\b[^.;]{0,80}?\bshall\s+(?:be\s+payable\s+(?:on|in|within|by)\b|be\s+made\s+(?:on|in|within|by)\b[^.;]{0,120}?\bto\s+(?:the\s+|such\s+|each\s+|eligible\s+)?(?:recipients?|districts?|school|applicants?|grantees?|eligible|beneficiar))", re.I)


def payment_timing_beneficiary(q):
    """N3 (Oct 31 2026): 'Such approved amounts shall be payable on the same day in September' is a payment schedule for aid recipients; the amount is the
    subject. 'the comptroller shall pay' keeps its record (a government noun precedes the modal)."""
    m = PAYMENT_TIMING.search(q or "")
    if not m:
        return False
    modal = re.search(r"\bshall\b", q[m.start():])
    return not GOV_ACTOR.search(q[:m.start() + modal.start()])


def ag13_layoff(q, text):
    """AG13: the quote's own sentence says suspension, demotion or layoff 'shall be made in the inverse order of original appointment'."""
    sp = locate_span(q, text)
    return bool(sp) and bool(AG13_LAYOFF.search(context_sentence(sp, text)[0]))


APPLY_B104 = True          # Nov 24 2026 (B104): an employee, officer or member who 'shall receive' pay is the beneficiary even when the employer is named first (2013-S7845 x8); dry run 16 records, all checked
B104_PAY = re.compile(r"(?i)\bshall\s+(?:receive|continue\s+to\s+receive|be\s+entitled\s+to)\s+(?:an?\s+|the\s+|such\s+|any\s+|no\s+)?(?:[\w,-]+\s+){0,4}?(?:salary|salaries|bonus|pay|payment|increment|location\s+pay|stipend|lump\s+sum|compensation|reimbursement|allowance|differential|benefit|retirement\s+benefit|credit|increase)\b")
B104_SUBJ = re.compile(r"(?i)^\W*(?:effective\s+[^,]{3,40}(?:,\s*\d{4})?,\s*)?(?:each|every|any|all|such|an?|the|no)?\s*(?:such\s+)?(?:[a-z-]+\s+){0,2}(?:officers?|employees?|members?|retirees?|incumbents?|beneficiar(?:y|ies)|pensioners?|survivors?)\b")
B104_FRAG = re.compile(r"(?i)^\W*(?:who|whose|shall\s+(?:receive|continue\s+to\s+receive|be\s+entitled))\b")          # Tal ruling 6 (Dec 1 2026): pay a person "shall receive" is an entitlement even when the quote starts at the modal (reverses M13 for pay words)


def b104_employee_pay(q):
    m = B104_PAY.search(q or "")
    if not m or not (B104_SUBJ.match(q) or B104_FRAG.match(q)):
        return False
    return not re.search(r"(?i)\bappointed\s+by\b|\bshall\s+(?:appoint|fix|pay|establish)\b", q[:m.start()])


APPLY_B195 = True          # Dec 5 2026 (B195): audit 20261205 A (2025-S10102-09..-11); 6 drops


APPLY_B205R = True         # Dec 17 2026 (Tal ruling B205)
B205_CYCLE = re.compile(r"(?i)\b(?:annually|biennially|each\s+year|every\s+(?:year|two\s+years))\s+thereafter\b|\band\s+(?:annually|biennially)\b")
B205_START = re.compile(r"(?i)^\W*(?:commencing|beginning|starting|effective|on\s+and\s+after|from\s+and\s+after|as\s+of)\b")
APPLY_B209 = True          # Dec 8 2026 (B209): audit 20261208 A (2025-S811-05); 4 records
APPLY_B205 = True          # Dec 7 2026 (B205): audit 20261207 B (2009-A41011); 12 dates filled, 69 left for a ruling
APPLY_B204 = True          # Dec 7 2026 (B204): audits 20261207 A and B (2025-S8383-04..-08); 5 records
B204_PAY = re.compile(r"(?i)^\W*(?:effective\s+[A-Z][a-z]+\s+\d{1,2},\s+\d{4},\s+)?(?:the\s+)?(?:minimum\s+)?(?:annual\s+|basic\s+annual\s+)?(?:stipends?|salar(?:y|ies)|wages?|hourly\s+rates?|compensation)\b[^.;]{0,120}?\bshall\s+(?:be\s+increased|increase|be\s+(?:\$|at\s+least\s+\$)|be\s+raised)")


APPLY_B156_DEPOSIT = True     # B156 (2023-S9077-03/04/06): parallel fund-deposit shares are not benefit entitlements
B156_DEPOSIT = re.compile(r"(?i)\b(?:revenues?|moneys?|funds?|proceeds|receipts)\b[^.;]{0,200}?\bshall\s+be\s+(?:credited\s+to\s+and\s+)?(?:deposited|paid)\s+(?:in|into)\b[^.;]{0,160}?\b(?:fund|account|treasury)\b")


def benefit_entitlement(o, q):
    """M13 (Oct 11 2026). 'Eligible dwelling units ... shall receive a partial abatement', 'such property shall be exempt', 'the owner shall be
    entitled to': the grammatical subject is the beneficiary. Dropped when no government noun precedes the modal and the record's
    actor_raw does not appear in the quote."""
    if APPLY_B156_DEPOSIT and B156_DEPOSIT.search(q or ""):
        return False          # B156 (Dec 19 2026): 'revenues ... shall be credited to and deposited in a special fund' is a fund-deposit rule, not a beneficiary's entitlement
    if APPLY_B204 and B204_PAY.search(q or ""):
        return True           # B204 (Dec 7 2026, Tal ruling 6): 'the minimum stipend ... shall increase by three percent to $11,102' sets pay; no government actor
    if APPLY_B195 and re.search(r"(?i)\baudit\s+and\s+warrant\b|\bwarrant\s+of\s+the\s+(?:state\s+)?comptroller\b", q or ""):
        return False          # B195 (Dec 5 2026, Tal ruling 3): a payout on the comptroller's audit and warrant is a payout rule, a record
    if salary_entitlement(q) or paid_entitlement(o, q):
        return True
    if APPLY_B104 and b104_employee_pay(q):
        return True
    if payment_timing_beneficiary(q):          # N3 (Oct 31 2026)
        return True
    am_ = AWARDED_BENEFIT.search(q or "")      # M27: 'shall be awarded' to a beneficiary; 'awarded by the board' / 'contracts shall be awarded' is the board's act
    if am_ and not GOV_ACTOR.search(q[:am_.start()]) and not re.search(r"\bcontracts?\b", q[:am_.start()], re.I):
        actor0 = re.sub(r"^(?:the|a|an|such|each|any)\s+", "", (o.get("actor_raw") or "").strip().lower())
        if not actor0 or actor0 not in q.lower():
            return True
    bw = BENEFIT_WINDOW.search(q or "")      # S6b (Oct 17 2026): 'the benefits of this subparagraph shall be available in ...' is an availability window for beneficiaries
    if bw and not GOV_ACTOR.search(q[:bw.start()]) and not GOV_ACTOR.search(q[bw.start():bw.end()]):
        return True
    pm = PASSIVE_BENEFIT.search(q or "")      # M22 (Oct 13 2026): 'Interest shall be allowed', 'shall not be required to pay': the subject is an amount or a beneficiary
    if pm and not GOV_ACTOR.search(q[:pm.start()]):
        actor0 = re.sub(r"^(?:the|a|an|such|each|any)\s+", "", (o.get("actor_raw") or "").strip().lower())
        # M27 (Oct 13 2026): only an actor_raw named BEFORE the modal is the subject; 'adopted by the village of Penn Yan' after it is not
        if not GOV_ACTOR.search(actor0) or actor0 not in q[:pm.start()].lower():
            return True
    cl = CLAIM_PASSIVE.search(q or "") if APPLY_U9 else None      # U9 (Oct 19 2026): 'the claim shall be paid', 'the amount shall be computed': the claim or amount is the subject
    if cl and not GOV_ACTOR.search(q[:cl.start()]) and not GOV_ACTOR.search(q[cl.start():cl.end()]):
        actor0 = re.sub(r"^(?:the|a|an|such|each|any)\s+", "", (o.get("actor_raw") or "").strip().lower())
        if not GOV_ACTOR.search(actor0) or actor0 not in q[:cl.start()].lower():
            return True
    if APPLY_N1 and amount_rule_subject(q):
        return True
    m = BENEFIT_RE.search(q or "")
    if not m or GOV_ACTOR.search(q[:m.start()]) or len(re.findall(r"[A-Za-z]+", q[:m.start()])) < 2:      # a quote that starts at the modal names no subject: the record stays
        return False
    if GRANT_WORD.search(q[:m.start()]) or re.search(r"\b(?:notice|training|instruction)\b", q[m.end():m.end() + 60], re.I):
        return False        # an authorization comes first ('is hereby authorized ... any increase shall be exempt'), or receiving notice or training is the government's duty to give
    actor = re.sub(r"^(?:the|a|an|such|each|any)\s+", "", (o.get("actor_raw") or "").strip().lower())
    return bool(actor) and actor not in q.lower()


CLAIM_PASSIVE = re.compile(r"\b(?:claims?|amounts?)\b[^.;]{0,80}?\bshall\s+be\s+(?:paid|computed|calculated|determined|allowed|credited)\b(?!\s+by\b)", re.I)       # U9

# N1 (Oct 19 2026): the amount, rate, cap or term is the grammatical subject; the department / system named in the quote is not the actor
AMOUNT_SUBJECT = re.compile(
    r"\b(?:(?:final\s+average\s+)?salary|rate\s+of\s+(?:such\s+)?(?:contribution|interest)|amount\s+equal\s+to\s+the\s+amount|amount\s+of\s+such\s+additional\s+accrual"
    r"|supplemental\s+(?:retirement\s+allowances?|pensions?)|state\s+reimbursement\s+otherwise\s+payable)\b[^.;]{0,260}?\bshall\s+(?:first\s+)?(?:be|continue)\b"
    r"|\bno\s+grant\s+shall\s+be\s+made\b[^.;]{0,200}?\bin\s+excess\s+of\b"
    r"|\bshall\s+be\s+valid\s+for\s+a\s+period\b[^.;]{0,60}?\bnot\s+to\s+exceed\b"
    r"|^\W*(?:the\s+)?claims?\s+for\s+an?\s+\w+[^.;]{0,120}?\bshall\s+be\s+submitted\b"
    r"|^\W*applications?\s+for\s+\w+[^.;]{0,80}?\bshall\s+be\s+made\b[^.;]{0,60}?\bforms?\s+prescribed\s+by\b", re.I)


def amount_rule_subject(q):
    """N1: grant caps, permit term caps, benefit-rate and amount rules, claim and application form procedures. Dropped when the subject word
    opens the match (no government noun heads the sentence before it)."""
    m = AMOUNT_SUBJECT.search(q or "")
    if APPLY_AF2 and m and re.search(r"\bforms?\s+prescribed\s+by\s*$", m.group(0), re.I) and GOV_ACTOR.search(q[m.end():m.end() + 60]):
        return False          # AF2 (coordinator, Nov 10 2026): forms prescribed by a government body are that body's duty to prescribe, not a bare entitlement term
    return bool(m) and not GOV_ACTOR.search(q[:m.start()]) and not re.search(r"\bshall\s+be\s+applied\b", m.group(0), re.I) and not re.match(r"\s+(?:established|fixed|set|appointed)\s+by\b", q[m.end():m.end() + 30], re.I)


# N2: availability and expiry windows of a law's own provisions ('shall remain in full force and effect only until and including June 23, 2015')
WINDOW_N2 = re.compile(r"\bno\s+benefits?\b[^.;]{0,80}\bshall\s+be\s+granted\b[^.;]{0,80}\bafter\b|\bbenefits?\b[^.;]{0,60}\bshall\s+be\s+available\b"
                       r"|^\W*the\s+provisions\s+of\s+(?:this\s+act|sections?\b[^.;]{0,60}\bof\s+this\s+act)\b[^.;]{0,100}?\bshall\s+remain\s+in\s+full\s+force\s+and\s+effect\b", re.I)
# N3: goal statements, findings and litigation consequences
GOAL_N3 = re.compile(r"\bit\s+is\s+the\s+intent\b|^\W*(?:the\s+)?purposes?\s+of\s+this\s+\w+\s+(?:is|are)\b|\bthe\s+legislature\s+finds\b|\bgoals?\s+of\b[^.;]{0,60}\bmay\s+include\b", re.I)
DEEMED_N3 = re.compile(r"^\W*shall\s+be\s+deemed\s+(?:abandoned|withdrawn|waived|denied)\b", re.I)


def goal_or_window(q):
    """Returns (rule, reason) for N2 / N3, else None."""
    if APPLY_N2:
        m = WINDOW_N2.search(q or "")
        if m and not GOV_ACTOR.search(q[:m.start()]):
            return "benefit_window", "an availability or expiry window for a law's own provisions or a benefit; no government verb names an actor"
    if APPLY_N3:
        if GOAL_N3.search(q or "") and not re.search(r"\b(?:shall|must|authorized)\b|\bmay\b(?![^.;]{0,20}\binclude\b)", q):
            return "goal_statement", "a statement of intent, purpose, finding or goal; no operative modal on a government actor"
        if DEEMED_N3.match(q or ""):
            return "goal_statement", "a litigation consequence ('shall be deemed abandoned'), not a duty of the government actor"
    return None

RESIDENCY_EXCEPTION = re.compile(r"\bmay\s+(?:be\s+)?appoint(?:ed)?\s+(?:an?\s+)?\w+\s+residing\b"
                                 r"|\bmay\s+be\s+(?:appointed|employed|elected|designated)\b[^.;]{0,80}\bnotwithstanding\b[^.;]{0,80}\bresiden(?:ce|cy|t|ts)\b"
                                 r"|\bnotwithstanding\b[^.;]{0,80}\bresiden(?:ce|cy)\b[^.;]{0,100}\bmay\s+(?:be\s+)?(?:appoint\w*|employ\w*|elect\w*|designat\w*)\b", re.I)          # U9
HEREBY_AUTH = re.compile(r"\bhereby\s+(?:further\s+)?authoriz(?:es|ed)\b", re.I)
HEREBY_AUTHORIZES = re.compile(r"\bhereby\s+(?:further\s+)?authorizes\s+((?:the|such|said|each)\s+[\w'-]+(?:\s+[\w'-]+){0,3}?)(?=\s+(?:and|to)\b|[,.;]|$)", re.I)
BDC_NOTIFY = re.compile(r"shall\s+notify\s+the\s+legislative\s+bill\s+drafting\s+commission", re.I)
REVIEWED_AS_IF = re.compile(r"shall\s+be\s+reviewed\s+as\s+if\s+(?:it|such\s+application)\s+had\s+been\s+(?:received|filed|made)\s+on\s+or\s+before", re.I)     # O1 (Oct 16 2026)


_PRON = r"(?:his|her|hers|she|he|himself|herself|him|his or her|her or his|he or she|she or he|himself or herself|herself or himself|him or her|her or him)"
GENDER_EDIT = re.compile(r"^[\s,;]*(?:(?:or|and|/)?\s*%s\b[\s,;]*)+$" % _PRON, re.I)
# G1 (Oct 27 2026): provisos inside a section that grants a local tax power are conditions of the power, not records
APPLY_X13_TAX = True          # X-13 (Tal, Dec 19 2026)
X13_TAX_PERIOD = re.compile(r"\benactment\s+of\s+such\s+(?:a\s+)?local\s+law\s+may\s+provide\s+for\s+the\s+imposition\b[^.]{0,80}\btax\b[^.]{0,40}\bfor\s+a\s+period\s+to\s+expire\b", re.I)
TAX_POWER_GRANT = re.compile(r"\bis\s+hereby\s+authorized\s+and\s+empowered\s+to\s+adopt\s+and\s+amend\s+local\s+laws?\s+imposing\b[^.]{0,200}\btax\b|\bare\s+hereby\s+authorized\s+and\s+empowered\s+to\s+adopt\s+and\s+amend\s+local\s+laws?\s+imposing\b[^.]{0,200}\btax\b", re.I)
TAX_PROVISO = re.compile(r"shall\s+be\s+joined\s+as\s+a\s+party\s+in\s+any\s+action\s+or\s+proceeding\s+brought\s+to\s+collect\s+the\s+tax"
                         r"|each\s+enactment\s+of\s+such\s+a\s+local\s+law\s+may\s+provide\s+for\s+the\s+imposition\s+of\s+[^.]{0,80}?tax\s+for\s+a\s+period\s+of\s+time\s+no\s+longer\s+than\s+three\s+years", re.I)
# G2 (Oct 27 2026): '[tax commission] {{commissioner}}', '[it] {{he or she}}': a noun-phrase or word swap with no modal, number, date or place is reprinted text
NAME_SWAP_PAIR = re.compile(r"\[([^\[\]]{1,80})\]\s*\{\{([^{}]{1,80})\}\}")
NAME_SWAP_BAD = re.compile(r"\d|\b(?:shall|must|may|can|will|required|authorized|empowered|directed|power|duty|responsible|within|after|before|until|by|from|county|city|town|village|state|january|february|march|april|june|july|august|september|october|november|december|year|years|day|days|month|months|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|\w+ty|hundred|thousand|million|first|second|third|fourth|fifth|\w+th)\b", re.I)
NAME_SWAP_EDGE = {"in", "for", "and", "or", "to", "of", "with", "on", "at", "as", "that", "which", "but", "if", "than", "until"}
NAME_SWAP_NEW = re.compile(r"^(?:(?:the|such|said)\s+)?(?:(?:[\w'-]+\s+){0,2}(?:commissioner|department|office|division|board|commission|chair|chairperson|chairman|superintendent|director|officer|authority|agency|bureau|council|committee)s?|it|its|they|them|their|%s)$" % _PRON, re.I)
NAME_SWAP_CITE = re.compile(r"\b(?:subdivisions?|paragraphs?|subparagraphs?|sections?|clauses?|subclauses?)\s+$", re.I)


def existing_actor_only(o, span, text):
    """N5 (Oct 19 2026): 'State agencies {{and municipalities}} ... shall respond': every braced block in the sentence is 'and/or <actor>' ahead of the
    modal and the record's actor_raw sits outside the braces, so the record restates the pre-existing duty."""
    sent = context_sentence(span, text)[0]
    blocks = list(re.finditer(r"\{\{(.*?)\}\}", sent, re.S))
    mm = re.search(r"\b(?:shall|must|may)\b", sent)
    if not blocks or not mm or not all(re.match(r"^\s*(?:and|or)\s+(?:the\s+)?[A-Za-z' -]{3,60}$", b.group(1)) and b.end() <= mm.start() for b in blocks):
        return False
    actor = re.sub(r"^(?:the|a|an|such|each|any)\s+", "", (o.get("actor_raw") or "").strip().lower())
    if len(actor) < 4:
        return False
    outside = re.sub(r"\{\{.*?\}\}", " ", sent, flags=re.S).lower()
    return actor in outside and not any(actor in b.group(1).lower() for b in blocks) and bool(re.search(re.escape(actor) + r"\s*\{\{\s*(?:and|or)\s", sent, re.I))      # the braces sit right after the actor


# V1-V3 (Oct 20 2026): the last not-real classes of the Oct 19 bulk verification
CONTENT_LEAD = re.compile(r"\b(?:reports?|stud(?:y|ies)|plans?|applications?|notices?|statements?|proposals?|assessments?|analys[ie]s|process(?:es)?)\b[^.:;]{0,120}?\bshall\s+(?:include|contain|set\s+forth)\b[^.:;]{0,80}:\s*(?:\}\})?\s*$", re.I)
# P1 (Oct 29 2026): more lead-in forms that describe the content of one deliverable
CONTENT_LEAD_P1 = re.compile(r"(?:\bshall,?\s+at\s+a\s+minimum,?|\bprotocols?\s+shall\s+include\b|\bshall\s+also\s+include\b|\bthe\s+agreement\s+shall\s+include\b)[^.:;]{0,120}:\s*(?:\}\})?\s*$", re.I)
CRITERIA_LEAD = re.compile(r"\bshall\s+(?:determine\s+whether|consider)\s*:\s*(?:\}\})?\s*$", re.I)          # V1B: 7 records database-wide incl. 2 gold-real (2011-A5318-09, -11); off
CRITERIA_ITEM_MODAL = re.compile(r"\b(?:shall|must|may)\b", re.I)          # X1: a criteria item that states its own modal stays a record
APPLY_B30 = True          # Oct 30 2026; a rule dropping over 40 records database-wide is set False
CONTENT_LEAD_B30 = re.compile(r"\b(?:agreement|contract|lease|procedures|protocols)\s+shall,?\s+(?:at\s+a\s+minimum,?\s*(?:include|contain)?|include|contain|set\s+forth)[^.:;]{0,40}:\s*(?:\}\})?\s*$", re.I)
SECTION_SUNSET = re.compile(r"^\W*(?:and\s+)?provided\s+(?:further\s+)?that\s+(?:section|sections|subdivision)\s+[\w\s,and-]{1,40}\s+of\s+this\s+act\s+shall\s+expire\s+and\s+be\s+deemed\s+repealed\b", re.I)
CONTENT_LEAD_NOT = re.compile(r"\b(?:powers?|dut(?:y|ies)|responsibilit\w+|functions?)\b", re.I)
LIMITED_LEAD = re.compile(r"\b(?:shall|may)\s+(?:be\s+)?limited\s+to\s*:\s*(?:\}\})?\s*$", re.I)
CAP_ITEM = re.compile(r"^\W*(?:\(?\w{1,4}[.)]\s*)?for\s+[^,;]{3,80},\s+(?:not\s+more\s+than|no\s+more\s+than|not\s+to\s+exceed)\b", re.I)
CAP_SUBJECT = re.compile(r"^\W*(?:the\s+)?(?:fees?|surcharges?|charges?|rates?|contracts?\s+price|total\s+amount|aggregate\s+amount)\b[^.;]{0,120}?\bshall\s+not\s+exceed\b", re.I)
DEFINITION = re.compile(r"^\W*(?:the\s+term\s+)?[\"“'][^\"”']{1,90}[\"”']\s+(?:shall\s+mean|means)\b|^[^.;,]{1,90}?\bshall\s+mean\b", re.I)
FOIL_NONDISCLOSURE = re.compile(r"\bshall\s+not\s+be\s+subject\s+to\s+disclosure\s+under\s+article\s+six\s+of\s+the\s+public\s+officers\s+law\b|\bmay\s+deny\s+access\s+to\s+(?:such\s+|the\s+)?records\b", re.I)
FOIL_SECTION = re.compile(r"\bsection\s+(?:87|eighty-seven)\s+of\s+the\s+public\s+officers\s+law\b", re.I)
DESIGNATION = re.compile(r"\bshall\s+constitute\s+(?:respectively\s+)?the\s+interim\b|\bshall\s+consist\s+of\b|\bshall\s+be\s+the\s+members\s+of\b", re.I)
ELECTION_MECH = re.compile(r"^\W*the\s+offices?\s+of\b[^.;]{0,160}\bshall\s+be\s+filled\s+by\s+(?:election|appointment)\b", re.I)
OTHER_MODAL = re.compile(r"\b(?:shall|must|may|directed|authorized|empowered|required)\b", re.I)
DUTY_NOUNS = re.compile(r"\b(?:powers?|dut(?:y|ies)|responsibilit\w+|functions?)\b", re.I)


def item_lead_full(span, text, max_paras=60, keep_markup=False):
    """V1: the complete lead-in of a list item. Walks back over the other list items (lettered, numbered, parenthesised) and blank lines to the first
    paragraph that is not an item, or the nearest item that itself ends with ':'; returns it only when it ends with ':' (o['lead_in'] keeps just 400 characters)."""
    paras = [(m.start(), m.end()) for m in re.finditer(r"[^\n]+", text)]
    idx = next((i for i, (x, y) in enumerate(paras) if x <= span[0] < y), None)
    if idx is None:
        return None
    il = (lambda x: ITEM_LABEL.match(x) or (APPLY_Q1 and ITEM_LABEL_ROMAN.match(x)))          # Q1: 'viii.' / 'xiii.' labels have four characters
    first = text[paras[idx][0]:paras[idx][1]]
    if not (il(first) or NUMBERED_ITEM.match(first)):
        return None
    floor = lead_floor(paras, idx, text)
    for j in range(idx - 1, max(floor - 1, idx - max_paras), -1):
        t = text[paras[j][0]:paras[j][1]]
        if not t.strip():
            continue
        if SCAN_LEAD_END.search(t):
            return None if AMEND_INSTR.search(t) else (t if keep_markup else re.sub(r"\{\{|\}\}", "", t))
        if il(t) or NUMBERED_ITEM.match(t):
            continue
        return None
    return None


APPLY_B110 = True        # Nov 24 2026 (Tal's ruling, criteria.md "Rulings"): an appointment clause in new matter is a duty of EACH government actor that appoints; OFF until Tal's blind sample
B110_ACTOR = (r"(?:governor|temporary\s+president(?:\s+of\s+the\s+senate)?|speaker(?:\s+of\s+the\s+assembly)?|(?:minority|majority)\s+leader(?:\s+of\s+the\s+(?:senate|assembly))?"
              r"|board\s+of\s+regents|mayor|county\s+executive|comptroller|attorney\s+general|chief\s+judge|board\s+of\s+supervisors|(?:county\s+)?legislature|city\s+council|town\s+board"
              r"|commissioner(?:\s+of\s+(?!and\b|or\b)[a-z]+(?:\s+(?!and\b|or\b|upon\b|with\b|to\b)[a-z]+){0,3})?"
              r"|secretary\s+of\s+state|lieutenant\s+governor|state\s+comptroller|chancellor(?:\s+of\s+the\s+[a-z]+(?:\s+[a-z]+){0,3})?"
              r"|(?:president|chair(?:person|man|woman)?|director|superintendent|executive\s+director)\s+of\s+(?:the\s+)?(?!and\b|or\b)[a-z]+(?:\s+(?!and\b|or\b|upon\b|with\b|to\b)[a-z]+){0,4})")          # Dec 3 2026: secretary of state, lieutenant governor, presidents, chairs, directors (audit 20261203: 2023-S7537-02)
B110_WORD = re.compile(r"\b(?:appoint\w*|designat\w*|nominat\w*|recommend\w*|select\w*|named)\b", re.I)
B110_BY = re.compile(r"\b(?:by|recommendation\s+of|nomination\s+of|appointees?\s+of)\s+the\s+(" + B110_ACTOR + r")\b", re.I)
B110_SHALL = re.compile(r"\bthe\s+(" + B110_ACTOR + r")\s+shall\s+(?:appoint|designate|name)\b", re.I)
B110_COMPOSITION = re.compile(r"\b(?:shall\s+(?:consist|be\s+(?:composed|comprised|appointed))|consist(?:s|ing)?\s+of|composed\s+of|comprised\s+of|members?\s+(?:to\s+be\s+|shall\s+be\s+)?appointed)\b", re.I)
B110_HEREBY = re.compile(r"\b(?:is|are)\s+hereby\s+(?:created|established)\b|\bthere\s+is\s+hereby\s+(?:created|established)\b", re.I)


def b110_appointers(q):
    """B110: the government actors a clause names as appointing, designating or recommending, in order and de-duplicated ([] when none or the flag is off). Election wording is never matched."""
    if not APPLY_B110 or not q:
        return []
    found = []
    for m in B110_SHALL.finditer(q):
        found.append((m.start(), m.group(1)))
    for m in B110_BY.finditer(q):
        if B110_WORD.search(q[:m.start()]) or m.group(0).lower().startswith(("recommendation", "nomination", "appointee")):
            found.append((m.start(), m.group(1)))
    lm = re.search(r"\b(?:appointed|designated|nominated)\s+by\s+each\s+of\s+the\s+following\s*:(.*)$", q, re.I | re.S)          # Dec 3 2026: list form (2015-A10255-52..55)
    if lm:
        for m in re.finditer(r"\bthe\s+(" + B110_ACTOR + r")\b", lm.group(1), re.I):
            found.append((lm.start(1) + m.start(), m.group(1)))
    out, seen = [], set()
    for _, a in sorted(found):
        k = re.sub(r"\s+", " ", a.lower())
        if k not in seen:
            seen.add(k); out.append(re.sub(r"\s+", " ", a))
    return out


B110_CTX = {"text": None}          # the law text of the record gate_record is judging (set there); None outside the gate
B110_TERM = re.compile(r"\bterms?\s+of\s+office\b|\bshall\s+serve\s+for\s+a\s+term\b|\bfor\s+a\s+term\b|\bterms?\s+of\s+(?:\w+\s+){1,2}years?\b", re.I)
B110_REC = re.compile(r"\b(?:recommendation|nomination)\s+of\s+the\s+(" + B110_ACTOR + r")\b", re.I)


def b110_new_matter(q, text):
    """B110: the appointing phrase itself sits inside {{ }} new matter of its sentence; true for text with no markers (a wholly new act or section).
    The braces are read as a per-character mask (a sentence may start inside a block opened earlier); for 'X shall appoint / designate ...' the object counts as part of the phrase."""
    if not text or "{{" not in text:
        return True
    sp = locate_span(q, text)
    if not sp:
        return "{{" in q
    sent = context_sentence(sp, text)[0]
    at = text.find(sent)
    pre = text[:at] if at >= 0 else text[:sp[0]]
    inside = pre.rfind("{{") > pre.rfind("}}")
    clean, mask, i = [], [], 0
    while i < len(sent):
        if sent.startswith("{{", i):
            inside = True; i += 2; continue
        if sent.startswith("}}", i):
            inside = False; i += 2; continue
        clean.append(sent[i]); mask.append(inside); i += 1
    clean = "".join(clean)
    for rx, reach in ((B110_SHALL, 90), (B110_BY, 0)):
        for m in rx.finditer(clean):
            if any(mask[m.start():min(len(mask), m.end() + reach)]) if reach else mask[m.start()]:
                return True
    return False


def b110_keep(q):
    """B110: the gates keep this quote: it names an appointing government actor in new matter and is not a term-length sentence."""
    return bool(APPLY_B110 and b110_appointers(q) and not B110_TERM.search(q) and b110_new_matter(q, B110_CTX["text"]))


def b110_recommender_actor(o, text):
    """B110: a record the gates kept only because of B110, whose single appointing phrase is 'upon the recommendation of X', takes X as actor_raw (the model's actor stays otherwise)."""
    if not APPLY_B110:
        return False
    q = o.get("quote") or ""
    m = B110_REC.search(q)
    if not m or len(b110_appointers(q)) != 1:
        return False
    actor = re.sub(r"\s+", " ", m.group(1))
    if re.sub(r"^(?:the|a|an)\s+", "", (o.get("actor_raw") or "").strip().lower()) == actor.lower():
        return False
    import copy
    gates = lambda flag: (globals().__setitem__("APPLY_B110", flag), gate_record(copy.deepcopy(o), text, "{{" in text))[1]
    try:
        off = gates(False)
        on = gates(True)
    finally:
        globals()["APPLY_B110"] = True
    if not off or on:
        return False
    o.update(actor_raw="the " + actor, agency="Unspecified", agency_full="Unspecified", agency_matched=False, agency_unit=None, agency_group=None,
             jurisdiction=None, agency_org_type=None, b110_recommender=True)
    return True


APPLY_B159 = False         # Dec 1 2026 (Tal ruling 1, criteria.md "Rulings"): an ex officio member clause naming a resolvable government official is that official's duty; OFF until Tal's blind sample
B159_EX = re.compile(r"\bex[\s-]+officio\b|\bshall\s+(?:each\s+)?serve\s+as\s+(?:a\s+|an\s+)?(?:\w+\s+)?members?\b", re.I)
B159_OFFICIAL = re.compile(r"\bthe\s+((?:" + B110_ACTOR + r")|(?:secretary|director|chair(?:person|man)?|superintendent|president|chancellor|executive\s+director)\s+of\s+(?:the\s+)?[a-z]+(?:\s+(?!and\b|or\b|shall\b|to\b|who\b)[a-z]+){0,3})", re.I)


B159_LEAD = re.compile(r"\b(?:consist|composed|comprised|compris\w+|made\s+up|include|including|members?)\b[^.:;]{0,160}(?:including|following|as\s+follows|include|:)\s*:?\s*(?:\}\})?\s*$", re.I)
B159_ITEM = re.compile(r"^\W*(?:\(?[a-z0-9]{1,3}[.)]\s*)?(?:\{\{\s*)?(?:the\s+)?[\w'-]+(?:\s+[\w'-]+){0,7}?(?:,\s*or\s+(?:his\s+or\s+her|her\s+or\s+his|a|the|their)\s+designee)?\s*(?:,?\s*who\s+shall\s+(?:serve\s+as|be\s+designated\s+as|be)\s+(?:the\s+)?(?:chair\w*|co-?chair\w*|vice[- ]chair\w*))?\s*[;,.]?\s*(?:\}\})?\s*(?:and|or)?\s*$", re.I)


def b159_official(q, lead=None):
    """B159: the first government official an ex officio member clause names ('the commissioner of health, or his or her designee, shall serve as a member'), else None.
    Dec 23 2026 rework: a list item that is only an official (with an optional designee and 'who shall serve as chair') under a membership lead ('The board shall consist of the following members:') counts too."""
    if not APPLY_B159 or not q or QUALIFICATION.search(q):
        return None
    if not B159_EX.search(q):
        if not (lead and B159_LEAD.search(re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", lead)).strip()[-260:]) and re.search(r"\bmember", lead[-260:], re.I)
                and (B159_ITEM.match(q) or re.match(r"(?i)^\W*(?:\(?[a-z0-9]{1,3}[.)]\s*)?the\s+[^;]{1,120}?\bdesignee\b[^;]{0,60}(?:;|$)", q)) and not re.search(r"\b(?:shall|must|may)\s+(?!serve|be\s+designated)", q)):
            return None
    for m in B159_OFFICIAL.finditer(q):
        phrase = re.sub(r"\s+", " ", m.group(1)).strip()
        if re.fullmatch(B110_ACTOR, phrase, re.I) and (not phrase.lower().startswith("commissioner") or lead):
            return phrase
        canon, _ = eo.match_agency(phrase, LOOKUP, BY_CANON)
        if canon:
            return phrase
    return None


def b159_keep(q, lead=None):
    """B159: the gates keep this quote (designation, qualification, membership-list item): an ex officio clause that names a resolvable official."""
    return bool(b159_official(q, lead))


def b159_official_actor(o, text):
    """B159: a record kept only because of B159 takes the named official as actor_raw (resolved later by the usual agency chain)."""
    if not APPLY_B159:
        return False
    off = b159_official(o.get("quote") or "")
    if not off:
        return False
    import copy
    gates = lambda flag: (globals().__setitem__("APPLY_B159", flag), gate_record(copy.deepcopy(o), text, "{{" in text))[1]
    try:
        was = gates(False)
        now = gates(True)
    finally:
        globals()["APPLY_B159"] = True
    if not was or now:
        return False
    o.update(actor_raw="the " + off, agency="Unspecified", agency_full="Unspecified", agency_matched=False, agency_unit=None, agency_group=None,
             jurisdiction=None, agency_org_type=None, b159_official=True)
    return True


APPLY_B163 = True          # Dec 1 2026 (Tal ruling 5), v2 Dec 14 2026: a TOPIC list item under a study / report / plan content lead ('the study shall examine:') is one record, the lead's; OFF until Tal's blind check
B163_LEAD = re.compile(r"\b(?:stud(?:y|ies)|reports?|plans?|analys[ie]s|evaluations?|assessments?|review|programs?|regulations?|rules?|notices?|standards?|forms?)\b[^.:;]{0,120}?\b(?:shall|must)\s+(?:\w+,\s+)*(?:also\s+)?(?:,\s*)?(?:at\s+a\s+minimum,?\s+)?(?:examine|study|address|include|contain|consider|review)\b[^.:]{0,160}:\s*(?:\}\})?\s*$", re.I)
B163_OWN_VERB = re.compile(r"\b(?:shall|must|may|will|would|should|can|could|is|are|was|were|has|have|had|does|do|be|been|required|directed|authorized)\b", re.I)
B163_TO_VERB = re.compile(r"\bto\s+(?:post|submit|deliver|file|publish|provide|make|notify|report|transmit|send|sign|issue|prepare|develop|adopt|establish|conduct|review|approve|certify|forward|release|distribute|implement|ensure|maintain|consult|coordinate|hold|appoint|be|have|take|use|create|require)\b", re.I)
B163_DEADLINE = re.compile(r"\b(?:within|no\s+later\s+than|not\s+later\s+than|on\s+or\s+before|prior\s+to|before|annually|biennially|quarterly|monthly|each\s+year|every|\d+\s+(?:days?|months?|years?)|(?:thirty|sixty|ninety|one\s+hundred\s+twenty|one\s+hundred\s+eighty)\s+days|by\s+(?:the\s+)?(?:first|last|\w+\s+\w+\s+)?(?:day\s+of\s+)?(?:january|february|march|april|may|june|july|august|september|october|november|december|\d))\b", re.I)
B163_LEAD_VERB = re.compile(r"(?:enter|provide|prescribe|appoint|employ|hire|accept|apply|acquire|adopt|approve|authorize|borrow|collect|contract|convey|designate|determine|develop|direct|disclose|establish|exercise|facilitate|fix|grant|impose|issue|lease|levy|make|negotiate|notify|obtain|operate|order|participate|pay|post|prepare|promulgate|purchase|recommend|regulate|report|require|retain|review|sell|set|submit|take|transmit|use|verify|file|publish|deliver|sign|ensure|maintain|conduct|assist|certify|evaluate|identify|inspect|investigate|monitor|plan|propose|request|research|revoke|suspend|train|update)\b", re.I)
B163_CTX = {"quotes": []}          # quotes of every record of the law being gated (set by the run loop; empty outside it)


def _b163_norm(x):
    return re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", x or "")).strip().lower()


def b163_lead_stored(lead, quotes):
    """B163 v2: the lead-in's own duty (the study / report) is stored: some record's quote sits inside the lead-in sentence or contains its tail."""
    ln = _b163_norm(lead).rstrip(": ")
    tail = ln[-50:]
    for q in quotes or []:
        qn = _b163_norm(q).rstrip(": ")
        if len(qn) < 15:
            continue
        if qn in ln or (len(tail) >= 25 and tail in qn):
            return True
    return False


def b163_item(q, lead, o=None, quotes=None):
    """B163 v2: a list item under a study / report content lead that is a topic (no finite verb, modal, 'to <verb>' action or deadline), when the lead's own duty is stored."""
    if not APPLY_B163 or not lead or not B163_LEAD.search(re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", lead)).strip()[-500:]):
        return False
    if re.search(r"(?i)\bmay\b", re.sub(r"\{\{|\}\}", "", lead)[-500:]):
        return False          # Dec 14 2026: a permissive lead ('a county may adopt ... which shall include') is a power's contents, not a study or report (2025-S7927-34)
    qq = re.sub(r"\{\{|\}\}", "", q or "")
    body = re.sub(r"^\W*(?:\(?[a-zA-Z0-9]{1,4}[.)]\s+)?", "", qq)          # drop a list label ('22. ', '(a) ')
    if B163_OWN_VERB.search(qq) or VERBISH.search(qq) or B163_TO_VERB.search(qq) or IMPERATIVE_ITEM.match(body) or INFINITIVE_ITEM.match(body) or B163_LEAD_VERB.match(body) or B163_DEADLINE.search(qq):
        return False
    qs = B163_CTX["quotes"] if quotes is None else quotes
    return b163_lead_stored(lead, qs) if qs else True          # no stored quotes known (called outside the gate, as the Dec 3 test does): condition 3 cannot be checked


APPLY_B239 = False         # Dec 14 2026 (B239, Tal ruling 5 widened): a whole SENTENCE whose subject is the content of a study / report / plan / notice / regulation ('Such report shall include whether ...') is part of that parent's record when the parent's own duty is stored for the law; OFF until Tal's blind check
B239_NOUN = r"(?:stud(?:y|ies)|reports?|reviews?|evaluations?|assessments?|analys[ie]s|plans?|programs?|regulations?|rules?|notices?|standards?|forms?)"
B239_SUBJ = re.compile(r"^\W*(?:such|the|each|any|said)\s+(?:[\w-]+\s+){0,3}?(" + B239_NOUN + r")(?:\s+of\s+[\w\s-]{1,40}?)?\s+shall\s+(?:also\s+)?(?:include|contain|address|describe|set\s+forth|identify|list|specify|state|indicate)\b(.*)$", re.I | re.S)
B239_REST_BAD = re.compile(r"\b(?:shall|must|may|will)\b|\b(?:submit\w*|deliver\w*|post(?:ed|ing)?|publish\w*|transmit\w*|forward\w*|mail\w*|fil(?:e|ed|es|ing)|sen[dt]|provide[sd]?\s+to|made\s+available|furnish\w*|distribut\w*)\b", re.I)
B239_PARENT_VERB = re.compile(r"\b(?:prepare|issue|adopt|submit|promulgate|develop|establish|publish|conduct|file|produce|complete|perform|undertake|create|deliver|make|provide|implement|administer)s?\b", re.I)


APPLY_B239V2 = False        # Dec 23 2026 (B239 v2): OFF. The parent is the NEAREST preceding stored record in the same section that is a shall / must duty to prepare, issue, adopt or submit a report-type document, and its noun must be the sentence's noun (a blind judge found 7 of 8 wrongs linked to a different report of the law)
B239_NEAR_VERB = re.compile(r"\b(?:shall|must)\s+(?:[\w,'-]+\s+){0,4}?(?:prepare|issue|adopt|submit|promulgate|develop|publish|produce)\s+(?:[\w,'-]+\s+){0,5}?(" + B239_NOUN + r")\b", re.I)


def b239v2_parent(q, qq, noun, quotes, text):
    """B239 v2: the nearest preceding same-section parent duty's quote when its noun is the sentence's noun, else None."""
    sp = locate_span(q, text) if text else None
    if not sp:
        return None
    sec = section_of_span(sp, text)[1]
    stem = re.sub(r"(?:ies|y|es|s)$", "", noun)
    best = None
    for pq in quotes or []:
        pn = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", pq or "")).strip()
        if not pn or pn == qq or B239_SUBJ.match(pn):
            continue
        psp = locate_span(pq, text)
        if not psp or psp[0] >= sp[0] or section_of_span(psp, text)[1] != sec:
            continue
        pm = B239_NEAR_VERB.search(pn)
        if pm and (best is None or psp[0] > best[0]):
            best = (psp[0], pn, pm.group(1).lower())
    if best and re.sub(r"(?:ies|y|es|s)$", "", best[2]) == stem:
        return best[1]
    return None


def b239_content_of_parent(q, quotes=None):
    """B239: (parent noun, parent quote) when quote q is a sentence that only lists the contents of a study / report / plan / notice / regulation whose own duty is stored for the law, else None."""
    if not APPLY_B239:
        return None
    qq = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", q or "")).strip()
    m = B239_SUBJ.match(qq)
    if not m:
        return None
    rest = m.group(2)
    if B239_REST_BAD.search(rest) or B163_DEADLINE.search(rest):
        return None
    noun = m.group(1).lower()
    stem = re.sub(r"(?:ies|y|es|s)$", "", noun)
    qs = B163_CTX["quotes"] if quotes is None else quotes
    if APPLY_B239V2:
        pn2 = b239v2_parent(q, qq, noun, qs, B110_CTX.get("text"))
        return (noun, pn2) if pn2 else None
    for pq in qs or []:
        pn = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", pq or "")).strip()
        if not pn or pn == qq or B239_SUBJ.match(pn):
            continue
        if re.search(r"\b(?:shall|must)\s+(?:[\w,'-]+\s+){0,4}?" + B239_PARENT_VERB.pattern + r"\s+(?:[\w,'-]+\s+){0,5}?" + re.escape(stem) + r"\w*", pn, re.I):          # v2: the parent says shall/must <verb> ... <noun> (the noun is the verb's object)
            return noun, pn
    return None


APPLY_B160 = False         # Dec 1 2026 (Tal ruling 2): '[the council] {{the commissioner}} shall ...' moves the duty to another body; a name swap between DIFFERENT government actors is no reprint; OFF until Tal's blind sample
B160_PRON = re.compile(r"^(?:he|she|him|her|his|hers|it|its|they|them|their|himself|herself|(?:he|she|him|her|his)\s+or\s+(?:she|he|her|him|his))$", re.I)
B160_STOP = {"the", "such", "said", "a", "an", "of", "and", "or", "for", "in"}


def _b160_words(s):
    return {re.sub(r"^chair\w*$", "chair", w) for w in re.findall(r"[a-z]+", s.lower())} - B160_STOP


def b160_rename(old, new, force=False):
    """B160: the same body under a shorter or longer name (one name's words contain the other's), or the same crosswalk body; no digit or modal."""
    o, n = re.sub(r"^\W+|\W+$", "", old), re.sub(r"^\W+|\W+$", "", new)
    if not (APPLY_B160 or force) or B160_PRON.match(o) or B160_PRON.match(n) or re.search(r"\d|\b(?:shall|must|may|can|will)\b", o + " " + n, re.I):
        return False
    a, b = eo.match_agency(o, LOOKUP, BY_CANON)[0], eo.match_agency(n, LOOKUP, BY_CANON)[0]
    if a and b:
        return a == b
    wo, wn = _b160_words(o), _b160_words(n)
    return bool(wo and wn) and (wo <= wn or wn <= wo)


def b160_transfer(old, new, force=False):
    """B160: True when the bracketed old term and the braced new term are different government actors (the duty moved); a rename of the same body or a pronoun swap is False."""
    o, n = re.sub(r"^\W+|\W+$", "", old), re.sub(r"^\W+|\W+$", "", new)
    if not (APPLY_B160 or force) or B160_PRON.match(o) or B160_PRON.match(n):
        return False
    a, b = eo.match_agency(o, LOOKUP, BY_CANON)[0], eo.match_agency(n, LOOKUP, BY_CANON)[0]
    if a and b:
        return a != b
    wo, wn = _b160_words(o), _b160_words(n)
    if not wo or not wn:
        return False
    if not (wo & wn):
        return True
    return bool(wo - wn) and bool(wn - wo)          # overlap with a distinguishing word on both sides ('department of health' vs 'department of education')


APPLY_B240 = False         # Dec 14 2026 (B240, Tal rulings Dec 1 ruling 2 and Dec 14): OFF until a blind check. (1) '[commissioner] {{board}}' between two different government bodies keeps the record (record_source holder_moved_b240); (2) a reprint whose only new matter is gender-neutral words, a conforming term swap or a citation renumber is dropped as reprinted_term_swap
B240_BODY_BAD = re.compile(r"\d|\b(?:shall|must|may|can|will)\b", re.I)


def b240_body(s):
    """B240: the term names a government body (crosswalk agency or a body noun), not a pronoun, number or modal."""
    t = re.sub(r"^\W+|\W+$", "", s or "")
    if not t or B160_PRON.match(t) or B240_BODY_BAD.search(t):
        return False
    return bool(eo.match_agency(t, LOOKUP, BY_CANON)[0] or (len(t.split()) <= 4 and NAME_SWAP_NEW.match(t)))


def b240_pairs(sent):
    return [(m.group(1), m.group(2)) for m in NAME_SWAP_PAIR.finditer(sent)]


def b240_transfer_in(sent):
    """B240: some bracket/brace pair in the sentence replaces one government body with a different one (the duty moved)."""
    return any(b240_body(o) and b240_body(n) and b160_transfer(o, n, force=True) for o, n in b240_pairs(sent))


def b240_term_only(sent):
    """B240: every braced block is gender-neutral wording, a conforming term swap (b69_pair_conforming, B75 respectful wording) or a citation renumber; no transfer."""
    blocks = [m.group(1) for m in re.finditer(r"\{\{(.*?)\}\}", sent, re.S)]
    if not blocks or b240_transfer_in(sent):
        return False
    if all(GENDER_EDIT.match(b) for b in blocks):
        return True
    rest = re.sub(r"\{\{(.*?)\}\}", lambda m: "" if GENDER_EDIT.match(m.group(1)) else m.group(0), sent, flags=re.S)
    if b75_respectful_swap(sent):
        return True
    n = rest.count("{{")
    pairs = b240_pairs(rest)
    return bool(n) and len(pairs) == n and all(b69_pair_conforming(o, n_) and not VERBISH.search(n_) for o, n_ in pairs) and b69_conforming_swap(rest) and all(b240_number_ok(rest, m) for m in NAME_SWAP_PAIR.finditer(rest))


B240_NUMWORD = re.compile(r"\d|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\b", re.I)


def b240_number_ok(sent, m):
    """B240: a swapped number ([thirty-two] {{thirty-four}} years, [one] {{three}} reviews) is a real change; only a citation number ('subdivision [3] {{4}}') is renumbering."""
    if not B240_NUMWORD.search(m.group(1) + " " + m.group(2)):
        return True
    before = re.findall(r"[A-Za-z]+", sent[max(0, m.start() - 30):m.start()])[-2:] + re.findall(r"[A-Za-z]+", m.group(1) + " " + m.group(2))
    return any(w.lower() in B69_CITE_NOUNS for w in before)


def v_quote_rule(q):
    """V2 / V3 on the quote alone: (rule, reason) or None."""
    if APPLY_V2:
        if (CAP_ITEM.search(q) and not re.search(r"\b(?:shall|must|may)\b", q)) or CAP_SUBJECT.search(q):
            return "cap_not_duty", "a fee or contract cap with no government verb; it limits an amount and binds no actor"
        if FOIL_NONDISCLOSURE.search(q):
            return "exemption_or_applicability", "a FOIL exemption ground (records not subject to disclosure, access may be denied), binds no government actor"
        if DEFINITION.match(q) and not re.search(r"\b(?:shall|must)\b(?!\s+mean)", q):
            return "definition", "a definition sentence ('means', 'shall mean'), not a duty"
    if APPLY_V3:
        if ELECTION_MECH.search(q):
            return "designation_composition", "election mechanics for filling offices, no government actor's duty"
        m = DESIGNATION.search(q)
        if m and not OTHER_MODAL.search(q[:m.start()] + " " + q[m.end():]) and not DUTY_NOUNS.search(q) and not re.search(r"\bselected\s+by\b", q) and not b110_keep(q) and not b159_keep(q):
            return "designation_composition", "a designation or composition ('shall constitute the interim', 'shall consist of'), not a duty to act"
    return None


DEFINITION_PARA = re.compile(r"^\W*(?:\d+\W{0,3})?(?:\[?\d+\]\s*)?(?:\{\{\d+\}\}\W*)?(?:the\s+term\s+)?[\"“'][^\"”']{1,90}[\"”']\s+(?:shall\s+mean|means)\b", re.I)


NOW_THEREFORE = re.compile(r"\bnow,?\s+therefore,?\s*$", re.I)


WHICH_SATISFY = re.compile(r",?\s+which\s+shall\s+satisfy\b[^;]*", re.I)


def inside_definition(q, span, text):
    """Y1 (Oct 27 2026): the quote is a clause inside a definition paragraph ('6. "bus rapid transit program" shall mean up to ten routes designated by
    the department ...'): the designating verb is part of what the defined term covers, not a power or duty. A quote that states its own modal stays."""
    if re.search(r"\b(?:shall|must|may)\b|\brules?\b|\bregulations?\b", q):          # a definition delegated to rules is a rulemaking power (2009-A6772-01)
        return False
    a = text.rfind("\n", 0, span[0]) + 1
    head = text[a:span[0]]
    m = DEFINITION_PARA.match(head + q)
    return bool(m) and not re.search(r"[.;:]\s", re.sub(r"\[[^\[\]]*\]?", " ", head[m.end():]))          # only within the definition's first sentence


APPLY_B63A = False        # Nov 12 2026 (B63a, recall audit class 6): sub_item_of_parent keeps (1) a membership-list item that names its own appointer ('one member to be appointed by the temporary president of the senate') under any membership lead, and (2) an action item ('Allow ... any interested person to file a petition') under a body's own 'the commission shall, at a minimum:' lead
B63A_ACTOR_MIN = re.compile(r"\b(?:commission|board|department|agency|authority|commissioner|council|office|director|division|committee|court|corporation)\s+shall,?\s+at\s+a\s+minimum,?\s*:\s*(?:\}\})?\s*$", re.I)
B63A_ACTION_ITEM = re.compile(r"^\W*(?:\{\{)?\s*(?:Allow|Provide|Establish|Adopt|Publish|Make|Notify|Develop|Maintain|Hold|Issue|Review|Respond|Submit|Report|Post|Ensure|Require|Take|Enforce|Collect|Prepare|Conduct|Coordinate|Create|Give|Send|Keep|Appoint|Promulgate|Permit|Grant|Hear|Investigate|Pay|File|Remit)\b")
B63A_APPOINT_ITEM = re.compile(r"\b(?:to\s+be\s+|as\s+)?appointed\s+by\s+(?:the\s+)?(?:[\w'-]+\s+){0,8}?(?:president|speaker|leader|governor|executive|supervisor|mayor|comptroller|commissioner|chair\w*|attorney\s+general|director|board|council|legislature|advocate)\b", re.I)


def b63a_keep(q, tail=None, lead=None):
    """B63a: True when the list item is a record of its own and sub_item_of_parent must not fire."""
    if not APPLY_B63A:
        return False
    if lead is not None and B63A_APPOINT_ITEM.search(q) and not re.search(r";\s*\(?\w{1,3}[.)]\s", q):
        return True          # one item, one appointer (a composite quote holding several ';' items stays a sub-item)
    return bool(tail is not None and B63A_ACTOR_MIN.search(tail) and B63A_ACTION_ITEM.match(q))


def v_item_rule(o, span, text, hdr, sec):
    """V1 / V2 for a list item whose duty sits in a lead-in: (rule, reason) or None."""
    q = o.get("quote") or ""
    if APPLY_V2 and sec and FOIL_SECTION.search((hdr or "") + " " + sec[:300]) and not VERBISH.search(q):
        return "exemption_or_applicability", "a paragraph added to the FOIL exemption list (Public Officers Law section 87), binds no government actor"
    lead = item_lead_full(span, text)
    if not lead:
        return None
    tail = lead[-220:]
    b30 = APPLY_B30 and bool(CONTENT_LEAD_B30.search(tail))          # B30 (Oct 30 2026): 'the agreement shall, at a minimum:' lists the agreement's terms, imperative wording or not
    if not lead or ((IMPERATIVE_ITEM.match(q) or INFINITIVE_ITEM.match(q)) and not b30):
        return None
    if APPLY_V2 and LIMITED_LEAD.search(tail):
        return "cap_not_duty", "a condition inside a cap ('shall be limited to:'); it limits an amount and binds no actor"
    if b63a_keep(q, tail=tail):
        return None
    if b110_keep(q) or b159_keep(q, lead=lead):          # B110: an item that names its own appointing actor is that actor's record; B159: an ex officio official
        return None
    if (b30 or (APPLY_V1 and CONTENT_LEAD.search(tail)) or (APPLY_P1 and CONTENT_LEAD_P1.search(tail)) or (APPLY_V1B and CRITERIA_LEAD.search(tail) and not CRITERIA_ITEM_MODAL.search(q))) and not CONTENT_LEAD_NOT.search(tail[-120:]):
        return "sub_item_of_parent", "a list item under a lead-in that describes the content of one deliverable; part of the parent record, not a record"
    return None


CONSULT_CTX = re.compile(r"\b(?:in\s+consultation\s+with|with\s+the\s+approval\s+of|after\s+consult(?:ing|ation)(?:\s+with)?)\s+(?:the\s+)?$", re.I)
CONSULT_BAD = re.compile(r"\d|\b(?:shall|must|may|can|will|required|authorized|empowered|directed|within|after|before|until|january|february|march|april|june|july|august|september|october|november|december|years?|days?|months?)\b", re.I)
CONSULT_NEW = re.compile(r"^(?:[\w'&-]+\s+){0,7}[\w'&-]+$")


def reprinted_name_swap(sent):
    """G2: True when every braced block in the sentence replaces a bracketed deletion right before it and the replacement is a bare word or
    office or body name or pronoun (no modal, digit, date, number word or place); verb swaps and cross-reference renumbering stay records."""
    n = sent.count("{{")
    pairs = list(NAME_SWAP_PAIR.finditer(sent))
    if not n or len(pairs) != n:
        return False
    for m in pairs:
        old, new = m.group(1), m.group(2)
        nw = re.sub(r"^\W+|\W+$", "", new)
        if APPLY_P3 and CONSULT_CTX.search(sent[:m.start()][-60:]):          # P3: a swapped consultee or approver in an otherwise unchanged duty
            if len(old.split()) > 8 or CONSULT_BAD.search(new) or CONSULT_BAD.search(old) or not CONSULT_NEW.match(nw):
                return False
            continue
        if (APPLY_B160 or APPLY_B240) and b160_transfer(old, new, force=APPLY_B240 and b240_body(old) and b240_body(new)):          # B160 / B240: the duty moved to another body
            return False
        if (APPLY_B160 or APPLY_B240) and b160_rename(old, new, force=APPLY_B240):          # B160: '[department of health] {{department}}' renames the same body; the old-word filter below would reject 'health'
            continue
        if len(old.split()) > 4 or NAME_SWAP_BAD.search(new) or NAME_SWAP_BAD.search(old) or not NAME_SWAP_NEW.match(nw):
            return False
    return True


# P5 (Oct 29 2026)
APPLY_N0103_1 = True          # N0103_1: a catch-all 'do any and all things necessary or convenient to carry out ...' clause is not a record (2019-S2385-12, 2021-A7805-32)
APPLY_N0103_2 = True          # N0103_2: N1231_8 skips a record whose actor_raw is 'the county treasurer' (agency stays Counties; 2023-S6410-32)
APPLY_N0103_3 = False         # OFF Dec 21 2026 (blind judge 16 of 29: two printed versions of one subsection read as separate; quality/rework/n0103_verdicts_20261221.json). N0103_3: a duplicate_provision drop whose span sits in a different act section from every stored record it duplicates is restored (2017-A10220-01/-02)
APPLY_N0103_4 = True          # N0103_4: 'nothing herein shall preclude <named officer> from directing ...' is that officer's power, not a savings clause (2023-S6410-15)
APPLY_N0103_5 = True          # N0103_5: '<actors> shall remain liable ... for claims made prior to ...' keeps existing liability and is not a record (2023-S6410-29)
APPLY_N0103_6 = True          # N0103_6: 'which may be amended annually thereafter' inside a one-time duty does not make it annual (2023-S6410-30)
N0103_4_OFFICER = re.compile(r"^\W*(?:\{\{)?\s*nothing\b(?:\s+(?:contained\s+)?(?:in|herein)\b[^.;]{0,60}?)?\s+shall\s+preclude\s+(?:the\s+)?(?:chair(?:man|person)?|commissioner|comptroller|governor|director|secretary|superintendent|attorney\s+general|president|executive\s+director|administrator)\b[^.;]{0,40}?\s+from\s+(?:directing|ordering|requiring)\b", re.I)
N0103_TREASURER = re.compile(r"(?i)\bcounty\s+treasurer\b")
SAVINGS_CLAUSE = re.compile(r"^\W*(?:\{\{)?\s*nothing\s+(?:contained\s+)?(?:in|herein)\b[^.;]{0,60}?\bshall\s+(?:be\s+)?(?:deemed|construed|interpreted|held|read)\s+to\b", re.I)
APPLY_AE3 = True          # Nov 9 2026 (coordinator AE3): 'Nothing [in this section] shall preclude / prevent / prohibit X from ...' is a savings clause; 'No agency shall ...' is not matched
AE3_NOTHING_PRECLUDE = re.compile(r"^\W*(?:\{\{)?\s*nothing\b(?:\s+(?:contained\s+)?(?:in|herein)\b[^.;]{0,60}?)?\s+shall\s+(?:preclude|prevent|prohibit)\b", re.I)
# P2 (Oct 29 2026): a private body or person acts, no government actor named before the modal
PRIVATE_ACTOR = re.compile(r"\b(?:district\s+management\s+association|not-for-profit\s+corporations?|cemetery\s+corporations?|religious\s+corporations?|applicants?|owners?|operators?|licensees?|employers?|insurers?|hospitals?|providers?)\b", re.I)
PRIVATE_EMPLOYER_OK = re.compile(r"retirement and social security law|retirement program|participating employer|civil service law|public employer|state employ|public employee|taylor law|state as employer|the state, as an employer", re.I)


def private_actor_record(o, q, text):
    raw = re.sub(r"\s+", " ", o.get("actor_raw") or "")
    pm = PRIVATE_ACTOR.search(raw)
    if not pm or o.get("record_source") == "sunset_extension_from_title":
        return False
    if re.fullmatch(r"employers?", pm.group(0), re.I) and PRIVATE_EMPLOYER_OK.search(text):
        return False
    if re.search(r"\bof\s+(?:the\s+)?(?:state|department|office|division|commission|board|city|county|town|village)\b", raw[pm.end():], re.I) and not re.search(r"\bhospital|provider|owner|operator", pm.group(0), re.I):
        return False
    if GOV_ACTOR.search(PRIVATE_ACTOR.sub(" ", raw)):          # 'hospitals operated by the office of mental health': a government body is named in the actor
        return False
    mod = _norm_actor(o.get("actor_resolved_model"))
    if mod and not PRIVATE_ACTOR.search(mod):
        return False
    m = MODAL_SENT.search(q)
    pre = q[:m.start()] if m else q
    pre = PRIVATE_ACTOR.sub(" ", pre)
    return not GOV_ACTOR.search(pre)


# ── Oct 30 2026 backlog D1-D7 (builder D); a rule dropping over 40 records database-wide is set False ─────────────────────────
APPLY_D2 = APPLY_D4 = APPLY_D5 = APPLY_D6 = APPLY_D7 = True          # dry run over the 5,943 stored laws: D2 32, D4 7, D5 1, D6 10, D7 6 drops
APPLY_D1 = True          # Oct 30 2026: narrowed after a blind sample right on 8 of 12 ('plan' left the head list; award/let/make rules kept)
APPLY_D3 = True   # Oct 30 2026: reworked (full-sentence brace test, real year only), 9 drops in the dry run; scored on gold the same night
INSTRUMENT_HEAD = {"contract", "lease", "agreement", "abatement", "permit", "license", "memorandum"}
INSTRUMENT_SUBJECT = re.compile(r"^\W*(?:notwithstanding\b[^,]{0,80},\s*)?any\s+(?:contract|lease|agreement)(?:\s+or\s+(?:contract|lease|agreement))?\b(?:(?!\bshall\b)[^.;]){0,250}?\bshall\b(?!\s+be\s+(?:awarded|let|made)\b)", re.I)          # H1: awarding rules bind the awarding entity


def instrument_actor(o, q):
    """D1: the record's actor is a document (the lease, such tax abatement, the trustees' lease or contract), or the quote's subject is 'Any contract or lease ... shall'."""
    raw = re.sub(r"\([^()]*\)", " ", o.get("actor_raw") or "")
    words = re.findall(r"[A-Za-z']+", raw)
    return bool(INSTRUMENT_SUBJECT.search(q)) or bool(words and words[-1].lower() in INSTRUMENT_HEAD)


# D2: a limitation period ('no assessment of additional tax shall be made after the expiration of ...') inside the section that grants a local tax power
TAX_LIMITATION = re.compile(r"^\W*(?:except\b[^,;]{0,120},\s*)?no\s+[\w\s-]{1,50}?\bshall\s+be\s+(?:made|brought|commenced|instituted)\b[^.;]{0,100}?\bafter\b", re.I)

# D3: a section whose only new matter is a year or date; its other records are reprints
_DATE_TOK = _NUMW | _DATEW | {"on", "or", "before", "after", "of", "the"}


def date_only_block(b, before=""):
    """H2: a braced block is only new date matter when it holds a year (four digits) or the tail of a spelled year ('two thousand [thirteen] {{fourteen}}'); every token is date vocabulary."""
    toks = re.findall(r"[A-Za-z0-9]+", b)
    if not toks:
        return False
    year = any(re.fullmatch(r"(?:1[89]|20)\d\d", t) for t in toks) or bool(re.search(r"two\s+thousand\s*(?:\[[^\[\]]*\]\s*)?$", before, re.I) and any(t.lower() in _NUMW for t in toks))
    vocab = _DATEW | {"on", "or", "before", "after", "of", "the"}
    return year and all(t.lower() in vocab or t.lower() in _NUMW or re.fullmatch(r"\d+(?:st|nd|rd|th)?", t.lower()) for t in toks)


SENT_BOUNDARY = BOUNDARY.replace("[.;]", "[.]")


def full_sentence(span, text):
    """H2: the whole sentence around the span; semicolons do not end it (context_sentence splits clauses there)."""
    left = max((m.end() for m in re.finditer(SENT_BOUNDARY, text[:span[0] + 1]) if m.end() <= span[0]), default=0)
    m = re.search(SENT_BOUNDARY, text[span[1]:])
    return text[left:span[1] + m.start() + 1 if m else len(text)]


def reprint_date_only(span, text, sec):
    """D3/H2: every braced block of the section is a year (or date); neither the quote's whole sentence nor, for a list item, the sentence holding its lead holds braces."""
    blocks = [(m.group(1), sec[:m.start()]) for m in re.finditer(r"\{\{(.*?)\}\}", sec, re.S)]
    if not blocks or not all(date_only_block(b, bef) for b, bef in blocks):
        return False
    if "{{" in full_sentence(span, text):
        return False
    lead = item_lead_full(span, text, keep_markup=True) or list_lead_in(span, text)      # N1 (Oct 31 2026): the lead must keep its {{ }} so new matter in it is seen
    if lead and "{{" in lead:
        return False
    return True


# D4: nested content leads; an item whose only modal sits in a subordinate clause, or an imperative the Oct 29 list lacked, under 'Such procedures shall include:'
IMPERATIVE_D4 = re.compile(r"^\W*(?:\{\{)?\s*(?:\(?\w{1,4}[.)]\s*)?(?:Indicate|Describe|Specify|State|List|Include)\b", re.I)
SUBORDINATE_MARK = re.compile(r"\b(?:what|whether|which|that|when|where|how|if|who)\b", re.I)


def d4_item(q, tail):
    """The lead is a content lead (B30 forms) and the item states no modal of its own."""
    if not CONTENT_LEAD_B30.search(tail) or CONTENT_LEAD_NOT.search(tail[-120:]):
        return False
    if IMPERATIVE_D4.match(q) or IMPERATIVE_ITEM.match(q) or INFINITIVE_ITEM.match(q):
        return True
    m = re.search(r"\b(?:shall|must|may)\b", q)
    return not m or bool(SUBORDINATE_MARK.search(q[:m.start()]))


# D5: '[attorney-general] {{Attorney general or a district Attorney}} shall': the first actor's duty is reprinted, the added actor keeps its own record
APPLY_V3_INSERT = True
INSERTED_ACTOR = re.compile(r"\{\{\s*(?:or|and)\s+(?:a|an|the)\s+[^{}]{3,50}\}\}", re.I)


def reprinted_swap_adds_actor(o, sent):
    pairs = list(NAME_SWAP_PAIR.finditer(sent))
    mm = re.search(r"\b(?:shall|must|may)\b", sent)
    norm = lambda x: re.sub(r"^(?:the|a|an|such|each|any)\s+", "", re.sub(r"[-\s]+", " ", x.lower().strip(" ,.")))
    actor = norm(o.get("actor_raw") or "")
    if APPLY_V3_INSERT and pairs and mm and INSERTED_ACTOR.search(sent):          # V3 (Nov 7 2026): '[attorney-general] {{Attorney general,}} ... {{or a district attorney,}}': the existing actor is only re-capitalised, a second actor is inserted
        for m in pairs:
            if norm(m.group(1)) == norm(m.group(2)) == actor:
                return True
    if not pairs or not mm or sent.count("{{") != len(pairs):
        return False
    for m in pairs:
        if m.end() > mm.start():
            continue
        old, new = norm(m.group(1)), norm(m.group(2))
        if old and new.startswith(old) and re.match(r"^\s+(?:or|and)\s+(?:a|an|the)?\s*[\w ]{3,40}$", new[len(old):]) and actor == old:
            return True
    return False


# D6: private actor, widened
INDEF_PRIVATE = re.compile(r"^\W*an?\s+(?:[\w-]+\s+){0,2}?(?:applicants?|owners?|operators?|licensees?|employers?|insurers?|providers?)\b", re.I)


def d6_private(o, q):
    raw = re.sub(r"\s+", " ", o.get("actor_raw") or "").strip()
    m = MODAL_SENT.search(q)
    if not m or not raw:
        return False
    pre = q[:m.start()]
    if INDEF_PRIVATE.match(raw) and PRIVATE_ACTOR.search(raw) and not GOV_ACTOR.search(PRIVATE_ACTOR.sub(" ", raw)) and not GOV_ACTOR.search(PRIVATE_ACTOR.sub(" ", pre)):
        return True          # D6a: 'an applicant must file'
    core = re.sub(r"^(?:the|a|an|such|each|any)\s+", "", re.sub(r"\([^()]*\)", "", raw).strip(), flags=re.I)
    if len(core) < 4 or not PRIVATE_ACTOR.search(pre) or GOV_ACTOR.search(PRIVATE_ACTOR.sub(" ", pre)):
        return False
    if core.lower() in pre.lower():
        return False
    return bool(re.search(r"\b(?:approval|consent|permission|authorization|order|leave|direction)\s+(?:of|by)\s+(?:the\s+|a\s+|an\s+)?" + re.escape(core.lower()), q[m.start():].lower()))          # D6b


# D7: officer qualifications are not duties
QUALIFICATION = re.compile(r"\bshall\s+be\s+(?:a\s+)?(?:resident|citizen)s?\s+of\b|\bshall\s+be\s+at\s+least\s+[\w-]+(?:\s+[\w-]+)?\s+years\s+of\s+age\b|\bshall\s+possess\s+the\s+following\s+qualifications\b", re.I)


# Nov 1 2026 night gate fixes Q1-Q5 (Oct 31 bulk verification); a rule dropping over 40 records database-wide is set False
APPLY_Q1 = APPLY_Q2 = APPLY_Q3 = APPLY_Q4 = APPLY_Q5 = True
APPLY_Q5_SUCH = False          # 'Such' swap reprints (2 ids): set aside when the amended-act-clause rule Q5 took its place in the five
Q1_LEAD = re.compile(r"(?:\b(?:shall|must|will)\s+(?:consist|be\s+composed|be\s+comprised)\s+of\b[^\n]{0,400}:|\bmembers?\b[^:.]{0,60}\bappointed\s+as\s+follows:|\bfollowing\s+(?:cases|actions|proceedings|matters)\s+are\s+(?:not\s+)?(?:included|excluded|covered):|\breport\b[^:]{0,200}\bshall\s+(?:\w+,\s+)*(?:consider|evaluate|address|examine|analyze)\b[^:]{0,100}\b(?:concerning|regarding):)\s*$", re.I)
Q2_AMOUNT = re.compile(r"\bshall\s+be\s+eligible\s+for\s+aid\b|\bfunding\s+levels\b[^.]{0,120}\bshall\s+be\s+continued\b|\bshall\s+be\s+deter-?\s*mined\s+by\s+(?:first\s+)?calculating\b|\bpercent\s+collected\s+or\s+received\s+under\s+those\s+sections\s+must\s+be\s+deposited\b", re.I)
Q3_CONDITION = re.compile(r"^\W*(?:a\s+contracting\s+agency\s+that\s+elects\s+to\s+proceed\b[^.;]{0,120}\bshall\s+be\s+precluded\s+from\b|[\w\s-]{0,60}\bshall\s+be\s+issued\b[^.;]{0,100}\bfor\s+a\s+fee\s+in\s+the\s+amount\s+of\b[^.;]{0,60}\band\s+shall\s+be\s+valid\s+for\b|no\s+monies\s+shall\s+be\s+disbursed\b[^.;]{0,80}\bexcept\s+after\s+audit\b|any\s+member\s+chosen\s+to\s+fill\s+a\s+vacancy\b[^.;]{0,100}\bshall\s+be\s+appointed\s+for\s+the\s+unexpired\s+term\b|vacancies\b[^.;]{0,80}\bshall\s+be\s+filled\s+in\s+the\s+same\s+manner\s+as\s+original\s+appointments\b)", re.I)
Q4_NO_POWER = re.compile(r"\bshall,[^,]{0,120},\s+by\s+virtue\s+thereof\s+(?:also\s+)?hold\b|\bALL\s+that\s+certain\s+(?:piece|plot|parcel|tract)\b[^.]{0,120}\bbounded\s+and\s+described\b|^\W*deeds?\s+of\s+conveyance\s+shall\s+be\s+executed\s+and\s+filed\b")
Q5_BLOCK = re.compile(r"^(?:such|if\s+[^{}]{5,200},|of\s+that\s+year\.?)$", re.I)


APPLY_AG6 = True          # Nov 11 2026 (coordinator AG6): items under 'shall be appointed as follows:' that say 'appointed by <official>' are not sub-items of the parent
AG6_APPOINT_LEAD = re.compile(r"^\W*(?:\d+\.\s*)?the\s+members\s+shall\s+be\s+appointed\s+as\s+follows\s*:\s*$", re.I)
AG6_APPOINTED_BY = re.compile(r"\bappointed\s+by\s+the\s+(?:[\w'-]+\s+){0,8}?(?:president|speaker|leader|governor|executive|supervisor|mayor|comptroller|commissioner|chair\w*|attorney\s+general|director)\b", re.I)


APPLY_AI1 = True          # Nov 12 2026: appointment-list items under any 'appointed as follows:' lead that name a government appointer ('to be appointed by the county executive') keep their record
AI1_APPOINT_LEAD = re.compile(r"^(?!.*\bother\s+members\b).*\bappointed\s+as\s+follows\s*:\s*$", re.I)
AI1_APPOINTED_BY = re.compile(r"\b(?:to\s+be\s+)?appointed\s+by\s+(?:the\s+)?(?:[\w'-]+\s+){0,8}?(?:president|speaker|leader|governor|executive|supervisor|mayor|comptroller|commissioner|chair\w*|attorney\s+general|director|board|council|legislature)\b", re.I)
APPLY_AI2 = True          # Nov 12 2026: 'any agency considering denying access ... shall proceed in accordance with subdivision six' is a procedural proviso on the denial exception, not a duty
AI2_PROCEED_PROVISO = re.compile(r"\bprovided\s+however,?\s+that\s+any\s+(?:agency|department|body)\s+considering\b[^.;]{0,120}\bshall\s+proceed\s+in\s+accordance\s+with\s+(?:sub)?(?:division|paragraph|section)\b", re.I)
APPLY_AI3 = True          # Nov 12 2026: 'update the report at least every three months thereafter' repeats the posting record that sits in the same sentence
AI3_UPDATE_THEREAFTER = re.compile(r"^\W*update\s+(?:the|such)\s+\w+(?:\s+\w+)?\s+(?:at\s+least\s+)?(?:every|each|once\s+every|annually|quarterly|monthly)\b[^.]{0,200}\bthereafter\b", re.I)
APPLY_AI4 = True          # Nov 12 2026: a relative clause 'which plan shall be approved by the commissioner' is the approval condition of the aid formula, not a duty
AI4_PLAN_APPROVED = re.compile(r"^\W*(?:in\s+)?(?:a|an)\s+[\w\s-]{0,60}\bwhich\s+submits\s+a\s+plan\b[^.;]{0,200}\bwhich\s+plan\s+shall\s+be\s+approved\s+by\s+the\s+\w+\b", re.I)

# Nov 13 2026 night (AJ): re-ask noise gates confirmed by two auditors and a blind judge of 89 re-ask changes (quality/nightly/20261113_A.json and _B.json, "_classes").
APPLY_AJ1 = False         # content items stored as records: 'the website shall include, but not be limited to:' lead and its items a-h, 'the tracking system shall:' items, 'which act shall include the following:' items, 'the following terms shall have the following meanings:' items, 'a notice of liability shall contain ...'
APPLY_B73 = True          # B73: no provision kind from the model -> fall back to kind_model (duty/power); later gates still judge
APPLY_AJ2 = True          # an agency that is only the passive subject phrase ('Monies in the Fund', 'Statewide Electronic Tracking System', 'Website Established By ...'): resolves to the body the sentence names elsewhere, else the record drops as no_actor
APPLY_AJ3 = False         # deadline_kind fixed_date with a null deadline_date: the date comes from deadline_text through dated_deadline, else the kind is none
AJ1_THING = r"(?:web\s*sites?|portals?|databases?|(?:tracking|information|data|reporting)\s+systems?|notices?(?:\s+of\s+\w+)?|acts?|local\s+laws?|resolutions?|ordinances?|certificates?|petitions?)"
AJ1_LEAD = re.compile(r"\b" + AJ1_THING + r"\b[^.:;]{0,160}?\b(?:shall|must)\s+(?:also\s+)?(?:include|contain|set\s+forth)\b[^.:;]{0,80}:\s*(?:\}\})?\s*$"
                      r"|\b(?:web\s*sites?|(?:tracking|information|data|reporting)\s+systems?)\s+shall\s*:\s*(?:\}\})?\s*$"
                      r"|\bfollowing\s+terms\s+shall\s+have\s+the\s+following\s+meanings?\s*:\s*(?:\}\})?\s*$", re.I)
AJ1_NOTICE = re.compile(r"^\W*(?:a|the|such)\s+notices?\s+of\s+(?:liability|violation)\s+shall\s+(?:also\s+)?contain\b", re.I)
AJ1_OWN_MODAL = re.compile(r"\b(?:shall|must)\b", re.I)
AJ1_BODYNOUN = r"(?:county|counties|cit(?:y|ies)|towns?|villages?|municipalit\w+|school\s+districts?|districts?|departments?|boards?|commissioners?|superintendents?|bureaus?|authorit(?:y|ies)|agenc(?:y|ies)|offices?|divisions?|comptroller|governor|attorney\s+general|courts?|councils?|legislature|corporations?|state\s+police|secretary|director)"
AJ1_BODY_SUBJECT = re.compile(r"^\W*(?:\{\{)?\s*(?:the|such|a|an|any|each)?\s*(?:(?!of\b)[\w'-]+\s+){0,2}?" + AJ1_BODYNOUN + r"\b", re.I)
AJ1_BODY_MAY = re.compile(r"\b" + AJ1_BODYNOUN + r"\b[^.;:]{0,80}?\b(?:may|(?:is|are)\s+(?:hereby\s+)?(?:authorized|empowered|permitted))\b", re.I)


def aj1_item(q, span, text):
    """AJ1: (rule, reason) for a list item under a lead-in that describes what a website, notice, act, tracking system or definition list holds."""
    if not APPLY_AJ1 or AJ1_OWN_MODAL.search(q):
        return None
    if item_own_may(q) or AJ1_BODY_MAY.search(q) or AJ1_BODY_SUBJECT.match(q or ""):          # B65: a modal of a named body's own ('the county ... may', 'is authorized') or a body subject keeps the record
        return None
    lead = item_lead_full(span, text)
    if not lead:
        return None
    tail = lead[-220:]
    if AJ1_LEAD.search(tail) and not CONTENT_LEAD_NOT.search(tail[-120:]):
        bump("aj1_content_item")
        return "sub_item_of_parent", "a list item under a lead-in that describes the content of a website, notice, act, system or definition list; part of the parent record, not a record"
    return None


AJ2_SUBJECT = re.compile(r"^(?:the\s+)?(?:(?:monies|moneys|money)\b|web\s*site\b|(?:statewide\s+)?(?:electronic\s+)?(?:tracking|information|data|reporting)\s+system\b)", re.I)
AJ3_DUE = re.compile(r"\b(?:on\s+or\s+before|(?:no|not)\s+later\s+than|before|by|due)\b", re.I)
AJ3_START = re.compile(r"^\W*(?:commenc\w+|beginning|starting|effective|on\s+or\s+after|(?:the\s+\w+\s+)?shall\s+commence)\b", re.I)
AJ3_DAY_OF = re.compile(r"\b(?:on\s+or\s+before|(?:no|not)\s+later\s+than|by|before)\s+the\s+((?:(?:twenty|thirty)[\s-]*)?(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|thirteenth|fourteenth|fifteenth|sixteenth|seventeenth|eighteenth|nineteenth|twentieth|thirtieth|\d{1,2}(?:st|nd|rd|th))(?:[\s-]+\w+)?)\s+day\s+of\s+(january|february|march|april|may|june|july|august|september|october|november|december)\b", re.I)


def aj3_day_of_month(txt, enact):
    """B67: (ISO date, 'recurring') for 'on or before the fifteenth day of June' with no year: the first such day on or after the enactment date."""
    m = AJ3_DAY_OF.search(re.sub(r"\s+", " ", txt or ""))
    if not m or not enact:
        return None
    try:
        day = _dl_day(m.group(1).lower())
        mon = efd.MONTHS[m.group(2).lower()]
        b = date.fromisoformat(str(enact)[:10])
        for yr in (b.year, b.year + 1):
            d = date(yr, mon, day)
            if d >= b:
                return d.isoformat(), "recurring"
    except (TypeError, ValueError, KeyError):
        return None
    return None


AJ2_REQUEST_OF = re.compile(r"\b(?:upon|at|on)\s+the\s+(?:written\s+)?(?:request|direction|certification|order|approval|recommendation)\s+of\s+(?:the\s+)?((?:[A-Za-z'-]+\s+){0,3}?(?:budget|comptroller|governor|commissioner|secretary|department|office|board|division|authority|agency)(?:\s+of\s+(?:the\s+)?(?:[A-Za-z'-]+)(?:\s+[A-Za-z'-]+){0,2}?)?)(?=\s*[,;.)]|\s+(?:to|for|and|or|on|in|pursuant)\b|$)", re.I)
AJ2_BODY = re.compile(r"\b(?:the\s+)?((?:[A-Za-z'-]+\s+){0,3}(?:department|office|board|commission|authority|division|agency|corporation|comptroller|commissioner|governor|attorney general|council)(?:\s+of\s+(?:the\s+)?(?:[A-Za-z'-]+\s+){0,3}[A-Za-z'-]+)?)", re.I)


def aj2_passive(o):
    """AJ2: the agency is the actor phrase itself and the phrase is a fund, money, website or tracking-system subject."""
    if not APPLY_AJ2 or o.get("agency_group"):
        return False
    ar = re.sub(r"\s+", " ", (o.get("actor_raw") or "").strip())
    ag = re.sub(r"\s+", " ", (o.get("agency") or "").strip())
    norm = lambda x: re.sub(r"^(?:the|a|an)\s+", "", x, flags=re.I).lower()
    if bool(ar) and norm(ar) == norm(ag) and bool(AJ2_SUBJECT.match(norm(ar))):
        return True
    return bool(re.match(r"(?i)^\W*(?:the\s+)?(?:monies|moneys|money)\b", ar)) and bool(re.search(r"(?i)\bshall\s+be\s+(?:expended|used)\b", o.get("quote") or ""))          # Nov 19 2026: a re-ask's model actor resolves the agency, so a fund-use restriction no longer matches its subject; B66 still judges it


def aj2_named_body(o, text):
    """AJ2: the government body the quote (or the list item's lead-in) names besides the passive subject: (canon, full) or None."""
    q = o.get("quote") or ""
    ctx = q
    sp = locate_span(q, text)
    if re.match(r"(?i)^\W*(?:the\s+)?(?:monies|moneys|money)\b", (o.get("actor_raw") or "").strip()):          # B66: a fund-use restriction ('monies shall be expended to fund ...') names no actor; only a transfer made on a named official's request does ('may be transferred ... upon the request of the director of the budget')
        sent = context_sentence(sp, text)[0] if sp else q
        m = AJ2_REQUEST_OF.search(re.sub(r"\{\{|\}\}", "", sent + " " + q))
        if not m:
            return None
        canon, full = eo.match_agency(re.sub(r"\s+", " ", m.group(1)).strip(), LOOKUP, BY_CANON)
        if canon and canon in BY_CANON and BY_CANON[canon].get("jurisdiction") == "state":
            return canon, full
        return None
    if sp:
        lead = item_lead_full(sp, text)
        if lead:
            ctx = lead[-400:] + " " + q
    ctx = re.sub(r"\{\{|\}\}", "", ctx)
    subj = (o.get("actor_raw") or "").strip()
    if subj:
        ctx = ctx.replace(subj, " ")
    for m in AJ2_BODY.finditer(ctx):
        cand = re.sub(r"\s+", " ", m.group(1)).strip()
        if re.match(r"(?i)^(?:such|said|any|each|every|a|an)\b", cand):
            continue
        words = cand.split()
        for i in range(len(words)):          # drop leading words ('disbursed by the department of health'), then trailing ones
            for j in range(len(words), i, -1):
                sub = " ".join(words[i:j])
                if not AJ2_BODY.fullmatch(sub) and not AJ2_BODY.fullmatch("the " + sub):
                    continue
                canon, full = eo.match_agency(sub, LOOKUP, BY_CANON)
                if canon and canon in BY_CANON and BY_CANON[canon].get("jurisdiction") == "state":
                    return canon, full
    return None



APPLY_AG11 = True         # Nov 12 2026 (coordinator AG11): 'The court shall have [up to 3 words] jurisdiction of ...' and list items under that lead grant a power (T5 precedent)
AG11_VERB = r"(?:(?:also|continue\s+to)\s+)?(?:have|retain)\b"          # night 20261230: 'shall also have', 'shall continue to have' and 'shall retain' jurisdiction grant it too
AG11_JURIS = re.compile(r"\bshall\s+" + AG11_VERB + r"\s+(?:[\w'-]+\s+){0,3}?jurisdiction\b", re.I)
AG11_JURIS_LEAD = re.compile(r"\bshall\s+have\s+(?:[\w'-]+\s+){0,3}?jurisdiction\b[^:]{0,400}:\s*$", re.I)
APPLY_AG12 = True         # Nov 12 2026 (coordinator AG12): a choice-of-law clause ('proceedings shall be governed by subdivision ...') binds no actor unless the sentence says who applies it
AG12_GOVERNED = re.compile(r"\bshall\s+be\s+governed\s+by\s+(?:the\s+provisions\s+of\s+)?(?:sub)?(?:division|section|paragraph|article|title)\b", re.I)
AG12_APPLIES = re.compile(r"\b(?:court|judge|justice|commissioner|department|board|agency|[\w-]+)\s+(?:shall|must)\s+(?:apply|follow|enforce)\b", re.I)
APPLY_AG13 = True         # Nov 12 2026 (coordinator AG13): Civil Service Law layoff order ('suspension or demotion ... shall be made in the inverse order of original appointment') binds the appointing authority, not a beneficiary
AG13_LAYOFF = re.compile(r"\binverse\s+order\s+of\s+(?:original\s+)?appointment\b", re.I)
APPLY_AG14 = False        # OFF: 55 stored power records flip to a mandatory lead (cap 40), mixed power lists included; Nov 12 2026 (coordinator AG14): a numbered item ending in ';' is a sibling, not the list lead, so 'The commissioner shall:' stays the lead of '2. Provide grants ...'
APPLY_B52 = True          # Nov 12 2026 (Tal's ruling, criterion 4): a cap on what an official or body may do ('Nominations are limited to ten per elected official per term', 'the state shall only recover its actual cost') is a power with extends_existing true; bond and issuance caps (CAP_RE) stay duties
B52_CAP = re.compile(r"\b(?:are|is)\s+limited\s+to\s+(?:\w+\s+){0,3}?per\b|\b(?:shall|may)\s+only\s+recover\s+(?:its|their|the)\s+actual\s+costs?\b", re.I)
def b52_cap(quote):
    """B52: the quote is a cap on what an official or body may do (a per-holder quota, a cost-recovery ceiling), not a bond or issuance cutoff."""
    return bool(APPLY_B52 and B52_CAP.search(quote or "") and not CAP_RE.search(quote or "") and not DEBT_WORDS.search(quote or ""))
def ag11_power(quote, text):
    """AG11: the quote grants jurisdiction (sentence form) or is an item under a 'shall have jurisdiction of ...:' lead, with no mandatory verb of its own."""
    if not APPLY_AG11 or re.search(r"\bshall\s+(?!" + AG11_VERB + r")\w+", quote, re.I):
        return False
    if re.match(r"^\W*(?:neither|no|nor)\b", quote, re.I):
        return False
    if AG11_JURIS.search(quote):
        return True
    sp = locate_span(quote, text)
    ld = list_item_lead(sp, text) if sp else None
    return bool(ld) and bool(AG11_JURIS_LEAD.search(re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", ld)).strip()[-500:]))


OFFICE_APPOINTS = re.compile(r"\bappointed\s+by\s+the\s+(?:(?:[\w'-]+\s+){0,4}?(?:superintendent|public\s+advocate)\b|(?:office|bureau|division|department)\s+of\b)", re.I)


def q1_item(q, lead):
    """Q1: a list item with no modal of its own under a membership / scope / report-content lead is part of the parent record."""
    if not lead or not Q1_LEAD.search(re.sub(r"\s+", " ", lead.strip())[-700:]):
        return False
    if APPLY_AG6 and AG6_APPOINT_LEAD.search(lead.strip()[-120:]) and AG6_APPOINTED_BY.search(q):
        return False          # AG6: an item that names its own appointing official is that official's duty
    if APPLY_AG6 and APPLY_AI1 and AI1_APPOINT_LEAD.search(re.sub(r"\s+", " ", lead.strip())[-160:]) and AI1_APPOINTED_BY.search(q):
        return False          # AI1: the same for any appointment-list lead ('comprised of fifteen members to be appointed as follows:') and a government appointer
    if b63a_keep(q, lead=lead) or b110_keep(q) or b159_keep(q):
        return False          # B63a: any membership lead; B110: an item naming its own appointing actor
    if OFFICE_APPOINTS.search(q):
        return False          # Dec 26 2026: the same for an appointer AG6 and B110 did not name (a superintendent, an office, a bureau, the public advocate)
    m = re.search(r"\b(?:shall|must|may|will)\b", q)
    return not m or bool(SUBORDINATE_MARK.search(q[:m.start()]))


def q5_such_swap(sent):
    """Q5: the sentence's new matter is only 'Such' swaps, a leading 'if ...' condition and 'of that year', over existing text."""
    blocks = [b.strip() for b in re.findall(r"\{\{(.*?)\}\}", sent, re.S)]
    return bool(blocks) and any(b.lower() == "such" for b in blocks) and all(Q5_BLOCK.match(b) for b in blocks)



APPLY_R1 = APPLY_R2 = APPLY_R4 = True          # Nov 2 2026 closing-class rules, dry run over stored ids: R1 1, R2 1, R4 4
APPLY_R3 = False          # no-modal fragments: 2,094 stored ids match, far over the cap of 40; left off
R1_PLEDGE = re.compile(r"^\W*that\s+the\s+state\s+(?:will|shall)\s+not\s+(?:take|limit|alter|impair)\b", re.I)
R2_SUNSET = re.compile(r"^\W*the\s+provisions?\s+of\s+(?:sections?|subdivisions?|parts?)\s+[\w\s,-]{1,60}\s+of\s+this\s+act\s+shall\s+expire\b", re.I)
R3_MODAL = re.compile(r"\b(shall|must|may|will|can|required|authorized|empowered|directed|is to|are to)\b", re.I)
R4_FORM = re.compile(r"^\W*(?:contracts?\s+must\s+be\s+executed\s+by\b|to\s+be\s+approved\s+by\s+the\s+commissioner,\s+the\s+contract\b[^.]{0,80}\bshall\s+demonstrate\b|such\s+application\s+shall\s+be\s+made\s+by\s+an?\s+[a-z ]{3,40},\s+after\b)", re.I)


APPLY_S1 = APPLY_S2 = APPLY_S3 = True          # Nov 3 2026 closing-class rules; dry run over stored ids in the Nov 3 report
S1_PROVISO_ORDER = re.compile(r"^\W*provided,?\s+however,?\s+that\s+such\s+order\s+may\b", re.I)
S2_NO_REFUND = re.compile(r"^\W*no\s+contributions\s+made\s+to\s+the\b[^.]{0,120}\bshall\s+be\s+returned\s+to\s+(?:her|him|them)\s+pursuant\s+to\s+this\s+act", re.I)
S3_CONDITION = re.compile(r"^\W*(?:if\s+approved,\s+such\s+(?:lump\s+sum\s+)?payments\b[^.]{0,200}\bshall\s+be\s+made\s+to\b"
                          r"|any\s+contract\s+executed\s+on\s+or\s+after\s+[A-Z][a-z]+\s+\d+,\s+\d{4}\s+must\s+receive\s+the\s+prior\s+approval\b"
                          r"|any\s+assisting\s+local\s+government\s+requesting\s+reimbursement\b[^.]{0,300}\bshall\s+make\b)", re.I)


APPLY_T1 = APPLY_T2 = APPLY_T3 = APPLY_T4 = True          # Nov 4 2026 closing-class rules; dry run over stored ids in the Nov 4 report
T1_SUCH_REGS = re.compile(r"^\W*such\s+regulations\s+shall\s+include\s+a\s+requirement\s+that\b", re.I)
T2_USE_DEVICES = re.compile(r"^\W*every\s+\w+\s+person\b.{0,60}\bauthorized\s+to\s+possess\s+and\s+use\b[^.]{0,80}\bshall\s+use,\s+maintain\s+and\s+dispose\s+of\s+such\s+devices\b", re.I)
T3_SUNSET = re.compile(r"\bprovided\s+further\s+that\s+(?:section|sections|subdivision)\s+[\w\s,and-]{1,40}\s+of\s+this\s+act\s+shall\s+expire\s+and\s+be\s+deemed\s+repealed\b", re.I)          # mid-quote proviso only: 'This act shall ... expire' extending a county tax is a real record
T4_CONTINUE_APPLY = re.compile(r"^\W*(?:(?:and\s+)?provided,?\s+however,?\s+that\s+)?the\s+amendments\s+to\s+(?:the\s+)?law\s+effected\s+by\s+(?:sections?)\s+[\w\s,-]{1,60}\s+of\s+this\s+act\b[^.]{0,40}\bshall\s+continue\s+to\s+apply\b", re.I)


APPLY_Y2 = True                     # Nov 5 2026 closing-class rules (named Y: APPLY_U1/U4 are older flags); dry run over stored ids: Y2 (aid provided) 1
APPLY_B43 = True          # Nov 10 2026 (Tal, B43): a sunset extension whose title, Part title and amended chapter name no single body is stored as a power with agency Unspecified + holder_unnamed, never re-asked
HOLDER_UNNAMED_NOTE = "Holder not named in the amending law"
HOLDER_UNNAMED_ACTOR = "holder not named in the amending law"
APPLY_Y1 = False                    # Nov 5 2026: OFF. "provisions of this act shall remain in full force until [2010] {{2014}}" inside an amended earlier act clause is a sunset EXTENSION (real; Nov 4 F1 restored 15); W2 sets its holder or routes it to re-ask
APPLY_Y3 = APPLY_Y4 = True          # which-approved clause and individual service bar, 1 id each: set aside for W1/W2 (coordinator, Nov 5 2026)
U1_FORCE_UNTIL = re.compile(r"^\W*the\s+provisions?\s+of\s+(?:this\s+act,\s+and\s+all\s+regulations,\s+orders\s+and\s+requirements\s+thereunder|(?:sections?|subdivisions?)\s+[\w\s,-]{1,60}\s+of\s+this\s+act)\s+shall\s+remain\s+in\s+full\s+force\s+and\s+effect\s+(?:only\s+)?until\s+and\s+including\b", re.I)          # 'of this act' only: 'subdivision 6 of section 12 of the emergency housing rent control law, as added by this act' stays
U2_AID_PROVIDED = re.compile(r"^\W*aid\s+shall\s+be\s+provided\s+on\s+approved\s+expenses\b", re.I)
U3_WHICH_APPROVED = re.compile(r"^\W*which\s+(?:plan|application|contract|proposal)\s+shall\s+be\s+approved\s+by\s+the\s+commissioner\s+pursuant\s+to\b", re.I)
U4_SERVICE_BAR = re.compile(r"^\W*no\s+(?:trustee|member)\s+of\s+(?:the\s+)?[a-z ]{3,60}\s+shall\s+serve\s+as\b", re.I)


APPLY_W1 = True          # Nov 5 2026: a proviso whose main clause grants a 'governing/legislative body' a power stays a record (dry run: see the Nov 5 report)
W1_BODY_ACTOR = re.compile(r"\b(?:governing|legislative)\s+bod(?:y|ies)\b", re.I)

APPLY_W2 = True          # Nov 5 2026: the subject of an expiry sentence ('the provisions of this act shall remain in force until') is never the holder
W2_SUBJECT = re.compile(r"^\W*(?:the\s+provisions?\s+of\b|such\s+provisions?\b)", re.I)


# Nov 6 2026 night (Z): closing-class rules from the open not-real list. Z1 turns on the older Y3/Y4 (their W1/W2 wait is over); dry run in tests/test_fixes_20261106.py
APPLY_Z1 = True          # Y3 (which-approved clause) and Y4 (individual service bar) go live
APPLY_Z2 = False   # Nov 6 2026: OFF pending a blind sample (B37): comptroller "audit and warrant" payment sentences were judged real by auditor B (2011-A2289-17) and a condition by the Oct 31 verifier (-19)
Z2_AUDIT_WARRANT = re.compile(r"\bon\s+the\s+audit\s+and\s+warrant\s+of\s+the\s+(?:state\s+)?comptroller\s+on\s+vouchers\s+(?:certified|approved)\b", re.I)
APPLY_Z3 = True          # a proviso that fixes an amount by reference ('the maximum rent for such vouchers shall be set at ... fair market rent level')
Z3_SET_AT = re.compile(r"^\W*(?:and\s+)?provided,?\s+however,?\s+that\s+the\s+(?:maximum|minimum)\s+\w+(?:\s+\w+){0,4}\s+shall\s+be\s+set\s+at\b", re.I)
APPLY_Z4 = True          # allocation of cost: 'shall be the responsibility of X and not the responsibility of the state'
Z4_RESPONSIBILITY = re.compile(r"\bshall\s+be\s+the\s+responsibility\s+of\b[^.]{0,200}\band\s+not\s+the\s+responsibility\s+of\b", re.I)


APPLY_W2B = True          # Nov 6 2026: W2 widened; an expiry sentence whose actor is a chapter, section or 'this act' reference (2011-A2289-04/-06/-08..-13) takes its holder from the title, else is dropped and flagged
W2B_SUBJECT = re.compile(r"^\W*(?:(?:sections?|subdivisions?|parts?)\s+[\w\s,-]{1,60}?\s+of\s+)?(?:chapter\s+\d+|this\s+act|the\s+act)\b", re.I)
W2B_EXPIRY = re.compile(r"\b(?:shall\s+(?:expire|remain\s+in\s+full\s+force\s+and\s+effect)|deemed\s+repealed)\b", re.I)


def w2_extension_holder(o, text, law):
    """W2: for a record whose actor_raw is the provisions that expire, take the holder from the act title / amended chapter
    (sunset_holder); returns 'moved', 'unnamed' or None. 'unnamed' means the caller drops it as extension_holder_unnamed and flags the re-ask."""
    if not (APPLY_W2 and (W2_SUBJECT.search(o.get("actor_raw") or "") or (APPLY_W2B and W2B_SUBJECT.search(o.get("actor_raw") or "") and W2B_EXPIRY.search(o.get("quote") or ""))) and (o.get("extends_existing") or SUNSET_WORDS.search(o.get("quote") or ""))):
        return None
    if o.get("agency") not in (None, "Unspecified") and o.get("agency_matched"):
        return None
    sp = locate_span(o.get("quote") or "", text)
    holder = sunset_holder(law.get("title"), law.get("act_clause"))
    if not holder and sp:
        holder = sunset_holder(amending_description(text, sp[0]))
    if not holder:
        return "unnamed"
    canon, full = eo.match_agency(holder, LOOKUP, BY_CANON)
    o.update(actor_raw=holder, agency=canon or holder, agency_full=full or holder, agency_matched=bool(canon), actor_unresolved=False)
    return "moved"


APPLY_F1 = APPLY_F3 = APPLY_F4 = True          # Nov 4 2026 audit classes; F1 sunset extensions bypass the benefit gates, F3 unlocated deadline_text cleared, F4 repeated month offsets
SUNSET_WORDS = re.compile(r"\b(?:shall\s+(?:remain\s+in\s+full\s+force\s+and\s+effect|expire)|deemed\s+repealed)\b", re.I)
SUNSET_SWAP = re.compile(r"\[[^\[\]]*\d[^\[\]]*\]\s*\{\{[^{}]*\d[^{}]*\}\}")


def sunset_date_swapped(sent):
    """F1: the marked sentence replaces a year inside an expiry clause ('until June 30, [2010] {{2014}}'): a sunset extension of an earlier chapter."""
    return bool(SUNSET_SWAP.search(sent or "") and SUNSET_WORDS.search(re.sub(r"\{\{|\}\}|\[[^\]]*\]", "", sent)))


def deadline_text_located(dt, text):
    """F3: True when the deadline_text phrase appears in the law text (marks and whitespace ignored)."""
    norm = lambda x: re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}|\[[^\]]*\]", "", x or "")).strip().lower()
    return norm(dt) in norm(text)


APPLY_F2 = True          # Nov 4 2026: a list item with its own governing 'may' keeps kind power under a mandatory lead
ITEM_OWN_MAY = re.compile(r"^\W*(?:\d+\.|\([a-z0-9]+\))?\W*(?:\{\{)?\s*may\b(?!\s+not)", re.I)


def item_own_may(q):
    """F2: the item opens with its own 'may' (not a relative-clause 'which may be assigned') and has no 'shall'/'must' of its own."""
    return bool(ITEM_OWN_MAY.search(q or "")) and not MANDATORY.search(strip_relative_may(q))



APPLY_X1 = APPLY_X2 = APPLY_X3 = APPLY_X4 = True          # Nov 2 2026: X1 next-sentence deadline for a one-time duty, X2 'may so elect by filing' procedure
X4_EVENT_PERIOD = re.compile(r"\b(?:within|no later than|not later than|not more than)\s+[\w-]+(?:\s+[\w-]+){0,3}?\s+(?:days?|weeks?|months?|years?)\s+(?:after|following)\s+(?!(?:the\s+)?(?:effective|enactment|date\s+(?:on\s+which\s+|of\s+)?(?:this\s+act|enactment)|this\s+act|such\s+effective)\b)[^,;.]{3,80}", re.I)          # X4: a period counted from an undated event ('after the adjournment of the 2020 session')
X1_NOT_LATER = re.compile(r"\b(?:no|not)\s+later\s+than\b", re.I)
X1_SUBJ = re.compile(r"^\W*(?:on or before [^,]{3,25},\s*(?:\d{4},\s*)?)?(?:such|this|the)\s+([a-z-]+(?:\s+[a-z-]+){0,3})\s+(?:shall|must)\b", re.I)
X2_SO_ELECT = re.compile(r"\b(?:may|shall)\s+so\s+elect\s+by\s+filing\b", re.I)
APPLY_B174 = True          # Dec 1 2026 (B174): 'X may so elect by filing' is the locality's power unless the sentence before itself grants that election with a modal; an entitlement 'upon the election of X' does not (both auditors, round 20261201d; 61 restored, 48 already stored)
B174_GRANT = re.compile(r"(?i)\b(?:may|is\s+(?:hereby\s+)?authorized\s+to|are\s+(?:hereby\s+)?authorized\s+to|shall\s+have\s+the\s+(?:option|right)\s+to)\b")
B174_PASSIVE = re.compile(r"(?i)upon\s+the\s+election\s+of")
X2_GRANT = re.compile(r"\b(?:elect|authorized|option|entitled|eligible)\w*", re.I)


APPLY_B30_DLTEXT = False  # OFF Dec 18 2026, judge 3/7: the stored fixed_date belongs to a neighboring duty;          # Dec 18 2026 (B30): a next-sentence 'on or before <date>' fixed_date carries its phrase into deadline_text (2009-A8392-01/-02)
B30_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
APPLY_B136 = True                # Dec 18 2026 (B136): a deadline 'from the enactment of this act' reprinted inside an amended earlier chapter counts from that chapter, not the amending law (2021-S6052-67/-68): deadline none, text kept
B136_CITE = re.compile(r"(?i)^\s*chapter\s+\d+\s+of\s+the\s+laws\s+of\s+(\d{4})")


def b136_reprinted_this_act(o, text, enact_year):
    """B136: citation names an earlier chapter, the deadline text says 'this act', and that phrase sits in reprinted (not braced) text."""
    m = B136_CITE.match(o.get("citation") or "")
    dt = o.get("deadline_text") or ""
    if not (APPLY_B136 and m and enact_year and int(m.group(1)) < int(enact_year) and re.search(r"(?i)\bthis act\b", dt)
            and o.get("deadline_kind") not in (None, "none")):
        return False
    sp = locate_span(dt, text)
    if not sp:
        return False
    pre = text[max(0, sp[0] - 1500):sp[0]]
    return pre.rfind("{{") <= pre.rfind("}}") and "{{" not in text[sp[0]:sp[1]]


def _x1_deadline(sent, eff_base, enact_base):
    """(date, kind, text) for a period ('within|no later than N units after the effective date') or 'on or before <date>' in one sentence."""
    s = X1_NOT_LATER.sub("within", re.sub(r"\s+", " ", sent or ""))
    pd_ = period_deadline(s, eff_base, enact_base)
    if pd_:
        m = DL_PERIOD.search(s)
        return pd_[0], pd_[1], m.group(0)
    if re.search(r"\bon or before\b", s, re.I):
        dd = dated_deadline(s, eff_base or enact_base)
        if dd and dd[1] == "full":
            ph = re.search(r"(?i)\bon or before\s+(?:" + B30_MONTHS + r")\s+\d{1,2},?\s+\d{4}", s) if APPLY_B30_DLTEXT else None
            return dd[0], "fixed_date", (ph.group(0) if ph else None)          # B30: carry the located phrase into deadline_text
    return None


def next_sentence_deadline(o, text, eff_base, enact_base):
    """X1: the quote's own 'no later than N years after the effective date', else a period or date in one of the next three sentences
    of the same paragraph whose subject ('such report', 'the commission shall') is the quote's deliverable or actor."""
    q = o.get("quote") or ""
    own = _x1_deadline(q, eff_base, enact_base) if X1_NOT_LATER.search(q) else None          # a plain 'within N' in the quote is read by the U5/M37 rules
    if own:
        return own
    span = locate_span(q, text)
    if not span:
        return None
    rest = re.sub(r"^[.;\s]+", "", text[span[1]:span[1] + 1800])
    rest = re.split(r"\u00a7\s*\d", rest)[0]
    sents = [x for x in re.split(r"(?<=[.])\s+(?=[A-Z{])", rest.strip()) if x.strip()][:3]
    ql = q.lower()
    actor = " ".join(re.sub(r"^the\s+", "", ql).split()[:3]).rstrip(",;")
    for sn in sents:
        m = X1_SUBJ.match(sn)
        if not m:
            continue
        if not re.match(r"^\W*(?:on or before|such|this)\b", sn, re.I):          # a plain 'The X shall' sentence may be a different deliverable of the same actor
            continue
        noun = m.group(1).lower().split()[-1]
        if (noun in ql or (actor and actor in sn.lower())) and not re.search(r"\b(?:if|unless|upon)\b", sn[:m.end()], re.I):
            r = _x1_deadline(sn, eff_base, enact_base)
            if r and _x1_before_enactment(r, enact_base, eff_base):
                continue                                     # Nov 2 2026: 'on or before June 30, 2008' in a 2019 law is reprinted history (2019-S218-10)
            if r:
                return r
    return None


def _x1_before_enactment(r, enact_base, eff_base):
    """True when r carries a fixed date earlier than the law's enactment or effective base (either may be None)."""
    d = r.get("deadline_date") if isinstance(r, dict) else (r[0] if isinstance(r, (tuple, list)) and r and r[1:2] == ["fixed_date"] else None)
    if not d:
        return False
    for b in (enact_base, eff_base):
        bs = b.isoformat() if hasattr(b, "isoformat") else (str(b)[:10] if b else None)
        if bs and str(d)[:10] < bs:
            return True
    return False


APPLY_ONGOING_LEAD = True          # Nov 6 2026: list items under a standing body's 'The task force shall:' lead whose verb is a continuing function are ongoing, never on_effective_date
ONGOING_VERB = re.compile(r"^\W*(?:identify|facilitate|support|promote|advise|monitor|coordinate|review|encourage|assist|develop\s+and\s+maintain)\b", re.I)
ONGOING_BODY = re.compile(r"\b(?:task\s+force|commission|council|committee|board)\b", re.I)
ONGOING_DELIVERABLE = re.compile(r"\b(?:report|submit|no\s+later\s+than|within\s+\w+(?:\s+\w+)?\s+(?:days|months|years)|on\s+or\s+before)\b", re.I)

# Nov 7 2026 night (AA): closing-class rules from the open not-real list; dry run over stored ids in tests/test_fixes_20261107.py
APPLY_V1_ADOPT = True     # Nov 7 2026 (coordinator V1): 'is hereby authorized to adopt a local law to provide that ... exempt from taxation' is the body's power, kept; eligibility sentences still drop
V1_ADOPT_POWER = re.compile(r"\b(?:is|are)\s+hereby\s+(?:authorized|empowered)\s+to\s+(?:adopt|enact)\s+a\s+local\s+law\b|\bmay\s+(?:adopt|enact)\s+a\s+local\s+law\b|\bonly\s+if\s+the\s+govern(?:ing)?\s+(?:body|board)\s+of\s+such\s+\w+\b[^.;]{0,60}\badopts\s+a\s+local\s+law\b", re.I)          # Dec 26 2026: 'only if the governing body of such municipality ... adopts a local law' is a local option of its own
APPLY_AA1 = False         # OFF: 115 stored ids match, over the cap of 40 (Nov 7 2026); cost allocation: 'All ... costs associated with implementing this act shall be borne by X'
AA1_COSTS_BORNE = re.compile(r"\bcosts?\b[^.]{0,120}\bassociated\s+with\b[^.]{0,120}\bshall\s+be\s+borne\s+by\b", re.I)
APPLY_AA2 = True          # an abatement or benefit computed from stored information ('shall be based on the information contained in the application')
AA2_BASED_ON = re.compile(r"\bshall\s+be\s+based\s+on\s+the\s+information\s+contained\s+in\b", re.I)
APPLY_AA3 = True          # a consideration factor list and a budget-director approval of procurement releases: conditions on another record
AA3_CONSIDERATION = re.compile(r"^\W*factors\s+such\s+as\b[^.]{0,200}\bshall\s+be\s+taken\s+into\s+consideration\b|\bdirector\s+of\s+the\s+budget\s+must\s+approve\s+the\s+release\s+of\s+any\s+request\s+for\s+proposal\b", re.I)
APPLY_AA4 = True          # a 'where the enrollee ... has, in a format prescribed by the superintendent, certified' condition fragment
AA4_PRESCRIBED_FORMAT = re.compile(r"^\W*where\s+the\s+(?:enrollee|insured)\b[^.]{0,120}\bin\s+a\s+format\s+prescribed\s+by\b", re.I)
APPLY_AD1 = True          # Nov 9 2026: a classification clause ('Any contracts entered into by the authority pursuant to this act shall be deemed state contracts within the meaning of ...'): it labels the contracts for another article and binds no actor
AD1_DEEMED_CONTRACTS = re.compile(r"\bcontracts?\b[^.]{0,160}?\bshall\s+be\s+(?:deemed|considered)\s+(?:to\s+be\s+)?state\s+contracts?\b", re.I)
APPLY_AE1 = True          # Nov 9 2026 (coordinator AE1): 'has / shall have the authority to ...' and 'is hereby authorized and empowered to ...' make kind power even when the list lead or the model said duty
AE1_AUTHORITY = re.compile(r"\b(?:(?:shall\s+)?(?:has|have)\s+the\s+(?:power|authority)\s+to|is\s+hereby\s+authorized\s+and\s+empowered\s+to)\b", re.I)
def ae1_authority_power(q):
    """True when the quote's operative phrase is an authority grant and no other mandatory modal is aimed at the actor."""
    return bool(APPLY_AE1 and q and AE1_AUTHORITY.search(q) and not re.match(r"\W*(?:neither|no)\b", q, re.I) and not MANDATORY.search(AE1_AUTHORITY.sub(" ", q)) and not CAP_RE.search(q))


APPLY_B46 = True   # Dec 23 2026 (B46): consultee_only never counts the acting subject (words between the last comma and the modal) as a consultee; AE2 itself stays OFF
APPLY_AE2 = False   # Nov 9 2026: OFF after a blind sample (1/23 right): the consultee span swallows the main subject before the modal; rework as B46
AE2_CONSULT = re.compile(r"\b(?:in|after)\s+consultation\s+with\b", re.I)
def consultee_only(o, text):
    """True when every mention of the record's actor_raw in its located sentence lies inside a consultation phrase, which runs up to the first mandatory/permissive modal."""
    if not APPLY_AE2:
        return False
    actor = re.sub(r"^(?:the|a|an|such|each|any)\s+", "", (o.get("actor_raw") or "").strip().lower())
    sp = locate_span(o.get("quote") or "", text)
    if len(actor) < 4 or not sp:
        return False
    sent, (left, _r) = context_sentence(sp, text)
    flat = re.sub(r"\{\{|\}\}", "", re.sub(r"\[[^\]]*\]", " ", sent)).lower()          # deleted words in [brackets] are not in the enacted sentence
    spans = []
    for m in AE2_CONSULT.finditer(flat):
        mm = MODAL_SENT.search(flat, m.end())
        end = mm.start() if mm else len(flat)
        if APPLY_B46:          # B46: the consultee list ends at the last comma before the modal; the words after it are the acting subject, never a consultee
            lc = flat.rfind(",", m.end(), end)
            if lc != -1 and flat[lc + 1:end].strip():
                end = lc
        spans.append((m.end(), end))
    hits = [m.start() for m in re.finditer(re.escape(actor), flat)]
    return bool(spans and hits and all(any(a_ <= h < b_ for a_, b_ in spans) for h in hits)) and bool(MODAL_SENT.search(flat))


APPLY_AE4 = True   # Nov 9 2026: ON after a blind sample (24/25): a subordinate-clause may does not make a list item a power
AE4_SUBORDINATE_MAY = re.compile(r"\b(?:whether|which)\b[^;.]{0,80}?\bmay\b", re.I)
def ae4_subordinate_only(o, quote, ctx):
    if not (APPLY_AE4 and o.get("kind_list_item") and o.get("kind_model") == "duty"):
        return False
    strip = lambda t: AE4_SUBORDINATE_MAY.sub(" ", strip_relative_may(t or ""))
    return not grant_only(strip(quote)) and (not ctx or not grant_only(strip(RELATIVE.sub(" ", ctx))))


APPLY_AB1 = True          # Nov 8 2026: an appropriation proviso capping spending ('provided however that no more than $1,000,000 shall be used for ...')
AB1_SPEND_CAP = re.compile(r"^\W*provided,?\s+however,?\s+that\s+no\s+more\s+than\s+\$[\d,]+\s+shall\s+be\s+(?:used|expended|spent)\s+for\b", re.I)
APPLY_AB2 = True          # Nov 8 2026: an owner's liability for penalties under a schedule set elsewhere ('An owner liable for a violation ... shall be liable for monetary penalties in accordance with a schedule')
AB2_OWNER_LIABLE = re.compile(r"^\W*an\s+owner\s+liable\s+for\b[^.]{0,200}\bshall\s+be\s+liable\s+for\s+(?:monetary\s+)?penalties\b", re.I)
APPLY_AB3 = True          # Nov 8 2026: a deeming rule for pay ('shall be considered to have worked a minimum of 4 hours'): an entitlement term, no actor acts
AB3_DEEMED_HOURS = re.compile(r"\bshall\s+be\s+considered\s+to\s+have\s+worked\s+a\s+minimum\s+of\b", re.I)



APPLY_AC1 = True          # Nov 8 2026 (coordinator AC1): a quote cut before its 'shall' keeps kind duty when the located sentence carries the 'shall' ahead of the quote
def ac1_shall_before_quote(span, text, quote):
    """True when the quote has no mandatory modal of its own but the full sentence holds one before the quote starts ('The entity shall <quote>')."""
    if not APPLY_AC1 or MANDATORY.search(quote or ""):
        return False
    sent, (left, _r) = context_sentence(span, text)
    prefix = RELATIVE.sub(" ", text[left:span[0]])
    return bool(MANDATORY.search(prefix))


APPLY_AC2 = True          # Nov 8 2026 (coordinator AC2): a sunset sentence reprinted with bracket or brace markup is an EARLIER chapter's extension, never this act's own clause; not dropped as section_sunset or act-clause boilerplate
def earlier_chapter_sunset(q, text):
    """True when the located quote (or its sentence) says 'shall expire' and carries [deleted] or {{new}} markup, or follows an 'is amended to read as follows:' line."""
    if not APPLY_AC2 or not re.search(r"\bshall\s+expire\b", q or "", re.I):
        return False
    sp = locate_span(q, text)
    if not sp:
        return False
    seg = text[sp[0]:sp[1]] + " " + context_sentence(sp, text)[0]
    if re.search(r"\{\{|\[[^\[\]]{2,}\]", seg):
        return True
    ps = text.rfind("\n", 0, sp[0]) + 1
    prev = [x for x in text[:ps].split("\n") if x.strip()]
    return bool(prev) and bool(AMENDED_READ.search(prev[-1].strip()))


APPLY_AC3 = True          # Nov 8 2026 (coordinator AC3): the lead's own modal decides a list item's kind: a 'may' / 'is authorized' lead makes power items, a 'shall' lead duties, no modal leaves the item's own modal in charge
AG5_MAY_ALSO = re.compile(r"\bmay\s+also\b", re.I)


def lead_kind(lead, q=None):
    """The list lead's kind: duty when it holds a mandatory modal, else power; AG5: with both modals ('the court shall, ... and where appropriate, may also impose:') the last one governs."""
    if APPLY_AG5 and not (q and MANDATORY.search(q)) and MANDATORY.search(lead) and AG5_MAY_ALSO.search(lead) and AG5_MAY_ALSO.search(lead).start() > list(MANDATORY.finditer(lead))[-1].start():
        return "power"
    return "duty" if MANDATORY.search(lead) else "power"


APPLY_B58 = False         # Nov 12 2026 (Tal's ruling, criterion 4): in a list whose lead mixes powers and duties each item takes its own modal; an item with no modal takes the modal of the clause that ends at the colon. Also turns on the AG14 walk-back over ';' sibling items to the real lead
B58_OWN_SHALL = re.compile(r"^\W*(?:\d+\.|\([a-z0-9]+\))?\W*(?:\{\{)?\s*(?:\w+\s+){0,4}?(?:shall|must)\b(?!\s+not)", re.I)
B58_GRANT_ONLY = re.compile(r"\bshall\s+have\s+(?:the\s+)?(?:following\s+|general\s+)?(?:powers?|authority)(?:\s+to)?\s*:\s*(?:\}\})?\s*$", re.I)
B58_POWERS_DUTIES = re.compile(r"\b(?:powers?\s+and\s+(?:dut(?:y|ies)|responsibilit\w+)|dut(?:y|ies)\s+and\s+powers?)\b[^:]{0,40}:\s*(?:\}\})?\s*$", re.I)
B58_DISCRETIONARY = re.compile(r"\b(?:borrow|sell|convey|mortgage|pledge|lease|purchase|hire|sue|be\s+sued|enter\s+into|contract\s+for|accept\s+(?:(?:any|all|and)\s+)*(?:donations?|gifts?|grants?)|elect\s+or\s+appoint|conduct\s+(?:public\s+)?hearings?|(?:as|which)\s+(?:it|they|the\s+\w+)\s+deems?\b)", re.I)
def b58_lead_power(lead, q):
    """B58 (Nov 14 2026 rework): True when the lead only grants power ('shall have power:', 'shall have the power to:', 'shall have the authority to:'), or a 'powers and duties' lead sits over a discretionary item (borrow, sell, sue, enter into contracts, hold hearings, 'as it deems necessary')."""
    if not APPLY_B58:
        return False
    tail = re.sub(r"\{\{|\}\}", "", lead or "")[-220:] + ":"
    tail = re.sub(r":+\s*$", ":", tail)
    if B58_GRANT_ONLY.search(tail):
        return True
    return bool(B58_POWERS_DUTIES.search(tail)) and bool(B58_DISCRETIONARY.search(re.sub(r"\{\{|\}\}", "", q or "")))


def item_lead_kind(lead, q):
    """B58: the kind an item takes from its list lead. A lead holding both a mandatory and a permissive modal gives way to the item's own modal ('may waive ...' is a power, 'the board shall ...' a duty); no modal of its own, the AG5 last-modal rule on the lead stands."""
    k = lead_kind(lead, q)
    if b58_lead_power(lead, q):
        return "power"
    if APPLY_B58 and MANDATORY.search(lead) and AC3_PERMISSIVE.search(lead):
        if item_own_may(q):
            return "power"
        if B58_OWN_SHALL.search(RELATIVE.sub(" ", re.sub(r"\{\{|\}\}", "", q or ""))) and not strip_relative_may(q).lstrip("{ ").lower().startswith("may"):
            return "duty"
    return k


APPLY_AG5 = True          # Nov 11 2026 (coordinator AG5): a list lead holding both modals takes the kind of the LAST modal before the colon
AC3_MARK = re.compile(r"\(\s*(?:a|A|1|i)\s*\)")
AC3_PERMISSIVE = re.compile(r"\bmay\b(?!\s+not)|\b(?:is|are)\s+(?:hereby\s+)?(?:authorized|empowered|permitted)\b", re.I)
def lead_modal_kind(span, text):
    """'power' / 'duty' / None: the modal of the lead that introduces the list the span belongs to (inline '(a)' list in the same paragraph, or the ':' lead)."""
    ps = text.rfind("\n", 0, span[0]) + 1
    prefix = text[ps:span[0]]
    m = AC3_MARK.search(prefix)
    lead = prefix[:m.start()] if m else (prefix[:prefix.rfind(":") + 1] if ":" in prefix else "")
    lead = RELATIVE.sub(" ", re.sub(r"\{\{|\}\}", "", lead))
    if not lead.strip() or not re.search(r"(?:\bonly\s+if|\bfollowing|\bif|:)\s*$", lead.strip(), re.I):
        return None
    if APPLY_AG5:          # AG5: 'the court shall, at a minimum, toll ..., and where appropriate, the court may also impose one or more of the following:' - the clause that ends at the colon governs
        mand, perm = list(MANDATORY.finditer(lead)), list(AC3_PERMISSIVE.finditer(lead))
        if mand and perm and perm[-1].start() > mand[-1].start():
            return "power"
    if MANDATORY.search(lead):
        return "duty"
    return "power" if AC3_PERMISSIVE.search(lead) else None


_YEAR_WORDS = {"ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
               "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9}
def _marked_year(s):
    m = re.search(r"\b(\d{4})\b", s)
    if m:
        return int(m.group(1))
    ws = re.findall(r"[a-z]+", s.lower())
    tot = [_YEAR_WORDS[w] for w in ws if w in _YEAR_WORDS]
    return 2000 + sum(tot) if tot and "thousand" not in ws or (tot and 2000 + sum(tot) < 2100) else None
def sunset_shortened(q, text):
    """True when the amended expiry sentence carries a bracketed old year and a braced new year and the new year is earlier (the amendment shortens the sunset)."""
    sp = locate_span(q, text)
    if not (APPLY_AC2 and sp):
        return False
    seg = text[sp[0]:sp[1]] + " " + context_sentence(sp, text)[0]
    m = re.search(r"\[([^\[\]]{2,})\]\s*\{\{([^{}]{2,})\}\}", seg)
    if not m or not re.search(r"\bshall\s+expire\b", seg, re.I):
        return False
    if b117_relative(m.group(1)):          # B117: a relative deleted date ('thirty-nine years from 1977') is no earlier year
        return False
    old, new = _marked_year(m.group(1)), _marked_year(m.group(2))
    return bool(old and new and new < old)


def ongoing_lead_item(o, text):
    """True for a list item with a continuing-function verb under a standing body's lead ('The task force shall support ..., including but not limited to:')
    that states no deliverable or date; such an item is an ongoing duty, not a one-time setup duty."""
    q = o.get("quote") or ""
    if not (APPLY_ONGOING_LEAD and o.get("kind_list_item") and ONGOING_VERB.search(q)) or ONGOING_DELIVERABLE.search(q):
        return False
    sp = locate_span(q, text)
    if not sp:
        return False
    leads = re.findall(r"[^\n]*:\s*(?:\}\})?\s*$", text[:sp[0]].rstrip(), re.M)
    lead = leads[-1] if leads else ""
    return bool(lead and ONGOING_BODY.search(lead) and re.search(r"\bshall\b", lead, re.I))


# Nov 10 2026 night gate fixes AG1-AG4 (flags set from the dry run over stored ids, cap 40 each)
APPLY_AG1 = True          # applicant licensing conditions (backlog B45): 'an applicant shall ...', 'Be of good moral character', 'shall have N years of experience'
APPLY_AG2 = True          # a private firm's licence precondition: 'may offer to provide ... services only after obtaining a certificate of authorization'
APPLY_AG3 = True          # Nov 11 2026: ON, dry run over stored ids 1 (cap 40); a manner clause cut before its main clause: 'if a meeting of X, by such means ..., as determined by the X.' (no modal)
APPLY_AG4 = True          # Nov 11 2026: ON, dry run over stored ids 1 (cap 40); funding eligibility sentence with no acting body: 'may be eligible for funding' under an Unspecified actor
APPLY_AF1 = True          # Nov 10 2026 (coordinator AF1, audit B): a duty whose condition sits in its own sentence or the sentence before ('If the department determines ..., the department shall ...') is never stamped on_effective_date; count above 40 knowingly, the rule is the criterion-5 definition
APPLY_AF2 = True          # Nov 10 2026 (coordinator AF2): 'Application ... shall be made on forms prescribed by the department' keeps its record (the body prescribes the form)
AF1_COND_LEAD = re.compile(r"^\W*(?:\(\w{1,3}\)\s*)?(?:if|upon\s+(?:a\s+|the\s+)?(?:finding|determination|receipt|request)|in\s+the\s+event|whenever|unless|where\s+the|should\s+the)\b", re.I)
AF1_COND_INSIDE = re.compile(r"\b(?:if|unless|in\s+the\s+event|upon\s+(?:a\s+|the\s+)?(?:finding|determination)|whenever)\b", re.I)


def af1_condition_context(quote, text):
    """AF1: True when the sentence holding the quote (from its start through the quote's end), or the sentence before it in the same paragraph,
    states the condition that triggers the duty."""
    sp = locate_span(quote, text) if text else None
    if not sp:
        return False
    para_start = text.rfind("\n\n", 0, sp[0]) + 1
    before = re.sub(r"\{\{|\}\}", "", text[max(para_start, sp[0] - 900):sp[0]])
    sents = [x for x in re.split(r"(?<=[.;])\s+", before) if x.strip()]
    cur = (sents[-1] if sents and not before.rstrip().endswith((".", ";")) else "") + " " + quote
    if AF1_COND_LEAD.search(cur.strip()) or AF1_COND_INSIDE.search(cur.strip()):
        return True
    prev = sents[-2] if (sents and not before.rstrip().endswith((".", ";")) and len(sents) > 1) else (sents[-1] if sents and before.rstrip().endswith((".", ";")) else "")
    return bool(prev) and bool(AF1_COND_LEAD.search(prev.strip()))


APPLY_AF3 = True          # Nov 10 2026 (coordinator AF3): braces holding only punctuation, a conjunction, a gender-neutral edit or a name swap are no new matter
APPLY_AF4 = True          # Nov 10 2026 (coordinator AF4): 'Any person who violates ... shall be fined / punished by a fine' stored for a court is the person's liability, not a court record
AF3_TRIVIAL_BLOCK = re.compile(r"^\W*(?:(?:and|or|but|nor)\W*)?$", re.I)
AF4_PERSON_PENALTY = re.compile(r"\b(?:any|such|every|each)\s+(?:person|persons|owner|operator)\b[^.]{0,260}?\bshall\s+(?:be\s+(?:punished|fined|liable|subject)|forfeit|pay)\b", re.I)
AF4_COURT_ACTOR = re.compile(r"\bcourts?\b|\bjudges?\b|\bjustices?\b", re.I)
AF4_COURT_DIRECTED = re.compile(r"\b(?:court|judge|justice)s?\s+(?:shall|may|must)\s+(?:impose|order|fine|assess|sentence|direct)\b", re.I)


def af3_trivial_reprint(sent):
    """AF3: every braced block is punctuation, a conjunction or a gender-neutral edit, or the rest is a bare name swap."""
    blocks = [m.group(1) for m in re.finditer(r"\{\{(.*?)\}\}", sent, re.S)]
    if not blocks:
        return False
    def triv(b):
        return bool(AF3_TRIVIAL_BLOCK.match(b) or GENDER_EDIT.match(b))
    if all(triv(b) for b in blocks):
        return True
    rest = re.sub(r"\{\{(.*?)\}\}", lambda m: "" if triv(m.group(1)) else m.group(0), sent, flags=re.S)
    return reprinted_name_swap(rest) or (APPLY_AG7 and ag7_term_swap(rest)) or (APPLY_B69 and b69_conforming_swap(rest)) or (APPLY_B75 and b75_respectful_swap(sent))


APPLY_AG7 = False         # OFF, 219 stored ids flip (cap 40); one-word swaps still 113 and include real changes (employees/persons, municipal/international); needs a semantic test. Nov 11 2026 (coordinator AG7): a reprinted sentence whose only braced matter 1:1 replaces a bracketed word or phrase of at most 4 words, with no modal, verb, digit or new actor, is no new matter
APPLY_B69 = False         # Nov 19 2026 (B69): OFF until blind-sampled. A reprint whose only braced matter is conforming ([justice] {{justices}}, [he] {{she}}, [chairman] {{chairperson}}, [section] {{subdivision}}) is no new matter; real substitutions (employees to persons, municipal to international) stay records
B69_GENDER = frozenset("he she his her hers him himself herself they their them theirs themselves chairman chairwoman chairperson chair or and".split())
B69_CITE = frozenset(("section sections subdivision subdivisions paragraph paragraphs subparagraph subparagraphs article articles chapter chapters part parts title titles clause clauses of and or this such "
                      "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred first second third fourth fifth sixth seventh eighth ninth tenth").split())


B69_CITE_NOUNS = frozenset("section sections subdivision subdivisions paragraph paragraphs subparagraph subparagraphs article articles chapter chapters part parts title titles clause clauses".split())


def b69_same_stem(a, b):
    a, b = a.lower(), b.lower()
    if a == b:
        return True
    a, b = sorted((a, b), key=len)
    return len(a) >= 3 and (b == a + "s" or b == a + "es" or (a.endswith("y") and b == a[:-1] + "ies") or (a.endswith("man") and b == a[:-3] + "men"))


def b69_pair_conforming(old, new):
    ow, nw = re.findall(r"[A-Za-z0-9]+", old), re.findall(r"[A-Za-z0-9]+", new)
    if not ow or not nw:
        return False
    low = lambda ws: [w.lower() for w in ws]
    if all(w in B69_GENDER for w in low(ow)) and all(w in B69_GENDER for w in low(nw)):
        return True
    def cite(ws):
        return all(w.lower() in B69_CITE or re.fullmatch(r"\d+(?:-?[a-z])?|[A-Za-z]", w) or re.fullmatch(r"[a-z]+-[a-z]+", w.lower()) and all(x in B69_CITE for x in w.lower().split("-")) for w in ws)
    if cite(ow) and cite(nw):
        return True
    if len(ow) == len(nw) and all(b69_same_stem(a, b) for a, b in zip(ow, nw)):
        return True
    return False


def b69_conforming_swap(sent):
    n = sent.count("{{")
    pairs = list(NAME_SWAP_PAIR.finditer(sent))
    if not n or len(pairs) != n:
        return False
    for m in pairs:
        if not b69_pair_conforming(m.group(1), m.group(2)):
            return False
        words = [w.lower() for w in re.findall(r"[A-Za-z0-9]+", m.group(1) + " " + m.group(2))]
        if not any(w in B69_CITE_NOUNS for w in words) and any(re.fullmatch(r"\d+|[a-z]+", w) and (w.isdigit() or w in B69_CITE) and w not in ("of", "and", "or", "this", "such") for w in words):
            before = re.findall(r"[A-Za-z]+", sent[max(0, m.start() - 40):m.start()])[-3:]
            if not any(w.lower() in B69_CITE_NOUNS for w in before):
                return False          # a bare number swap ([six] {{seven}}) is a citation change only when a citation noun leads it
    return True


APPLY_B75 = True          # Nov 21 2026 (B75): ON; full dry run changed 6 records, all 2017-A7178, each checked against the text. A reprint whose only new matter swaps a disability or status term for respectful language ([hearing impaired] {{deaf and hard of hearing}}, [handicapped] {{with disabilities}}) is not a record
B75_OLD = re.compile(r"hearing[\s-]+impair|handicap|retard|crippl|insane|lunatic|idiot|imbecile|deaf[\s-]+mute|\billegal\s+aliens?\b|\baliens?\b|wheelchair[\s-]+bound|confined\s+to\s+a\s+wheelchair|addict", re.I)
B75_NEW = re.compile(r"\bdeaf\b|hard\s+of\s+hearing|disabilit|intellectual|developmental|noncitizen|non-citizen|immigrant|mental\s+illness|substance\s+use|uses?\s+a\s+wheelchair|wheelchair\s+user", re.I)
B75_FILL = frozenset("a an the is are was were has have had with who whom whose that which or and of to for person persons people individual individuals child children student students hearing loss impaired impairment impairments disability disabilities disorder disorders deaf hard intellectual developmental mental illness illnesses noncitizen noncitizens non citizen citizens immigrant immigrants substance use uses using wheelchair user users".split())


def b75_respectful_swap(sent):
    """B75: the sentence's only changes delete a disability or status term ([hearing impaired], [handicapped]) and insert respectful
    wording ({{who is deaf or hard of hearing}}), with only function words around them; at least one deletion removes an old term."""
    ins = re.findall(r"\{\{(.*?)\}\}", sent, re.S)
    dels = re.findall(r"\[([^\[\]{}]{1,120})\]", re.sub(r"\{\{.*?\}\}", " ", sent, flags=re.S))
    if not ins or not dels or not any(B75_OLD.search(x) or re.search(r"(?i)\bimpair", x) for x in dels):
        return False
    for blk in ins + dels:
        if any(w not in B75_FILL and not B75_OLD.search(w) for w in (x.lower() for x in re.findall(r"[A-Za-z]+", blk))):
            return False
    return any(B75_NEW.search(x) for x in ins) or not ins


AG7_BAD = re.compile(NAME_SWAP_BAD.pattern + r"|\d|\b(?:shall|must|may|can|will|required|authorized|empowered|directed|within|after|before|until|not|no)\b", re.I)


def ag7_term_swap(sent):
    n = sent.count("{{")
    pairs = list(NAME_SWAP_PAIR.finditer(sent))
    if not n or len(pairs) != n:
        return False
    for m in pairs:
        old, new = re.sub(r"^\W+|\W+$", "", m.group(1)), re.sub(r"^\W+|\W+$", "", m.group(2))
        if not old or not new or len(old.split()) > 4 or len(new.split()) > 4 or AG7_BAD.search(old) or AG7_BAD.search(new) or VERBISH.search(new) or VERBISH.search(old):
            return False
    return True


AG1_APPLICANT = re.compile(r"(?:^\W*(?:\(\w{1,3}\)\s*)?(?:[A-Z][a-z]+:\s*)?be\s+of\s+good\s+moral\s+character\b|(?:^\W*|[.;:]\s+)(?:an?|each|the)\s+applicants?\s+(?:shall|must)\s+(?:be\s+(?:of|a|at|licensed|registered|over|resident)\b|have|possess|hold|demonstrate)\b|\bapplicants?\s+shall\s+(?:be\s+of\s+good\s+moral\s+character|have\s+(?:at\s+least\s+)?[\w-]+\s+years\b)|\bshall\s+be\s+of\s+good\s+moral\s+character\b|\bshall\s+have\s+(?:at\s+least\s+)?[\w-]+(?:\s+[\w-]+)?\s+years\s+of\s+(?:\w+\s+)?experience\b)", re.I)
AG2_LICENCE_PRECOND = re.compile(r"^\W*may\s+(?:offer\s+to\s+provide\s+or\s+provide|provide|practice|engage\s+in)\b[^.]{0,200}\bonly\s+after\s+obtaining\s+an?\s+(?:certificate|license|licence|permit)\b", re.I)
AG3_MANNER_FRAGMENT = re.compile(r"^\W*(?:and,?\s+)?if\s+[^.]{5,300}\bas\s+determined\s+by\s+the\b[^.]{0,120}\.?$", re.I)
AG4_ELIGIBLE_FUNDING = re.compile(r"\bmay\s+be\s+eligible\s+for\s+(?:funding|aid|grants?|reimbursement)\b", re.I)

APPLY_AH1 = True          # Nov 11 2026: a limit set by reference to an earlier paragraph ('the number of licenses shall be limited to the number of licenses established in subparagraph (i)'): a term of the licence cap, no actor acts
APPLY_B51 = True          # Nov 11 2026 (backlog B51): a sunset extension inside a Local Finance Law 11.00 period-of-probable-usefulness entry is never a record (criteria.md); dropped in the caller of sunset_extension_records
AH1_LIMIT_BY_REF = re.compile(r"\bthe\s+number\s+of\s+(?:\w+\s+){1,2}shall\s+be\s+limited\s+to\s+the\s+number\s+of\s+(?:\w+\s+){1,2}established\s+in\b", re.I)
PPU_AMENDED = re.compile(r"local\s+finance\s+law[^.]{0,80}period\s+of\s+probable\s+usefulness|period\s+of\s+probable\s+usefulness", re.I)
PPU_SECTION = re.compile(r"\b11\.00\b[^.]{0,80}local finance law|local finance law[^.]{0,80}\b11\.00\b", re.I)


APPLY_AG9 = True          # Nov 11 2026 (coordinator AG9)
APPLY_AG10 = True         # Nov 11 2026: the M24 drafting-commission rule applied to U1/B43 records
AG9_TAKE_EFFECT = re.compile(r"\btake\s+effect\b", re.I)
AG9_EXPIRY = re.compile(r"\b(?:expire|(?:deemed\s+)?repealed|remain\s+in\s+(?:full\s+)?(?:force|effect))\b", re.I)


def ag9_effective_date_only(q):
    """AG9: the clause that holds the (trimmed) quote's date says 'take effect' and nothing about expiry or remaining in force."""
    last = [c for c in re.split(r";", q) if c.strip()]
    last = last[-1] if last else q
    return bool(AG9_TAKE_EFFECT.search(last)) and not AG9_EXPIRY.search(last)


def ppu_sunset_record(o, text):
    """B51: True when the record's quote sits in a Local Finance Law section 11.00 (period of probable usefulness) entry."""
    sp = locate_span(o.get("quote") or "", text)
    if not sp:
        return False
    hdr, sec = section_of_span(sp, text)
    if sec and PPU_SECTION.search((hdr or "") + " " + sec[:400]):
        return True
    desc = amending_description(text, sp[0]) or ""          # 'Section 2 of chapter 719 of the laws of 1980 amending the local finance law relating to the period of probable usefulness of ...'
    return bool(PPU_AMENDED.search(desc))


APPLY_B158 = True          # Dec 1 2026 (Tal ruling 7): ethics rules on individual employees are not records; dry run 15 (2023-S612, 2023-S7598, 2023-S9569, 2011-A373)
B158_SUBJECT = re.compile(r"(?i)^\W*no\s+(?:such\s+)?(?:[a-z-]+\s+){0,3}?(?:officers?|employees?|members?\s+of\s+the\s+(?:board|authority|commission)|officials?)\b")
B158_COI = re.compile(r"(?i)\bshall\s+(?:have|maintain|hold)\s+(?:any|a)\s+(?:direct\s+)?(?:financial\s+)?interest|\bshall\s+accept\s+(?:other\s+)?employment|\bshall\s+(?:engage|participate)\s+in\s+(?:or\s+participate\s+in\s+)?any\s+(?:trade|business|transaction|professional)|\bshall\s+disclose\s+confidential\s+information|\bshall\s+use\s+or\s+attempt\s+to\s+use\b[^.]{0,40}\bofficial\s+position|\bshall\s+remain\s+on\s+the\b[^.]{0,60}\bpayroll\s+while\b")
B158_SUBJ2 = re.compile(r"(?i)^\W*(?:(?:an?|any|such|every|each)\s+(?:such\s+)?(?:[a-z-]+\s+){0,2}?(?:officers?|employees?|members?)\b|shall\s+sell\s+goods\s+or\s+services)")
B158_COI2 = re.compile(r"(?i)\bshall\s+not\s+by\s+(?:his\s+or\s+her\s+|their\s+)?conduct\b|\bshall\s+abstain\s+from\s+making\s+personal\s+investments\b|\bshall\s+endeavor\s+to\s+pursue\s+a\s+course\s+of\s+conduct\b|\bshall\s+file\s+with\s+the\s+secretary\s+of\s+state\s+a\s+(?:written\s+)?statement\b|\bwho\s+shall\s+knowingly\s+and\s+intentionally\s+violate\b|\bshall\s+sell\s+goods\s+or\s+services\s+to\s+any\s+person\b")
APPLY_B191 = True          # Dec 4 2026 (B191): a quote that is only an eligibility condition (no grant or modal word) is not a record; audit A 2025-S10085 x19; 40 db, all checked
B191_ELIG = re.compile(r"(?i)^\W*(?:\(?\d+\)?\.?\s*)?(?:has|have|had|is|was|were|dies|died|who|whose|retired|served|became)\b")
B191_GRANT = re.compile(r"(?i)authoriz|empower|\bpower\b|\bauthority\b|\bshall\b|\bmay\b|\bmust\b|\bwill\b|\bdirected\b|\brequired\b|\belect")
B191_COND = re.compile(r"(?i)\bretired\b|\bdies\b|\bdied\b|\bserved\b|\bmember\b|\bresident\b|\bemploy|\bcompleted\b|\bqualif|\beligib|\bdischarg")
APPLY_B151 = True          # Dec 1 2026 (B151): both auditors, 2023-S7372 x20; 54 rows in four NYC pension laws (2013-A2296, 2021-S7159, 2009-A8933)
B151_RATE_ROW = re.compile(r"(?i)\b(?:nycers|nyctrs|trs|ppf|fpf|bers)\b\s+\d[\d /]*%\s+July\s+1,\s+\d{4}\s+to\s+June\s+30,\s+\d{4}")
B151_VERB = re.compile(r"(?i)\b(?:shall|must|may|will|is|are|be|authorized|directed|required)\b")
APPLY_B225 = True          # Dec 11 2026 (B225): audit 20261211 B calibration (2011-A6856-01); a sunset extension stored as a duty; 42 records
B225_SUNSET = re.compile(r"(?i)\bshall\s+(?:remain|continue)\s+in\s+(?:full\s+)?force\s+and\s+effect\b")


def b225_sunset_only(q):
    """The quote is a sunset sentence whose only modal verbs keep a law in force, expire it or repeal it."""
    if not B225_SUNSET.search(q):
        return False
    verbs = re.findall(r"(?i)\bshall\s+(?:not\s+)?(?:thereafter\s+)?(\w+)", q)
    return bool(verbs) and all(v.lower() in ("remain", "continue", "expire", "be", "take") for v in verbs) and not re.search(r"(?i)\bshall\s+be\s+(?!deemed\s+repealed|repealed)\w+ed\b", q)


APPLY_B152 = True          # Dec 1 2026 (B152): 'the following shall have appointments to the board' is an appointment duty (Tal, Nov 24 2026); 2023-S7598-01/-02
B152_APPOINTMENTS = re.compile(r"(?i)\bshall\s+have\s+(?:\w+\s+){0,2}appointments?\b")


APPLY_B161 = True          # Dec 1 2026 (Tal ruling 3): a sentence that only creates a fund 'in the joint custody of' officials is no record; payout and deposit sentences stay; OFF until Tal's blind sample
B161_CUSTODY = re.compile(r"(?i)\b(?:established|created|continued)\b[^.]{0,60}\bin\s+the\s+(?:joint\s+)?custody\s+of\b")
B161_MONEY_USE = re.compile(r"(?i)\b(?:shall|must|may)\s+(?:be\s+)?(?:paid|deposit(?:ed)?|disburs\w*|expend\w*|transferred|credited|apportion\w*|used)\b|\baudit\s+and\s+warrant\b|\bpayable\s+(?:from|out|on)\b")          # Dec 2 2026: a payout rule carries a modal; a fund purpose that mentions moneys deposited is still the setup sentence (2023-S2129-53/-54)


def b161_fund_establishment(q):
    return bool(APPLY_B161 and q and B161_CUSTODY.search(q) and not B161_MONEY_USE.search(q))


APPLY_B162 = False         # Dec 1 2026 (Tal ruling 4): in an amended list a braced item with its own verb is a new duty (extends false); a braced class, place or amount added to an existing action extends it (true); OFF until Tal's blind sample
B162_ITEM = re.compile(r"^\W*(?:\(\w{1,4}\)|\d{1,2}\.)\s*(?:to\s+)?([a-z]+)\b(.*)$", re.S)
B162_VERB = re.compile(r"(?i)^(?:publish|report|submit|provide|develop|establish|conduct|review|issue|adopt|prepare|make|ensure|maintain|post|notify|compile|collect|create|identify|evaluate|assess|monitor|recommend|coordinate|administer|consult|certify|inspect|investigate|audit|train|enforce|require|implement|study|determine|approve|file|send|transmit|hold|convene|appoint|designate|distribute|promulgate)$")
B162_ADDED = re.compile(r"^\W*(?:(?:,|and|or)\s+)?(?:[\w.\-]+\s+){0,5}[\w.\-]+\W*$|^\W*\$\s?[\d,.]+\W*$")
B162_MODAL = re.compile(r"(?i)\b(?:shall|must|may|will|can)\b")


def b162_adjust(quote, text, cur):
    """B162: the extends_existing value the list rule gives, or None to leave `cur`. Only quotes whose first character sits in braces
    inside a sentence that keeps existing text (a list that already exists) are touched."""
    if not APPLY_B162 or not quote:
        return None
    sp = locate_span(quote, text)
    if not sp:
        return None
    if not in_braces(sp[0], sp[0] + 1, text):
        # a replaced amount inside an existing action ('[$5,000] {{$10,000}}'): the only braced runs in the quote are amounts
        runs = [m.group(0)[2:-2].strip() for m in re.finditer(r"\{\{.*?\}\}", text[sp[0]:sp[1]], re.S)]
        if runs and all(re.fullmatch(r"\$\s?[\d,.]+(?:\s+(?:million|billion|thousand))?\W*", r, re.I) for r in runs) and not text[sp[0]:sp[1]].lstrip().startswith("{{"):
            return True
        return None
    sent, (sl, sr) = context_sentence(sp, text)
    iv = braced_intervals(text)
    deleted = [(m.start(), m.end()) for m in re.finditer(r"\[[^\[\]]*\]", text[:sr + 1])]
    outside = [c for k, c in enumerate(text[sl:sr], start=sl)
               if c.isalpha() and not any(x <= k < y for x, y in iv) and not any(x <= k < y for x, y in deleted)]
    plain = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", quote)).strip()
    m = B162_ITEM.match(plain)
    prev = text[max(0, sl - 400):sl].rstrip()
    in_list = prev.endswith((":", ";", ",", "and", "or")) and not in_braces(max(0, sl - 3), sl, text)
    if m and B162_VERB.match(m.group(1)) and in_list and len(outside) <= 3:
        return False          # a braced item with its own verb in an existing list is a new action
    if not m and len(outside) > 3 and not B162_MODAL.search(plain) and B162_ADDED.match(plain) and len(plain.split()) <= 8:
        return True           # a class, place or amount added inside existing text
    return None


# ── Dec 18 2026 extension fixes (T/quality/backlog.json B207 B123 B167 B44 B47 B117 B162 B28 B35); each behind its own switch ──────────
APPLY_B207 = True          # Dec 18 2026 (B207): a sunset extension whose extended chapter's holder is a government body is no private-holder drop (NYC water charges: the Water Board sets the rate)
APPLY_B123 = False  # OFF Dec 18 2026, judge 0/3: holder taken from an unrelated clause of the reprinted chapter;          # Dec 18 2026 (B123): an unnamed sunset-extension holder comes from the reprinted section of the extended chapter when that text names one body
APPLY_B167 = True          # Dec 18 2026 (B167): new matter that is only a definition cross-reference ('as defined in section 2 of this article') extends nothing
APPLY_B44 = False  # OFF Dec 18 2026, judge 5/8: private holders and places taken as holders;           # Dec 18 2026 (B44): a deleted expiry sentence ('[and shall expire and be deemed repealed December 31, 2022]') makes the authority permanent: an extension record
APPLY_B47 = True           # Dec 18 2026 (B47): an inserted 'subject to the approval of X' narrows a power: neither a record nor an extension
APPLY_B117 = True          # Dec 18 2026 (B117): a deleted RELATIVE date ('[thirty-nine years from July first, 1977]') cannot be compared with the new year; the sunset_shortened gate keeps the extension
APPLY_B28 = True           # Dec 18 2026 (B28): a stored quote over 60 words is cut to a 60-word window around the modal and the new matter (criterion 2), still a contiguous span of the law
APPLY_B35 = True           # Dec 18 2026 (B35): 'appro- priated' (a line-wrap hyphen) is rejoined when the joined word is in the law text

B207_WATER = re.compile(r"(?i)\bwater\s+(?:board|charges?|rates?|rents?|and\s+sewer|supply)\b")
B207_GOV = re.compile(r"(?i)\b(?:public\s+authorit(?:y|ies)|authority\s+to|municipal\w*|local\s+governments?|school\s+districts?|counties|city\s+of|town\s+board|village\s+board|assessors?|localit(?:y|ies))\b")
B207_PRIV = re.compile(r"(?i)\b(?:private|not-for-profit|nonprofit|insurers?|employers?|lenders?|taxpayers?|owners?|individuals?|operators?|manufacturers?|publishers?|licensees?|practitioners?|prescribers?|corporations?|entities|institutions|sellers?|dealers?)\b")


def b207_public_holder(why):
    """B207: for a 'private' sunset verdict, the government holder its reason names ('New York City Water Board' for water charges), '' when the reason names
    a public body without a name that resolves, None when the reason points at a private party (the drop stands)."""
    why = why or ""
    if not APPLY_B207:
        return None
    if B207_WATER.search(why) and not re.search(r"(?i)\b(?:private\s+water|water\s+(?:company|companies|supplier))\b", why):
        return "New York City Water Board" if re.search(r"(?i)\b(?:NYC|New York City)\b", why) else ""
    if B207_GOV.search(why) and not B207_PRIV.search(why):
        return ""
    return None


B123_SEC = re.compile(r"(?m)^\s*(?:§|Section)\s*\d+[\w-]*\.\s")


def b123_section_holder(text, pos):
    """B123: the single government body the reprinted section holding offset `pos` names (sunset_holder over the section with deleted matter removed), else None."""
    if not APPLY_B123 or pos is None:
        return None
    starts = [m.start() for m in B123_SEC.finditer(text)]
    lo = max([s for s in starts if s <= pos] or [0])
    hi = min([s for s in starts if s > pos] or [len(text)])
    if not re.search(r"(?i)\bchapter\s+\d+\s+of\s+the\s+laws\s+of\s+\d{4}", text[lo:lo + 500]):          # only a reprinted section of an earlier chapter speaks for that chapter
        return None
    sec = re.sub(r"\{\{|\}\}", "", re.sub(r"\[[^\[\]]*\]", " ", text[lo:hi]))
    sec = re.sub(r"^[^\n]*\bis\s+amended\s+to\s+read\s+as\s+follows:", " ", sec, flags=re.S)          # the amending sentence is the amending law's, not the chapter's
    return sunset_holder(sec)


B167_DEF = re.compile(r"(?is)^\W*(?:\(\s*)?(?:(?:as|which)\s+(?:such\s+term\s+is\s+|that\s+term\s+is\s+|it\s+is\s+)?)?(?:defined|described)\s+(?:in|by|under|pursuant\s+to)\s+(?:the\s+)?(?:sections?|subdivisions?|paragraphs?|subparagraphs?|article|title|chapter|this\s+(?:section|article|title|chapter|subdivision))\b[^{}]{0,140}\W*$")


def _braced_runs_in(span, text):
    lo = max(0, span[0] - 1500)
    seg = text[lo:span[1] + 600]
    return [m.group(1) for m in re.finditer(r"\{\{(.*?)\}\}", seg, re.S) if lo + m.start() < span[1] and lo + m.end() > span[0]]


def b167_definition_only(quote, text):
    """B167: every braced run inside the quote is a definition cross-reference and there is at least one."""
    if not (APPLY_B167 and quote):
        return False
    sp = locate_span(quote, text)
    if not sp:
        return False
    runs = _braced_runs_in(sp, text)
    return bool(runs) and all(B167_DEF.match(r) for r in runs)


B47_APPROVAL = re.compile(r"(?is)^\W*(?:(?:,|and|or)\s+)?(?:subject\s+to|upon|with)\s+the\s+(?:prior\s+|written\s+)?(?:approval|consent)\s+of\b[^{}]{1,160}$")


def b47_approval_only(quote, text):
    """B47: every braced run inside the quote is an inserted 'subject to the approval of X' condition (at least one): the amendment narrows the power."""
    if not (APPLY_B47 and quote):
        return False
    sp = locate_span(quote, text)
    if not sp:
        return False
    runs = _braced_runs_in(sp, text)
    return bool(runs) and all(B47_APPROVAL.match(r) and re.match(r"(?i)^\W*(?:(?:,|and|or)\s+)?subject\s+to\b", r) for r in runs)


B117_REL = re.compile(r"(?i)\b(?:years?|months?|days?)\s+(?:from|after|following)\b|\bafter\s+(?:the\s+)?(?:effective\s+date|enactment|such\s+effective)\b")


def b117_relative(old_text):
    """B117: the deleted expiry date is relative ('thirty-nine years from July first, nineteen hundred seventy-seven'); no year can be compared."""
    return bool(APPLY_B117 and B117_REL.search(old_text or ""))


B44_DELETED = re.compile(r"\[([^\[\]]*?\b(?:shall\s+expire|expires?|be\s+deemed\s+repealed|deemed\s+repealed|remain\s+in\s+full\s+force\s+and\s+effect\s+until)\b[^\[\]]*)\](?!\s*\{\{)", re.I)


def b44_deleted_expiry_pos(text):
    """B44: [(quote, citation, offset)] for each bracketed expiry clause with no braced replacement after it (the law is made permanent). The quote is the
    verbatim sentence around the deletion, at most 60 words, with the {{ }} markers removed and the [ ] of the deletion kept (they are law text)."""
    out = []
    if not APPLY_B44:
        return out
    for m in B44_DELETED.finditer(text):
        a, b = m.start(), m.end()
        sent, (sl, sr) = context_sentence((a, b), text)
        if re.search(r"\{\{", text[a:b + 4]) or "{{" in text[b:sr]:          # a date swapped in the same sentence is the ordinary extension, not a deletion
            continue
        raw = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", text[sl:sr])).strip()
        ca = raw.find("[" + re.sub(r"\s+", " ", m.group(1)).strip()[:20])
        q = trim_to_window(raw, max(ca, 0), min(len(raw), max(ca, 0) + len(m.group(0)))) if ca >= 0 else raw
        if len(q.split()) > MAX_RELOC_WORDS or not eo.quote_present(q, text):
            continue
        heads = [h for h in B123_SEC.finditer(text) if h.start() <= a]
        sec = re.search(r"\d+[\w-]*", heads[-1].group(0)).group(0) if heads else "?"
        out.append((q, "Act clause, § %s (expiry deleted)" % sec, a))
    return out


def quote_hygiene(quote, text):
    """B35 then B28: (new quote, tags). B35 rejoins 'appro- priated' when the joined word is a word of the law; B28 cuts a quote over 60 words to a 60-word
    window around the modal and the braced new matter (trim_to_window). The result must still pass the pipeline's quote check, else the quote is kept as is."""
    q, tags = quote or "", []
    if APPLY_B35 and re.search(r"[A-Za-z]-\s+[a-z]", q):
        words = None
        def rejoin(m):
            nonlocal words
            if words is None:
                words = set(re.findall(r"[a-z]+", re.sub(r"\{\{|\}\}", "", text).lower()))
            return m.group(1) + m.group(2) if (m.group(1) + m.group(2)).lower() in words else m.group(0)
        nq = re.sub(r"\b([A-Za-z]{2,})-\s+([a-z]{2,})\b", rejoin, q)
        if nq != q and eo.quote_present(nq, text):
            q = nq; tags.append("b35_rejoined")
    if APPLY_B28 and len(q.split()) > MAX_RELOC_WORDS:
        mm = RELOC_MODAL.search(q)
        a = mm.start() if mm else 0
        b = mm.end() if mm else 0
        sp = locate_span(q, text)
        if sp:
            runs = [r for r in _braced_runs_in(sp, text) if len(r.strip()) >= 3]
            if runs:
                k = re.sub(r"\s+", " ", runs[0]).strip()
                j = re.sub(r"\s+", " ", q).find(k[:30]) if k else -1
                if j >= 0 and q == re.sub(r"\s+", " ", q):
                    a, b = min(a, j), max(b, j + len(k))
        nq = trim_to_window(q, a, max(b, a + 1))
        if nq != q and len(nq.split()) <= MAX_RELOC_WORDS and eo.quote_present(nq, text) and nq in q:
            q = nq; tags.append("b28_trimmed")
    return q, tags


APPLY_B162V2 = False  # OFF Dec 18 2026, judge 0/8: 2009-2015 uppercase acronyms read as braced new matter;        # Dec 18 2026 (B162 v2, Tal ruling Dec 1 ruling 4): the v1 test read the whole quote (a full sentence, never 8 words and rarely starting with an item label), so it changed 0 records; v2 reads the braced runs inside the quote. APPLY_B162 (v1) stays as it was
B162V2_LABEL = re.compile(r"^[\s,;]*(?:(?:and|or)\s+)?(?:\(\w{1,4}\)|\d{1,2}\.|[a-z]\.)?\s*(?:(?:and|or)\s+)?(?:to\s+)?")


def b162v2_adjust(quote, text, cur):
    """B162 v2: False when every braced run inside the quote is a NEW ACTION (an item that starts with its own verb) added to a list that already exists
    outside the braces; True when every run is a short class, place or amount (no verb, no modal, 8 words or fewer) added to existing text; else None."""
    if not (APPLY_B162V2 and quote):
        return None
    sp = locate_span(quote, text)
    if not sp:
        return None
    lo = max(0, sp[0] - 1500)
    runs = [(m.start(), m.end(), m.group(1)) for m in re.finditer(r"\{\{(.*?)\}\}", text[lo:sp[1] + 600], re.S) if lo + m.start() < sp[1] and lo + m.end() > sp[0]]
    runs = [(lo + a, lo + b, c) for a, b, c in runs]
    if not runs:
        return None
    kinds = []
    for a, b, c in runs:
        c = re.sub(r"\s+", " ", c).strip()
        words = c.split()
        before = text[max(0, a - 400):a]
        outside = re.sub(r"\{\{.*?\}\}|\[[^\[\]]*\]", "", before, flags=re.S)
        if len(re.findall(r"[A-Za-z]", outside)) < 20:          # a wholly new section or paragraph: no existing list
            return None
        body = B162V2_LABEL.sub("", c, count=1)
        first = (body.split() or [""])[0].lower().strip(",;:")
        if first in B162_VERB.pattern.strip("^()$").split("|") or B162_VERB.match(first):
            if len(words) < 3 or not re.search(r"(?:[;,:]|\b(?:and|or))\s*$", outside.rstrip()):
                return None
            kinds.append("action")
        elif (len(words) <= 8 and not B162_MODAL.search(c) and not re.search(r"\b[A-Z][a-z]+\s+[A-Z][a-z]+\b", c)
              and sum(len(x[2]) for x in runs) <= 0.3 * (sp[1] - sp[0]) and B162_MODAL.search(re.sub(r"\{\{.*?\}\}", "", text[sp[0]:sp[1]], flags=re.S))
              and not B162_MODAL.search(c) and not re.search(r"[.:]\s*$", c.rstrip("}")) and not re.match(r"^\W*(?:\(\w{1,4}\)|\d{1,2}\.)", c)):
            kinds.append("added")
        else:
            return None
    if all(k == "action" for k in kinds):
        return False
    if all(k == "added" for k in kinds):
        return True
    return None


APPLY_B246 = True          # Dec 16 2026 (B246): audit 20261216 A calibration (2025-A914-07); 16 records


B246_OFFSET = re.compile(r"(?i)\b(?:within|no\s+later\s+than|not\s+later\s+than|by)\s+(\d+|[a-z-]+(?:\s+[a-z-]+){0,3}?)\s+(days?|weeks?|months?|years?)\s+(?:after|of|from|following)\s+(?:the\s+)?effective\s+date")


def b246_rebase(o, old_bases, sec_date):
    """When a 'N days|months|years after the effective date' deadline was counted from the signing or law date, count it from the section's date."""
    m = B246_OFFSET.search(re.sub(r"\s+", " ", o.get("deadline_text") or ""))          # days, weeks, months or years after the effective date
    if not m:
        return None
    n = efd.words_to_int(m.group(1).strip().lower()) if not m.group(1).strip().isdigit() else int(m.group(1))
    unit = m.group(2).lower()
    if not n:
        return None
    def add(base):
        b = datetime.strptime(base, "%Y-%m-%d").date()
        if unit.startswith("day"):
            return (b + timedelta(days=n)).isoformat()
        if unit.startswith("week"):
            return (b + timedelta(weeks=n)).isoformat()
        return efd.add_months(b, n if unit.startswith("month") else 12 * n).isoformat()
    olds = set()
    for base in old_bases:
        if base:
            b = datetime.strptime(base, "%Y-%m-%d").date()
            olds |= {add(base), (b + timedelta(days=n * (30 if unit.startswith("month") else 365 if unit.startswith("year") else 1))).isoformat()}
    return add(sec_date) if o.get("deadline_date") in olds else None


APPLY_B241 = True          # Dec 15 2026 (B241): open not-real 2025-S8415-27..31 (night 20261114); 6 records corpus-wide, read by the orchestrator
B241_LEAD = re.compile(r"(?i)\b(?:such|the|said)\s+(?:scope\s+of\s+(?:such|the)\s+)?(?:study|review|evaluation|analysis|assessment)\s+shall(?:,?\s+at\s+a\s+minimum,?)?(?:\s+include)?\s*:\s*$")


def b241_study_topic(q, text):
    """A list item with no modal of its own under a lead whose subject is the study itself ('Such study shall:'), within 12 sentences."""
    if not q or re.search(r"(?i)\b(?:shall|must|may|will)\b", q):
        return False
    t = re.sub(r"\{\{|\}\}", "", text or "")
    i = t.find(re.sub(r"\{\{|\}\}", "", q)[:60])
    if i < 0:
        return False
    before = t[max(0, i - 2500):i]
    last = None
    for mm in re.finditer(r"[^.;:\n]{0,200}:\s*\n?", before):
        last = mm
    return bool(last) and bool(B241_LEAD.search(before[:last.end()].rstrip()[-160:])) and before[last.end():].count(".") <= 12


APPLY_X10 = True           # Dec 13 2026 (Tal ruling, cross-tracker X-10): board procedure is not a record; same pattern as NYC's BOARD_PROCEDURE (validate_obligations.py)
X10_BOARD_PROCEDURE = re.compile(
    r"vacanc(?:y|ies)\b[^.]{0,160}\b(?:shall be filled|successor shall be (?:selected|appointed|chosen))[^.]{0,60}\bmanner\b"
    r"|\b(?:members|task force|board|commission|council|committee|panel)\b[^.]{0,40}\bshall (?:elect|select|designate|choose)\b[^.]{0,40}\bchair(?:person)?\b[^.]{0,40}\b(?:from )?(?:among|amongst)\b"
    r"|\b(?:they|members|trustees|commissioners)\s+shall\b[^.]{0,80}\b(?:meet\s+and\s+)?(?:elect|select|choose)\s+from\s+their\s+(?:number|members)\b[^.]{0,60}\bchair(?:man|person|woman)?\b"
    r"|\bno member\b[^.]{0,60}\bshall be removed\b", re.I)
X10_DEADLINE = re.compile(r"(?i)\bwithin\s+(?:\d+|[a-z]+(?:[- ][a-z]+)?)\s+(?:days?|weeks?|months?|years?)\b|\b(?:no|not)\s+later\s+than\b")


APPLY_N1231_5 = True          # Dec 31 2026 (N5, X-10): a group, body or panel choosing its own chair from among its members is board procedure; an appointing official choosing the chair stays a record
N1231_CHAIR = re.compile(r"(?i)\b(?:group|body|panel|board|commission|council|committee|task force)\s+shall\s+(?:elect|select|choose|designate)\s+(?:a|its)\s+chair(?:person)?\s+from\s+among\s+(?:its|the)\s+members\b")


def x10_board_procedure(q):
    """X-10: a sentence with one 'shall' that is board procedure and carries no deadline of its own."""
    if APPLY_N1231_5 and N1231_CHAIR.search(q or "") and len(re.findall(r"(?i)\bshall\b", q or "")) == 1:
        return True          # N5 (Dec 31 2026, X-10): 'The advisory group shall select a chair from among the members' (2019-S2385-11)
    if not X10_BOARD_PROCEDURE.search(q or "") or len(re.findall(r"(?i)\bshall\b", q or "")) != 1:
        return False
    return not (re.search(r"(?i)\bvacanc", q or "") and X10_DEADLINE.search(q or ""))          # Tal's X-10 carve-out: a VACANCY with a deadline stays a duty (Dec 17 2026: the guard had covered chair selection too)


APPLY_B291 = True          # Dec 27 2026 (B291, X-10): a vacancy clause with a named appointer and no deadline is board procedure too; 34 stored records, all read
B291_VACANCY = re.compile(
    r"(?i)^\W*(?:provided,?\s+(?:however,?\s+)?that\s+)?(?:(?:any|all|each|a|an|the|such|other)\s+){0,3}vacanc(?:y|ies)\b[^;]*?\bshall\b(?:\s+only)?\s+be\s+filled\b"
    r"|^\W*(?:where|if|when(?:ever)?|upon|in\s+(?:the\s+)?(?:event|case))\b[^;]*?\bvacanc(?:y|ies)\b[^;]*?\b(?:vacancy\s+shall\s+be\s+filled|shall\s+appoint\s+a\s+(?:successor|member\s+to\s+serve\s+the\s+remainder))\b")
B291_MORE = re.compile(r"(?i)\breceiver\b|\belections\s+shall\b|\bproclamation\b|\btimely\b")          # a duty to run a process or an election, staff hiring: more than filling a seat


def b291_vacancy(q, actor=""):
    """B291: the sentence only says who fills a vacant seat, with no time limit. 'pursuant to a process developed by the chancellor' stays the chancellor's record."""
    if re.search(r"(?i)\bprocess\s+(?:developed|established)\s+by\b", q or "") and not re.search(r"(?i)\bcouncil\b", actor or ""):
        return False
    return bool(APPLY_B291 and B291_VACANCY.search(q or "") and not B291_MORE.search(q or "") and not X10_DEADLINE.search(q or ""))


APPLY_B231 = True          # Dec 12 2026 (Tal ruling): AI-use labor protections and similar savings clauses are not records; audit 20261211 A (2025-S7599); 19 records
B231_SAVINGS = re.compile(r"(?i)^\W*(?:provided,?\s+(?:however,?\s+)?(?:that\s+)?)?(?:nothing\s+(?:contained\s+)?in\s+this\s+(?:act|section|article|chapter|subdivision)|this\s+(?:act|section|article|chapter|subdivision)|the\s+provisions\s+of\s+this\s+(?:act|section|article)|the\s+use\s+of\s+(?:such\s+|an?\s+)?artificial\s+intelligence[^.;]{0,80}?)\b[^.;]{0,80}?\bshall\s+(?:not\s+)?(?:be\s+(?:construed|deemed)\s+to\s+)?(?:affect|alter|impair|diminish|abrogate|limit|supersede|result\s+in\s+the|modify)\b|\bshall\s+not\s+alter\s+the\s+rights\s+or\s+benefits\b")
B231_LABOR = re.compile(r"(?i)\bemploy|\bbargaining\b|\bcivil\s+service\b|\bworkers?\b")
B231_PRESERVED = re.compile(r"(?i)\bshall\s+(?:continue\s+to\s+)?be\s+preserved\s+and\s+protected\b|\ball\s+rights\s+or\s+benefits,\s+including\s+terms\s+and\s+conditions\s+of\s+employment\b")


# ---- Dec 22 2026 gates (builder A): B235 B179 B145 B177 B180 B134 B171 B183 B237 B142 B149; criteria.md criterion 1 and Tal's rulings; each switch is its own ----
APPLY_B235 = False  # OFF Dec 18 2026, judge 2/3: a widened land use caught;          # Dec 22 2026 (B235, keeper B190): terms of a land conveyance or lease written with the land, lease or conveyance as subject
B235_TERMS = re.compile(
    r"(?i)^\W*(?:(?:any|all|the|such)\s+)?(?:[a-z-]+\s+){0,3}?(?:lands?|real\s+property|property|premises|parcels?|easements?|conveyances?|leases?)\b"
    r"(?:[^.;]{0,100}?\b(?:conveyed|transferred|described|leased|authorized|granted|received)\b[^.;]{0,100}?)?\s+shall\s+(?:only\s+)?"
    r"(?:be\s+(?:used|subject|conditioned|restricted|limited)|not\s+be\s+(?:sold|used|transferred|leased|conveyed|assigned)|revert|contain|include)\b")
B235_NOT = re.compile(r"(?i)\bproceeds\b|\brevenues?\b|\bshall\b[^.]*\b(?:may|attorney\s+general)\b")
APPLY_B179 = True          # Dec 22 2026 (B179, keeper B137): a purpose or goal list item ('b. To determine ...') under a lead that states purposes, goals or objectives
B179_LEAD = re.compile(r"(?i)(?:^|[.}]\s*|\d\.\s*)(?:the|its|such)\s+(?:purposes?|goals?|objectives?|aims?)\b[^:;.]{0,100}:\s*(?:\}\})?\s*$")
B179_LEAD_NOT = re.compile(r"(?i)\b(?:powers?|duties|functions|responsibilities)\b")
B179_GOALV = r"(?:determine|ensure|reduce|increase|improve|promote|encourage|identify|assess|support|expand|enhance|facilitate|preserve|strengthen|protect)"
B179_ITEM = re.compile(r"(?i)^\W*(?:\{\{)?\s*(?:[a-z0-9]{1,4}[.)]\s*)?(?:to\s+)?" + B179_GOALV + r"\b")
APPLY_B145 = False  # OFF Dec 18 2026, gold contradicts: Actuary amortization rules in 2013-A2296 are real records;          # Dec 22 2026 (B145): a retirement value sentence ('shall be amortized ..., as determined by the Actuary', 'an amount equivalent to ..., as determined by the Actuary') names no actor's act
B145_ACTUARY = re.compile(r"(?i)\bas\s+determined\s+(?:to\s+be\s+appropriate\s+)?by\s+the\s+actuary\b")
B145_VALUE_SHALL = re.compile(r"(?i)\bshall\s+(?:be\s+(?:the|an?|amortized|equal|credited|computed)\b|equal\b)")
B145_ANY_MODAL = re.compile(r"(?i)\b(?:shall|must|may|will)\b")
B145_ACTOR_FIRST = re.compile(r"(?i)^\W*(?:the\s+)?actuary\b")
APPLY_B177 = False  # OFF Dec 18 2026, judge 0/3: real pay and recommendation duties caught;          # Dec 22 2026 (B177): 'shall continue to have jurisdiction' carry-over, and a fragment that starts with 'and' / 'or' and holds no subject-and-modal of its own
B177_CONTINUE = re.compile(r"(?i)\bshall\s+continue\s+to\s+have\s+(?:original\s+|exclusive\s+|concurrent\s+)?jurisdiction\b")
B177_FRAGMENT = re.compile(r"(?i)^\W*(?:and|or)\s+(?:within|in|for|by|which|that|where|if|upon|after|before)\b")
B177_MODAL = re.compile(r"(?i)\b(?:shall|must|may|will|is\s+(?:hereby\s+)?(?:authorized|directed|empowered)|are\s+(?:hereby\s+)?(?:authorized|directed|empowered))\b")
APPLY_B180 = True          # Dec 22 2026 (B180): judgeship counts and court composition ('there shall be nine family court judges')
B180_JUDGES = re.compile(r"(?i)\bthere\s+shall\s+be\s+(?:an?|\w+)\s+(?:additional\s+)?(?:[a-z-]+\s+){0,3}?judges?\b|^\W*(?:\w+\s+)additional\s+judges?\s+of\s+the\b[^.]{0,120}\bshall\s+be\s+(?:elected|appointed)\b")
APPLY_B134 = False  # OFF Dec 18 2026, gold contradicts: "funds appropriated herein shall reimburse 29 percent" payout rules are records (Dec 1 ruling 3); 2021-S6081;          # Dec 22 2026 (B134): an appropriation reimbursement rate ('funds appropriated herein shall reimburse 29 percent of ...')
B134_RATE = re.compile(r"(?i)\bappro[-\s]*priated\s+here[-\s]*in\s+(?:shall|may)\s+(?:also\s+)?(?:be\s+used\s+to\s+)?reim[-\s]*burse\b[^.]{0,60}?\b(?:\d+|up\s+to\s+\d+)\s*(?:percent|per\s*centum)|\breimbursement\s+shall\s+be\s+at\s+the\s+rate\s+of\b")
APPLY_B171 = True          # Dec 22 2026 (B171): a private insurance pool or association is not a government actor
B171_POOL = re.compile(r"(?i)\bproperty\s+insurance\s+underwriting\s+association\b|\bNYPIUA\b|\binsurers'?\s+pool\b|\bjoint\s+underwriting\s+association\b|\bmedical\s+malpractice\s+insurance\s+association\b|\bautomobile\s+insurance\s+plan\b")
APPLY_B183 = False  # OFF Dec 18 2026, judge 2/3: a city pledge power caught;          # Dec 22 2026 (B183): the state's non-impairment pledge to bondholders
B183_PLEDGE = re.compile(r"(?i)\bthe\s+state(?:\s+of\s+new\s+york)?\s+(?:does\s+hereby\s+pledge\b|will\s+not\s+(?:in\s+any\s+way\s+)?(?:limit|alter|impair)\b)")
APPLY_B237 = False  # OFF Dec 18 2026, judge 0/1: a raised penalty is a widened power;          # Dec 22 2026 (B237): a penalty amount sentence whose subject is the penalty or the violator
B237_AMOUNT = re.compile(r"(?i)^\W*(?:the|such|a)\s+(?:civil\s+)?penalt(?:y|ies)\b[^.]{0,80}\bshall\s+be\s+(?:in\s+the\s+amount\s+of|not\s+(?:more|less|to\s+exceed)|an\s+amount|\$|\w+\s+dollars)|^\W*shall\s+be\s+subject\s+to\s+a\s+(?:civil\s+)?penalty\s+of\s+not\s+more\b")
B237_ENFORCE = re.compile(r"(?i)\b(?:recover|brought|action|enforce|collect|assess|impose|levy)")
APPLY_B142 = True          # Dec 22 2026 (B142, Tal Nov 24 ruling): appointee qualifications are not appointment duties
B142_QUAL = re.compile(r"(?i)^\W*(?:(?:such|the|all|each|every|a\s+majority\s+of|at\s+least\s+\w+\s+of)\s+)*(?:appointed\s+)?(?:members?|appointees?|trustees?)\b[^.;]{0,50}?\bshall\s+(?:each\s+)?(?:be\s+(?:a\s+)?(?:residents?|citizens?)\s+of|have\s+(?:demonstrated\s+)?(?:experience|expertise|knowledge|background))")
B142_APPOINT = re.compile(r"(?i)\bappoint|\bdesignat|\bnominat|\belect|\bnamed\b|\brecommend|\bselect")
APPLY_B149 = True          # Dec 22 2026 (B149): an eligibility or certificate-exemption clause whose subject is a private party and which names no government actor
B149_ELIG = re.compile(r"(?i)^\W*(?:(?:for|during)\s+[^,]{0,140},\s*)?(?:(?:any|an?|such|each|only|all)\s+)?(?:[a-z-]+\s+){0,3}?(?:persons?|individuals?|applicants?|employees?|residents?|owners?|taxpayers?|veterans?)\b[^.;]{0,100}?\bshall\s+(?:be\s+eligible\b|be\s+exempt\s+from\s+the\s+requirement|not\s+be\s+required\s+to\s+(?:obtain|hold|have)\s+a\s+(?:certificate|license|permit))")
B149_GOV = re.compile(r"(?i)\b(?:commissioner|department|board|agency|authority|comptroller|superintendent|county|city|town|village|district|state|director|secretary|council|commission|court|governor|legislature)\b")


def fixes_20261222(o, q, text):
    """Dec 22 2026 gates: (rule, reason) when the record is dropped, else None. One switch per gate."""
    if APPLY_B235 and B235_TERMS.search(q) and not B235_NOT.search(q):
        return "instrument_term", "a term or condition of a land conveyance or lease written with the land, lease or conveyance as subject ('such lands shall be used only for park purposes'), not the agency's own act of conveying (B235, criterion 1)"
    if APPLY_B145 and B145_ACTUARY.search(q) and not B145_ACTOR_FIRST.search(q) and (B145_VALUE_SHALL.search(q) or not B145_ANY_MODAL.search(q)):
        return "amount_not_duty", "a retirement value sentence ('shall be amortized ..., as determined by the Actuary'): a computed amount, no actor act (B145, criterion 1)"
    if APPLY_B177 and (B177_CONTINUE.search(q) or (B177_FRAGMENT.search(q) and not B177_MODAL.search(q))):
        return "no_duty_or_power", "a 'shall continue to have jurisdiction' carry-over, or a fragment that starts with 'and' / 'or' and holds no subject and modal of its own (B177, criterion 1)"
    if APPLY_B180 and B180_JUDGES.search(q):
        return "no_duty_or_power", "a judgeship count or court composition ('there shall be nine family court judges'): the court's size, no actor act (B180, criterion 1)"
    if APPLY_B134 and B134_RATE.search(q):
        return "amount_not_duty", "an appropriation reimbursement rate ('funds appropriated herein shall reimburse 29 percent'): an amount, no actor act (B134, criterion 1)"
    if APPLY_B171 and not b157_public_group(o, q) and B171_POOL.search((o.get("actor_raw") or "") + " " + (o.get("agency") or "") + " " + (o.get("agency_full") or "")):
        return "private_actor", "a private insurance pool or association of insurers, not a government actor (B171, criterion 1)"
    if APPLY_B183 and B183_PLEDGE.search(q):
        return "state_pledge", "the State's pledge to bondholders not to limit or alter their rights, an existing-law term that binds no program duty (B183)"
    if APPLY_B237 and B237_AMOUNT.search(q) and not B237_ENFORCE.search(q):
        return "amount_not_duty", "a penalty amount sentence whose subject is the penalty or the violator: an amount, no actor act (B237, criterion 1)"
    if APPLY_B142 and B142_QUAL.search(q) and not B142_APPOINT.search(q):
        return "qualification", "a qualification of appointees ('members shall be residents of'), not an appointment duty (Tal, Nov 24 2026)"
    if APPLY_B149 and B149_ELIG.search(q) and not B149_GOV.search(re.sub(r"(?is)^.*?\bshall\b", "", q, count=1)):
        return "eligibility_condition", "an eligibility or exemption clause whose subject is a private party, with no government actor (B149, criterion 1)"
    if APPLY_B179 and B179_ITEM.search(q) and not re.search(r"(?i)\b(?:shall|must|may)\b|\bby\s+\w+ing\b", q):
        sp = locate_span(q, text)
        lead = list_lead_in(sp, text) if sp else None
        if lead and B179_LEAD.search(re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", lead)).strip()[-220:]) and not B179_LEAD_NOT.search(re.sub(r"\s+", " ", lead)[-120:]):
            return "sub_item_of_parent", "a program purpose or goal listed under a lead that states purposes, goals or objectives ('b. To determine ...'): a goal, not a duty (B179, criterion 1)"
    return None


APPLY_B128 = True          # Dec 23 2026 (B128, criterion 1): 'the commissioner shall not apply any cost of living adjustment' is a prohibition on a government actor, a duty, not an exemption
B128_PROHIB = re.compile(r"^\W*(?:for\s+[^.;]{3,200}?\s+)?(?:the\s+)?(?:commissioners?|superintendent|directors?|department|board|secretary|comptroller|agency|authority|office|council)\b[^.;]{0,40}?\bshall\s+not\s+(?:apply|impose|adopt|approve|grant|allow|charge|collect)\s+(?:any|an?|the)\s+(?!provisions?\b|requirements?\b)", re.I)


def b128_prohibition(q):
    return bool(APPLY_B128 and q and B128_PROHIB.search(q))


APPLY_B39 = True          # Dec 23 2026 (B39, criterion 1): a sentence whose MAIN clause carries its own modal for a government actor ('subject to the approval of X, the authority shall prescribe ...', 'a court shall recognize ...') is never a condition of another record
B39_MODAL_ACTIVE = r"(?:shall|must|may)\s+(?!be\b|not\b)\w+"
B39_ACTOR_SUBJ = r"(?:the\s+|a\s+|an\s+|each\s+|such\s+)?(?:[\w'&-]+\s+){0,7}?[\w'&-]+"
B39_LEAD_COND = re.compile(r"^\W*(?:subject\s+to\b|except\s+(?:as|that)\b|notwithstanding\b)[^;]{1,260}?,\s*(" + B39_ACTOR_SUBJ + r"?)\s+" + B39_MODAL_ACTIVE, re.I)
B39_EXCEPT_THAT = re.compile(r"^\W*except\s+that\s+(" + B39_ACTOR_SUBJ + r")\s+" + B39_MODAL_ACTIVE, re.I)
B39_START_ACTOR = re.compile(r"^\W*(?:the\s+|a\s+|an\s+|each\s+)?((?:[\w'&,-]+\s+){0,8}?[\w'&-]+)\s+" + B39_MODAL_ACTIVE, re.I)
B39_START_MODAL = re.compile(r"^\W*" + B39_MODAL_ACTIVE, re.I)
B39_NOT_ACTOR = re.compile(r"\b(?:moneys?|funds?|tax|taxes|rates?|payments?|amounts?|permits?|licen[sc]es?|exemptions?|bonds?|notes?|contracts?|credits?|orders?|periods?|claims?|vouchers?)\b", re.I)


def b39_main_modal(q):
    """B39: True when the quote's main clause is a government actor's own 'shall / must / may <verb>' and the 'subject to' / 'except' / 'shall be subject to' wording is only a lead-in or an inner clause."""
    if not APPLY_B39 or not q:
        return False
    q1 = re.sub(r"\s+", " ", q)
    if re.match(r"^\W*(?:no\b|provided\b)", q1, re.I):
        return False
    m = B39_LEAD_COND.match(q1) or B39_EXCEPT_THAT.match(q1)
    if m:
        subj = m.group(1) or ""
        return bool(GOV_ACTOR.search(subj)) and not B39_NOT_ACTOR.search(subj)
    m = B39_START_ACTOR.match(q1)
    if m and not re.match(r"^\W*subject\s+to\b", q1, re.I):
        return bool(GOV_ACTOR.search(m.group(1))) and not B39_NOT_ACTOR.search(m.group(1)) and not re.search(r"\b(?:which|that|who)\b", m.group(1), re.I)
    return bool(B39_START_MODAL.match(q1))          # a quote cut at its modal ('shall make regulations as reasonably necessary to require that ...')


APPLY_B206 = False  # OFF Dec 18 2026, judge 0/4: court jurisdiction caps raised [$25,000] {{$50,000}} are widened powers (Nov 12 ruling), the raised-cap keeper missed the bracketed amount;          # Dec 23 2026 (B206, criterion 1; keeper for B57 B143 B192 B200): a cap or duration limit whose sentence has no actor doing anything ('in no event shall the amount exceed', 'shall not exceed N years', 'shall not be in effect for a period longer than', a court's jurisdictional ceiling) is a term of the cap, not a record. Kept: a cap on what an official may do (a power), issuance and bond caps (CAP_RE, DEBT_WORDS), a cap raised or lowered by this act
B206_MODAL = re.compile(r"\b(?:shall|must|may|is\s+authorized|are\s+authorized|is\s+required|are\s+required|is\s+directed)\b", re.I)
B206_CAP = re.compile(
    r"\bin\s+no\s+event\s+(?:shall|may)\b[^.;]{0,100}?\b(?:exceed|be\s+(?:more|greater|longer)\s+than|be\s+in\s+excess\s+of)\b"
    r"|\b(?:shall|may|must)\s+not\s+exceed\b[^.;]{0,50}?\b(?:years?|months?|days?|weeks?)\b"
    r"|\b(?:shall|may)\s+not\s+(?:be|remain|continue)\s+in\s+(?:effect|force)\s+for\s+(?:a\s+period\s+)?(?:longer|more|greater)\s+than\b"
    r"|\bjurisdiction\b[^.;]{0,120}?\b(?:shall|may)\s+not\s+exceed\b"
    r"|\b(?:shall|may)\s+not\s+exceed\b[^.;]{0,60}?(?:\$|dollars|percent|per\s*cent)", re.I)
B206_ACTOR_END = re.compile(r"\b(?:court|judges?|commissioners?|department|board|council|governor|comptroller|superintendent|agency|authority|legislature|legislative\s+body|county|city|town|village|district|director|secretary|commission|office|officer|mayor|supervisor|assessor|treasurer|clerk|corporation|trustees?|state)\s*$", re.I)
B206_AMOUNT_SUBJ = re.compile(r"^\W*(?:provided\W+(?:further\s+|however\s+)?that\s+)?(?:the\s+)?(?:total|aggregate|maximum|amount|sum|number|percentage|rate|fee|penalty|payments?|term|period|duration|[\w'-]+\s+(?:rate|fee|payments?|term|period|amount|credit|abatement|exemption))\b", re.I)


def b206_cap(q, sent=None):
    """B206: True when q is a pure cap or duration limit that binds no actor (see APPLY_B206)."""
    if not APPLY_B206 or not q:
        return False
    q1 = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", q))
    m = B206_CAP.search(q1)
    if not m or CAP_RE.search(q1) or DEBT_WORDS.search(q1) or B52_CAP.search(q1):
        return False
    pre, post = q1[:m.start()], q1[m.end():]
    if B206_MODAL.search(pre) or B206_MODAL.search(post):
        return False          # another clause with its own modal: an actor acts
    if re.search(r"(?:\$|dollars|percent|per\s*cent)$", m.group(0), re.I) and not re.search(r"\bin\s+no\s+event\b|\bjurisdiction\b", m.group(0), re.I) and not B206_AMOUNT_SUBJ.match(pre + " x"):
        return False          # a bare money cap needs an amount-type subject
    if B206_ACTOR_END.search(re.sub(r"[\s,]+$", "", pre)) and not re.search(r"\bjurisdiction\b", m.group(0), re.I):
        return False          # 'the court shall not exceed ...': a limit on what an official may do is a power
    if sent and re.search(r"\[[^\[\]]*(?:\d|hundred|thousand|million|percent|year|month|day|week)[^\[\]]*\]", re.sub(r"\{\{.*?\}\}", "", sent, flags=re.S), re.I):
        return False          # this act changes the number: a widened cap is a power (Nov 12 2026 ruling)
    return True


B206_JUR_ITEM = re.compile(r"\b(?:does|do)\s+not\s+exceed\s+(?:the\s+sum\s+of\s+)?\$\s*[\d,]+", re.I)


def fixes_20261223(o, q, text):
    """Dec 23 2026 gates: (rule, reason) when the record is dropped, else None."""
    if APPLY_B206 and B206_JUR_ITEM.search(q or "") and not B206_MODAL.search(q):          # a court-jurisdiction list item ('an action ... where the price does not exceed $50,000;'): the ceiling of the court's jurisdiction, no modal of its own
        sp0 = locate_span(q, text)
        lead0 = item_lead_full(sp0, text) if sp0 else None
        if lead0 and re.search(r"\bjurisdiction\b", lead0[-300:], re.I):
            return "cap_not_duty", "a court's jurisdictional ceiling listed as an item under a jurisdiction lead ('where the agreed price does not exceed $50,000'): a term of the court's jurisdiction, no actor acts (B206, criterion 1)"
    if APPLY_B206 and B206_CAP.search(q or ""):
        sent = None
        sp = locate_span(q, text)
        if sp:
            sent = context_sentence(sp, text)[0]
        if b206_cap(q, sent):
            return "cap_not_duty", "a cap or duration limit ('in no event shall the amount exceed', 'shall not exceed N years', 'shall not be in effect for a period longer than'): a term of the cap, binds no actor (B206, criterion 1)"
    return None



# ---- Dec 25 2026 gates (audit nights 20261218 A and B): N1 N2 N3 N4 N5; criteria.md criterion 1, Tal's Dec 1 ruling 5 (widened Dec 14), the Dec 14 ruling X-12 and the Nov 12 kind ruling; each switch is its own ----
APPLY_N1225_1 = True          # N1 (successor to the OFF B235, which a judge failed 2/3): a sentence whose subject is the land, conveyance, deed or property and that names no government actor as the one who must act; a sentence that widens a permitted use (extends_existing) stays
APPLY_N1225_2 = False  # OFF Dec 18 2026, judge 1/5: "shall not transfer ... unless application" is a prohibition on the conveying agency, a duty;          # N2: a condition of a land transfer stored as its own record, when the same law keeps the conveyance power
APPLY_N1225_3 = True          # N3: a content item of a guidebook, report, notice or program whose own modal belongs to a non-government subject, under a content lead whose parent duty is stored (Dec 1 ruling 5, widened Dec 14)
APPLY_N1225_4 = True          # N4 [X-12]: a reprinted sentence whose only new matter is a renamed office or a conforming reword that keeps its modal (a change of holder stays)
APPLY_N1225_5 = False  # OFF Dec 18 2026, judge 0/2: "all new officers shall receive training" is a duty of the academy;          # N5: 'All new officers shall receive such training': the trainee is the subject, not the academy that delivers it
N1225_LANDW = r"(?:lands?|real\s+property|property|premises|parcels?|easements?|conveyances?|deeds?)"
N1225_SUBJ = re.compile(r"(?i)^\W*(?:(?:any|all|the|such|this|that|said|aforesaid)\s+)?(?:[a-z-]+\s+){0,3}?\b" + N1225_LANDW + r"\b(?:[^.;]{0,100}?\b(?:conveyed|transferred|described|leased|authorized|granted|received|made)\b[^.;]{0,100}?)?\s+shall\s+(?:only\s+|also\s+|immediately\s+)?(?:be\s+(?:used|subject|conditioned|restricted|limited|void)|not\s+be\s+(?:sold|used|transferred|leased|conveyed|assigned)|revert|contain|include|vest)\b")
N1225_NOT = re.compile(r"(?i)\bproceeds\b|\brevenues?\b")
N1225_ACTOR_AFTER = re.compile(r"(?i)\b(?:department|commissioner|office|board|commission|authority|agency|comptroller|county|city|town|village|state|attorney\s+general|governor|director|council)\b[^.;]{0,60}?\b(?:shall|must|may)\b")
N1225_AGENT = re.compile(r"(?i)\b(?:used|maintained|operated|managed|developed|improved|retained)(?:\s+(?:and|or)\s+\w+)?\s+by\s+(?:the\s+)?(?:town|county|city|village|state|district|authority|department|school|fire|office|board)\b")
N1225_LAND_ACT = re.compile(r"(?i)\bconvey|\btransfer\b|\bgrant\b[^.]{0,40}\blands?\b|\bsell\b")
N2_UNLESS = re.compile(r"(?i)\bshall\s+not\s+(?:transfer|convey|sell|lease|dispose\s+of)\b[^.;]{0,120}?\b(?:lands?|property|premises|parcels?)\b[^.;]{0,120}?\bunless\b|\bshall\s+not\s+(?:transfer|convey|sell|lease)\b[^.;]{0,60}\bunless\s+(?:an?\s+)?application\b")
N2_SURVEY = re.compile(r"(?i)\b(?:may|shall)\s+submit\s+to\b[^.;]{0,120}?\b(?:survey|description)\b[^.;]{0,80}?\b(?:lands?|property|premises)\b[^.;]{0,40}?\bto\s+be\s+(?:conveyed|transferred)\b")
N2_PROVISO = re.compile(r"(?i)^\W*provided,?\s+(?:however,?\s+)?that\b[^.;]{0,200}?\b(?:conveyance|transfer|lands?|property)\b")
N2_PARENT = re.compile(r"(?i)\b(?:is|are)\s+hereby\s+authorized(?:\s+and\s+directed)?\s+to\s+(?:sell|convey|transfer|grant|lease)\b|\b(?:may|shall)\s+(?:sell|convey|transfer|lease|grant)\b|\bconveyance\s+of\b[^.]{0,80}\bis\s+hereby\s+authorized\b")
N3_LEAD = re.compile(r"(?i)\b(?:shall|must)\s+(?:also\s+)?(?:,\s*)?(?:at\s+a\s+minimum,?\s+)?(?:include|contain|set\s+forth|describe|provide)\b[^:]{0,120}:\s*(?:\}\})?\s*$")
N3_PARENT = re.compile(r"(?i)(?:\b(?:shall|must)\s+(?:[\w,'-]+\s+){0,6}?|^\W*)(?:develop|prepare|publish|issue|create|produce|post|establish|update|make|maintain)\b[^.]{0,160}?\b(?:guide(?:book)?|handbook|manual|report|notice|program|brochure|website|plan|study|statement|pamphlet|document|materials?)s?\b")
N3_REL = re.compile(r"(?i)\b(?:which|that|in\s+which|by\s+which|whereby|how|where|whether)\b")
N3_BODY = re.compile(r"(?i)\b(?:jails?|prisons?|facilit(?:y|ies)|municipalit(?:y|ies)|localit(?:y|ies)|monitor|committee|trustees?|corporation|bank|fund|inspector|marshal|sheriff|registrar|examiner)s?\b")
N3_MODAL = re.compile(r"(?i)\b(?:shall|must|may)\b")
N4_BARE = re.compile(r"(?i)^(?:the\s+)?(?:department|division|bureau|agency|office)$")
N4_NAMED = re.compile(r"(?i)^(?:the\s+)?(?:office|department|division|bureau|agency|commission)\s+of\s+[\w,&' -]{3,70}$")
N4_BAD = re.compile(r"\d|\b(?:within|until|before|after|annually|january|february|march|april|june|july|august|september|october|november|december)\b", re.I)
N5_SUBJ = re.compile(r"(?i)^\W*(?:all|any|each|every)\s+(?:new(?:ly\s+\w+)?\s+)?(?:(?:police|peace|correction|corrections)\s+)?(?:officers?|recruits?|trainees?|employees?|members?|students?|applicants?|candidates?|inspectors?|investigators?)\s+shall\s+(?:receive|complete|undergo|attend|be\s+trained|be\s+required\s+to\s+(?:complete|attend|receive))\b[^.]{0,80}?\b(?:training|instruction|course|curriculum|education)\b")


def n1225_1(o, q, text):
    """N1: the subject is the land / conveyance / deed / property; no government actor must act; a widened use stays."""
    if o.get("extends_existing") is True or N1225_NOT.search(q):
        return False
    m = N1225_SUBJ.search(q)
    if not m or not N1225_LAND_ACT.search(text or ""):
        return False
    lw = re.search(r"(?i)\b" + N1225_LANDW + r"\b", q)
    if lw and GOV_ACTOR.search(q[:lw.start()]):
        return False
    return not N1225_ACTOR_AFTER.search(q[m.end():]) and not N1225_AGENT.search(q)


def n1225_2(o, q, text):
    """N2: a condition of a land transfer, when another stored record of the law is the conveyance power."""
    if not (N2_UNLESS.search(q) or N2_SURVEY.search(q) or (N2_PROVISO.search(q) and N1225_LAND_ACT.search(q))):
        return False
    return any(pq and pq != q and not re.search(r"(?i)\bshall\s+not\b", pq) and N2_PARENT.search(pq) for pq in B163_CTX["quotes"])


def n1225_3(o, q, text, span):
    """N3: a list item whose first modal belongs to a non-government subject, under a content lead whose own duty is stored."""
    if not span:
        return False
    lead = item_lead_full(span, text)
    if not lead:
        return False
    ln = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", lead)).strip()
    if not N3_LEAD.search(ln[-400:]) or re.search(r"(?i)\bmay\b", ln[-400:]):
        return False
    qq = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", q)).strip()
    qq = re.sub(r"^\W*(?:\(?[a-zA-Z0-9]{1,4}[.)]\s+)?", "", qq)
    mm = N3_MODAL.search(qq)
    if not mm or mm.group(0).lower() != "may" or IMPERATIVE_ITEM.match(qq) or INFINITIVE_ITEM.match(qq) or re.match(r"(?i)^\W*(?:in\s+)?\w+ing\b", qq):
        return False          # only an item whose own modal is 'may' (the parties' or the documents' may), never a gerund action item
    pre = qq[:mm.start()]
    cut = [x.end() for x in N3_REL.finditer(pre)]
    clause = pre[cut[-1]:] if cut else pre
    if not cut or GOV_ACTOR.search(re.sub(r"\b\w+-\w+\b", " ", pre)) or N3_BODY.search(pre):
        return False          # no relative break before the modal, or a government subject: the item is a clause of its own
    parent = b163_lead_stored(lead, B163_CTX["quotes"]) or any(N3_PARENT.search(re.sub(r"\{\{|\}\}", "", pq or "")) for pq in B163_CTX["quotes"])
    return bool(parent)


def n1225_4(o, q, sent):
    """N4: every braced block pairs with a bracketed deletion and is a renamed office or a reword that keeps the same modal; no holder change."""
    n = sent.count("{{")
    pairs = list(NAME_SWAP_PAIR.finditer(sent))
    if not n or len(pairs) != n or b110_keep(q):
        return False
    outside = re.sub(r"\{\{.*?\}\}|\[[^\[\]]*\]", " ", sent, flags=re.S)
    for m in pairs:
        old, new = (re.sub(r"^\W+|\W+$", "", x) for x in m.groups())
        if N4_BAD.search(old + " " + new):
            return False
        if N4_BARE.match(old) and N4_NAMED.match(new):
            continue
        mo, mn = N3_MODAL.search(old), N3_MODAL.search(new)
        if mo and mn and mo.group(0).lower() == mn.group(0).lower() and N3_MODAL.search(outside) and not GOV_ACTOR.search(old + " " + new):
            continue
        return False
    return True


def fixes_20261225(o, q, text, has_markers):
    """Dec 25 2026 gates N1-N5: (rule, reason) when the record is dropped, else None. One switch per gate."""
    q = q or ""
    if APPLY_N1225_1 and n1225_1(o, q, text):
        return "instrument_term", "a term of a land conveyance written with the land, conveyance, deed or property as subject ('The land shall be used exclusively ...', 'This property shall not be transferred ...'), no government actor must act (N1, criterion 1)"
    if APPLY_N1225_2 and n1225_2(o, q, text):
        return "condition_of_other_record", "a condition of a land transfer ('shall not transfer ... unless application is made'); the conveyance power itself is stored for the law (N2, criterion 1)"
    if APPLY_N1225_5 and N5_SUBJ.search(q):
        return "no_duty_or_power", "'All new officers shall receive such training': the trainee is the subject, the duty of the academy or council is recorded elsewhere (N5, criterion 1)"
    if APPLY_N1225_3 or APPLY_N1225_4:
        span = locate_span(q, text)
        if APPLY_N1225_3 and n1225_3(o, q, text, span):
            return "sub_item_of_parent", "a content item of a guidebook, report, notice or program whose own modal belongs to the parties or documents it describes; part of the parent record (Tal ruling 5, widened Dec 14 2026; N3)"
        if APPLY_N1225_4 and span and has_markers and n1225_4(o, q, context_sentence(span, text)[0]):
            return "reprinted_term_swap", "the sentence is existing text; the only new matter is a renamed office or a conforming reword that keeps its modal (Tal, Dec 14 2026, X-12; N4)"
    return None


# Dec 28 2026: nine rulings Tal approved on Dec 17 2026 (criteria.md, "Rulings (Tal, Dec 17 2026"); one switch per rule
APPLY_B31 = True          # B31: a designation or approval with no modal ('any other person or entity designated or approved pursuant to regulations') is no record unless the sentence gives the body an action (criterion 1)
APPLY_B71 = True          # B71: a composition sentence ('The members appointed shall include') is kept only when it names who appoints (Nov 24 2026 ruling)
APPLY_B118 = True         # B118: a moratorium extension is a duty not to issue, never a power (criterion 4)
APPLY_B138 = True         # B138: 'An employer may not:' prohibitions bind a generic, possibly private employer; record only a named government employer (criterion 1)
APPLY_B157 = True         # B157: a public group self-insurer (a group of public entities) is a government actor; only private pools drop as private_actor (B171 stays)
APPLY_B166 = True         # B166: a statutory college of Cornell named as the actor is that college's record, not the Department of Agriculture and Markets (criterion 3)
APPLY_B196 = True         # B196: the unchanged old holder next to a braced co-holder is reprinted text (X-12); N5 widened to comma lists and longer blocks
APPLY_B244 = True         # B244: 'shall be assigned to the appropriate bargaining unit' with no named body that assigns is a passive clause (criterion 3)
APPLY_B249 = True         # B249: 'shall provide and maintain' is a standing duty: ongoing, deadline none (matches APPLY_ONGOING_LEAD)
B31_MODAL = re.compile(r"\b(?:shall|must|may|can|will|authorizes?|authorized|directs?|directed|requires?|required|empowers?|empowered)\b", re.I)
B31_DESIG = re.compile(r"\b(?:is|are)\s+(?:hereby\s+)?(?:designated|approved|recognized)\s+(?:as|to)\b|\b(?:is|are)\s+hereby\s+(?:designated|approved)\b|\b(?:person|persons|entity|entities|categor(?:y|ies))\s+designated\s+or\s+approved\b", re.I)
B71_COMP = re.compile(r"^\W*(?:\(?\w{1,3}[.)]\s*)?(?:(?:the|such|all|these)\s+)?(?:(?:appointed|ex-?officio|additional|other|voting)\s+)?(?:members?|membership)\b(?:\s+(?:of|on|to)\s+(?:the\s+)?[\w\s,-]{1,50}?)?\s+(?:appointed\s+)?(?:shall|must)\s+(?:include|consist|comprise|be\s+composed|be\s+comprised)\b", re.I)
B71_OFFICIALS = re.compile(r"\bex[\s-]*officio\b|\b(?:include|consist\s+of|composed\s+of|comprised\s+of)\s+(?:of\s+)?(?:the\s+)?(?:commissioners?|directors?|secretary|secretaries|comptroller|attorney\s+general|chairs?|superintendent|president|speaker|governor|mayor|heads?)\b", re.I)
B71_APPOINTER = re.compile(r"\b(?:appointed|designated|selected|nominated|chosen|named|elected)\s+by\b|\bshall\s+(?:appoint|designate|select|nominate)\b|\bappoint(?:s|ed)?\s+(?:one|two|three|four|five|six|seven|eight|nine|ten|\d)", re.I)
B118_SUNSET_Q = re.compile(r"\b(?:remain\s+in\s+full\s+force\s+and\s+effect|shall\s+expire|expires?|until\s+(?:\w+\s+){1,3}\d{1,2},?\s+\d{4}|until\s+[A-Z][a-z]+\s+\d{1,2},?\s+\d{4})", re.I)
B138_EMPLOYER = re.compile(r"\bit\s+shall\s+be\s+unlawful\s+for\s+(?:any|an)\s+employer\b|\b(?:an?|any|no)\s+employer\s+(?:may|shall)\s+not\b|\bno\s+employer\s+shall\b", re.I)
B138_PUBLIC = re.compile(r"\b(?:public|state|municipal|county|city|local)\s+employers?\b|\b(?:department|agency|authority|commission|board|district)\s+(?:may|shall)\s+not\b", re.I)
B157_PUBLIC_GROUP = re.compile(r"\bpublic\s+group\s+self-?insurers?\b", re.I)
B166_COLLEGE = re.compile(r"\bcollege\s+of\s+(agriculture\s+and\s+life\s+sciences?|veterinary\s+medicine|human\s+ecology)\b", re.I)
B244_ASSIGN = re.compile(r"\bshall\s+be\s+assigned\s+to\s+(?:the\s+)?appropriate\s+(?:collective\s+)?bargaining\s+unit\b", re.I)
B244_ACTOR = re.compile(r"\b(?:board|commission|commissioner|director|department|office|agency|authority|council|comptroller|employer)\b[^.;]{0,60}\bshall\s+assign\b|\bassigned\s+to\s+(?:the\s+)?appropriate\s+(?:collective\s+)?bargaining\s+unit\s+by\b", re.I)
B249_PROVIDE = re.compile(r"\b(?:shall|must)\s+(?:\w+\s+){0,2}?(?:provide|furnish|establish|operate|install)(?:\s*,\s*(?:and\s+)?|\s+and\s+)(?:\w+\s+){0,2}?maintain\b|\b(?:shall|must)\s+(?:\w+\s+){0,2}?maintain\s+and\s+(?:provide|operate|make\s+available)\b", re.I)


def _b_plain(q):
    return re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", q or ""))


def b31_designation(q):
    plain = _b_plain(q)
    return bool(APPLY_B31 and B31_DESIG.search(plain) and not B31_MODAL.search(plain))


def b71_composition(q):
    plain = _b_plain(q)
    return bool(APPLY_B71 and B71_COMP.search(plain) and not B71_APPOINTER.search(plain) and not B71_OFFICIALS.search(plain) and not b110_keep(q) and not b159_keep(q))


def b118_moratorium(quote, sp, text):
    """B118: a sunset sentence whose amended chapter is 'relating to moratoriums ...' extends a moratorium: a duty not to issue."""
    if not (APPLY_B118 and sp and quote and B118_SUNSET_Q.search(quote)):
        return False
    return bool(re.search(r"moratori", text[max(0, sp[0] - 1500):sp[0]], re.I))


B138_GOV = re.compile(r"\b(?:state|county|counties|city|cities|town|village|district|authority|authorities|department|commission|board|public|municipal\w*|government\w*|political\s+subdivision|school|agency|agencies|commissioner|office|bureau|council|comptroller|municipalit\w+)\b", re.I)


def b138_employer(o, q, sp, text):
    """B138: the quote or the lead-in above it is a generic employer prohibition ('An employer may not:') and the record's actor names no government body
    (actor_raw has no government word and the agency is Unspecified); a record whose actor is a named government employer stays."""
    if not APPLY_B138:
        return False
    if B138_GOV.search(o.get("actor_raw") or "") or o.get("agency") not in (None, "", "Unspecified"):
        return False
    plain = _b_plain(q)
    lead = ""
    if sp:
        ld = list_lead_in(sp, text)
        lead = _b_plain(ld)[-300:] if ld else ""
    return any(B138_EMPLOYER.search(s) for s in (plain, lead)) and not (B138_PUBLIC.search(plain) or B138_PUBLIC.search(lead))


def b157_public_group(o, q):
    if not re.search(r"\b(?:shall|may|must)\b", q or "", re.I) or re.search(r"\bmay\b[^.;]{0,40}\bno\s+more\s+than\b", q or "", re.I):          # narrowed Dec 18 2026 after the blind judge (5/7): a term with no modal, or a cap on the group's own power, is not a record
        return False
    return bool(APPLY_B157 and B157_PUBLIC_GROUP.search(_b_plain(q) + " " + (o.get("actor_raw") or "")) and not re.search(r"\bprivate\b", q or "", re.I))


def b166_college(o):
    """B166: (agency, agency_full) when a Cornell statutory college is the actor but the record sits under DAM, else None."""
    if not (APPLY_B166 and o.get("agency") == "DAM"):
        return None
    m = B166_COLLEGE.search(o.get("actor_raw") or "")
    if not m or re.search(r"department\s+of\s+agriculture", o.get("actor_raw") or "", re.I):
        return None
    words = [w if w in ("and", "of") else w.capitalize() for w in m.group(1).lower().split()]
    if words[-1] == "Science":
        words[-1] = "Sciences"
    return "New York State College of " + " ".join(words)


B196_GOV = re.compile(r"\b(?:board|commission|commissioner|department|office|bureau|council|authority|agency|county|city|town|village|district|committee|division|director|comptroller|attorney general|governor|court|superintendent|secretary|corporation|trustees?)\b", re.I)


def b196_old_holder(o, span, text):
    """B196: 'the department {{, the office and the board}} shall ...': the braces only add co-holders ahead of the modal and the record's actor is the
    unchanged old holder. Widens N5 (one 'and/or X' block right after the actor) to comma lists and blocks up to 120 characters."""
    if not (APPLY_B196 and span):
        return False
    sent = context_sentence(span, text)[0]
    blocks = list(re.finditer(r"\{\{(.*?)\}\}", sent, re.S))
    mm = re.search(r"\b(?:shall|must|may)\b", sent)
    if not blocks or not mm or not all(re.match(r"^\s*,?\s*(?:and|or)\s+(?:the\s+)?[A-Za-z' ,-]{3,120}$", b.group(1)) and b.end() <= mm.start() for b in blocks):
        return False
    actor = re.sub(r"^(?:the|a|an|such|each|any)\s+", "", (o.get("actor_raw") or "").strip().lower())
    if len(actor) < 4 or not B196_GOV.search(actor) or not all(B196_GOV.search(b.group(1)) for b in blocks):
        return False
    outside = re.sub(r"\{\{.*?\}\}", " ", sent, flags=re.S).lower()
    return actor in outside and not any(actor in b.group(1).lower() for b in blocks) and bool(re.search(re.escape(actor) + r"\s*\{\{\s*,?\s*(?:and|or)\s", sent, re.I))


def b244_assign(q):
    plain = _b_plain(q)
    return bool(APPLY_B244 and B244_ASSIGN.search(plain) and not B244_ACTOR.search(plain))


def b249_standing(o, quote):
    """B249: 'shall provide and maintain' is a standing duty; True when the record still reads one-time or on_effective_date with no date."""
    if not (APPLY_B249 and quote and B249_PROVIDE.search(_b_plain(quote))) or CAP_RE.search(quote):
        return False
    return bool(o.get("deadline_kind") in (None, "none", "on_effective_date") and not o.get("deadline_date") and (o.get("recurrence") in (None, "one-time") or o.get("deadline_kind") == "on_effective_date"))


def fixes_20261228(o, q, text, span=None):
    """Dec 28 2026 gates B31 B71 B138 B244 B196: (rule, reason) when the record is dropped, else None. One switch per gate."""
    q = q or ""
    if b31_designation(q):
        return "designation_no_modal", "a designation or approval with no modal verb ('designated or approved pursuant to regulations'): no concrete duty or power (B31, Tal, Dec 17 2026, criterion 1)"
    if b71_composition(q):
        return "composition_no_appointer", "a composition sentence ('the members shall include') that names no appointer (B71, Tal, Dec 17 2026)"
    if APPLY_B138 or APPLY_B196:
        sp = span if span is not None else locate_span(q, text)
        if b138_employer(o, q, sp, text):
            return "private_employer_prohibition", "a prohibition on 'an employer' that names no government employer; a private employer's duty is no record (B138, Tal, Dec 17 2026, criterion 1)"
        if b196_old_holder(o, sp, text):
            return "reprinted_old_holder", "the actor stood in the sentence before the amendment; the braces only add co-holders, whose own records carry the new matter (B196, X-12)"
    if b244_assign(q):
        return "passive_no_actor", "'shall be assigned to the appropriate bargaining unit' with no named body that assigns (B244, Tal, Dec 17 2026, criterion 3)"
    return None



def gate_record(o, text, has_markers):
    """Returns (rule, reason) when the record must be dropped, else None. Rules 1-3 of phase 3b."""
    if not o.get("quote_verified"):
        return "unverified_quote", "quote not found in the law text"
    q = o.get("quote") or ""
    B110_CTX["text"] = text
    if b161_fund_establishment(q):          # B161, Tal ruling 3 (Dec 1 2026)
        return "fund_establishment", "a sentence that only creates a fund in the custody of named officials; how the money is paid, deposited or used is recorded separately (Tal, Dec 1 2026)"
    _b239 = b239_content_of_parent(q)          # B239 (Dec 14 2026, Tal ruling 5 widened)
    if _b239:
        return "content_of_parent", "a sentence that only lists the contents of a " + _b239[0] + " whose own duty is stored; one record for the parent, not one per content sentence (Tal ruling 5, Dec 14 2026)"
    if APPLY_B158 and ((B158_SUBJECT.search(q) and B158_COI.search(q)) or (B158_SUBJ2.search(q) and B158_COI2.search(q))):          # B158, Tal ruling 7 (Dec 1 2026); second pattern Dec 2 2026 (code-of-ethics standards)
        return "ethics_rule_individual", "a conflict-of-interest rule binding individual employees or members, not a duty of the body (Tal, Dec 1 2026)"
    if APPLY_B191 and B191_ELIG.search(q) and not B191_GRANT.search(q) and B191_COND.search(q):          # B191 (Dec 4 2026)
        return "eligibility_condition", "an eligibility condition for a benefit or license ('who served on active duty', 'dies from a qualifying condition'), binding no government body (Tal ruling 6, Dec 1 2026)"
    if APPLY_B151 and B151_RATE_ROW.search(q) and not B151_VERB.search(q):          # B151: a pension interest-rate table row binds no actor
        return "rate_table_row", "a row of a retirement-system rate table (system, rate, period) with no verb; the actuary's duty is recorded elsewhere"
    if APPLY_B241 and b241_study_topic(q, text):          # B241 (Dec 15 2026), Tal ruling 5: 'Such study shall: 1. Determine ...; 2. Assess ...'
        return "sub_item_of_parent", "a topic of a study listed under 'such study shall:' (Tal ruling 5): the study is one record"
    if b291_vacancy(q, o.get("actor_raw")):
        return "board_procedure", "a vacancy clause with no deadline is board procedure, not a duty (Tal, Dec 13 2026, X-10; B291)"
    if APPLY_X10 and x10_board_procedure(q):          # X-10, Tal ruling Dec 13 2026 (cross-tracker ledger)
        return "board_procedure", "board procedure (vacancy filled in the same manner, members choosing their own chair, tenure), not a duty of the body; a vacancy with its own deadline stays a duty (Tal, Dec 13 2026, X-10)"
    if APPLY_B231 and (B231_SAVINGS.search(q) or B231_PRESERVED.search(q)) and B231_LABOR.search(q):          # B231, Tal ruling Dec 12 2026
        return "savings_clause_labor", "a savings clause protecting existing employees' rights, benefits or status ('shall not alter the rights or benefits'), binding no government body to act (Tal, Dec 12 2026)"
    _f22 = fixes_20261222(o, q, text)          # Dec 22 2026 gates B235 B179 B145 B177 B180 B134 B171 B183 B237 B142 B149
    if _f22:
        return _f22
    _f23 = fixes_20261223(o, q, text)          # Dec 23 2026 gate B206
    if _f23:
        return _f23
    _f25 = fixes_20261225(o, q, text, has_markers)          # Dec 25 2026 gates N1-N5
    if _f25:
        return _f25
    _f28 = fixes_20261228(o, q, text)          # Dec 28 2026 gates B31 B71 B138 B196 B244
    if _f28:
        return _f28
    if APPLY_P5 and (SAVINGS_CLAUSE.search(q) or (APPLY_AE3 and AE3_NOTHING_PRECLUDE.search(q) and not (APPLY_N0103_4 and N0103_4_OFFICER.search(q)))):
        return "savings_clause", "a savings clause ('nothing in this section shall be construed to ...'): it limits the reach of the law and binds no actor"
    if APPLY_AE2 and consultee_only(o, text):
        return "consultee_only", "the body appears in the sentence only as a consultee ('in consultation with X'); the body that acts carries the record"
    if b52_cap(q) and (o.get("actor_raw") or "").strip():          # B52: a cap on a named holder's power is a record (no modal, a list item or not)
        return None
    if APPLY_D7 and QUALIFICATION.search(q) and not b110_keep(q) and not b159_keep(q):
        return "qualification", "a qualification of an officer ('shall be a resident of', 'shall be at least N years of age'), not a duty or power"
    if APPLY_D6 and not b157_public_group(o, q) and d6_private(o, q):
        return "private_actor", "the sentence subject is a private party; the government body appears only inside an approval phrase, or the actor is an indefinite 'an applicant'"
    if APPLY_P2 and not b157_public_group(o, q) and private_actor_record(o, q, text):
        return "private_actor", "the acting party is a private body or person and the quote names no government actor before the modal"
    if APPLY_B47 and b47_approval_only(q, text):          # B47: an inserted 'subject to the approval of X' narrows the power
        return "approval_narrows", "the only new matter is 'subject to the approval of ...': it narrows an existing power, so it is neither a record nor an extension"
    ac2_keep = earlier_chapter_sunset(q, text)
    if ac2_keep and sunset_shortened(q, text):
        return "sunset_shortened", "an amendment that moves an earlier chapter's sunset to an earlier date: it shortens the authority, so no record is created"
    if BDC_NOTIFY.search(q) and not ac2_keep:
        return "act_clause_boilerplate", "act-clause notice to the legislative bill drafting commission, a publishing courtesy that binds no program"
    if REVIEWED_AS_IF.search(q):
        return "reviewed_as_if_condition", "'shall be reviewed as if it had been received on or before ...' is a condition of the accept-late-application power, not a duty of its own"
    if CONDITION_PRECEDENT.search(q) or (APPLY_M36 and CONDITION_PRECEDENT_M36.search(q)):
        return "condition_precedent", "an implementation precondition ('shall not be implemented until X shall have delivered ...'): a condition on another provision, not a duty of the certifying officials"
    if APPLY_B30 and SECTION_SUNSET.match(q) and not ac2_keep:
        return "section_sunset", "a proviso that one section of the act expires on a date; the sunset is computed with the effective dates and binds no actor"
    if APPLY_R1 and R1_PLEDGE.search(q):
        return "state_pledge", "the text of a State pledge or covenant to bond holders ('the state will not take any action'), an existing-law term that binds no program duty"
    if APPLY_R2 and R2_SUNSET.search(q) and not ac2_keep:
        return "section_sunset", "a proviso that sections of the act expire on a date; the sunset is computed with the effective dates and binds no actor"
    if APPLY_R3 and not R3_MODAL.search(q):
        return "no_modal_fragment", "a list-item fragment with no modal verb (an eligibility or recipient list), stating no duty or power"
    if APPLY_R4 and R4_FORM.search(q):
        return "contract_form_condition", "an approval condition, contract-form requirement or applicant procedure, a term of the instrument or claim, not an actor duty"
    if APPLY_S1 and S1_PROVISO_ORDER.search(q):
        return "sub_item_of_parent", "a proviso content sub-item of the court order ('such order may: (A) include ...'), part of the order's own record"
    if APPLY_S2 and S2_NO_REFUND.search(q):
        return "benefit_entitlement", "limits one member's retirement benefit ('no contributions ... shall be returned to her'); sets no action for the system"
    if APPLY_S3 and S3_CONDITION.search(q):
        return "condition_of_other_record", "a condition or claim procedure attached to another record (bonus payment eligibility, prior approval of a contract, a reimbursement claim)"
    if APPLY_T1 and T1_SUCH_REGS.search(q):
        return "sub_item_of_parent", "a content item of the regulations the superintendent is already directed to promulgate ('such regulations shall include a requirement'), part of that record"
    if APPLY_T2 and T2_USE_DEVICES.search(q):
        return "condition_of_other_record", "a condition on who may possess and use the devices ('shall use, maintain and dispose of such devices pursuant to regulations'), attached to the authorization record"
    if APPLY_T3 and T3_SUNSET.search(q) and not ac2_keep:
        return "section_sunset", "a sunset proviso (a section or the act expires on a date); computed with the effective dates and binds no actor"
    if APPLY_T4 and T4_CONTINUE_APPLY.search(q):
        return "act_clause_boilerplate", "an act-clause saying the amendments continue to apply to commitments in force on a date, a transition term that binds no actor"
    if APPLY_Y1 and U1_FORCE_UNTIL.search(q):
        return "benefit_window", "an availability or expiry window for a law's own provisions ('shall remain in full force and effect until a date'); the F1 sunset bypass let these past the N2 gate"
    if APPLY_Y2 and U2_AID_PROVIDED.search(q):
        return "amount_not_duty", "a State aid formula term ('aid shall be provided on approved expenses'): an entitlement no actor carries out"
    if APPLY_Y3 and U3_WHICH_APPROVED.search(q):
        return "condition_of_other_record", "an approval clause attached to another record ('which plan shall be approved by the commissioner pursuant to regulations')"
    if APPLY_Y4 and U4_SERVICE_BAR.search(q):
        return "no_duty_or_power", "a bar on an individual trustee serving in a role (qualification of an officer), not a duty or power of the board"
    if APPLY_Z2 and Z2_AUDIT_WARRANT.search(q):
        return "amount_not_duty", "the standard payment mechanics of an appropriation ('on the audit and warrant of the state comptroller on vouchers certified or approved by'): no new duty of the comptroller"
    if APPLY_Z3 and Z3_SET_AT.search(q):
        return "condition_of_other_record", "a proviso that fixes an amount for another provision ('the maximum rent shall be set at ...'), not a duty or power of its own"
    if APPLY_Z4 and Z4_RESPONSIBILITY.search(q):
        return "amount_not_duty", "an allocation of cost between governments ('shall be the responsibility of X and not the responsibility of the state'): no actor carries it out"
    if APPLY_AA1 and AA1_COSTS_BORNE.search(q):
        return "amount_not_duty", "an allocation of implementation cost ('all costs associated with implementing this act shall be borne by X'): no actor carries it out"
    if APPLY_AD1 and AD1_DEEMED_CONTRACTS.search(q):
        return "definition", "a classification clause ('contracts ... shall be deemed state contracts within the meaning of article 15-A'): it labels the contracts for another law, no actor carries it out"
    if APPLY_AF4 and AF4_PERSON_PENALTY.search(q) and AF4_COURT_ACTOR.search((o.get("actor_raw") or "") + " " + (o.get("agency") or "")) and not AF4_COURT_DIRECTED.search(q):
        return "no_duty_or_power", "a fine or penalty on a private person ('such person shall be punished by a fine'): the person's liability, no court action is directed"
    if APPLY_AG1 and AG1_APPLICANT.search(q):
        return "condition_of_other_record", "a condition an applicant must meet for a licence ('shall be of good moral character', 'an applicant shall ...'): the applicant's requirement, part of the licensing record"
    if APPLY_AG2 and AG2_LICENCE_PRECOND.search(q):
        return "condition_of_other_record", "a private firm may offer services only after obtaining a certificate: the firm's precondition, part of the licensing record"
    if APPLY_AG3 and AG3_MANNER_FRAGMENT.search(q) and not MODAL_SENT.search(q):
        return "condition_of_other_record", "a manner clause cut before its main clause ('if a meeting ... by such means ... as determined by the committee'), part of the notice record"
    if APPLY_AG4 and AG4_ELIGIBLE_FUNDING.search(q) and re.sub(r"\W", "", (o.get("actor_raw") or "")).lower() in ("unspecified", "") and (o.get("agency") or "") in ("Unspecified", ""):
        return "amount_not_duty", "an eligibility sentence ('actions may be eligible for funding') with no acting body: a benefit term, no actor carries it out"
    if APPLY_AH1 and AH1_LIMIT_BY_REF.search(q):
        return "amount_not_duty", "a licence cap stated by reference ('the number of licenses shall be limited to the number established in subparagraph (i)'): a term of the cap record, no actor acts"
    if APPLY_AG12 and AG12_GOVERNED.search(q) and not AG12_APPLIES.search(q):
        return "governing_law", "a choice-of-law clause ('proceedings shall be governed by subdivision ...'): it names the governing provision and binds no actor"
    if APPLY_AI2 and AI2_PROCEED_PROVISO.search(q):
        return "condition_of_other_record", "a procedural proviso on a denial exception ('any agency considering denying access shall proceed in accordance with subdivision six'): part of the exception record"
    if APPLY_AI3 and AI3_UPDATE_THEREAFTER.search(q):
        return "condition_of_other_record", "an update cycle ('update the report at least every three months thereafter') split from the posting record in the same sentence"
    if APPLY_AJ1 and not AJ1_BODY_MAY.search(q) and (AJ1_NOTICE.search(q) or (q.rstrip().endswith(":") and AJ1_LEAD.search(q[-260:]) and not CONTENT_LEAD_NOT.search(q[-120:]))):
        bump("aj1_content_sentence")
        return "sub_item_of_parent", "a lead-in or sentence that lists the content of a website, notice, act or system ('the website shall include ...:', 'a notice of liability shall contain ...'); part of the parent record, not a record"
    if APPLY_AI4 and AI4_PLAN_APPROVED.search(q):
        return "condition_of_other_record", "a plan-approval clause inside an aid formula ('a library system which submits a plan, which plan shall be approved by the commissioner'): a condition of the aid, not a duty"
    if APPLY_AA2 and AA2_BASED_ON.search(q):
        return "amount_not_duty", "a computation rule ('the abatement shall be based on the information contained in the application'): an entitlement term, no actor carries it out"
    if APPLY_AA3 and AA3_CONSIDERATION.search(q):
        return "condition_of_other_record", "a consideration factor list or an approval step attached to another record (awarding the contract, issuing procurement), not a duty of its own"
    if APPLY_AA4 and AA4_PRESCRIBED_FORMAT.search(q):
        return "condition_of_other_record", "a condition fragment ('where the enrollee has, in a format prescribed by the superintendent, certified'), part of the exception it qualifies"
    if APPLY_AB1 and AB1_SPEND_CAP.search(q):
        return "amount_not_duty", "a spending cap inside an appropriation ('provided however that no more than $N shall be used for'): an amount limit, no actor duty"
    if APPLY_AB2 and AB2_OWNER_LIABLE.search(q):
        return "no_duty_or_power", "a private owner's liability for penalties under a schedule set elsewhere: the schedule is the agency's record, this sentence binds the owner"
    if APPLY_AB3 and AB3_DEEMED_HOURS.search(q):
        return "amount_not_duty", "a deeming rule for overtime pay ('shall be considered to have worked a minimum of 4 hours'): an entitlement term, no actor carries it out"
    if APPLY_X2 and X2_SO_ELECT.search(q):
        sp_x = locate_span(q, text)
        if sp_x:
            prev = text[max(0, sp_x[0] - 700):sp_x[0]]
            _ps = re.split(BOUNDARY, prev.rstrip())[-2] if len(re.split(BOUNDARY, prev.rstrip())) > 1 else prev
            if (B174_GRANT.search(_ps) and not B174_PASSIVE.search(_ps)) if APPLY_B174 else X2_GRANT.search(_ps):
                return "condition_of_other_record", "the procedure for exercising an election granted in the previous sentence ('may so elect by filing ...'), not a second power"
    if OPERATION_OF_LAW.search(q):
        bump("b16_operation_of_law")
        return "operation_of_law", "a transfer of records, property and rights by operation of law (shall vest in / be transferred to and vested in): binds no actor"
    if APPLY_Q4 and Q4_NO_POWER.search(q):
        return "no_duty_or_power", "holding office by operation of law, a parcel boundary description or a passive conveyance filing: states no duty or power of an actor"
    if APPLY_Q2 and Q2_AMOUNT.search(q):
        return "amount_not_duty", "an amount, funding level or aid-eligibility statement that no actor carries out"
    if APPLY_Q3 and Q3_CONDITION.search(q):
        return "condition_of_other_record", "a condition or consequence attached to another record (a bar after electing a remedy, a permit fee and term, an audit precondition, a vacancy term)"
    f1_ext = False
    if APPLY_F1 and (o.get("extends_existing") or str(o.get("record_source") or "").startswith("sunset_extension") or SUNSET_WORDS.search(q)):
        sp_f1 = locate_span(q, text)
        f1_ext = bool(sp_f1 and sunset_date_swapped(context_sentence(sp_f1, text)[0]))          # F1: an earlier chapter's sunset extended ('[2010] {{2014}}') is a real record
    gw = None if f1_ext else goal_or_window(q)
    if gw:
        return gw
    if not f1_ext and benefit_entitlement(o, q) and not (APPLY_AG13 and ag13_layoff(q, text)):
        return "benefit_entitlement", "the subject is the beneficiary (it receives, is entitled to or is exempt from), not a government actor"
    if APPLY_D1 and instrument_actor(o, q) and not (APPLY_B247 and b247_gov_subject(q)):          # B247: a government party that is the subject of its own shall/may is a record
        return "instrument_term", "the actor is a document or instrument (a lease, contract, permit, abatement), not a body; the sentence states a term of the instrument"
    if APPLY_U9 and RESIDENCY_EXCEPTION.search(q):
        return "residency_exception", "a residency-rule exception ('may appoint a stenographer residing in ...') grants no power of its own"
    vq = v_quote_rule(q)
    if vq:
        return vq
    span = locate_span(q, text)
    if span and inside_definition(q, span, text):
        return "definition", "a clause inside a definition paragraph ('shall mean ...'), not a duty or power"
    if span and NOW_THEREFORE.search(text[max(0, span[0] - 40):span[0]]):          # H3 (Oct 28 2026)
        return "legislative_findings", "the 'Now, therefore' resolving sentence of the legislative findings; the enacted duty is codified in the later section"
    # 3. no-record classes
    if not b128_prohibition(q) and (STRONG_EXEMPT_RE.search(q) or (EXEMPT_RE.search(q) and not MANDATORY.search(EXEMPT_RE.sub(" ", q)) and not (APPLY_V1_ADOPT and V1_ADOPT_POWER.search(q)) and not (APPLY_B63B and B63B_MAY_EXEMPT.search(q)))):
        return "exemption_or_applicability", "exemption, residency or refund-review applicability clause, binds no government actor"
    if span and has_markers:          # S5: the only new matter in the quoted sentence is a gender-neutral pronoun edit ('his or her', 'or she')
        sent0 = context_sentence(span, text)[0]
        blocks0 = [m.group(1) for m in re.finditer(r"\{\{(.*?)\}\}", sent0, re.S)]
        if blocks0 and all(GENDER_EDIT.match(b) for b in blocks0) and not b110_keep(q):
            return "reprinted_gender_neutral", "the sentence is existing text; the only new matter is a gender-neutral pronoun edit"
    if span and has_markers and APPLY_B240:          # B240
        sent240 = context_sentence(span, text)[0]
        if b240_transfer_in(sent240):
            o["record_source"] = "holder_moved_b240"
            mk = "duty" if MANDATORY.search(re.sub(r"\{\{|\}\}", "", re.sub(r"\[[^\[\]]*\]", "", sent240))) else ("power" if AC3_PERMISSIVE.search(sent240) else None)
            if mk:
                o["kind_rule"] = mk
        elif b240_term_only(sent240) and not b110_keep(q):
            return "reprinted_term_swap", "the sentence is existing text; the only new matter is gender-neutral wording, a conforming term swap or a renumbered citation (Tal, Dec 14 2026)"
    if span and has_markers and APPLY_B90 and b90_successor_only(context_sentence(span, text)[0]) and not b110_keep(q):          # B90 (Dec 2026)
        return "reprinted_term_swap", "the sentence is existing text; the only braced matter is 'or successor agency' (a conforming term, Dec 14 X-12)"
    if span and has_markers and APPLY_AF3 and af3_trivial_reprint(context_sentence(span, text)[0]) and not b110_keep(q):
        return "reprinted_gender_neutral", "the sentence is existing text; the only braced matter is punctuation, a conjunction, a gender-neutral edit or a name swap"
    if span and has_markers:          # G2
        if reprinted_name_swap(context_sentence(span, text)[0]):
            return "reprinted_name_swap", "the sentence is existing text; the only new matter is a word or office name replacing a deleted one"
    if span and has_markers and APPLY_Q5_SUCH and q5_such_swap(context_sentence(span, text)[0]):
        return "reprinted_name_swap", "the sentence is existing text; the only new matter is 'Such' replacing a word, a leading 'if' condition and 'of that year'"
    if span and has_markers and APPLY_D5 and reprinted_swap_adds_actor(o, context_sentence(span, text)[0]):
        return "reprinted_name_swap", "the sentence is existing text; the braces only add a second actor ('or a district Attorney'), whose own record carries the new duty"
    if span and (TAX_PROVISO.search(q) or (APPLY_D2 and TAX_LIMITATION.search(q))):          # G1, D2
        hdr1, sec1 = section_of_span(span, text)
        if sec1 and TAX_POWER_GRANT.search(re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", sec1))):
            return "condition_of_tax_power", "a proviso inside the section that grants a local tax power (joinder of the fiscal officer, three-year limit): a condition of the power, not a record"
    if APPLY_X13_TAX and span and X13_TAX_PERIOD.search(q) and not re.search(r"\[[^\[\]]+\]", context_sentence(span, text)[0]):          # X-13 (Tal, Dec 19 2026): a moved expiry date ('[2024] {{2027}}') is an extension and stays
        return "condition_of_tax_power", "a time limit inside a new local tax power ('for a period to expire on'): a condition of the power, not a record (X-13)"
    if APPLY_N5 and span and has_markers and existing_actor_only(o, span, text):
        return "reprinted_existing_actor", "the actor stood in the sentence before the amendment; the braces only add a second actor, whose own record carries the new duty"
    if span:
        hdr, sec = section_of_span(span, text)
        if sec and re.search(r"\b11\.00\b[^.]{0,80}local finance law|local finance law[^.]{0,80}\b11\.00\b", hdr + " " + sec[:400], re.I):
            return "local_finance_useful_life", "Local Finance Law section 11.00 period of probable usefulness"
        sent, (sl, sr) = context_sentence(span, text)
        ai = aj1_item(q, span, text)
        if ai:
            return ai
        if not VERBISH.search(q) and not VERBISH.search(sent) and not (WILL_DUTY.search(q) or WILL_DUTY.search(sent)):      # M11: 'the director will report' is a duty
            lead = list_lead_in(span, text)
            if lead and (VERBISH.search(lead) or TO_VERB.search(lead)):          # a list entry: the duty is in the lead-in sentence
                o["lead_in"] = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", lead)).strip()[:400]
                o["kind_from_lead_in"] = item_lead_kind(lead, q)
                if INFINITIVE_ITEM.match(q):
                    o["kind_from_lead_in"] = infinitive_lead_kind(lead, q); bump("s4_infinitive_list_item")          # S4: 'shall have the following powers:' grants powers
                if o["kind_from_lead_in"] == "duty" and o.get("kind_model") == "power" and LIMIT_RE.search(lead) and not MANDATORY.search(LIMIT_RE.sub(" ", lead)) and not DEBT_WORDS.search(lead + " " + q):
                    o["kind_from_lead_in"] = "power"; bump("lead_in_limit_stays_power")     # 'shall not exceed' on a court's order is a limit on a power
                bump("list_entry_attached_to_lead_in")
            else:
                il = inline_lead_in(span, text)
                if il:             # the list is inside one paragraph and its lead-in sits in the same subdivision
                    o["lead_in"] = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", il[0])).strip()[:400]
                    o["kind_from_lead_in"] = "duty" if MANDATORY.search(il[0]) else "power"
                    o["lead_in_existing"] = il[1]
                    bump("list_entry_inline_lead_in")
                elif HEREBY_AUTH.search(q):
                    # M28 (Oct 13 2026): 'the state of New York hereby authorizes the city ...' / 'the board is hereby authorized': a power of the
                    # authorized body, never a designation without an actor
                    o["kind_from_lead_in"] = "power"
                    am = HEREBY_AUTHORIZES.search(q)
                    if am:
                        o["actor_raw"] = am.group(1).strip()
                    o["rescued_hereby_authorizes"] = True; bump("m28_hereby_authorizes_power")
                elif IMPERATIVE_ITEM.match(q) and imperative_lead_in(span, text):
                    # R2: 'Work with ... to prepare', 'Advise the Governor' under 'shall have the following powers and duties:'
                    lead = imperative_lead_in(span, text)
                    o["lead_in"] = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", lead)).strip()[:400]
                    o["kind_from_lead_in"] = item_lead_kind(lead, q)
                    if INFINITIVE_ITEM.match(q):
                        o["kind_from_lead_in"] = infinitive_lead_kind(lead, q); bump("s4_infinitive_list_item")
                    subj = lead_in_subject(lead)
                    if subj:
                        o["lead_in_actor"] = subj
                    o["rescued_imperative_item"] = True; bump("r2_imperative_list_item")
                elif APPLY_U4 and scan_back_lead_in(span, text):
                    lead = scan_back_lead_in(span, text)          # U4: the nearest ':' paragraph above the item's run holds the shall / may
                    o["lead_in"] = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", lead)).strip()[:400]
                    o["kind_from_lead_in"] = item_lead_kind(lead, q)
                    if INFINITIVE_ITEM.match(q):
                        o["kind_from_lead_in"] = infinitive_lead_kind(lead, q)
                    subj = lead_in_subject(lead)
                    if subj:
                        o["lead_in_actor"] = subj
                    o["rescued_imperative_item"] = True; bump("u4_scan_back_lead_in")
                elif IMPERATIVE_ITEM.match(q) and nomodal_actor_lead_in(span, text) and r6_ok("e_b2_nomodal_actor_lead_in", o):
                    lead = nomodal_actor_lead_in(span, text)          # B2: 'The duties of the board:' names the actor, no modal; the items are its duties
                    o["lead_in"] = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", lead)).strip()[:400]
                    o["kind_from_lead_in"] = "duty"
                    subj = nomodal_lead_actor(lead)
                    if subj:
                        o["lead_in_actor"] = subj
                    o["rescued_imperative_item"] = True; bump("b2_nomodal_actor_lead_in")
                elif b17_rescue(o, q):
                    o["kind_from_lead_in"] = b17_rescue(o, q)
                    o["rescued_imperative_item"] = True; bump("b17_imperative_no_lead_in_rescue")
                elif b159_keep(q, lead=lead):
                    bump("b159_ex_officio_item_kept")          # B159 (Tal ruling 1): the official is the record's actor
                elif b63b_designator_named(o, q):
                    bump("b63b_designator_named_kept")          # B63b: the designator is the record's actor
                elif APPLY_B198 and b198_sunset_item(q, text, o.get("agency")):
                    bump("b198_sunset_item_kept")          # B198: a sunset extension of a list item whose holder the law names
                elif judged_passage(o):
                    o["kind_from_lead_in"] = o.get("kind_model") or o.get("provision_kind") or "duty"
                    bump("judged_passage_kept")
                else:
                    if IMPERATIVE_B17.match(q):
                        bump("b17_imperative_exception_kept_dropped")
                    return "designation_no_actor", "a designation or list entry with no lead-in duty or power"
        if APPLY_D3 and has_markers and sec and reprint_date_only(span, text, sec):
            return "reprint_date_only", "the section's only new matter is a year or date; this record sits in reprinted text outside the sentence that holds the date"
        if APPLY_B163:
            lead163 = item_lead_full(span, text)
            if lead163 and b163_item(q, lead163, o) and not b110_keep(q) and not b159_keep(q, lead=lead163):
                return "sub_item_of_parent", "a list item under a study or report content lead ('the study shall examine:'); part of the lead's record, not a record (Tal ruling 5, Dec 1 2026)"
        if APPLY_D4:
            lead4 = item_lead_full(span, text)
            if lead4 and d4_item(q, lead4[-220:]) and not b110_keep(q) and not b159_keep(q, lead=lead4):
                return "sub_item_of_parent", "a list item under a nested content lead ('Such procedures shall include:'); part of the parent record, not a record"
            if APPLY_Q1 and lead4 and q1_item(q, lead4) and not b159_keep(q, lead=lead4):
                return "sub_item_of_parent", "a list item under a membership, scope or report-content lead ('shall consist of ... as follows:'); part of the parent record, not a record"
        if APPLY_B30 and (IMPERATIVE_ITEM.match(q) or INFINITIVE_ITEM.match(q)):          # B30: an imperative item under a content lead ('the agreement shall, at a minimum:') is a term of that agreement
            vi = v_item_rule(o, span, text, hdr, sec)
            if vi and vi[0] == "sub_item_of_parent":
                return vi
        if (APPLY_V1 or APPLY_V1B or APPLY_V2) and not VERBISH.search(WHICH_SATISFY.sub("", q)) and not VERBISH.search(WHICH_SATISFY.sub("", sent)):          # H2: ', which shall satisfy the ... component' is a tail, not the item's own duty
            vi = v_item_rule(o, span, text, hdr, sec)
            if vi:
                return vi
        # 2. new matter
        if has_markers and hdr and AMENDED.search(hdr) and not in_braces(sl, sr, text) and not re.search(r"\[[^\[\]]{2,}\]", sent):
            if APPLY_B60 and b60_braced_elsewhere(q, text, (sl, sr)):          # B60: the same sentence is new matter at another occurrence (added for another county)
                o["dup_fix"] = "B60"; bump("b60_braced_elsewhere_kept")
            else:
                return "reprinted_existing_text", "amended section, no new matter in the quote's sentence"
    return None


def _stems(s):
    skip = {"depart", "commis", "provis", "subdiv", "sectio", "effect", "applic", "author", "agency", "board", "within", "which", "shall"}
    return {w[:6] for w in re.findall(r"[a-z]{5,}", (s or "").lower())} - skip


APPLY_AG8 = True          # Nov 11 2026 (coordinator AG8): 'For the purposes of section 163 of this article, no bidder shall be deemed ... unless ...' is as strict a condition as its copies without the lead
STRICT_COND = re.compile(r"^\W*(?:for\s+the\s+purposes?\s+of\s+[^,.;]{1,120},\s*)?no\b[^.;]{0,160}\bunless\b|^\W*subject to\b", re.I)
AG8_LEAD_COND = re.compile(r"^\W*for\s+the\s+purposes?\s+of\s+[^,.;]{1,120},\s*no\b[^.;]{0,160}\bunless\b", re.I)
STRICT_COND_OLD = re.compile(r"^\W*no\b[^.;]{0,160}\bunless\b|^\W*subject to\b", re.I)          # U7: an explicit 'no ... unless' / 'subject to' condition keeps the stem test alone


def word_overlap(a, b):
    """U7: share of the first quote's distinct words that the second quote also holds."""
    wa, wb = _wset(a), _wset(b)
    return len(wa & wb) / len(wa) if wa else 0.0


COURT_FILING_BAN = re.compile(r"^\W*no (?:court|clerk|judge)s? shall accept\b", re.I)


def drop_conditions(lst):
    """A 'no ... unless' / 'subject to' / 'provided that' clause is a condition on another record of the same actor, not a duty
    or power of its own: dropped when it shares a content stem with that record."""
    out = list(lst)
    for r in list(out):
        if r not in out or not (CONDITION_RE.search(r.get("quote") or "") or (APPLY_AG8 and AG8_LEAD_COND.search(r.get("quote") or ""))):
            continue
        q = r.get("quote") or ""
        ms = MODAL_SENT.search(q)
        if REVIEW_DUTY_RE.search(q):
            bump("review_duty_kept"); continue
        if re.match(r"^\W*provided", q, re.I) and ms and GOV_ACTOR.search(q[max(0, ms.start() - 140):ms.start()]):
            continue            # a proviso with its own grant or mandate aimed at the actor is a separate provision
        if COURT_FILING_BAN.search(q):
            bump("court_filing_ban_kept"); continue          # night 20270101: an order to the court itself (2021-S50001, 2021-S471)
        if APPLY_W1 and re.match(r"^\W*provided", q, re.I) and ms and W1_BODY_ACTOR.search(q[max(0, ms.start() - 220):ms.start()]):
            bump("w1_proviso_body_grant_kept"); continue          # W1 (Nov 5 2026): 'the governing body ... may waive' is a power of a named body (2017-A10355)
        if b39_main_modal(q):
            bump("b39_main_modal_kept"); continue          # B39: the main clause is a government actor's own modal
        own_modal = any(not re.match(r"\s+(?:also\s+)?be subject to\b", q[m.end():]) for m in re.finditer(r"\b(?:shall|must|may)\b", q))
        approval = bool(APPROVAL_COND_RE.search(q)) and not own_modal
        for o in out:
            if o is r or ((o.get("agency"), o.get("agency_unit")) != (r.get("agency"), r.get("agency_unit")) and not approval):
                continue         # 'subject to the approval of X' qualifies another actor's record: same-actor test waived
            if _stems(r["quote"]) & _stems(o["quote"]) and not CONDITION_RE.search(o["quote"]):
                if APPLY_U7 and not (STRICT_COND if APPLY_AG8 else STRICT_COND_OLD).search(q) and word_overlap(r["quote"], o["quote"]) < 0.3:
                    bump("u7_condition_low_overlap_kept"); break          # U7: the record it would attach to shares under 30% of its words: it stands
                out.remove(r); drop(r, "condition_of_other_record", "a condition on %s, same actor and object" % o["obligation_id"])
                break
    return out


PREPARE_REPORT = re.compile(r"\bshall\s+(?:prepare|produce|compile)\s+(?:an?\s+|the\s+|two\s+|\w+\s+)?(?:\w+\s+)?reports?\b", re.I)
SUBMIT_REPORT = re.compile(r"\bshall\s+(?:submit|deliver|file|transmit)\s+(?:an?\s+|the\s+)?(?:\w+\s+)?reports?\b", re.I)


def drop_prepare_duplicates(lst):
    """X2 (Oct 21 2026): 'the commissioner shall prepare two reports describing X' (no date of its own) plus 'the commissioner shall submit an interim
    report ... by April 15, 2013 and a final report ...' are one deliverable: the dated submit record carries it, the prepare record is dropped."""
    out = list(lst)
    for r in list(out):
        if not PREPARE_REPORT.search(r.get("quote") or "") or SUBMIT_REPORT.search(r.get("quote") or "") or r.get("deadline_kind") not in (None, "none", "on_effective_date"):
            continue
        for o in out:
            if o is not r and (o.get("agency"), o.get("agency_unit")) == (r.get("agency"), r.get("agency_unit")) and o.get("deadline_kind") not in (None, "none", "on_effective_date") \
                    and SUBMIT_REPORT.search(o.get("quote") or "") and (r.get("actor_raw") or "").lower() == (o.get("actor_raw") or "").lower():
                out.remove(r); drop(r, "duplicate_prepare_report", "the dated 'submit' record %s carries the same report" % o["obligation_id"])
                break
    return out


PROVISO_START = re.compile(r"^\W*provided\b", re.I)


APPLY_NEW_UNIT_PROVISO = True          # Dec 28 2026 (audit 20261228): a proviso inside a wholly new subdivision belongs to that new provision (criterion 7)
NEW_UNIT_LABEL = re.compile(r"^\W*(?:§\s*)?(?:\d{1,3}(?:-[a-z])?|[a-z]{1,4}(?:-\d)?)[.)]\s", re.I)
OWN_MODAL = re.compile(r"\b(?:shall|may|must|is authorized|is hereby)\b", re.I)


def proviso_of_new_unit(sp, text):
    """True when the new matter around a proviso starts with its own label ('(4) (a) ...') and states its own rule before the proviso: both are new."""
    iv = next(((a, b) for a, b in braced_intervals(text) if a <= sp[0] < b), None)
    if not iv:
        return False
    before = text[iv[0]:sp[0]].replace("{{", "")
    return bool(NEW_UNIT_LABEL.match(before) and OWN_MODAL.search(before))


def proviso_widens_existing(quote, text):
    """F4 (Oct 9 2026). A quote that opens with 'Provided' / 'Provided, further' / 'Provided, however' and whose words are braced new matter
    inside an amended section that keeps existing prose widens an existing provision: extends_existing is true even though the proviso
    sentence stands alone (wholly_new would clear it)."""
    if not PROVISO_START.match(quote or ""):
        return False
    sp = locate_span(quote, text)
    if not sp or not in_braces(sp[0], sp[0] + 1, text):
        return False
    hdr, sec = section_of_span(sp, text)
    if not hdr or not AMENDED.search(hdr):
        return False
    if APPLY_NEW_UNIT_PROVISO and proviso_of_new_unit(sp, text):
        return False
    body = sec[len(hdr):]
    body = re.sub(r"\{\{.*?\}\}", " ", body, flags=re.S)
    body = re.sub(r"\[[^\[\]]*\]", " ", body)
    return sum(1 for c in body if c.isalpha()) > 40


def wholly_new(span, text):
    """True when the sentence around the span has no existing text outside {{ }} (apart from a subdivision label such as '2.'):
    a wholly new provision, not an extension."""
    _, (sl, sr) = context_sentence(span, text)
    iv = braced_intervals(text)
    if not any(x < sr and y > sl for x, y in iv):
        return False
    deleted = [(m.start(), m.end()) for m in re.finditer(r"\[[^\[\]]*\]", text[:sr + 1])]
    outside = [c for k, c in enumerate(text[sl:sr], start=sl)
               if c.isalpha() and not any(x <= k < y for x, y in iv) and not any(x <= k < y for x, y in deleted)]
    return len(outside) <= 3


def _cit_parts(c):
    c = (c or "").lower()
    m = re.search(r"§+\s*([\w.-]+)((?:\s*\(\w+\))*)", c)
    if not m:
        return None
    return m.group(1), re.findall(r"\((\w+)\)", m.group(2))


_DIFF_STOP = {"shall", "authority", "section", "subdivision", "paragraph", "provisions", "pursuant", "thereof", "therein", "herein", "hereby", "respectively", "whether", "which", "having", "within", "between"}


_NAME_STOP = {"New", "York", "State", "Tier", "Law", "Section", "Article", "Act", "Department", "Authority", "Board", "City", "County", "Town", "Village", "The", "Such", "Upon",
              "Commissioner", "Comptroller", "Governor", "Court", "Education", "Public", "Service", "Services", "Chapter", "Laws", "Code", "Fund", "School", "District", "Office"}


def proper_names(q):
    """Capitalised words that do not start a sentence and are not generic institution words (personal and place names)."""
    toks = (q or "").split()
    out = set()
    for i, t in enumerate(toks):
        w = re.sub(r"[^A-Za-z'-]", "", t)
        if i and re.fullmatch(r"[A-Z][a-z]{2,}", w) and w not in _NAME_STOP and not re.search(r"[.;:]$", toks[i - 1]):
            out.add(w)
    return out


MONEY_RE = re.compile(r"\$\s?[\d,]+(?:\.\d+)?(?:\s+(?:million|billion|thousand))?", re.I)
FUND_RE = re.compile(r"\b(?:[A-Z][\w'-]*\s+){1,5}Fund\b")


def money_and_funds(q):
    """M41 (Oct 15 2026): dollar amounts and capitalised fund names in a quote."""
    q = q or ""
    return ({re.sub(r"[\s,]", "", m.group(0)).lower() for m in MONEY_RE.finditer(q)}
            | {re.sub(r"^(?:The|Such|Said|Of|From|To|In)\s+", "", m.group(0)) for m in FUND_RE.finditer(q)})


PLACE_OF = re.compile(r"\b(?:county|city|town|village|borough)\s+of\s+(?:the\s+)?([A-Za-z][\w.'-]*)", re.I)
PLACE_COUNTY = re.compile(r"\b([A-Z][a-z]+)\s+[Cc]ounty\b")
ORDINAL_LABEL = re.compile(r"^\W*(?:\{\{)?\s*\(([A-Za-z]{1,4}|\d{1,3})\)\s")


def place_names(q):
    """U6: lower-cased place words after 'county of', 'town of' ... and before 'county'."""
    q = q or ""
    return {m.group(1).lower() for m in PLACE_OF.finditer(q)} | {m.group(1).lower() for m in PLACE_COUNTY.finditer(q)}


def distinct_provisions(a, b):
    """True when two same-actor records are different provisions despite overlapping wording: their citations name different
    sections or non-nested sub-parts ('2041-w(2)(A)' vs '(2)(C)'), or each quote carries a noun the other lacks (4+ in all, numbers and dates aside:
    'transfer stations' vs 'landfills')."""
    ca, cb = _cit_parts(a.get("citation")), _cit_parts(b.get("citation"))
    if bool(ca) != bool(cb):          # B13: a citation on one record only
        return True
    if ca and cb and re.sub(r"[^a-z]+", " ", (a.get("citation") or "").lower().split("§")[0]).strip() != re.sub(r"[^a-z]+", " ", (b.get("citation") or "").lower().split("§")[0]).strip():
        return True          # B13: same section number in a different law ('Insurance Law § 4902' vs 'Public Health Law § 4902')
    if ca and cb:
        if ca[0] != cb[0]:
            return True
        pa, pb = ca[1], cb[1]
        if pa and pb and pa[:len(pb)] != pb[:len(pa)]:
            return True
    if APPLY_U6:          # U6 (Oct 19 2026): parallel provisions that differ in a place or county name, or in an ordinal label
        pa_, pb_ = place_names(a.get("quote")), place_names(b.get("quote"))
        if (pa_ - pb_) and (pb_ - pa_):
            bump("u6_distinct_places"); return True
        la_, lb_ = ORDINAL_LABEL.match(a.get("quote") or ""), ORDINAL_LABEL.match(b.get("quote") or "")
        if la_ and lb_ and la_.group(1).lower() != lb_.group(1).lower():
            bump("u6_distinct_labels"); return True
    na, nb = proper_names(a.get("quote")), proper_names(b.get("quote"))
    if APPLY_M31 and (na - nb) and (nb - na):          # M31 (Oct 14 2026): parallel provisions for different named persons or places
        bump("m31_distinct_names"); return True
    if APPLY_M41:           # M41 (Oct 15 2026): parallel appropriation directives that differ in amount, fund or object
        ma, mb = money_and_funds(a.get("quote")), money_and_funds(b.get("quote"))
        if (ma - mb) and (mb - ma):
            bump("m41_distinct_amounts"); return True
        if re.search(r"\bappropriation\b", (a.get("quote") or "") + " " + (b.get("quote") or ""), re.I):
            sa, sb = {w for w in _words(a.get("quote")) if len(w) >= 6 and not w.isdigit()} - _DIFF_STOP - _NUMW - _DATEW, {w for w in _words(b.get("quote")) if len(w) >= 6 and not w.isdigit()} - _DIFF_STOP - _NUMW - _DATEW
            if (sa - sb) and (sb - sa) and len(sa - sb) <= 3 and len(sb - sa) <= 3:
                bump("m41_distinct_appropriation_object"); return True
    skip = _DIFF_STOP | _NUMW | _DATEW
    wa = {w for w in _words(a.get("quote")) if len(w) >= 6 and not w.isdigit()} - skip
    wb = {w for w in _words(b.get("quote")) if len(w) >= 6 and not w.isdigit()} - skip
    ua, ub = wa - wb, wb - wa
    return len(ua) >= 1 and len(ub) >= 1 and len(ua) + len(ub) >= 4


APPLY_JUDGED_ADDITIONS = True          # Dec 25 2026: a passage addition two blind readers both called real is not undone by a merge or by the no-lead-in rule


def judged_appointer(o):
    """X-05: one record per appointing officer. An appointer added by two readers never merges into a record whose quote runs over several clauses."""
    return APPLY_JUDGED_ADDITIONS and str(o.get("passage_reread") or "").startswith("B121")


def judged_passage(o):
    return APPLY_JUDGED_ADDITIONS and str(o.get("passage_reread") or "").startswith(("B121", "B251", "B275"))


def merge_key(o, text):
    """B13 (Oct 27 2026): what two records must share to be one provision: the normalized citation (law name, section and sub-parts; empty matches empty only)
    and the act section the quote sits in. The same sentence enacted in different sections for different bodies, taxes or statutes stays as separate records."""
    cit = re.sub(r"[^a-z0-9]+", " ", (o.get("citation") or "").lower()).strip()
    if judged_appointer(o):
        return cit, "judged appointer", o.get("obligation_id")
    if APPLY_P4:          # P4: joint actors of one sentence (each appointing members) are separate records
        return cit, act_section_of(o.get("quote") or "", text), _norm_actor(o.get("actor_resolved_model"))
    return cit, act_section_of(o.get("quote") or "", text)


def merge_partitions(grp, text):
    """B13: split a record list into the groups that may merge with each other (equal merge_key); order inside a group is kept."""
    parts = {}
    for o in grp:
        parts.setdefault(merge_key(o, text), []).append(o)
    if len(parts) > 1:
        bump("b13_merge_partitions")
    return list(parts.values())


def _norm_actor(s):
    s = re.sub(r"^(?:the\s+)+", "", re.sub(r"\s+", " ", (s or "").strip().lower()))
    return "" if s in ("", "unspecified", "none", "null") else s


APPLY_B120 = True          # Nov 26 2026 (B120): parallel provisions far apart in the law (different Parts or sections, both auditors: 2019-S6555 -05/-17, 2021-S6362) are distinct


def b120_far_apart(a, b, text, gap=1500):
    """B120: both quotes located in the law, not overlapping, and at least `gap` characters apart."""
    if not text:
        return False
    ca, cb = (re.split(r"\s+\(", (x.get("citation") or "").strip())[0].lower() for x in (a, b))
    if ca and ca == cb:          # same code provision cited: one duty, even when the act restates it (judge Nov 26: 2025-S9009-94, 2013-A9206-56)
        return False
    sa, sb = locate_span(a.get("quote") or "", text), locate_span(b.get("quote") or "", text)
    if not sa or not sb:
        return False
    (a0, a1), (b0, b1) = sa[:2], sb[:2]
    if a0 < b1 and b0 < a1:
        return False
    return (b0 - a1 if a1 <= b0 else a0 - b1) >= gap


APPLY_REPEATED_SENTENCE = True          # Dec 30 2026: the same words in two different provisions ('payable upon determination by such commissioner' in sections 50(b) and 51(b) of 2009-A157) are two records
_REPEATED_JUDGED = None


def _citation_key(c):
    """('education law', part, subpart, '3609-b'), ('1', 'a-1') for a citation; notes in parentheses and ', as amended by ...' are ignored. None when it names no section."""
    s = re.sub(r"\s+", " ", (c or "").lower().replace("section", "\u00a7"))
    s = re.sub(r"\((?:[^()]*\s[^()]*)\)", " ", s)
    if not s.startswith("\u00a7") and re.search(r"(?:law|act|code|rules) \u00a7", s):
        s = re.sub(r",?\s*(?:as (?:amended|added)|\u00a7 \d+(?:-[a-z])? of (?:the act|part)).*$", "", s)
    m = re.search(r"\u00a7+\s*([\w.:-]+)\s*((?:\([\w-]+\))*)", s)
    if not m:
        return None
    code = re.match(r"\s*([a-z][a-z,' -]*?)(?: of the city[^\u00a7]*)? \u00a7", s)
    code = code.group(1).strip() if code else "act"
    if re.match(r"(?:sub)?part\b", code):
        code = "act"
    part, sub = re.search(r"\bpart ([a-z]{1,4})\b", s), re.search(r"\bsubpart ([a-z])\b", s)
    return (code, part.group(1) if part and code == "act" else "", sub.group(1) if sub and code == "act" else "", m.group(1)), tuple(re.findall(r"\(([\w-]+)\)", m.group(2)))


def citations_differ(a, b):
    """True when both citations name a section and neither provision contains the other."""
    a, b = _citation_key(a), _citation_key(b)
    if not a or not b:
        return False
    if a[0] != b[0]:
        return a[0][0] == b[0][0] or "act" not in (a[0][0], b[0][0])
    n = min(len(a[1]), len(b[1]))
    return a[1][:n] != b[1][:n]


APPLY_SIBLING_PROVISIONS = True         # Dec 30 2026 (two blind reads of 95 removed records): paragraphs that differ only in their number ("ten percent" in (i), "twenty percent" in (ii)) or repeat the same words are records of their own
_NUMBER_WORDS = re.compile(r"\b(?:\d[\d,.]*(?:st|nd|rd|th)?|(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen|twent(?:y|ieth)|(?:thir|for|fif|six|seven|eigh|nine)t(?:y|ieth)|hundred(?:th)?|thousand|million|billion|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|\w+teenth|half)(?:-(?:one|two|three|four|five|six|seven|eight|nine|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth))?)\b", re.I)


def sibling_provisions(a, b, text):
    """Two provisions of one section, cited apart: the sentences differ only in their numbers, or the same sentence is printed in each. Laws read by hand (laws_siblings) keep their judged records; the "laws" list of repeated_sentence does not apply
    here on purpose, since its restores leave again in settle_restores() when the sentence is already stored as often as it is printed."""
    global _REPEATED_SIBLINGS
    if not APPLY_SIBLING_PROVISIONS or not citations_differ(a.get("citation"), b.get("citation")):
        return False
    if _REPEATED_SIBLINGS is None:
        p = DATA / "repeated_sentences_judged.json"
        _REPEATED_SIBLINGS = set(json.loads(p.read_text()).get("laws_siblings", [])) if p.exists() else set()
    if a.get("matter_id") in _REPEATED_SIBLINGS:
        return False
    qa, qb = (re.sub(r"\{\{|\}\}", "", x.get("quote") or "") for x in (a, b))
    if eo.alnum(qa) != eo.alnum(qb) and eo.alnum(_NUMBER_WORDS.sub(" ", qa)) == eo.alnum(_NUMBER_WORDS.sub(" ", qb)):
        return True
    q = min((eo.alnum(qa), eo.alnum(qb)), key=len)[:120]
    return bool(text) and len(q) >= 60 and _flat_index(text)[0].count(q) > 1


_REPEATED_SIBLINGS = None


def repeated_sentence(a, b, text):
    """The words of both records are printed in more than one act section and the records cite different provisions. Laws read by hand (data/repeated_sentences_judged.json) are left to their judged records."""
    global _REPEATED_JUDGED
    if not APPLY_REPEATED_SENTENCE or not text or not citations_differ(a.get("citation"), b.get("citation")):
        return False
    if _REPEATED_JUDGED is None:
        p = DATA / "repeated_sentences_judged.json"
        _REPEATED_JUDGED = json.loads(p.read_text())["laws"] if p.exists() else {}
    if a.get("matter_id") in _REPEATED_JUDGED or b.get("matter_id") in _REPEATED_JUDGED:
        return False
    flat, offs = _flat_index(text)
    q = min((eo.alnum(re.sub(r"\{\{|\}\}", "", x.get("quote") or "")) for x in (a, b)), key=len)[:120]
    if len(q) < 25:
        return False
    found, i = set(), flat.find(q)
    while i >= 0 and len(found) < 2:
        found.add((_section_at(offs[i], text), len(re.findall(r"(?m)^\s*(?:SUB)?PART\s+[A-Z]+\s*$", text[:offs[i]]))))
        i = flat.find(q, i + 1)
    return len(found) > 1


APPLY_SECOND_ACT = True          # Jan 2 2027 (audit 20270102 B: 2019-S6559-22, 2019-S8370-08)
_CADENCE = [(re.compile(r"\b(?:quarterly|each quarter|every quarter)\b", re.I), re.compile(r"\b(?:annual|annually|each year|every year|yearly)\b", re.I)),
            (re.compile(r"\b(?:interim|preliminary|initial)\b", re.I), re.compile(r"\bfinal\b", re.I))]
_ACT_SAME = {"fund": "provi", "post": "publi", "make": "publi", "submi": "repor", "issue": "repor", "deliv": "repor", "prepa": "repor", "set": "estab", "creat": "estab", "file": "submi", "give": "provi", "send": "provi", "inclu": "", "ensur": "", "requi": "", "may": "", "conti": "", "do": "", "not": ""}


def _act_of(o):
    t = re.sub(r"^(?:if|when|where|upon|on|within|before|after|by|for)\b[^,]{2,80},\s*", "", (o.get("action_summary") or "").lower())          # "If time permits, provide a new ballot"
    w = re.match(r"\W*(?:must |shall |may )?([a-z]+)", t)
    return w.group(1)[:5] if w else ""


def second_act(a, b):
    """True when two records with one sentence state two different acts of it: each opens its summary on a verb the sentence holds and the other summary does not,
    or one states the quarterly (interim) report and the other the annual (final) one."""
    sa, sb = a.get("action_summary") or "", b.get("action_summary") or ""
    q = re.sub(r"\{\{|\}\}", "", min((a.get("quote") or "", b.get("quote") or ""), key=len))
    for x, y in _CADENCE:
        if x.search(q) and y.search(q) and ((x.search(sa) and not y.search(sa) and y.search(sb) and not x.search(sb)) or (y.search(sa) and not x.search(sa) and x.search(sb) and not y.search(sb))):
            return True
    va, vb = _act_of(a), _act_of(b)
    ca, cb = _ACT_SAME.get(va, va), _ACT_SAME.get(vb, vb)
    if min(len(ca), len(cb)) < 3 or ca == cb:
        return False
    has = lambda v, t: bool(re.search(r"\b" + re.escape(v), t, re.I))
    return bool(re.search(r"\band\b", q)) and has(va, q) and has(vb, q) and not has(va, sb) and not has(vb, sa)


def dedupe_law(lst, text=None):
    """Rule 4: same actor, quotes overlapping 70%+: keep the one with a stated deadline, else the longer quote. A deadline
    clause split off as its own duty ('The campaign shall begin no later than 90 days ...') merges into the main duty."""
    out = list(lst)
    for a in list(out):
        if a not in out:
            continue
        for b in list(out):
            if b is a or b not in out or a not in out:
                continue
            same_actor = (a.get("agency"), a.get("agency_unit")) == (b.get("agency"), b.get("agency_unit"))
            if APPLY_P4 and same_actor:          # P4: joint actors of one sentence (Governor, Legislature, temporary president each appointing) are distinct records
                ma, mb = _norm_actor(a.get("actor_resolved_model")), _norm_actor(b.get("actor_resolved_model"))
                if ma and mb and ma != mb:
                    bump("p4_joint_actor_kept"); same_actor = False
            if not same_actor:
                continue
            if same_provision(a.get("quote"), b.get("quote")) and a.get("kind") == b.get("kind"):
                if distinct_provisions(a, b):
                    bump("dedupe_kept_distinct"); continue
                if APPLY_B120 and b120_far_apart(a, b, text):
                    bump("b120_far_apart_kept"); continue
                if repeated_sentence(a, b, text):
                    bump("repeated_sentence_kept"); continue
                if sibling_provisions(a, b, text):
                    bump("sibling_provisions_kept"); continue
                if APPLY_B176 and b176_distinct_appointers(a, b):          # B176 (Nov 24 ruling): one appointment record per appointing actor
                    a["dup_fix"] = b["dup_fix"] = "B176"; bump("b176_appointers_kept"); continue
                if APPLY_SECOND_ACT and second_act(a, b):          # night 20270102: "shall provide quarterly reports to the monitors, and annual reports to the commissioner" is two duties in one sentence
                    a["dup_fix"] = b["dup_fix"] = "second_act"; bump("second_act_kept"); continue
                has_a, has_b = a.get("deadline_kind") not in (None, "none"), b.get("deadline_kind") not in (None, "none")
                keep, lose = (a, b) if (has_a and not has_b) or (has_a == has_b and len(a["quote"]) >= len(b["quote"])) else (b, a)
                if APPLY_B23 and has_a != has_b and len(a["quote"]) != len(b["quote"]):          # B23: the record with the longer quote wins; the shorter one's deadline moves over when the longer has none
                    lng, sht = (a, b) if len(a["quote"]) > len(b["quote"]) else (b, a)
                    if lng is not keep and eo.alnum(re.sub(r"\{\{|\}\}", "", sht["quote"])) in eo.alnum(re.sub(r"\{\{|\}\}", "", lng["quote"])):
                        for k in ("deadline_kind", "deadline_date", "deadline_text"):
                            lng[k] = sht.get(k)
                        lng["dup_fix"] = "B23"; keep, lose = lng, sht; bump("b23_longer_quote_kept")
                out.remove(lose); drop(lose, "duplicate_provision", "overlaps %s by 70%%+" % keep["obligation_id"])
                if lose is a:
                    break
    for b in list(out):             # a deadline clause split off as its own duty
        if b not in out or not DEADLINE_ONLY.search(b.get("quote") or "") or b.get("deadline_kind") in (None, "none"):
            continue
        if APPLY_B108 and b108_no_deadline(b.get("quote")):          # B108: 'shall be established within the department' names a place, not a deadline; no merge
            bump("b108_establishing_not_merged"); continue
        keys = {w for w in _wset(b["quote"]) if len(w) >= 6} - STOP_KEYWORDS - {"effective", "january", "february", "december"}
        for a in out:
            if a is b or (a.get("agency"), a.get("agency_unit")) != (b.get("agency"), b.get("agency_unit")) or a.get("kind") != b.get("kind"):
                continue
            if keys & _wset(a.get("quote")) and a.get("deadline_kind") in (None, "none", "on_effective_date"):
                for k in ("deadline_kind", "deadline_date", "deadline_text"):
                    a[k] = b.get(k)
                out.remove(b); drop(b, "deadline_split", "deadline clause merged into %s" % a["obligation_id"])
                break
    return out


# ── Phase 3c: recall checks and the re-ask list ─────────────────────────────────────────────────────────────────────
MODAL_SENT = re.compile(r"\b(?:shall|must|may|is authorized|are authorized|is hereby authorized|empowered|is required|are required)\b", re.I)
GOV_ACTOR = re.compile(r"\b(department|commissioner|office|officer|board|commission|authority|agency|agencies|governor|comptroller|attorney general|court|judge|council|legislature|director|superintendent|secretary|division|bureau|trustees?|assessor|clerk|treasurer|mayor|supervisor|corporation|university|state|town|village|city|county|municipalit\w*|district|chair\w*|president|inspector|administrator|RJSCB|panel)\b", re.I)


# ── Dec 18 2026 wrong-drop restores: B108, B247, B198 (one switch each; part1_restore is the in-memory dry run over data/dropped) ──────
APPLY_B108 = True          # Dec 18 2026 (B108): the deadline_split merge needs a real time expression; 'shall be established within the department' is an establishing sentence
APPLY_B247 = True          # Dec 18 2026 (B247): instrument_term does not drop a sentence whose subject is a government party with its own shall/may (2025-S8394 4(b)); N1 land drops stay dropped
APPLY_B198 = True          # Dec 18 2026 (B198): designation_no_actor keeps a sunset extension of a list item ('f. alewife until December thirty-first, [2025] {{2028}}') when the law names the holder
B108_TIME = re.compile(r"\b(?:days?|weeks?|months?|years?|hours?|january|february|march|april|may\s+\d|june|july|august|september|october|november|december|date|signing|thereafter|annually|quarterly|immediately|enactment)\b|\b(?:19|20)\d\d\b|\bwithin\s+(?:a\s+)?(?:reasonable\s+)?time\b", re.I)
B247_HEAD_END = re.compile(r"\b(?:awarding|entering|entered|executing|issuing|that|which|who|pursuant|undertaking|making|having)\b|[,;]", re.I)
B247_GOV = re.compile(r"\b(?:authorized\s+entit(?:y|ies)|contracting\s+(?:agency|entity|authority)|awarding\s+(?:agency|entity|authority)|public\s+(?:entity|owner)|state\s+agency|department|commissioner|office|board|commission|authority|agency|governor|comptroller|county|town|village|city|municipalit\w*|district|trustees?|university|corporation)\b", re.I)
B247_BAD = re.compile(r"\b(?:persons?|entity,\s+or|contract|lease|agreement|license|permit|abatement|memorandum|land|property|premises|proposal|clause|provision|terms?)s?\b", re.I)


def b108_no_deadline(q):
    """B108: the quote matches the deadline-clause pattern only through a place word ('shall be established within the department'): no time expression anywhere in it."""
    return bool(q and DEADLINE_ONLY.search(q) and not B108_TIME.search(q))


def b247_gov_subject(q):
    """B247: the first modal of the sentence belongs to a government party ('An authorized entity awarding a design-build contract ... may but shall not be required to use'); the subject head is no contract, lease or term, and the modal is not a negation."""
    m = MODAL_SENT.search(q or "")
    if not m or re.match(r"\s+not\b", q[m.end():], re.I):
        return False
    subj = re.sub(r"^\W*(?:\(?[a-z0-9]{1,3}[.)]\s*)?", "", q[:m.start()].strip(), flags=re.I)
    he = B247_HEAD_END.search(subj)
    head = subj[:he.start()] if he else subj
    return bool(head.strip() and B247_GOV.search(head) and not B247_BAD.search(head) and not INSTRUMENT_SUBJECT.search(q))


B198_UNTIL = re.compile(r"\b(?:until|through|expire\w*|remain\s+in\s+(?:full\s+)?(?:force|effect)|operative\s+only|effective\s+until)\b", re.I)


# narrowed Dec 18 2026 after the blind judge (7/8): only "<name> (<scientific name>) until <date>" list items, not "for the period of ... until" ranges
B198_ITEM = re.compile(r"(?:[a-z]{1,2}\.\s*)?[^.;]{3,90}?\([^)]+\)\s+until ")

def b198_sunset_item(q, text, agency=None):
    """B198: the sentence swaps a year inside an 'until ...' expiry ('until December thirty-first, two thousand [twenty-five] {{twenty-eight}}') with only date matter in the braces, and the holder is named: a resolved agency or one the act's opening names."""
    if not B198_ITEM.match(q or ""):
        return False
    sp = locate_span(q, text or "")
    if not sp or "{{" not in text:
        return False
    sent = context_sentence(sp, text)[0]
    for m in re.finditer(r"\{\{(.*?)\}\}", sent, re.S):
        if date_only_block(m.group(1), sent[:m.start()]) and B198_UNTIL.search(sent[:m.start()]) and re.search(r"\[[^\[\]]*\]\s*$", sent[:m.start()]):
            return bool((agency and agency != "Unspecified") or sunset_holder(text[:1500]))
    return False


def b_new_matter(q, text):
    """Dry run: the quote's sentence overlaps {{ }} new matter, or the law has no markers (wholly new)."""
    if not text or "{{" not in text:
        return True
    sp = locate_span(q, text)
    if not sp:
        return False
    return in_braces(*context_sentence(sp, text)[1], text)


def part1_restore(d, text, stored, not_real):
    """Dry run over one data/dropped row: 'B108' / 'B247' / 'B198' when the gate change would keep it, else None. `stored` = [(agency, quote)] of the law's stored records,
    `not_real` = quotes of gold items with status not_real. A row needs a resolved government holder; B108 and B247 need an operative modal; none may repeat a stored record or a not_real verdict."""
    q, ag, rule = d.get("quote") or "", d.get("agency"), d.get("rule")
    if not q or not ag or ag == "Unspecified":
        return None
    if rule == "deadline_split" and APPLY_B108 and b108_no_deadline(q):
        tag = "B108"
    elif rule == "instrument_term" and "(N1" not in (d.get("reason") or "") and APPLY_B247 and b247_gov_subject(q) and not B247_BAD.search(ag):          # a holder that is a person or entity-or-person is private
        tag = "B247"
    elif rule == "designation_no_actor" and APPLY_B198 and b198_sunset_item(q, text, ag):
        tag = "B198"
    else:
        return None
    if tag != "B198" and not MODAL_SENT.search(q):
        return None
    if not b_new_matter(q, text):
        return None
    if any(a == ag and same_provision(q, sq) for a, sq in stored) or any(same_provision(q, nq) for nq in not_real):
        return None
    return tag
# M11 (Oct 11 2026): "will" + report/submit/provide/publish/notify/post with a government noun as the subject is a duty modal
WILL_DUTY = re.compile(r"\b(?:the|a|an|each|such)\s+(?:[\w'-]+\s+){0,3}?(?:" + GOV_ACTOR.pattern[3:-3] + r")(?:\s+of\s+(?:the\s+)?[\w'-]+(?:\s+[\w'-]+){0,3}?)?\s+will\s+(?:also\s+)?(?:report|submit|provide|publish|notify|post)\b", re.I)
DEFINITIONAL = re.compile(r"^\W*(?:the term|as used in|for (?:the )?purposes of)\b", re.I)
SKIP_SENT = re.compile(r"\btake effect\b|\bshall have become a law\b|\bis hereby repealed\b", re.I)


FUNCTION_ITEM = re.compile(r"^\W*(?:\d+(?:-\w+)?\.\s*)?(?:\(\w{1,4}\)\s*)?(?:\{\{)?\s*To [a-z]{3,}\b")
PRIVATE_SENT = re.compile(r"\b(?:bar association|attorney[- ]client|privilege[ds]?|physician[- ]patient|licensee|policyholder)\b", re.I)


def _subdivisions(text):
    """[(start, end)] of each numbered subdivision paragraph run ('5-a. ...') up to the next one or the next act section."""
    marks = [m.start() for m in re.finditer(r"(?m)^\W*(?:\{\{)?\s*\d+(?:-\w+)?\.\s|^(?:§|Section)\s*\d+\.", text)] + [len(text)]
    return list(zip(marks[:-1], marks[1:]))


def sentences_with_offsets(text):
    """[(start, end, sentence)] over the whole marked text, split at sentence ends, paragraph breaks and list items."""
    out, pos = [], 0
    for m in list(re.finditer(BOUNDARY, text)) + [None]:
        end = (m.start() + 1) if m else len(text)
        seg = text[pos:end]
        if seg.strip():
            out.append((pos, end, seg.strip()))
        pos = m.end() if m else len(text)
    return out


def _covered(sent_span, spans):
    return any(a < sent_span[1] and b > sent_span[0] for a, b in spans)


def recall_flags(key, text, records, dropped):
    """The reasons this law should be re-asked (empty list: none). Checks a, b, c of phase 3c."""
    spans = []
    for q in [r.get("quote") or "" for r in records] + [d.get("quote") or "" for d in dropped]:
        sp = locate_span(q, text)
        if sp:
            spans.append(sp)
    iv = braced_intervals(text)
    sents = sentences_with_offsets(text)
    flags = []
    subs = _subdivisions(text)
    rec_quotes = [(locate_span(r.get("quote") or "", text), r.get("quote") or "") for r in records]

    def _parallel(a, b, t):
        """re-ask noise: the sentence shares a subdivision with a stored record and repeats its wording (parallel sentences of one provision)."""
        for (sa, sb) in subs:
            if sa <= a < sb:
                return any(sp and sa <= sp[0] < sb and overlap(t, q) >= 0.4 for sp, q in rec_quotes)
        return False
    # a. new matter that is only digits, dates and amounts: fewer extends_existing records than amended clauses
    blocks = [m.group(1) for m in re.finditer(r"\{\{(.*?)\}\}", text, re.S)]
    if blocks and all(_only_extension(b) for b in blocks):
        clauses = [(a, b, t) for a, b, t in sents if any(x < b and y > a for x, y in iv)]
        n_ext = sum(1 for r in records if r.get("extends_existing"))
        if n_ext < len(clauses) <= 30:
            miss = [t for a, b, t in clauses if not _covered((a, b), spans)]
            flags.append({"check": "a_numbers_only_fewer_extends", "detail": "%d amended clauses, %d extends_existing records" % (len(clauses), n_ext), "sentences": miss[:12]})
    # b. modal sentences inside new matter versus records
    modal = []
    for a, b, t in sents:
        hdr_sec = section_of_span((a, b), text)[0]
        new = any(x < b and y > a for x, y in iv) or (hdr_sec is not None and not AMENDED.search(hdr_sec))
        ms = MODAL_SENT.search(t)
        if (new and ms and not SKIP_SENT.search(t) and not EXEMPT_RE.search(t) and not DEFINITIONAL.search(t) and len(t) > 30
                and GOV_ACTOR.search(t[max(0, ms.start() - 140):ms.start()] or t[:ms.start()])
                and not PRIVATE_SENT.search(t)):
            modal.append((a, b, t))
        elif new and FUNCTION_ITEM.match(t) and len(t) > 30 and not SKIP_SENT.search(t):
            modal.append((a, b, t))             # a functions-list item ("{{To carry out investigations ...}}"): the actor sits in the lead-in
    if 2 <= len(modal) <= 40:           # a law with hundreds of sentences (a repeal act, an appropriation) is not re-asked
        unc = [t for a, b, t in modal if not _covered((a, b), spans) and not _parallel(a, b, t)]
        cov = 1 - len(unc) / len(modal)
        if cov < 0.8:
            flags.append({"check": "b_modal_sentence_coverage", "detail": "%d of %d new-matter shall/may sentences covered (%.0f%%)" % (len(modal) - len(unc), len(modal), 100 * cov), "sentences": unc[:12]})
    # c. a list lead-in with items but fewer records than items
    paras = [(m.start(), m.end()) for m in re.finditer(r"[^\n]+", text)]
    k = 0
    while k < len(paras):
        a, b = paras[k]
        para = text[a:b]
        if re.search(r":\s*(?:\}\})?\s*$", para) and MODAL_SENT.search(para) and GOV_ACTOR.search(para):
            items = []
            j = k + 1
            while j < len(paras) and ITEM_LABEL.match(text[paras[j][0]:paras[j][1]]):
                items.append(paras[j]); j += 1
            if len(items) >= 2 and sum(len(text[x:y].split()) for x, y in items) / len(items) >= 7:     # sentences, not a list of names
                missing = [text[x:y] for x, y in items if not _covered((x, y), spans)]
                if missing:
                    flags.append({"check": "c_list_items_fewer_records", "detail": "%d items, %d without a record" % (len(items), len(missing)),
                                  "lead_in": re.sub(r"\s+", " ", para)[:300], "sentences": missing[:12]})
            k = j
        else:
            k += 1
    # e. (J4, Oct 9 2026) an application-window or time-limit change in an amended clause ('until March first, two thousand [eleven] {{fifteen}}')
    #    and a new-matter 'At any time after ...' power whose subject is not a body: neither is caught by b, so ask for it
    cand = []
    for a, b, t in sents:
        seg = text[a:b]
        if _covered((a, b), spans):
            continue
        if (re.search(r"\[[^\[\]]+\]\s*\{\{[^{}]+\}\}", seg) and re.search(r"\b(?:until|through|prior to|on or before|no later than|not later than)\b[^\[\]{}]{0,60}[\[{]", seg, re.I)
                and re.search(r"\b(?:may|shall)\b", t) and not SKIP_SENT.search(t)):
            cand.append(t)
        elif (any(x < b and y > a for x, y in iv) and re.match(r"^\W*(?:\{\{)?\W*(?:\(\w{1,4}\)\s*)?at any time (?:after|before|prior to|during)\b", t, re.I)
                and re.search(r"\bmay\b", t) and not SKIP_SENT.search(t)):
            cand.append(t)
    if cand:
        flags.append({"check": "e_window_or_timing_power", "detail": "%d application-window or timing sentences without a record" % len(cand), "sentences": cand[:12]})
    # J5 (Oct 10 2026): a list entry or designation dropped for having no actor, whose own words name a government body or officer
    des = [d.get("quote") or "" for d in dropped if d.get("rule") == "designation_no_actor"
           and (DROPPED_GOV_SUBJECT.search(d.get("quote") or "") or re.match(r"\W*to\s", d.get("quote") or "", re.I))]
    if des:
        flags.append({"check": "dropped_designation_with_actor", "detail": "%d dropped list entries or designations that name a government body or officer" % len(des), "sentences": des[:12]})
    # O7 (Oct 16 2026): an imperative list item with no granting lead-in, dropped for having no actor
    imp = [d.get("quote") or "" for d in dropped if d.get("rule") == "designation_no_actor" and IMPERATIVE_ITEM.match(d.get("quote") or "")]
    if imp:
        flags.append({"check": "imperative_item_no_lead_in", "detail": "%d dropped imperative list items with no granting lead-in" % len(imp), "sentences": imp[:12]})
    # J6: an applicability sentence dropped by the exemption gate whose new matter is a date or number (a sunset extension, not an exemption)
    ext = []
    for d in dropped:
        if d.get("rule") != "exemption_or_applicability":
            continue
        sp = locate_span(d.get("quote") or "", text)
        if not sp:
            continue
        sent = context_sentence(sp, text)[0]
        blocks = [m.group(1) for m in re.finditer(r"\{\{(.*?)\}\}", sent, re.S)]
        if blocks and APPLIES_RE.search(sent) and all(_only_extension(b) for b in blocks):
            ext.append(d.get("quote") or "")
    if ext:
        flags.append({"check": "exemption_sunset_extension", "detail": "%d dropped applicability sentences whose new matter is only a date or number" % len(ext), "sentences": ext[:12]})
    return flags


IDENTIFIABLE_UNSPECIFIED = re.compile(r"\bcourts?\b|\bcompacting\s+states?\b|\bmember\s+states?\b|\bdetaining\s+authority\b", re.I)
COMPOUND_LOCAL = re.compile(r"\b(?:town|city|village|county)\b[^;]*?\band\b[^;]*?\b(?:district|authority|agency|corporation)\b", re.I)
PRE_2017 = range(2009, 2017)
APPLY_M31 = True
APPLY_V1 = APPLY_V2 = APPLY_V3 = True        # Oct 20 2026 closing fixes; a rule dropping over 40 records database-wide is set False
APPLY_P1 = APPLY_P2 = APPLY_P3 = APPLY_P4 = APPLY_P5 = True          # Oct 29 2026 night gate fixes; a rule dropping over 40 records database-wide is set False
APPLY_W3 = True          # Oct 20 2026
APPOINT_RE = re.compile(r"\bthe\s+governor\s+shall\s+appoint|\bshall\s+be\s+appointed\s+by\s+the\s+governor|\bmembers?\s+(?:of\s+[^.;]{0,60}?)?shall\s+be\s+appointed", re.I)
APPLY_V1B = True   # Oct 21 2026: on after adjudication; dry run 44 drops (37 V1 + 7 V1B), all criteria or content sub-items; cap exceeded by 4 knowingly        # V1 with 'shall determine whether:' / 'shall consider:' leads: with it V1 drops 41 (over the 40 cap) and 2 gold-real items
APPLY_N1 = APPLY_N2 = APPLY_N3 = APPLY_N5 = True        # Oct 19 2026 closing fixes; a rule dropping over 40 records database-wide is set False
APPLY_U1 = APPLY_U4 = APPLY_U5 = APPLY_U6 = APPLY_U7 = APPLY_U9 = True        # Oct 19 2026 fixes
APPLY_M35 = APPLY_M36 = APPLY_M37 = APPLY_M38 = APPLY_M39 = APPLY_M41 = APPLY_J15 = True        # Oct 15 2026 fixes; each can be switched off on its own
DROPPED_GOV_SUBJECT = re.compile(r"\b(?:trustees?|board|commissioner|university|department|authority|council|office)\b", re.I)
APPLIES_RE = re.compile(r"\bshall (?:not )?(?:only )?(?:be applicable|apply)\b|\b(?:does|do) not apply\b", re.I)


APPROVER_BEFORE = re.compile(r"(?:\bapproved\s+by|\bsubject\s+to\s+the\s+(?:prior\s+|written\s+)?approval\s+of|\bwith\s+the\s+(?:prior\s+|written\s+)?approval\s+of|\bupon\s+(?:the\s+)?approval\s+by|\bwith\s+the\s+(?:prior\s+|written\s+)?consent\s+of\s+(?:the\s+[\w' -]{3,40}?\s+and\s+)?)\s*(?:the\s+)?$", re.I)


def approver_only_actor(r):
    """J9: every mention of the record's actor_raw in its quote follows an approval phrase."""
    actor = re.sub(r"^(?:the|a|an|such|each|any)\s+", "", (r.get("actor_raw") or "").strip().lower())
    q = r.get("quote") or ""
    if len(actor) < 4:
        return False
    low = q.lower()
    hits = [m.start() for m in re.finditer(re.escape(actor), low)]
    if not hits and actor.endswith(" of the city of new york"):        # X1b: 'the comptroller of such city' restates 'the comptroller of the city of New York'
        hits = [m.start() for m in re.finditer(re.escape(actor[:-len(" of the city of new york")] + " of such city"), low)]
    return bool(hits) and all(APPROVER_BEFORE.search(q[max(0, h - 60):h]) for h in hits)


AID_RECIPIENT = re.compile(r"\bshall\s+be\s+(?:awarded|apportioned\s+and\s+paid|paid)\b(?!\s+(?:over|into|out|by|through|in\s+advance|on\s+the\s+(?:audit|warrant)))|\bshall\s+(?:also\s+)?receive\b[^.;]{0,120}\b(?:aid|payments?|grants?)\b", re.I)


def aid_recipient_actor(r):
    """J11 (Oct 13 2026): actor_raw is the government that RECEIVES the money ('surviving municipalities ... shall be awarded additional
    annual aid'): the recipient names the subject of a passive award or payment, the payer is the acting body."""
    q = r.get("quote") or ""
    m = AID_RECIPIENT.search(q)
    actor = re.sub(r"^(?:the|a|an|such|each|any)\s+", "", (r.get("actor_raw") or "").strip().lower())
    return bool(m and actor and actor in q[:m.start()].lower() and GOV_ACTOR.search(actor) and
                not re.search(r"\b(?:by|from)\s+(?:the\s+)?" + re.escape(actor), q[:m.start()].lower()))


APPLY_B63B = True         # Nov 12 2026 (B63b, recall audit class 9): designation_no_actor does not fire when the quote names its designator and the record's actor is that designator; 'X may exempt from disclosure' is the body's power, not an applicability clause
B63B_DESIGNATOR = re.compile(r"\b(?:designated|selected|appointed|approved)\s+by\s+(?:the\s+|such\s+)?((?:[\w'-]+\s+){0,2}?[\w'-]+)", re.I)
B63B_MAY_EXEMPT = re.compile(r"\b(?:[\w'-]+\s+){1,8}?(?:in\s+(?:its|his|her|their)\s+\w+\s+)?may\s+exempt\s+[^.;]{0,160}?\bfrom\b", re.I)


APPLY_B63B_DES = False    # OFF: the designator half of B63b kept 3 fragments (a sign format, a newspaper, an appropriation) that are not records; the 'may exempt' half is the flag above


def b63b_designator_named(o, q):
    """B63b: 'to be designated by the county clerk ...' where the record's own actor is that clerk: the designator acts, so the entry is a record."""
    if not APPLY_B63B_DES:
        return False
    actor = re.sub(r"^(?:the|a|an|such|each|any)\s+", "", (o.get("actor_raw") or "").strip().lower())
    if not actor or not GOV_ACTOR.search(actor):
        return False
    for m in B63B_DESIGNATOR.finditer(q):
        d = re.sub(r"^(?:the|such)\s+", "", m.group(1).strip().lower())
        if GOV_ACTOR.search(d) and (d in actor or actor in d or d.split()[0] in actor.split()):
            return True
    return False


JOINT_OPINION = re.compile(r"\bin\s+the\s+(?:opinion|discretion|judgment)\s+of\s+(?:the\s+)?([\w'-]+(?:\s+[\w'-]+){0,6}?)\s+and\s+(?:of\s+)?(?:the\s+)?([\w'-]+(?:\s+[\w'-]+){0,6}?)(?=\s*[,;.]|\s+(?:such|that|the|it)\b)", re.I)
JOINT_MODAL = re.compile(r"\b(?:the\s+)?([\w'-]+(?:\s+[\w'-]+){0,5}?)\s+and\s+(?:the\s+)?([\w'-]+(?:\s+[\w'-]+){0,5}?)\s+(?:may|shall)\b", re.I)


def joint_actor_single(r, records):
    """J13 (Oct 14 2026): the quote vests the power or duty jointly in two officials ('in the opinion of the director of the budget and the
    director of employee relations', 'the A and the B may') but the record names only one and no sibling record carries the same quote."""
    q = r.get("quote") or ""
    actor = re.sub(r"^(?:the|a|an|such|each|any)\s+", "", (r.get("actor_raw") or "").strip().lower())
    if not actor or any(x is not r and x.get("quote") == q for x in records):
        return False
    for rx in (JOINT_OPINION, JOINT_MODAL):
        m = rx.search(q)
        if not m:
            continue
        pa, pb = m.group(1).strip().lower(), m.group(2).strip().lower()
        if not (GOV_ACTOR.search(pa) and GOV_ACTOR.search(pb)) or pa == pb:
            continue
        ha, hb = actor in pa or pa in actor, actor in pb or pb in actor
        if ha != hb:
            return True
    return False


APPLY_B63C = False        # Nov 12 2026 (B63c, recall audit class 5): a sentence whose subject joins two named government bodies ('The department and the division shall: ...') gets one record per named actor; the missing partner is appended as a copy that runs the whole pipeline with its own actor_raw
B63C_SUBJECT = re.compile(r"^\W*(?:\{\{)?\s*(?:the\s+)?([\w'-]+(?:\s+[\w'-]+){0,5}?)\s+and\s+(?:the\s+)?([\w'-]+(?:\s+[\w'-]+){0,5}?)\s+(?:may|shall)\b", re.I)


B63C_BAD = re.compile(r"\b(?:provided|that|when|within|issuing|selling|vice|chairperson|chairman|receive|whom|which)\b", re.I)


def b63c_partner(o):
    """B63c: the other named actor of a joint-subject sentence the record names only one of, else None. The two bodies open the quote as its subject (a mid-sentence 'and' is not a joint subject)."""
    if not APPLY_B63C:
        return None
    q = o.get("quote") or ""
    actor = re.sub(r"^(?:the|a|an|such|each|any)\s+", "", (o.get("actor_raw") or "").strip().lower())
    m = B63C_SUBJECT.match(q)
    if not actor or not m:
        return None
    pa, pb = m.group(1).strip(), m.group(2).strip()
    if not (GOV_ACTOR.search(pa) and GOV_ACTOR.search(pb)) or pa.lower() == pb.lower():
        return None
    if B63C_BAD.search(pa) or B63C_BAD.search(pb) or re.match(r"(?i)(?:and|or)\b", pa):
        return None          # a clause, a list or a position pair, not two bodies
    ha, hb = actor in pa.lower() or pa.lower() in actor, actor in pb.lower() or pb.lower() in actor
    if ha == hb:
        return None
    return pb if ha else pa


def b63c_split(res, law_key):
    """B63c: append one copy per missing joint actor to the law's answer list (ids continue after the last, so no stored id moves). Returns the copies."""
    if not APPLY_B63C:
        return []
    obs = res["obligations"]
    taken = {o.get("quote") for o in obs}
    top = max([int(o["obligation_id"].rsplit("-", 1)[1]) for o in obs if re.search(r"-\d+$", o.get("obligation_id") or "")] or [0])
    added = []
    for o in list(obs):
        other = b63c_partner(o)
        if not other or any(x is not o and x.get("quote") == o.get("quote") and re.sub(r"^(?:the|a|an|such|each|any)\s+", "", (x.get("actor_raw") or "").strip().lower()) == re.sub(r"^(?:the|a|an|such|each|any)\s+", "", other.lower()) for x in obs):
            continue
        top += 1
        c = dict(o)
        c.update(obligation_id="%s-%02d" % (law_key, top), actor_raw="the " + other if not re.match(r"(?i)^(?:the|a|an)\s", other) else other,
                 agency="Unspecified", agency_full="Unspecified", agency_matched=False, agency_unit=None, agency_group=None, jurisdiction=None, agency_org_type=None,
                 joint_actor_split_from=o["obligation_id"])
        added.append(c)
    obs.extend(added)
    return added


NARROW_MUNICIPALITY = re.compile(r"[\"“”']municipalit(?:y|ies)[\"“”']\s+(?:shall\s+)?means?\s+[^.;]{0,200}?(?:located\s+in\s+(?:the\s+)?count(?:y|ies)\s+of|within\s+(?:the\s+)?count(?:y|ies)\s+of|population\s+of|having\s+a\s+population)", re.I)


def mandatory_drop_flags(text, dropped):
    """T8 (Oct 18 2026): a designation_no_actor drop whose list lead-in is mandatory ('the department shall determine whether:') may be a duty item. Flag only."""
    qs = []
    for d in dropped:
        if d.get("rule") != "designation_no_actor":
            continue
        sp = locate_span(d.get("quote") or "", text)
        lead = list_item_lead(sp, text) if sp else None
        if lead and lead_in_makes_duty(lead):
            qs.append(d.get("quote") or "")
    if not qs:
        return []
    return [{"check": "mandatory_lead_in_item_dropped", "detail": "%d dropped list items sit under a mandatory lead-in" % len(qs), "sentences": qs[:12]}]


def judgment_flags(text, records):
    """J1-J3 (Oct 9 2026): judgment classes the audits confirmed. Each returns the record's quote so the re-ask packet carries the sentence."""
    flags = []
    single = [r for r in records if agency_resolve_nys.STATE_ACTOR.match(re.sub(r"\s+", " ", (r.get("actor_raw") or "").strip(" .,;:")))
              and r.get("agency") not in (None, "Unspecified", "State agencies", "All agencies", "Governor")]
    if single:      # T6 (Oct 18 2026): 'the state' resolved to one named agency; re-ask whether the quote names it
        flags.append({"check": "state_as_single_agency", "detail": "%d records whose actor_raw is only 'the state' but resolved to one named agency" % len(single),
                      "sentences": [r["quote"] for r in single][:12]})
    ps = [r for r in records if PASSIVE_SUBJECT.match((r.get("actor_raw") or "").strip())]
    if ps:
        flags.append({"check": "passive_subject_actor", "detail": "%d records whose actor_raw is the passive subject of the sentence, not the acting body" % len(ps),
                      "sentences": [r["quote"] for r in ps][:12]})
    only = []
    for r in records:
        try:
            sess = int(r.get("session"))
        except (TypeError, ValueError):
            continue
        if sess not in PRE_2017:
            continue
        sp = locate_span(r.get("quote") or "", text)
        if not sp:
            continue
        blocks = [m.group(1) for m in re.finditer(r"\{\{(.*?)\}\}", text, re.S) if m.start() < sp[1] and m.end() > sp[0]]
        if len(blocks) != 1:
            continue
        toks = re.findall(r"[A-Za-z0-9$%]+", blocks[0])
        if (len(toks) == 1 and toks[0].isalpha() and toks[0].lower() not in _NUMW | _DATEW
                and not re.fullmatch(r"(?i)[ivxlcdm]{1,4}", toks[0])):
            only.append(r["quote"])
    if only:
        flags.append({"check": "condition_only_new_matter", "detail": "%d records whose only new matter is one word (%s): check the record is a duty and not an existing one" % (len(only), "a changed condition or term"),
                      "sentences": only[:12]})
    if "{{" in text:        # M6: an extension record whose quote could not be moved onto the new matter
        outside = []
        for r in records:
            if r.get("extends_existing") and not r.get("quote_relocated") and not r.get("lead_in_existing") and not r.get("kind_from_lead_in"):
                sp = locate_span(r.get("quote") or "", text)
                if sp and not in_braces(sp[0], sp[1], text):
                    outside.append(r["quote"])
        if outside:
            flags.append({"check": "quote_outside_new_matter", "detail": "%d extension records whose quote sits in unchanged text, not in the new matter" % len(outside),
                          "sentences": outside[:12]})
    ap = [r for r in records if approver_only_actor(r)]
    if ap:        # J9 (Oct 13 2026)
        flags.append({"check": "approver_as_actor", "detail": "%d records whose actor_raw appears in the quote only as the approver ('approved by X'): the acting body is the one whose action X approves" % len(ap),
                      "sentences": [r["quote"] for r in ap][:12]})
    ar_ = [r for r in records if aid_recipient_actor(r)]
    if ar_:        # J11 (Oct 13 2026)
        flags.append({"check": "aid_recipient_as_actor", "detail": "%d records whose actor_raw is the government that receives the aid or payment: the acting body is the one that pays or awards it" % len(ar_),
                      "sentences": [r["quote"] for r in ar_][:12]})
    jo = [r for r in records if joint_actor_single(r, records)]
    if jo:        # J13 (Oct 14 2026)
        flags.append({"check": "joint_actor_single", "detail": "%d records whose quote vests the power or duty in two named officials but the record names one: one record per named agency" % len(jo),
                      "sentences": [r["quote"] for r in jo][:12]})
    if APPLY_J15 and NARROW_MUNICIPALITY.search(text or ""):        # J15 (Oct 15 2026)
        mu = [r for r in records if r.get("agency") == "Municipalities (all)" and not r.get("agency_unit")]
        if mu:
            flags.append({"check": "municipality_defined_narrowly", "detail": "%d records resolved to all municipalities, but the law defines 'municipality' as a specific county, city or population class: name that class as the actor" % len(mu),
                          "sentences": [r["quote"] for r in mu][:12]})
    ia = [r for r in records if IDENTIFIABLE_UNSPECIFIED.search(r.get("actor_raw") or "") and r.get("agency") == "Unspecified"]
    if ia:        # J17 (Oct 16 2026)
        flags.append({"check": "identifiable_actor_unspecified", "detail": "%d records stored with agency Unspecified whose actor_raw names an identifiable body (a court, the compacting or member states, the detaining authority)" % len(ia),
                      "sentences": [r["quote"] for r in ia][:12]})
    lb = [r for r in records if (r.get("agency_source") == "named_body" and r.get("jurisdiction") == "local")
          or (r.get("actor_source") == "model_resolved" and r.get("agency_org_type") == "named body")]
    if lb:        # S7 (Oct 17 2026)
        flags.append({"check": "local_body_unresolved", "detail": "%d records whose acting body is stored under its own name because the crosswalk has no code for it: name the body and the local government (county, town, city) it belongs to" % len(lb),
                      "sentences": [r["quote"] for r in lb][:12]})
    if APPLY_W3:          # W3 (Oct 20 2026): the new matter has the governor or the act appoint members, and no stored record is an appointment duty
        if not any(r.get("deliverable_type") == "designation or staffing" or re.search(r"appoint", r.get("quote") or "", re.I) for r in records):
            iv = braced_intervals(text) if "{{" in text else None
            ap = [t for a, b, t in sentences_with_offsets(text)
                  if APPOINT_RE.search(t) and (iv is None or any(x < b and y > a for x, y in iv))]
            if ap:
                flags.append({"check": "appointment_duty_missing", "detail": "the new matter has appointments by the governor or of members, and no stored record is an appointment duty",
                              "sentences": [re.sub(r"\s+", " ", t).strip() for t in ap][:6]})
    comp = [r for r in records if COMPOUND_LOCAL.search(r.get("actor_raw") or "")]
    if comp:
        flags.append({"check": "compound_local_actor", "detail": "%d records whose actor_raw joins a locality and a named district or authority: one record each" % len(comp),
                      "sentences": [r["quote"] for r in comp][:12]})
    return flags


# Oct 19 2026: checks that only re-state a mechanical condition (gate, resolver or crosswalk work, or a quote the Oct 15
# relocation already fixes) do not queue a re-ask; they are written to data/mechanical_flags/{Y}.json instead.
MECHANICAL_CHECKS = frozenset({"quote_outside_new_matter", "imperative_item_no_lead_in", "state_as_single_agency",
                               "local_body_unresolved", "mandatory_lead_in_item_dropped"})


def split_mechanical(entries):
    """({key: entry} with only re-ask reasons, {key: entry} with only the mechanical reasons); a law with no re-ask reason leaves the first."""
    keep, mech = {}, {}
    for k, e in entries.items():
        a = [r for r in e["reasons"] if r.get("check") not in MECHANICAL_CHECKS]
        b = [r for r in e["reasons"] if r.get("check") in MECHANICAL_CHECKS]
        if a:
            keep[k] = dict(e, reasons=a)
        if b:
            mech[k] = dict(e, reasons=b)
    return keep, mech


REASK_HISTORY = DATA / "reask_history.json"     # Oct 29 2026: {law: {count, last_tag, checks, sentences, answered}}; a re-asked law is not re-queued for the same uncovered text
APPLY_REQUEUE_CAP = True          # Nov 6 2026
REQUEUE_CAP_COUNT = 4
ALWAYS_REQUEUE = frozenset({"audit_confirmed_miss"} if APPLY_B43 else {"audit_confirmed_miss", "sunset_extension_unnamed_holder"})
JUDGMENT_REQUEUE_MAX_COUNT = 1                    # a judgment flag queues a law once more after its first re-ask, never after the second


def load_reask_history(path=None):
    path = path or REASK_HISTORY
    return json.loads(path.read_text()) if path.exists() else {}


def _norm_sent(s):
    return re.sub(r"\s+", " ", s or "").strip()


def update_reask_history(packets_root=None, entries=None, path=None, read_path=None):
    """Count each results_reask answer once (keyed by file mtime), recording the checks and sentences of the reasons it answered.
    Run at ingest BEFORE build_reask rewrites data/reask, so `entries` (load_reask()) still hold the reasons that were asked. Returns the history."""
    path = path or REASK_HISTORY
    packets_root = Path(packets_root) if packets_root else HERE / "cache" / "packets"
    entries = load_reask() if entries is None else entries
    hist = load_reask_history(read_path or path)
    for f in sorted(packets_root.glob("*/results_reask/*.json")):
        k, mt = f.stem, int(f.stat().st_mtime)
        h = hist.get(k)
        if h and h.get("answered") == mt:
            continue
        tf = f.parent.parent / "reask" / (k + ".tag")
        rs = (entries.get(k) or {}).get("reasons", [])
        sents = sorted(set((h or {}).get("sentences", [])) | {_norm_sent(x) for r in rs for x in r.get("sentences", [])})
        hist[k] = {"count": (h["count"] if h else 0) + 1, "last_tag": tf.read_text().strip() if tf.exists() else (h or {}).get("last_tag", "unknown"),
                   "checks": sorted(set((h or {}).get("checks", [])) | {r.get("check") for r in rs}), "sentences": sents, "answered": mt}
    path.parent.mkdir(parents=True, exist_ok=True)
    dump_atomic(hist, path, indent=1, ensure_ascii=False)
    return hist


def apply_reask_history(fl, h):
    """(kept, suppressed) reasons for a law with history h ({count, sentences}). Count 0: everything kept.
    Coverage checks (a_..e_) stay only with a sentence not in the previous re-ask; judgment flags stay while count <= 1; ALWAYS_REQUEUE checks always stay."""
    if not h or h.get("count", 0) < 1:
        return fl, []
    prev = {_norm_sent(x) for x in h.get("sentences", [])}
    kept, sup = [], []
    for r in fl:
        c = r.get("check") or ""
        if c in ALWAYS_REQUEUE:
            if APPLY_REQUEUE_CAP and h["count"] >= REQUEUE_CAP_COUNT:          # Nov 6 2026: 2017-A6893 was re-asked 8 nights running with no change
                sup.append({"check": "requeue_capped_after_%d" % h["count"], "detail": "%s not re-queued after %d re-asks" % (c, h["count"]),
                            "sentences": list(r.get("sentences", [])), "reasons": [r]})
            else:
                kept.append(r)
        elif re.match(r"^[a-e]_", c):
            (kept if any(_norm_sent(x) not in prev for x in r.get("sentences", [])) else sup).append(r)
        else:
            (kept if h["count"] <= JUDGMENT_REQUEUE_MAX_COUNT else sup).append(r)
    return kept, sup


def build_reask(todo, duties, powers, mechanical=None, history=None):
    """data/reask.json content: {key: {reasons: [...]}} for the laws whose recall checks flag.
    Mechanical-only reasons (MECHANICAL_CHECKS) are left out and, when a dict is passed as `mechanical`, collected there."""
    by_law = defaultdict(list)
    for o in duties + powers:
        by_law[o["matter_id"]].append(o)
    drops = defaultdict(list)
    for d in DROPPED:
        if not (d.get("rule") or "").startswith("excluded_"):        # R3: excluded records are listed for audit but do not count as covered sentences for recall
            drops[d["matter_id"]].append(d)
    out, suppressed = {}, {}
    history = load_reask_history() if history is None else history
    manual = json.loads(REASK_MANUAL.read_text()) if REASK_MANUAL.exists() else {}
    manual_confirmed = json.loads(REASK_MANUAL_DATA.read_text())["laws"] if REASK_MANUAL_DATA.exists() else {}
    for law, text in todo:
        if not (EXTRACTED / (law["key"] + ".json")).exists():
            continue                     # no answer yet: nothing to re-ask (it is still unanswered, not under-covered)
        fl = recall_flags(law["key"], text, by_law.get(law["key"], []), drops.get(law["key"], []))
        unres = [r for r in by_law.get(law["key"], []) if r.get("actor_unresolved") and not GOV_ACTOR.search(r.get("actor_raw") or "")]
        if unres:      # fix 2b: a passive-subject actor no rule could resolve: ask the model who acts
            fl.append({"check": "d_actor_unresolved", "detail": "%d records whose acting body could not be resolved" % len(unres),
                       "sentences": [r["quote"] for r in unres][:12]})
        fl += judgment_flags(text, by_law.get(law["key"], []))
        fl += mandatory_drop_flags(text, drops.get(law["key"], []))      # T8
        if law["key"] in SUNSET_UNNAMED and not APPLY_B43:          # U1 (B43: unnamed holders are stored, not re-asked): an earlier chapter's sunset moved, and the title names no single government body
            su = SUNSET_UNNAMED[law["key"]]
            fl.append({"check": "sunset_extension_unnamed_holder", "detail": "the law moves a sunset date in an earlier chapter and its title names no single holder: %s" % su["title"],
                       "sentences": [su["sentence"]], "title": su["title"]})
        if law["key"] in manual:     # fix 11: missed items the audits found
            sents = []
            for frag in manual[law["key"]]:
                sp = locate_span(frag.split("...")[0], text)
                sents.append(re.sub(r"\s+", " ", context_sentence(sp, text)[0]).strip() if sp else frag)
            fl.append({"check": "audit_missed", "detail": "provisions the blind audits found missing", "sentences": sents})
        if law["key"] in manual_confirmed:     # J7: data/reask_manual.json, merged on every ingest
            sents = []
            for it in manual_confirmed[law["key"]]:
                if it["sentence"] not in sents:
                    sents.append(it["sentence"])
            fl.insert(0, {"check": "audit_confirmed_miss", "detail": "%d provisions the nightly audits confirmed missing (%s)" % (len(sents), ", ".join(sorted({it["night"] for it in manual_confirmed[law["key"]]}))),
                       "sentences": sents})
        h = history.get(law["key"])
        fl, sup = apply_reask_history(fl, h)
        if sup:
            suppressed[law["key"]] = {"reasons": [{"check": "reask_suppressed_after_%d" % h["count"], "detail": "%d reasons not re-queued after %d re-ask(s): %s" % (len(sup), h["count"], ", ".join(r["check"] for r in sup)),
                                                    "sentences": [x for r in sup for x in r.get("sentences", [])][:12], "suppressed": sup}]}
        if fl:
            out[law["key"]] = {"reasons": fl}
    out, mech = split_mechanical(out)
    for k, e in suppressed.items():     # nothing is lost: the suppressed reasons live with the mechanical flags
        mech.setdefault(k, {"reasons": []})["reasons"] += e["reasons"]
    if mechanical is not None:
        mechanical.update(mech)
    return out


def load_reask():
    """All per-session re-ask files merged: {key: entry}."""
    out = {}
    for f in sorted((DATA / "reask").glob("*.json")):
        out.update(json.loads(f.read_text())["laws"])
    return out


def reask_instruction(entry):
    sents = []
    for r in entry["reasons"]:
        for t in r["sentences"]:
            t = re.sub(r"\{\{|\}\}", "", re.sub(r"\s+", " ", t)).strip()[:300]
            if t not in sents:
                sents.append(t)
    lead = [r.get("lead_in") for r in entry["reasons"] if r.get("lead_in")]
    return ("ADDITIONAL INSTRUCTION. A first pass over this law missed some provisions. The law's new matter also contains these sentences:\n"
            + "\n".join("%d. %s" % (i, t) for i, t in enumerate(sents[:15], 1))
            + ("\n(List entries above belong to the lead-in: " + lead[0] + ")" if lead else "")
            + "\nRecord each of them that is a duty or power of a government actor, with the same fields and the same rules as above. "
              "Quote each verbatim from the law text. Record nothing else, and nothing that is only an exemption, a condition or a definition.")


def merge_reask(todo, results_dir, model):
    """Merge results/<key>__reask.json answers into cache/extracted/<key>.json (ids continue; the dedup gate runs at build)."""
    n = 0
    for law, text in todo:
        rp = results_dir / (law["key"] + "__reask.json")
        cp = EXTRACTED / (law["key"] + ".json")
        if not rp.exists() or not cp.exists():
            continue
        raw = json.loads(rp.read_text())
        if not eo.validate_against_schema(raw, SCHEMA):
            continue
        for o in raw.get("obligations", []):
            eo._offset_to_days(o.get("deadline"))
        raw["effective_clause"] = {"kind": "other", "offset_days": None, "fixed_date": None, "text": ""}
        res2 = eo.finalize_extraction(raw, law, text, eo.operative_text(text), LOOKUP, BY_CANON, model)
        res = json.loads(cp.read_text())
        base = len(res["obligations"])
        for i, (o, ro) in enumerate(zip(res2["obligations"], raw["obligations"]), 1):
            nid = "%s-%02d" % (law["key"], base + i)
            o["obligation_id"] = nid
            o["from_reask"] = True
            res["obligations"].append(o)
            res.setdefault("extends_model", {})[nid] = bool(ro.get("extends_existing"))
            res.setdefault("actor_model", {})[nid] = ro.get("actor_resolved")
            n += 1
        cp.write_text(json.dumps(res, indent=1, ensure_ascii=False))
    return n


# ── Max-plan re-ask (Oct 15 2026): a COMPLETE fresh answer per law, from packets/{Y}/results_reask/{LAW}.json ─────
REASK_MARK = "RE-ASK. "


def stored_records(key, data_dir=None):
    """Stored duty and power records of one law, from data/duties/{Y}.json and data/powers/{Y}.json."""
    dd = Path(data_dir) if data_dir else DATA
    y = key.split("-")[0]
    out = []
    for sub, field in (("duties", "obligations"), ("powers", "powers")):
        f = dd / sub / (y + ".json")
        if f.exists():
            out += [o for o in json.loads(f.read_text())[field] if o.get("matter_id") == key]
    return sorted(out, key=lambda o: o.get("obligation_id") or "")


def reask_block(key, entry, stored):
    """The RE-ASK text inserted before the law text of an original packet."""
    lines = [REASK_MARK + "This law was answered before. Your answer REPLACES the earlier one, so give a COMPLETE fresh answer for the whole law: keep the earlier "
             "records that are correct, fix the ones that are wrong, and add the ones that were missed.",
             "", "EARLIER RECORDS FOR THIS LAW (%d):" % len(stored)]
    for o in stored:
        dl = o.get("deadline_text") or o.get("deadline_kind") or "none"
        q = re.sub(r"\s+", " ", o.get("quote") or "").strip()
        lines.append("- %s | actor: %s | kind: %s | deadline: %s | extends existing law: %s | quote: %s" % (
            o.get("obligation_id"), o.get("actor_raw"), o.get("kind"), dl, "yes" if o.get("extends_existing") else "no", q))
    if not stored:
        lines.append("(none stored)")
    lines += ["", "CHECKS THAT FLAGGED THIS LAW: " + "; ".join("%s (%s)" % (r.get("check"), r.get("detail")) for r in entry["reasons"]),
              "", reask_instruction(entry), "", ""]
    return "\n".join(lines)


def upgrade_packet_v2(packet, strict=False):
    """A version-1 packet re-headed with the version-2 prompt (build_prompt(2)) and the SCHEMA_V2 footer; the variable part (header,
    marked law text) and the footer path are untouched. A packet that is already version 2 is returned as is; strict=True raises on a packet that is neither."""
    f2 = build_prompt(2)[0]
    if packet.startswith(f2):
        return packet
    if not packet.startswith(FIXED_PROMPT):
        if strict:
            raise ValueError("packet does not start with the version-1 prompt")
        return packet          # not a production packet (hand-made test text): left as is
    out = f2 + packet[len(FIXED_PROMPT):]
    j = out.rfind("\n\nANSWER FORMAT:")
    k = out.find(":\n", j)
    if j < 0 or k < 0 or out[k + 2:] != json.dumps(SCHEMA):
        raise ValueError("packet footer does not end with the version-1 schema")
    return out[:k + 2] + json.dumps(SCHEMA_V2)


FOOTER_PATH = re.compile(r"schema to (?:the exact path )?(?:\S*?results/)?([^\s:/]+\.json)(?: \(never any other folder\))?:")


def absolute_footer(text, results_dir):
    """The packet text with its ANSWER FORMAT path line naming the ABSOLUTE results_dir/{LAW}.json (a relative path made 11 of 13 chunks
    write to the subagent's own working directory, Oct 15 2026). Only the first match after the last footer marker changes."""
    j = text.rfind("\n\nANSWER FORMAT:")
    if j < 0:
        return text
    new = lambda m: "schema to the exact path %s (never any other folder):" % (Path(results_dir).resolve() / m.group(1))
    return text[:j] + FOOTER_PATH.sub(new, text[j:], count=1)


def fix_footers(root):
    """Rewrite ONLY the footer path of every unanswered packet (no results/ or results_reask/ answer) under root/{Y}/{LAW}.txt.
    Returns {year: [rewritten, left_as_is]}."""
    root = Path(root).resolve()
    counts = {}
    for yd in sorted(p for p in root.iterdir() if p.is_dir() and p.name.isdigit()):
        n = [0, 0]
        for f in sorted(yd.glob("*.txt")):
            if (yd / "results" / (f.stem + ".json")).exists() or (yd / "results_reask" / (f.stem + ".json")).exists():
                n[1] += 1
                continue
            t = f.read_text()
            u = absolute_footer(t, yd / "results")
            if u != t:
                f.write_text(u)
                n[0] += 1
            else:
                n[1] += 1
        counts[yd.name] = n
    return counts


def emit_absolute_packets(d, todo, **kw):
    """eo.emit_packets, then every footer in d made absolute."""
    d = Path(d).resolve()
    eo.emit_packets(d, todo, **kw)
    for l, _ in todo:
        f = d / (l["key"] + ".txt")
        f.write_text(absolute_footer(f.read_text(), d / "results"))


def regen_unanswered_packets(root):
    """Rewrite root/{Y}/{LAW}.txt with the version-2 head for every law that has neither results/{LAW}.json nor results_reask/{LAW}.json.
    Returns {year: [regenerated, left_as_is]}."""
    root = Path(root)
    counts = {}
    for yd in sorted(p for p in root.iterdir() if p.is_dir() and p.name.isdigit()):
        n = [0, 0]
        for f in sorted(yd.glob("*.txt")):
            if (yd / "results" / (f.stem + ".json")).exists() or (yd / "results_reask" / (f.stem + ".json")).exists():
                n[1] += 1
                continue
            t = f.read_text()
            u = upgrade_packet_v2(t, strict=True)
            if u != t:
                f.write_text(u)
            n[0] += 1
        counts[yd.name] = n
    return counts


def reask_packet_text(packet, key, entry, stored, out_path):
    """Original packet text, re-headed with the version-2 prompt, with the RE-ASK block before the law text and an ANSWER FORMAT footer that names out_path."""
    packet = upgrade_packet_v2(packet)
    cut = packet.rfind("\n\nANSWER FORMAT:")
    head, foot = (packet[:cut], packet[cut:]) if cut >= 0 else (packet, "")
    i = head.rfind("\nLAW TEXT:\n")
    block = reask_block(key, entry, stored)
    head = head[:i + 1] + block + head[i + 1:] if i >= 0 else head + "\n\n" + block
    k = foot.find(":\n", foot.find("ANSWER FORMAT:") if foot else 0)
    schema_json = foot[k + 2:] if foot and k >= 0 else ""
    return (head + "\n\nANSWER FORMAT: this is a re-ask. Write ONLY a JSON object matching this schema, the COMPLETE answer for the whole law, "
            "to the exact path " + str(out_path) + " (never to results/):\n" + schema_json)


REASK_MODE = os.environ.get("NYS_REASK_MODE") or "replace"   # "span" (Nov 1 2026, B14): match records on located text spans; set NYS_REASK_MODE=span to try it. Oct 28 2026: merge mode added 3,940 records from 810 re-asks (reworded quotes failed the 0.5 match) and cut gold strict 83.4 -> 78.7; back to replace until the merge matches on located text spans (backlog B14)            # "merge": the original answer plus the re-ask's additions and fixes; "replace": the re-ask answer stands alone
REASK_FIX_CHECKS = {"passive_subject_actor", "approver_as_actor", "joint_actor_single", "aid_recipient_as_actor", "identifiable_actor_unspecified",
                    "municipality_defined_narrowly", "compound_local_actor", "d_actor_unresolved", "a_numbers_only_fewer_extends", "condition_only_new_matter"}
REASK_MERGE_INFO = {}           # law key -> {"tags": {normalised quote: tag}, "removed": [quotes]}, filled by reask_overlay, read by mark_reasked


def _qwords(s):
    return re.findall(r"[a-z0-9]+", (s or "").lower())


def _qscore(a, b):
    """gold_lib-style: 1.0 when one normalised quote contains the other, else word Jaccard (implemented locally)."""
    wa, wb = _qwords(a), _qwords(b)
    if not wa or not wb:
        return 0.0
    if " ".join(wa) in " ".join(wb) or " ".join(wb) in " ".join(wa):
        return 1.0
    sa, sb = set(wa), set(wb)
    return len(sa & sb) / len(sa | sb)


def _effective_unparsed(ec):
    return (not ec) or ec.get("kind") in (None, "", "unparsed") or (ec.get("kind") == "other" and not ec.get("text"))


def _orig_flagged(key, i, o, entry):
    """True when the re-ask was asked to fix this original record: a fix-type reason names its id or quotes it."""
    oid = "%s-%02d" % (key, i + 1)
    for r in (entry or {}).get("reasons", []):
        if r.get("check") not in REASK_FIX_CHECKS:
            continue
        if oid in json.dumps(r, ensure_ascii=False) or o.get("obligation_id") and o["obligation_id"] in json.dumps(r, ensure_ascii=False):
            return True
        if any(_qscore(o.get("quote"), sent) >= 0.5 for sent in r.get("sentences", [])):
            return True
    return False


def merge_reask_answer(key, orig, reask, entry):
    """Additive merge of a re-ask answer into the original answer (raw schema dicts). Returns (merged, tags, removed):
    tags {normalised quote: kept_original | reask_fields | added}, removed = quotes of flagged originals the re-ask omitted (rule reask_removed)."""
    oo, ro = list(orig.get("obligations", [])), list(reask.get("obligations", []))
    flagged = [_orig_flagged(key, i, o, entry) for i, o in enumerate(oo)]
    pairs, used = [], set()
    for j, r in enumerate(ro):
        best, bs = None, 0.5
        for i, o in enumerate(oo):
            if i in used:
                continue
            sc = _qscore(r.get("quote"), o.get("quote"))
            if sc >= bs:
                best, bs = i, sc
        if best is not None:
            used.add(best)
        pairs.append(best)
    out, tags, removed = [], {}, []
    by_orig = {i: j for j, i in enumerate(pairs) if i is not None}
    for i, o in enumerate(oo):
        if i in by_orig:
            if flagged[i]:
                rec, tag = dict(ro[by_orig[i]]), "reask_fields"
            else:
                rec, tag = dict(o), "kept_original"
        elif flagged[i]:
            removed.append(o.get("quote"))
            continue
        else:
            rec, tag = dict(o), "kept_original"
        out.append(rec)
        tags[" ".join(_qwords(rec.get("quote")))] = tag
    for j, i in enumerate(pairs):
        if i is None:
            out.append(dict(ro[j]))
            tags[" ".join(_qwords(ro[j].get("quote")))] = "added"
    merged = {**orig, "obligations": out}
    if _effective_unparsed(orig.get("effective_clause")):
        merged["effective_clause"] = reask.get("effective_clause", orig.get("effective_clause"))
    return merged, tags, removed


def _rec_span(rec, text):
    return locate_span(rec.get("quote") or "", text) if text else None


def _span_overlap(a, b):
    """Overlap of two (start, end) spans as a fraction of the shorter one."""
    inter = min(a[1], b[1]) - max(a[0], b[0])
    return inter / max(1, min(a[1] - a[0], b[1] - b[0])) if inter > 0 else 0.0


def merge_reask_span(key, orig, reask, entry, text, min_overlap=0.5):
    """B14 span merge. A re-ask record replaces every first-answer record whose located span overlaps it by >= min_overlap of the shorter
    span; first-answer records nothing overlaps are kept (this includes the packet's listed misses); re-ask records with no overlap are added.
    A quote that fails to locate keeps its record; an unlocated re-ask record falls back to the 0.5 quote match against unlocated originals.
    Order: first-answer order (a replacement sits at its first replaced original), then additions. Returns (merged, tags, removed=[])."""
    oo, ro = list(orig.get("obligations", [])), list(reask.get("obligations", []))
    ospan = [_rec_span(o, text) for o in oo]
    slot, hit = {}, set()       # first-answer index -> list of re-ask records sitting there
    added = []
    for r in ro:
        rs = _rec_span(r, text)
        idx = [i for i, sp in enumerate(ospan) if rs and sp and _span_overlap(rs, sp) >= min_overlap]
        if not rs:
            best = max(((_qscore(r.get("quote"), o.get("quote")), i) for i, o in enumerate(oo) if ospan[i] is None), default=(0, None))
            idx = [best[1]] if best[0] >= 0.5 else []
        if idx:
            hit.update(idx)
            slot.setdefault(min(idx), []).append(r)
        else:
            added.append(r)
    out, tags = [], {}
    for i, o in enumerate(oo):
        if i in slot:
            for r in slot[i]:
                out.append(dict(r)); tags[" ".join(_qwords(r.get("quote")))] = "reask_fields"
        elif i in hit:
            continue
        else:
            out.append(dict(o)); tags[" ".join(_qwords(o.get("quote")))] = "kept_original"
    for r in added:
        out.append(dict(r)); tags[" ".join(_qwords(r.get("quote")))] = "added"
    merged = {**orig, "obligations": out}
    if _effective_unparsed(orig.get("effective_clause")):
        merged["effective_clause"] = reask.get("effective_clause", orig.get("effective_clause"))
    return merged, tags, []


def reask_overlay(d, todo, tmp, schema=None, mode=None, entries=None):
    """Packet-results view for eo.ingest_packets: for each law, results_reask/{key}.json (when it parses and fits the schema)
    is merged into results/{key}.json (REASK_MODE "merge", the default) or stands in for it ("replace"); otherwise the
    original answer stands. Returns (overlay_dir, {key: tag}); merge details go to REASK_MERGE_INFO."""
    d, tmp = Path(d), Path(tmp)
    mode = mode or REASK_MODE
    texts = {l["key"]: t for l, t in todo}
    REASK_MERGE_INFO.clear()
    if entries is None and mode == "merge":
        entries = load_reask()
    (tmp / "results").mkdir(parents=True, exist_ok=True)
    (tmp / "manifest.json").write_text((d / "manifest.json").read_text())
    for f in (d / "results").glob("*.json"):
        (tmp / "results" / f.name).write_text(f.read_text())
    reasked = {}
    for law, _ in todo:
        k = law["key"]
        rp = d / "results_reask" / (k + ".json")
        if not rp.exists():
            continue
        try:
            raw = json.loads(rp.read_text())
        except json.JSONDecodeError:
            continue
        if not eo.validate_against_schema(raw, schema or SCHEMA):
            continue
        op = d / "results" / (k + ".json")
        if mode in ("merge", "span") and op.exists():
            try:
                orig = json.loads(op.read_text())
            except json.JSONDecodeError:
                orig = None
            if orig is not None and eo.validate_against_schema(orig, schema or SCHEMA):
                if mode == "span":
                    raw, tags, removed = merge_reask_span(k, orig, raw, (entries or {}).get(k), texts.get(k))
                else:
                    raw, tags, removed = merge_reask_answer(k, orig, raw, (entries or {}).get(k))
                REASK_MERGE_INFO[k] = {"tags": tags, "removed": removed}
        (tmp / "results" / (k + ".json")).write_text(json.dumps(raw))
        tf = d / "reask" / (k + ".tag")
        reasked[k] = tf.read_text().strip() if tf.exists() else "unknown"
    return tmp, reasked


def mark_reasked(reasked, done, extracted_dir=None):
    """Stamp reasked/reask_tag on the cache files of the re-asked laws that ingested; build_records copies it to the records.
    Merged laws also stamp reasked and reask_merge on each obligation (matched by normalised quote) and list reask_removed quotes."""
    ed = Path(extracted_dir) if extracted_dir else EXTRACTED
    n = 0
    for k, tag in reasked.items():
        cp = ed / (k + ".json")
        if k in done and cp.exists():
            res = json.loads(cp.read_text())
            res["reasked"], res["reask_tag"] = True, tag
            info = REASK_MERGE_INFO.get(k)
            if info:
                for o in res.get("obligations", []):
                    t = info["tags"].get(" ".join(_qwords(o.get("quote"))))
                    if t:
                        o["reasked"], o["reask_merge"] = True, t
                if info["removed"]:
                    res["reask_removed"] = info["removed"]
            cp.write_text(json.dumps(res, indent=1, ensure_ascii=False))
            n += 1
    return n


# ── Ingest ──────────────────────────────────────────────────────────────────────────────────────────────────────
def write_cache(mid, res):
    EXTRACTED.mkdir(parents=True, exist_ok=True)
    add_passage_records(mid, res)
    if mid in EXT_MODEL:
        res["extends_model"] = EXT_MODEL[mid]
        res["actor_model"] = ACTOR_MODEL[mid]
    if mid in EXCLUDED_COUNT:
        res["excluded_sentences_count"] = EXCLUDED_COUNT[mid]
    (EXTRACTED / (mid + ".json")).write_text(json.dumps(res, indent=1, ensure_ascii=False))


DL_OFFSET = re.compile(r"\b(" + efd.NUM_WORDS + r"|\d+)[\s-]+(months?|years?)\b", re.I)


def calendar_deadline(o, bases):
    """M7 (Oct 11 2026). The Council extractor stores 'N months' as 30 N days and 'N years' as 365 N days. A month or year offset in the
    deadline text is calendar arithmetic from the same base (same day-of-month, clamped to month end). Only a stored date that equals the
    30/365-day figure from a base is replaced; returns the new ISO date or None."""
    if o.get("deadline_kind") not in ("days_after_effective", "days_after_enactment") or not o.get("deadline_date"):
        return None
    if efd.APPLY_B232:          # B232 (Dec 13 2026): 'within one year and six months' -> 18 calendar months; the extractor stored 540 days (2025-S766-01)
        ym = re.search(r"(?i)\b([a-z]+(?:-[a-z]+)?|\d+)\s+years?\s+and\s+([a-z]+(?:-[a-z]+)?|\d+)\s+months?\b", o.get("deadline_text") or "")
        if ym:
            y = int(ym.group(1)) if ym.group(1).isdigit() else efd.words_to_int(ym.group(1))
            mo = int(ym.group(2)) if ym.group(2).isdigit() else efd.words_to_int(ym.group(2))
            if y is not None and mo is not None:
                for base in bases:
                    if not base:
                        continue
                    b = datetime.strptime(base, "%Y-%m-%d").date()
                    if o["deadline_date"] in ((b + timedelta(days=30 * (12 * y + mo))).isoformat(), (b + timedelta(days=365 * y + 30 * mo)).isoformat()):
                        return efd.add_months(b, 12 * y + mo).isoformat()
            return None
    ms = [m for m in DL_OFFSET.findall(o.get("deadline_text") or "") if m[0].strip()]
    if APPLY_F4 and len(ms) > 1 and len({(a.strip().lower(), b.lower().rstrip("s")) for a, b in ms}) == 1:
        ms = ms[:1]          # F4: 'six months from the effective date, and every six months thereafter' is one offset
    if len(ms) != 1 or re.search(r"\bdays?\b", o.get("deadline_text") or "", re.I):
        return None
    n = efd.words_to_int(ms[0][0]) if not ms[0][0].isdigit() else int(ms[0][0])
    if not n:
        return None
    months, per = (n, 30) if ms[0][1].lower().startswith("month") else (12 * n, 365)
    for base in bases:
        if not base:
            continue
        b = datetime.strptime(base, "%Y-%m-%d").date()
        old = (b + timedelta(days=n * per)).isoformat()
        if o["deadline_date"] == old:
            return efd.add_months(b, months).isoformat()
    return None


# M37 (Oct 15 2026): a stated calendar date in deadline_text that the model left as deadline_kind none becomes a fixed_date. 'December 31, 2010' is
# the date itself; 'on or before the first day of February each year' is the first such day on or after the law's effective date (Council rule,
# Sep 29 2026), with the recurrence kept. A period ('for sixty months') or a date inside 'such school year' names no calendar deadline.
_DL_DAY = r"(?:(?:%s)|\d{1,2}(?:st|nd|rd|th)?)" % efd.ORD_WORD
_DL_MON = r"(" + efd.MONTH_RE + r")"
_DL_PREFIX = r"\b(?:on or before|no later than|not later than|by|before)\s+(?:the\s+)?"
_DL_YEAR_W = r"two\s+thousand(?:\s+(?:and\s+)?(?:" + efd.NUM_WORDS + r"))?"
DL_FULL = re.compile(_DL_PREFIX + _DL_MON + r"\s+(" + _DL_DAY + r"),?\s+(\d{4}|" + _DL_YEAR_W + r")\b", re.I)
DL_RECUR = re.compile(_DL_PREFIX + r"(?:(" + _DL_DAY + r")\s+day\s+of\s+" + _DL_MON + r"|" + _DL_MON + r"\s+(" + _DL_DAY + r"))\b,?\s*(?:of|in)\s+(?:each|every|any)\s+(?:calendar\s+|fiscal\s+)?year\b", re.I)
# T7 (Oct 18 2026): 'beginning in January of each year', 'commencing with the first day of July' name the first occurrence of a dated start; the first such day on or after the base.
DL_START = re.compile(r"\b(?:beginning|commencing|starting)\s+(?:in|on|with)\s+(?:the\s+)?(?:(" + _DL_DAY + r")\s+day\s+of\s+)?" + _DL_MON + r"(?:\s+(" + _DL_DAY + r")\b)?(?:,?\s+(\d{4})\b)?", re.I)


def _dl_day(tok):
    tok = tok.strip().lower()
    return int(re.sub(r"\D", "", tok)) if re.match(r"\d", tok) else efd.words_to_int(tok)


def dated_deadline(text, base):
    """(ISO date, 'full'|'recurring') for a calendar date in the deadline text, else None. base: ISO effective (or enactment) date for a recurring day."""
    t = re.sub(r"\s+", " ", text or "")
    m = DL_FULL.search(t)
    if m:
        day = _dl_day(m.group(2))
        yr = m.group(3)
        if not yr.isdigit():
            rest = re.sub(r"(?i)^two\s+thousand\s*(?:and\s+)?", "", yr).strip()
            yr = 2000 + (efd.words_to_int(rest) if rest else 0)
        try:
            return date(int(yr), efd.MONTHS[m.group(1).lower()], day).isoformat(), "full"
        except (TypeError, ValueError):
            return None
    m = DL_START.search(t)
    if m and base:
        day = _dl_day(m.group(1) or m.group(3)) if (m.group(1) or m.group(3)) else 1
        mon = efd.MONTHS[m.group(2).lower()]
        b = date.fromisoformat(base)
        try:
            if m.group(4):
                return date(int(m.group(4)), mon, day).isoformat(), "start"
            for yr in (b.year, b.year + 1):
                d = date(yr, mon, day)
                if d >= b:
                    return d.isoformat(), "start"
        except (TypeError, ValueError):
            return None
    m = DL_RECUR.search(t)
    if m and base:
        day = _dl_day(m.group(1) or m.group(4))
        mon = efd.MONTHS[(m.group(2) or m.group(3)).lower()]
        b = date.fromisoformat(base)
        for yr in (b.year, b.year + 1):
            try:
                d = date(yr, mon, day)
            except (TypeError, ValueError):
                return None
            if d >= b:
                return d.isoformat(), "recurring"
    return None


# B12 (Oct 27 2026): 'on and after July first in the year next succeeding the year in which this sentence shall take effect', 'by October first of the year
# next succeeding the effective date' name a calendar date relative to the effective (or enactment) year: that date, one year on.
_B12_ANCHOR = r"(?:the\s+)?(?:year\s+in\s+which\s+(?:this\s+\w+\s+(?:shall\s+)?(?:takes?|become[s]?|have\s+become)\s+(?:effect|a\s+law)|(?:it|the\s+act)\s+(?:shall\s+)?(?:takes?\s+effect|became\s+a\s+law))|effective\s+date|date\s+(?:on\s+which\s+)?this\s+\w+\s+(?:shall\s+)?takes?\s+effect|enactment|date\s+of\s+enactment)"
B12_YEAR = re.compile(r"\b(?:" + efd.MONTH_RE + r")\s+(" + _DL_DAY + r")\s+(?:in|of)\s+the\s+(?:calendar\s+)?year\s+next\s+succeeding\s+" + _B12_ANCHOR, re.I)
B12_MONTH_FIRST = re.compile(r"\bthe\s+(" + _DL_DAY + r")\s+day\s+of\s+(" + efd.MONTH_RE + r")\s+next\s+succeeding\s+" + _B12_ANCHOR, re.I)


def year_relative_date(text, eff_base, enact_base):
    """ISO date for 'MONTH DAY in/of the year next succeeding <effective year|enactment>' (year after the anchor) or 'the first day of MONTH next succeeding
    <effective date>' (first such day after the anchor); None when the text names neither or the anchor date is unknown."""
    t = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", text or ""))
    m = B12_YEAR.search(t) or B12_MONTH_FIRST.search(t)
    if not m:
        return None
    if B12_YEAR.search(t):
        mm = re.search(r"\b(" + efd.MONTH_RE + r")\s+(" + _DL_DAY + r")\s+(?:in|of)\s+the\s+(?:calendar\s+)?year", t, re.I)
        mon, day = efd.MONTHS[mm.group(1).lower()], _dl_day(mm.group(2))
        shift = 1
    else:
        mon, day = efd.MONTHS[m.group(2).lower()], _dl_day(m.group(1))
        shift = 0
    tail = t[m.start():m.end()]
    base = enact_base if re.search(r"enact|become|became|law", tail, re.I) else eff_base
    if not base:
        return None
    b = date.fromisoformat(base)
    try:
        if shift:
            return date(b.year + 1, mon, day).isoformat()
        d = date(b.year, mon, day)
        return (d if d > b else date(b.year + 1, mon, day)).isoformat()
    except (TypeError, ValueError):
        return None


# U5 (Oct 19 2026): 'within ninety days after the effective date' in deadline_text with kind none is a period deadline; 'after <date> no ...' is a cutoff and stays none.
DL_CUTOFF = re.compile(r"^\W*after\b|\bno\b[^.;]{0,80}\bafter\b", re.I)
DL_PERIOD = re.compile(r"\bwithin\s+(\d+|[a-z-]+(?:\s+[a-z-]+){0,3}?)\s+(days?|weeks?|months?|years?)\s+(?:after|of|from|following)\s+(?:the\s+)?(effective\s+date|date\s+(?:on\s+which\s+)?this\s+act\s+(?:shall\s+)?take[s]?\s+effect|enactment|date\s+this\s+act\s+shall\s+have\s+become\s+a\s+law)", re.I)


def period_deadline(text, eff_base, enact_base):
    """(ISO date, deadline_kind) for 'within N days|weeks|months|years after the effective date / enactment', else None."""
    m = DL_PERIOD.search(re.sub(r"\s+", " ", text or ""))
    if not m:
        return None
    raw = m.group(1).strip().lower()
    n = int(raw) if raw.isdigit() else efd.words_to_int(raw)
    eff = "effective" in m.group(3).lower() or "take" in m.group(3).lower()
    base = eff_base if eff else enact_base
    if not n or not base:
        return None
    b = date.fromisoformat(base)
    unit = m.group(2).lower()
    if unit.startswith("day"):
        d = b + timedelta(days=n)
    elif unit.startswith("week"):
        d = b + timedelta(days=7 * n)
    else:
        d = efd.add_months(b, n if unit.startswith("month") else 12 * n)
    return d.isoformat(), ("days_after_effective" if eff else "days_after_enactment")


# M38 (Oct 15 2026): a duty tied to each election ('at each general election', 'prior to each election', 'before each annual election', 'notice of such
# election') waits for that election: triggered, no effective-date deadline.
ELECTION_TRIGGER = re.compile(r"\b(?:at|prior to|before|for|during|after|in advance of|upon|of)\s+(?:the\s+)?(?:each|every|any|such)\s+(?:general\s+|annual\s+|special\s+|primary\s+|biennial\s+)?election\b", re.I)


# M17 (Oct 12 2026): who bears a cost is a standing allocation, never a one-time deliverable due on the effective date
COST_BEARING = re.compile(r"\bshall\s+(?:be|thereafter\s+be)\s+borne\s+(?:(?:equally|solely|entirely|exclusively|initially)\s+)?by\b|\bshall be paid by\b(?!\s+(?:\d|(?:january|february|march|april|may|june|july|august|september|october|november|december)\b))|\bshall bear the (?:cost|costs|expense|expenses)\b|\bat the expense of\b", re.I)
# Switched off (Oct 12 2026): the literal rule flipped 312 records across 2009-2015 (73, 65, 163, 11), over the 80 the orders allow; Tal decides.
APPLY_M18 = False


def label_only_braces(text):
    """M18 (Oct 12 2026): True when the law has braced new matter and every braced span is 8 characters or fewer (sub-paragraph
    labels like '(a)', numbers, years): the act renumbers or restructures existing text."""
    spans = re.findall(r"\{\{(.*?)\}\}", text, re.S)
    return bool(spans) and all(len(x.strip()) <= 8 for x in spans)


# ── R6 (Oct 16 2026): narrow rules, each capped at R6_CAP records per ingest (a record over the cap keeps its value and gets r6_flag) ──
R6_CAP = 40
LEAD_DUTY_NEG = re.compile(r"\b(?:may|authorized|empowered|permitted)\b|\b(?:shall|must)\s+(?:not\b|be\s+(?:authorized|empowered|deemed|levied|fixed|entitled)\b|consist\b|have\s+the\s+(?:following\s+)?powers?\b(?!\s+and\s+(?:dut|respons)))", re.I)
EVENT_TIED = re.compile(r"\bat the time (?:that|of|when)\b|\b(?:upon|after|following)\s+(?:the\s+)?completion\s+of\b", re.I)
SAID_AGENCY = re.compile(r"^(?:the\s+)?(?:said|such)\s+agenc(?:y|ies)$", re.I)
APPOINT_QUOTE = re.compile(r"\bshall\s+(?:be\s+)?appoint(?:ed)?\b|\b(?:to\s+be\s+|as\s+)?appointed\s+by\b", re.I)
APPOINT_PERIOD = re.compile(r"\bappointments?\b[^.;]{0,80}?\bshall\s+be\s+made\s+within\b|\bshall\s+appoint\b[^.;]{0,200}?\bwithin\b", re.I)


PILOT_FOLLOW_ON = re.compile(r"^\W*(?:Such|The|Each)\s+(?:pilot|program|project|study|plan)s?\b[^.;]*?\bshall\s+(?:be\s+)?design(?:ed)?\b", re.I)
PERIOD_RE = re.compile(r"\bwithin\s+[\w-]+(?:\s+[\w-]+){0,5}?\s+(?:days?|months?|years?)\b|\b(?:days?|months?|years?)\s+(?:of|after|from)\s+the\s+(?:effective|enactment)", re.I)


def preceding_sentence_has_period(span, text):
    """S6a: the sentence just before the span states a period ('Within one hundred eighty days of the effective date ... shall institute pilot projects ...')."""
    before = re.sub(r"\{\{|\}\}", "", text[max(0, span[0] - 900):span[0]]).strip()
    sents = [x for x in re.split(r"(?<=[.])\s+", before) if x.strip()]
    return bool(sents) and bool(PERIOD_RE.search(sents[-1])) and bool(re.search(r"\bpilot", sents[-1], re.I))


def r6_ok(rule, o):
    """True while the rule is under its cap; otherwise leaves a flag on the record and counts the overflow."""
    if STATS.get("r6" + rule, 0) >= R6_CAP:
        o["r6_flag"] = rule; bump("r6" + rule + "_over_cap")
        return False
    bump("r6" + rule)
    return True


_PAL_MAP = None
_AUTHORITY_NAMES = {}


def pal_map():
    """R22 (Nov 7 2026): PAL section -> its one named authority, built once per run from the stored duties and powers of ALL sessions, before any session is rewritten."""
    global _PAL_MAP
    if _PAL_MAP is None:
        recs = []
        for d, key in (("duties", "obligations"), ("powers", "powers")):
            for f in sorted((DATA / d).glob("*.json")):
                try:
                    recs += json.load(open(f)).get(key, [])
                except (OSError, ValueError):
                    pass
        _PAL_MAP = agency_resolve_nys.build_pal_map_r22(recs)
        _AUTHORITY_NAMES.update(agency_resolve_nys.build_authority_names(recs))
    return _PAL_MAP


def run_agency_fixes(o, text, law, _model_pass=False):
    """Second-pass agency resolver and the actor fixes M8-M39, O2. Used on every record, and again after a gate rescue (O4)."""
    if not o.get("agency_matched") and o.get("agency") != "All agencies":      # fix 2b, 3: second-pass resolver
        bump("agency_" + agency_resolve_nys.resolve_unmatched(o, text, law, {**RESOLVE_DEPS, "named_locality": named_locality}))
    if agency_resolve_nys.fix_generic_role(o):          # M8
        bump("m8_generic_role_to_state_agencies")
    elif agency_resolve_nys.fix_boces(o):               # M12
        bump("m12_boces")
    elif agency_resolve_nys.fix_public_body(o):         # M16
        bump("m16_public_body")
    else:
        r15 = agency_resolve_nys.fix_resolvable_actor(o, NYC_BY)      # M15
        if r15:
            bump(r15)
    if APPLY_M39 and agency_resolve_nys.fix_nyc_acting_through(o, NYC_LOOKUP, NYC_BY):      # M39
        bump("m39_nyc_acting_through")
    r33 = agency_resolve_nys.fix_nyc_school_actor(o, text, NYC_BY)      # M33
    if r33:
        bump(r33)
    elif agency_resolve_nys.fix_assessing_unit(o):                      # M34
        bump("m34_assessing_unit")
    if agency_resolve_nys.fix_city_school_district(o, NYC_BY):      # U8
        bump("u8_city_school_district")
    if agency_resolve_nys.fix_court_actor(o, BY_CANON):      # U8
        bump("u8_court_actor")
    r27 = agency_resolve_nys.fix_20261027(o, text, LOOKUP, BY_CANON, eo.match_agency)      # R1, R2, R4 (Oct 27 2026)
    if r27:
        bump(r27)
    if agency_resolve_nys.fix_pal_section_r22(o, pal_map()):      # R22 (Nov 7 2026)
        bump("r22_pal_section")
    if agency_resolve_nys.fix_model_named_authority(o, text, _AUTHORITY_NAMES):      # Dec 26 2026
        bump("model_named_authority")
    if agency_resolve_nys.fix_title_authority(o, (law or {}).get("title"), LOOKUP, BY_CANON):      # U3
        bump("u3_title_authority")
    if agency_resolve_nys.fix_ida_agency(o, text, (law or {}).get("title"), BY_CANON):      # T1
        bump("t1_ida_agency")
    if agency_resolve_nys.fix_state_employer(o, text):      # T5
        bump("t5_state_employer")
    if agency_resolve_nys.fix_state_actor(o):          # O2
        bump("o2_state_actor_to_state_agencies")
    if not _model_pass and o.get("agency") == "Unspecified" and resolve_from_model_actor(o, text, law):      # S1
        bump("s1_model_actor_resolved")
    elif (not _model_pass and o.get("agency") not in (None, "Unspecified") and not o.get("actor_source") and o.get("actor_resolved_model") and o.get("agency_source") in MODEL_FIRST_SOURCES
          and PASSIVE_SUBJECT.match((o.get("actor_raw") or "").strip())):
        o["actor_source"] = "model_resolved"; bump("s1_model_actor_tagged")          # the chain's first candidate is the model's actor: a passive raw can only have resolved from it


MODEL_FIRST_SOURCES = {"alias", "nyc_crosswalk", "crosswalk_retry", "group", "library", "named_body"}          # resolve_unmatched tries the model's actor first
MODEL_COUNTY = re.compile(r"^(?:the\s+)?(?:([A-Za-z. ]+?)\s+county|county\s+of\s+([A-Za-z. ]+?))$", re.I)
SUCH_COUNTY = re.compile(r"^(?:the |such |said |each |that )?county$", re.I)
RESOLVE_FIELDS = ("agency", "agency_full", "agency_matched", "jurisdiction", "agency_org_type", "agency_group", "agency_unit", "agency_source")


def resolve_from_model_actor(o, text, law):
    """S1 (Oct 17 2026): a record still Unspecified after the chain ran on actor_raw ('such demonstration program', 'the notice') takes the
    body its actor_resolved_model names, through the same chain (crosswalks, locality, groups, named bodies). actor_raw stays as the model
    wrote it; actor_source becomes 'model_resolved'. 'such county' takes the law's single named county first, then the model's actor."""
    model = re.sub(r"\s+", " ", (o.get("actor_resolved_model") or "").strip(" .,;:"))
    if not model or model.lower() in ("unspecified", "not stated", "n/a", "none", "unknown"):
        return False
    t = {k: o.get(k) for k in ("citation", "quote", "action_summary", "model_unit", "matter_id")}
    t.update(actor_raw=model, actor_resolved_model=None, agency="Unspecified", agency_full="Unspecified", agency_matched=False, jurisdiction=None,
             agency_org_type=None, agency_group=None, agency_unit=None)
    ll = None
    if SUCH_COUNTY.match(re.sub(r"\s+", " ", (o.get("actor_raw") or "").strip(" .,;:"))):
        ll = law_locality(text, (law or {}).get("title")) if law else None
        if ll and ll[0] != "Counties":
            ll = None
        ll = ll or next((x for x in [named_locality(model)] if x and x[0] == "Counties"), None)
    if ll:
        t.update(agency=ll[0], agency_full=ll[0], agency_matched=True, jurisdiction="local", agency_org_type="local government group", agency_group=ll[0], agency_unit=ll[1])
    else:
        canon, full = eo.match_agency(model, LOOKUP, BY_CANON)
        if canon and not NYC_MARKERS.search(model):
            t.update(agency=canon, agency_full=full, agency_matched=True)
        attach_jurisdiction(t)
        run_agency_fixes(t, text, law, _model_pass=True)
        mc = MODEL_COUNTY.match(model)
        if t.get("agency") in (None, "Unspecified") and mc and agency_resolve_nys.county_name(mc.group(1) or mc.group(2)):
            cn = agency_resolve_nys.county_name(mc.group(1) or mc.group(2))
            t.update(agency="Counties", agency_full="Counties", agency_matched=True, jurisdiction="local", agency_org_type="local government group", agency_group="Counties", agency_unit="County of " + cn)
    if t.get("agency") in (None, "Unspecified"):
        return False
    for k in RESOLVE_FIELDS:
        if k in t:
            o[k] = t[k]
    o["actor_source"] = "model_resolved"
    o.pop("actor_unresolved", None)
    return True


def reresolve_after_rescue(o, text, law):
    """O4 (Oct 16 2026): a record the gate rescued (hereby-authorizes, imperative list item) carries a new actor (actor_raw, or the lead-in's
    subject); run the agency resolver again on it. Returns True when the agency changed."""
    if not (o.get("rescued_hereby_authorizes") or o.get("rescued_imperative_item")):
        return False
    before = (o.get("agency"), o.get("agency_unit"))
    saved = {k: o.get(k) for k in ("agency", "agency_full", "agency_matched", "jurisdiction", "agency_org_type", "agency_group", "agency_unit", "agency_source", "actor_unresolved", "actor_resolved_model")}
    if o.get("rescued_imperative_item") and o.get("lead_in_actor"):
        o["actor_raw_before_rescue"] = o.get("actor_raw")
        o["actor_raw"] = o["lead_in_actor"]
    o.update(agency="Unspecified", agency_full="Unspecified", agency_matched=False, jurisdiction=None, agency_org_type=None, agency_group=None, agency_unit=None, actor_resolved_model=None)
    run_agency_fixes(o, text, law)
    if o.get("agency") in (None, "Unspecified"):          # nothing better: keep the model's agency
        o.update(saved)
        return False
    o["actor_resolved_model"] = saved["actor_resolved_model"]
    if agency_resolve_nys.fix_model_named_authority(o, text, _AUTHORITY_NAMES):      # Dec 26 2026: the chain above ran without the model's actor
        bump("model_named_authority")
    changed = (o.get("agency"), o.get("agency_unit")) != before
    if changed:
        bump("o4_agency_reresolved_after_rescue")
    return changed


REL_MAY = re.compile(r"\b(?:which|that|as)\b(?:\s+[\w'-]+){0,8}?\s+may\b", re.I)


REL_MAY_WIDE = re.compile(r"\b(?:which|that|as)\b(?:\s+[\w'-]+){0,14}?\s+may\b", re.I)


def strip_relative_may(q):
    """O6 (Oct 16 2026): drop relative clauses ('duties which may be assigned', 'the manner in which such duties may be performed') so the
    item's own 'may' is the only one left to test."""
    return REL_MAY.sub(" ", q or "")


def lead_in_makes_duty(lead):
    """R6a: a lead-in whose modal is a bare 'shall'/'must' aimed at its actor ('shall have the following powers and duties:'), not a grant."""
    last = re.sub(r"\{\{|\}\}", "", lead or "")[-300:]
    if b58_lead_power(lead, ""):          # B58: 'shall have power:' / 'shall have the authority to:' only grants power
        return False
    if APPLY_B111 and B111_POWERS_LEAD.search(last):          # B111: '... which powers shall include ... the following powers' names its items as powers (2011-A373, 18 records)
        return False
    if APPLY_AG5 and AG5_MAY_ALSO.search(last):
        mand = list(MANDATORY.finditer(last))
        if mand and AG5_MAY_ALSO.search(last).start() > mand[-1].start():
            return False          # AG5: '... the court shall toll ..., and where appropriate, the court may also impose one or more of the following:' - the last modal governs
    return bool(MANDATORY.search(last)) and not LEAD_DUTY_NEG.search(last)


def list_item_lead(span, text):
    lead = list_lead_in(span, text) or imperative_lead_in(span, text)
    if not lead:
        il = inline_lead_in(span, text)
        lead = il[0] if il else None
    return lead


def resolve_said_agency(recs, text):
    """R6b: 'said agency' / 'such agency' in a remedial-directive list item is the actor of the lead-in ('the director shall ... direct
    implementation of remedial actions to:'); copy the actor fields of the sibling record whose quote sits in that lead-in."""
    n = 0
    for o in recs:
        if not SAID_AGENCY.match((o.get("actor_raw") or "").strip()):
            continue
        sp = locate_span(o.get("quote") or "", text)
        lead = list_item_lead(sp, text) if sp else None
        if not lead or not re.search(r"\bdirect\w*\b|\bremedia\w*\b", lead, re.I):
            continue
        la = eo.alnum(re.sub(r"\{\{|\}\}", "", lead))
        sib = next((r for r in recs if r is not o and len(eo.alnum(r.get("quote") or "")) >= 20 and eo.alnum(r.get("quote") or "") in la
                    and r.get("agency") not in (None, "Unspecified")), None)
        if sib and r6_ok("b_said_agency", o):
            for k in ("actor_raw", "agency", "agency_full", "agency_matched", "agency_group", "agency_org_type", "agency_unit", "jurisdiction", "agency_source"):
                if k in sib:
                    o[k] = sib[k]
            o["actor_from_lead_in"] = True; n += 1
    return n


APPLY_B70 = False         # Nov 19 2026 (B70): OFF until blind-sampled. A bare defined term as the actor ('the agency', 'the authority', 'the board') takes the body the law itself names or defines (one distinct named body ending in that term, or the body in the law's definition of the term) before the State agencies group fallback
B70_BARE_TERM = re.compile(r"^(?:the\s+)?(agency|authority|corporation|board|office|department|commission|council|bureau|division|fund)$", re.I)
B70_FIELDS = ("actor_raw", "agency", "agency_full", "agency_matched", "agency_group", "agency_org_type", "agency_unit", "jurisdiction", "agency_source")


def resolve_bare_defined_term(recs, text):
    """B70: 'the agency' resolved to the State agencies group because the generic-role rules ran first; the law names the body it means
    ('the medical care facilities finance agency'). Donors are the law's own records whose actor is a named body ending in the term;
    the term's definition in law_definitions, when present, narrows them. Skips when the law names two different bodies for the term."""
    n = 0
    defs = None
    for o in recs:
        m = B70_BARE_TERM.match(re.sub(r"\s+", " ", (o.get("actor_raw") or "").strip(" .,;:")))
        if not m or o.get("agency_source") not in ("group", "generic_role") or o.get("agency") not in ("State agencies", "State authorities", "Local agencies and authorities", "All agencies"):
            continue
        term = m.group(1).lower()
        donors = {}
        for r in recs:
            raw = re.sub(r"\s+", " ", (r.get("actor_raw") or "").strip(" .,;:")).lower()
            if r is not o and r.get("agency_source") == "named_body" and re.search(r"\s" + term + r"$", raw) and len(raw.split()) >= 3 and r.get("agency") not in (None, "Unspecified"):
                donors.setdefault(r["agency"], r)
        if defs is None:
            defs = law_definitions.definitions(text)
        ent = eo.alnum(defs.get(term, "")) if defs else ""
        if ent and len(donors) > 1:
            donors = {a: r for a, r in donors.items() if eo.alnum(re.sub(r"^(?:the\s+)", "", r.get("actor_raw") or "", flags=re.I)) in ent} or donors
        if len(donors) != 1 or not r6_ok("b70_bare_defined_term", o):
            continue
        don = next(iter(donors.values()))
        for k in B70_FIELDS[1:]:
            if k in don:
                o[k] = don[k]
        o["agency_source"] = "defined_term"; n += 1
    return n


APPOINT_NEXT_PERIOD = re.compile(r"^\W*(?:\{\{)?\s*(?:[^.]{0,80}?\b(?:within|not later than)\s+[\w-]+(?:\s+[\w-]+){0,3}?\s+days?\s+(?:after|of|from)\s+the\s+(?:effective\s+date|date\s+(?:on\s+which\s+)?this\s+\w+\s+(?:shall\s+)?takes?\s+effect)[^.]*\.)", re.I)
APPOINT_NEXT_SUBJ = re.compile(r"\bappoint(?:ment|ments|ed|ees?)?\b|\bmembers?\b|\bnominat\w+|\bdesignat\w+", re.I)


def appointment_next_sentence_period(o, text):
    """B3: the sentence right after an appointment duty (same subdivision) sets the period ('The appointments shall be made within ninety days of the
    effective date', 'Not later than 90 days after the effective date, the members shall be named'). Returns the sentence or None."""
    sp = locate_span(o.get("quote") or "", text)
    if not sp:
        return None
    clean = re.sub(r"\{\{|\}\}", "", text[sp[1]:sp[1] + 500])
    m = re.match(r"[^.\n]{0,25}\.\s+([^\n]*)", clean)          # the rest of the quote's sentence, then the next sentence on the same paragraph
    if not m:
        return None
    nxt = APPOINT_NEXT_PERIOD.match(m.group(1))
    if nxt and APPOINT_NEXT_SUBJ.search(nxt.group(0)) and re.search(r"\bwithin\b|\bnot later than\b", nxt.group(0), re.I):
        return nxt.group(0).strip()
    return None


def appointment_period(recs, text):
    """R6c: an appointment duty takes the period of its appointment clause ('The appointments provided for in this section shall be made
    within ninety days of the effective date'): the next sentence in the text, else a sibling duty carrying that clause."""
    donors = [r for r in recs if r.get("kind") == "duty" and r.get("deadline_kind") == "days_after_effective" and APPOINT_PERIOD.search(r.get("quote") or "")]
    n = 0
    for o in recs:
        if o.get("kind") != "duty" or o.get("deadline_kind") not in (None, "none", "on_effective_date") or not APPOINT_QUOTE.search(o.get("quote") or ""):
            continue
        if APPOINT_PERIOD.search(o.get("quote") or "") and not donors:
            continue
        src = None
        sp = locate_span(o.get("quote") or "", text)
        if sp:
            after = text[sp[1]:sp[1] + 400]
            m = re.match(r"[^.]{0,20}\.?\s*\}?\}?\s*([^.]*?\bappointments?\b[^.]*?\bwithin\b[^.]*\.)", after)
            if m and APPOINT_PERIOD.search(m.group(1)):
                src = next(iter(donors), None)
        src = src or (donors[0] if donors else None)
        if not src and not APPOINT_PERIOD.search(o.get("quote") or ""):          # B3: the next sentence itself sets the period
            nsent = appointment_next_sentence_period(o, text)
            pd_ = period_deadline(nsent, o.get("effective_date"), o.get("enactment_date")) if nsent else None
            if pd_ and pd_[1] == "days_after_effective" and r6_ok("c2_appointment_next_sentence", o):
                o["deadline_kind"], o["deadline_date"], o["deadline_text"] = pd_[1], pd_[0], nsent[:200]
                o["deadline_from_appointment_clause"] = "next_sentence"; n += 1
                continue
        if src and src is not o and r6_ok("c_appointment_period", o):
            for k in ("deadline_kind", "deadline_date", "deadline_text"):
                o[k] = src.get(k)
            o["deadline_from_appointment_clause"] = src["obligation_id"]; n += 1
    return n


# ── U1 (Oct 19 2026): unnamed-holder sunset extensions ──────────────────────────────────────────────────────────────
# A law that only moves a date in an earlier chapter's act clause ('Section 3 of chapter 123 of the laws of 2009 ... is amended to read: This act
# shall take effect immediately and shall expire ... {{2020}}') extends an authority whose holder the sentence never names. The holder is the
# government body the act title (or act clause) names; with none, or two, the law goes to the re-ask list.
SUNSET_AMEND = re.compile(r"(?:^|\n)[ \t]*(?:§|Section)\s*\d+\.\s*(?:Sections?|Subdivisions?\s+[\w-]+\s+of\s+sections?)\s+([\w-]+)\s+of\s+chapter\s+(\d+)\s+of\s+the\s+laws\s+of\s+((?:19|20)\d{2})\b[^\n]*?\b(?:is|are)\s+(?:hereby\s+)?amended\s+to\s+read\s+as\s+follows:[ \t]*\n+([^\n]+)", re.I)
SUNSET_BODY = re.compile(r"^\W*(?:(?:§|Section)\s*\d+\.\s*)?(?:\(?[\w-]+[.)]\s+)?(?:\{\{)?\s*(?:this act|sections?\b[^.]{0,80}\bof this act)\b", re.I)
SUNSET_WORDS = re.compile(r"\bexpire|\brepeal|\bremain\s+in\s+(?:full\s+)?(?:force|effect)|\boperative\s+only|\bin\s+effect\s+until|\beffective\s+until", re.I)
_HOLD_STOP = r"(?:to|for|in|and|by|until|relating|that|which|with|from|on|at|as|or|of|is|are|shall|may|a|an|the)\b"
HOLDER_LOCAL = re.compile(r"\b(?i:(?:the\s+)?(town|city|village|county))\s+(?i:of)\s+((?:(?!(?i:" + _HOLD_STOP + r"))[A-Z][\w.'’-]*\s*){1,4})")
HOLDER_COUNTY = re.compile(r"\b([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)\s+[Cc]ounty\b")
HOLDER_DEPT = re.compile(r"\bthe\s+(?:state\s+)?((?:department|office|division|commission|bureau|authority|board)\s+of\s+(?!" + _HOLD_STOP + r")[a-z]+(?:\s+(?!" + _HOLD_STOP + r")[a-z]+){0,4})", re.I)
SUNSET_UNNAMED = {}           # law key -> {sentence, title}, filled by build_records, read by build_reask


HOLDER_MULTI = re.compile(r"\b(?:counties|towns|cities|villages)\s+of\s+[A-Z][\w.'’-]*(?:\s+[A-Z][\w.'’-]*)?\s*(?:,|\band\b)", re.I)
HOLDER_CHAPTERS = re.compile(r"\bchapter\s+\d+\s+of\s+the\s+laws\s+of\s+(?:19|20)\d{2}\b", re.I)


def sunset_holder(*texts):
    """The single government body the act title or act clause names, as an actor_raw ('the town of Islip'), else None (none named, or several)."""
    found = {}
    for t in texts:
        t = re.sub(r"\s+", " ", t or "")
        if APPLY_P5 and (HOLDER_MULTI.search(t) or len(HOLDER_CHAPTERS.findall(t)) >= 3):          # P5: a title that lists several places or amends several chapters names no single holder
            return None
        for m in HOLDER_LOCAL.finditer(t):
            kind, name = m.group(1).lower(), m.group(2).strip(" .,;")
            if kind == "county":
                cn = agency_resolve_nys.county_name(name)
                name = cn or name
            found.setdefault(("%s of %s" % (kind, name)).lower(), "the %s of %s" % (kind, name))
        for m in HOLDER_COUNTY.finditer(t):
            cn = agency_resolve_nys.county_name(m.group(1))
            if cn:
                found.setdefault(("county of %s" % cn).lower(), "the county of %s" % cn)
        if APPLY_Q5 and re.search(r"\bmetropolitan transportation authority\b", t, re.I):          # Q5: a named public authority
            found.setdefault("metropolitan transportation authority", "the Metropolitan Transportation Authority")
        for m in HOLDER_DEPT.finditer(t.lower()):
            found.setdefault(m.group(1), "the " + m.group(1))
    return next(iter(found.values())) if len(found) == 1 else None


PART_BOUNDARY = re.compile(r"(?m)^[ \t]*(?:PART\s+[A-Z]{1,3}(?:-\d+)?\b|Part\s+[A-Z]{1,3}(?:-\d+)?\s*$)|\{\{Part\}\}\s+[A-Z]{1,3}(?:-\d+)?\b|\{\{Part\s+[A-Za-z]{1,3}\}\}|(?m:^)[ \t]*Section\s+1\.\s")


def part_starts(text):
    """G3: character offsets where a Part of a multi-Part act begins ('PART B' / 'Part B' headings, an inserted '{{Part}} B', or a numbering
    restart at 'Section 1.'); [] when the act has fewer than two Parts."""
    st = []
    for x in sorted({m.start() for m in PART_BOUNDARY.finditer(text)}):
        if not st or x - st[-1] > 40:          # '{{Part}} D' then 'Section 1.' is one boundary
            st.append(x)
    return st if len(st) >= 2 else []


def part_title(text, pos):
    """G3: the Part heading plus the Part's own first section title (its text up to 'is amended'), for the Part holding offset pos."""
    st = part_starts(text)
    if not st:
        return None
    i = max([j for j, x in enumerate(st) if x <= pos] or [0])
    seg = text[st[i]:st[i + 1] if i + 1 < len(st) else len(text)]
    seg = re.sub(r"^\s*(?:\{\{Part\}\}\s+[A-Z]{1,3}\b|(?:PART|Part)\s+[A-Z]{1,3}(?:-\d+)?)", "", seg)
    m = re.search(r"\b(?:is|are)\s+(?:hereby\s+)?amended\b|\bto\s+read\s+as\s+follows", seg)
    return re.sub(r"\{\{|\}\}", "", seg[:min(m.start() if m else 400, 400)])


APPLY_B50 = True          # Nov 12 2026 (backlog B50): U1 also reads amending sentences that name a subdivision, paragraph or Part of an earlier chapter ('Subdivision (c) of section 153 of part B of chapter 436 ...', 'Section 2 of part O of chapter 56 ...') and a body that reads 'This {{act}} shall ...'; a shortened sunset (new year earlier than the old) is no extension
SUNSET_ITEM_B50 = r"[\w().-]+(?:\s*(?:,|and|through)\s*[\w().-]+)*"
SUNSET_AMEND_B50 = re.compile(r"(?:^|\n)[ \t]*(?:§|Section)\s*\d+\.\s*((?:Sections?|Subdivisions?|Paragraphs?|Subparagraphs?|Items?)\s+" + SUNSET_ITEM_B50 + r"\s+of\s+(?:(?:sections?\s+([\w-]+)\s+of\s+)?(?:(?:sub)?parts?\s+[\w-]+\s+of\s+)*))chapter\s+(\d+)\s+of\s+the\s+laws\s+of\s+((?:19|20)\d{2})\b[^\n]*?\b(?:is|are)\s+(?:hereby\s+)?amended\s+to\s+read\s+as\s+follows:[ \t]*\n+([^\n]+)", re.I)
SUNSET_BODY_B50 = re.compile(r"^\W*(?:(?:§|Section)\s*\d+\.\s*)?(?:\(?[\w-]+[.)]\s+)?(?:\{\{)?\s*(?:this\s+(?:\{\{)?act(?:\}\})?|sections?\b[^.]{0,80}\bof this act)\b", re.I)


def sunset_amend_matches(text):
    """[(section id, chapter, year, body, body offset, match start)] for every amending sentence U1 reads; B50 widens the older Section-N-of-chapter pattern."""
    if not APPLY_B50:
        return [(m.group(1), m.group(2), m.group(3), m.group(4), m.start(4), m.start()) for m in SUNSET_AMEND.finditer(text)]
    out = []
    for m in SUNSET_AMEND_B50.finditer(text):
        first = re.match(r"\w+\s+(" + SUNSET_ITEM_B50 + r")", m.group(1))
        sec = m.group(2) or (first.group(1) if first else "")
        out.append((sec, m.group(3), m.group(4), m.group(5), m.start(5), m.start()))
    return out


def sunset_shortened_swap(sent):
    """B50: True when every bracket-to-brace year swap in the sentence moves the date earlier (a shortened sunset, no extension)."""
    pairs = [(_marked_year(a), _marked_year(b)) for a, b in re.findall(r"\[([^\[\]]*\d[^\[\]]*)\]\s*\{\{([^{}]*\d[^{}]*)\}\}", sent or "")]
    pairs = [(a, b) for a, b in pairs if a and b]
    return bool(pairs) and all(b < a for a, b in pairs)


def sunset_swap_anchor(sent, s_left, default):
    """B50: offset of the first '{{' whose ';'-clause (new matter kept, [deleted] matter dropped) says expire / repealed / remain in force, else None.
    A date swapped inside 'shall take effect ...' or 'shall apply to taxable years ... before January 1, [2012] {{2017}}' is no sunset."""
    for m in re.finditer(r"\{\{", sent):
        lo = sent.rfind(";", 0, m.start()) + 1
        if re.match(r"\s*[A-Za-z]\.?\s*\d+-?[A-Za-z]?\b", sent[m.end():m.end() + 12]):          # '{{a.9560-b,]}}' is a bill number, not a date
            continue
        close = sent.find("}}", m.end())
        hi = sent.find(";", close + 2 if close >= 0 else m.end())          # a ';' inside the braces belongs to the new matter
        clause = re.sub(r"\[[^\[\]]*\]|\{\{|\}\}", "", sent[lo:hi if hi >= 0 else len(sent)])
        if AG9_EXPIRY.search(clause) and not re.search(r"\bapply\s+to\s+(?:taxable|tax)\b", clause, re.I):
            return s_left + m.start()
    return None


def sunset_extension_sentences_pos(text):
    """[(post-amendment sentence, citation, offset of its braced date)]; each sentence is verbatim, trimmed to at most 60 words around the braced date (G3)."""
    out = []
    legacy = {(m.group(1), m.group(2), m.group(3), m.start(4)) for m in SUNSET_AMEND.finditer(text) if SUNSET_BODY.match(m.group(4))} if APPLY_B50 else set()
    for sec_id, chap, yr, body, body_at, _ in sunset_amend_matches(text):
        if "{{" not in body or not (SUNSET_BODY_B50 if APPLY_B50 else SUNSET_BODY).match(body) or not SUNSET_WORDS.search(re.sub(r"\[[^\[\]]*\]", "", body)):
            continue
        a = body_at + body.index("{{")
        if APPLY_B50 and (sec_id, chap, yr, body_at) not in legacy:          # a body the older pattern read keeps its old anchor and sentence unchanged
            a = sunset_swap_anchor(body, body_at, a)          # the line's own '{{' search: a bracketed 'S. 4176-A' or '{{352}}' ahead of the sunset must not hide it
            if a is None:          # no braced date sits in an expiry / repeal / remain-in-force clause: an effective-date or applicability change
                bump("b50_swap_not_in_expiry_clause")
                continue
        sent = context_sentence((a, a + 2), text)[0]
        if APPLY_B50 and (sec_id, chap, yr, body_at) not in legacy:
            if sunset_shortened_swap(sent):
                bump("b50_shortened_sunset_skipped")
                continue
        q = re.sub(r"\[[^\[\]]*\]", "", sent)
        q = re.sub(r"\{\{", "\x01", q); q = re.sub(r"\}\}", "\x02", q)
        q = re.sub(r"\s+", " ", q).strip()
        q = re.sub(r"^(?:§|Section)\s*\d+\.\s*", "", q).strip()
        q = re.sub(r"^\(?\d+[.)]\s+(?=(?:this act|sections?\b))", "", q, flags=re.I).strip()
        q = re.sub(r"\s+([,.;])", r"\1", q)
        if "\x01" in q and "\x02" in q:
            ca, cb = q.index("\x01"), q.index("\x02") - 1
            q = q.replace("\x01", "").replace("\x02", "")
            q = trim_to_window(q, ca, cb)
        q = q.replace("\x01", "").replace("\x02", "")
        if q:
            out.append((q, "Chapter %s of the Laws of %s, § %s" % (chap, yr, sec_id), a))
    return out


def sunset_extension_sentences(text):
    """[(post-amendment sentence, 'Chapter N of the Laws of YYYY, § M')] for each earlier-chapter act-clause section the law re-enacts with braced new matter."""
    return [(q, c) for q, c, _ in sunset_extension_sentences_pos(text)]


def amending_description(text, pos):
    """Q5: the amending sentence ('Section 3 of chapter 206 of the laws of 2010, amending the ... law relating to ..., is amended to read as follows:') above the braced date at pos."""
    last = None
    for m in sunset_amend_matches(text):
        if m[4] <= pos:
            last = m
    return re.sub(r"\s+", " ", text[last[5]:last[4]]) if last else None


def clean_u1_quote(q, text):
    """Nov 11 2026: a U1/B43 sentence cut inside a bracketed deletion ('after June 30, [2017, and provided ...') leaves an unclosed '['
    that quote_present cannot place in the law text (2017-A7245-01, 2021-S6018-01, two HARD failures). Trim back to before the
    unclosed bracket when that restores a match; otherwise keep the sentence and mark it unverified (a soft count, never hard)."""
    if q.count("]") > q.count("["):          # Dec 24 2026 (2017-S2007): the sentence starts inside a deletion; its head is before the '['
        tail = q[q.rfind("]") + 1:].strip()
        at = _mask_deleted(text)
        i = text.find(q[:60])
        a = text.rfind("[", 0, i) if i >= 0 else -1
        if a >= 0 and tail:
            lo = max(at.rfind(". ", 0, a), at.rfind("\n\n", 0, a)) + 1
            t = re.sub(r"\s+", " ", at[lo:a].replace("{{", "").replace("}}", "")).strip() + " " + tail
            if eo.quote_present(t, text):
                bump("u1_quote_joined_over_deletion")
                return t, True
    if eo.quote_present(q, text):
        return q, True
    if q.count("[") > q.count("]"):
        t = q[:q.rfind("[")].rstrip(" ,;")
        if t and eo.quote_present(t, text):
            bump("u1_quote_trimmed_unclosed_bracket")
            return t, True
    bump("u1_quote_unverified")
    return q, False


def sunset_extension_records(law, text, eff, existing, res):
    """U1: (records, unnamed) where records are new power records for the sunset sentences no stored record covers, and unnamed is
    {sentence, title} for the first such sentence when the law's title names no single government body."""
    sents, unnamed = [], None
    law_holder = sunset_holder(law.get("title"), law.get("act_clause"))
    multi_part = bool(part_starts(text))
    for q, c, pos in sunset_extension_sentences_pos(text) + (b44_deleted_expiry_pos(text) if APPLY_B44 else []):
        q, q_ok = clean_u1_quote(q, text)
        amend_desc = amending_description(text, pos) if APPLY_Q5 else None
        if any(overlap(q, r.get("quote") or "") >= 0.6 for r in existing):
            continue
        if multi_part:          # G3: the holder is the Part's own, never the whole act's title
            holder = sunset_holder(part_title(text, pos))
            if holder:
                bump("g3_holder_from_part")
        else:
            holder = law_holder
        if not holder and amend_desc:          # Q5: the amended chapter's own description in the amending sentence names the body
            holder = sunset_holder(amend_desc)
            if holder:
                bump("q5_holder_from_amended_chapter")
        if not holder and APPLY_B123:          # B123: the reprinted section of the extended chapter names the body
            holder = b123_section_holder(text, pos)
            if holder:
                bump("b123_holder_from_chapter_text")
        if holder:
            sents.append((q, c, holder, q_ok))
        elif APPLY_B43:
            sents.append((q, c, None, q_ok))
            bump("b43_sunset_extension_holder_unnamed")
        elif unnamed is None:
            bump("u1_sunset_extension_unnamed")
            unnamed = {"sentence": q, "title": (part_title(text, pos) if multi_part else None) or law.get("title") or ""}
    if not sents:
        return [], unnamed
    ids = [int(m.group(1)) for o in res.get("obligations", []) for m in [re.search(r"-(\d+)$", o.get("obligation_id") or "")] if m]
    nxt = max(ids or [0]) + 1
    out = []
    for i, (q, cit, holder, qv) in enumerate(sents):
        unnamed_holder = holder is None          # B43
        if unnamed_holder:
            holder = "Unspecified"
        o = {"obligation_id": "%s-%02d" % (law["key"], nxt + i), "matter_id": law["key"], "actor_raw": HOLDER_UNNAMED_ACTOR if unnamed_holder else holder, "model_unit": None,
             "agency": holder, "agency_full": holder, "agency_matched": False,          # as the model writes it: the chain below resolves it
             "action_summary": "Continue the authority granted by an earlier chapter, now running to the date in: " + q[:200],
             "deliverable_type": "other", "citation": cit, "quote": q, "quote_verified": qv, "kind_rule": "power", "kind_model": "power",
             "kind_list_item": False, "deadline_kind": "none", "deadline_text": None, "deadline_date": None, "recurrence": "ongoing",
             "affected_groups": [], "extends_existing": True, "record_source": "sunset_extension_holder_unnamed" if unnamed_holder else "sunset_extension_from_title", "provision_kind": "power"}
        if APPLY_B118 and b118_moratorium(q, locate_span(q, text), text):          # L1 (Dec 18 2026): the record is built here as a power and never passes kind_fixes_20261219, so the moratorium wording is set at construction
            o["action_summary"] = o["action_summary"].replace("Continue the authority granted by an earlier chapter", "Continue the moratorium set by an earlier chapter")
        if unnamed_holder:
            o.update(holder_unnamed=True, holder_note=HOLDER_UNNAMED_NOTE)
            attach_jurisdiction(o)
            o.update(agency="Unspecified", agency_full="Unspecified", agency_matched=False)          # attach_jurisdiction may read a locality from the quote; the holder stays unnamed
        else:
            if eo.fix_actor(o, LOOKUP, BY_CANON, stage="private") == "private":
                continue
            canon, full = eo.match_agency(holder, LOOKUP, BY_CANON)          # the crosswalk match finalize_extraction gives every model actor
            if canon:
                o.update(agency=canon, agency_full=full, agency_matched=True)
            attach_jurisdiction(o)
            run_agency_fixes(o, text, law)
        sec_date, sec_src = section_effective(o, text, eff)
        out.append({**o, "kind": "power", "chapter": law["chapter_number"], "chapter_year": law["chapter_year"],
                    "session": law["session"], "print_no": law["print_no"], "law_number_display": law["law_number_display"],
                    "law_title": law["title"], "prime_sponsor": law["sponsor"], "enactment_date": law["enactment_date"],
                    "effective_date": sec_date, "effective_rule": eff["rule"] if sec_src == "law" else ("open_on_expiration_of_other_law" if sec_src == "open" else "section_" + sec_src),
                    "law_expires_date": record_expiry(o, text, eff), "openleg_url": law["openleg_url"], "extraction_model": res.get("model")})
        bump("u1_sunset_extension_built")
    return out, unnamed


APPLY_HOLDER_VERDICTS = True          # Nov 13 2026: data/sunset_holder_verdicts.json, a blind judgment of every stored sunset-extension record; private and not_extension drop, a named government holder sets the agency, unclear and 'unknown government body' stay as stored
HOLDER_VERDICTS_FILE = DATA / "sunset_holder_verdicts.json"
HOLDER_VERDICTS_BY_LAW = {}
HOLDER_VERDICTS_MATCHED = set()
HOLDER_VERDICTS_LOADED = [False]


def _hv_norm(q):
    return re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", q or "")).strip().lower()


def load_holder_verdicts():
    if HOLDER_VERDICTS_LOADED[0]:
        return HOLDER_VERDICTS_BY_LAW
    HOLDER_VERDICTS_LOADED[0] = True
    if HOLDER_VERDICTS_FILE.exists():
        for vid, v in json.load(open(HOLDER_VERDICTS_FILE)).get("records", {}).items():
            HOLDER_VERDICTS_BY_LAW.setdefault(v["law"], []).append((vid, v))
    return HOLDER_VERDICTS_BY_LAW


def holder_verdict_for(law_key, quote):
    """(id, verdict) for the sunset-extension verdict of this law that matches the quote: the first 200 characters, else overlap() >= 0.8; None otherwise."""
    cands = load_holder_verdicts().get(law_key) or []
    nq = _hv_norm(quote)
    if not nq:
        return None
    for vid, v in cands:
        if _hv_norm(v.get("quote"))[:200] == nq[:200]:
            return vid, v
    best = max(((overlap(quote, v.get("quote") or ""), vid, v) for vid, v in cands), default=(0, None, None), key=lambda t: t[0])
    return (best[1], best[2]) if best[0] >= 0.8 else None


def holder_resolves(o, holder, text, law):
    """Resolve a judged holder name through the same agency chain a U1 record gets; returns the resolved field dict or None."""
    if not holder or re.search(r"unknown government body", holder, re.I):
        return None
    cands = [holder]
    base = re.sub(r"\s*\([^)]*\)", "", holder).strip()
    if base and base != holder:
        cands.append(base)
    cands += [m.strip() for m in re.findall(r"\(([^)]*)\)", holder)]
    for cand in cands:
        t = {**o, "actor_raw": cand, "agency": cand, "agency_full": cand, "agency_matched": False}
        for k in ("agency_group", "agency_unit", "jurisdiction", "agency_org_type", "actor_unresolved"):
            t.pop(k, None)
        canon, full = eo.match_agency(cand, LOOKUP, BY_CANON)
        if canon:
            t.update(agency=canon, agency_full=full, agency_matched=True)
        attach_jurisdiction(t)
        run_agency_fixes(t, text, law)
        if t.get("agency_matched") and t.get("agency") not in (None, "Unspecified"):
            return t
    return None


APPLY_B91 = True          # Nov 22 2026 (B91): court clerks and the court system named as their own body fold into Unified Court System (audit B: 2015-A8083 x5)
B91_COURT = re.compile(r"^(?:clerk\s+of\s+(?:the\s+)?courts?\b.*|new york state unified court system|district court)$", re.I)


def b91_court_clerk(o):
    """B91: a named_body agency that is a court clerk or the court system itself resolves to Unified Court System, the clerk kept as the unit."""
    ag = (o.get("agency") or "").strip()
    if o.get("agency_source") != "named_body" or not B91_COURT.match(ag) or "Unified Court System" not in BY_CANON:
        return False
    unit = None if ag.lower().endswith("unified court system") else ag[0].upper() + ag[1:].lower()
    o.update(agency="Unified Court System", agency_full="Unified Court System", agency_matched=True, jurisdiction="state",
             agency_org_type=BY_CANON["Unified Court System"].get("org_type") or "judiciary", agency_group=None,
             agency_unit=o.get("agency_unit") or unit, agency_source="court_clerk_b91")
    return True


B98_HOUSED = {"state athletic commission": "DOS", "athletic commission": "DOS"}          # Nov 23 2026 (B98): a body the law places within a department; window answers named it alone (2015-S5949, gold: DOS / unit State Athletic Commission)


def b98_housed_body(o):
    """B98: a named_body agency that is housed within a department resolves to that department, the body kept as the unit."""
    ag = (o.get("agency") or "").strip()
    parent = B98_HOUSED.get(re.sub(r"^(?:the|new york)\s+", "", ag.lower()))
    if o.get("agency_source") != "named_body" or not parent or parent not in BY_CANON:
        return False
    sub = o.get("agency_unit")
    o.update(agency=parent, agency_full=BY_CANON[parent].get("full") or parent, agency_matched=True, jurisdiction="state",
             agency_org_type=BY_CANON[parent].get("org_type") or "department", agency_group=None,
             agency_unit=sub or "State Athletic Commission", agency_source="housed_body_b98")
    return True


APPLY_B127 = True          # Nov 27 2026 (B127): a county clerk named as its own body is the county (criterion 3: a locality's office is the locality; audit B 2021 x3, 12 db)
B127_CLERK = re.compile(r"^(?:the\s+)?county\s+clerk(?:'s\s+office)?(?:\s+or\s+the\s+county\s+treasurer)?$", re.I)


def b127_county_clerk(o):
    """B127: a named_body 'County Clerk' resolves to the Counties group; the clerk is kept as the unit unless a county is already named."""
    if not APPLY_B127 or o.get("agency_source") != "named_body" or not B127_CLERK.match((o.get("agency") or "").strip()):
        return False
    unit = o.get("agency_unit") if str(o.get("agency_unit") or "").lower().startswith("county of") else "County clerk"
    o.update(agency="Counties", agency_full="Counties", agency_matched=True, jurisdiction="local", agency_org_type="local government group",
             agency_group="Counties", agency_unit=unit, agency_source="county_clerk_b127")
    return True


def b236_holder(o):
    """The holder's own wording for the duplicate key, with '<name> county department/office/board of ...' read as '<name> county'
    (criterion 3), so appointers that share an agency group stay apart (2019-A10629) while county-department twins merge (2025-S8394)."""
    a = re.sub(r"\W+", " ", (o.get("actor_raw") or o.get("actor_resolved_model") or "").lower()).strip()
    a = re.sub(r"^the\s+", "", a)
    m = re.match(r"^([a-z]+(?: [a-z]+)?) county (?:department|office|board|commission|division|bureau)\b", a)
    return m.group(1) + " county" if m else a


APPLY_B245 = True          # Dec 15 2026 (Tal approved): every stored record a blind audit judged not real is dropped by quote match, surviving re-extraction


def _b245_load():
    import sys as _s
    qd = str(HERE.parent / "quality")
    if qd not in _s.path:
        _s.path.insert(0, qd)
    try:
        from score_gold import best_match, quote_only_law
        g = json.loads((HERE.parent / "quality" / "gold.json").read_text())
        ov = json.loads((HERE.parent / "quality" / "gold_overrides.json").read_text())
        return g, set((ov.get("kept_not_real") or {}).keys()), best_match, quote_only_law
    except Exception:
        return {"laws": {}}, set(), (lambda *a: None), (lambda *a: False)


B245_GOLD, B245_KEPT, _b245_best_match, _b245_quote_only = _b245_load()


def _b245_conflict(it, items):
    """True when another gold item of the law has the same sentence (first 80 normalised characters) and is labelled real."""
    k = re.sub(r"[^a-z0-9]+", " ", (it.get("quote") or "").lower()).strip()[:80]
    return bool(k) and any(x is not it and x.get("status") == "real" and not x.get("excluded")
                           and re.sub(r"[^a-z0-9]+", " ", (x.get("quote") or "").lower()).strip()[:80] == k for x in items)


APPLY_N0102_6 = True          # Jan 2 2027 (N0102_6): the B245 pin's conflict guard compares whole sentences, not the first 80 characters (2015-S2001-05, 2025-S8273-05 and 3 more share an opening with a different real sentence)


def _n0102_conflict(it, items):
    """N0102_6: True when another real gold item holds the same sentence: equal normalised quote, or one contains the other (a trimmed copy, 40+ characters)."""
    k = re.sub(r"[^a-z0-9]+", " ", (it.get("quote") or "").lower()).strip()
    if not k:
        return False
    for x in items:
        if x is it or x.get("status") != "real" or x.get("excluded"):
            continue
        j = re.sub(r"[^a-z0-9]+", " ", (x.get("quote") or "").lower()).strip()
        if j and (j == k or (min(len(j), len(k)) >= 40 and (j in k or k in j))):
            return True
    return False


APPLY_B236 = True          # Dec 14 2026 (B236): audit 20261214 B; 17 duplicate pairs in 2025-S8394
APPLY_B233 = True          # Dec 13 2026 (B233): audit 20261213 B (2025-S8394 x36): a named county department or board is the county (criterion 3); 39 records
B233_COUNTY_BODY = re.compile(r"^([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)\s+County\s+(?:Department|Office|Board|Commission|Division|Bureau)\b")


def b233_county_body(o):
    """B233: '<Name> County Department of Public Works' (a local named body) resolves to the Counties group, unit 'County of <Name>'."""
    if not APPLY_B233 or o.get("jurisdiction") not in (None, "local"):
        return False
    m = B233_COUNTY_BODY.match((o.get("agency") or "").strip())
    if not m or m.group(1).lower() in ("local", "local or"):
        return False
    o.update(agency="Counties", agency_full="Counties", agency_matched=True, jurisdiction="local", agency_org_type="local government group",
             agency_group="Counties", agency_unit="County of " + m.group(1), agency_source="county_body_b233")
    return True


APPLY_B144 = True          # Nov 30 2026 (B144): 'Actuary of <NYC pension system>' named bodies are the NYC Office of the Actuary (audit B 2013-A2296 x51; 63 db, 24 tagged state)
B144_ACTUARY = re.compile(r"^(?:the\s+)?actuary\s+of\s+(?:the\s+)?(.+)$", re.I)
B144_NYC_SYSTEM = re.compile(r"new\s+york\s+city|city\s+of\s+new\s+york|police\s+pension\s+fund|fire\s+department\s+pension\s+fund", re.I)


def b144_nyc_actuary(o):
    """B144: a named_body 'Actuary of <a New York City pension system>' resolves to the NYC Office of the Actuary (jurisdiction nyc), the system kept as the unit."""
    if not APPLY_B144 or o.get("agency_source") != "named_body":
        return False
    m = B144_ACTUARY.match((o.get("agency") or "").strip())
    if not m or not B144_NYC_SYSTEM.search(m.group(1)):
        return False
    o.update(agency="NYCOA", agency_full="New York City Office of the Actuary", agency_matched=True, jurisdiction="nyc",
             agency_org_type="Advisory or Regulatory Organization", agency_group=None, agency_unit=m.group(1).strip(), agency_source="nyc_actuary_b144")
    return True


APPLY_B250 = True          # Dec 17 2026 (B250): a named local body left Unspecified (public library, charter school, school district board, local social services district, public college) resolves to its group by actor_raw (criterion 3)
APPLY_B146 = True          # Dec 17 2026 (B146): a court, court clerk, police department, the Actuary or a named locality board left Unspecified resolves to the existing court, NYCOA or locality group
APPLY_B100 = False         # OFF Dec 17 2026: blind judge 0/5 (an "approved assessing unit in the county of X" is a city/town/village unit, not the county; NYC special assessing units go through the Council crosswalk). (B100): 'Municipalities (all)' whose actor or quote names a city, town, village or county takes that narrower group
APPLY_B217 = True          # Dec 17 2026 (B217): 'Assessors (local)' is the assessor's locality group; Municipalities (all) when no locality is named (criterion 3)
LOC_TYPES = {"city": "Cities", "town": "Towns", "village": "Villages", "county": "Counties"}
LOC_STOP = {"in", "to", "and", "or", "shall", "of", "the", "for", "a", "that", "which", "who", "may", "must", "with", "is", "are", "by", "on", "at", "as", "from", "where", "when", "any", "such", "each", "if"}
LOC_NYC = re.compile(r"(?i)new\s+york\s+city|city\s+of\s+new\s+york|population\s+of\s+(?:one\s+million|1,000,000)|\bone\s+million\b")
LOC_NAME = re.compile(r"\b(town|city|village|county)\s+of\s+([A-Za-z][A-Za-z'.-]*(?:\s+[A-Za-z][A-Za-z'.-]*){0,2})", re.I)


def _localities(text):
    """Distinct 'Town of X' style names in a text, as (type, 'Type of Name'); lower-case names are read up to the first stop word."""
    out = []
    for m in LOC_NAME.finditer(text or ""):
        words = []
        for w in m.group(2).split():
            if w.lower() in LOC_STOP or (m.group(2)[:1].isupper() and not w[:1].isupper()):
                break
            words.append(w[:1].upper() + w[1:].lower() if w.islower() else w)
        if words and (m.group(1).lower(), " ".join(words)) not in [(a, b.split(" of ", 1)[1]) for a, b in out]:
            out.append((m.group(1).lower(), m.group(1).capitalize() + " of " + " ".join(words)))
    return out


def _set_group(o, group, unit, source):
    o.update(agency=group, agency_full=group, agency_matched=True, jurisdiction="local", agency_org_type="local government group",
             agency_group=group, agency_unit=unit, agency_source=source)
    return True


B250_LIBRARY = re.compile(r"(?i)\b(?:public\s+librar(?:y|ies)|librar(?:y|ies)\s+systems?|library\s+boards?)\b")
B250_LIB_DISTRICT = re.compile(r"(?i)\blibrary\s+districts?\b")
B250_SCHOOL = re.compile(r"(?i)\b(?:(?:boards?\s+of\s+education|boards?\s+of\s+trustees|trustees)\s+of\s+(?:the\s+|a\s+|each\s+)?(?:(?:central|union\s+free|common|city)\s+)?school\s+districts?|school\s+district\s+boards?)\b")
B250_SOCIAL = re.compile(r"(?i)\b(?:local\s+(?:commissioners?|departments?)\s+of\s+social\s+services|(?:county\s+and\s+city\s+)?(?:departments?|districts?)\s+of\s+social\s+services|social\s+services\s+(?:departments?|districts?))\b")
B250_SUNY = re.compile(r"(?i)^\W*(?:the\s+)?(?:chancellor\s+of\s+the\s+)?state\s+university\s+of\s+new\s+york$|^\W*community\s+colleges?(?:\s+and\s+agricultural\s+and\s+technical\s+institutes)?$")
B250_CUNY = re.compile(r"(?i)^\W*(?:the\s+)?(?:chancellor\s+of\s+the\s+)?city\s+university\s+of\s+new\s+york$")


def b250_local_body(o):
    """B250: an Unspecified record whose actor names a public library, charter school or school district board, local social services district or public college resolves to that group (SUNY or CUNY for the colleges)."""
    raw = o.get("actor_raw") or ""
    if not APPLY_B250 or o.get("agency") != "Unspecified" or not raw or LOC_NYC.search(raw) or re.search(r"(?i)\b(?:and|or)\b.*\b(?:counties|cities|towns|villages)\b", raw):
        return False
    for rx, group in ((B250_LIB_DISTRICT, "Library districts"), (B250_LIBRARY, "Public libraries"), (B250_SCHOOL, "School districts"), (B250_SOCIAL, "Social services districts")):
        if rx.search(raw):
            loc = _localities(raw)
            return _set_group(o, group, loc[0][1] if len(loc) == 1 else None, "local_body_b250")
    for rx, canon in ((B250_SUNY, "SUNY"), (B250_CUNY, "CUNY")):
        if rx.search(raw) and canon in BY_CANON:
            o.update(agency=canon, agency_full=BY_CANON[canon].get("full") or canon, agency_matched=True, jurisdiction="state",
                     agency_org_type=BY_CANON[canon].get("org_type") or "public college", agency_group=None, agency_unit=None, agency_source="local_body_b250")
            return True
    return False


B146_COURT = re.compile(r"(?i)\b(?:(?:city|town|village|county|family|criminal|civil|supreme|surrogate'?s?|district|appellate|problem[-\s]solving)\s+court|court\s+of\s+appeals|chief\s+judge|administrative\s+judge|presiding\s+(?:judge|justice))\b")
B146_POLICE = re.compile(r"(?i)^\W*(?:the\s+)?police\s+(?:department|force)\s+of\s+(?:the\s+)?(?:(city|town|village|county)\s+of\s+)?([a-z'.-]+(?:\s+[a-z'.-]+){0,2})$")
B146_BOARD = re.compile(r"(?i)^\W*(?:the\s+)?(?:(?:town|village|city)\s+(?:boards?|councils?)|(?:governing\s+)?bod(?:y|ies))\s+of\s+(?:the\s+)?(?:towns?|villages?|cities|city)\s+of\s+")
B146_COUNTY_CLERK = re.compile(r"(?i)^\W*(?:the\s+)?county\s+clerks?$")


def b146_named_actor(o):
    """B146: an Unspecified record whose actor is a court or court clerk (Unified Court System), a city, town or village police department (that locality's group), the NYC Actuary, a county clerk or a town or village board of named localities."""
    raw = (o.get("actor_raw") or "").strip()
    if not APPLY_B146 or o.get("agency") != "Unspecified" or not raw:
        return False
    if B146_COURT.search(raw) and "Unified Court System" in BY_CANON and not re.search(r"(?i)\b(?:and|or)\b.*\b(?:counties|cities|towns|villages)\b", raw):
        loc = re.search(r"(?i)\bcity\s+court\s+of\s+([a-z]+(?:\s+[a-z]+)?)\s*$", raw)
        unit = ("City court of " + loc.group(1).title()) if loc else None
        o.update(agency="Unified Court System", agency_full="Unified Court System", agency_matched=True, jurisdiction="state",
                 agency_org_type=BY_CANON["Unified Court System"].get("org_type") or "judiciary", agency_group=None, agency_unit=unit, agency_source="named_actor_b146")
        return True
    if re.match(r"(?i)^\W*(?:the\s+)?actuary\W*$", raw) and B144_NYC_SYSTEM.search(o.get("quote") or ""):
        o.update(agency="NYCOA", agency_full="New York City Office of the Actuary", agency_matched=True, jurisdiction="nyc", agency_org_type="Advisory or Regulatory Organization",
                 agency_group=None, agency_unit=None, agency_source="named_actor_b146")
        return True
    m = B146_POLICE.match(raw)
    if m and not LOC_NYC.search(raw) and (m.group(1) or "").lower() in LOC_TYPES:
        name = " ".join(w.capitalize() for w in m.group(2).split())
        return _set_group(o, LOC_TYPES[m.group(1).lower()], m.group(1).capitalize() + " of " + name, "named_actor_b146")
    if B146_COUNTY_CLERK.match(raw):
        return _set_group(o, "Counties", "County clerk", "named_actor_b146")
    if B146_BOARD.match(raw) and not LOC_NYC.search(raw):
        loc = _localities(raw)
        types = {t for t, _ in loc}
        if loc and len(types) == 1:
            return _set_group(o, LOC_TYPES[loc[0][0]], "; ".join(u for _, u in loc), "named_actor_b146")
    return False


B100_HEAD = re.compile(r"(?i)\b(city|town|village|county)\b")


def _b100_target(o):
    """The narrower group and unit for a record whose agency is a catch-all municipal group, or None."""
    raw, q = o.get("actor_raw") or "", o.get("quote") or ""
    if LOC_NYC.search(raw + " " + q):
        return None
    unit = o.get("agency_unit") or ""
    m = re.match(r"^(City|Town|Village|County) of [^;]+$", unit)
    if m:
        return LOC_TYPES[m.group(1).lower()], unit
    types = {t.lower() for t in B100_HEAD.findall(raw)}
    if len(types) != 1 or re.search(r"(?i)\bstate\b|\b(?:and|or|not|including|entity)\b", raw):
        return None
    t = types.pop()
    loc = [u for tt, u in _localities(raw + " " + q) if tt == t]
    return LOC_TYPES[t], (loc[0] if len(loc) == 1 else None)


def b100_narrow_group(o):
    """B100: 'Municipalities (all)' whose unit, actor or quote names one city, town, village or county takes that group."""
    if not APPLY_B100 or o.get("agency") != "Municipalities (all)" or o.get("agency_source") in ("named_body", "crosswalk"):
        return False
    t = _b100_target(o)
    return bool(t) and _set_group(o, t[0], t[1], "narrower_group_b100")


def b217_assessor(o):
    """B217: 'Assessors (local)' resolves to the locality group of the assessor (Municipalities (all) when no locality is named)."""
    if not APPLY_B217 or o.get("agency") != "Assessors (local)":
        return False
    raw, q = o.get("actor_raw") or "", o.get("quote") or ""
    if LOC_NYC.search(raw + " " + q):
        return False
    t = _b100_target(dict(o, agency_unit=None))
    if not t:
        loc = _localities(q)
        if len({u for _, u in loc}) != 1:
            return False          # Dec 17 2026 (orchestrator): with no named locality, 'Assessors (local)' is more specific than 'Municipalities (all)'; leave it
        t = (LOC_TYPES[loc[0][0]], loc[0][1])
    return _set_group(o, t[0], t[1], "assessor_locality_b217")


def agency_folds_20261217(o):
    """B250, B146, B100 and B217, in that order; the first that applies wins."""
    return b250_local_body(o) or b146_named_actor(o) or b100_narrow_group(o) or b217_assessor(o) or b157_agency(o)


def b157_agency(o):
    """L2 (Dec 18 2026): a public group self-insurer (a group of public entities, Dec 17 ruling) resolves to Municipalities (all) when no agency was found (2023-S6410-04, -06, -14, -16, -20)."""
    if o.get("agency") not in (None, "", "Unspecified") or not B157_PUBLIC_GROUP.search(o.get("actor_raw") or ""):
        return False
    o.update(agency="Municipalities (all)", agency_full="Municipalities (all)", agency_matched=True, jurisdiction="local", agency_org_type="local government group",
             agency_group="Municipalities (all)", agency_source="public_group_self_insurer")
    return True


APPLY_B164 = True          # Dec 1 2026 (B164): 'the city school district of the city of New York' resolved to the BERS retirement board (6) or a long named body; it is NYC Public Schools (audit 20261201b A: 2023-S843-02..04)
B164_NYC_SCHOOLS = re.compile(r"(?i)city\s+school\s+district\s+of\s+the\s+city\s+of\s+new\s+york|^(?:the\s+)?new\s+york\s+city\s+(?:school\s+district|board\s+of\s+education|department\s+of\s+education)\b")


def b164_nyc_schools(o):
    """B164: an actor naming the NYC city school district or board of education (not its retirement system) resolves to NYCPS."""
    raw = o.get("actor_raw") or ""
    if not APPLY_B164 or not B164_NYC_SCHOOLS.search(raw) or re.search(r"(?i)retirement|pension", raw) or o.get("agency") == "NYCPS":
        return False
    if o.get("agency") not in ("New York City Board of Education Retirement Board", "School districts", "Unspecified") and o.get("agency_source") != "named_body":
        return False
    o.update(agency="NYCPS", agency_full="New York City Public Schools", agency_matched=True, jurisdiction="nyc", agency_org_type="Mayoral Agency",
             agency_group=None, agency_unit=None, agency_source="nyc_schools_b164")
    return True


APPLY_B169 = True          # Dec 1 2026 (B169): 'a city having a population of one million or more' is New York City (audit 20261201c A; 15 records left as Cities, 'City of One Million' or Unspecified)
B169_MILLION = re.compile(r"(?i)^\W*(?:the\s+|a\s+|any\s+|each\s+|every\s+|such\s+)?cit(?:y|ies)\s+(?:having\s+|with\s+)?(?:a\s+)?population\s+(?:of\s+(?:one\s+million|1,000,000)\s+or\s+more|(?:over|in\s+excess\s+of)\s+(?:one\s+million|1,000,000))")


def b169_city_of_million(o):
    """B169: an actor that is itself 'a city with a population of one million or more' resolves to New York City; exclusions ('outside of', 'other than') never start the phrase, so they do not match."""
    if not APPLY_B169 or not B169_MILLION.match(o.get("actor_raw") or "") or o.get("agency") not in ("Cities", "Unspecified"):
        return False
    o.update(agency="New York City", agency_full="New York City", agency_matched=True, jurisdiction="nyc", agency_org_type="local government group",
             agency_group="New York City", agency_unit=None, agency_source="city_of_million_b169")
    return True


APPLY_B130 = True          # Dec 18 2026 (B130): 'the commissioner of the department responsible for the licensure or certification' of adult care facilities is DOH (12 records left Unspecified)
APPLY_B147 = False  # OFF Dec 18 2026, judge 1/4: clears the unit but leaves the wrong agency on library-board records;          # Dec 18 2026 (B147): a locality unit with trailing function words ('Town of Ballston on') or a clause inside it ('Same Manner Which School District') is trimmed or cleared
APPLY_B178 = True          # Dec 18 2026 (B178): a governing body kept in the unit ('City of Yonkers City Council') is the locality; a unit that is a fire district under a town, village or city group is Fire districts
APPLY_B79 = False  # OFF Dec 18 2026, gold contradicts: 5 of 6 gold-real items (2017-A9505-112..114, 2021-S2755-11, 2023-S7537-04) expect the board as the Governor's unit;          # Dec 18 2026 (B79): an appointer's unit holding the board it appoints to ('Governor' / 'Commission on Judicial Compensation') is cleared
APPLY_B53 = True           # Dec 18 2026 (B53): 'the local or county office for the aging' is the Counties group
APPLY_B78 = True           # Dec 18 2026 (B78): school personnel, school administrators and superintendents are School districts; a district attorney is the Counties group (criterion 3)
APPLY_B81 = True           # Dec 18 2026 (B81): bare 'the city' / 'such city' in a law whose text names only the city of New York is New York City
APPLY_B211 = False  # OFF Dec 18 2026, judge 4/6: named one village on a statewide GML 371-a duty (2021-S415-42);          # Dec 18 2026 (B211): 'a traffic violations bureau' in a photo-enforcement law is the one city, town or village the law names
APPLY_B253 = True          # Dec 18 2026 (B253): New York City marshals are New York City; a public administrator is the Counties group
APPLY_B189 = True          # Dec 18 2026 (B189): 'the administrator designated by the chancellor to supervise district seventy-five' is NYC Public Schools
B147_TRAIL = re.compile(r"(?:\s+(?:on|which|that|the|of|in|a|an|and|or|to|for|by|at|as|with|who|where|when))+$", re.I)
B147_CLAUSE = re.compile(r"\b(?:which|that|manner|whose|who)\b", re.I)
B178_BODY = re.compile(r"^((?:City|Town|Village|County) of [A-Z][A-Za-z.'-]*(?:\s+[A-Z][A-Za-z.'-]*){0,2}?)\s+(?:(?:City|Town|Village|County)\s+)?(?:Common Council|Council|Board of Trustees|Board of Supervisors|Board of Legislators|Board|Legislature|Legislative Body)$")
B79_BOARD = re.compile(r"(?i)\b(?:commission|board|council|committee|task\s*force|panel|authority)\s*$")
B79_OFFICIAL = {"Governor", "Lieutenant Governor", "Comptroller", "Attorney General"}
B53_AGING = re.compile(r"(?i)^\W*(?:the\s+)?local\s+or\s+county\s+office\s+for\s+the\s+aging\W*$")
B78_SCHOOL = {"school personnel", "school administrator or superintendent"}
B78_SUPT = re.compile(r"(?i)^\W*(?:the\s+|a\s+)?(?:appropriate\s+)?(?:school\s+)?superintendents?\s+of\s+schools\b")
B78_DA = re.compile(r"(?i)^\W*(?:the\s+|a\s+)?(?:county\s+)?district\s+attorney\W*$")
B81_BARE = re.compile(r"(?i)^\W*(?:the|such)\s+city\W*$")
B81_OTHER_LOC = re.compile(r"\b(?:[Cc]ity|[Tt]own|[Vv]illage)\s+of\s+(?!New\s+York\b)[A-Z]")
B211_BUREAU = re.compile(r"(?i)^\W*a\s+traffic\s+violations\s+bureau\b")
B211_AGENCIES = ("Traffic Violations Bureau", "Traffic Violations Bureau Or Court Having Jurisdiction Over Traffic Infractions", "Unspecified")
B253_MARSHAL = re.compile(r"(?i)^\W*(?:an?\s+|the\s+)?(?:new\s+york\s+city\s+marshals?|marshals?\s+of\s+the\s+city\s+of\s+new\s+york|city\s+marshals?\s+of\s+the\s+city\s+of\s+new\s+york)\W*$")
B253_PUBADM = re.compile(r"(?i)^\W*(?:an?\s+|the\s+)?public\s+administrators?\W*$")
B189_ADMIN = re.compile(r"(?i)administrator\s+designated\s+by\s+the\s+chancellor\s+to\s+supervise\s+district\s+seventy-five")
B130_ADULT = re.compile(r"(?i)department\s+responsible\s+for\s+the\s+licensure\s+or\s+certification")


def _set_nyc_group(o, unit, source):
    o.update(agency="New York City", agency_full="New York City", agency_matched=True, jurisdiction="nyc", agency_org_type="local government group",
             agency_group="New York City", agency_unit=unit, agency_source=source)
    return True


def b130_adult_care(o, text):
    """B130: an Unspecified licensing commissioner whose law is about adult care facilities is DOH."""
    if not APPLY_B130 or o.get("agency") != "Unspecified" or not B130_ADULT.search(o.get("actor_raw") or "") or "DOH" not in BY_CANON:
        return False
    if not re.search(r"(?i)adult\s+care\s+facilit|adult\s+homes?|enriched\s+housing", (text or "") + " " + (o.get("quote") or "")):
        return False
    o.update(agency="DOH", agency_full=BY_CANON["DOH"].get("full_name") or "Department of Health", agency_matched=True, jurisdiction="state",
             agency_org_type=BY_CANON["DOH"].get("org_type") or "department", agency_group=None, agency_unit=None, agency_source="adult_care_b130")
    return True


def b147_unit_junk(o):
    """B147: trailing function words are cut from a locality unit; a unit that holds a clause is cleared."""
    u = o.get("agency_unit") or ""
    if not APPLY_B147 or o.get("jurisdiction") not in (None, "local") or o.get("agency") not in LOC_GROUPS_B:
        return False
    new = B147_TRAIL.sub("", u).strip()
    if B147_CLAUSE.search(new):
        new = None
    if new == u or not u:
        return False
    o["agency_unit"] = new or None
    o["agency_source"] = o.get("agency_source") or "unit_trim_b147"
    return True


LOC_GROUPS_B = {"Counties", "Towns", "Cities", "Villages", "School districts", "Fire districts", "Municipalities (all)", "Special districts", "Public libraries", "Library districts", "Social services districts"}


def b178_body_unit(o):
    """B178: 'City of Cortland Common Council' is the locality; a 'Fire District' unit under a town, village or city group is Fire districts."""
    if not APPLY_B178 or o.get("jurisdiction") not in (None, "local"):
        return False
    u, ag = o.get("agency_unit") or "", o.get("agency")
    if ag in ("Counties", "Towns", "Cities", "Villages"):
        m = B178_BODY.match(u)
        if m:
            o["agency_unit"] = m.group(1)
            return True
        if re.search(r"(?i)fire\s+district$", u) and re.match(r"(?i)^(?:town|village|city|county) of ", u):
            return _set_group(o, "Fire districts", u, "fire_district_b178")
    return False


def b79_unit(o):
    """B79: an appointing official's unit that names the board served is cleared (the unit belongs to the holder)."""
    u = o.get("agency_unit") or ""
    if not APPLY_B79 or o.get("agency") not in B79_OFFICIAL or not u or not re.search(r"(?i)governor|comptroller|attorney\s+general", o.get("actor_raw") or "") or not B79_BOARD.search(u) or o.get("agency_source") not in (None, "alias", "crosswalk"):
        return False
    if not re.search(r"(?i)\bappoint|\bdesignat|\brecommendation\b", o.get("quote") or "") or u.lower() in (o.get("actor_raw") or "").lower():
        return False
    o["agency_unit"] = None
    return True


def b53_b78_b253_named(o):
    """B53, B78 and B253: a named_body or Unspecified local office resolves to its group (criterion 3)."""
    raw, ag, src = (o.get("actor_raw") or "").strip(), o.get("agency") or "", o.get("agency_source")
    if LOC_NYC.search(raw) and not B253_MARSHAL.match(raw):
        return False
    if APPLY_B53 and src == "named_body" and B53_AGING.match(ag):
        return _set_group(o, "Counties", "Local office for the aging", "local_office_b53")
    if APPLY_B78:
        if src == "named_body" and ag.lower() in B78_SCHOOL:
            return _set_group(o, "School districts", None, "school_role_b78")
        if ag == "Public schools (all)" and B78_SUPT.match(raw):
            return _set_group(o, "School districts", None, "school_role_b78")
        if src == "named_body" and ag == "District Attorney" and B78_DA.match(raw):
            return _set_group(o, "Counties", "District attorney", "district_attorney_b78")
    if APPLY_B253 and ag == "Unspecified":
        if B253_MARSHAL.match(raw):
            return _set_nyc_group(o, "New York City marshals", "marshal_b253")
        if B253_PUBADM.match(raw):
            return _set_group(o, "Counties", "Public administrator", "public_administrator_b253")
    return False


def b189_chancellor_admin(o):
    """B189: the D75 administrator the Chancellor designates is NYC Public Schools."""
    if not APPLY_B189 or o.get("agency_source") != "named_body" or not B189_ADMIN.search(o.get("actor_raw") or "") or "NYCPS" not in NYC_BY:
        return False
    o.update(agency="NYCPS", agency_full="New York City Public Schools", agency_matched=True, jurisdiction="nyc", agency_org_type="Mayoral Agency",
             agency_group=None, agency_unit=None, agency_source="nyc_schools_b189")
    return True


def b81_nyc_bare(o, text):
    """B81 and B228: a bare 'the city' filed as Cities or Municipalities (all) in a law that names only the city of New York is New York City."""
    if not APPLY_B81 or not text or o.get("agency") not in ("Cities", "Municipalities (all)", "Unspecified") or not B81_BARE.match(o.get("actor_raw") or ""):
        return False
    if o.get("agency_unit") and not LOC_NYC.search(o.get("agency_unit")) or not re.search(r"(?i)city\s+of\s+new\s+york|new\s+york\s+city", text) or B81_OTHER_LOC.search(text):
        return False
    return _set_nyc_group(o, None, "nyc_bare_city_b81")


def b211_bureau(o, text):
    """B211: a traffic violations bureau in a law that names one locality is that locality's group."""
    if not APPLY_B211 or o.get("agency") not in B211_AGENCIES or not B211_BUREAU.match(o.get("actor_raw") or "") or not text:
        return False
    loc = _localities(re.sub(r"[{}]", "", text))
    nyc = bool(re.search(r"(?i)city\s+of\s+new\s+york|new\s+york\s+city", text))
    if nyc and not loc:
        return _set_nyc_group(o, None, "bureau_locality_b211")
    if len({u for _, u in loc}) == 1 and not nyc and re.match(r"^(?:City|Town|Village) of [A-Z]", loc[0][1]):
        return _set_group(o, LOC_TYPES[loc[0][0]], loc[0][1], "bureau_locality_b211")
    return False


def agency_folds_20261218(o, text=None):
    """B130, B147, B178, B79, B53/B78/B253, B189, B81 and B211, in that order; the first that applies wins. Each only moves a record off a broader or junk holder."""
    return (b130_adult_care(o, text) or b189_chancellor_admin(o) or b53_b78_b253_named(o) or b81_nyc_bare(o, text) or b211_bureau(o, text)
            or b178_body_unit(o) or b147_unit_junk(o) or b79_unit(o))


APPLY_B170 = True          # Dec 1 2026 (B170): bare 'the authority' / 'the agency' / 'the corporation' filed under a local group takes the body the law defines ('"Authority" shall mean the Albany county pine hills land authority created by this title'); audit 20261201c B, 2023-S9569 x65; 84 db
B170_TERMS = {"the authority": "Authority", "authority": "Authority", "the agency": "Agency", "the corporation": "Corporation"}


def b170_defined_body(o, text):
    """B170: resolve a bare defined term to the body the law's own definition names, when the record sits in a local group."""
    raw = (o.get("actor_raw") or "").strip().lower()
    term = B170_TERMS.get(raw)
    if not term or o.get("agency") not in ("Counties", "Cities", "Towns", "Villages") or not text:
        return False
    flat = re.sub(r"\{\{|\}\}", "", text)
    m = re.search(r'["\u201c]' + term + r'["\u201d]\s+(?:shall\s+)?means?\s+(?:the\s+)?([A-Za-z][^.;:,"]{4,120}?)(?:\s+(?:created|established|continued)\b|[.;,])', flat)
    if not m or not re.search(r"(?i)\b" + term.lower() + r"\b", m.group(1)):
        return False
    name = " ".join(w if w.isupper() else (w[0].upper() + w[1:]) if w.lower() not in ("of", "the", "and", "for", "in") else w.lower() for w in m.group(1).split())
    name = name[0].upper() + name[1:]
    o.update(agency=name, agency_full=name, agency_matched=True, jurisdiction="local", agency_org_type="public authority",
             agency_group=None, agency_unit=o.get("agency_unit"), agency_source="defined_body_b170")
    return True


def apply_holder_verdicts(law, text, lists):
    """Match each sunset-extension record to its verdict by law and quote; drop private and not_extension, set the agency of a named government holder."""
    if not APPLY_HOLDER_VERDICTS or law["key"] not in load_holder_verdicts():
        return
    for lst in lists:
        keep = []
        for o in lst:
            hv = holder_verdict_for(law["key"], o.get("quote") or "")
            if not hv:
                keep.append(o); continue
            vid, v = hv
            HOLDER_VERDICTS_MATCHED.add(vid)
            verdict = v.get("verdict")
            if verdict == "private" and APPLY_B207:          # B207: a government holder named in the reason keeps the extension
                _h207 = b207_public_holder(v.get("why"))
                if _h207 is not None:
                    verdict, v = "government", {**v, "holder": _h207 or None}
                    bump("b207_public_holder_kept")
            if verdict in ("private", "not_extension"):
                o["matter_id"] = law["key"]
                if verdict == "private":
                    drop(o, "sunset_private_holder", "blind judgment: the extended provisions bind a private party, not a government body (%s)" % (v.get("why") or "")[:160])
                else:
                    drop(o, "sunset_not_extension", "blind judgment: the sentence does not extend an earlier chapter's government duty or power (%s)" % (v.get("why") or "")[:160])
                bump("holder_verdict_" + verdict)
                continue
            if verdict == "government":
                t = holder_resolves(o, v.get("holder"), text, law)
                if t:
                    before = (o.get("agency"), bool(o.get("holder_unnamed")))
                    for k in ("agency", "agency_full", "agency_matched", "agency_group", "agency_unit", "jurisdiction", "agency_org_type"):
                        if k in t:
                            o[k] = t[k]
                    if o.get("holder_unnamed"):
                        o["actor_raw"] = v.get("holder")
                    o.pop("holder_unnamed", None); o.pop("holder_note", None); o.pop("actor_unresolved", None)
                    o["holder_verdict"] = "government"
                    bump("holder_verdict_reassigned" if before != (o.get("agency"), False) else "holder_verdict_same")
                else:
                    bump("holder_verdict_government_unresolved")
            else:
                bump("holder_verdict_kept_" + str(verdict))
            keep.append(o)
        lst[:] = keep


APPLY_RECHECK_FIXES = True          # Dec 21 2026: data/recheck_record_fixes.json, 660 blind-verified field corrections and drops to stored records, matched by law + quote + actor_raw (ids renumber on re-ask)
RECHECK_FIXES_FILE = DATA / "recheck_record_fixes.json"
RECHECK_BY_LAW = {}
RECHECK_LOADED = [False]
RECHECK_AGENCY_KEYS = ("agency", "agency_full", "agency_matched", "agency_group", "jurisdiction", "agency_org_type")


def load_recheck_fixes():
    if RECHECK_LOADED[0]:
        return RECHECK_BY_LAW
    RECHECK_LOADED[0] = True
    if RECHECK_FIXES_FILE.exists():
        for fid, v in json.load(open(RECHECK_FIXES_FILE)).get("records", {}).items():
            RECHECK_BY_LAW.setdefault(v["law"], []).append((fid, v))
    return RECHECK_BY_LAW


def _rc_key(quote, actor):
    return (_hv_norm(quote)[:200], re.sub(r"\s+", " ", (actor or "").strip().lower()))


def apply_recheck_fixes(law, text, lists, only=None):
    """Match each stored-record correction by law + quote + actor_raw (siblings share a quote, so the holder keeps them apart); a drop removes the record, a fix sets the fields (an agency fix carries its derived fields), a kind fix moves the record between the duty and power lists. Each correction is used once."""
    if not APPLY_RECHECK_FIXES or law["key"] not in load_recheck_fixes():
        return
    pool = {}
    for fid, v in load_recheck_fixes()[law["key"]]:
        if only is not None and fid not in only:
            continue
        pool.setdefault(_rc_key(v.get("quote"), v.get("actor_raw")), []).append((fid, v))
    moves = []
    for li, lst in enumerate(lists):
        keep = []
        for o in lst:
            cands = pool.get(_rc_key(o.get("quote"), o.get("actor_raw"))) or (pool.get(_rc_key(o.get("quote_original"), o.get("actor_raw"))) if only is not None else None) or []
            hit = next((c for c in cands if (not c[1].get("citation") or c[1]["citation"] == o.get("citation"))
                        and (not c[1].get("holder") or c[1]["holder"] in ([o.get("agency"), o.get("agency_unit")], [merged_name(o), o.get("agency_unit")], [merged_name(o), merged_unit(o)]))), None)          # Dec 27 2026: a fix may name the citation when two sections hold one sentence, and (Dec 29) the holder when co-holders share one actor phrase
            if hit is None:
                keep.append(o); continue
            cands.remove(hit)
            fid, v = hit
            if v.get("drop"):
                o["matter_id"] = law["key"]
                drop(o, "recheck_not_real", "blind recheck judged this record not real (%s)" % (v.get("why") or "")[:160])
                bump("recheck_drop")
                continue
            for k, val in (v.get("fixes") or {}).items():
                if k == "agency" and isinstance(val, dict):
                    for ak in RECHECK_AGENCY_KEYS:
                        if ak in val:
                            o[ak] = val[ak]
                    o.pop("holder_unnamed", None); o.pop("holder_note", None); o.pop("actor_unresolved", None)
                elif k == "kind":
                    o["kind"] = o["kind_rule"] = val
                    o["kind_adjusted"] = "recheck_kind"
                    if val == "power" and "deadline_kind" not in (v.get("fixes") or {}):     # Dec 22 2026: a power carries no deadline (validate hard check)
                        o["deadline_kind"], o["deadline_date"] = "none", None
                else:
                    o[k] = val
            o["recheck_fix"] = fid
            bump("recheck_fix_applied")
            if (v.get("fixes") or {}).get("kind") and (v["fixes"]["kind"] == "power") != (li == 1):
                moves.append((li, o)); continue
            keep.append(o)
        lst[:] = keep
    for li, o in moves:
        lists[1 - li].append(o)
        lists[1 - li].sort(key=lambda r: r["obligation_id"])
    for cands in pool.values():
        for fid, v in cands:
            bump("recheck_unmatched")
            RECHECK_UNMATCHED.append(fid)


RECHECK_UNMATCHED = []


def recheck_second_pass(law, text, law_d, law_p):
    """Dec 29 2026: a correction made from the stored record can miss the record in the first pass, which runs before later steps restore it or trim its quote. The ones
    left over are tried once more on the final records."""
    left = [f for f in RECHECK_UNMATCHED if re.match(re.escape(law["key"]) + r"\|(?:BL(?:12(?:29|3\d)|0[1-9]\d\d)|X2[36])_", f)]
    if not left:
        return
    RECHECK_UNMATCHED[:] = [f for f in RECHECK_UNMATCHED if f not in left]
    bump("recheck_unmatched", -len(left)); bump("recheck_second_pass", len(left))
    apply_recheck_fixes(law, text, (law_d, law_p), only=set(left))


def apply_fixes_to_restored(law, text, law_d, law_p):
    """Dec 23 2026: restored records come back after apply_recheck_fixes has run, so their own corrections are applied here (2015-S5948)."""
    if not APPLY_RECHECK_FIXES or law["key"] not in load_recheck_fixes():
        return
    lists = tuple([o for o in lst if o.get("restored_by") == "audit_confirmed_miss" and not o.get("recheck_fix")] for lst in (law_d, law_p))
    if not any(lists):
        return
    ids = {id(o) for lst in lists for o in lst}
    before = len(RECHECK_UNMATCHED)
    apply_recheck_fixes(law, text, lists)
    del RECHECK_UNMATCHED[before:]          # corrections of the other records were matched in the first pass
    for lst, new in zip((law_d, law_p), lists):
        lst[:] = [o for o in lst if id(o) not in ids] + list(new)


APPLY_X5 = True          # Nov 3 2026: live-path fix for 'shall have the following powers and duties: 1. to ...' items (2011-S4376)
MANDATORY_LEAD_X5 = re.compile(r"\bshall\s+have\s+(?:the\s+)?following\s+powers\s+and\s+(?:duties|responsibilities)\b", re.I)


def x5_infinitive_lead(span, text):
    """X5: the lead of an infinitive list item. Item 1 sits in the lead paragraph itself ('... powers and duties: 1. to promulgate'), the others are
    numbered paragraphs under it; the walked-back lead of items 2+ is item 1's paragraph, which infinitive_lead_kind cuts at the first label."""
    a = text.rfind("\n", 0, span[0]) + 1
    pre = text[a:span[0]]
    if re.search(r":\s*(?:\{\{)?\s*\[?\d+\.\]?\s*(?:\{\{)?\s*$", pre):
        return pre
    for fn in (list_lead_in, imperative_lead_in, scan_back_lead_in):
        ld = fn(span, text)
        if ld and MANDATORY_LEAD_X5.search(re.sub(r"\{\{|\}\}", "", ld)) and infinitive_lead_kind(ld) == "duty":
            return ld
    return None


APPLY_LONG_SEAM = True    # Nov 13 2026 (B64): a law merged from windows keeps one record per provision; overlapping windows had stored the same sentence twice, often with fields that disagree


def _seam_index(text):
    masked = _mask_deleted(text)
    flat, offs = [], []
    for m in re.finditer(r"[A-Za-z0-9]", masked):
        flat.append(m.group(0).lower()); offs.append(m.start())
    return "".join(flat), offs


def _seam_span(quote, idx):
    """(start, end, occurrences) of the quote in the law's alphanumeric stream, else None."""
    flat, offs = idx
    q = eo.alnum(quote)
    if len(q) < 8:
        return None
    i = flat.find(q)
    if i < 0:
        return None
    return offs[i], offs[i + len(q) - 1] + 1, flat.count(q)


def _seam_actor_key(o):
    ag = o.get("agency")
    if ag and ag != "Unspecified":
        return (ag, o.get("agency_unit"), o.get("jurisdiction"))
    return ("Unspecified", re.sub(r"[^a-z0-9]+", " ", (o.get("actor_raw") or "").lower()).strip())


def _seam_completeness(o):
    return (o.get("agency") not in (None, "", "Unspecified"), bool(o.get("deadline_date")) + bool(o.get("recurrence")), bool(o.get("quote_verified")), len(o.get("quote") or ""))


def collapse_window_seams(lst, text, law_key=None):
    """B64: records of a law merged from windows whose quotes locate to the same span of the law text (80%+ of the shorter, quote found once)
    or overlap 80%+ word for word, for the same actor, are one provision; keeps the most complete (resolved agency, deadline and
    recurrence filled, verified, longer quote). Returns the dropped records, each already listed as rule window_seam_duplicate."""
    if len(lst) < 2:
        return []
    idx = _seam_index(text)
    info = [(o, _seam_span(o.get("quote") or "", idx), _seam_actor_key(o)) for o in lst]
    par = list(range(len(info)))

    def find(x):
        while par[x] != x:
            par[x] = par[par[x]]; x = par[x]
        return x
    for i in range(len(info)):
        oa, sa, ka = info[i]
        for j in range(i + 1, len(info)):
            ob, sb, kb = info[j]
            if judged_appointer(oa) or judged_appointer(ob):
                continue
            if ka != kb and not ("Unspecified" in (ka[0], kb[0]) and (oa.get("actor_raw") or "").strip().lower() == (ob.get("actor_raw") or "").strip().lower()):
                continue
            if sa and sb:
                if sa[2] != 1 or sb[2] != 1:
                    continue
                inter = min(sa[1], sb[1]) - max(sa[0], sb[0])
                same = inter > 0 and inter >= 0.8 * min(sa[1] - sa[0], sb[1] - sb[0])
            else:
                qa, qb = oa.get("quote") or "", ob.get("quote") or ""
                same = overlap(qa, qb) >= 0.8 and same_provision(qa, qb)
            if same and not (APPLY_SECOND_ACT and second_act(oa, ob)):
                par[find(i)] = find(j)
    groups = {}
    for i in range(len(info)):
        groups.setdefault(find(i), []).append(i)
    gone = []
    for g in groups.values():
        if len(g) < 2:
            continue
        best = max(g, key=lambda i: (_seam_completeness(info[i][0]), -i))
        for i in g:
            if i == best:
                continue
            o = info[i][0]
            o["matter_id"] = law_key or o.get("matter_id")
            drop(o, "window_seam_duplicate", "the same provision as %s, stored twice from overlapping windows; the more complete record stays" % info[best][0].get("obligation_id"))
            DROPPED[-1]["kept_id"] = info[best][0].get("obligation_id")
            gone.append(o)
    ids = {id(o) for o in gone}
    lst[:] = [o for o in lst if id(o) not in ids]
    return gone


APPLY_KIND_20261219 = True          # Dec 19 2026: the per-rule switches below (B103, B86, B252, B38, B59, B188, B248, B25) run only while this is on
APPLY_B103 = True          # Dec 19 2026 (B103): '[may] {{shall}}' in the marked sentence: a may struck and a shall added makes the record a duty
APPLY_B86 = False  # OFF Dec 18 2026, judge 1/2: "must file" binds the regulated party, not the commission;           # Dec 19 2026 (B86): 'will' or 'must' as the main modal of a government actor's clause is a duty
APPLY_B252 = True          # Dec 19 2026 (B252): 'shall be enforced (concurrently) by X' is a duty of X (criterion 4)
APPLY_B59 = True           # Dec 19 2026 (B59): a 'shall be authorized to' / 'is hereby authorized to' lead is a power lead, its items stay powers
APPLY_B188 = True          # Dec 19 2026 (B188, keeper for B181): an item under a power lead stays a power even when a subordinate clause inside it holds 'shall'
APPLY_B248 = False  # OFF Dec 18 2026, judge 6/9: an item under a "shall include ... the following" colon clause is a duty;          # Dec 19 2026 (B248): rescued_imperative_item keeps the model's power when the item has no mandatory word and its lead is not mandatory
APPLY_POWER_LEAD = True          # Dec 30 2026 (two blind readers, 25 of 25): "The Commission shall have all powers necessary ... including the power to:" was read as an order because of its "shall have"
_POWER_LEAD = re.compile(r"(?i)\bpowers?\b[^:;.]{0,120}?(?:\bto\b|\bfollowing\b|\binclud(?:e|ing)\b[^:;.]{0,60})[^:;.]{0,40}:?\W*$"
                         r"|\b(?:authorized|empowered|authority)\b[^:;.]{0,60}\bto\b[^:;.]{0,60}:?\W*$|\bmay\b[^:;.]{0,60}:?\W*$")
_ORDER_LEAD = re.compile(r"(?i)\bshall\s*:|\bdut(?:y|ies)\b|responsibilit|\bfunctions\b|\bshall (?!have\b|include\b|be (?:hereby )?(?:authorized|empowered)|not be limited)|\bmust\b|\brequired\b|\bdirected\b")


_NEGATED_LEAD = re.compile(r"(?i)\b(?:may|shall|is|are) not\b(?! be limited)|\b(?:no|neither|nor)\b[^:;.]{0,80}\b(?:may|authorized|empowered|powers?)\b")


def power_lead(lead):
    """True when the lead-in's last sentence only grants: "shall have the power to:", "is authorized to:". A lead that names duties or orders an act is not one."""
    s = re.split(r"(?<=[.;])\s+(?=[A-Z])", (lead or "").strip())[-1]
    return bool(_POWER_LEAD.search(s)) and not _ORDER_LEAD.search(s) and not _NEGATED_LEAD.search(s)


B103_MARK = re.compile(r"\[\s*may\s*\]\s*\{\{\s*(?:shall|must)\b", re.I)
B86_SUBORD = re.compile(r"\b(?:that|which|who|whom|whose|if|unless|until|whether|so that|as|when|where|because|since|while|although|than|after|before)\b", re.I)
B86_MODAL = re.compile(r"\b(?:will|must)\b(?!\s+be\b)", re.I)
B252_RE = re.compile(r"\bshall\s+be\s+(?:concurrently\s+)?enforced\s+(?:concurrently\s+)?by\s+(?:the|a|an|each|such|any|[a-z]+\s+(?:attorney|officer|board|department))\b", re.I)
B59_LEAD = re.compile(r"\b(?:shall\s+be|is|are)\s+(?:hereby\s+)?(?:authorized|empowered)(?:\s+(?:and|or)\s+(?:authorized|empowered))?\s+to\b[^:]{0,80}:\s*(?:\}\})?\s*$", re.I)
B188_LEAD = re.compile(r"\bshall\s+have\s+(?:the\s+)?(?:following\s+|general\s+)?powers?\b(?!\s+and\s+(?:dut|respons))|\b(?:the\s+following\s+powers|powers\s+shall\s+include)\b(?!\s+and\s+(?:dut|respons))|\bmay(?:\s+(?:also|further))?\s*(?:,[^:]{0,80},)?\s*(?:\w+\s+){0,2}?:?\s*(?:\}\})?\s*$", re.I)
B248_DUTY_LEAD = re.compile(r"\b(?:dut(?:y|ies)|responsibilit\w+)\b", re.I)


B86_SUBJECT = re.compile(r"\b(?:the|a|an|each|such|any|every)\s+(?:[\w'-]+\s+){0,4}?(?:" + GOV_ACTOR.pattern[3:-3] + r")(?:\s+of\s+(?:the\s+)?[\w'-]+(?:\s+[\w'-]+){0,3}?)?\s*$", re.I)
B86_NOT_SUBJECT = re.compile(r"\b(?:judgment|opinion|discretion|belief|view)\s*$", re.I)


def b86_main_modal(quote):
    """B86: the first 'will' / 'must' of the quote is the modal of a main clause whose subject is a government actor ('the board must file'), with no 'shall' or 'may' of its own."""
    q = re.sub(r"\{\{|\}\}", "", quote or "")
    if GRANT_WORD.search(B38_AS_MAY.sub(" ", q)) or re.search(r"\bshall\b", q, re.I):
        return False
    for m in B86_MODAL.finditer(q):
        seg = re.split(r"[.;:]\s", q[:m.start()])[-1]
        sg = seg.strip()[-90:]
        sm = B86_SUBJECT.search(sg)
        if not sm or B86_NOT_SUBJECT.search(sg[:sm.start()].strip()):
            continue
        before = sg[:sm.start()].strip().split()
        if before and B86_SUBORD.fullmatch(before[-1].strip(",").lower()):
            continue          # 'if the board must ...', 'that the board will ...': a subordinate clause
        return True
    return False


def kind_fixes_20261219(o, kind, quote, ctx, sp, text):
    """Dec 19 2026 kind rules, run after the older kind rules and before the cap rules. Returns the kind; sets o['kind_fix'] when it changed."""
    def fix(k, tag):
        o["kind_fix"] = tag; o["kind_adjusted"] = tag + "_kind"; bump(tag + "_kind")
        return k
    plain = re.sub(r"\{\{|\}\}", "", quote or "")
    if kind == "power":
        if APPLY_B118 and b118_moratorium(quote, sp, text):
            o["action_summary"] = (o.get("action_summary") or "").replace("Continue the authority granted by an earlier chapter", "Continue the moratorium set by an earlier chapter")
            return fix("duty", "b118")
        if APPLY_B103 and ctx and B103_MARK.search(ctx) and re.search(r"\b(?:shall|must)\b", plain, re.I):
            return fix("duty", "b103")
        if APPLY_B252 and B252_RE.search(plain) and not GRANT_WORD.search(strip_relative_may(B38_AS_MAY.sub(" ", plain))):
            return fix("duty", "b252")
        if APPLY_B86 and b86_main_modal(quote):
            return fix("duty", "b86")
        if APPLY_B38 and B38_AS_MAY.search(plain):
            rest = RELATIVE.sub(" ", B38_AS_MAY.sub(" ", plain))
            if not GRANT_WORD.search(rest) and MANDATORY.search(rest) and not AUTH_DIRECTED.search(plain):
                return fix("duty", "b38")
    elif kind == "duty" and (APPLY_B59 or APPLY_B188) and sp and (o.get("kind_list_item") or o.get("lead_in")) and not CAP_RE.search(quote) and not AUTH_DIRECTED.search(plain):
        lead = re.sub(r"\{\{|\}\}", "", o.get("lead_in") or list_item_lead(sp, text) or "")
        tail = re.sub(r"\s+", " ", lead).strip()[-300:]
        own = RELATIVE.sub(" ", plain)
        if tail and not AUTH_DIRECTED.search(tail) and not MANDATORY.search(own) and not B58_OWN_SHALL.search(plain):
            if APPLY_B59 and B59_LEAD.search(tail):
                return fix("power", "b59")
            if APPLY_B188 and B188_LEAD.search(tail) and not lead_in_makes_duty_strict(tail):
                return fix("power", "b188")
    return kind


def lead_in_makes_duty_strict(tail):
    """B188: a power lead that still holds a bare mandatory modal outside the power phrase ('shall ... and may:') is not a clean power lead."""
    t = B188_LEAD.sub(" ", tail)
    return bool(MANDATORY.search(t)) and not B111_POWERS_LEAD.search(tail)


APPLY_B135 = False  # OFF Dec 18 2026, judge 2/3: a statement applying each time an entity acts is as-needed;         # Dec 20 2026 (B135): a one-time setup duty (establish, create, develop, adopt, promulgate, prepare a plan) with deadline none and no trigger keeps on_effective_date
APPLY_B238 = False  # OFF Dec 18 2026, judge 2/4: deadline cleared but recurrence left one-time;         # Dec 20 2026 (B238, keeper for B84/B148/B201/B213): a duty that arises only after an opt-in or precondition has deadline none
APPLY_B48 = True          # Dec 20 2026 (B48): an appointment to a newly created seat with deadline none keeps on_effective_date
APPLY_B122 = True         # Dec 20 2026 (B122): an offset deadline with a null date gets it computed from the section's effective date
APPLY_B67 = True          # Dec 20 2026 (B67): a fixed_date with a null date takes the date from deadline_text when it parses after signing
APPLY_B61 = True          # Dec 20 2026 (B61): 'on or before July first in the calendar year following the effective date' is a fixed date in the next calendar year
APPLY_B125 = False  # OFF Dec 18 2026, judge 0/1: placement and maintenance is continuing, never on_effective_date;         # Dec 20 2026 (B125): signage installation and maintenance is ongoing
APPLY_B182 = True         # Dec 20 2026 (B182): per-violation enforcement is ongoing

B135_VERB = re.compile(r"\b(?:shall|must|is\s+directed\s+to|is\s+hereby\s+directed\s+to)\s+(?:(?:\w+ly|also|thereafter)\s+)?(?:establish|create|develop|adopt|promulgate|prepare|institute|set\s+up|designate|implement)\b", re.I)
B135_ONGOING = re.compile(r"\b(?:maintain|administer|enforce|monitor|continu\w+|annual\w*|each\s+year|every\s+year|from\s+time\s+to\s+time|review|update|provide\s+and\s+maintain|operate|oversee)\b", re.I)
B238_OPT_IN = re.compile(
    r"\b(?:if|where|in\s+the\s+event\s+that|provided\s+that|once)\s+(?:a|an|any|the|such|each)\s+(?:[\w-]+\s+){0,4}?(?:elects?|opts?|chooses?|decides?|adopts?|enacts?|approves?|authorizes?)\b"
    r"|\bupon\s+(?:the\s+)?adoption\s+of\s+(?:a\s+)?local\s+law\b|\bupon\s+receipt\s+of\b|\bin\s+the\s+event\s+that\b"
    r"|\bafter\s+the\s+(?:commissioner|department|board|superintendent|director|secretary|governor|comptroller|legislative\s+body|governing\s+body)\s+(?:approves?|certifies|determines?|designates?|authorizes?)\b"
    r"|\bmay\s+(?:elect|opt|choose)\s+to\b|\bany\s+(?:county|city|town|village|municipality|school\s+district)\s+(?:that|which)\s+(?:elects?|opts?|chooses?|adopts?)\b", re.I)
B48_NEW_SEAT = re.compile(r"\bnewly\s+created\b|\bnew\s+(?:seat|position|member|office|judgeship|board|commission|council)\b|\badditional\s+(?:member|seat|judge|justice|position)s?\b|\bcreated\s+by\s+this\b", re.I)
B48_VACANCY = re.compile(r"\bvacanc|\bexpir|\bsuccessor|\bunexpired\b|\bwithin\b|\bupon\b|\bafter\b|\bwhenever\b|\bpromptly\b|\bwhen\b|\bif\b", re.I)
B61_RE = re.compile(r"\b(?:on\s+or\s+before|by|no\s+later\s+than|not\s+later\s+than)\s+(?:the\s+)?(" + efd.MONTH_RE + r")\s+(" + _DL_DAY + r")\s+(?:in|of)\s+the\s+calendar\s+year\s+(?:following|after|next\s+following)\s+(?:the\s+)?(?:effective\s+date|date\s+(?:on\s+which\s+)?this\s+\w+\s+(?:shall\s+)?takes?\s+effect|year\s+in\s+which\s+(?:this\s+\w+\s+(?:shall\s+)?takes?\s+effect))", re.I)
B125_SIGN = re.compile(r"\b(?:install\w*|erect\w*|post\w*|place\w*|display\w*)\b[^.;]{0,120}\bmaint\w+|\bmaint\w+[^.;]{0,120}\b(?:install\w*|erect\w*|post\w*|display\w*)\b", re.I)
B125_WORD = re.compile(r"\bsigns?\b|\bsignage\b|\bplaques?\b|\bnotices?\b", re.I)
B182_VIOL = re.compile(r"\b(?:for\s+each|per|each|every|for\s+every)\s+(?:such\s+|separate\s+|single\s+|day\s+of\s+(?:such\s+|a\s+|the\s+)?)?violation\b|\bviolation\b[^.;]{0,60}\bfor\s+each\s+(?:day|offense|violation)\b", re.I)
B182_ENFORCE = re.compile(r"\b(?:enforc\w+|penalt\w+|fine[sd]?|impos\w+|assess\w*)\b", re.I)


def _prior_sentences(span, text, n=2):
    """The n sentences before the quote's span, braces removed, within its paragraph."""
    if not span or not text:
        return ""
    para_start = text.rfind("\n\n", 0, span[0]) + 1
    before = re.sub(r"\{\{|\}\}", "", text[max(para_start, span[0] - 700):span[0]])
    sents = [x for x in re.split(r"(?<=[.;])\s+", before) if x.strip()]
    return " ".join(sents[-n:])


def deadline_fixes_20261220(o, kind, quote, sp, text, sec_date, law, per_election, x4, unit_date=None):
    """Dec 20 2026 deadline and recurrence fixes (B238, B61, B122, B67, B135, B48, B125, B182). Each tags o['deadline_fix']. Powers never get a deadline."""
    if kind != "duty":
        if APPLY_B182 and o.get("recurrence") == "one-time" and B182_VIOL.search(quote) and B182_ENFORCE.search(quote):
            o["recurrence"] = "ongoing"; o["deadline_fix"] = "b182"; bump("b182_per_violation_ongoing")
        return
    dk, dtext = o.get("deadline_kind"), (o.get("deadline_text") or "")
    enact = law["enactment_date"]
    base = sec_date or enact
    if APPLY_B125 and o.get("recurrence") == "one-time" and B125_SIGN.search(quote) and B125_WORD.search(quote) and not CAP_RE.search(quote):
        o["recurrence"] = "ongoing"; o["deadline_fix"] = "b125"; bump("b125_signage_ongoing")
    if APPLY_B182 and o.get("recurrence") == "one-time" and B182_VIOL.search(quote) and B182_ENFORCE.search(quote):
        o["recurrence"] = "ongoing"; o["deadline_fix"] = "b182"; bump("b182_per_violation_ongoing")
    ctx = quote + " " + _prior_sentences(sp, text)
    if APPLY_B238 and dk == "on_effective_date" and not per_election and B238_OPT_IN.search(ctx):
        o["deadline_kind"], o["deadline_date"] = "none", None; o["deadline_fix"] = "b238"; bump("b238_opt_in_or_precondition_none")
        return
    if APPLY_B61 and dk in (None, "none", "on_effective_date", "days_after_effective", "days_after_enactment", "fixed_date") and base:
        m = B61_RE.search(re.sub(r"\s+", " ", dtext + " " + quote))
        if m:
            try:
                o["deadline_date"] = date(int(base[:4]) + 1, efd.MONTHS[m.group(1).lower()], _dl_day(m.group(2))).isoformat()
                o["deadline_kind"] = "fixed_date"; o["deadline_fix"] = "b61"; bump("b61_next_calendar_year_date")
                return
            except (TypeError, ValueError, KeyError):
                pass
    if APPLY_B122 and dk in ("days_after_effective", "days_after_enactment") and not o.get("deadline_date") and dtext:
        pd_ = period_deadline(dtext, unit_date or sec_date, enact)
        if pd_ and pd_[1] == dk:
            o["deadline_date"] = pd_[0]; o["deadline_fix"] = "b122"; bump("b122_offset_date_computed")
            return
    if APPLY_B67 and dk == "fixed_date" and not o.get("deadline_date") and dtext:
        dd = dated_deadline(dtext, base) or aj3_day_of_month(dtext, enact)
        if dd and dd[0] >= enact and not B205_START.match(dtext) and not DL_CUTOFF.search(dtext):
            o["deadline_date"] = dd[0]; o["deadline_fix"] = "b67"; bump("b67_fixed_date_from_text")
            return
    if o.get("deadline_kind") in (None, "none") and not o.get("deadline_date") and not per_election and not x4 and o.get("recurrence") == "one-time":
        if (APPLY_B135 and B135_VERB.search(quote) and not B135_ONGOING.search(quote) and not TRIGGER.search(quote) and not EVENT_TIED.search(quote)
                and not B16_EXTRA_TRIGGER.search(quote) and not CAP_RE.search(quote) and not PROHIBITION.search(quote) and not B238_OPT_IN.search(ctx)
                and not af1_condition_context(quote, text) and (not dtext or B205_START.match(dtext) or AJ3_START.match(dtext)) and not DL_PERIOD.search(dtext)):
            o["deadline_kind"] = "on_effective_date"; o["deadline_fix"] = "b135"; bump("b135_setup_on_effective_date")
            return
        if (APPLY_B48 and APPOINT_QUOTE.search(quote) and B48_NEW_SEAT.search(ctx) and not B48_VACANCY.search(quote) and not TRIGGER.search(quote)
                and not CAP_RE.search(quote) and not dtext):
            o["deadline_kind"] = "on_effective_date"; o["deadline_fix"] = "b48"; bump("b48_new_seat_on_effective_date")


APPLY_NAME_MERGE = True
MERGE_TABLE = {}


CITY_CODE = re.compile(r"(?i)\b(?:administrative code|(?:new york city|nyc) (?:administrative code|charter))\b")
OTHER_PLACE_CODE = re.compile(r"(?i)\b(?:county|yonkers|buffalo|rochester|syracuse|albany)\b")          # Nassau and Westchester have administrative codes too
OTHER_CITY_COUNCIL = re.compile(r"^(?:City|Common) Council of the City of (?!New York\b)(.+)$")


def city_code_holder(o, table):
    """Dec 30 2026: a law that amends New York City's own Administrative Code or Charter means the City's bodies. "The department" of title 19 was
    stored as the State transportation department (15 records), the Charter's "agencies" as State agencies (5), and councils of other cities as City bodies."""
    m = OTHER_CITY_COUNCIL.match(o.get("agency") or "")
    if m:
        agency_resolve_nys._set_group(o, "Cities", "local", "local government group", "City of " + m.group(1), "other_city_council")
        return True
    raw = o.get("actor_raw") or ""
    if not CITY_CODE.search(o.get("citation") or "") or OTHER_PLACE_CODE.search(o.get("citation") or "") or re.search(r"(?i)\bstate\b", raw):
        return False
    if re.search(r"(?i)\bcity sheriff\b", raw):
        to = table.get("Office of the City Sheriff of New York City")
    elif o.get("agency") == "NYSDOT":
        to = {"agency": "DOT", "agency_full": "New York City Department of Transportation", "agency_matched": True, "agency_group": None, "jurisdiction": "nyc", "agency_org_type": "Mayoral Agency"}
    elif o.get("agency") == "State agencies" and re.fullmatch(r"(?i)(?:the |any |each |every |all )?agenc(?:y|ies)", raw.strip()):
        to = {"agency": "New York City", "agency_full": "New York City", "agency_matched": True, "agency_group": "New York City", "jurisdiction": "nyc", "agency_org_type": "local government group"}
    else:
        return False
    if to and any(o.get(k) != v for k, v in to.items()):
        o.update(to)
        return True
    return False


def merged_name(o):
    """The body name a record will carry once merge_agency_names has run: a correction made from the stored record names that one (2017-S7329, Dec 30 2026)."""
    t = MERGE_TABLE.setdefault("merge", None) or MERGE_TABLE.update(merge=json.load(open(DATA / "agency_name_merge.json"))["merge"]) or MERGE_TABLE["merge"]
    to = t.get("%s|%s" % (o.get("agency"), o.get("jurisdiction"))) or t.get(o.get("agency"))
    return to["agency"] if to else o.get("agency")


def merged_unit(o, table=None):
    """The unit name a record will carry once merge_agency_names has run (night 20261231: a re-ask wrote "State Fire Administrator" where 31 records say Office of Fire Prevention and Control)."""
    if table is None:
        table = MERGE_TABLE.get("units")
        if table is None:
            table = MERGE_TABLE["units"] = json.load(open(DATA / "agency_name_merge.json")).get("units", {})
    return table.get(merged_name(o), {}).get(o.get("agency_unit"), o.get("agency_unit"))


STATE_FIRE_OFFICE = re.compile(r"^(?:the |each |a )?(?:(?:new york )?state )?(?:office of fire prevention and control|fire administrator|regional fire administrator)$", re.I)
OFPC = "Office of Fire Prevention and Control"


def state_fire_office(o):
    """Night 20270101: the State fire administrator heads the Office of Fire Prevention and Control, part of the homeland security division since 2010 (chapter 56, Part B).
    One body stood under three names (31 records as an agency of its own, 9 as Unspecified, 7 under the division with no unit), and a re-ask moved records between them."""
    ag, yr = o.get("agency"), str(o.get("enactment_date") or o.get("chapter_year") or "")[:4]
    raw = bool(STATE_FIRE_OFFICE.match(re.sub(r"\s+", " ", o.get("actor_raw") or "").strip(" .,;:")))
    if not yr.isdigit() or int(yr) < 2010 or not (ag == OFPC or raw and ag in (None, "Unspecified", "DOS", "DHSES")) or "DHSES" not in BY_CANON:
        return False
    unit = o.get("agency_unit") or OFPC
    if (ag, o.get("agency_unit")) == ("DHSES", unit):
        return False
    a = BY_CANON["DHSES"]
    o.update(agency="DHSES", agency_full=a.get("full_name"), agency_matched=True, agency_group=None, jurisdiction="state", agency_org_type=a.get("org_type"), agency_unit=unit, agency_source="ofpc_to_dhses_20270101")
    o.pop("actor_unresolved", None)
    return True


def merge_agency_names(*lists, table=None):
    """Dec 25 2026: one body, one name. 31 spellings ("State Legislature" and "Legislature", a State-tagged "Department of Buildings" that is the City's)
    split bodies in the agency filter; data/agency_name_merge.json maps each to the stored name of the same body."""
    if not APPLY_NAME_MERGE:
        return 0
    f, n = DATA / "agency_name_merge.json", 0
    table = table if table is not None else json.loads(f.read_text())["merge"] if f.exists() else {}
    for lst in lists:
        for o in lst:
            to = table.get("%s|%s" % (o.get("agency"), o.get("jurisdiction"))) or table.get(o.get("agency"))
            if to and any(o.get(k) != v for k, v in to.items()):
                o.update(to); n += 1
            n += city_code_holder(o, table)
            n += state_fire_office(o)
            if o.get("agency_unit") and merged_unit(o) != o["agency_unit"]:
                o["agency_unit"] = merged_unit(o); n += 1
    STATS["agency_names_merged"] = STATS.get("agency_names_merged", 0) + n
    return n


def build_records(laws):
    by_key = {l["key"]: l for l in laws}
    STATS.clear()
    DROPPED.clear()
    DROPPED_OBJS.clear(); DROPPED_ALL.clear()
    SUNSET_UNNAMED.clear()
    duties, powers, excluded = [], [], 0
    for f in sorted(EXTRACTED.glob("*.json")):
        res = json.loads(f.read_text())
        law = by_key.get(res["matter_id"])
        if not law:
            continue
        text = (TEXT_MARKED / (law["key"] + ".txt")).read_text()
        eff = EFFECTIVE[law["key"]]
        label_only = label_only_braces(text)
        sx = [e for e in eff.get("section_dates") or [] if e.get("rule") == "section_expiry"]
        if sx and not eff.get("expires_date"):      # M21: a section-scoped sunset covers the law when every record sits in the expiring section(s)
            secs = {act_section_of(o.get("quote") or "", text) for o in res["obligations"]}
            exp_secs = set().union(*[_section_set(e["applies_to"]) for e in sx])
            if secs and None not in secs and secs <= exp_secs and len(sx) == 1:
                eff["expires_date"] = sx[0]["expires_date"]; bump("m21_expiry_from_records")
        law_d, law_p = [], []
        for _c in b63c_split(res, law["key"]):
            bump("b63c_joint_actor_split")
        for _o in res["obligations"]:
            if b110_recommender_actor(_o, text):
                bump("b110_recommender_actor")
            if b159_official_actor(_o, text):
                bump("b159_official_actor")
        B163_CTX["quotes"] = [x.get("quote") or "" for x in res["obligations"]]          # B163 v2: the law's stored quotes
        for o in res["obligations"]:
            o["deadline_date"] = eo.sanitize_deadline(o.get("deadline_date"), law["enactment_date"])
            if APPLY_B209 and o.get("deadline_kind") == "fixed_date" and re.match(r"(?i)\s*(?:on\s+or\s+)?after\b", o.get("deadline_text") or ""):
                o["deadline_kind"], o["deadline_date"] = "none", None; bump("b209_on_or_after_start")   # B209 (Dec 8 2026): 'on or after <date>' is a start, not a deadline (criterion 5)
            if APPLY_B205 and o.get("deadline_kind") == "fixed_date" and not o["deadline_date"] and o.get("deadline_text"):
                _dd = dated_deadline(o["deadline_text"], law["enactment_date"])      # B205 (Dec 7 2026): 'by April 15, 2011' was kept as fixed_date with no date
                if _dd and _dd[0] >= law["enactment_date"]:
                    o["deadline_date"] = _dd[0]; bump("b205_fixed_date_filled")
                elif APPLY_B205R and _dd and _dd[0] < law["enactment_date"] and B205_CYCLE.search(o["deadline_text"]):
                    _y = 2 if re.search(r"(?i)biennial", o["deadline_text"]) else 1
                    _nx = date.fromisoformat(_dd[0])
                    while _nx.isoformat() < law["enactment_date"]:
                        _nx = _nx.replace(year=_nx.year + _y)
                    o["deadline_date"] = _nx.isoformat(); bump("b205_next_cycle")        # a recurring deadline whose first date passed: the next cycle is the deadline (2019-A7564)
                elif APPLY_B205R and ((_dd and _dd[0] < law["enactment_date"]) or B205_START.match(o["deadline_text"])):
                    o["deadline_kind"] = "none"; bump("b205_not_a_deadline")        # Tal ruling Dec 17 2026 (B205): a one-time date before signing or a start date is not a deadline
            cal = calendar_deadline(o, [res.get("effective_date"), eff.get("effective_date"), law["enactment_date"]])
            if cal:
                o["deadline_date"] = cal; bump("m7_calendar_month_deadline")
            if "{{" in (o.get("quote") or "") or re.search(r"\[[a-z]", o.get("quote") or ""):
                cleaned, has_deleted = eo.clean_stored_quote(o.get("quote"), text)
                o["quote"] = cleaned
                if has_deleted:
                    o["quote_has_deleted_text"] = True
            o["matter_id"] = law["key"]
            if eo.fix_actor(o, LOOKUP, BY_CANON, stage="private") == "private":
                excluded += 1
                drop(o, "excluded_private", "the actor is a private party, not a government actor")      # R3: no silent loss
                continue
            if own_act_clause_quote(o.get("quote"), text, eff.get("raw_clause"), law.get("act_clause")):      # L2, narrowed by R1
                drop(o, "act_clause", "the quote is the act's effective-date or sunset clause, computed separately")
                continue
            if APPLY_Q5 and is_act_clause_quote(o.get("quote"), law.get("act_clause")) and N2_ACT_PROVISO.match(" ".join(re.findall(r"[a-z0-9,]+", (o.get("quote") or "").lower()))):          # only the proviso form N2 used to drop; braced sunset records stay
                sp5 = locate_span(o.get("quote") or "", text)
                if sp5 and in_amended_act_clause(sp5, text):
                    drop(o, "amended_act_clause", "the quote sits in an earlier chapter's act clause this law amends; the sunset-extension record carries the new date")
                    continue
            kind = eo._kind(o)
            if kind == "neither" and o.get("kind_model") == "neither" and COST_DUTY.search(o.get("quote") or ""):      # L3
                kind = "duty"; o["kind_adjusted"] = "cost_duty"; bump("l3_cost_duty")
            if APPLY_B73 and kind == "neither" and not o.get("provision_kind") and o.get("kind_model") in ("duty", "power"):
                kind = o["kind_model"]; o["kind_adjusted"] = "b73_model_kind_no_provision_kind"; bump("b73_model_kind")          # B73 (Nov 19 2026, judge 27/30): the model said duty or power but gave no provision kind
            if kind == "neither":
                excluded += 1
                if OPERATION_OF_LAW.search(o.get("quote") or ""):          # B16: a transfer by operation of law, whatever the model said
                    bump("b16_operation_of_law")
                    drop(o, "operation_of_law", "a transfer of records, property and rights by operation of law (shall vest in / be transferred to and vested in): binds no actor")
                    continue
                drop(o, "excluded_missing_provision_kind" if not o.get("provision_kind") else "excluded_neither",
                     "the model gave no provision kind" if not o.get("provision_kind") else "the model and the quote rule both say neither a duty nor a power")      # R3
                continue
            if kind == "power" and o.get("kind_model") == "duty" and WILL_DUTY.search(o.get("quote") or "") and not GRANT_WORD.search(o.get("quote") or ""):
                kind = "duty"; o["kind_adjusted"] = "will_duty"; bump("m11_will_duty")        # M11: the quote has no 'shall', so the quote rule said power
            if APPLY_B152 and kind == "power" and B152_APPOINTMENTS.search(o.get("quote") or ""):
                kind = "duty"; o["kind_adjusted"] = "b152_appointments_duty"; bump("b152_appointments_duty")
            o["actor_resolved_model"] = res.get("actor_model", {}).get(o["obligation_id"])
            o["matter_id"] = law["key"]
            fix_parenthetical_actor(o) and bump("f3_parenthetical_actor")
            attach_jurisdiction(o)
            fix_local_board_of_elections(o) and bump("f2_local_board_of_elections")
            # 5. DTF only when the quote or actor names the State; a locality's tax office is the locality. A local act naming
            #    several localities resolves to the locality the sentence names, else to the group of the localities.
            if (o.get("agency") == "DTF" and not STATE_MARK.search((o.get("quote") or "") + " " + (o.get("actor_raw") or ""))
                    and not (STATE_GENERIC_ACTOR.match(re.sub(r"\s+", " ", (o.get("actor_raw") or "").strip())) and STATE_MARK.search(o.get("actor_resolved_model") or ""))):     # M2: 'the commissioner' the model resolved to the State DTF stays State
                ll = named_locality(o.get("quote") or "", o.get("action_summary") or "") or law_locality(text, law["title"])
                units = None
                if not ll:
                    units = law_localities(text, law["title"])
                    if len(units) > 1:
                        groups = {u[0] for u in units}
                        grp = groups.pop() if len(groups) == 1 else "Municipalities (all)"
                        ll = (grp, "; ".join(sorted(u[1] for u in units)))
                        bump("dtf_to_locality_group")
                if ll:
                    o.update(agency=ll[0], agency_full=ll[0], agency_matched=True, jurisdiction="local", agency_org_type="local government group", agency_group=ll[0], agency_unit=ll[1])
                    bump("dtf_to_locality")
                else:                                   # never DTF without State wording
                    o.update(agency="Unspecified", agency_full="Unspecified", agency_matched=False, jurisdiction=None, agency_org_type=None, agency_group=None, agency_unit=None, actor_unresolved=True)
                    bump("dtf_to_unspecified")
            run_agency_fixes(o, text, law)
            quote = o.get("quote") or ""
            w2 = w2_extension_holder(o, text, law)
            if w2 == "unnamed" and APPLY_B43:          # B43: keep the model's record, agency Unspecified, flagged
                o.update(agency="Unspecified", agency_full="Unspecified", agency_matched=False, actor_raw=HOLDER_UNNAMED_ACTOR, actor_unresolved=False,
                         holder_unnamed=True, holder_note=HOLDER_UNNAMED_NOTE)
                bump("b43_w2_kept_holder_unnamed")
                w2 = None
            if w2 == "unnamed":
                SUNSET_UNNAMED.setdefault(law["key"], {"sentence": quote, "title": law.get("title") or ""})
                drop(o, "extension_holder_unnamed", "an expiry sentence whose subject is the provisions that expire and whose act title names no single holder; routed to the sunset_extension_unnamed_holder re-ask")
                continue
            if w2 == "moved":
                bump("w2_holder_from_title")
            g = gate_record(o, text, "{{" in text)
            if g:
                drop(o, g[0], g[1])
                continue
            reresolve_after_rescue(o, text, law)          # O4
            _b166 = b166_college(o)
            if _b166:
                o["agency"] = o["agency_full"] = _b166; o["agency_fix"] = "b166"; bump("b166_college_not_dam")
            if aj2_passive(o):          # AJ2
                nb = aj2_named_body(o, text)
                if nb:
                    o.update(agency=nb[0], agency_full=nb[1], agency_matched=True); o["aj2_agency_from_sentence"] = True; bump("aj2_agency_from_sentence")
                else:
                    o["matter_id"] = law["key"]
                    drop(o, "no_actor", "the agency is only the passive subject phrase ('%s') and the sentence names no government body" % (o.get("actor_raw") or ""))
                    continue
            o["extends_existing"] = bool(res.get("extends_model", {}).get(o["obligation_id"])) or extends_by_text(quote, text)
            if not o["extends_existing"] and relocated(quote, text):          # D4
                o["extends_existing"] = True; bump("d4_relocated")
            sp0 = locate_span(quote, text)
            if o["extends_existing"] and sp0 and wholly_new(sp0, text):     # an extension has existing text around the new matter
                o["extends_existing"] = False; bump("extends_cleared_wholly_new")
            if not o["extends_existing"] and proviso_widens_existing(quote, text):          # F4: after the wholly_new clear
                o["extends_existing"] = True; bump("f4_proviso_extends")
            if o.get("lead_in_existing"):
                o["extends_existing"] = True; bump("extends_lead_in_existing")
            if APPLY_M18 and not o["extends_existing"] and label_only:          # M18: new matter is only labels and numbers, the law restructures existing text
                o["extends_existing"] = True; bump("m18_label_only_braces_extends")
            if not o["extends_existing"] and (PLACE_EXCEPTION.search(quote) or (sp0 and PLACE_EXCEPTION.search(re.sub(r"\{\{|\}\}", "", context_sentence(sp0, text)[0])))):          # M3: a 200-foot-rule place exception widens an existing authority
                o["extends_existing"] = True; bump("m3_place_exception_extends")
            if APPLY_B167 and o["extends_existing"] and b167_definition_only(quote, text):          # B167
                o["extends_existing"] = False; bump("b167_definition_xref_not_extension")
            if APPLY_B162:
                b162 = b162_adjust(quote, text, o["extends_existing"])
                if b162 is not None and b162 != o["extends_existing"]:
                    o["extends_existing"] = b162; bump("b162_list_extends")
            if APPLY_B162V2:
                b162v = b162v2_adjust(quote, text, o["extends_existing"])
                if b162v is not None and b162v != o["extends_existing"]:
                    o["extends_existing"] = b162v; bump("b162v2_list_extends")
            if APPLY_X5 and not o.get("kind_from_lead_in") and INFINITIVE_ITEM.match(quote) and sp0:
                ld5 = x5_infinitive_lead(sp0, text)          # X5 (Nov 3 2026): an infinitive item whose quote holds a 'may' skips the lead-in branch above and was kept a power
                if ld5 and infinitive_lead_kind(ld5) == "duty" and MANDATORY_LEAD_X5.search(re.sub(r"\{\{|\}\}", "", ld5)):
                    o["kind_from_lead_in"] = "duty"; o["x5_lead"] = True; o["lead_in"] = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", ld5)).strip()[:400]; bump("x5_infinitive_item_mandatory_lead")
            if APPLY_F2 and o.get("kind_from_lead_in") == "duty" and item_own_may(quote):
                o["kind_from_lead_in"] = "power"; bump("f2_item_own_may_stays_power")          # F2: '3. may waive ...' under a 'shall have the following powers and duties' lead is a power
            if o.get("kind_from_lead_in"):
                kind = o["kind_from_lead_in"]
                if (APPLY_B248 and kind == "duty" and o.get("rescued_imperative_item") and o.get("kind_model") == "power" and not o.get("x5_lead")
                        and not MANDATORY.search(quote) and not MANDATORY.search(o.get("lead_in") or "") and not B248_DUTY_LEAD.search(o.get("lead_in") or "")):
                    kind = "power"; o["kind_fix"] = "b248"; bump("b248_model_power_kept")          # B248: the model said power, the item has no mandatory word and its lead is not mandatory
            if (APPLY_POWER_LEAD and kind == "duty" and o.get("kind_from_lead_in") == "duty" and o.get("kind_model") == "power" and power_lead(o.get("lead_in"))):
                kind = "power"; o["kind_adjusted"] = "power_lead"; bump("power_lead_item")
            if (kind == "duty" and o.get("kind_model") == "power" and o.get("kind_list_item") and not o.get("kind_from_lead_in")
                    and not MANDATORY.search(quote) and not DEBT_WORDS.search(quote)):
                kind = "power"; o["kind_adjusted"] = "model_power_kept"; bump("list_item_keeps_model_power")     # no mandatory verb aimed at the actor
            if (kind == "power" and o.get("kind_list_item") and not o.get("kind_from_lead_in") and not GRANT_WORD.search(strip_relative_may(quote))
                    and not CAP_RE.search(quote)):          # R6a: an item under a 'shall' lead-in with no 'may' of its own is a duty
                spa = locate_span(quote, text)
                lead = list_item_lead(spa, text) if spa else None
                uncapped = bool(lead) and o.get("kind_model") == "duty" and lead_in_makes_duty(lead)          # S3: the model said duty too, no cap
                if uncapped:
                    bump("s3_shall_lead_in_duty_model_duty")
                rel_only = bool(lead) and bool(GRANT_WORD.search(quote)) and lead_in_makes_duty(lead)          # B18 (Oct 30 2026): the only 'may' sits in a relative clause, so it is not the item's own modal; no cap
                if rel_only and not uncapped:
                    uncapped = True; bump("b18_relative_may_list_item_duty")
                if lead and lead_in_makes_duty(lead) and (uncapped or r6_ok("a_shall_lead_in_duty", o)):
                    kind = "duty"; o["kind_adjusted"] = "shall_lead_in_duty"; o["lead_in"] = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", lead)).strip()[:400]
            if kind == "duty" and ag11_power(quote, text):          # AG11
                kind = "power"; o["kind_adjusted"] = "jurisdiction_power"; bump("ag11_jurisdiction_power")
            if kind == "duty" and VESTED_POWER.search(quote) and not re.search(r"\bshall\s+(?!" + AG11_VERB + r")\w+", quote, re.I):          # T5
                kind = "power"; o["kind_adjusted"] = "vested_power"; bump("t5_vested_power")
            # 3. a grant with no mandatory verb is a power
            sp = locate_span(quote, text)
            ctx = context_sentence(sp, text)[0] if sp else ""
            if ctx and kind == "duty" and o.get("kind_list_item") and not o.get("kind_from_lead_in") and sp and (lambda ld: bool(ld) and lead_in_makes_duty(ld))(list_item_lead(sp, text)):          # B18 (Oct 30 2026): a 'may' inside a relative clause of the item's sentence ('in such a manner that the watchers may see') is not the item's own modal
                ctx2 = REL_MAY_WIDE.sub(" ", ctx)
                if ctx2 != ctx and grant_only(RELATIVE.sub(" ", ctx)) and not grant_only(RELATIVE.sub(" ", ctx2)):
                    bump("b18_relative_may_list_item_duty")
                ctx = ctx2
            if kind == "duty" and (grant_only(quote) or (ctx and grant_only(RELATIVE.sub(" ", ctx)))) and not CAP_RE.search(quote) and not o.get("x5_lead") and not (sp and ac1_shall_before_quote(sp, text, quote)) and not ae4_subordinate_only(o, quote, ctx):
                kind = "power"; o["kind_adjusted"] = "grant_only"; bump("grant_only_to_power")
            elif kind == "duty" and (APPLY_B25 or APPLY_B38) and not CAP_RE.search(quote) and not o.get("x5_lead"):
                _gt = grant_flip_tag(quote, ctx)
                if _gt:
                    o["kind_fix"] = _gt; bump(_gt + "_grant_kept_duty")
            if kind == "duty" and not o.get("x5_lead") and ae1_authority_power(quote):
                kind = "power"; o["kind_adjusted"] = "authority_grant"; bump("ae1_authority_power")
            if APPLY_AC3 and kind == "duty" and o.get("kind_list_item") and sp and not MANDATORY.search(quote) and not o.get("kind_from_lead_in") and lead_modal_kind(sp, text) == "power":
                kind = "power"; o["kind_adjusted"] = "permissive_lead"; bump("ac3_permissive_lead_power")
            if APPLY_M35 and kind == "power" and (o.get("kind_model") == "duty" or o.get("kind_adjusted") == "model_power_kept" or o.get("kind_list_item")) and AUTH_DIRECTED.search(quote):          # M35: the rules above must not override the model's duty
                kind = "duty"; o["kind_adjusted"] = "authorized_and_directed"; bump("m35_authorized_and_directed_duty")
            if APPLY_KIND_20261219:
                kind = kind_fixes_20261219(o, kind, quote, ctx, sp, text)
            # 4. D3: bond caps and issuance cutoffs are duties (a prohibition on the actor) with no deadline
            if CAP_RE.search(quote) and kind in ("duty", "power") and not (kind == "power" and o.get("kind_model") == "power" and not DEBT_WORDS.search(quote)):
                if kind != "duty":
                    o["kind_adjusted"] = "cap_cutoff"; bump("cap_to_duty")
                kind = "duty"
                if o.get("deadline_kind") != "none" or o.get("deadline_date"):
                    bump("cap_deadline_cleared")
                o["deadline_kind"], o["deadline_date"] = "none", None
                bump("cap_cutoff_records")
            if b52_cap(quote) and kind != "power":          # B52
                kind = "power"; o["kind_adjusted"] = "b52_cap_power"; bump("b52_cap_power")
            if b52_cap(quote):
                if not o["extends_existing"]:
                    bump("b52_cap_extends")
                o["extends_existing"] = True
            if APPLY_B43 and o.get("holder_unnamed") and kind != "power" and not b118_moratorium(quote, sp, text):          # B43: a sunset extension is a power by decision, after every kind rule
                kind = "power"; o["kind_adjusted"] = "b43_sunset_extension_power"; bump("b43_forced_power")
            if kind == "power":
                o["deadline_kind"], o["deadline_date"] = "none", None
            # 6. setup / triggered consistency
            per_election = False
            if (APPLY_M38 and kind == "duty" and (o.get("deadline_kind") == "on_effective_date" or (o.get("deadline_kind") == "none" and o.get("recurrence") == "one-time"))
                    and ELECTION_TRIGGER.search(quote) and not CAP_RE.search(quote)):          # a 'none' one-time duty would otherwise be stamped on the effective date by triggered_to_setup
                per_election = True
                o["deadline_kind"], o["deadline_date"] = "none", None
                o["recurrence"] = "annual" if re.search(r"\bannual\s+election\b", quote, re.I) else "as-needed"; bump("m38_per_election_triggered")
            # B16 ordering (Oct 31 2026): the specific deadline rules (M29, M37) run before the B16 default so a 'none' duty is not stamped on_effective_date first
            if kind == "duty":
                ssd = study_submission_date(o, text)
                if ssd and str(ssd[0])[:10] < str(law["enactment_date"])[:10]:
                    ssd = None; bump("m29_date_before_enactment_skipped")          # Nov 2 2026: a submission date before enactment is reprinted history (2019-S218-10)
                if ssd:
                    o["deadline_kind"], o["deadline_date"], o["deadline_text"] = "fixed_date", ssd[0], ssd[1]; bump("m29_study_submission_date")
            x4 = bool(kind == "duty" and APPLY_X4 and X4_EVENT_PERIOD.search(quote) and not CAP_RE.search(quote))
            if kind == "duty" and APPLY_X1 and o.get("recurrence") == "one-time" and o.get("deadline_kind") in (None, "none", "on_effective_date") and not CAP_RE.search(quote) and not per_election:
                nsd = next_sentence_deadline(o, text, eff.get("effective_date") if isinstance(eff, dict) else None, law["enactment_date"])
                if nsd and nsd[1] == "fixed_date" and str(nsd[0])[:10] < str(law["enactment_date"])[:10]:
                    nsd = None; bump("x1_date_before_enactment_skipped")
                if nsd:
                    o["deadline_kind"], o["deadline_date"] = nsd[1], nsd[0]
                    if nsd[2]: o["deadline_text"] = nsd[2]
                    bump("x1_next_sentence_deadline")
                    x4 = False
            if x4 and o.get("deadline_kind") in (None, "none", "on_effective_date"):
                o["deadline_kind"], o["deadline_date"] = "none", None
                if not o.get("deadline_text"):
                    o["deadline_text"] = X4_EVENT_PERIOD.search(quote).group(0).strip()
                bump("x4_event_tied_period")
            if APPLY_F3 and o.get("deadline_text") and not deadline_text_located(o["deadline_text"], text):
                o["deadline_text"] = None; bump("f3_unlocated_deadline_text_cleared")          # F3: only a phrase found in the law text
            # 1. record dates per section; on_effective_date never null when the date is known
            sec_date, sec_src = section_effective(o, text, eff)
            if sec_src != "law":
                bump("section_dates_applied")
            if (APPLY_M37 and kind == "duty" and not per_election and o.get("deadline_kind") in (None, "none") and not o.get("deadline_date")
                    and (o.get("deadline_text") or DL_START.search(quote)) and not CAP_RE.search(quote) and not COST_BEARING.search(quote)):
                dd = dated_deadline(o.get("deadline_text") or quote, sec_date or law["enactment_date"])
                if dd and not o.get("deadline_text") and dd[1] != "start":      # a stated date in the quote alone is only taken for a dated start
                    dd = None
                if dd and dd[0] >= law["enactment_date"]:
                    o["deadline_kind"], o["deadline_date"] = "fixed_date", dd[0]; bump("m37_dated_deadline_" + dd[1])
                elif not dd and APPLY_U5 and o.get("deadline_text") and not DL_CUTOFF.search(o["deadline_text"]):
                    pd_ = period_deadline(o["deadline_text"], deadline_unit_date(o, text, eff, sec_date), law["enactment_date"])          # U5: 'within 90 days after the effective date'
                    if pd_:
                        o["deadline_kind"], o["deadline_date"] = pd_[1], pd_[0]; bump("u5_period_deadline")
            if APPLY_AJ3 and o.get("deadline_kind") == "fixed_date" and not o.get("deadline_date"):          # AJ3
                dtx = o.get("deadline_text") or ""
                dd3 = (dated_deadline(dtx, sec_date or law["enactment_date"]) or dated_deadline("by " + re.sub(r"(?i)^\W*(?:on|commencing(?:\s+on)?|starting(?:\s+on)?|beginning(?:\s+on)?|effective)\s+", "", dtx), sec_date or law["enactment_date"])) if dtx else None
                if not dd3 and dtx:
                    dd3 = aj3_day_of_month(dtx, law["enactment_date"])          # B67: 'on or before the fifteenth day of June' (annual): the next such day on or after enactment
                if dd3 and dd3[0] >= law["enactment_date"]:
                    o["deadline_date"] = dd3[0]; bump("aj3_fixed_date_filled")
                elif AJ3_DUE.search(dtx) and not AJ3_START.match(dtx):
                    bump("aj3_due_date_kept")          # B67: a stated due date stays fixed_date even when the date cannot be placed after enactment; never none
                else:
                    o["deadline_kind"] = "none"; bump("aj3_fixed_date_to_none")          # only a start or effective date
            if kind == "duty" and o.get("deadline_kind") in (None, "none", "on_effective_date") and not o.get("deadline_date") and ongoing_lead_item(o, text):
                o["deadline_kind"], o["recurrence"] = "none", "ongoing"; bump("ongoing_lead_item")
            if kind == "duty" and o.get("deadline_kind") == "on_effective_date" and TRIGGER.search(quote) and not CAP_RE.search(quote):
                o["deadline_kind"], o["deadline_date"] = "none", None; bump("setup_to_triggered")
            elif (APPLY_AF1 and kind == "duty" and o.get("deadline_kind") == "on_effective_date" and not CAP_RE.search(quote)
                  and af1_condition_context(quote, text)):          # AF1: the trigger sits in the sentence or the one before
                o["deadline_kind"], o["deadline_date"] = "none", None; bump("af1_context_trigger")
            elif (kind == "duty" and o.get("deadline_kind") in ("on_effective_date", "none") and PILOT_FOLLOW_ON.match(quote) and sp0
                  and preceding_sentence_has_period(sp0, text)):          # S6a: 'Such pilot projects shall be designed ...' follows the sentence that sets the pilot's period
                o["deadline_kind"], o["deadline_date"] = "none", None; bump("s6a_pilot_follow_on_triggered")
            elif (kind == "duty" and o.get("deadline_kind") == "on_effective_date" and EVENT_TIED.search(quote) and not CAP_RE.search(quote)
                  and r6_ok("d_event_tied", o)):          # R6d: 'at the time that the member takes the oath', 'after the completion of ...'
                o["deadline_kind"], o["deadline_date"] = "none", None
            elif (kind == "duty" and o.get("deadline_kind") == "none" and o.get("recurrence") == "one-time"
                  and not (APPLY_AF1 and af1_condition_context(quote, text))
                  and (o.get("deliverable_type") in SETUP_TYPES or o.get("deliverable_type") == "signage or installation"
                       or (o.get("deliverable_type") not in (None, "", "other") and not B16_EXTRA_TRIGGER.search(quote) and not o.get("deadline_date")))
                  and not TRIGGER.search(quote) and not EVENT_TIED.search(quote) and not CAP_RE.search(quote)
                  and not PROHIBITION.search(quote) and not x4):
                if o.get("deliverable_type") not in SETUP_TYPES and o.get("deliverable_type") != "signage or installation":
                    bump("b16_none_to_on_effective_date")
                o["deadline_kind"] = "on_effective_date"; bump("triggered_to_setup")
            if (kind == "duty" and o.get("recurrence") == "one-time" and re.search(r"installation and maintenance", quote, re.I)
                    and re.search(r"\bsign(?:s|age)?\b", quote + " " + (law.get("title") or ""), re.I)):          # T7: a sign that is installed and maintained is a standing duty
                o["recurrence"] = "ongoing"; bump("t7_signage_ongoing")
            if kind == "duty" and b249_standing(o, quote):
                o["deadline_kind"], o["deadline_date"], o["recurrence"] = "none", None, "ongoing"; o["deadline_fix"] = "b249"; bump("b249_provide_and_maintain_ongoing")
            if COST_BEARING.search(quote) and (o.get("deadline_kind") != "none" or o.get("recurrence") != "ongoing" or o.get("deadline_date")):
                o["deadline_kind"], o["deadline_date"], o["recurrence"] = "none", None, "ongoing"; bump("m17_cost_bearing_ongoing")          # M17
            if (o.get("model_unit") and not o.get("agency_unit") and o.get("jurisdiction") == "state"
                    and o.get("agency_org_type") != "local government group" and o.get("agency") not in STATE_UNIT_EXCLUDED):
                o["agency_unit"] = unit_title(o["model_unit"]); bump("m5_unit_copied")           # M5
            if (o["extends_existing"] and "{{" in text and not o.get("lead_in_existing") and not o.get("kind_from_lead_in")
                    and sp0 and not in_braces(sp0[0], sp0[1], text)):                    # M6: the quote is reprinted text next to the new matter
                rst = {}
                nq = relocate_quote(quote, text, o.get("actor_raw"), trim=True, stats=rst)
                if rst.get("before"):
                    bump("o3_relocated_over60_before")
                    if len(nq.split()) > MAX_RELOC_WORDS:
                        bump("o3_relocated_over60_after")
                if nq:
                    o["quote_original"], o["quote"], o["quote_relocated"] = quote, nq, True
                    o["quote_verified"] = bool(locate_span(nq, text))
                    bump("m6_quote_relocated")
                else:
                    bump("m6_quote_outside_unresolved")
            if (kind == "duty" and not per_election and not CAP_RE.search(quote)
                    and (o.get("deadline_kind") == "on_effective_date" or (o.get("deadline_kind") in (None, "none") and not o.get("deadline_date")))):
                yrd = year_relative_date(o.get("deadline_text") or quote, sec_date or law["enactment_date"], law["enactment_date"])          # B12
                if yrd:
                    o["deadline_kind"], o["deadline_date"] = "fixed_date", yrd; bump("b12_year_next_succeeding_date")
            unit_date = deadline_unit_date(o, text, eff, sec_date)
            if (APPLY_B246 and o.get("deadline_kind") == "days_after_effective" and o.get("deadline_date") and unit_date
                    and unit_date not in (law["enactment_date"], eff.get("effective_date")) and re.search(r"(?i)\beffective\s+date\b", o.get("deadline_text") or "")):
                _b246 = b246_rebase(o, [law["enactment_date"], eff.get("effective_date")], unit_date)
                if _b246:
                    o["deadline_date"] = _b246; bump("b246_section_based_deadline")   # B246 (Dec 16 2026): 'one year after the effective date of this subdivision' counts from the section's date (2025-A914-07)
            if b136_reprinted_this_act(o, text, str(law["enactment_date"])[:4]):
                o["deadline_kind"], o["deadline_date"] = "none", None; bump("b136_reprinted_this_act")
            deadline_fixes_20261220(o, kind, quote, sp0, text, sec_date, law, per_election, x4, unit_date)
            if kind == "duty" and o.get("deadline_kind") == "on_effective_date":
                if o.get("deadline_date") != sec_date:
                    bump("on_effective_date_filled")
                o["deadline_date"] = sec_date
            elif o.get("deadline_kind") in (None, "none") and o.get("deadline_date") and o["deadline_date"] == res.get("effective_date"):
                o["deadline_date"] = None
            if APPLY_B225 and kind == "duty" and o.get("extends_existing") and b225_sunset_only(quote or o.get("quote") or "") and not b118_moratorium(quote, sp, text):          # B118 (ruling Dec 17 2026): a moratorium extension stays a duty
                kind = "power"; o["kind_adjusted"] = "b225_sunset_extension_power"; o["deadline_kind"], o["deadline_date"] = "none", None; bump("b225_sunset_extension_power")   # Oct 19 / Nov 5 decisions: a sunset extension is a power
            if APPLY_B28 or APPLY_B35:          # B28 / B35: quote hygiene at ingest, rechecked against the law text
                _qh, _tags = quote_hygiene(o.get("quote") or "", text)
                if _tags and _qh != o.get("quote"):
                    o.setdefault("quote_original", o.get("quote")); o["quote"] = _qh; o["quote_verified"] = bool(eo.quote_present(_qh, text))
                    for _t in _tags:
                        bump(_t)
            rec = {**o, "kind": kind, "kind_rule": kind, "chapter": law["chapter_number"], "chapter_year": law["chapter_year"],
                   "session": law["session"], "print_no": law["print_no"], "law_number_display": law["law_number_display"],
                   "law_title": law["title"], "prime_sponsor": law["sponsor"], "enactment_date": law["enactment_date"],
                   "effective_date": sec_date, "effective_rule": eff["rule"] if sec_src == "law" else ("open_on_expiration_of_other_law" if sec_src == "open" else "section_" + sec_src), "law_expires_date": record_expiry(o, text, eff),
                   "openleg_url": law["openleg_url"], "extraction_model": res.get("model")}
            if res.get("reasked"):
                rec["reasked"], rec["reask_tag"] = True, res.get("reask_tag")
            (law_p if kind == "power" else law_d).append(rec)
        resolve_said_agency(law_d + law_p, text)
        if APPLY_B70:
            resolve_bare_defined_term(law_d + law_p, text)
        appointment_period(law_d + law_p, text)
        law_d = drop_prepare_duplicates(drop_conditions(dedupe_law(law_d, text)))
        law_p = drop_prepare_duplicates(drop_conditions(dedupe_law(law_p, text)))
        if APPLY_U1:
            sx_recs, sx_unnamed = sunset_extension_records(law, text, eff, law_d + law_p, res)
            if APPLY_AG9 and sx_recs:          # AG9: a holder-less extension built from a sentence that moves an EFFECTIVE date is no extension
                kept_sx = []
                for r in sx_recs:
                    if ag9_effective_date_only(r.get("quote") or ""):
                        r["matter_id"] = law["key"]
                        drop(r, "effective_date_swap", "the braced date belongs to a 'shall take effect' clause, not an expiry; the effective date is computed separately")
                    else:
                        kept_sx.append(r)
                sx_recs = kept_sx
            if APPLY_AG10 and sx_recs:          # AG10 (Nov 11 2026): U1 records skip gate_record, so the M24 rule is applied here: a sentence carrying the
                kept_sx = []                     # bill drafting commission notice is this act's own contingent clause (2009-A10213-04), never an extension
                for r in sx_recs:
                    if BDC_NOTIFY.search(r.get("quote") or ""):
                        r["matter_id"] = law["key"]
                        drop(r, "act_clause_boilerplate", "this act's own clause with the bill drafting commission notice (M24); not an extension of an earlier chapter")
                    else:
                        kept_sx.append(r)
                sx_recs = kept_sx
            if APPLY_B51 and sx_recs:          # B51: the PPU entries of Local Finance Law 11.00 are never records
                kept_sx = []
                for r in sx_recs:
                    if ppu_sunset_record(r, text):
                        r["matter_id"] = law["key"]
                        drop(r, "local_finance_useful_life", "Local Finance Law section 11.00 period of probable usefulness")
                    else:
                        kept_sx.append(r)
                sx_recs = kept_sx
            for r in sx_recs:          # B118 (ruling Dec 17 2026): an extended moratorium is a duty not to issue
                _m = b118_moratorium(r.get("quote") or "", locate_span(r.get("quote") or "", text), text)
                if _m:
                    r.update(kind="duty", kind_rule="duty", provision_kind="duty", kind_adjusted="b118_kind")
                (law_d if _m else law_p).append(r)
            apply_holder_verdicts(law, text, (law_d, law_p))
            if sx_unnamed:
                SUNSET_UNNAMED[law["key"]] = sx_unnamed
        apply_recheck_fixes(law, text, (law_d, law_p))          # Dec 21 2026: after the holder verdicts, before the agency folds
        if APPLY_B91:
            for o in law_d + law_p:
                b91_court_clerk(o) or b98_housed_body(o) or b127_county_clerk(o) or b233_county_body(o) or b144_nyc_actuary(o) or b164_nyc_schools(o) or b169_city_of_million(o) or agency_folds_20261217(o)
        if APPLY_B170:
            for o in law_d + law_p:
                b170_defined_body(o, text)
        for o in law_d + law_p:          # Dec 18 2026: B130, B147, B178, B79, B53, B78, B253, B189, B81, B211 (each behind its own APPLY_ switch)
            agency_folds_20261218(o, text)
        if APPLY_B245 and law["key"] in B245_GOLD.get("laws", {}):          # B245 (Dec 15 2026, Tal): pin audited not-real verdicts
            _items = B245_GOLD["laws"][law["key"]]["items"]
            _q = _b245_quote_only(law_d + law_p, _items)
            for lst in (law_d, law_p):
                _keep = []
                for o in lst:
                    it = _b245_best_match(o, _items, _q)
                    if (it and it.get("status") == "not_real" and not it.get("excluded") and not it.get("disputed")
                            and it.get("gold_id") not in B245_KEPT and o.get("obligation_id") not in B245_KEPT
                            and not (_b245_conflict(it, _items) and (not APPLY_N0102_6 or _n0102_conflict(it, _items)))):          # gold labels the same sentence real elsewhere: leave it for adjudication
                        drop(o, "audit_confirmed_not_real", "a blind audit judged this record not real against the law text (gold %s)" % it.get("gold_id"))
                        continue
                    _keep.append(o)
                lst[:] = _keep
        n1231_6_special_district(law_d + law_p)
        if APPLY_B236:          # B236 (Dec 14 2026): twins that a county fold made identical (2025-S8394: DPW and DOT copies of one provision)
            for lst in (law_d, law_p):
                seen_k, kept_l = {}, []
                for o in lst:
                    k = (re.sub(r"\W+", " ", (o.get("quote") or "").lower()).strip(), o.get("agency"), b236_holder(o), o.get("agency_unit"), o.get("kind_rule") or o.get("kind"), re.sub(r"\W+", " ", (o.get("citation") or "").lower()).strip())
                    if k in seen_k and not (APPLY_SECOND_ACT and all(second_act(o, x) for x in seen_k[k])):          # the citation keeps identical sentences in different Parts or sections apart (budget bills)          # Dec 15 2026: any record identical in quote, holder, unit and kind is a duplicate (criterion 9), whatever path resolved it
                        drop(o, "duplicate_after_county_fold" if o.get("agency_source") == "county_body_b233" else "duplicate_same_holder", "same provision and holder as another record of this law (criterion 9)")
                        continue
                    seen_k.setdefault(k, []).append(o); kept_l.append(o)
                lst[:] = kept_l
        for lst in (law_d, law_p):       # never merge across jurisdictions or named localities
            keep = []
            for jur in {(o.get("jurisdiction"), o.get("agency_unit")) for o in lst}:
                grp = [o for o in lst if (o.get("jurisdiction"), o.get("agency_unit")) == jur]
                for part in merge_partitions(grp, text):          # B13: only records with the same citation and section merge
                    eo.merge_split_list_duplicates(part)
                    keep += part
            lst[:] = sorted(keep, key=lambda o: o["obligation_id"])
        if APPLY_LONG_SEAM and (res.get("windows") or 1) > 1:
            for lst in (law_d, law_p):
                collapse_window_seams(lst, text, law["key"])
        post_pass_20261230(law, law_d, law_p, text)
        post_pass_20261231(law, law_d, law_p, text)
        post_pass_b261(law, law_d, law_p, text)
        post_pass_n0102(law, law_d, law_p, text)
        post_pass_x14(law_d)
        post_pass_n0103(law, law_d, law_p, text)
        post_pass_n1222(law, law_d, law_p, text)
        post_pass_n1223(law, law_d, law_p, text)
        post_pass_x17(law, law_d)
        post_pass_n1224(law, law_d, law_p, text)
        post_pass_x18_x19(law, law_d, law_p, text)
        post_pass_long1224(law_d, law_p)
        post_pass_list_lead(law_d, law_p, text)
        post_pass_n1225(law_d, law_p, text)
        post_pass_x20(law, law_d, law_p, text)
        judged_restores(law, law_d, law_p)
        settle_restores(law, law_d, law_p, text)
        amended_act_dates(law_d + law_p, text, EFFECTIVE.get(law["key"]) or {})
        post_pass_backlog1225(law, law_d, law_p)
        standing_no_deadline(law_d)
        benefit_increase_no_payer(law, law_d)
        post_pass_audit_1228(law, law_d, law_p)
        post_pass_audit_1229(law, law_d, law_p)
        post_pass_audit_1230n(law, law_d, law_p)
        post_pass_x24(law, law_d, law_p)
        post_pass_private_corporation(law, law_d, law_p)
        post_pass_x22(law, law_d, law_p)          # after judged_restores, which puts one such record back (2023-A9849-26)
        cost_and_amortize(law, law_d, law_p)
        recheck_second_pass(law, text, law_d, law_p)
        sunset_kind(law_d, law_p)
        sunset_summaries(law_d + law_p, text)
        post_pass_bl1229(law, law_d, law_p)          # Dec 29 2026: the classes the random and budget-law audits found (B299, B301, B302, B304)
        widen_quotes(law, law_d + law_p, text)
        for o in law_d + law_p:
            strip_page_header(o, text)          # after widening, so every fix still matches the first wording
        add_quote_leads(law, law_d + law_p, text)
        deadline_rules.finish(law["key"], law_d, str(law["enactment_date"])[:10], (EFFECTIVE.get(law["key"]) or {}).get("effective_date"), DEADLINES_JUDGED, bump)          # Dec 30 2026: last, on the final quote and effective date
        kept = {o["obligation_id"] for o in law_d + law_p}
        back = {o["obligation_id"]: eo.alnum(o["quote"]) for o in law_d + law_p if o.get("restored_by") == "two_blind_readers"}
        dropped_ids = {d["obligation_id"] for d in DROPPED if d.get("matter_id") == law["key"]}
        for o in res["obligations"]:       # R3 safety net: a record that left through a merge or any other path is listed, never silent
            i = o.get("obligation_id")
            if i in back and back[i] != eo.alnum(o.get("quote") or "") and not any(d.get("matter_id") == law["key"] and eo.alnum(d.get("quote") or "") == eo.alnum(o.get("quote") or "") for d in DROPPED) \
                    and not any(eo.alnum(k.get("quote") or "") == eo.alnum(o.get("quote") or "") for k in law_d + law_p):
                i = o["obligation_id"] = _free_number(law["key"], law_d + law_p)          # B287: a restored record took this one's number, so the number alone does not show it is stored
            if i not in kept and i not in dropped_ids:
                o["matter_id"] = law["key"]
                aq = eo.alnum(o.get("quote") or "")
                if aq and any(aq in eo.alnum(k.get("quote") or "") or eo.alnum(k.get("quote") or "") in aq for k in law_d + law_p):
                    drop(o, "excluded_merged_duplicate", "merged into a stored sibling record that carries the same sentence")
                else:
                    drop(o, "excluded_unrecorded", "left the stored lists through a list pass that recorded no rule")
        duties += law_d
        powers += law_p
    merge_agency_names(duties, powers)
    return duties, powers, excluded


# ── API mode (phase 3a): Message Batches or a synchronous canary, same prompt, schema and ingest as the packets ─────
MODEL = eo.DEFAULT_MODEL                 # claude-sonnet-5, the Council default
MAX_TOKENS = 18000                       # largest pilot answer 15,930 bytes (about 4,500 tokens); about 4x
API_DIR = HERE / "cache" / "api"         # packet-shaped: manifest.json + results/<key>.json, so --ingest reads it unchanged
BATCH_STATE = HERE / "batch_state.json"  # manifest of submitted chunks; each chunk has its own claude_batch state file
BATCH_MAX_REQUESTS = 2500                # chunk limits stay well under the Batches API caps (100,000 requests, 256 MB)
BATCH_MAX_BYTES = 150_000_000
PRICE = {"input": 2.0, "output": 10.0, "cache_read": 0.20, "cache_write_mult": 1.25}   # $ per MTok (Tal, Oct 7 2026)


def build_request(law, text, ttl=None, extra=None):
    """(custom_id, params): fixed instructions as the cached first block, the law text last. ttl '1h' inside batches."""
    import claude_batch
    content = claude_batch.cached_content(FIXED_PROMPT, render_variable_prompt(law, text), ttl=ttl)
    if extra:                                     # the re-ask: a short instruction after the law text
        content.append({"type": "text", "text": extra})
    params = {"model": MODEL, "max_tokens": MAX_TOKENS, "messages": [{"role": "user", "content": content}],
              "output_config": {"format": {"type": "json_schema", "schema": SCHEMA}}}
    # NYS_THINKING (Oct 7 2026): Sonnet 5 runs adaptive thinking when the param is omitted; the first canary averaged
    # 5,490 output tokens a law (3 of 20 hit the cap) against ~550 for the answer itself. "off" disables thinking,
    # "low" keeps it at low effort; "default" leaves the model's adaptive default.
    mode = os.environ.get("NYS_THINKING", "default")
    if mode == "off":
        params["thinking"] = {"type": "disabled"}
    elif mode in ("low", "medium", "high"):
        params["output_config"]["effort"] = mode
    return law["key"] + ("__reask" if extra else ""), params


def project_cost(n_laws, avg_uncached_in, avg_out, fixed_tokens, batch=True, cached=True):
    """Projected dollars for n_laws from per-law averages. fixed_tokens is the cached instruction prefix: written once, then
    read per law (or billed as plain input when cached=False). Batch pricing is half of every token."""
    pi, po, pr = PRICE["input"], PRICE["output"], PRICE["cache_read"]
    per_law_in = avg_uncached_in * pi + (fixed_tokens * pr if cached else fixed_tokens * pi)
    total = n_laws * (per_law_in + avg_out * po) + (fixed_tokens * pi * PRICE["cache_write_mult"] if cached else 0)
    total /= 1e6
    return total / 2 if batch else total


def _client():
    import anthropic
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("ANTHROPIC_API_KEY not set")
    return anthropic.Anthropic()


def _save_answer(key, msg):
    """Write one answer in the packet results format; returns True when it parsed and matches the schema."""
    (API_DIR / "results").mkdir(parents=True, exist_ok=True)
    if getattr(msg, "stop_reason", None) == "max_tokens":
        return False
    try:
        raw = json.loads(next(b.text for b in msg.content if b.type == "text"))
    except Exception:  # noqa: BLE001
        return False
    if not eo.validate_against_schema(raw, SCHEMA):
        return False
    (API_DIR / "results" / (key + ".json")).write_text(json.dumps(raw))
    return True


def write_manifest(todo):
    m = {}
    if (API_DIR / "manifest.json").exists():
        m = json.loads((API_DIR / "manifest.json").read_text())
    m.update({law["key"]: {"windows": 1} for law, _ in todo})
    (API_DIR / "manifest.json").write_text(json.dumps(m, indent=1))


def pending(todo):
    return [(l, t) for l, t in todo if not (API_DIR / "results" / (l["key"] + ".json")).exists()]


def run_canary(todo, n):
    """n real laws, synchronously (cache ttl 5 min), usage and a projected full-run cost."""
    import claude_batch
    client = _client()
    step = max(1, len(todo) // n)
    pick = todo[::step][:n]
    usage = claude_batch.Usage()
    ok = 0
    for law, text in pick:
        key, params = build_request(law, text)
        with client.messages.stream(**params) as st:
            msg = st.get_final_message()
        usage.add(msg)
        good = _save_answer(key, msg)
        ok += good
        print("  %s: %s, %d output tokens" % (key, "ok" if good else "REJECTED (%s)" % msg.stop_reason, msg.usage.output_tokens))
    write_manifest(pick)
    print(usage.line())
    c = max(usage.calls, 1)
    fixed = usage.cache_write if usage.cache_write else (usage.cache_read // max(c - 1, 1))
    avg_in = usage.input / c
    avg_out = usage.output / c
    # the full run has every law's text as uncached input; the canary's laws are a spread sample of the same population
    full = len(todo)
    print("canary: %d of %d answers valid; per law avg %.0f uncached input + %.0f output tokens; cached prefix %d tokens" % (ok, c, avg_in, avg_out, fixed))
    for label, batch, cached in (("batch + caching", True, True), ("batch, caching not honoured", True, False)):
        print("projected %d laws, %s: $%.2f" % (full, label, project_cost(full, avg_in, avg_out, fixed, batch, cached)))
    print("projected %d laws, synchronous + caching: $%.2f" % (full, project_cost(full, avg_in, avg_out, fixed, False, True)))


def chunks_of(requests):
    """Split [(id, params)] into chunks under the request and size caps."""
    out, cur, size = [], [], 0
    for cid, params in requests:
        b = len(json.dumps(params))
        if cur and (len(cur) >= BATCH_MAX_REQUESTS or size + b > BATCH_MAX_BYTES):
            out.append(cur); cur, size = [], 0
        cur.append((cid, params)); size += b
    if cur:
        out.append(cur)
    return out


def run_batches(todo, resume_only=False, max_wait_s=300 * 60, reask=None):
    """Submit every unanswered law as Message Batches (chunked), then collect. A later call resumes pending chunks."""
    import claude_batch
    client = _client()
    manifest = HERE / ("batch_state_reask.json" if reask is not None else "batch_state.json")
    prefix = "batch_state_reask_%03d.json" if reask is not None else "batch_state_%03d.json"
    state = json.loads(manifest.read_text()) if manifest.exists() else {"chunks": []}
    if not resume_only:
        in_flight = {k for c in state["chunks"] for k in c["keys"]}
        if reask is not None:
            todo_new = [(l, t) for l, t in todo if l["key"] in reask and not (API_DIR / "results" / (l["key"] + "__reask.json")).exists()
                        and (l["key"] + "__reask") not in in_flight]
            reqs = [build_request(l, t, ttl="1h", extra=reask_instruction(reask[l["key"]])) for l, t in todo_new]
        else:
            todo_new = [(l, t) for l, t in pending(todo) if l["key"] not in in_flight]
            reqs = [build_request(l, t, ttl="1h") for l, t in todo_new]
        for cs in chunks_of(reqs):
            n = len(state["chunks"]) + 1
            sp = HERE / (prefix % n)
            claude_batch.run_batch(client, cs, sp, max_wait_s=0)           # submit and return at once
            state["chunks"].append({"state": sp.name, "keys": [c for c, _ in cs]})
            manifest.write_text(json.dumps(state, indent=1))
        if reask is None:
            write_manifest(todo_new)
    usage = claude_batch.Usage()
    start = time.time()
    left_chunks = []
    for c in state["chunks"]:
        sp = HERE / c["state"]
        if not sp.exists():
            continue
        out = claude_batch.run_batch(client, [], sp, max_wait_s=max(0, max_wait_s - int(time.time() - start)))
        if out is None:
            left_chunks.append(c); continue
        bad = 0
        for key, (status, payload) in out.items():
            if status == "succeeded":
                usage.add(payload)
                if not _save_answer(key, payload):
                    bad += 1
            else:
                bad += 1
        print("chunk %s: %d results, %d unusable (they stay unanswered; run resume)" % (c["state"], len(out), bad))
        claude_batch.clear_state(sp)
    state["chunks"] = left_chunks
    if left_chunks:
        manifest.write_text(json.dumps(state, indent=1))
    else:
        manifest.unlink(missing_ok=True)
    print(usage.line())
    if reask is None:
        print("answered %d of %d laws; %d batch chunks still pending" % (len(todo) - len(pending(todo)), len(todo), len(left_chunks)))
    else:
        print("re-ask: %d laws flagged; %d batch chunks still pending" % (len(reask), len(left_chunks)))


def emit_pilot_packets(root, todo, keys, version):
    """Pilot packets (prompt v2 harness): one text file per listed law under root/{Y}/{LAW}.txt, built from the same marked text
    (cache/text_marked via load_todo) and render_variable_prompt the production packets use, with the ANSWER FORMAT footer naming the
    absolute path root/{Y}/results/{LAW}.json. Chunk lists root/chunks/NNN.lst use next_packet_batch.make_chunks (400 KB, 30 laws).
    Returns (packets written, chunk list paths, total bytes, {key: reason} for listed laws that could not be emitted)."""
    import next_packet_batch as nb
    root = Path(root).resolve()
    fixed = FIXED_PROMPT if version == 1 else build_prompt(version)[0]
    schema = SCHEMA if version == 1 else SCHEMA_V2
    have = {l["key"]: (l, t) for l, t in todo}
    skipped = {k: "no marked text, or over %d characters (deferred long)" % MAX_CHARS for k in keys if k not in have}
    files = []
    for y in sorted({k.split("-")[0] for k in keys if k in have}):
        d = root / y
        (d / "results").mkdir(parents=True, exist_ok=True)
        sub = [have[k] for k in sorted(keys) if k in have and k.split("-")[0] == y]
        emit_absolute_packets(d, sub, fixed_prompt=fixed, render=render_variable_prompt, schema=schema)
        files += sorted(d.glob("*.txt"))
    chunks = nb.make_chunks(files, len(files) or 1, 400_000, 30)
    lists = nb.write_lists(chunks, root / "chunks") if chunks else []
    return len(files), lists, sum(f.stat().st_size for f in files), skipped


# ── Dec 30 2026 fixes: B176, B23, B60, B90, B107, B97, B254, B109, B141, B223 (one switch each; skipped with a reason: B20, B74) ─────────────
APPLY_B176 = False  # OFF, unfinished Dec 30 2026: no change in the real ingest (0 records restored). Was:       # B176 (Nov 24 ruling): the records of one appointment sentence that name different appointers stay one per appointer
APPLY_B23 = False         # OFF Dec 30 2026: its swap dropped 1 gold-real record (2009-S4096-03); B23: when two records share a provision, the longer quote wins over the one with a stated deadline; the deadline moves over
APPLY_B60 = True          # B60: the reprint drop checks every occurrence of the sentence; braced at another occurrence = new matter
APPLY_B90 = False  # OFF, unfinished Dec 30 2026: no change in the real ingest (0 records dropped); was B90: a sentence whose only braced matter is 'or successor agency' is reprinted
APPLY_B107 = False  # OFF, unfinished Dec 30 2026: 49 records moved; 2 correct gold items move off gold (2009-S4601-06, 2011-S6899-01). Was:       # B107 (Nov 12 ruling): a raised bond cap is a power with extends_existing true
APPLY_B97 = False  # OFF Dec 18 2026, judge 3/5: officer discretion and a private program's ban read as the holder's duty;          # B97: 'X may not' (a prohibition on a government actor) is a duty; 'shall not prohibit X from' is a permission (power)
APPLY_B254 = False  # OFF, unfinished Dec 30 2026: 7 records moved; 1 correct gold item moves off gold (2025-A6918-34). Was:       # B254 (Nov 24 ruling, Dec 1 ruling 8): 'appointed/designated by <actor>' in a shall sentence is that actor's duty
APPLY_B109 = True         # B109: 'no less than three times each year' is 'three times a year', not annual
APPLY_B141 = False        # OFF Dec 30 2026: 40 drops lost 4 gold-real items (2009-A7332-12, 2011-S6732-65, 2013-A4327-02, 2023-S6410-02); B141: the same quote stored as a duty and a power keeps the one the quote's modal gives (criterion 4)
APPLY_B223 = False  # OFF Dec 18 2026, judge 6/12: distinct items and appointers dropped as re-quotes;         # B223: a record whose quote is a list lead-in plus the first items, repeated cumulatively, is dropped for the shortest one

B176_APPT = re.compile(r"\bappointed\s+by\b|\bshall\s+(?:jointly\s+)?(?:re)?appoint\b|\bupon\s+the\s+recommendation\b|\bshall\s+designate\b", re.I)


def _b176_actor(a):
    return re.sub(r"\s+", " ", re.sub(r"^(?:the|a|an)\s+", "", (a.get("actor_raw") or "").strip().lower())).strip(" .,;")


def b176_distinct_appointers(a, b):
    """B176: two records of one appointment sentence whose actor_raw names two different appointers that both stand in the quote."""
    q = re.sub(r"\{\{|\}\}", "", a.get("quote") or "").lower()
    ra, rb = _b176_actor(a), _b176_actor(b)
    return bool(B176_APPT.search(q) and ra and rb and ra != rb and len(ra) >= 4 and len(rb) >= 4 and ra in q and rb in q)


def b60_braced_elsewhere(q, text, own):
    """B60: True when the quote's sentence also stands in new matter ({{ }}) at another occurrence in the law text."""
    masked = _mask_deleted(text)
    flat, offs = [], []
    for m in re.finditer(r"[A-Za-z0-9]", masked):
        flat.append(m.group(0).lower()); offs.append(m.start())
    flat = "".join(flat)
    aq = eo.alnum(q)
    if len(aq) < 20:
        return False
    i = flat.find(aq)
    while i >= 0:
        span = (offs[i], offs[i + len(aq) - 1] + 1)
        _, rng = context_sentence(span, text)
        if rng != tuple(own) and in_braces(span[0], span[1], text):
            return True
        i = flat.find(aq, i + 1)
    return False


B90_SUCC = re.compile(r"^[\s,;]*(?:or|and)?\s*(?:its\s+|their\s+|the\s+)?successors?(?:\s+(?:agenc(?:y|ies)|entit(?:y|ies)|bod(?:y|ies)|department|office))?[\s,;.]*$", re.I)


def b90_successor_only(sent):
    blocks = [m.group(1) for m in re.finditer(r"\{\{(.*?)\}\}", sent, re.S)]
    return bool(blocks) and all(B90_SUCC.match(b) for b in blocks) and not re.search(r"\[[^\[\]]{2,}\]", sent)


B107_CAP = re.compile(r"\baggregate\s+principal\s+amount\b[^.;]{0,160}\b(?:exceed(?:ing|s)?|not\s+to\s+exceed)\b|\b(?:bonds?|notes?)\b[^.;]{0,160}\bshall\s+not\s+exceed\b", re.I)
B97_MAY_NOT = re.compile(r"\bmay\s+not\b", re.I)
B97_NUMERIC = re.compile(r"\b(?:exceed\w*|more\s+than|less\s+than|greater\s+than|in\s+excess|at\s+least|no\s+more|no\s+less|fewer)\b", re.I)
B97_NOT_PROHIBIT = re.compile(r"\bshall\s+not\s+(?:be\s+)?prohibit(?:ed)?\b[^.;]{0,120}\bfrom\b", re.I)
B254_BY = re.compile(r"\b(?:appointed|designated|named)\s+by\s+(?:the\s+)?([a-z][a-z' -]{3,80}?)(?=[,.;:]|\s+(?:shall|must|and|or|to|for|from|upon|pursuant|within)\b|$)", re.I)
B254_NOT = re.compile(r"\bas\s+used\s+in\b|\bshall\s+(?:mean|serve|consist|be\s+(?:composed|comprised|deemed))\b|\bat\s+the\s+pleasure\b", re.I)
B109_THREE = re.compile(r"\b(?:no|not)\s+less\s+than\s+three\s+times\s+(?:a|per|each|in\s+each|every)\s+(?:full\s+)?(?:calendar\s+|school\s+)?year\b|\bat\s+least\s+three\s+times\s+(?:a|per|each|in\s+each|every)\s+(?:full\s+)?(?:calendar\s+)?year\b", re.I)


def _plain_b(q):
    return re.sub(r"\{\{|\}\}", "", q or "")


def _set_kind_b(o, kind, tag, lists):
    o["kind"] = o["kind_rule"] = kind
    if "provision_kind" in o:
        o["provision_kind"] = kind
    o["kind_adjusted"] = tag + "_kind"; o["dup_fix"] = tag; bump(tag.lower() + "_kind")
    src, dst = (lists[1], lists[0]) if kind == "duty" else (lists[0], lists[1])
    if o in src:
        src.remove(o); dst.append(o)


def b141_kind_by_modal(q):
    plain = _plain_b(q)
    if AUTH_DIRECTED.search(plain):
        return "duty"
    mand = MANDATORY.search(RELATIVE.sub(" ", plain))
    grant = GRANT_WORD.search(strip_relative_may(plain))
    if mand and not grant:
        return "duty"
    if grant and not mand:
        return "power"
    return None


def post_pass_20261230(law, law_d, law_p, text):
    """Dec 30 2026: kind moves (B107, B97, B254), the B109 recurrence, then the duplicate drops (B141, B223). Runs after every other list pass."""
    lists = (law_d, law_p)
    if APPLY_B107:
        for o in list(law_d):
            pq = _plain_b(o.get("quote"))
            if o.get("extends_existing") and B107_CAP.search(pq) and not re.search(r"\buntil\b|\bhearing\b", pq, re.I) and not b118_moratorium(o.get("quote"), None, text):
                _set_kind_b(o, "power", "B107", lists)
    if APPLY_B97:
        for o in list(law_p):
            pq = _plain_b(o.get("quote"))
            if B97_MAY_NOT.search(pq) and not GRANT_WORD.search(pq) and not B97_NUMERIC.search(pq) and not o.get("extends_existing"):
                _set_kind_b(o, "duty", "B97", lists)
        for o in list(law_d):
            if B97_NOT_PROHIBIT.search(_plain_b(o.get("quote"))):
                _set_kind_b(o, "power", "B97", lists)
    if APPLY_B254:
        for o in list(law_p):
            pq = _plain_b(o.get("quote"))
            ra = _b176_actor(o)
            m = B254_BY.search(pq)
            if m and ra and len(ra) >= 4 and MANDATORY.search(pq) and not GRANT_WORD.search(strip_relative_may(pq)) and not B254_NOT.search(pq) and ra in m.group(1).lower():
                _set_kind_b(o, "duty", "B254", lists)
    if APPLY_B109:
        for o in law_d + law_p:
            if o.get("recurrence") == "annual" and B109_THREE.search(_plain_b(o.get("quote"))):
                o["recurrence"] = "three times a year"; o["dup_fix"] = "B109"; bump("b109_three_times")
    if APPLY_B141:
        for d in list(law_d):
            for p in list(law_p):
                if (d.get("agency"), d.get("agency_unit")) != (p.get("agency"), p.get("agency_unit")):
                    continue
                if not (eo.alnum(d.get("quote") or "") == eo.alnum(p.get("quote") or "") or same_provision(d.get("quote"), p.get("quote"))):
                    continue
                k = b141_kind_by_modal(d.get("quote"))
                if not k:
                    continue
                lose, lst = (p, law_p) if k == "duty" else (d, law_d)
                if lose in lst:
                    lst.remove(lose); drop(lose, "duplicate_kind_pair", "the same quote is stored as a duty and a power; the modal gives the kind (criterion 4), the other copy is dropped (B141)")
    if APPLY_B223:
        for lst in lists:
            for a in list(lst):
                core = _plain_b(a.get("quote")).strip().rstrip(";:,. ").strip()
                if a not in lst or len(eo.alnum(core)) < 40:
                    continue
                for b in list(lst):
                    if b is a or b not in lst:
                        continue
                    pb = _plain_b(b.get("quote")).strip()
                    if (a.get("agency"), a.get("agency_unit"), a.get("kind")) != (b.get("agency"), b.get("agency_unit"), b.get("kind")) or not pb.startswith(core) or len(pb) <= len(core) + 3:
                        continue
                    if re.match(r"^\s*[;:,]?\s*\(?(?:[a-z]|\d{1,2}|[ivx]{1,4})[.)]\s", pb[len(core):], re.I):
                        lst.remove(b); drop(b, "duplicate_cumulative_lead_in", "a cumulative re-quote of a list lead-in plus the first items; the shorter record stands (B223)")
    for lst in lists:
        lst.sort(key=lambda o: o["obligation_id"])


# ---- Dec 31 2026 (builder): N1231_1 .. N1231_9; each behind its own switch (N5 sits at x10_board_procedure, N9 in effective_date.py) ----
APPLY_N1231_1 = True          # N1: an appointment record whose actor_raw is the body being filled takes the named appointer as actor_raw (agency unchanged)
APPLY_N1231_2 = True          # N2: an item with no modal of its own under 'shall have the power and duty to:' is a duty
APPLY_N1231_3 = True          # N3: an event-triggered duty has deadline none, not on_effective_date
APPLY_N1231_4 = True          # N4: 'Such <noun> shall be adopted not later than <period> after the effective date' dates the duty whose quote holds the same noun
APPLY_N1231_6 = True          # N6: 'a municipality, school district or district corporation': the district corporation is a third holder (Special districts)
APPLY_N1231_7 = True          # N7: a one-time deadline date stated before the law's signing is not a deadline (none, text kept)
APPLY_N1231_8 = True          # N8: 'all departments and agencies of the state' is State agencies; 'each participant in the plan shall pay ... county treasurer' is Municipalities (all)
N1231_BODY = re.compile(r"(?i)^\W*(?:the|such|said)\s+(?:[\w-]+\s+){0,4}(?:task force|board|commission|council|committee|panel|group|body|authority)\W*$")
N1231_LEAD = re.compile(r"(?i)shall\s+have\s+the\s+powers?\s+and\s+dut(?:y|ies)\s+(?:to\s*)?:\s*(?:\}\})?\s*$")
N1231_ITEM = re.compile(r"^\W*(?:\{\{)?\s*\(?[a-z0-9]{1,4}[.)]\s")
N1231_OWN_MODAL = re.compile(r"(?i)\b(?:shall|must|may|can|is\s+authorized|are\s+authorized|is\s+empowered|is\s+directed)\b")
# "hearing thereon" removed as an N3 trigger Dec 19 2026: the blind judge found 2019-S2385-02 is a step with a one-year deadline
N1231_NOTICE = re.compile(r"(?i)^\W*notice\s+of\s+(?:such|the)\b[^.;]{0,80}\b(?:hearings?|adoption|meetings?)\b")
N1231_NOTIFY = re.compile(r"(?i)\bnotify\b[^.;]{0,100}\bof\s+the\s+appointment\b")
N1231_BEFORE = re.compile(r"(?i)\bbefore\s+the\s+(?:plan|[a-z]+(?:\s+[a-z]+)?)\s+(?:joins|enters|becomes|begins|commences)\b")
N1231_SUCH = re.compile(r"(?is)^(?:[^.\n]{0,400}\.)?\s*(?:\{\{)?\s*Such\s+([a-z-]+(?:\s+[a-z-]+)?)\s+shall\s+be\s+(?:adopted|issued|submitted|promulgated|established|completed|published|filed|developed|prepared)\s+((?:not|no)\s+later\s+than\s+[^.\n]*?after\s+the\s+effective\s+date\b[^.\n]*?)\s*\.")
N1231_DATE = re.compile(r"(?i)\b(" + "|".join(efd.MONTHS) + r")\s+(\d{1,2}),?\s+(\d{4})\b")
N1231_ALL_DEPTS = re.compile(r"(?i)^\W*all\s+departments\s+and\s+agencies\s+of\s+the\s+state\b")
N1231_PARTICIPANT = re.compile(r"(?i)\beach\s+participant\s+in\s+the\s+plan\s+shall\s+pay\b[^.;]*\bcounty\s+treasurer\b")


def _n1231_sec_text(o, text):
    sp = locate_span(o.get("quote") or "", text)
    return sp


def n1231_1_appointer(o):
    """N1: ('the minority leader of the senate') when the record is an appointment clause whose actor_raw is the body being filled, else None."""
    q = _plain_b(o.get("quote"))
    if not N1231_BODY.match(o.get("actor_raw") or "") or not re.search(r"(?i)\b(?:appointed|designated|named)\s+by\b", q):
        return None
    if re.search(r"(?i)\bof\s+the\s+members\s+(?:appointed|designated|named)\s+by\b", q):          # Dec 19 2026 blind judge: describes sitting members, appoints no one (2015-A9317-05)
        return None
    ap = b110_appointers(q)
    if len(ap) != 1:
        return None
    pre = "the " if re.search(r"(?i)\bby\s+the\s+" + re.escape(ap[0]), q) else ""
    return pre + ap[0]


def n1231_2_lead_is_power_and_duty(o, text):
    """N2: True when the quote is an item under 'shall have the power and duty to:' (only items between) and carries no modal of its own."""
    pq = _plain_b(o.get("quote"))
    if N1231_OWN_MODAL.search(strip_relative_may(pq)):
        return False
    sp = locate_span(o.get("quote") or "", text)
    if not sp:
        return False
    lines = text[:sp[0]].split("\n")
    if not re.match(r"^\W*(?:\{\{)?\s*(?:\(?[a-z0-9]{1,4}[.)])?\s*$", lines[-1]):
        return False
    for ln in reversed(lines[:-1][-60:]):
        if not ln.strip():
            continue
        if N1231_LEAD.search(ln):
            return True
        if not N1231_ITEM.match(ln):
            return False
    return False


def n1231_4_deadline(o, text, law, eff):
    """N4: (date, kind, phrase) from 'Such <noun> shall be adopted not later than one year after the effective date' right after the quote, same noun in the quote."""
    sp = locate_span(o.get("quote") or "", text)
    if not sp:
        return None
    clean = re.sub(r"\{\{|\}\}", "", text[sp[1]:sp[1] + 900])
    m = N1231_SUCH.match(clean.lstrip(" ,;"))
    if not m or not re.search(r"\b" + re.escape(m.group(1).split()[-1].lower()) + r"\b", _plain_b(o.get("quote")).lower()):
        return None
    try:
        sec_date, _src = section_effective(o, text, eff)
    except Exception:
        sec_date = None
    base = sec_date or (eff or {}).get("effective_date")
    pd_ = period_deadline(re.sub(r"(?i)^(?:not|no)\s+later\s+than", "within", m.group(2)), base, law.get("enactment_date"))
    return (pd_[0], pd_[1], m.group(2).strip()) if pd_ and pd_[1] == "days_after_effective" else None


def n1231_6_special_district(recs):
    """N6: a later copy of 'a municipality, school district or district corporation' that repeats another record's holder is the district corporation."""
    if not APPLY_N1231_6:
        return
    for o in recs:
        if not re.search(r"(?i)\bdistrict\s+corporations?\b", o.get("actor_raw") or "") or not re.search(r"(?i)\bschool\s+district|\bmunicipalit", o.get("actor_raw") or ""):
            continue
        same = [x for x in recs if x is not o and x.get("quote") == o.get("quote")]
        if any(x.get("agency") == "Special districts" for x in same) or not any(x.get("agency") == o.get("agency") and x.get("obligation_id") < o.get("obligation_id") for x in same):
            continue
        if o.get("agency") not in ("Municipalities (all)", "School districts"):
            continue
        o.update(agency="Special districts", agency_full="Special districts", agency_matched=True, jurisdiction="local", agency_org_type="local government group", agency_group="Special districts", agency_unit=None, agency_source="n1231_6_district_corporation")
        o["dup_fix"] = "N1231_6"; bump("n1231_6_district_corporation")


def post_pass_20261231(law, law_d, law_p, text):
    """Dec 31 2026: N1, N2 (kind), N4, N3, N7 (deadlines), N8 (holders). Runs after post_pass_20261230."""
    lists = (law_d, law_p)
    eff = EFFECTIVE.get(law["key"]) or {}
    if APPLY_N1231_1:
        for o in law_d + law_p:
            ap = n1231_1_appointer(o)
            if ap:
                o["actor_raw_before_n1231"] = o.get("actor_raw"); o["actor_raw"] = ap; o["dup_fix"] = "N1231_1"; bump("n1231_1_appointer_actor")
    if APPLY_N1231_2:
        for o in list(law_p):
            if n1231_2_lead_is_power_and_duty(o, text):
                _set_kind_b(o, "duty", "N1231_2", lists)
    if APPLY_N1231_4:
        for o in law_d:
            if o.get("deadline_kind") in (None, "none", "on_effective_date") and not o.get("deadline_date") or o.get("deadline_kind") == "on_effective_date":
                nd = n1231_4_deadline(o, text, law, eff)
                if nd:
                    o["deadline_kind"], o["deadline_date"], o["deadline_text"] = nd[1], nd[0], nd[2]; o["dup_fix"] = "N1231_4"; bump("n1231_4_such_noun_deadline")
    if APPLY_N1231_3:
        for o in law_d:
            pq = _plain_b(o.get("quote"))
            if o.get("deadline_kind") == "on_effective_date" and (N1231_NOTICE.search(pq) or N1231_NOTIFY.search(pq) or N1231_BEFORE.search(pq)):
                o["deadline_kind"], o["deadline_date"] = "none", None; o["dup_fix"] = "N1231_3"; bump("n1231_3_event_trigger")
    if APPLY_N1231_7:
        for o in law_d + law_p:
            dm = [date(int(m.group(3)), efd.MONTHS[m.group(1).lower()], int(m.group(2))) for m in N1231_DATE.finditer(o.get("deadline_text") or "")]
            if dm and o.get("deadline_kind") in ("on_effective_date", "fixed_date") and o.get("recurrence") in (None, "", "one-time") and max(dm).isoformat() < str(law.get("enactment_date"))[:10]:
                o["deadline_kind"], o["deadline_date"] = "none", None; o["dup_fix"] = "N1231_7"; bump("n1231_7_date_before_signing")
    if APPLY_N1231_8:
        for o in law_d + law_p:
            if o.get("agency") == "Unspecified" and N1231_ALL_DEPTS.match(o.get("actor_raw") or ""):
                o.update(agency="State agencies", agency_full="State agencies", agency_matched=True, agency_unit=None, jurisdiction="state", agency_org_type="state agency group", agency_source="n1231_8_state_departments")
                o.pop("actor_unresolved", None); o["dup_fix"] = "N1231_8"; bump("n1231_8_state_agencies")
            elif o.get("agency") == "Counties" and N1231_PARTICIPANT.search(_plain_b(o.get("quote"))) and not (APPLY_N0103_2 and N0103_TREASURER.search(o.get("actor_raw") or "")):
                o.update(agency="Municipalities (all)", agency_full="Municipalities (all)", agency_matched=True, jurisdiction="local", agency_org_type="local government group", agency_group="Municipalities (all)", agency_source="n1231_8_plan_participant")
                o["dup_fix"] = "N1231_8"; bump("n1231_8_plan_participant")
    for lst in lists:
        lst.sort(key=lambda o: o["obligation_id"])


# ---- Dec 19 2026 night 20270101 (builder): B261 / B258 deadlines; each behind its own switch ----
APPLY_B261_WORDDATE = True    # B261: N7 widened to word-form dates ('July first, two thousand twenty-two') before signing
APPLY_B261_APPLICANT = True   # B261 (2025-A9334-03): 'unless application is made ... within 1 year' is the applicant's period; the agency's prohibition has deadline none
APPLY_B258_NEIGHBOR = False   # OFF Dec 19 2026 (blind judge 5 of 11 right; quality/rework/n0101_verdicts_20261219.json). B258: a fixed_date whose date is absent from the record's own sentence and sits in another stored record's sentence is cleared
B261_ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12,
            "thirteenth": 13, "fourteenth": 14, "fifteenth": 15, "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19, "twentieth": 20, "thirtieth": 30}
B261_CARD = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
             "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
B261_DAYW = r"(?:twenty|thirty)[\s-]+(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth)|" + "|".join(sorted(B261_ORD, key=len, reverse=True))
B261_WDATE = re.compile(r"(?i)\b(" + "|".join(efd.MONTHS) + r")\s+(" + B261_DAYW + r"),?\s+(?:in\s+the\s+year\s+)?two\s+thousand(?:\s+and)?(?:\s+((?:twenty|thirty|forty)(?:[\s-]+(?:one|two|three|four|five|six|seven|eight|nine))?|"
                        r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)))?\b")
B261_APPLICANT = re.compile(r"(?i)\bunless\s+(?:an\s+|the\s+)?applications?\b[^.;]{0,120}?\bis\s+made\b[^.;]{0,160}?\bwithin\b")


def b261_word_dates(s):
    """B261: every 'Month <ordinal>, two thousand <year>' in s as an ISO date string."""
    out = []
    for m in B261_WDATE.finditer(s or ""):
        d = m.group(2).lower().replace("-", " ").split()
        day = B261_ORD[d[0]] if len(d) == 1 else B261_CARD[d[0]] + B261_ORD[d[1]]
        yw = (m.group(3) or "").lower().replace("-", " ").split()
        yr = 2000 + sum(B261_CARD[w] for w in yw)
        try:
            out.append(date(yr, efd.MONTHS[m.group(1).lower()], day).isoformat())
        except ValueError:
            pass
    return out


B258_MD = re.compile(r"(?i)\b(" + "|".join(sorted(efd.MONTHS, key=len, reverse=True)) + r")\.?\s+(\d{1,2}|" + B261_DAYW + r")\b(?:,?\s+(\d{4})\b)?")


def b258_text_has_date(txt, iso):
    """B258: True when txt names the date (ISO, or month and day in digits or ordinal words, with the year when one follows); a month and day with no year counts."""
    y, mo, d = (int(x) for x in iso.split("-"))
    if re.search(r"\b%s\b" % re.escape(iso), txt):
        return True
    for m in B258_MD.finditer(txt or ""):
        w = m.group(2).lower().replace("-", " ").split()
        day = int(w[0]) if w[0].isdigit() else (B261_ORD[w[0]] if len(w) == 1 else B261_CARD[w[0]] + B261_ORD[w[1]])
        if efd.MONTHS[m.group(1).lower()] == mo and day == d and (not m.group(3) or int(m.group(3)) == y):
            return True
    return False


def b258_neighbor_date(o, others, text):
    """B258: True when o's fixed_date does not appear in o's own sentence but does appear in the sentence of a different stored record of the law."""
    iso = o.get("deadline_date")
    if o.get("deadline_kind") != "fixed_date" or not iso or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(iso)):
        return False
    own = _plain_b(o.get("quote")) + " " + (o.get("deadline_text") or "")
    sp = locate_span(o.get("quote") or "", text)
    if sp:
        own += " " + _plain_b(context_sentence(sp, text)[0])
    if b258_text_has_date(own, iso):
        return False
    for r in others:
        if r is o or r.get("obligation_id") == o.get("obligation_id"):
            continue
        if b258_text_has_date(_plain_b(r.get("quote")), iso):
            return True
    return False


def post_pass_b261(law, law_d, law_p, text):
    """B261 / B258 deadline fixes. Runs after post_pass_20261231."""
    enact = str(law.get("enactment_date"))[:10]
    allr = law_d + law_p
    if APPLY_B261_WORDDATE:
        for o in allr:
            dm = b261_word_dates(o.get("deadline_text") or "")
            if dm and o.get("deadline_kind") in ("on_effective_date", "fixed_date") and o.get("recurrence") in (None, "", "one-time") and max(dm) < enact:
                o["deadline_kind"], o["deadline_date"] = "none", None; o["dup_fix"] = "B261_WORDDATE"; bump("b261_word_date_before_signing")
    if APPLY_B261_APPLICANT:
        for o in law_d:
            pq = _plain_b(o.get("quote"))
            if o.get("deadline_kind") not in (None, "none") and B261_APPLICANT.search(pq) and re.search(r"(?i)\bshall\s+not\b", pq):
                o["deadline_kind"], o["deadline_date"], o["deadline_text"] = "none", None, None; o["dup_fix"] = "B261_APPLICANT"; bump("b261_applicant_period")
    if APPLY_B258_NEIGHBOR:
        for o in allr:
            if b258_neighbor_date(o, allr, text):
                o["deadline_kind"], o["deadline_date"] = "none", None; o["dup_fix"] = "B258"; bump("b258_neighbor_date")


# ---- Jan 2 2027 night 20261220 (builder): N0102_1 .. N0102_5B (N0102_6 sits at the B245 pin); each behind its own switch, run after post_pass_b261 ----
APPLY_N0102_1 = True          # N0102_1: an appointment record whose quote spans two list items takes the appointer of its OWN item (actor_raw_before_rescue); agency unchanged (2017-A8783-04/-05)
APPLY_N0102_2A = True         # N0102_2A: 'shall serve as / shall be the chair(person)' on_effective_date is deadline none, date null, recurrence ongoing (2021-S598-05, 2021-A4328-11)
APPLY_N0102_2B = True         # N0102_2B: a sentence that opens with, or counts from, an undated event ('Upon the insolvency of', 'not later than one year from the assumption of') has deadline none (2023-S6410-08/-11)
APPLY_N0102_3A = True         # N0102_3A (X-10): a body choosing its own chair or secretary from its members is board procedure (2019-S2385-36)
APPLY_N0102_3B = True         # N0102_3B: 'the addition, amendment or repeal of any rule or regulation necessary for the implementation of ... is authorized and directed to be made' is act-clause boilerplate (2013-S2605-83, 2013-S6357-68, 2017-S2005-86)
APPLY_N0102_4 = True          # N0102_4: a stated minimum number of meetings sets the recurrence to that frequency (2019-S2385-14)
APPLY_N0102_5A = True         # N0102_5A: an item under an 'is (hereby) authorized and directed to ...' lead-in is a duty (2025-S8823-03)
APPLY_N0102_5B = True         # N0102_5B: 'each participant shall pay ... to the county treasurer, who shall pay ...': the treasurer's duty dropped as duplicate_provision is restored when its holder differs from every stored record of the sentence (2023-S6410-31)
N0102_EVENT = r"(?:insolvency|dissolution|default|termination|assumption|bankruptcy|abandonment)"
N0102_OPEN = re.compile(r"(?i)^\W*(?:upon|in\s+the\s+event\s+of|following)\s+(?:the\s+|an?\s+|any\s+)?(?:[a-z-]+\s+){0,2}?" + N0102_EVENT + r"\b")
N0102_CLOCK = re.compile(r"(?i)\b(?:not\s+later\s+than|no\s+later\s+than|within)\s+(?:[a-z0-9-]+\s+){1,4}?(?:from|after|of)\s+the\s+" + N0102_EVENT + r"\b")
N0102_CHAIR = re.compile(r"(?i)\bshall\s+(?:serve\s+as|act\s+as|be)\s+(?:the\s+)?(?:co-?)?(?:vice[- ]?)?chair(?:person|man|woman)?\b")
N0102_APPOINTING = re.compile(r"(?i)\b(?:appoint|designat|nominat|select|elect|choos)\w*")
N0102_ROLE = r"(?:chair\w*|vice[- ]?chair\w*|secretary|treasurer|presiding\s+officers?|officers?)"
N0102_PICK = r"(?:elect|select|choose|designate|appoint)"
N0102_OWN_OFFICER = re.compile(r"(?i)\bshall\b[^.;]{0,100}?\b" + N0102_PICK + r"\s+(?:one\s+of\s+(?:its|their)\s+members\s+to\s+serve\s+as\s+(?:the\s+|a\s+)?" + N0102_ROLE
                               + r"|(?:an?\s+|its\s+|the\s+)?" + N0102_ROLE + r"\b[^.;]{0,60}?\s+from\s+(?:among\s+)?(?:its|their|the)\s+(?:members|number)\b"
                               + r"|(?:annually\s+)?from\s+among\s+(?:its|their)\s+members\s+(?:an?\s+|its\s+|the\s+)?" + N0102_ROLE + r")")
N0102_BODY_ACTOR = re.compile(r"(?i)\b(?:group|body|panel|board|commission|council|committee|task\s*force|trustees|authority)\b")
N0102_OFFICIAL = re.compile(r"(?i)^\W*(?:the\s+)?(?:governor|commissioner|director|comptroller|secretary|mayor|president|speaker|chair|attorney\s+general|chancellor)\b")
N0102_RULEMAKING = re.compile(r"(?i)\b(?:addition|adoption),?\s+amendment,?\s+(?:and|or)\s+repeal\s+of\s+any\s+rule\s+or\s+regulation\s+necessary\s+for\s+the\s+implementation\s+of\b.{0,240}?\bauthorized\s+and\s+directed\b"
                              r"|\bany\s+rules?\s+and\s+regulations?\s+necessary\s+to\s+implement\b.{0,160}?\b(?:is|are)\s+authorized\s+and\s+directed\s+to\s+be\s+(?:made|completed|adopted|promulgated)\b")
N0102_AUTHDIR = re.compile(r"(?i)\b(?:is|are)\s+(?:hereby\s+)?(?:authorized|empowered)\s+and\s+directed\b")
N0102_LISTMARK = re.compile(r"(?:^|[\s:;])\(\s*(?:\d{1,2}|[a-z]{1,3})\s*\)|^\W*[a-z0-9]{1,3}[.)]\s")
N0102_MEET_STOP = re.compile(r"(?i)\bshall\b|[.;]")
N0102_FREQ = (("quarterly", re.compile(r"(?i)\bquarterly\b|\bfour\s+times\s+(?:per|a|each|in\s+each|every)\s+(?:calendar\s+)?year\b")),
              ("three times a year", re.compile(r"(?i)\b(?:at\s+least|not\s+less\s+than|no\s+less\s+than|a\s+minimum\s+of)\s+three\s+times\s+(?:per|a|each|in\s+each|every)\s+(?:calendar\s+)?year\b")),
              ("monthly", re.compile(r"(?i)\bmonthly\b|\bat\s+least\s+once\s+(?:a|each|per|every)\s+month\b")),
              ("semiannual", re.compile(r"(?i)\bsemi-?annually\b|\b(?:at\s+least\s+)?twice\s+(?:a|per|each|every|annually)\s*(?:calendar\s+)?(?:year)?\b")),
              ("annual", re.compile(r"(?i)\bannually\b|\b(?:at\s+least\s+)?once\s+(?:a|per|each|every)\s+(?:calendar\s+)?year\b")))


N0102_SUNSET = re.compile(r"(?i)\bshall\s+(?:remain\s+in\s+(?:full\s+)?(?:force\s+and\s+)?effect\s+until|expire\s+and\s+be\s+deemed\s+repealed)\s+[^.;]*?\b(?:19|20)\d\d\b")


def _n0102_key(q):
    return re.sub(r"[^a-z0-9]+", " ", (q or "").lower()).strip()


def n0102_1_appointer(o):
    """N0102_1: the appointer named in the record's OWN list item (actor_raw_before_rescue) when the quote spans two items and actor_raw is the body being filled, else None."""
    before = o.get("actor_raw_before_rescue")
    if not (o.get("rescued_imperative_item") and before and N1231_BODY.match(o.get("actor_raw") or "")):
        return None
    q = _plain_b(o.get("quote"))
    ap = b110_appointers(q)
    if len(ap) < 2:
        return None
    nb = re.sub(r"^the\s+", "", re.sub(r"\s+", " ", before.lower()).strip())
    hit = [a for a in ap if re.sub(r"^the\s+", "", a.lower()) == nb]
    return before if len(hit) == 1 else None


def n0102_2a_chair(o):
    pq = _plain_b(o.get("quote"))
    return o.get("deadline_kind") == "on_effective_date" and bool(N0102_CHAIR.search(pq)) and not N0102_APPOINTING.search(pq)


def n0102_2b_event(o, text):
    """N0102_2B: the sentence around the quote opens with, or counts from, an undated event."""
    if o.get("deadline_kind") != "on_effective_date":
        return False
    sp = locate_span(o.get("quote") or "", text)
    ctx = _plain_b(context_sentence(sp, text)[0]) if sp else _plain_b(o.get("quote"))
    return bool(N0102_OPEN.search(ctx) or N0102_CLOCK.search(ctx))


def n0102_3a_own_officer(o):
    """N0102_3A: a body's own choice of chair, secretary or treasurer from its members; compound sentences that also fix meetings stay."""
    pq = _plain_b(o.get("quote"))
    ar = o.get("actor_raw") or ""
    if not N0102_OWN_OFFICER.search(pq) or not N0102_BODY_ACTOR.search(ar) or N0102_OFFICIAL.match(ar) or n0102_4_recurrence(pq):
        return False
    return len(re.findall(r"(?i)\bshall\b", pq)) == 1 or not re.search(r"(?i)\bshall\s+meet\b", pq)


def n0102_4_recurrence(pq):
    """N0102_4: the recurrence value for 'shall meet ... not less than three times per year' (None when no stated frequency, e.g. 'no less than four times')."""
    m = re.search(r"(?i)\bshall\s+(?:meet|convene)\b", pq)
    if not m or re.search(r"(?i)\bshall\b", pq[:m.start()]):
        return None
    rest = pq[m.end():]
    stop = N0102_MEET_STOP.search(rest)
    rest = rest[:stop.start()] if stop else rest
    for val, rx in N0102_FREQ:
        if rx.search(rest):
            return val
    return None


def n0102_5a_authdir_item(o, text):
    """N0102_5A: the quote is, or runs into, a list item whose lead-in says 'is (hereby) authorized and directed'."""
    pq = _plain_b(o.get("quote"))
    if N0102_RULEMAKING.search(pq) or re.search(r"(?i)\btake\s+effect\b", pq) or not N0102_LISTMARK.search(pq):
        return False
    sp = locate_span(o.get("quote") or "", text)
    if not sp:
        return False
    ctx, (left, _r) = context_sentence(sp, text)
    m = N0102_AUTHDIR.search(_plain_b(ctx[:sp[0] - left]))
    if m:
        return True
    if not N0102_LISTMARK.match(pq) and not re.match(r"^\W*[a-z0-9]{1,3}[.)]\s", pq):
        return False
    for line in reversed([x for x in text[:sp[0]].split("\n") if x.strip()]):          # the lead-in is the nearest line above that is not itself a list item
        if N0102_LISTMARK.match(_plain_b(line)) or re.match(r"^\W*[a-z0-9]{1,3}[.)]\s", _plain_b(line)):
            continue
        return bool(N0102_AUTHDIR.search(_plain_b(line))) and line.rstrip(" }").endswith(":")
    return False


def n0102_5b_restore(law, law_d, law_p):
    """N0102_5B: restore a duplicate_provision drop that is a relative-clause second holder ('..., who shall pay ...') whose holder differs from every stored record of the same sentence."""
    allr = law_d + law_p
    for d in list(DROPPED):
        if d.get("rule") != "duplicate_provision" or d.get("matter_id") != law["key"]:
            continue
        o = DROPPED_OBJS.get((d.get("matter_id"), d.get("obligation_id")))
        if not o or not re.search(r"(?i),?\s+who\s+shall\b", _plain_b(o.get("quote"))) or o.get("agency") in (None, "", "Unspecified"):
            continue
        same = [r for r in allr if same_provision(r.get("quote"), o.get("quote"))]
        if not same or any((r.get("agency"), r.get("agency_unit")) == (o.get("agency"), o.get("agency_unit")) for r in same):
            continue
        DROPPED.remove(d)
        o["dup_fix"] = "N0102_5B"; bump("n0102_5b_restored")
        (law_d if (o.get("kind_rule") or o.get("kind")) == "duty" else law_p).append(o)
        allr = law_d + law_p


def post_pass_n0102(law, law_d, law_p, text):
    """Jan 2 2027 (night 20261220): N0102_1 .. N0102_5B. Runs after post_pass_b261."""
    lists = (law_d, law_p)
    if APPLY_N0102_1:
        for o in law_d + law_p:
            ap = n0102_1_appointer(o)
            if ap:
                o["actor_raw_before_n0102"] = o.get("actor_raw"); o["actor_raw"] = ap; o["dup_fix"] = "N0102_1"; bump("n0102_1_appointer_own_item")
    for lst in lists:
        keep = []
        for o in lst:
            pq = _plain_b(o.get("quote"))
            if APPLY_N0102_3B and N0102_RULEMAKING.search(pq):          # Dec 20 2026 blind judge: a moved expiry date in the same sentence is an extension and stays, quoted on its own clause
                sun = N0102_SUNSET.search(o.get("quote") or "") if o.get("extends_existing") else None
                if sun and not any(r is not o and _n0102_key(sun.group(0)) in _n0102_key(r.get("quote")) for r in law_d + law_p):
                    o["quote"] = sun.group(0); o["dup_fix"] = "N0102_3B"; bump("n0102_3b_extension_kept"); keep.append(o); continue
                o["matter_id"] = law["key"]; drop(o, "act_clause_boilerplate", "act-clause rulemaking sentence ('the addition, amendment or repeal of any rule or regulation necessary for the implementation of ... is authorized and directed to be made') binds no actor (N0102_3B)"); continue
            if APPLY_N0102_3A and n0102_3a_own_officer(o) and not (lst is law_p and re.search(r"(?i)\bmay\b", pq)):          # a power in the same sentence stays (2021-A3954: "may elect or appoint an executive committee")
                o["matter_id"] = law["key"]; drop(o, "board_procedure", "a body choosing its own chair or secretary from its members is board procedure (Tal, Dec 13 2026, X-10; N0102_3A)"); continue
            keep.append(o)
        lst[:] = keep
    if APPLY_N0102_5A:
        for o in list(law_p):
            if n0102_5a_authdir_item(o, text):
                _set_kind_b(o, "duty", "N0102_5A", lists)
    for o in law_d + law_p:
        pq = _plain_b(o.get("quote"))
        if APPLY_N0102_2A and n0102_2a_chair(o):
            o["deadline_kind"], o["deadline_date"], o["recurrence"] = "none", None, "ongoing"; o["dup_fix"] = "N0102_2A"; bump("n0102_2a_chair_ongoing")
        if APPLY_N0102_2B and n0102_2b_event(o, text):
            o["deadline_kind"], o["deadline_date"] = "none", None; o["dup_fix"] = "N0102_2B"; bump("n0102_2b_undated_event")
        if APPLY_N0102_4 and any(o is r for r in law_d) and o.get("recurrence") in ("ongoing", "as-needed"):
            rv = n0102_4_recurrence(pq)
            if rv:
                o["recurrence"] = rv; o["dup_fix"] = "N0102_4"; bump("n0102_4_meeting_frequency")
    if APPLY_N0102_5B:
        n0102_5b_restore(law, law_d, law_p)
    for lst in lists:
        lst.sort(key=lambda o: o["obligation_id"])


APPLY_X14_SIGNING = True          # X-14 (Tal, Dec 20 2026): highway signing is a continuing duty with no deadline
X14_SIGNING = re.compile(r"(?i)\bshall\s+provide\s+for\s+the\s+installation\s+and\s+maintenance\s+of\s+adequate\s+sign(?:ing|s|age)\b")


def post_pass_x14(law_d):
    """X-14: 'shall provide for the installation and maintenance of adequate signing' is ongoing with deadline none. Runs last."""
    if not APPLY_X14_SIGNING:
        return
    for o in law_d:
        if X14_SIGNING.search(_plain_b(o.get("quote"))) and (o.get("deadline_kind") != "none" or o.get("deadline_date") or o.get("recurrence") != "ongoing"):
            o["deadline_kind"], o["deadline_date"], o["recurrence"] = "none", None, "ongoing"; o["dup_fix"] = "X14"; bump("x14_signing_ongoing")


N0103_CATCHALL = re.compile(r"(?i)^\W*(?:\d+\.\s*|[a-z]\.\s*)?(?:to\s+)?do\s+any\s+and\s+all\s+(?:acts\s+and\s+)?things\s+(?:that\s+are\s+)?necessary\s+(?:or|and)\s+(?:convenient|proper|appropriate)\s+to\s+carry\s+out\b")
N0103_LIABLE = re.compile(r"(?i)\bshall\s+remain\s+liable\b[^.;]{0,120}?\bfor\s+claims\s+made\s+prior\s+to\b")
N0103_ANNUAL_AMEND = re.compile(r"(?i)\bwhich\s+may\s+be\s+amended\s+(?:annually|each\s+year|yearly)\s+thereafter\b")
N0103_SECHEAD = re.compile(r"(?m)^\s*(?:§|Section)\s+(\d+)\.\s")


def n0103_act_sections(text):
    """[(offset, number)] of the act's own section headings: line-start '§ N.' / 'Section N.' counted only when N follows the last accepted number (so a code section such as '§ 1503.' inside amended text is not taken)."""
    out, last = [], 0
    for m in N0103_SECHEAD.finditer(text):
        n = int(m.group(1))
        if n == last + 1:
            out.append((m.start(), n)); last = n
    return out


def n0103_section_at(secs, pos):
    cur = None
    for off, n in secs:
        if off <= pos:
            cur = n
        else:
            break
    return cur


def n0103_gold_not_real(law, o):
    """True when a gold item for this law with the record's id or sentence is labelled not_real."""
    k = re.sub(r"[^a-z0-9]+", " ", (o.get("quote") or "").lower()).strip()
    for it in ((B245_GOLD.get("laws") or {}).get(law["key"]) or {}).get("items", []):
        if it.get("status") != "not_real" or it.get("excluded"):
            continue
        j = re.sub(r"[^a-z0-9]+", " ", (it.get("quote") or "").lower()).strip()
        if it.get("gold_id") == o.get("obligation_id") or (j and k and (j == k or (min(len(j), len(k)) >= 40 and (j in k or k in j)))):
            return True
    return False


def n0103_3_restore(law, law_d, law_p, text):
    """N0103_3: restore a duplicate_provision drop whose located span is in a different act section from the span of every stored record it duplicates."""
    secs = n0103_act_sections(text)
    if len(secs) < 2:
        return
    allr = law_d + law_p
    for d in list(DROPPED):
        if d.get("rule") != "duplicate_provision" or d.get("matter_id") != law["key"]:
            continue
        o = DROPPED_OBJS.get((d.get("matter_id"), d.get("obligation_id")))
        if not o:
            continue
        sp = locate_span(o.get("quote") or "", text)
        same = [r for r in allr if same_provision(r.get("quote"), o.get("quote"))]
        if not sp or not same:
            continue
        so = n0103_section_at(secs, sp[0])
        if so is None:
            continue
        ok = True
        for r in same:
            sr = locate_span(r.get("quote") or "", text)
            if not sr or n0103_section_at(secs, sr[0]) in (None, so):
                ok = False; break
        if not ok:
            continue
        if n0103_gold_not_real(law, o):          # never revive a record an audit judged not real (2025-S8383-07)
            continue
        DROPPED.remove(d)
        o["dup_fix"] = "N0103_3"; bump("n0103_3_restored")
        (law_d if (o.get("kind_rule") or o.get("kind")) == "duty" else law_p).append(o)          # allr stays the records stored before any restore: -01 and -02 both duplicate -03/-04 only


def post_pass_n0103(law, law_d, law_p, text):
    """Jan 3 2027 (night 20261221): N0103_1, _3, _5, _6 (N0103_2 and _4 sit in N1231_8 and gate_record). Runs after post_pass_x14."""
    for lst in (law_d, law_p):
        keep = []
        for o in lst:
            pq = _plain_b(o.get("quote"))
            if APPLY_N0103_1 and N0103_CATCHALL.search(pq):
                o["matter_id"] = law["key"]; drop(o, "catch_all_clause", "a catch-all 'do any and all things necessary or convenient to carry out ...' names no concrete duty or power (N0103_1, criterion 1)"); continue
            if APPLY_N0103_5 and N0103_LIABLE.search(pq):
                o["matter_id"] = law["key"]; drop(o, "existing_liability_kept", "'shall remain liable ... for claims made prior to ...' keeps existing liability in place and directs no body to act (N0103_5, criterion 1)"); continue
            keep.append(o)
        lst[:] = keep
    if APPLY_N0103_6:
        for o in law_d:
            if o.get("recurrence") == "annual" and N0103_ANNUAL_AMEND.search(_plain_b(o.get("quote"))):
                o["recurrence"] = "one-time"; o["dup_fix"] = "N0103_6"; bump("n0103_6_optional_amendment")
    if APPLY_N0103_3:
        n0103_3_restore(law, law_d, law_p, text)
    for lst in (law_d, law_p):
        lst.sort(key=lambda o: o["obligation_id"])

APPLY_N1222_1 = True          # N1222_1: 'the Authority' / 'the board of directors of said Authority' is the one public authority the act names, not the local group the model filed it under (2013-S6181)
APPLY_N1222_2 = True          # N1222_2: 'one member upon the recommendation of X' is X's duty under the Nov 24 2026 one-record-per-appointing-actor ruling (2021-S4323-03..07)
APPLY_N1222_4 = True          # N1222_4: data/restore_confirmed_misses.json, 53 audit-confirmed misses a gate dropped; the dropped record is kept (restored_by audit_confirmed_miss)
RESTORE_MISSES_FILE = DATA / "restore_confirmed_misses.json"
RESTORE_BY_LAW = {}
RESTORE_LOADED = [False]
APPLY_N1222_3 = True          # N1222_3: a court- or agency-appointed receiver, mediator, appraiser or arbitrator named alone as the actor is a private appointee, not a government body (2013-S6181-13, -34)
N1222_AUTH_ACTOR = re.compile(r"^\s*(?P<board>(?:the\s+)?board\s+of\s+directors\s+(?:of\s+)?)?(?:said\s+|the\s+)?authority\s*$", re.I)
N1222_AUTH_DEF = re.compile(r"\bknown\s+as\s+the\s+((?:[A-Za-z][\w\-]*,?\s+){1,12}?authority)\b", re.I)
N1222_AUTH_CAPS = re.compile(r"\b(?:[A-Z][\w\-]*,?\s+){1,8}Authority\b")
N1222_LOCAL_GROUPS = ("Counties", "Towns", "Cities", "Villages", "Local agencies and authorities", "School districts", "Municipalities (all)")
N1222_RECOMMEND = re.compile(r"\b(?:members?|appoint\w*)\b[^.;]{0,80}?\bupon\s+(?:the\s+)?recommendations?\s+of\s+(?:the\s+)?(?P<who>[^,.;]{3,80})", re.I)
N1222_PRIVATE = re.compile(r"^\s*(?:the\s+|said\s+|a\s+|an\s+)?(?:receiver|mediator(?:\s+(?:or|and/or|and)\s+appraiser)?|appraisers?|arbitrators?|trustee\s+in\s+bankruptcy)\s*$", re.I)
N1222_GOV_RECEIVER = re.compile(r"(?is)\bsuperintendent\b[^.]{0,160}\b(?:receiver|liquidator|rehabilitator)\b|\b(?:receiver|liquidator)\b[^.]{0,160}\bsuperintendent\b|\bdelinquency\s+proceedings?\b")          # an insurance receiver is the superintendent of financial services


def load_restore_misses():
    if not RESTORE_LOADED[0]:
        RESTORE_LOADED[0] = True
        if RESTORE_MISSES_FILE.exists():
            for it in json.load(open(RESTORE_MISSES_FILE)):
                RESTORE_BY_LAW.setdefault(it["law"], []).append(it)
    return RESTORE_BY_LAW


APPLY_RAISED_CAP = True          # Dec 25 2026: "shall not exceed [three] {{five}} percent": a raised cap is a widened power (Nov 12 2026 ruling), 13 were dropped as caps and 7 laws had no record at all
RAISED_CAP = re.compile(r"(?:exceed|more than|up to|limited to|sum of|aggregate)[^\[\]{}]{0,80}\[([^\[\]]+)\]\s*\{\{([^{}]+)\}\}")
RAISED_FROM_FIXED = re.compile(r"\[(?:shall\s+)?be\s+([^\[\]]+)\]\s*\{\{(?:shall\s+)?not\s+(?:to\s+)?exceed\s+([^{}]+)\}\}", re.I)          # night 20261230: "The rates of such tax shall [be one] {{not exceed three}} percent" (2025-A7634)
_RC_FRACTION = re.compile(r"\b(?:one|two|three|five|seven)-(?:fourths?|eighths?|thirds?|half)\s+of\s+one\b", re.I)


def _cap_value(s):
    s = (s or "").lower().replace(",", "")
    m = re.search(r"\d+(?:\.\d+)?", s)
    if m:
        return float(m.group(0)) * (10 ** 6 if "million" in s else 10 ** 3 if "thousand" in s else 1)
    if _RC_FRACTION.search(s):
        return 0.5
    import effective_date as _ed
    return _ed.words_to_int(re.split(r"\s+and\s+(?=\w+-(?:eighth|fourth|half|third))|\s+percent", re.sub(r"\bper cent\b", "percent", s))[0].strip())


def raised_cap(quote, text):
    """True when the law's own text shows the quoted cap going up."""
    sp = locate_span(quote or "", text)
    near = text[max(0, sp[0] - 5):sp[1] + 40] if sp else ""
    m = RAISED_CAP.search(near) or RAISED_FROM_FIXED.search(near)
    if not m:
        return False
    try:
        old, new = _cap_value(m.group(1)), _cap_value(m.group(2))
    except Exception:
        return False
    return bool(old is not None and new is not None and new > old)


def raised_cap_items(law, text):
    if not APPLY_RAISED_CAP:
        return []
    return [{"law": law["key"], "gold_id": "raised_cap:%s" % e.get("obligation_id"), "quote": o.get("quote") or "", "dropped_by": "cap_not_duty", "kind": "power"}
            for e, o in DROPPED_ALL if e in DROPPED and e.get("matter_id") in (None, law["key"]) and (e.get("rule") or "").split()[0] == "cap_not_duty" and raised_cap(o.get("quote"), text)]


def n1222_4_restore(law, law_d, law_p, text):
    """N1222_4: put back a dropped record whose gate and quote match an audit-confirmed miss (gold quote_score >= 0.6); each item restores one record."""
    items = list(load_restore_misses().get(law["key"]) or []) + raised_cap_items(law, text)
    if not items:
        return
    sys.path.insert(0, str(HERE.parent / "quality"))
    import gold_lib
    used = set()
    for entry, o in list(DROPPED_ALL):
        if entry.get("matter_id") not in (None, law["key"]) or entry not in DROPPED:
            continue
        for it in items:
            if it["gold_id"] in used or entry.get("rule", "").split()[0] != it["dropped_by"].split()[0]:
                continue
            if gold_lib.quote_score(o.get("quote") or "", it["quote"]) < 0.6:
                continue
            used.add(it["gold_id"])
            DROPPED.remove(entry)
            o["matter_id"] = law["key"]; o["restored_by"] = "audit_confirmed_miss"; o["restore_item"] = it["gold_id"]
            ef = it.get("expected_fields") or {}
            o.setdefault("kind", o.get("kind_rule") or o.get("kind_model"))          # Dec 22 2026: an early gate drop has no kind yet
            if ef.get("kind") in ("duty", "power"):
                o["kind"] = o["kind_rule"] = ef["kind"]
            if it["dropped_by"].split()[0] == "cap_not_duty":          # Dec 22 2026: a raised cap the gate dropped is a widened power (Nov 12 2026 ruling)
                o["kind"] = o["kind_rule"] = "duty" if re.search(r"\b(?:bonds|notes)\b", o.get("quote") or "", re.I) else "power"          # an issuance cap stays the issuer's duty (Nov 12 2026)
                o["extends_existing"] = True
            if o.get("kind") not in ("duty", "power"):          # Dec 22 2026: a model 'neither' (2023-A7200-02, a widened cap): the sentence's modal decides
                o["kind"] = o["kind_rule"] = "power" if re.search(r"\b(?:may|is|are)\s+(?:hereby\s+)?(?:authorized|empowered)\b|\bmay\b", _plain_b(o.get("quote")) or "") else "duty"
            if "extends_existing" not in o:
                o["extends_existing"] = bool(ef["extends_existing"]) if "extends_existing" in ef else bool(o.get("extends_existing_model") or o.get("model_extends_existing"))
            if o.get("kind") == "power":
                o["deadline_kind"], o["deadline_date"] = "none", None
            if ef.get("agency"):
                t = holder_resolves({k: o[k] for k in ("obligation_id", "matter_id", "kind", "citation", "chapter", "session") if k in o}, ef["agency"], text, law)
                if t:
                    for k in ("agency", "agency_full", "agency_matched", "agency_group", "jurisdiction", "agency_org_type", "agency_unit"):
                        if k in t:
                            o[k] = t[k]
            # Dec 22 2026: a record dropped by an early gate never got the per-law fields; take them from a stored sibling, else from the law
            sib = next(iter(law_d + law_p), None)
            base = {"chapter": law.get("chapter_number"), "chapter_year": law.get("chapter_year"), "session": law.get("session"), "print_no": law.get("print_no"),
                    "law_number_display": law.get("law_number_display"), "law_title": law.get("title"), "prime_sponsor": law.get("sponsor"),
                    "enactment_date": law.get("enactment_date"), "openleg_url": law.get("openleg_url")}
            for k in ("chapter", "chapter_year", "session", "print_no", "law_number_display", "law_title", "prime_sponsor", "enactment_date",
                      "effective_date", "effective_rule", "law_expires_date", "openleg_url", "extraction_model"):
                if k not in o:
                    o[k] = sib[k] if sib is not None and k in sib else base.get(k)
            (law_d if (o.get("kind_rule") or o.get("kind")) != "power" else law_p).append(o)
            bump("n1222_4_restored")
            break


def n1222_authority_name(text):
    """The one public authority an act names (a 'known as the X authority' definition outside deleted matter, no other capitalised '... Authority' name); None when zero or several."""
    masked = _mask_deleted(text)
    defs = {re.sub(r"\s+", " ", m.group(1)).strip().lower() for m in N1222_AUTH_DEF.finditer(masked)}
    if len(defs) != 1:
        return None
    name = next(iter(defs))
    others = {re.sub(r"\s+", " ", m.group(0)).strip().lower() for m in N1222_AUTH_CAPS.finditer(masked)}
    if any(o != name and not name.endswith(o) and not o.startswith(("the ", "said ")) for o in others if o != "authority"):
        return None
    return name


def post_pass_n1222(law, law_d, law_p, text):
    """Dec 22 2026 (night 20261222): N1222_1 (authority actor), _2 (recommendation is a duty), _3 (private appointee actor)."""
    if APPLY_N1222_3 and not N1222_GOV_RECEIVER.search(_mask_deleted(text)):
        for lst in (law_d, law_p):
            keep = []
            for o in lst:
                if N1222_PRIVATE.match(o.get("actor_raw") or ""):
                    o["matter_id"] = law["key"]; drop(o, "private_appointee_actor", "'%s' is a private appointee (receiver, mediator, appraiser, arbitrator), not a government body (N1222_3)" % (o.get("actor_raw") or "")[:60]); continue
                keep.append(o)
            lst[:] = keep
    if APPLY_N1222_1:
        name = n1222_authority_name(text)
        if name:
            for lst in (law_d, law_p):
                for o in lst:
                    m = N1222_AUTH_ACTOR.match(o.get("actor_raw") or "")
                    if not m or o.get("agency") not in N1222_LOCAL_GROUPS:
                        continue
                    t = holder_resolves({k: o[k] for k in ("obligation_id", "matter_id", "kind", "citation", "chapter", "session") if k in o}, name, text, law)          # the stored quote and the model's actor must not steer the agency fixes ('the counties of ...')
                    if not t or t.get("agency") in N1222_LOCAL_GROUPS:
                        bump("n1222_1_unresolved"); continue
                    before = o.get("agency")
                    for k in ("agency", "agency_full", "agency_matched", "agency_group", "jurisdiction", "agency_org_type"):
                        if k in t:
                            o[k] = t[k]
                        else:
                            o.pop(k, None)
                    o["agency_unit"] = "Board of Directors" if m.group("board") else None
                    o["dup_fix"] = "N1222_1"; bump("n1222_1_authority_named")
    if APPLY_N1222_2:
        moved = []
        for o in law_p:
            m = N1222_RECOMMEND.search(_plain_b(o.get("quote")))
            ar = re.sub(r"^(?:the\s+)", "", (o.get("actor_raw") or "").strip().lower())
            if m and ar and ar in m.group("who").lower():
                o["kind"] = o["kind_rule"] = "duty"; o["kind_adjusted"] = "n1222_2_recommendation_duty"; o["dup_fix"] = "N1222_2"; bump("n1222_2_recommendation_duty")
                moved.append(o)
        if moved:
            law_p[:] = [o for o in law_p if not any(o is x for x in moved)]
            law_d.extend(moved)
    if APPLY_N1222_4:
        n1222_4_restore(law, law_d, law_p, text)
        apply_fixes_to_restored(law, text, law_d, law_p)
        join_line_break_hyphens(law_d + law_p, text)
    for lst in (law_d, law_p):
        lst.sort(key=lambda o: o["obligation_id"])


APPLY_N1223_1 = True          # Dec 23 2026: a city school district is School districts, never its city; 'the county clerk|treasurer of such county' is the county
APPLY_N1223_2 = True          # Dec 23 2026: a passive clause stored as its own actor, with no body named, is not a record (criterion 3)
N1223_SCHOOL = re.compile(r"^(?:(?:a|the|such)\s+)?(?:(?:city\s+)?school\s+district(?:\s+located\s+in\b.*)?|superintendent\s+of\s+(?:such|the)\s+city\s+school\s+district|(?:the\s+)?(?:election\s+of\s+)?members\s+(?:so\s+elected\s+to|of)\s+the\s+board\s+of\s+education|district)$", re.I)
N1223_SCHOOL_OF = re.compile(r"\bcity\s+school\s+district\s+of\s+the\s+city\s+of\s+(?P<city>[a-z .'-]+)$", re.I)
N1223_COUNTY_OFFICER = re.compile(r"^(?:the\s+)?county\s+(?:clerk|treasurer|attorney|sheriff)\s+of\s+(?:such|the)\s+county\b", re.I)
N1223_COUNTY = re.compile(r"\b[Cc]ounty\s+of\s+(?P<c>[A-Z][A-Za-z.]+(?:\s+[A-Z][a-z]+)?)")
N1223_CLAUSE = re.compile(r"\s(?:shall|may)\s+(?:only\s+|thereupon\s+|then\s+)?be\s|\bshall\s+be\s+\w+ed\b|\bmay\s+be\s+\w+ed\b", re.I)


def n1223_set_group(o, group, unit):
    o.update({"agency": group, "agency_full": group, "agency_matched": True, "agency_group": group, "jurisdiction": "local", "agency_org_type": "local government group", "agency_unit": unit})
    o.pop("actor_unresolved", None); o["dup_fix"] = "N1223_1"


def post_pass_n1223(law, law_d, law_p, text):
    """Dec 23 2026 (night 20261223): N1223_1 (city school districts and county officers), N1223_2 (passive clause as its own actor). Runs last."""
    for lst in (law_d, law_p):
        keep = []
        for o in lst:
            ar = re.sub(r"\s+", " ", (o.get("actor_raw") or "").strip())
            if APPLY_N1223_2 and o.get("agency") == "Unspecified" and not o.get("extends_existing") and not o.get("restored_by") and N1223_CLAUSE.search(" " + ar) \
                    and (law["key"], _hv_norm(o.get("quote"))[:80]) not in N1223_KEEP:
                o["matter_id"] = law["key"]
                drop(o, "passive_clause_no_actor", "the actor field is the passive clause itself ('%s') and no body is named (N1223_2, criterion 3)" % ar[:80]); bump("n1223_2_passive_clause"); continue
            if APPLY_N1223_1 and o.get("agency") == "Cities" and N1223_SCHOOL.match(ar):
                m = N1223_SCHOOL_OF.search((o.get("actor_resolved_model") or "").strip())
                city = m.group("city").strip().title() if m else None
                if city == "New York":
                    o.update({"agency": "NYCPS", "agency_full": "New York City Public Schools", "agency_matched": True, "agency_group": None, "jurisdiction": "nyc", "agency_org_type": "Mayoral Agency", "agency_unit": None, "dup_fix": "N1223_1"})
                    bump("n1223_1_nycps")
                elif city:
                    n1223_set_group(o, "School districts", city + " City School District"); bump("n1223_1_school_district")
                elif ar.lower() != "the district":
                    n1223_set_group(o, "School districts", None); bump("n1223_1_school_district")
            elif APPLY_N1223_1 and N1223_COUNTY_OFFICER.match(o.get("agency") or ""):
                m = N1223_COUNTY.search(o.get("quote") or "")
                n1223_set_group(o, "Counties", "County of " + m.group("c") if m else None); bump("n1223_1_county_officer")
            keep.append(o)
        lst[:] = keep


# gold keeps this passive clause (the court's duty is real, its holder unnamed)
N1223_KEEP = {("2011-A55", _hv_norm("he or she shall be brought before the appropriate court within seventy-two hours or the next day the court is in session, whichever is sooner")[:80])}


# X-17 (Tal, Dec 23 2026): what a contract, lease or agreement must say is a condition of the contract, not a record, when the contract itself is the
# subject and the clause names no government party. "Each contract made by any public authority shall contain ..." names the party and stays.
APPLY_X17 = True
X17_SUBJECT = re.compile(r"(?:^|[.;:]\s+|,\s+|\band\s+)(?P<s>(?:(?:any|every|each|all|such|the|a|an|no such|no)\s+)(?:[\w-]+\s+){0,3}?(?:contracts?|leases?|agreements?)\b(?P<mid>[^.;:]{0,160}?))\bshall\s+(?:not\s+|also\s+)?(?:be deemed [^.;]{0,120}?\bshall\s+)?(?:include|contain|provide)\b", re.I)
X17_PARTY = re.compile(r"\b(?:agenc(?:y|ies)|authorit(?:y|ies)|boards?|commission(?:er)?s?|departments?|trust|corporation|city|county|town|village|municipalit(?:y|ies)|district|state|universit(?:y|ies)|trustees|comptroller|director|secretary|entit(?:y|ies))\b", re.I)
X17_OTHER_ACT = re.compile(r"\b(?:commissioner|department|agency|authority|board|corporation|secretary|director|comptroller|entity|trustees|commission|purposes of this subdivision)\s+shall\b", re.I)
X17_PLAN = re.compile(r"\bshall also include a plan\b", re.I)          # a contract for excellence is the district's own plan, a duty


def x17_contract_term(quote):
    q = re.sub(r"\s+", " ", quote or "").strip()
    m = X17_SUBJECT.search(q)
    return bool(m) and not X17_PARTY.search(m.group("s")) and not re.search(r"\b[A-Z]{3,}\b|\b[Pp]art(?:y|ies)\b", m.group("s")) and not X17_OTHER_ACT.search(q) and not X17_PLAN.search(q)


def post_pass_x17(law, law_d):
    if not APPLY_X17:
        return
    keep = []
    for o in law_d:
        if x17_contract_term(o.get("quote")):
            o["matter_id"] = law["key"]
            drop(o, "contract_term", "a required term of a contract, lease or agreement is a condition of it, not a record (X-17)"); bump("x17_contract_term"); continue
        keep.append(o)
    law_d[:] = keep


# Dec 24 2026 (night 20261224 and the open cross-tracker transfers)
APPLY_N1224_1 = True          # X-02: "such report shall include ..." is dropped when the same body's duty to make that report is stored just before it
APPLY_N1224_2 = True          # L-11: a retroactive effective date before signing is never a deadline
APPLY_N1224_3 = True          # "a police officer" with no limit in the text covers State and local officers: holder Unspecified, never Municipalities (all)
APPLY_N1224_4 = True          # X-08: "shall be designated and known as" names a road or bridge and requires nothing (the sign duty is its own record)
N1224_NOUN = r"index|materials?|report|notice|plan|program|study|website|form|guidelines|regulations|rules|policy|policies|procedures|standards|database|registry|list|statement|curriculum|training|summary"
N1224_CONTENTS = re.compile(r"^(?:and\s+)?(?:such|the|this|these)\s+(?:[\w-]+\s+){0,2}?(?P<n>" + N1224_NOUN + r")\s+shall\s+(?:also\s+)?(?:include|contain|cite|state|set forth|specify|describe)\b(?!\s+the opportunity)", re.I)
N1224_MAKE = r"\b(?:prepar|develop|establish|submit|conduct|issu|adopt|promulgat|creat|publish|provid|maintain|giv|mak|deliver|furnish|administer)\w*\b[^.;]{0,140}\b"
N1224_POLICE = re.compile(r"^(?:any\s+|a\s+|an\s+|such\s+|the\s+)?(?:police|peace)\s+officers?\b(?!.*\b(?:city|town|village|county|municipal|employ))", re.I)
N1224_NAMED = re.compile(r"\b(?:street|bridge|highway|route|portion|parkway|park|building|memorial)\b[^.]{0,260}\bshall\s+be\s+(?:designated(?:\s+and\s+(?:be\s+)?known)?|known|named)\b(?:\s+as)?[^.]{0,8}(?:the\s+)?[\"\u201c']", re.I)
N1224_ACTS = re.compile(r"\b(?:commissioner|department|authority|office|board|agency|corporation)\s+(?:shall|may|is)\b", re.I)


APPLY_N1224_5 = True          # long-law check: the reader named the body, and a rule put another one in its place (a body the act mentions, the State officer of the same title, "School districts")
APPLY_N1224_6 = True          # Dec 17: "shall be responsible for" is a continuing function, never due on the effective date
APPLY_N1224_7 = True          # the bill drafting commission told to "effectuate this provision" is a drafting notice
N1224_RESPONSIBLE = re.compile(r"\bshall\s+(?:also\s+)?(?:be\s+responsible|retain\s+the\s+responsibility|have\s+the\s+responsibility)\b", re.I)
N1224_DRAFTING = re.compile(r"\bbill drafting commission is hereby directed to effectuate\b", re.I)
N1224_BODIES = (   # (what the reader resolved, the stored agency it may replace, the right one)
    (re.compile(r"\bgaming commission\b", re.I), "act_created", ("Gaming Commission", "New York State Gaming Commission", "board/commission", "state")),
    (re.compile(r"\bcannabis control board\b", re.I), "act_created", ("Cannabis Control Board", "Cannabis Control Board", "board/commission", "state")),
    (re.compile(r"\bnew york city comptroller\b|\bcomptroller of the city of new york\b", re.I), "State Comptroller", ("Comptroller of the City of New York", "Comptroller of the City of New York", "named body", "nyc")),
    (re.compile(r"\bnew york city independent budget office\b", re.I), "School districts", ("IBO", "Independent Budget Office", "Advisory or Regulatory Organization", "nyc")),
    (re.compile(r"\bnew york city (?:board|department) of education\b", re.I), "School districts", ("NYCPS", "New York City Public Schools", "Mayoral Agency", "nyc")))


# X-18 and X-19 (Tal, Dec 24 2026)
APPLY_X18 = True              # what a court order or judgment must contain goes with the stored duty or power to make it
APPLY_X19 = True              # a sentence that only sets how an amount is figured is no record unless it names the body that figures or pays it
X18_CONTENTS = re.compile(r"^(?:\W|\(?\w{1,3}\)\s)*(?:and\s+)?(?:such|the|any such|this|any|every|an)\s+(?:[\w-]+\s+){0,3}?(?P<n>order|judgment|decision|decree|warrant)s?\b[^.;]{0,80}?\bshall\s+(?:(?:also|plainly|clearly)\s+)?(?:include|contain|state|set forth|specify|recite|describe|provide that|direct|identify)\b", re.I)
X18_MAKE = r"\b(?:shall|may|must|authorized to|required to)\b[^.;]{0,120}?\b(?:issue|make|enter|grant|render|award)\b[^.;]{0,140}\b"
X19_FORMULA = re.compile(r"^(?:\W|\(?\w{1,3}\)\s)*for\s+(?:the\s+)?purposes?\s+of\s+(?:the\s+)?(?:computation|computing|calculating|calculation)\b[^;]{0,400}?\bshall\s+(?:reflect|equal|be\s+(?:deemed|equal|the))\b|^(?:\W|\(?\w{1,3}\)\s)*(?:provided[^,]{0,20},?\s*)?(?:such|the|an?|any|each|for)\b[^.;]{0,140}?\b(?:apportionment|aid|tax|credit|payment|grant|amount|allowance|reimbursement|surcharge|rate|fee|percentage|ratio|share|allocation|base|increment|abatement|maintenance)s?\b[^.;]{0,120}?\bshall\s+(?:be\s+(?:equal|the\s+(?:sum|product|lesser|greater|amount)|(?:computed|calculated|determined)\s+by\s+(?:multiply|divid|add|subtract|taking))|equal)\b", re.I)
X19_BODY = re.compile(r"\b(?:commissioner|department|comptroller|director|board|authority|commission|office|superintendent|corporation|division|chancellor|agency|court|assessor|county|city|town|village|district|university)\b[^.;]{0,60}?\b(?:shall|must|may|is)\s+(?!not\s+exceed|be\s+(?:equal|the)|equal|reflect)|\bby\s+(?:the|such|each)\s+(?:\w+\s+){0,4}(?:commissioner|department|comptroller|director|board|authority|commission|office|superintendent|corporation|division|court)\b", re.I)


def x18_order_parent(o, records, text_n):
    """The stored record of the same body, at most 1,500 characters earlier, that makes the order whose contents o lists; else None."""
    q = re.sub(r"\s+", " ", o.get("quote") or "").strip()
    m = X18_CONTENTS.match(q)
    if not m or o.get("restored_by"):
        return None
    at = text_n.rfind(_hv_norm(q)[:60])
    makes = re.compile(X18_MAKE + re.escape(m.group("n").lower()) + r"|\b" + re.escape(m.group("n").lower()) + r"\b[^.;]{0,60}\bshall\s+(?:be\s+(?:issued|made|entered|granted)|bear)\b", re.I)
    for p in records:
        pq = re.sub(r"\s+", " ", p.get("quote") or "").strip()
        if p is o or p.get("agency") != o.get("agency") or X18_CONTENTS.match(pq) or not makes.search(pq):
            continue
        b = text_n.rfind(_hv_norm(pq)[:60])
        if b >= 0 and 0 < at - b <= 1500:
            return p
    return None


def x19_formula(o):
    q = re.sub(r"\s+", " ", o.get("quote") or "").strip()
    return bool(o.get("kind", "duty") == "duty" and not o.get("restored_by") and X19_FORMULA.match(q) and not X19_BODY.search(q))


APPLY_LONG1224 = True          # Dec 24 2026: the audit of 78 long laws (74 windows, 801 records)
_L24_MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+(?:\d|first|second|third|fifteen|twent|thirt)"
_L24_START = re.compile(r"(?:\b(?:beginning|commencing|starting|effective|continuing)\b|\b(?:on|from) and after\b|\b(?:until|through)\b)[^.;]{0,60}?\b" + _L24_MONTH, re.I)
_L24_BY = re.compile(r"\b(?:by|before|(?:no|not) later than|prior to|due)\b[^.;]{0,40}?\b" + _L24_MONTH, re.I)
_L24_DATE = re.compile(r"\b" + _L24_MONTH, re.I)


def prohibition_only(quote):
    """"No permit may be issued ...", "the department may not limit ...": every 'may' is negated and nothing is authorized, so the sentence binds (criterion 4, X-13)."""
    s = re.sub(r"(?i)\bmay (?:not be|but (?:shall|need) not be|include,? but may not be) limited\b", " ", re.sub(r"\s+", " ", quote or ""))
    mays = [m for m in re.finditer(r"\bmay\b", s, re.I) if not re.match(r"\s*(?:\d|be necessary)", s[m.end():])]
    if not mays or re.search(r"authori[sz]e|empower|\bpowers?\b|discretion", s, re.I):
        return False
    return all(re.match(r"\s+not\b", s[m.end():]) or
               re.search(r"(?:^|[,;:.]\s*|\bthat\s+|\band\s+)no\b(?!\s+(?:later|more|less|fewer|longer))[^,.;:]{1,140}$", s[:m.start()], re.I) for m in mays)


def start_date_only(o):
    """A fixed_date deadline whose only date is when the duty starts or runs from ("Beginning September first, ..."): criterion 5, a start is not a deadline."""
    if o.get("deadline_kind") != "fixed_date":
        return False
    t = re.sub(r"\s+", " ", o.get("deadline_text") or "").strip()
    if t and o.get("recurrence") not in ("ongoing", "as-needed", "one-time", None):
        return False                           # "beginning December 31, 2024 and annually thereafter" names the first due date of a recurring report
    if t:
        return bool(re.match(r"\W*(?:beginning|commencing|starting)\b", t, re.I)) and not _L24_BY.search(t)
    q = re.sub(r"\s+", " ", o.get("quote") or "")
    return bool(_L24_START.search(q)) and not _L24_BY.search(q) and len(_L24_DATE.findall(_L24_START.sub(" ", q))) == 0


APPLY_N1225 = True          # Dec 25 2026: the nightly audit's classes
N25_EVENT_CLOCK = re.compile(r"within .{2,40}(?:days|months|years?|weeks?)\s+(?:of|after|from|following)\b(?!.{0,40}(?:effective|becom|enactment|this (?:act|section|title|article|chapter)\b))", re.I)
N25_POST_REPORT = re.compile(r"^\W*(?:the|such)\s+[^.;]{2,70}?\bshall\s+(?:also\s+)?(?:post|publish|make|submit)\b[^.;]{0,20}\b(?:such|the)(?:\s+\w+)?\s+report\b", re.I)
N25_HYPHEN = re.compile(r"\b([a-z]{2,})- (?!and\b|or\b|to\b|nor\b)([a-z]{2,})\b")


def event_clock_only(o):
    """on_effective_date on a duty whose clock runs from an undated event ("within eighteen months of convening") or that posts an earlier report: criterion 5, an event-triggered duty has no deadline."""
    if o.get("deadline_kind") != "on_effective_date":
        return False
    t = " ".join((o.get("deadline_text") or "").split())
    return bool(N25_EVENT_CLOCK.search(t)) if t else bool(N25_POST_REPORT.search(" ".join((o.get("quote") or "").split())))


N0102_BEFORE = re.compile(r"\b(?:days?|months?)\s+(?:before|prior\s+to)\s+(?:the\s+|such\s+|said\s+|any\s+)?(?:date\s+set|public\s+hearing|hearing|registration\s+deadline|applicable\s+deadline|submission|commencement|tolling\s+program)"
                         r"|^\W*prior\s+to\s+(?:adopting|submitting)\b|\bbefore\s+adopting\s+such\b|\bwithin\s+[\w\s()-]{2,30}days\s+(?:from|of|after)\s+the\s+date\s+of\s+approval\b", re.I)


def event_before(o):
    """on_effective_date on a duty the sentence ties to another event that has no date ("at least three business days before such public hearing", "prior to adopting the plans")."""
    q = " ".join((o.get("quote") or "").split())
    return o.get("deadline_kind") == "on_effective_date" and bool(N0102_BEFORE.search(q)) and "effective date" not in q.lower()


def phl207_topic(o, text):
    """A topic added to Public Health Law 207(1), whose lead the amending law does not print: "The department may conduct education and outreach programs ...": the item takes that 'may' (Nov 12 2026 ruling)."""
    q = " ".join((o.get("quote") or "").split())
    return bool(o.get("kind_list_item") and re.search(r"Public Health Law § 207\(1\)", o.get("citation") or "") and not LL_OWN.search(q[:60])
                and not re.match(r"\W*(?:\([ivx]+\)|meet\b)", q) and (list_opening_lead(o.get("quote") or "", text)[0] or "to read as follows:").endswith("to read as follows:"))


def join_line_break_hyphens(recs, text):
    """"the assem- bly" is one word broken at the end of a printed line; the quote is kept only when the law still contains it."""
    if not APPLY_N1225:
        return
    for o in recs:
        q = o.get("quote") or ""
        n = N25_HYPHEN.sub(r"\1\2", q)
        if n != q and eo.quote_present(n, text):
            o["quote"] = n; bump("n1225_hyphen_joined")


APPLY_X20 = True              # X-20 (Tal, Dec 25 2026): an application made on a form a body prescribes is the applicant's act
X20_FORM = re.compile(r"\b(?:on|in|upon)\s+(?:such\s+|the\s+|an?\s+)?(?:form|forms|manner)\b.{0,60}?\b(?:prescribed|provided|approved|promulgated|furnished|specified|required|determined|designated)\b", re.I | re.S)
X20_SUBJECT = re.compile(r"^\W*(?:\(?\w{1,4}[.)]\s*)*(?:(?:such|an?|the|all|any|each|every|said|initial|annual|renewal|registration|written|completed)\s+)*(?:applications?|claims?|requests?|petitions?)\b(?!\s+forms?\b).{0,200}?\bshall\s+(?:also\s+)?be\b", re.I | re.S)
X20_GRANT = re.compile(r"\bshall be granted only (?:up)?on (?:an? )?application by the (?:owner|applicant|taxpayer|person)", re.I)


def x20_applicant_form(o):
    """An application whose form the stored body only prescribes. Kept: an application FORM the body must prescribe, and an applicant that is itself the
    stored public body (its name is not in the sentence: "such application shall be in a form prescribed by the commissioner", a school district's)."""
    q, who = " ".join((o.get("quote") or "").split()), " ".join((o.get("actor_raw") or "").split()).lower()
    who = re.sub(r"^(?:the|such|said|all|each|any)\s+", "", who)
    return bool(who and who in q.lower() and X20_FORM.search(q) and (X20_SUBJECT.search(q) or X20_GRANT.search(q)))


X20_PAPER = re.compile(r"\b(?:appl(?:y|ies|ication|ications)|(?:written|submit an?|such) requests?|credit claims?)\b", re.I)
X20_PRESCRIBED = re.compile(r"\b(?:(?:up)?on|in)\s+(?:such\s+|the\s+|an?\s+)?forms?\b(?:\s+(?:to|be|as|may|is|are|and))*\s+(?:prescribed|provided|approved|promulgated|furnished)\s+by\s+(?:the\s+)?", re.I)
X20_OTHER_ACT = re.compile(r"\b(?:application|claim|request|registration) forms? (?:for [\w ]{3,60} )?shall be\b|\bin consultation with\b|\bshall (?:make available|prescribe|review|consist)\b(?! of only)", re.I)
X20_PRIVATE = re.compile(r"\b(?:applicants?|owners?|taxpayers?|landowners?|persons?|individuals?|employers?|school or early intervention agency|early intervention agency)\b", re.I)


X20_EXEMPTION = re.compile(r"\bapplications? for (?:such |an? |the )?(?:exemption|abatement)s? shall be (?:filed|made|submitted)\b", re.I)


def x20_sentence(o, text):
    """X-20 read on the whole sentence (B289, Dec 25 2026): the quote may start at "on a form prescribed by the commissioner" or name the owner first."""
    q, who = _ll_clean(o.get("quote") or ""), re.sub(r"^(?:the|such|said|all|each|any)\s+", "", " ".join((o.get("actor_raw") or "").split()).lower())
    m = X20_PRESCRIBED.search(q)
    if not m or not who or not q[m.end():].lower().startswith(who[:25]) or who in q[:m.start()].lower() or X20_OTHER_ACT.search(q):
        return False
    before = q[:m.start()]
    if not X20_PAPER.search(before):
        sp = locate_span(o.get("quote") or "", text)
        if not sp or len(before) > 160:
            return False
        lead = _ll_clean(text[max(0, sp[0] - 700):sp[0]])
        before = re.split(r"(?<=[a-z)])[.;] ", lead)[-1] + " " + before
    return bool(X20_PAPER.search(before) and (X20_PRIVATE.search(before + " " + q) or X20_EXEMPTION.search(before)))


def post_pass_x20(law, law_d, law_p, text=""):
    if not APPLY_X20:
        return
    for lst in (law_d, law_p):
        for o in list(lst):
            if not o.get("recheck_fix") and (x20_applicant_form(o) or (text and x20_sentence(o, text))):
                o["matter_id"] = law["key"]; lst.remove(o)
                drop(o, "applicant_prescribed_form", "an application on a form the body prescribes is the applicant's act (X-20)")


APPLY_X22 = True              # X-22 (Tal, Dec 29 2026): a privacy limit on a report or release is part of the duty it limits, never its own record


X22_LIST_ITEMS = {"2019-S8496": ("(a) items involving the medical history", "(b) the home addresses, personal telephone numbers", "(c) any social security numbers;")}     # what a record must have redacted: items of a limit that is itself no record


# A corporation a State law chartered but private lenders and stockholders own and run is no government body (Tal, Dec 31 2026). Banking Law 210 to 218: its
# members are banks and insurers, members and stockholders elect the directors, and the business corporation law governs it. State officials name 7 of up to 30 directors.
PRIVATE_CORPORATIONS = {"New York Business Development Corporation"}


def post_pass_private_corporation(law, law_d, law_p):
    for lst in (law_d, law_p):
        for o in list(lst):
            if o.get("agency") in PRIVATE_CORPORATIONS:
                o["matter_id"] = law["key"]; lst.remove(o)
                drop(o, "private_corporation", "the holder is a private corporation, not a government body")


APPLY_X24 = True              # X-24 (Tal, Dec 31 2026): one member denied a refund of pension contributions orders nothing of the retirement system
X24_NO_REFUND = re.compile(r"^(?:upon the granting of [^,.]{1,80}, )?(?:(?!shall\b)[\w.'’-]+ ){1,8}shall not be granted (?:a|any) refund of (?:any |his or her |such )?(?:employee |member )?contributions?\b(?!.*\b(?:shall|may|must)\b)", re.I | re.S)


def post_pass_x24(law, law_d, law_p):
    if not APPLY_X24:
        return
    for lst in (law_d, law_p):
        for o in list(lst):
            if not o.get("recheck_fix") and X24_NO_REFUND.search(_ll_clean(o.get("quote") or "")):
                o["matter_id"] = law["key"]; lst.remove(o)
                drop(o, "member_denied_refund", "a member who is denied a refund of contributions is no act of the system (X-24)")


def post_pass_x22(law, law_d, law_p):
    if not APPLY_X22:
        return
    for lst in (law_d, law_p):
        for o in list(lst):
            if eo.privacy_limit_only(o.get("quote")) or (o.get("quote") or "").replace("{{", "").lstrip().startswith(X22_LIST_ITEMS.get(law["key"], ("\0",))):
                o["matter_id"] = law["key"]; lst.remove(o)
                drop(o, "privacy_limit_on_a_report", "a limit on what a report may reveal is part of the reporting duty (X-22)")


APPLY_COST_AND_AMORTIZE = True          # Dec 31 2026: "costs shall be borne by the village, and may be amortized over five years" is the payer's one duty; 49 laws already stored it once, 12 twice
COST_AND_AMORTIZE = re.compile(r"\bshall\s+be\s+(?:borne|paid)\s+by\b.*\bmay\s+be\s+amortized\b", re.I | re.S)


def cost_and_amortize(law, law_d, law_p):
    """Drop the power copy of a cost sentence that is also stored as the same body's duty (criterion 9)."""
    if not APPLY_COST_AND_AMORTIZE:
        return
    held = {(eo.alnum(o.get("quote") or ""), o.get("agency"), o.get("agency_unit"), o.get("citation")) for o in law_d}
    for o in list(law_p):
        if COST_AND_AMORTIZE.search(o.get("quote") or "") and (eo.alnum(o["quote"]), o.get("agency"), o.get("agency_unit"), o.get("citation")) in held:
            o["matter_id"] = law["key"]; law_p.remove(o)
            drop(o, "cost_and_amortize_twin", "one sentence that makes a body pay a cost and lets it spread the payments is one duty")


APPLY_NOTICE_CONTENTS = True          # Dec 25 2026: what a camera-enforcement "notice of liability shall contain" is part of the duty to send the notice (Dec 1 ruling 5, widened Dec 14); 51 of 51 read blind
NOTICE_CONTENTS = re.compile(r"^\W*(?:such|the|a|said)\s+notice\s+of\s+liability\s+shall\s+(?:also\s+)?contain\b", re.I)
NOTICE_SENT = re.compile(r"\bnotice\s+of\s+liability\b[^.]{0,200}\b(?:sent|mailed|served|prepared)\b|\b(?:send|mail|serve|prepare)\b[^.]{0,80}\bnotice\s+of\s+liability\b", re.I)
APPLY_MENTAL_HEALTH_BONDS = True          # Dec 25 2026: "the agency shall not issue mental health services facilities improvement bonds", repeated in State budgets, is this agency
MENTAL_HEALTH_BONDS = re.compile(r"\bthe\s+agency\b[^.]{0,80}\bmental\s+health\s+services\s+facilities\s+improvement\s+(?:bonds|notes)\b", re.I)
MCFFA = "New York State Medical Care Facilities Finance Agency"


APPLY_STANDING_NONE = True            # Dec 26 2026 (Tal, X-14 widened): an ongoing duty with no stated date has no deadline
STATED_START = re.compile(r"\beffective date\b", re.I)


def standing_no_deadline(law_d):
    """An ongoing duty shows no deadline unless its own words name the effective date ("commencing on the effective date of this section")."""
    if not APPLY_STANDING_NONE:
        return
    for o in law_d:
        if o.get("deadline_kind") == "on_effective_date" and o.get("recurrence") == "ongoing" and not STATED_START.search("%s %s" % (o.get("quote") or "", o.get("deadline_text") or "")):
            o.update({"deadline_kind": "none", "deadline_date": None, "deadline_text": None, "deadline_fix": "standing_no_deadline"}); bump("standing_no_deadline")


APPLY_QUOTE_WIDEN = True          # Dec 27 2026 (B290): 389 clipped quotes widened to the words that say who must do what; the cutting rule alone was right on 389 of 518, so only judged ones are applied
QUOTE_WIDEN_FILE = DATA / "quote_widen.json"
QUOTE_WIDEN = {}


def widen_ambiguous(v, text):
    """Dec 29 2026 (2025-A8248-04): the old wording stands in several sections and the wider sentence in fewer, so the wider one may belong to another section.
    Such an entry applies only once its section was checked by reading ("section_checked")."""
    t = eo.alnum(re.sub(r"\[[^\[\]]*\]", " ", text))
    return not v.get("section_checked") and t.count(eo.alnum(v["old"])) > max(1, t.count(eo.alnum(v["new"])))


def widen_quotes(law, records, text):
    """B290: runs last, so every rule, fix and restore above still matches the earlier wording; the new wording holds the old one, so gold still matches."""
    if not APPLY_QUOTE_WIDEN:
        return
    if not QUOTE_WIDEN:
        QUOTE_WIDEN[None] = None
        for v in json.load(open(QUOTE_WIDEN_FILE))["records"] if QUOTE_WIDEN_FILE.exists() else []:
            QUOTE_WIDEN.setdefault(v["law"], {}).setdefault(_rc_key(v["old"], v["actor_raw"]), []).append(v)
    todo = QUOTE_WIDEN.get(law["key"])
    for o in records if todo else ():
        cands = todo.get(_rc_key(o.get("quote"), o.get("actor_raw"))) or ()
        v = next((c for c in ([cands] if isinstance(cands, dict) else cands) if not c.get("citation") or c["citation"] == o.get("citation")), None)          # Dec 29 2026: two sections can hold the same clipped wording
        if v and widen_ambiguous(v, text):
            bump("b290_widen_wrong_section"); continue
        if v and eo.alnum(v["old"]) == eo.alnum(o["quote"]) and eo.quote_present(v["new"], text):
            if o.get("quote_original"):          # a relocated quote keeps its first wording, and the wording auditors saw stays too, so an audited record is still found (2025-S752-03)
                o["quote_replaced"] = o["quote"]
            o.setdefault("quote_original", o["quote"])
            o["quote"], o["quote_widened"] = v["new"], True
            bump("b290_quote_widened")


APPLY_AUDIT_1228 = True               # Dec 28 2026 (audit 20261228): New York City behind a population phrase, the mayoral control extension, "deemed timely filed"
NYC_BY_SIZE = r"population\s+of\s+(?:more\s+than\s+)?(?:one\s+million|1,000,000)\b(?!\s+or\s+(?:less|fewer))"
NYC_SCHOOLS_BY_SIZE = re.compile(r"^(?:(?:the\s+chancellor\s+of\s+)?(?:a|an|any|each|the)\s+)?city\s+school\s+district\s+(?:of|in|located\s+in),?\s+a\s+city\s+(?:having|with)\s+a\s+" + NYC_BY_SIZE, re.I)
NYC_BODY_BY_SIZE = re.compile(r"^(?:the\s+(?:governing\s+body|(?:appropriate\s+)?officer,\s+board\s+or\s+agency)\s+of\s+)?(?:a|an|any|each|the)\s+city\s+(?:in\s+this\s+state\s+)?(?:having|with)\s+a\s+" + NYC_BY_SIZE, re.I)
NYC_SOCIAL_SERVICES = re.compile(r"^Local Social Services District With a Population of Five Million Or More$", re.I)
SCA_LAW_TITLE = re.compile(r"new\s+york\s+city\s+school\s+construction\s+authority,\s+board\s+of\s+education,?\s+and\s+community\s+boards", re.I)
DEEMED_TIMELY = re.compile(r"\bshall\s+be\s+deemed\s+(?:as\s+|to\s+be\s+)?timely\s+filed\b", re.I)
NYCPS_FIELDS = dict(agency="NYCPS", agency_full="New York City Public Schools", agency_matched=True, jurisdiction="nyc", agency_org_type="Mayoral Agency", agency_group=None, agency_unit=None)
NYC_FIELDS = dict(agency="New York City", agency_full="New York City", agency_matched=True, jurisdiction="nyc", agency_org_type="local government group", agency_group="New York City", agency_unit=None)


def nyc_by_size(o):
    """The New York City holder behind a description by population or behind the title of chapter 91 of 2002, else None."""
    actor, agency = re.sub(r"\s+", " ", o.get("actor_raw") or "").strip(), o.get("agency") or ""
    if agency == "SCA" and SCA_LAW_TITLE.search(actor):
        return NYCPS_FIELDS          # the extended sections are about the board of education, the chancellor and the community councils
    if agency in ("NYCPS", "New York City"):
        return None
    if NYC_SCHOOLS_BY_SIZE.search(actor):
        return NYCPS_FIELDS
    if NYC_SOCIAL_SERVICES.search(agency) or (agency in ("Unspecified", "Cities") and not o.get("agency_unit") and NYC_BODY_BY_SIZE.search(actor)):
        return NYC_FIELDS
    return None


def post_pass_audit_1228(law, law_d, law_p):
    if not APPLY_AUDIT_1228:
        return
    for o in law_d + law_p:
        f = nyc_by_size(o)
        if f:
            o.update(f, agency_source="nyc_by_size_20261228"); bump("nyc_by_size")
            for k in ("holder_unnamed", "holder_note", "actor_unresolved"):
                o.pop(k, None)
    keep = []
    for o in law_d:
        if DEEMED_TIMELY.search(o.get("quote") or ""):
            o["matter_id"] = law["key"]
            drop(o, "deemed_timely", "says when a paper counts as filed on time and orders no act (criterion 1)"); bump("deemed_timely"); continue
        keep.append(o)
    law_d[:] = keep


APPLY_AUDIT_1229 = True               # Dec 29 2026: a body described by its class ("the governing body of the local government entity") is that local group
LOCAL_CLASS_MODEL = re.compile(r"^(?:local government(?:al)? (?:entit(?:y|ies)|units?)|count(?:y|ies), cit(?:y|ies), towns?,? (?:and|or) villages?|eligible municipalit(?:y|ies))$", re.I)
NOT_LOCAL_HOLDER = re.compile(r"\bpolice|\bpeace officer|\boperator\b|\bretirement\b|\brepresentatives?\b|\blicens", re.I)
CLASS_BODY = re.compile(r"^(?:the )?(?:(?:governing|town|village|county|city) board|board of trustees|board of education and the trustees or sole trustee) of (?:a|an|any|each|every|such) "
                        r"(county, city, town,? or village|county|city|town|village|school district)\b(?! (?:clerk|agency|authority|improvement|health))", re.I)
CLASS_GROUP = {"county": "Counties", "city": "Cities", "town": "Towns", "village": "Villages", "school district": "School districts"}


def local_class_holder(o):
    """The local group behind a holder left Unspecified, or stored as a made-up body named 'the governing board of a village', else None."""
    actor, agency = re.sub(r"\s+", " ", o.get("actor_raw") or "").strip(), o.get("agency") or ""
    if agency == "Unspecified" and LOCAL_CLASS_MODEL.match((o.get("actor_resolved_model") or "").strip()) and not NOT_LOCAL_HOLDER.search(actor):
        return "Municipalities (all)"
    m = CLASS_BODY.match(agency) if o.get("agency_source") == "named_body" and not o.get("agency_unit") else None
    return CLASS_GROUP.get(m.group(1).lower(), "Municipalities (all)") if m else None


DL_ELECTION_YEAR = re.compile(_DL_PREFIX + _DL_MON + r"\s+(" + _DL_DAY + r"),?\s+(?:in|of)\s+(?:the\s+year\s+of\s+)?each\s+(?:general\s+election|year)\b(?!,?\s+(?:beginning|commencing|starting))", re.I)
SETS_A_TIME = re.compile(r"\b(?:set|fixed|established|appointed)\s+by\b[^.;]{0,60}$", re.I)          # "at an hour set by the board on or before May first" dates the setting, not the duty


def yearly_date_left_out(o, base):
    """ISO date of the first yearly day the sentence itself states ('by February first in the year of each general election') when the duty has no deadline, else None."""
    if o.get("deadline_kind") not in (None, "none") or o.get("deadline_date"):
        return None
    q = re.sub(r"\s+", " ", o.get("quote") or "")
    m = DL_ELECTION_YEAR.search(q)
    if not m or SETS_A_TIME.search(q[:m.start()]):
        return None
    try:
        b, mon, day = date.fromisoformat(base), efd.MONTHS[m.group(1).lower()], _dl_day(m.group(2))
        return next(d.isoformat() for d in (date(b.year, mon, day), date(b.year + 1, mon, day)) if d >= b)
    except (TypeError, ValueError):
        return None


AUTHORITY_OFFICER = re.compile(r"^the (?:authority|agency|corporation)['\u2019]s\b.*\bofficer\b", re.I)


def post_pass_audit_1229(law, law_d, law_p):
    if not APPLY_AUDIT_1229:
        return
    bodies = {o["agency"] for o in law_d + law_p if re.fullmatch(r"(?:the )?(?:authority|agency|corporation)", (o.get("actor_raw") or "").strip(), re.I) and o.get("agency") not in LOC_GROUPS_B | {"Unspecified"}}
    body = next((o for o in law_d + law_p if o.get("agency") in bodies and not o.get("agency_unit")), None) if len(bodies) == 1 else None
    for o in law_d + law_p:
        g = local_class_holder(o)
        if g:
            o.update(agency=g, agency_full=g, agency_matched=True, jurisdiction="local", agency_org_type="local government group", agency_group=g, agency_unit=None,
                     agency_source="local_class_20261229"); bump("local_class_holder")
            for k in ("holder_unnamed", "holder_note", "actor_unresolved"):
                o.pop(k, None)
        elif body and o.get("agency") in PLACE_GROUPS and AUTHORITY_OFFICER.match((o.get("actor_raw") or "").strip()):
            o.update({k: body.get(k) for k in RECHECK_AGENCY_KEYS}, agency_unit=None, agency_source="authority_officer_20261229"); bump("authority_officer")
    for o in law_d:
        d = yearly_date_left_out(o, o.get("effective_date") or law.get("enactment_date"))
        if d:
            o.update(deadline_kind="fixed_date", deadline_date=d, recurrence="annual"); bump("yearly_date_left_out")


APPLY_AUDIT_1230N = True              # night 20261230: three rules from the audit
REQUIRED_PARTY = re.compile(r"^\W*(?:the\s+)?(?:[\w-]+\s+){0,3}?(?:commission|commissioner|department|board|office|authority|superintendent)\s+shall\s+(?:also\s+)?require\s+(?:each|every|any|all)\b", re.I)
POWERS_INCLUDE = re.compile(r"\bpowers\b[^.;:]{0,160}\binclude\s*:", re.I)
DRAFT_STEP = re.compile(r"\b(?:hearings?|comments?)\b[^.;]{0,100}\bon\s+(?:the|such|said|any)\s+(?:proposed\s+)?draft\b|\bdraft\b[^.;]{0,120}\b(?:shall\s+be\s+(?:posted|published|made\s+available)|public\s+comment)", re.I)


def required_party(o):
    """'The commission shall require each electric corporation and municipality to file ...' is the commission's duty: the municipality is the party to be required (2025-A11560-08, -14)."""
    return bool(REQUIRED_PARTY.search(o.get("quote") or "") and o.get("agency_org_type") == "local government group")


def powers_item(quote):
    """'The powers of the superintendent include: (1) initiating ...' lists powers, unless the quote also orders something (2013-A7807-05)."""
    return bool(POWERS_INCLUDE.search(quote or "") and not re.search(r"\b(?:shall|must)\b", quote or "", re.I))


def draft_step(o):
    """A hearing or comment period on a draft waits for the draft, so the law's effective date is not its deadline (criterion 5; 2025-A11560-06, 2019-S6599)."""
    return o.get("deadline_kind") == "on_effective_date" and bool(DRAFT_STEP.search(re.sub(r"\s+", " ", o.get("quote") or "")))


def post_pass_audit_1230n(law, law_d, law_p):
    if not APPLY_AUDIT_1230N:
        return
    for lst in (law_d, law_p):
        for o in [o for o in lst if required_party(o)]:
            o["matter_id"] = law["key"]
            drop(o, "required_party", "the sentence orders the State body to require it of this party; the duty is the State body's (criterion 3)"); lst.remove(o); bump("required_party")
    for o in [o for o in law_d if powers_item(o.get("quote"))]:
        o["kind"] = o["kind_rule"] = "power"; o["kind_adjusted"] = "powers_include_lead"; o["deadline_kind"], o["deadline_date"] = "none", None
        law_d.remove(o); law_p.append(o); law_p.sort(key=lambda r: r["obligation_id"]); bump("powers_include_lead")
    for o in law_d:
        if draft_step(o):
            o["deadline_kind"], o["deadline_date"] = "none", None; bump("draft_step_no_deadline")


APPLY_BL1229 = True                   # Dec 29 2026: standing rules from the random audit and the budget-law check (B299, B301, B302, B304, B306)
POLICE_CLASS = re.compile(r"^(?:(?:Appropriate|Any|A|An|The|Such) )?(?:Prosecut(?:orial|ing) Agency|Police and Prosecutorial Agency|Law Enforcement (?:Agency|Authority)(?: Or Agencies)?(?: Having Jurisdiction)?|Police Agency(?: Examining Latent Fingerprints)?|Police Department Or Law Enforcement Agency|Law Enforcement Officer Or Agency|Representative of a Law Enforcement Agency)$", re.I)
LEAD_AGENCY = re.compile(r"^Designated Lead Agency$", re.I)
LOCAL_POLICE = re.compile(r"^Local Law Enforcement Agency$", re.I)
VIOLATIONS_BUREAU = re.compile(r"\b(?:Parking|Traffic|Traffic Camera) Violations? (?:Bureau|Agency)\b", re.I)
SMALL_BUSINESS_DIV = re.compile(r"^Division (?:for|of) Small[- ]Business(?: Services)?$", re.I)
FIRST_MEETING = re.compile(r"\bshall,? at (?:the|its|their) (?:first|initial|organizational)(?: (?:regular|organizational))? meeting\b|\binformation contained in the plan shall be confirmed\b", re.I)
SURCHARGE_LAW_DATE = re.compile(r"^\W*a local law enacted pursuant to the authority of this section shall go into effect on the first day of (?:january|the next succeeding january)\b", re.I)
BOARD_SIZE_ONLY = re.compile(r"^\W*(?:the )?[^.;]{0,90}(?:library|library district) shall be managed,? operated,? and controlled by a board of trustees consisting of [^.;]*(?:members|trustees)\W*$", re.I)          # B302: a composition sentence with no appointer named (Dec 17 2026 ruling)
CLASS_UNIT = re.compile(r"^(?:Current|Such|Any|Each|Said|The) (?:School District|City|County|Town|Village|Municipality)$"
                        r"|^(?:Body |Officer |Superintendent )?(?:No|Designated|Affected|Applicable|Eligible|Their Respective) School District$|^Same (?:Manner|Property) (?:Which|From) School District$"
                        r"|^(?:Director |Of Trustees )?Of Each Participating (?:Public )?Library$|^Participating Libraries and Library$|^Public Library That Is Located in the School District$", re.I)          # second and third lines: night 20270101, 35 records
PAGE_HEADER = re.compile(r"(-)?\s+[SA]\. ?\d+(?:--[A-Za-z])?\s+\d+\s+[AS]\. ?\d+(?:--[A-Za-z])?\s+(?=(\S))")


STATE_ACTOR = re.compile(r"^(?:the )?state(?: of new york)?$", re.I)
STATE_ACTS = re.compile(r"\bthe state(?: of new york)? (?:shall|may|is|has|must|agrees)\b|\b(?:recouped|paid|made|established|collected|conveyance) by the state\b|\bdue to the state from\b", re.I)
FEDERAL_NAME = re.compile(r"\b(?:united states|u\.\s?s\.|federal) (?:department|authority)\b", re.I)
NAMED_BODY = re.compile(r"\b(?:commissioner|department|office of|division|director|governor|authority|board|acting through)\b", re.I)


def _set_local(o, group, unit, source):
    o.update(agency=group, agency_full=group, agency_matched=True, jurisdiction="local", agency_org_type="local government group", agency_group=group, agency_unit=unit, agency_source=source)
    for k in ("holder_unnamed", "holder_note", "actor_unresolved"):
        o.pop(k, None)


def bl1229_holder(o):
    """B299/B304: a phrase for a class of bodies is never a named body. Returns the rule that changed the record, or None."""
    a = o.get("agency") or ""
    if POLICE_CLASS.match(a):          # State and local police alike, so no one body holds it (compare the Dec 24 "a police officer" ruling)
        o.update(agency="Unspecified", agency_full="Unspecified", agency_matched=False, agency_group=None, jurisdiction=None, agency_org_type=None, agency_unit=None, agency_source="police_class_20261229", actor_unresolved=True)
        return "police_class"
    if LEAD_AGENCY.match(a):          # night 20270101: Family Court Act 735 has each county (New York City too) name its probation or social services department the lead agency for diversion
        _set_local(o, "Counties", None, "designated_lead_agency_20270101"); return "designated_lead_agency"
    if LOCAL_POLICE.match(a):
        _set_local(o, "Municipalities (all)", None, "local_police_20261229"); return "local_police"
    if VIOLATIONS_BUREAU.search(a) and o.get("jurisdiction") == "state":          # a local tribunal: "in any city ... required to establish a tribunal"
        names = [n for n in ("Traffic Camera Violations Bureau", "Parking Violations Bureau", "Traffic Violations Bureau") if n.lower() in a.lower()]
        _set_local(o, "Municipalities (all)", names[0] if len(names) == 1 else None, "violations_bureau_20261229"); return "violations_bureau"
    if SMALL_BUSINESS_DIV.match(a) and "ESD" in BY_CANON:
        unit = o.get("agency_unit") or "Division for Small Business"
        o.update(agency="ESD", agency_full="Empire State Development", agency_matched=True, agency_group=None, jurisdiction="state", agency_org_type="public authority", agency_unit=unit, agency_source="esd_small_business_20261229")
        return "esd_small_business"
    if o.get("agency") in LOC_GROUPS_B and CLASS_UNIT.match(o.get("agency_unit") or ""):
        o["agency_unit"] = None; return "class_unit"
    q = re.sub(r"\s+", " ", o.get("quote") or "")
    if (STATE_ACTOR.match((o.get("actor_raw") or "").strip()) and a not in ("State agencies", "Governor") and o.get("jurisdiction") == "state"
            and STATE_ACTS.search(q) and not NAMED_BODY.search(FEDERAL_NAME.sub("", q))):          # B304: "the state shall" with no body named beside it is the State itself [X-09]
        o.update(agency="State agencies", agency_full="State agencies", agency_matched=True, agency_group=None, jurisdiction="state", agency_org_type="state agency group", agency_unit="State of New York", agency_source="the_state_20261229")
        return "the_state_itself"
    return None


NUMBER_WORD = re.compile(r"(?i)\b(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|one|two|three|four|long|short|self|non|full|part|well)$")


def _header_join(q, text):
    """The replacement for one header: a broken word loses its hyphen, a compound ('long- <header> term') keeps it. The law's own text decides, then the first word."""
    def one(m):
        if not m.group(1):
            return " "
        left, right = re.search(r"([A-Za-z]*)$", q[:m.start()]).group(1), re.match(r"[A-Za-z]*", q[m.end():]).group(0)
        if not m.group(2).islower() or not left or not right:
            return "-"
        joined, compound = (re.search(r"(?i)\b" + left + s + right + r"\b", text or "") for s in ("", "-"))
        return "" if joined or not (compound or NUMBER_WORD.search(left)) else "-"
    return one


def strip_page_header(o, text=""):
    """B306: "independently S. 2810--c 43 A. 4010--c verified" holds a bill page header; the words on both sides are joined, a word broken by a hyphen too."""
    q = o.get("quote") or ""
    if not APPLY_BL1229 or not PAGE_HEADER.search(q):
        return False
    new = PAGE_HEADER.sub(_header_join(q, text), q)
    o.setdefault("quote_original", q); o["quote"], o["header_removed"] = new, q; bump("page_header_removed")          # header_removed keeps the wording with the header, which the validator finds in the law
    return True


APPLY_QUOTE_LEAD = True          # Dec 30 2026 (B307): a quote trimmed to 60 words around the new matter can lose "the commissioner may sell"; the law's own words for the act are kept beside it
DEADLINES_JUDGED = deadline_rules.load_judged()
QUOTE_LEAD_FILE = DATA / "quote_leads.json"
QUOTE_LEADS = {}


def add_quote_leads(law, records, text):
    """The quote stays as it is, so nothing that matches on it moves. An entry applies only to the same holder words, quote and summary, and only while its words stand in the law."""
    if not APPLY_QUOTE_LEAD:
        return
    if not QUOTE_LEADS:
        QUOTE_LEADS[None] = None
        for v in json.load(open(QUOTE_LEAD_FILE))["records"] if QUOTE_LEAD_FILE.exists() else []:
            QUOTE_LEADS.setdefault(v["law"], {}).setdefault((_rc_key(v["quote"], v["actor_raw"]), eo.alnum(v["summary"])), []).append(v)
    todo = QUOTE_LEADS.get(law["key"]) or {}
    for o in records:
        o.pop("quote_lead", None); o.pop("quote_lead_place", None)
        same = todo.get((_rc_key(o.get("quote"), o.get("actor_raw")), eo.alnum(o.get("action_summary") or ""))) or []
        # twin sentences in two sections share quote and summary; each keeps its own section's words (2009-S4983-06 and -10)
        same = [x for x in same if x.get("citation") == o.get("citation")] or (same if len({x.get("lead") for x in same}) == 1 else [])
        v = next((x for x in same if x["obligation_id"] == o["obligation_id"]), same[0] if len({x.get("lead") for x in same}) == 1 else None)
        if v and v.get("outside"):          # the act prints only a list item; the sentence that carries the act stands in the existing statute
            o["quote_lead_place"] = "outside"; bump("b307_lead_outside_act")
        elif v and eo.quote_present(v["lead"], text):
            o["quote_lead"] = v["lead"]; bump("b307_quote_lead")
            if v.get("place"):
                o["quote_lead_place"] = v["place"]          # "joined": directly before the quote; "next": directly behind it; "after": later in the section; none: earlier in the section


def post_pass_bl1229(law, law_d, law_p):
    if not APPLY_BL1229:
        return
    for o in law_d + law_p:
        r = bl1229_holder(o)
        if r:
            bump(r)
            o["_holder_moved"] = True
    for lst in (law_d, law_p):          # two classes of police bodies in one sentence ("police agency, prosecutorial agency or other law enforcement agency") are one unnamed holder (2017-A8401)
        key = lambda o: (eo.alnum(o.get("quote") or ""), o.get("agency"), o.get("agency_unit"), eo.alnum(o.get("citation") or ""))
        have, keep = {key(o) for o in lst if not o.get("_holder_moved")}, []
        for o in lst:
            if o.pop("_holder_moved", None):
                if key(o) in have:
                    o["matter_id"] = law["key"]; drop(o, "duplicate_same_holder", "same provision and holder as another record of this law (criterion 9)"); continue
                have.add(key(o))
            keep.append(o)
        lst[:] = keep
    for o in law_d:
        if o.get("deadline_kind") == "on_effective_date" and FIRST_MEETING.search(o.get("quote") or ""):          # tied to an event, not to the effective date (criterion 5)
            o.update(deadline_kind="none", deadline_date=None); bump("event_tied_deadline")
    for lst in (law_d, law_p):
        keep = []
        for o in lst:
            if BOARD_SIZE_ONLY.search(o.get("quote") or ""):
                o["matter_id"] = law["key"]; drop(o, "board_size_only", "says how many trustees a board has and names no one who appoints them (Dec 17 2026 ruling)"); bump("board_size_only"); continue
            if SURCHARGE_LAW_DATE.search(o.get("quote") or "") and any(re.search(r"\bsurcharge\b", k.get("quote") or "", re.I) and not SURCHARGE_LAW_DATE.search(k.get("quote") or "") for k in law_p):
                o["matter_id"] = law["key"]; drop(o, "span_of_stored_power", "states the start and end of the local tax whose power is already stored (criterion 9)"); bump("span_of_stored_power"); continue
            keep.append(o)
        lst[:] = keep


APPLY_SUNSET_KIND = True          # Dec 30 2026: the Oct 19 2026 ruling on every record: an extended expiry date that names no holder is a power (142 were stored as duties, 767 as powers)
SUNSET_THING = re.compile(r"^\s*(?:the\s+|this\s+)?(?:sections?|chapter|act|parts?|subdivisions?|paragraphs?|articles?|titles?)\b", re.I)


def sunset_is_power(o):
    q = o.get("quote") or ""
    return bool(o.get("extends_existing") and re.search(r"\bexpire|\brepealed\b", q, re.I) and not re.search(r"\bnot expire\b", q, re.I)
                and (re.match(r"\s*(?:\u00a7 ?\S+ )?this act shall take effect", q, re.I) or SUNSET_THING.match(o.get("actor_raw") or ""))
                and not re.search(r"moratori|shall not issue", q + " " + (o.get("action_summary") or ""), re.I))


def sunset_kind(law_d, law_p):
    if not APPLY_SUNSET_KIND:
        return
    for o in [o for o in law_d if sunset_is_power(o)]:
        o["kind"] = o["kind_rule"] = "power"; o["kind_adjusted"] = "sunset_extension"; o["deadline_kind"], o["deadline_date"] = "none", None
        law_d.remove(o); law_p.append(o); bump("sunset_extension_power")
    law_p.sort(key=lambda r: r["obligation_id"])


APPLY_SUNSET_SUMMARY = True          # Dec 30 2026: 332 summaries ended in a cut-off copy of the clause ("now running to the date in: This act shall take effect ...")
_SUNSET_END = re.compile(r"(?i)\bexpires?\b|\bexpired\b|\brepealed\b|\bterminates?\b|\buntil\b|effect after")
_SUNSET_OLD = re.compile(r"^Continue the (authority granted|moratorium set) by an earlier chapter, now running to the date in: ")


def sunset_summary(q, what="the authority an earlier law granted"):
    """'Continue the authority an earlier law granted until June 30, 2027.' from the clause that sets the new date. Several dates, or none code can read, give no date."""
    q = re.sub(r"\{\{|\}\}", "", q or "")
    live = re.sub(r"\s+", " ", re.sub(r"\[[^\]]*\]?", " ", q))
    if not _SUNSET_END.search(live) and re.search(r"\[[^\]]*(?:expir|repeal|terminat|in full force and effect for)", q, re.I):
        return "Continue %s with no end date." % what
    found = set()
    for m in _SUNSET_END.finditer(live):
        near = live[m.end():m.end() + 110].split(";")[0]
        ds = deadline_rules.full_dates(near)
        y = re.search(r"(?i)^[^,]{0,45}?\b(\w+(?:-\w+)?) years (?:after|from|thereafter)([^,;]{0,60})", near)
        if y and (not ds or near.find(y.group(1)) < 20):
            found.add(y.group(1).lower() + (" years after it became law" if re.search(r"(?i)\blaw\b", y.group(2)) else " years after it took effect"))
        elif ds:
            found.add(ds[0])
    if len(found) != 1:
        return "Continue %s past the end date first set for it." % what
    x = found.pop()
    if len(x) == 10 and x[4] == "-":
        try:
            d = _dt.date.fromisoformat(x)
        except ValueError:          # "February 30": a drafting error in the law, never a reason to stop the build
            return "Continue %s past the end date first set for it." % what
        return "Continue %s until %s %d, %d." % (what, d.strftime("%B"), d.day, d.year)
    return "Continue %s until %s." % (what, x)


APPLY_SUNSET_SUBJECT = True          # Dec 30 2026 (blind check of the City agency pages): 329 summaries said an earlier law goes on without saying which law
_AMENDS_CLAUSE = re.compile(r"(?i)\b(?:is|are) (?:further )?amended (?:to read|by)\b|\bto read as follows\b")
_EARLIER_LAW = re.compile(r"(?i)\bchapter (?:\d+|[\w -]{3,40}?) of the laws of (?:(\d{4})|((?:nineteen hundred|two thousand)[\w -]*?)),? (.+)")
_LAW_SUBJECT = re.compile(r"(?i)\b(?:relating to|in relation to|authorizing|establishing|creating|providing|enacting|directing|requiring|concerning|granting|permitting) .+")
_LATER_CHANGE = re.compile(r"(?i),? (?:and other laws )?(?:as (?:last |separately |further )?(?:amended|added|extended|proposed|renumbered)|is amended|are amended|which) .*$|,? (?:such section )?having been .*$")


def sunset_subject(o, text):
    """'the 2010 law relating to liquidator's permits' for the clause that moves an end date: the sentence before the clause names the law it belongs to
    ('Section 5 of chapter 396 of the laws of 2010 amending ... relating to ..., as amended by ..., is amended to read as follows:'). None when the same
    clause is printed under two laws and the citation does not say which, or when no earlier law is named."""
    live = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", text or ""))
    want = eo.alnum(re.sub(r"\[[^\]]*\]?", " ", re.sub(r"\{\{|\}\}", "", o.get("quote") or "")))[:110]
    if len(want) < 40:
        return None
    kept, at, inside = [], [], 0          # the letters of the law as amended, each with its place in the text
    for i, c in enumerate(live):
        if c == "[":
            inside += 1
        elif c == "]":
            inside = max(0, inside - 1)
        elif c.isalnum() and not inside:
            kept.append(c.lower()); at.append(i)
    kept, found, p = "".join(kept), {}, 0
    while True:
        p = kept.find(want, p)
        if p < 0:
            break
        here = at[p]; p += 1
        ends = [m for m in _AMENDS_CLAUSE.finditer(live, max(0, here - 9000), here)]
        if not ends:
            found[None] = None; continue
        e = ends[-1].start()
        clause = live[max(0, live.rfind("\u00a7 ", 0, e), live.rfind("Section 1.", 0, e)):e]
        m = _EARLIER_LAW.search(clause) if len(clause) < 1500 else None
        title = _LAW_SUBJECT.search(_LATER_CHANGE.sub("", m.group(3))) if m else None
        chapter = re.search(r"(?i)chapter (\d+) of the laws of (\d{4})", clause)
        found[chapter.groups() if chapter else None] = (m, title)
    if len(found) > 1:
        named = re.search(r"(?i)chapter (\d+) of the laws of (\d{4})", o.get("citation") or "")
        found = {k: v for k, v in found.items() if named and k == named.groups()}
    if len(found) != 1 or not list(found.values())[0] or not all(list(found.values())[0]):
        return None
    m, title = list(found.values())[0]
    year = m.group(1) or (str(deadline_rules.year_words(m.group(2))) if hasattr(deadline_rules, "year_words") else None)
    words = title.group(0).strip(" ,;.").split()
    if not year:
        return None
    if len(words) > 30:          # a long title is cut where a clause ends
        cut = max([i for i in range(8, 30) if words[i - 1].endswith((",", ";"))] or [0])
        if not cut:
            return None
        words = words[:cut]
    return "the %s law %s" % (year, re.sub(r"^In relation", "in relation", " ".join(words).strip(" ,;")))


def sunset_summaries(records, text=""):
    for o in records if APPLY_SUNSET_SUMMARY else ():
        m = _SUNSET_OLD.match(o.get("action_summary") or "")
        if m:
            what = "the authority an earlier law granted" if m.group(1).startswith("auth") else "the moratorium an earlier law set"
            o["action_summary"] = sunset_summary(o.get("quote"), what)
            bump("sunset_summary")
            subject = sunset_subject(o, text) if APPLY_SUNSET_SUBJECT else None
            if subject:          # 'Continue until June 30, 2027 the 2010 law relating to ...'
                o["action_summary"] = re.sub(r"^Continue %s (.*)\.$" % what, lambda x: "Continue %s %s." % ((x.group(1), subject) if x.group(1).startswith("until ") else (subject, x.group(1))), o["action_summary"])
                bump("sunset_subject")


APPLY_BENEFIT_NO_PAYER = True         # Dec 27 2026 (Tal, X-19): a benefit that "shall be escalated" and names no payer is an amount, not a duty
BENEFIT_ESCALATED = re.compile(r"\bshall be escalated by adding\b", re.I)
BENEFIT_PAYER = re.compile(r"\bshall be paid by\b|\b(?:comptroller|city|county|town|village|system|fund) shall (?:pay|escalate|increase)\b", re.I)


def benefit_increase_no_payer(law, law_d):
    if not APPLY_BENEFIT_NO_PAYER:
        return
    keep = []
    for o in law_d:
        q = re.sub(r"\s+", " ", o.get("quote") or "")
        if BENEFIT_ESCALATED.search(q) and not BENEFIT_PAYER.search(q):
            o["matter_id"] = law["key"]
            drop(o, "benefit_increase_no_payer", "sets how much a benefit rises and names no public body that pays it (X-19)"); bump("benefit_increase_no_payer"); continue
        keep.append(o)
    law_d[:] = keep


def post_pass_backlog1225(law, law_d, law_p):
    """Two standing rules from the Dec 25 2026 backlog reading. The notice rule needs the law's own record for sending the notice, so a law never loses its only one."""
    if APPLY_NOTICE_CONTENTS and any(NOTICE_SENT.search(o.get("quote") or "") and not NOTICE_CONTENTS.search(o.get("quote") or "") for o in law_d):
        keep = []
        for o in law_d:
            if NOTICE_CONTENTS.search(o.get("quote") or ""):
                o["matter_id"] = law["key"]; drop(o, "notice_contents", "contents of the notice of liability, part of the duty to send it (Dec 1 ruling 5, Dec 14 2026)"); bump("notice_contents"); continue
            keep.append(o)
        law_d[:] = keep
    if APPLY_LOCAL_BODIES:
        for o in law_d + law_p:
            h = local_bodies(o)
            if h:
                bump(h)
    if APPLY_MENTAL_HEALTH_BONDS:
        for o in law_d + law_p:
            if o.get("agency") in ("State agencies", "State authorities") and MENTAL_HEALTH_BONDS.search(o.get("quote") or ""):
                o.update({"agency": MCFFA, "agency_full": MCFFA, "agency_matched": True, "agency_group": None, "jurisdiction": "state", "agency_org_type": "named body"}); bump("mental_health_bonds")


APPLY_LOCAL_BODIES = True             # Dec 25 2026 (B147, B285): a public body whose name holds a place name is its own agency, never the place
PLACE_GROUPS = {"Municipalities (all)", "Counties", "Cities", "Towns", "Villages"}
ELECTION_BOARDS = re.compile(r"(?i)^(?:(?:the|a|an|any|each|every|all|such)\s+)?(?:(?:local|county or city|county and city)\s+boards?\s+of\s+elections?$|polling\s+place\s+coordinator\b.*\binspectors?\s+of\s+election$)")
UNIT_IS_BODY = re.compile(r"^(?:(?:City|Town|Village|County) of |[A-Z]\w+ Community )[\w .'-]*(?:Parking Authority|Housing Authority|Water Authority|Sewer Authority|Industrial Development Agency|Civil Service Commission|Public Library)$")
NOT_THE_BODY = re.compile(r"\b(?:mayor|entity|yjsc|council|clerk|treasurer)\b", re.I)
JUNK_UNIT = re.compile(r"^(?:City|Town|Village|County) of (?:One Million|Its|Which|Such|This|Any)\b|\bServing As\b", re.I)
MILLION_CITY = re.compile(r"\b(?:a|any|such|each) city (?:of|having a population of|with a population of) one million\b", re.I)
DISTRICT_ATTORNEY = re.compile(r"^(?:(?:a|an|the|any|every|each|such) )?(?:county )?district attorney(?:s|'s|s')?(?: offices?)?(?: of (?:a|any|each|every|the|such) county)?(?: of a county located in .*)?$", re.I)
TAX_LAW = re.compile(r"^Tax Law\b")
TAX_ACTOR = re.compile(r"^(?:(?:the|such) )?(?:(?:officers and employees|any officer or employee) of the department|(?:commissioner|department|tax department|commission of taxation and finance|commissioner of taxation and finance)(?:,? (?:or|and) (?:the |their )?(?:commissioner's |commissioner’s )?(?:(?:duly )?(?:authorized )?(?:representatives?|designees?)|department))?)$", re.I)
DA_LABELS = {"District Attorneys' Offices", "District Attorney", "County District Attorneys", "District Attorney's Office"}
LOCAL_AUTHORITY = re.compile(r"^(?:South Nassau Water Authority|Water Authority of .*|Syracuse Regional Airport Authority|(?:Middletown|Yonkers|Albany|Troy|Auburn|Village of|Town of|City of|County of|Montgomery, Otsego|[A-Z]\w+ County)\b.*(?:Parking|Water|Sewer|Housing|Solid Waste|Industrial Development|Urban Renewal)\b.*(?:Authority|Agency)|Buffalo Sewer Authority|Nassau Health Care Corporation|Erie County Medical Center Corporation|Yonkers Joint Schools Construction Board|Traffic and Parking Violations Agency)$")


def local_bodies(o):
    """Names of local public bodies. Returns the name of the rule that changed the record, or None."""
    unit, agency, actor = (o.get("agency_unit") or "").strip(), o.get("agency"), o.get("actor_raw") or ""
    hit = None
    if agency in ("Unspecified", "Local Board of Elections") and ELECTION_BOARDS.search(re.sub(r"\s+", " ", actor.strip())):          # Dec 27 2026: 'the local board of elections' was filed as a State body
        for k in ("holder_unnamed", "holder_note", "actor_unresolved"):
            o.pop(k, None)
        o.update({"agency": "Boards of elections", "agency_full": "Boards of elections", "agency_unit": None, "agency_matched": True, "agency_group": "Boards of elections",
                  "jurisdiction": "local", "agency_org_type": "local government group"})
        return "local_election_boards"
    if agency in DA_LABELS or (agency in PLACE_GROUPS and DISTRICT_ATTORNEY.search(actor.strip())):
        o.update({"agency": "District Attorneys", "agency_full": "District Attorneys", "agency_matched": True, "agency_group": None, "jurisdiction": "local", "agency_org_type": "named body"})
        if agency in PLACE_GROUPS:
            o["agency_unit"] = None
        hit = "district_attorneys"
    elif agency in PLACE_GROUPS and UNIT_IS_BODY.search(unit) and not NOT_THE_BODY.search(actor):
        o.update({"agency": unit, "agency_full": unit, "agency_unit": None, "agency_matched": True, "agency_group": None, "jurisdiction": "local",
                  "agency_org_type": "public authority" if unit.endswith("Authority") else "named body"})
        hit = "unit_is_body"
    elif agency in PLACE_GROUPS and TAX_LAW.search(o.get("citation") or "") and TAX_ACTOR.search(actor.strip()):
        o.update({"agency": "DTF", "agency_full": "Department of Taxation and Finance", "agency_unit": None, "agency_matched": True, "agency_group": None, "jurisdiction": "state", "agency_org_type": "department"})
        hit = "tax_department"
    elif agency == "Cities" and MILLION_CITY.search(actor) and not re.search(r"\b(?:outside|other than|except)\b", actor, re.I):
        o.update({"agency": "New York City", "agency_full": "New York City", "agency_unit": None, "agency_matched": True, "agency_group": None, "jurisdiction": "nyc", "agency_org_type": "local government group"})
        hit = "million_city"
    if o.get("agency_unit") and (JUNK_UNIT.search(o["agency_unit"]) or (o["agency_unit"].count(";") >= 4 and o.get("agency") in PLACE_GROUPS)):
        o["agency_unit"] = None; hit = hit or "junk_unit"
    if o.get("jurisdiction") == "state" and LOCAL_AUTHORITY.search(o.get("agency") or ""):
        o["jurisdiction"] = "local"; hit = hit or "local_jurisdiction"
    if o.get("agency") == "New York City Transit Authority" and o.get("jurisdiction") == "local":
        o["jurisdiction"] = "nyc"; hit = hit or "local_jurisdiction"
    return hit


APPLY_JUDGED_RESTORES = True          # Dec 25 2026: data/judged_restores.json, records a rule had left out that two blind readers called real
JUDGED_RESTORES = [None]


def _free_number(key, stored):
    ids = {r["obligation_id"] for r in stored} | {d["obligation_id"] for d in DROPPED if d.get("matter_id") == key and d.get("obligation_id")}
    return "%s-%02d" % (key, max(int(i.rsplit("-", 1)[1]) for i in ids) + 1)


def judged_restores(law, law_d, law_p, table=None):
    """Put back each finished record the file lists for this law, unless the law already stores its sentence for that body. The number it had is kept when free."""
    if not APPLY_JUDGED_RESTORES:
        return 0
    if table is None:
        if JUDGED_RESTORES[0] is None:
            f = DATA / "judged_restores.json"
            JUDGED_RESTORES[0] = json.load(open(f))["laws"] if f.exists() else {}
        table = JUDGED_RESTORES[0]
    n = 0
    for rec in table.get(law["key"]) or []:
        q = eo.alnum(rec["quote"])
        # Dec 30 2026: "own_provision" marks a sentence the law prints again in another provision; only a record of that same provision blocks it
        if any(eo.alnum(o.get("quote") or "") == q and o.get("agency") == rec.get("agency") and (not rec.get("own_provision") or o.get("citation") == rec.get("citation")) for o in law_d + law_p):
            continue
        o = json.loads(json.dumps(rec))
        used = {r["obligation_id"] for r in law_d + law_p}
        mine = [d for d in DROPPED if d.get("matter_id") == law["key"] and d.get("obligation_id") == o["obligation_id"] and eo.alnum(d.get("quote") or "") == q]
        if o["obligation_id"] in used:
            o["obligation_id"] = _free_number(law["key"], law_d + law_p)
        for e in mine:
            DROPPED.remove(e)
        # B287 (Dec 25 2026): a left-out record with another sentence that holds this number stays on the list under a free one, never erased
        for e in [d for d in DROPPED if d.get("matter_id") == law["key"] and d.get("obligation_id") == o["obligation_id"]]:
            e["obligation_id"] = _free_number(law["key"], law_d + law_p + [o]); bump("judged_restore_renumbered_drop")
        o["restored_by"] = "two_blind_readers"
        (law_p if o["kind"] == "power" else law_d).append(o); n += 1; bump("judged_restore")
    if n:
        for lst in (law_d, law_p):
            lst.sort(key=lambda r: r["obligation_id"])
    return n


APPLY_AMENDED_ACT_DATE = True       # Dec 30 2026: "the effective date of this act" inside an earlier act that the law rewrites counts from that act's own date
_ACT_LEAD = re.compile(r"(?i)(?:^|\s)(?:section|\u00a7) \d+(?:-[a-z])?\. (?=[A-Z])")
_ACT_AMENDED = re.compile(r"(?i)^(?:section|\u00a7) \d+(?:-[a-z])?\. (?:(?:sections?|subdivisions?|(?:sub)?paragraphs?|clauses?|items?|(?:sub)?parts?|titles?|the|\u00a7+)\s.{0,300}?|a )?\bchapter\b.{0,20}\bof the laws of\b.{0,900}?\b(?:amended|added)\b.{0,120}?to read as follows")


def amended_act_start(o, text, eff):
    """The date an earlier act took effect when the record's sentence stands in that act's own text as this law rewrites it, else None."""
    if eff.get("rule") != "same_as_chapter" or not eff.get("retroactive_to") or not text:
        return None
    p = locate(o.get("quote") or "", text)
    if p is None:
        return None
    before = _mask_deleted(text[:p])
    for m in reversed(list(re.finditer(r"to read as follows", before))):
        start = [k.start() for k in _ACT_LEAD.finditer(before, 0, m.start())]
        lead = re.sub(r"\s+", " ", re.sub(r"\{\{|\}\}", "", before[start[-1]:m.end()])).strip() if start else ""
        if not _ACT_AMENDED.match(lead):
            return None
        # the rewritten act's own section numbers may follow; this law's next section ends the rewritten text
        named = re.match(r"(?i)(?:section|\u00a7) (\d+)\. (?:sections?|\u00a7+) ([\d, and]+?)(?: of|,? as)\b", lead)
        left = [int(n) for n in re.findall(r"\d+", named[2])] if named else []
        left += [int(n) for x in re.findall(r"new sections? (\d+(?:-[a-z])?(?:(?:,? and |, )\d+(?:-[a-z])?)*)", lead) for n in re.findall(r"\d+", x)]
        own = int(re.match(r"(?i)(?:section|\u00a7) (\d+)", lead)[1]) + 1
        span = re.match(r"(?i)(?:section|\u00a7) \d+\. (?:sections|\u00a7+) (\d+) (?:through|to) (\d+)\b", lead)
        left += list(range(int(span[1]), int(span[2]) + 1)) if span else []
        # an act, or a part or title of one, rewritten whole prints its own numbers throughout; a section, subdivision or paragraph does not
        whole = not left and bool(re.match(r"(?i)(?:section|\u00a7) \d+(?:-[a-z])?\. (?:a )?(?:chapter|(?:sub)?parts?|titles?)\b", lead))
        rest = text[m.end():]
        rest = rest[:(re.search(r"to read as follows", rest) or re.search(r"$", rest)).start()] if whole else rest[:p + 2 - m.end()]
        heads = [(k.start(), int(k[1]), k[2]) for k in re.finditer(r"(?:^|\s)(?:\{\{)?(?:Section|\u00a7) (\d+)(-[a-z])?\. (?=[A-Z(])", rest)]
        if whole:          # the act's own numbers run up from 1; this law's next section is where they start over, or the first one numbered after the lead
            again = [at for j, (at, n, _) in enumerate(heads) if n == own and j and n <= heads[j - 1][1]] or [at for at, n, _ in heads if n == own]
            if again and m.end() + again[0] < p + 2:
                return None
        else:
            for _, n, letter in heads:
                if n in left and not letter:
                    left.remove(n)
                elif n == own or letter and n == own - 1:
                    return None
        return eff["retroactive_to"]
    return None


def amended_act_dates(records, text, eff):
    if not APPLY_AMENDED_ACT_DATE:
        return
    for o in records:
        words = o.get("deadline_text") or o.get("quote") or ""
        if o.get("recheck_fix") or o.get("deadline_kind") != "days_after_effective" or not re.search(r"(?i)effective date of this (?:act|chapter)", words):
            continue
        start = amended_act_start(o, text, eff)
        got = start and period_deadline(re.sub(r"(?i)\b(?:no|not) (?:later|more) than\b", "within", words), start, None)
        if got:
            d = got[0] if got[0] >= (o.get("enactment_date") or "")[:10] else None      # a date that had passed when the law was signed is not shown
            if d != o.get("deadline_date"):
                o["deadline_date"], o["deadline_fix"] = d, "amended_act"; bump("amended_act_date")


def settle_restores(law, law_d, law_p, text):
    """After judged_restores: a marked restore whose sentence is then stored for that body more often than the law prints it goes out again (the provision was
    already there under another way of citing it), and every restore takes the effective date the parser gives its section now, not the one it was saved with."""
    eff = EFFECTIVE.get(law["key"]) or {}
    for lst in (law_d, law_p):
        for o in [r for r in lst if r.get("restored_by") == "two_blind_readers"]:
            if o.pop("own_provision", None) and text:
                q = eo.alnum(re.sub(r"\{\{|\}\}", "", o.get("quote") or ""))
                same = [r for r in lst if (r.get("agency"), r.get("agency_unit")) == (o.get("agency"), o.get("agency_unit")) and eo.alnum(re.sub(r"\{\{|\}\}", "", r.get("quote") or "")) == q]
                printed = _flat_index(text)[0].count(q)
                if printed and len(same) > printed:
                    lst.remove(o); bump("judged_restore_already_stored"); continue
            if not eff.get("effective_date"):
                continue
            d, src = section_effective(o, text, eff)
            if d and d != o.get("effective_date"):
                if o.get("deadline_kind") == "on_effective_date" and o.get("deadline_date") == o.get("effective_date"):
                    o["deadline_date"] = d
                o["effective_date"], o["effective_rule"] = d, eff.get("rule") if src == "law" else "section_" + src
                bump("judged_restore_date")


def post_pass_n1225(law_d, law_p, text):
    if not APPLY_N1225:
        return
    for o in list(law_d):
        if o.get("recheck_fix"):
            continue
        if event_clock_only(o) or event_before(o) or o.get("deadline_kind") == "days_after_other":          # night 20270102: criterion 5, a clock that runs from an event has no deadline of its own
            o["deadline_kind"], o["deadline_date"] = "none", None; bump("n1225_event_clock_none")
        if phl207_topic(o, text):
            o["kind"] = o["kind_rule"] = "power"; o["kind_adjusted"] = "phl207_lead"; o["deadline_kind"], o["deadline_date"] = "none", None
            law_d.remove(o); law_p.append(o); bump("n1225_phl207_power")
    law_p.sort(key=lambda r: r["obligation_id"])


def post_pass_long1224(law_d, law_p):
    if not APPLY_LONG1224:
        return
    for o in list(law_p):
        if not o.get("recheck_fix") and prohibition_only(o.get("quote")):
            o["kind"] = o["kind_rule"] = "duty"; o["kind_adjusted"] = "prohibition"
            law_p.remove(o); law_d.append(o); bump("long1224_prohibition_duty")
    law_d.sort(key=lambda r: r["obligation_id"])
    for o in law_d:
        if not o.get("recheck_fix") and start_date_only(o):
            o["deadline_kind"], o["deadline_date"] = "none", None; bump("long1224_start_date_not_deadline")


APPLY_LISTLEAD = True          # Dec 25 2026 (B74): an item with no verb of its own takes the label of the lead its list opens with
LL_GRANT = re.compile(r"\bmay\b(?! only\b)|\b(?:shall )?(?:has|have) the (?:power|authority) to\b|\b(?:is|are|be) (?:hereby )?(?:authorized|empowered) to\b", re.I)
LL_MIXED = re.compile(r"\bdut(?:y|ies)\b|\bresponsib|\bdirected\b|\brequired\b|\bmust\b|\bmay (?:only|not)\b|\bshall\b(?! have the (?:power|authority)| be (?:authorized|empowered))", re.I)
LL_OWN = re.compile(r"\b(?:shall|must|may|authori[sz]ed to|empowered to|required to|power|authority)\b", re.I)
LL_LABEL = re.compile(r"(?:^|\s)\(?([A-Za-z]{1,5}|\d{1,2})[.)]\s*$")


def _ll_clean(s):
    return " ".join(re.sub(r"\{\{|\}\}", "", re.sub(r"(?<!\{)\[[^\]]*\]", " ", s)).split())


def list_opening_lead(quote, text):
    """(lead sentence, True when the item is the list's first) for a quote that starts right after an item label, else (None, False)."""
    i = text.find(quote[:50])
    if i < 0 or text.find(quote[:50], i + 1) >= 0:
        return None, False
    lab = LL_LABEL.search(_ll_clean(text[max(0, i - 60):i]))
    if not lab:
        return None, False
    lb = lab.group(1).lower()
    pre = _ll_clean(text[max(0, i - 9000):i])
    head = pre[:LL_LABEL.search(pre).start()].rstrip() if LL_LABEL.search(pre) else ""
    if head.endswith(":"):
        return re.split(r"(?<=[.;])\s", head)[-1], True
    if lb.isdigit():
        firsts = {"1"}
    elif lb in ("i", "v", "x"):
        firsts = {"a", "i"}
    else:
        firsts = {"i"} if re.fullmatch("[ivx]+", lb) else {"a"}
    opens = [m for m in re.finditer(r":\s*\(?([A-Za-z]|\d)[.)]\s", pre) if m.group(1).lower() in firsts]
    if not opens or re.search(r"§\s*\d", pre[opens[-1].end():]):
        return None, False
    return re.split(r"(?<=[.;])\s", pre[:opens[-1].start() + 1])[-1], False


def list_lead_label(o, kind, text):
    """'power' or 'duty' when the list's lead contradicts the stored label, else None. Past the first item the model's own label must agree with the lead."""
    q = " ".join((o.get("quote") or "").split())
    if o.get("recheck_fix") or LL_OWN.search(q[:60]):
        return None
    lead, first = list_opening_lead(o.get("quote") or "", text)
    if not lead or (not first and o.get("kind_model") in (None, kind)):
        return None
    if kind == "duty" and LL_GRANT.search(lead[-160:]) and not LL_MIXED.search(lead) and not re.search(r"\b(?:shall|must)\b", q, re.I):
        return "power"
    if kind == "power" and re.search(r"\b(?:shall|must)\s*:$", lead, re.I) and not LL_GRANT.search(lead) and not (re.match(r"\W*(?:an?|the|any|each|such|no|if|when)\b", q, re.I) and re.search(r"\bmay\b", q, re.I)):
        return "duty"
    return None


def post_pass_list_lead(law_d, law_p, text):
    if not APPLY_LISTLEAD:
        return
    moves = [(o, "power") for o in law_d if list_lead_label(o, "duty", text) == "power"] + [(o, "duty") for o in law_p if list_lead_label(o, "power", text) == "duty"]
    for o, k in moves:
        (law_d if k == "power" else law_p).remove(o); (law_p if k == "power" else law_d).append(o)
        o["kind"] = o["kind_rule"] = k; o["kind_adjusted"] = "list_lead"; bump("list_lead_" + k)
        if k == "power":
            o["deadline_kind"], o["deadline_date"] = "none", None
    if moves:
        law_d.sort(key=lambda r: r["obligation_id"]); law_p.sort(key=lambda r: r["obligation_id"])


def post_pass_x18_x19(law, law_d, law_p, text):
    order = [o for o in law_d if APPLY_X18 and X18_CONTENTS.match(re.sub(r"\s+", " ", o.get("quote") or "").strip())]
    tn = _hv_norm(re.sub(r"(?<!\{)\[[^\]]*\]", " ", text or "")) if order else ""
    gone = {id(o): p for o, p in ((o, x18_order_parent(o, law_d + law_p, tn)) for o in order) if p is not None}
    keep = []
    for o in law_d:
        if id(o) in gone:
            o["matter_id"] = law["key"]; drop(o, "order_contents", "what the order must contain belongs to making it, stored as %s (X-18)" % gone[id(o)].get("obligation_id")); bump("x18_order_contents")
        elif APPLY_X19 and x19_formula(o):
            o["matter_id"] = law["key"]; drop(o, "amount_formula", "a sentence that only sets how an amount is figured is not a record (X-19)"); bump("x19_amount_formula")
        else:
            keep.append(o)
    law_d[:] = keep


def n1224_named_body(o):
    """(agency, full name, type, jurisdiction) when the reader named one of these bodies and the stored holder is the known wrong one; else None."""
    for rx, wrong, right in N1224_BODIES:
        if rx.search(o.get("actor_resolved_model") or "") and o.get("agency") != right[0] and wrong in (o.get("agency"), o.get("agency_source")):
            return right
    return None


def n1224_contents_parent(o, law_d, text_n):
    """The stored duty of the same body, at most 1,500 characters earlier in the law, that makes the thing whose contents o lists; else None."""
    q = re.sub(r"\s+", " ", o.get("quote") or "").strip()
    m = N1224_CONTENTS.match(q)
    if not m or o.get("extends_existing") or o.get("restored_by"):
        return None
    at = text_n.rfind(_hv_norm(q)[:60])
    makes = re.compile(N1224_MAKE + re.escape(m.group("n").lower().rstrip("s")[:6]), re.I)
    for p in law_d:
        pq = re.sub(r"\s+", " ", p.get("quote") or "").strip()
        if p is o or p.get("agency") != o.get("agency") or N1224_CONTENTS.match(pq) or not makes.search(pq):
            continue
        b = text_n.rfind(_hv_norm(pq)[:60])
        if b >= 0 and 0 < at - b <= 1500:
            return p
    return None


def post_pass_n1224(law, law_d, law_p, text):
    """N1224_1 to N1224_4, last in the ingest."""
    if APPLY_N1224_1 and any(N1224_CONTENTS.match(re.sub(r"\s+", " ", o.get("quote") or "").strip()) for o in law_d):
        tn = _hv_norm(re.sub(r"(?<!\{)\[[^\]]*\]", " ", text or ""))
        gone = {id(o): p for o, p in ((o, n1224_contents_parent(o, law_d, tn)) for o in law_d) if p is not None and (law["key"], _hv_norm(o.get("quote"))[:80]) not in N1224_KEEP}
        for o in law_d:
            if id(o) in gone:
                o["matter_id"] = law["key"]
                drop(o, "contents_of_stored_duty", "what the %s must contain belongs to the duty to make it, stored as %s (X-02)" % (N1224_CONTENTS.match(re.sub(r"\s+", " ", o["quote"]).strip()).group("n").lower(), gone[id(o)].get("obligation_id"))); bump("n1224_1_contents")
        law_d[:] = [o for o in law_d if id(o) not in gone]
    signed = str(law.get("enactment_date") or "")[:10]
    keep = []
    for o in law_d:
        if APPLY_N1224_4 and N1224_NAMED.search(re.sub(r"\s+", " ", o.get("quote") or "")) and not N1224_ACTS.search(o.get("quote") or ""):
            o["matter_id"] = law["key"]
            drop(o, "naming_clause", "a clause that names a road, bridge or place requires nothing of a body (X-08)"); bump("n1224_4_naming_clause"); continue
        if APPLY_N1224_7 and N1224_DRAFTING.search(o.get("quote") or ""):
            o["matter_id"] = law["key"]
            drop(o, "drafting_notice", "an instruction to the bill drafters on wording this act, not a duty under the law"); bump("n1224_7_drafting_notice"); continue
        if APPLY_N1224_2 and o.get("deadline_kind") == "on_effective_date" and o.get("deadline_date") and signed and str(o["deadline_date"])[:10] < signed:
            o["deadline_date"] = None; o["deadline_fix"] = "n1224_retroactive"; bump("n1224_2_retroactive_date")
        keep.append(o)
    law_d[:] = keep
    for o in law_d + law_p:
        if APPLY_N1224_3 and o.get("agency") == "Municipalities (all)" and N1224_POLICE.match((o.get("actor_raw") or "").strip()):
            o.update({"agency": "Unspecified", "agency_full": "Unspecified", "agency_matched": False, "agency_group": None, "agency_org_type": None, "agency_unit": None, "dup_fix": "N1224_3"}); bump("n1224_3_police")
        body = APPLY_N1224_5 and n1224_named_body(o)
        if body:
            o.update(dict(zip(("agency", "agency_full", "agency_org_type", "jurisdiction"), body), agency_matched=True, agency_group=None, agency_unit=None, dup_fix="N1224_5")); bump("n1224_5_named_body")
        if APPLY_N1224_6 and o.get("deadline_kind") == "on_effective_date" and o.get("recurrence") == "ongoing" and N1224_RESPONSIBLE.search(o.get("quote") or ""):
            o.update({"deadline_kind": "none", "deadline_date": None, "deadline_fix": "n1224_responsible"}); bump("n1224_6_responsible")


# a blind audit called these contents clauses real records before X-02 was widened: they stay until a second look
N1224_KEEP = {("2023-A2852", _hv_norm("The website shall contain a privacy policy that is prominently posted and written in plain language that informs")[:80]),
              ("2025-S8150", _hv_norm("The program shall include the following elements: (a) public service announcements;")[:80])}


def main():
    global EFFECTIVE, EXTRACTED, PACKETS_ROOT
    ap = argparse.ArgumentParser()
    ap.add_argument("--emit-packets", metavar="DIR")
    ap.add_argument("--ingest", metavar="DIR")
    ap.add_argument("--api", action="store_true", help="call the Anthropic API (billed): needs --canary N, --batch or --resume")
    ap.add_argument("--batch", action="store_true", help="with --api: submit the unanswered laws as Message Batches")
    ap.add_argument("--resume", action="store_true", help="with --api: collect pending batches only")
    ap.add_argument("--reask", action="store_true", help="with --api: re-send only the laws in data/reask.json with the added instruction")
    ap.add_argument("--canary", type=int, metavar="N", help="with --api: N real laws synchronously, usage and cost projection")
    ap.add_argument("--keys", metavar="FILE", help="with --api: send only these law keys (a JSON list); Nov 12 2026, so a runner without the local answer cache cannot resend answered laws")
    ap.add_argument("--max-usd", type=float, metavar="X", help="with --api --batch: refuse to submit when the projected cost exceeds X dollars")
    ap.add_argument("--session", type=int, action="append", help="restrict to a session (repeatable); default all nine")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--pilot-only", action="store_true", help="restrict to the 52 audited pilot laws (data/bills.json signed)")
    ap.add_argument("--per-session", action="store_true", help="write data/duties/{Y}.json, data/powers/{Y}.json instead of single files")
    ap.add_argument("--prompt-version", type=int, choices=(1, 2), default=2, help="2 (default): add prompt_v2_rules.txt and the optional excluded_sentences field; 1: the old production prompt")
    ap.add_argument("--regen-packets", metavar="DIR", help="rewrite the unanswered laws' packets under DIR/{Y}/ with the version-2 head (answered laws untouched)")
    ap.add_argument("--fix-footers", metavar="DIR", help="rewrite ONLY the footer path of the unanswered packets under DIR/{Y}/ to the absolute results path (answered packets untouched)")
    ap.add_argument("--laws", metavar="FILE", help="with --emit-packets: JSON with a \"laws\" list of keys; packets go to DIR/{Y}/{LAW}.txt with chunk lists in DIR/chunks/")
    ap.add_argument("--data-dir", metavar="DIR", help="with --ingest: write every output file (data files and the extracted cache) under DIR with the same layout; inputs are still read from data/")
    a = ap.parse_args()
    if a.fix_footers:
        for y, (n, m) in fix_footers(a.fix_footers).items():
            print("%s footers rewritten %d left as is %d" % (y, n, m))
        return
    if a.regen_packets:
        for y, (n, m) in regen_unanswered_packets(a.regen_packets).items():
            print("%s regenerated %d left as is %d" % (y, n, m))
        return
    full = bool(a.api or a.per_session or a.session)
    sessions = (a.session or PILOT_SESSIONS) if full else None
    pilot_keys = None
    if a.laws:
        if not a.emit_packets:
            sys.exit("--laws needs --emit-packets")
        lj = json.load(open(a.laws))["laws"]
        pilot_keys = sorted(lj)
        sessions = sorted({int(k.split("-")[0]) for k in pilot_keys})
        todo, deferred = load_todo(sessions)
        todo = [(l, t) for l, t in todo if l["key"] in set(pilot_keys)]
        n, lists, nbytes, skipped = emit_pilot_packets(a.emit_packets, todo, pilot_keys, a.prompt_version)
        print("packets written %d of %d listed laws (prompt version %d), %d bytes; chunk lists %d" % (n, len(pilot_keys), a.prompt_version, nbytes, len(lists)))
        for l in lists:
            print("  " + l)
        for k, why in sorted(skipped.items()):
            print("skipped %s: %s" % (k, why))
        return
    out = Path(a.data_dir) if a.data_dir else DATA
    if a.data_dir:
        EXTRACTED = out / "cache" / "extracted"
    schema = SCHEMA if a.prompt_version == 1 else SCHEMA_V2
    if a.ingest:
        PACKETS_ROOT = Path(a.ingest).resolve().parent           # packets/{Y} -> packets/: where the long laws' windowed answers are looked up
    todo, deferred = load_todo(sessions)
    if a.pilot_only:
        pb = json.load(open(DATA / "bills.json"))
        pb = pb.get("bills", pb) if isinstance(pb, dict) else pb
        keys = {"%d-%s" % (b["session"], b["print_no"]) for b in pb if b.get("signed")}
        keys |= {"%d-%s" % (b["session"], b.get("base_print_no") or b["print_no"]) for b in pb if b.get("signed")}
        todo = [(l, t) for l, t in todo if l["key"] in keys]
        print("pilot-only: %d of the audited pilot laws have text" % len(todo))
    if a.keys:
        want = set(json.load(open(a.keys)))
        todo = [(l, t) for l, t in todo if l["key"] in want]
        print("keys file: %d of %d listed laws have text here" % (len(todo), len(want)))
    if a.limit:
        todo = todo[:a.limit]
    if a.api or a.emit_packets:
        todo = [(l, t) for l, t in todo if len(t) <= MAX_CHARS]      # a long law is only ever answered window by window (emit_long_packets)
    laws = [l for l, _ in todo] + [l for l in signed_laws(sessions) if l["key"] in {d["key"] for d in deferred}]
    EFFECTIVE = effective_table([l for l, _ in todo])
    if full:
        (out / "effective_dates").mkdir(parents=True, exist_ok=True)
        for y in sorted({l["session"] for l, _ in todo}):
            dump_atomic({k: v for k, v in EFFECTIVE.items() if k.startswith("%d-" % y)}, out / "effective_dates" / ("%d.json" % y), separators=(",", ":"))
    else:
        dump_atomic(EFFECTIVE, out / "effective_dates.json", indent=1)
    with shared_lock(out):
        waiting = merge_deferred_long(deferred, sessions, out / "deferred_long.json")
        dump_atomic({"rule": "signed laws whose marked text exceeds %d characters (budget bills, recodifications) wait for a later phase" % MAX_CHARS,
                     "laws": waiting}, out / "deferred_long.json", indent=1)
    if a.api:
        API_DIR.mkdir(parents=True, exist_ok=True)
        print("laws with text: %d (deferred long %d)" % (len(todo), len(deferred)))
        if a.canary:
            return run_canary(pending(todo) or todo, a.canary)
        if a.reask:
            flagged = load_reask()
            return run_batches(todo, reask=flagged)
        if a.batch and a.max_usd is not None:          # Nov 12 2026: spend guard from the measured per-law output (adaptive 5,490; medium 1,529; low 909; off 600)
            out_tok = {"default": 5490, "medium": 1529, "low": 909, "off": 600}.get(os.environ.get("NYS_THINKING", "default"), 5490)
            avg_in = sum(len(render_variable_prompt(l, t)) for l, t in todo) / max(1, len(todo)) / 3.8
            proj = project_cost(len(todo), avg_in, out_tok, len(FIXED_PROMPT) / 3.8)
            print("projected batch cost: $%.2f for %d laws (cap $%.2f)" % (proj, len(todo), a.max_usd))
            if proj > a.max_usd:
                sys.exit("projected cost $%.2f exceeds --max-usd %.2f: nothing submitted" % (proj, a.max_usd))
        if a.batch or a.resume:
            return run_batches(todo, resume_only=a.resume and not a.batch)
        sys.exit("--api needs --canary N, --batch or --resume")
    if a.emit_packets:
        d = Path(a.emit_packets)
        (d / "results").mkdir(parents=True, exist_ok=True)
        emit_absolute_packets(d, todo, fixed_prompt=FIXED_PROMPT if a.prompt_version == 1 else build_prompt(a.prompt_version)[0], render=render_variable_prompt, schema=schema)
        sizes = sorted(os.path.getsize(d / (l["key"] + ".txt")) for l, _ in todo)
        print("packets %d (signed laws %d, deferred long %d); bytes min %d median %d max %d" % (len(todo), len(laws), len(deferred), sizes[0], sizes[len(sizes) // 2], sizes[-1]))
        return
    if a.ingest:
        d = Path(a.ingest)
        PASSAGE_CTX.update({l["key"]: (l, t) for l, t in todo})
        import tempfile
        with tempfile.TemporaryDirectory() as tmpd:       # a valid results_reask answer replaces results/ for its law
            view, reasked = reask_overlay(d, todo, tmpd, schema)
            done, left = eo.ingest_packets(view, todo, LOOKUP, BY_CANON, "claude-sonnet-5" if full else "max-subagent", writer=write_cache, prepare=prepare, schema=schema)
        long_done, long_left = ingest_long(todo, PACKETS_ROOT, LOOKUP, BY_CANON, "claude-sonnet-5" if full else "max-subagent", schema)
        done += long_done
        left += long_left
        with shared_lock(out):
            gone = drop_from_deferred_skipped(long_done, (out if (out / "deferred_skipped.json").exists() else DATA) / "deferred_skipped.json", out / "deferred_skipped.json")
        if long_done or long_left:
            print("long laws merged from windows: %d (%s), left %d, removed from deferred_skipped %d" % (len(long_done), ", ".join(long_done), len(long_left), len(gone)))
        print("re-ask answers used: %d laws" % mark_reasked(reasked, set(done)))
        merged = merge_reask(todo, d / "results", "claude-sonnet-5" if full else "max-subagent")
        duties, powers, excluded = build_records([l for l, _ in todo])
        if full:      # M21: build_records may add a law-wide expires_date from a section-scoped sunset
            for y in sorted({l["session"] for l, _ in todo}):
                dump_atomic({k: v for k, v in EFFECTIVE.items() if k.startswith("%d-" % y)}, out / "effective_dates" / ("%d.json" % y), separators=(",", ":"))
        stamp = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        mech_flags = {}
        with shared_lock(out):
            hist = update_reask_history(path=out / "reask_history.json", read_path=REASK_HISTORY)      # before build_reask rewrites data/reask: the old reasons are what the answers addressed
        reask = build_reask(todo, duties, powers, mech_flags, history=hist)
        print("re-ask merged %d records; recall checks flag %d laws" % (merged, len(reask)))
        sess = sorted({l["session"] for l, _ in todo})
        for sub_dir in ("reask", "dropped", "mechanical_flags"):
            (out / sub_dir).mkdir(parents=True, exist_ok=True)
        for y in (sess if full else []):               # per-session files: an ingest of one session never overwrites another's
            dump_atomic({"generated_at": stamp, "laws": {k: v for k, v in mech_flags.items() if k.startswith("%d-" % y)}}, out / "mechanical_flags" / ("%d.json" % y), indent=1, ensure_ascii=False)
            dump_atomic({"generated_at": stamp, "laws": {k: v for k, v in reask.items() if k.startswith("%d-" % y)}}, out / "reask" / ("%d.json" % y), indent=1, ensure_ascii=False)
            dump_atomic({"generated_at": stamp, "dropped": [d for d in DROPPED if (d.get("matter_id") or "").startswith("%d-" % y)]}, out / "dropped" / ("%d.json" % y), indent=1, ensure_ascii=False)
        if full:     # one file would pass ~25 MB: per-session files, the single store (the pilot laws are in their session's file)
            (out / "duties").mkdir(parents=True, exist_ok=True); (out / "powers").mkdir(parents=True, exist_ok=True)
            for y in sess:
                dump_atomic({"generated_at": stamp, "obligations": [o for o in duties if o["session"] == y]}, out / "duties" / ("%d.json" % y), separators=(",", ":"), ensure_ascii=False)
                dump_atomic({"generated_at": stamp, "powers": [o for o in powers if o["session"] == y]}, out / "powers" / ("%d.json" % y), separators=(",", ":"), ensure_ascii=False)
        else:        # pilot-only tests write the single legacy files
            dump_atomic({"generated_at": stamp, "obligations": duties}, out / "duties.json", indent=1, ensure_ascii=False)
            dump_atomic({"generated_at": stamp, "powers": powers}, out / "powers.json", indent=1, ensure_ascii=False)
        print("ingested %d laws, %d left (missing or invalid result); duties %d, powers %d, excluded (private or neither) %d" % (len(done), len(left), len(duties), len(powers), excluded))
        print("rules applied:", json.dumps(STATS, sort_keys=True))


if __name__ == "__main__":
    main()
