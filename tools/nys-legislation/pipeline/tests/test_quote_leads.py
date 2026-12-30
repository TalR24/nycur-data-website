"""B307 (Dec 30 2026): a quote trimmed to 60 words around the new matter keeps the law's own words for the act beside it."""
import json, re, subprocess, sys
from pathlib import Path
T = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(T / "pipeline"), str(T.parent / "legislation" / "implementation" / "pipeline")]
import extract_duties as ed
import extract_obligations as eo
import build_site_data as bs

passed = failed = 0


def check(name, ok):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    if not ok:
        print("FAIL", name)


every = json.load(open(T / "data" / "quote_leads.json"))["records"]
entries = [v for v in every if not v.get("outside")]
check("entries exist", len(entries) > 500)
check("no entry is empty, marked or longer than 130 words (a bond cap keeps its whole condition)", all(3 <= len(v["lead"].split()) + 2 and len(v["lead"].split()) <= 130 and not re.search(r"[\[\]{}…]|\.\.\.", v["lead"]) for v in entries))
READ = {"2011-S7749-312"}          # the law opens "Provide for the development ... and to provide for the prevention": the same three words twice
check("no lead is already inside its quote", not [v["obligation_id"] for v in entries if eo.alnum(v["lead"]) in eo.alnum(v["quote"]) and v["obligation_id"] not in READ])
check("known places only", {v.get("place") for v in entries} <= {None, "joined", "next", "after"})

sys.path.insert(0, str(T / "quality"))
import quote_act_check as qa
rq = dict(obligation_id="X-01", matter_id="X", quote="and the town of Kent", action_summary="Sell the lands.")
check("the standing check finds a quote with no act", qa.todo([rq], {}) == [rq])
check("a lead, an outside mark or a stated reason settles it", not qa.todo([dict(rq, quote_lead="may sell"), dict(rq, quote_lead_place="outside")], {}) and not qa.todo([rq], {"no_lead": [{"obligation_id": "X-09", "quote": rq["quote"], "why": "w"}]}))
check("a quote that opens with the act passes", not qa.quote_act.needs_reader(dict(rq, quote="(a) sell the lands of the town")))
stored = {}
for kind in ("duties", "powers"):
    for f in (T / "data" / kind).glob("*.json"):
        d = json.load(open(f))
        stored.update({r["obligation_id"]: r for r in d.get("obligations") or d.get("powers")})
have = [r for r in stored.values() if r.get("quote_lead")]
check("nearly every entry reached its record", len(have) >= 0.97 * len(entries))
check("no stored record is left without the act", len(qa.todo(stored.values(), json.load(open(T / "data" / "quote_leads.json")), json.load(open(qa.OK))["keys"])) <= 25)
site = {}
for f in (T / "data" / "site").glob("records_*.json"):
    d = json.load(open(f))
    site.update({r["i"]: r for r in (d if isinstance(d, list) else d.get("records") or [])})
check("the site carries every stored lead", all(site.get(r["obligation_id"], {}).get("ql") == r["quote_lead"] for r in have))

# rule behaviour on a made-up law
text = "§ 1. The commissioner may sell the lands {{for housing}}. § 2. The board shall meet."
v = dict(law="X", actor_raw="The commissioner", quote="for housing", summary="Sell the lands for housing.", lead="The commissioner may sell the lands", place="joined")
rec = lambda **k: dict(dict(obligation_id="X-01", citation="A § 1", actor_raw="The commissioner", quote="for housing", action_summary="Sell the lands for housing."), **k)
ed.QUOTE_LEADS.clear(); K = (ed._rc_key(v["quote"], v["actor_raw"]), eo.alnum(v["summary"])); v.update(obligation_id="X-01", citation="A § 1")
ed.QUOTE_LEADS.update({None: None, "X": {K: [v]}})
a, b, c = rec(), rec(actor_raw="The board"), rec(quote_lead="stale words", quote="other words")
ed.add_quote_leads({"key": "X"}, [a, b, c], text)
check("the lead lands on its record and the quote is unchanged", a.get("quote_lead") == v["lead"] and a["quote"] == "for housing" and a["quote_lead_place"] == "joined")
check("another holder gets none", "quote_lead" not in b)
check("a stale lead is removed", "quote_lead" not in c)
d = rec(); ed.add_quote_leads({"key": "X"}, [d], "§ 1. The commissioner shall report.")
check("words that left the law are not shown", "quote_lead" not in d)
ed.QUOTE_LEADS.update({None: None, "X": {K: [v, dict(v, obligation_id="X-02", citation="A § 2", lead="The board shall meet")]}})
f, g, h = rec(obligation_id="X-08", citation="A § 1"), rec(obligation_id="X-09", citation="A § 2"), rec(obligation_id="X-10", citation="A § 3")
ed.add_quote_leads({"key": "X"}, [f, g, h], text)
check("twin sentences in two sections each keep their own words", f.get("quote_lead") == v["lead"] and g.get("quote_lead") == "The board shall meet" and "quote_lead" not in h)
v.update(outside=True, lead=None)
ed.QUOTE_LEADS.update({None: None, "X": {K: [v]}})
e = rec(); ed.add_quote_leads({"key": "X"}, [e], text)
check("a list item whose sentence is not in the act is marked", e.get("quote_lead_place") == "outside" and "quote_lead" not in e)
ed.QUOTE_LEADS.clear()

# a replaced quote keeps the wording an auditor saw, so the audited record is still found
import score_gold as sg
old, new = "Each board is hereby authorized to establish one or more ballot drop-off locations", "The state board is directed to promulgate rules for the implementation of this section"
gold = [dict(gold_id="g", quote=old, source=dict(obligation_id="X-01"), expected_fields={})]
held = dict(obligation_id="X-01", quote=new, quote_original=new)
check("an audited record is found by its replaced wording", sg._candidates(dict(held, quote_replaced=old), gold) and not sg._candidates(held, gold))
wid = dict(law="W", actor_raw="The board", old=old, new=new)
ed.QUOTE_WIDEN.clear(); ed.QUOTE_WIDEN.update({None: None, "W": {ed._rc_key(old, "The board"): [wid]}})
w1 = dict(actor_raw="The board", quote=old, quote_original="first words"); ed.widen_quotes({"key": "W"}, [w1], old + ". " + new + ".")
check("widening keeps both earlier wordings", (w1["quote"], w1["quote_original"], w1.get("quote_replaced")) == (new, "first words", old))
ed.QUOTE_WIDEN.clear()

# the three pages put the words together in the order of the law
js = """const r=[{q:'Q',ql:'L'},{q:'Q',ql:'L',qp:'j'},{q:'Q',ql:'L',qp:'n'},{q:'Q',ql:'L',qp:'a'},{q:'Q'}];console.log(JSON.stringify(r.map(lawWords)))"""
for page in ("duties", "powers", "law"):
    html = (T / page / "index.html").read_text()
    fn = re.search(r"function lawWords\(r\) \{.*?\n  \}", html, re.S)
    out = subprocess.run(["node", "-e", fn.group(0) + js], capture_output=True, text=True).stdout.strip() if fn else ""
    check(page + " page joins lead and quote", out == json.dumps(["L … Q", "L Q", "Q L", "Q … L", "Q"], ensure_ascii=False, separators=(",", ":")))
    check(page + " page says when the sentence stands outside the act", "OUTSIDE" in html and "r.qp === 'o'" in html)
    check(page + " page shows the joined words", "esc(lawWords(r))" in html)
print("%d passed, %d failed" % (passed, failed))
sys.exit(bool(failed))
