"""Tal, Dec 31 2026: a service added to the Medicaid coverage list, or a limit on one, is no record (B322), and the New York Business Development Corporation is no government body."""
import json
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(HERE, "..", "..", "quality"))
import bare_reference_check as br
import extract_duties as N

ok = bad = 0


def check(name, cond):
    global ok, bad
    ok, bad = (ok + 1, bad) if cond else (ok, bad + 1)
    if not cond:
        print("FAIL", name)


def cov(q, cite="Social Services Law § 365-a(2)(gg)", kind="duty"):
    return br.coverage_only({"quote": q, "citation": cite, "kind": kind})


check("a bare line of the list", cov("care and services of nutritionists and dietitians certified pursuant to article one hundred fifty-seven of the education law"))
check("medical assistance shall include", cov("Medical assistance shall include the coverage of a set of services to ensure improved outcomes"))
check("a body named only as the judge of a service", cov("remote ultrasound scans and other services determined by the commissioner of health"))
check("a body named only as the approver", cov("services provided in a program approved by the department of health shall be covered"))
check("a limit on a covered service", cov("physical therapy shall be limited to coverage of forty visits per year"))
check("an order to the commissioner", not cov("the commissioner shall provide assistance to persons receiving services under this paragraph"))
check("an order to the department", not cov("The department of health shall post on its website a description of the proposed services"))
check("another subdivision", not cov("Contracts shall not remain in force beyond September 30, 2025", "Social Services Law § 365-a(10)"))
check("another law with a like number", not cov("medical marihuana to patients", "Public Health Law § 3365-a(2)"))
check("a power", not cov("care and services of chiropractors", kind="power"))

d = [{"quote": "q", "agency": a, "actor_raw": a} for a in ("DFS", "New York Business Development Corporation", "ESD")]
p = [{"quote": "q", "agency": "New York Business Development Corporation", "actor_raw": "the corporation"}]
N.post_pass_private_corporation({"key": "2099-S1"}, d, p)
check("the corporation goes, its co-holders stay", [o["agency"] for o in d] == ["DFS", "ESD"] and not p)

data = os.path.join(os.path.dirname(os.path.dirname(HERE)), "data")
fixes = json.load(open(os.path.join(data, "recheck_record_fixes.json")))["records"]
gone = {(f["law"], " ".join(f["quote"].split()), f["actor_raw"]) for k, f in fixes.items() if "|X26_" in k}
check("the settled lines are on file", len(gone) >= 23)
stored = [r for sub, key in (("duties", "obligations"), ("powers", "powers")) for y in range(2009, 2026, 2)
          for r in json.load(open(os.path.join(data, sub, "%d.json" % y)))[key]]
check("none of them is stored", not gone & {(r["matter_id"], " ".join((r.get("quote_original") or r["quote"]).split()), r["actor_raw"]) for r in stored})
check("the corporation holds nothing", not [r["obligation_id"] for r in stored if r["agency"] in N.PRIVATE_CORPORATIONS])
print("%d passed, %d failed" % (ok, bad))
sys.exit(bool(bad))
