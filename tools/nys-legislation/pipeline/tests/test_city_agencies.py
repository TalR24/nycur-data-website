"""What State law gives each City agency (data/site/city_agencies.json, read by the Council tracker's agency pages). Dec 30 2026."""
import glob, json, os, re, sys
T = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(T, "pipeline"))
import build_city_agencies as c
passed = failed = 0


def check(name, ok, got=""):
    global passed, failed
    if ok: passed += 1
    else: failed += 1; print("FAIL", name, got)


council = json.load(open(c.COUNCIL))
SITE = os.path.join(T, "data", "site")
state = json.load(open(os.path.join(SITE, "agencies.json")))
find = c.matcher(council, state)
for name, want in (("DOF", "dof"), ("HRA", "dss"), ("Comptroller of the City of New York", "comptroller"), ("Department of Buildings", "dob"), ("H+H", "h-h"), ("Office of the Public Advocate", "pub-adv"),
                   ("HDC", None), ("New York City Transit Authority", None), ("DOH", None), ("NYSDOT", None), ("State Comptroller", None), ("Attorney General", None)):
    check("match " + name, find(name) == want, find(name))
d = json.load(open(os.path.join(SITE, "city_agencies.json")))
ids = {a["id"]: a["name"] for a in council["agencies"]}
check("every page exists in the Council tracker", set(d["agencies"]) <= set(ids), set(d["agencies"]) - set(ids))
# recount from the full records, by another path than the builder's
recs = [r for k, f in (("d", "duties"), ("p", "powers")) for p in glob.glob(os.path.join(T, "data", f, "*.json")) for r in [dict(x, _k=k) for x in json.load(open(p))["obligations" if k == "d" else "powers"]]]
city = [r for r in recs if r.get("jurisdiction") == "nyc" or r["agency"] == "CUNY"]
by = {}
for r in city: by.setdefault(r["agency"], []).append(r)
bad = []
for i, a in d["agencies"].items():
    mine = [r for n in a["names"] for r in by.get(n, [])]
    if (a["duties"], a["powers"], a["laws"]) != (sum(r["_k"] == "d" for r in mine), sum(r["_k"] == "p" for r in mine), len({r["matter_id"] for r in mine})): bad.append(i)
check("counts match the full records", not bad, bad)
total = sum(a["duties"] + a["powers"] for a in d["agencies"].values()) + sum(d["whole_city"].values()) + sum(d["unmatched"].values())
check("every City record is counted once: on a page, for the whole City, or as unmatched", total == len(city), (total, len(city)))
names = [n for a in d["agencies"].values() for n in a["names"]]
check("no State name sits on two pages", len(names) == len(set(names)))
check("newest laws: different ones, newest first, at most five", all(len({r["l"] for r in a["recent"]}) == len(a["recent"]) == min(5, a["laws"]) and [r["sg"] for r in a["recent"]] == sorted((r["sg"] for r in a["recent"]), reverse=True) for a in d["agencies"].values()))
ids_all = {r["obligation_id"] for r in recs}
check("each listed record exists", all(r["i"] in ids_all for a in d["agencies"].values() for r in a["recent"]))
import build_deadlines as _bd
_d = json.load(open(os.path.join(SITE, "deadlines_ahead.json")))
_g = {}
for r in _d["rows"]: _g.setdefault(_bd.group(r, _d["as_of"])[0], set()).add(r["a"])
ahead = _g.get("once", set()) | _g.get("repeats", set())
check("an agency with only repeating deadlines opens on that tab", all(bool(a.get("repeats")) == bool(a["dated"] and not set(a["dated"]) & _g["once"]) for a in d["agencies"].values()))
check("a deadlines link appears only when the timeline has that body", all(set(a["dated"]) <= ahead for a in d["agencies"].values()))
NAMED = re.compile(r"(?i)(?:the )?(?:(?:commissioner of the )?(?:board|department|office|sheriff|comptroller)(?: of [a-z ,'-]+?)? (?:of|for) the city of new york|new york city (?:department|board|office|commission|housing|transit|police|fire|taxi)\\b[a-z ,'-]*)")
off = [(r["obligation_id"], r["agency"], r["actor_raw"]) for r in recs if r.get("jurisdiction") != "nyc" and r["agency"] != "CUNY" and NAMED.fullmatch((r.get("actor_raw") or "").strip())]
check("an actor the law calls a City body is filed under the City's", not off, off[:12])
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
