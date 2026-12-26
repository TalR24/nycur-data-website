"""A bare 'the authority' takes the authority the model named and the law prints, never another one that shares its section numbers (Dec 26 2026)."""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import agency_resolve_nys as R  # noqa: E402

DATA = HERE.parents[1] / "data"
ok = bad = 0


def check(name, cond):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    if not cond:
        print("FAIL", name)


def named(a, **kw):
    return {"agency": a, "agency_full": a, "agency_org_type": "public authority", "jurisdiction": "local", **kw}


NAMES = R.build_authority_names([named("Water Authority of North Shore"), named("South Nassau Water Authority"), named("Local agencies and authorities", agency_group="x")])
TEXT = "{{Such corporation shall be known as the Water authority of North Shore.}} {{The North Shore water authority}}"


def rec(**kw):
    return {"agency": "South Nassau Water Authority", "agency_source": "pal_section_r22", "actor_raw": "the authority", "actor_resolved_model": "water authority of north shore", **kw}


def out(o, text=TEXT):
    R.fix_model_named_authority(o, text, NAMES)
    return o["agency"]


check("the section map gives way to the named authority", out(rec()) == "Water Authority of North Shore")
check("word order does not matter", out(rec(actor_resolved_model="North Shore water authority")) == "Water Authority of North Shore")
check("a generic group is filled", out(rec(agency="Local agencies and authorities", agency_source="group")) == "Water Authority of North Shore")
check("a name the law does not print changes nothing", out(rec(), "the authority shall") == "South Nassau Water Authority")
check("an unknown authority changes nothing", out(rec(actor_resolved_model="east bay water authority"), "east bay water authority") == "South Nassau Water Authority")
check("another actor changes nothing", out(rec(actor_raw="the commissioner")) == "South Nassau Water Authority")
check("an agency resolved another way changes nothing", out(rec(agency="NYPA", agency_source="crosswalk")) == "NYPA")
check("two names with the same words are left out", not R.build_authority_names([named("Erie Water Authority"), named("Water Authority of Erie")]))

# the stored records: no law's water authority holds another law's powers
stored = [r for y in (2011, 2021) for d, k in (("duties", "obligations"), ("powers", "powers")) for r in json.load(open(DATA / d / ("%d.json" % y)))[k]]
check("stored: chapter 577 of 2021 names no South Nassau Water Authority", not [r for r in stored if r["matter_id"] == "2021-S6707" and r["agency"] == "South Nassau Water Authority"])
check("stored: chapter 577 of 2021 keeps its own authority", sum(r["matter_id"] == "2021-S6707" and r["agency"] == "Water Authority of North Shore" for r in stored) > 60)
check("stored: the Syracuse airport law is not the Roosevelt Island corporation", not [r for r in stored if r["matter_id"] in ("2011-S3250", "2021-S8956") and r["agency"] == "RIOC"])
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
