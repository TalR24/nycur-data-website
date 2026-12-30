#!/usr/bin/env python3
"""Build data/site/city_agencies.json: what State law gives each City agency that has a page in the Council tracker (Dec 30 2026).

Read by tools/legislation/agencies/agencies.js for the State law section on each City agency page. Only records whose jurisdiction is New York City
count (and every CUNY record). A State-tracker name maps to a City page by its own name or acronym, by the Council tracker's list of folded bodies (HRA into DSS), or by
SAME below. Bodies with no City page are listed under "unmatched" and never guessed. Runs after build_site_data.py and
build_deadlines.py. No network, no model calls."""
import glob
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_deadlines import group  # noqa: E402

HERE = Path(__file__).resolve().parent.parent
COUNCIL = HERE.parent / "legislation" / "data" / "agencies.json"
# the same body under another name in the two trackers
SAME = {"Comptroller of the City of New York": "comptroller", "Department of Buildings": "dob", "City Clerk of the City of New York": "office-of-the-city-clerk",
        "Mayor's Office of Media and Entertainment of the City of New York": "mome", "New York City Office of the City Sheriff": "sheriff",
        "Mayor's Office of Environmental Remediation of the City of New York": "oer", "Board of Health": "board-of-health"}
WHOLE_CITY = "New York City"
# counted whatever jurisdiction a record carries: a State-chartered body of the City
BOTH = {"CUNY"}
RECENT = 5


def key(s):
    return re.sub(r"[^a-z0-9+]+", " ", re.sub(r"(?i)\b(of the city of new york|new york city|nyc)\b", " ", s or "").lower().replace("+", " + ")).strip()


def matcher(council, state_agencies):
    """State name -> City page id, or None."""
    red = council.get("redirects") or {}
    ids = {a["id"] for a in council["agencies"]}
    by_name = {}
    for a in council["agencies"]:
        by_name.setdefault(key(a["name"]), a["id"])
    full = {a["name"]: a.get("full_name") for a in state_agencies}

    def find(name):
        if name.startswith("NYS"):          # the State's Department of Transportation has the same full name as the City's
            return None
        for cand in (SAME.get(name), by_name.get(key(name)), by_name.get(key(full.get(name))), re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")):
            cand = red.get(cand, cand)
            if cand in ids:
                return cand
        return None
    return find


def build(data, council):
    laws = {x["key"]: x for x in json.load(open(data / "laws.json"))}
    find = matcher(council, json.load(open(data / "agencies.json")))
    recs = [r for f in sorted(glob.glob(str(data / "records_*.json"))) for r in json.load(open(f)) if r.get("j") == "nyc" or r["a"] in BOTH]
    ahead = data / "deadlines_ahead.json"
    dated = {"once": set(), "repeats": set()}          # the timeline shows no row of an ended duty, so an agency with only those gets no link
    if ahead.exists():
        d = json.load(open(ahead))
        for r in d["rows"]:
            g = group(r, d["as_of"])[0]
            if g in dated:
                dated[g].add(r["a"])
    out, unmatched, whole = {}, {}, {"d": 0, "p": 0}
    for r in recs:
        if r["a"] == WHOLE_CITY:
            whole[r["k"]] += 1
            continue
        cid = find(r["a"])
        if not cid:
            unmatched[r["a"]] = unmatched.get(r["a"], 0) + 1
            continue
        a = out.setdefault(cid, {"names": {}, "duties": 0, "powers": 0, "laws": set(), "recs": []})
        n = a["names"].setdefault(r["a"], {"d": 0, "p": 0})
        n[r["k"]] += 1
        a["duties" if r["k"] == "d" else "powers"] += 1
        a["laws"].add(r["l"])
        a["recs"].append(r)
    for a in out.values():
        a["laws"] = len(a["laws"])
        a["recs"].sort(key=lambda r: r["i"])
        a["recs"].sort(key=lambda r: laws[r["l"]]["signed"], reverse=True)
        by_law = {}
        for r in a.pop("recs"):
            by_law.setdefault(r["l"], []).append(r)
        newest = []
        for k, rs in list(by_law.items())[:RECENT]:       # one row a law: its first duty, else its first power, and how many more it holds
            r = min(rs, key=lambda x: (x["k"] != "d", x["i"]))
            newest.append({"i": r["i"], "k": r["k"], "s": r["s"], "l": k, "ln": laws[k]["law_number_display"], "sg": laws[k]["signed"], "more": len(rs) - 1})
        a["recent"] = newest
        a["dated"] = sorted(n for n in a["names"] if n in dated["once"] | dated["repeats"])
        if a["dated"] and not dated["once"] & set(a["dated"]):
            a["repeats"] = 1          # the link opens on the repeating tab: the first one would be empty
    return {"agencies": dict(sorted(out.items())), "whole_city": whole, "unmatched": dict(sorted(unmatched.items(), key=lambda x: (-x[1], x[0])))}


def main():
    data = HERE / "data" / "site"
    res = build(data, json.load(open(COUNCIL)))
    json.dump(res, open(data / "city_agencies.json", "w"), separators=(",", ":"), ensure_ascii=False)
    print("city agencies: %d pages, %d records; %d to the City as a whole; %d on %d bodies with no City page" % (
        len(res["agencies"]), sum(a["duties"] + a["powers"] for a in res["agencies"].values()), sum(res["whole_city"].values()), sum(res["unmatched"].values()), len(res["unmatched"])))


if __name__ == "__main__":
    sys.exit(main())
