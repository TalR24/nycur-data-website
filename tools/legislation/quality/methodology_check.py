"""The two Council methodology pages follow their pipelines (Tal, Dec 24 2026). Engine and rules: pipeline/methodology_guard.py.
Usage: methodology_check.py check [--no-age]
       methodology_check.py stamp --page duties|fiscal --note "what was checked or changed on the page" [--full]"""
import argparse, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
L = HERE.parent
REPO = next(p for p in L.parents if (p / "CNAME").is_file())
sys.path.insert(0, str(REPO / "pipeline"))
import methodology_guard as mg

WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen"]
IMPL, WF = L / "implementation" / "pipeline", REPO / ".github" / "workflows"
MODEL = re.compile(r"claude-(\w+)-([\d-]+)")

DUTIES = {
    "criteria": "what counts as a duty, what counts as a power",
    "extract_obligations.py": "Extraction; Deadlines; Agency names; Known limitations",
    "calendar_dates.py": "Deadlines are computed in code",
    "law_definitions.py": "Agency names (generic references resolved from a law's own definitions)",
    "label_kinds.py": "Each record is sorted twice (duty or power)",
    "sweep_restated_duties.py": "Known limitations (reprinted text and existing code)",
    "build_report_filings.py": "Whether the reports actually arrive (DORIS)",
    "build_council_roster.py": "Council members are matched by service years",
    "validate_obligations.py": "Extraction is checked mechanically; Known limitations",
    "score_gold.py": "Blind audits check the data",
    "schedules": "The data refreshes on the first of every month",
}
FISCAL = {
    "fetch_fiscal_impacts.py": "03 to 08: finding statements, extraction, calculation, exclusions, agencies",
    "fetch_fiscal_impacts_historical.py": "03: older statements and resolutions",
    "fiscal_sponsor_names.py": "04: sponsor name normalization",
    "verify_fiscal.py": "09: samples are checked blind",
    "validate_fiscal_impacts.py": "03: data checks",
    "schedules": "03: two sources, checked monthly",
}


def model_name(text, rx):
    m = MODEL.fullmatch(mg.const(text, rx))
    return "Claude %s %s" % (m.group(1).title(), m.group(2).replace("-", ".")) if m else "NOT FOUND"


def duties():
    f = {"criteria": mg.sha(HERE / "criteria.md")}
    for n in DUTIES:
        if n.endswith(".py"):
            f[n] = mg.code_units(next(p for p in (IMPL / n, L / "pipeline" / n, HERE / n) if p.exists()))
    f["schedules"] = {"refresh": mg.crons(WF / "refresh_implementation_data.yml"), "quality report": mg.crons(WF / "monthly_quality_report.yml")}
    page, ex = mg.plain(mg.read(L / "implementation/methodology/index.html")), mg.read(IMPL / "extract_obligations.py")
    claims = []
    if model_name(ex, r'^DEFAULT_MODEL = "([^"]+)"') not in page:
        claims.append("the model that reads the laws is %s" % model_name(ex, r'^DEFAULT_MODEL = "([^"]+)"'))
    return f, claims + common(page, f)


def fiscal():
    f = {n: mg.code_units(REPO / "pipeline" / n) for n in FISCAL if n.endswith(".py")}
    f["schedules"] = {"refresh": mg.crons(WF / "refresh_fiscal_data.yml")}
    page, src = mg.plain(mg.read(L / "fiscal/methodology/index.html")), mg.read(REPO / "pipeline/fetch_fiscal_impacts.py")
    name = model_name(src, r'^CLAUDE_MODEL = "([^"]+)"')
    return f, ([] if name in page else ["the model that reads the statements is %s" % name]) + common(page, f)


def common(page, f):
    out = []
    if re.search(r"hand-verified|verified by hand", page):
        out.append("the auditors are AI agents: never call the audited set hand-verified")
    if not any(re.fullmatch(r"\d+ \d+ 1 \* \*", c) for c in f["schedules"]["refresh"]):
        out.append("the data no longer refreshes on the first of the month")
    return out


PAGES = {"duties": (duties, DUTIES), "fiscal": (fiscal, FISCAL)}


def state_path(k):
    return HERE / ("methodology_reviewed_%s.json" % k)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "stamp"])
    ap.add_argument("--page", choices=sorted(PAGES))
    ap.add_argument("--no-age", action="store_true")
    ap.add_argument("--note")
    ap.add_argument("--full", action="store_true", help="the whole page was read against the pipeline")
    a = ap.parse_args(argv)
    if a.cmd == "stamp" and not a.page:
        ap.error("stamp needs --page")
    bad = 0
    for k in ([a.page] if a.page else sorted(PAGES)):
        fn, sections = PAGES[k]
        facts, claims = fn()
        if a.cmd == "stamp":
            probs = mg.stamp(state_path(k), facts, sections, claims, a.note, a.full)
        else:
            probs = mg.check(mg.load_state(state_path(k)), facts, sections, claims, age=not a.no_age)
        for p in probs:
            print("FAIL %s methodology: %s" % (k, p))
        bad += len(probs)
    if bad:
        print("Council methodology: %d to resolve. Update the page, then: tools/legislation/quality/methodology_check.py stamp --page <page> --note \"...\"" % bad)
        return 1
    print("Council methodology: %s" % ("review recorded" if a.cmd == "stamp" else "OK"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
