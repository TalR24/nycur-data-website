"""Keeps methodology/index.html true to the pipeline (Tal, Dec 23-24 2026: "ensure that this methodology page stays up to date from now on").

facts() reads, from the code itself, everything the page describes: the written criteria, the rules that drop or change records, the scored fields,
the validator's hard checks, the nightly draw and audit settings, the reading models, the schedules and the public pages. The last review's facts are
stored in methodology_reviewed.json. When any fact differs, `check` fails and names what changed and which section of the page to reread, and the night
cannot close until the page is updated and the review is recorded.
A whole-page read against the pipeline is also due every 30 days, because prose can drift with no fact changing.

Usage: methodology_check.py check [--no-age]      (--no-age: facts only, for CI)
       methodology_check.py stamp --note "what was checked or changed on the page" [--full]"""
import argparse, ast, re, sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
T = HERE.parent
REPO = next(p for p in T.parents if (p / "CNAME").is_file())
STATE = HERE / "methodology_reviewed.json"
PAGE = T / "methodology" / "index.html"
sys.path.insert(0, str(REPO / "pipeline"))
import methodology_guard as mg          # the engine, shared with the Council check

SECTION = {
    "criteria": "A duty is what a government body must do; what is left out",
    "drop_rules": "What is left out; cleaning step 4",
    "rule_switches": "the cleaning steps (a rule was added, turned on or turned off)",
    "validator_checks": "cleaning step 8",
    "scored_fields": "In audited laws: 'right in every field the audit scores'",
    "settings": "Laws are read again; Two AI auditors; the one-point publishing rule",
    "models": "the trackers read only the bills that became law; Two AI auditors",
    "schedules": "Newly signed laws are added every Monday; Alerts",
    "pages": "The other pages are built from the same bills and records",
}


def facts(t=T, repo=REPO):
    ed, nb, val = (mg.read(t / "pipeline" / f) for f in ("extract_duties.py", "next_packet_batch.py", "validate_duties.py"))
    q = t / "quality"
    ds, gh = mg.read(q / "draw_sample.py"), mg.read(q / "gold_history.py")
    drop = set(re.findall(r"\bdrop\(\w+, \"([a-z_0-9]+)\"", ed)) | set(re.findall(r"return \"([a-z_0-9]+)\", ", ed))
    wf = repo / ".github" / "workflows"
    sched = {}
    for f in sorted(wf.glob("nys_*.yml")) if wf.is_dir() else []:
        sched[f.name] = mg.crons(f)
    return {
        "criteria": mg.sha(q / "criteria.md"),
        "drop_rules": sorted(drop),
        "rule_switches": sorted("%s=%s" % m for m in re.findall(r"^(APPLY_\w+)\s*=\s*(True|False)", ed, re.M)),
        "validator_checks": sorted(set(re.findall(r"\bhard\[\"(\w+)\"\]", val)) | set(re.findall(r"\(hard if [^)]*\)\[\"(\w+)\"\]", val))),
        "scored_fields": ast.literal_eval(mg.const(mg.read(q / "gold_lib.py"), r"^SCORED_FIELDS = (\[.*?\])")),
        "settings": {
            "re-asks a night": mg.const(nb, r"a\.reask = (\d+)"),
            "length limit (characters)": mg.const(nb, r"^MAX_CHARS = ([\d_]+)"),
            "largest law read (windows)": mg.const(ed, r"^LONG_MAX_WINDOWS = (\d+)"),
            "quote trim (words)": mg.const(ed, r"^MAX_RELOC_WORDS = (\d+)"),
            "laws in an audit": mg.const(ds, r"size=(\d+)"),
            "laws both auditors read": mg.const(ds, r"shared=(\d+)"),
            "publishing rule (points)": mg.const(gh, r"^DROP = ([\d.]+)"),
        },
        "models": sorted(set(re.findall(r"model: '(\w+)'", mg.read(t / "pipeline" / "workflows" / "nys-extract-session.js")))),
        "schedules": sched,
        "pages": sorted(p.parent.name for p in t.glob("*/index.html") if "http-equiv=\"refresh\"" not in mg.read(p)),
    }


def claims(f, page):
    """Numbers the page states in words, tied to the setting behind each one: (what, found on the page, expected)."""
    s = f["settings"]
    text = mg.plain(page)
    words = {"1.0": "one percentage point", "2": "Two of the laws"}
    want = [("re-ask cap", "up to %s a night" % s["re-asks a night"]), ("quote trim", "trimmed to %s words" % s["quote trim (words)"]),
            ("audit size", "covers %s laws" % s["laws in an audit"]), ("shared laws", words.get(s["laws both auditors read"], "?")),
            ("publishing rule", words.get(s["publishing rule (points)"], "?"))]
    steps = re.search(r"goes through (\w+) cleaning steps.*?<ol>(.*?)</ol>", page, re.S)
    n = steps.group(2).count("<li>") if steps else 0
    names = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]
    out = [(w, phrase) for w, phrase in want if phrase not in text]
    if not steps or n >= len(names) or steps.group(1) != names[n]:
        out.append(("cleaning steps", "the header's count and the list (%d items) disagree" % n))
    if re.search(r"hand-verified|verified by hand", text):
        out.append(("audited set", "the auditors are AI agents: never call the set hand-verified"))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "stamp"])
    ap.add_argument("--no-age", action="store_true")
    ap.add_argument("--note")
    ap.add_argument("--full", action="store_true", help="the whole page was read against the pipeline")
    a = ap.parse_args(argv)
    now, page = facts(), mg.read(PAGE)
    said = ["%s: the page should say '%s'" % c for c in claims(now, page)]
    if a.cmd == "stamp":
        probs = mg.stamp(STATE, now, SECTION, said, a.note, a.full)
        if not probs:
            PAGE.write_text(re.sub(r"<!-- methodology-reviewed: criteria-sha=\w+ date=[\d-]+ -->",
                                   "<!-- methodology-reviewed: criteria-sha=%s date=%s -->" % (now["criteria"], date.today().isoformat()), page, count=1), encoding="utf-8")
    else:
        probs = mg.check(mg.load_state(STATE), now, SECTION, said, age=not a.no_age)
    for x in probs:
        print("FAIL " + x)
    if probs:
        print("methodology: update the page, then run quality/methodology_check.py stamp --note \"...\"")
        return 1
    print("methodology: %s" % ("review recorded" if a.cmd == "stamp" else "OK"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
