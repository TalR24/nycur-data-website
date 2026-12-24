"""Monthly random audit of laws no audit has reached (Tal, Dec 24 2026; first due January 2027). The nightly audits mostly read tonight's laws and the gold
score counts audited laws after their errors are fixed, so neither says how accurate the rest of the database is. This one does: 40 random never-audited laws a
month for each tracker, scored BEFORE anything is fixed.
Usage: random_audit.py due
       random_audit.py draw --month YYYY-MM --out FILE         (State laws, 20 each for auditors A and B; Council: tools/legislation/quality/sample.py --tracker obligations --n 40)
       random_audit.py record --month YYYY-MM --tracker state|council --correct N --wrong N --not-real N --missed N --laws N"""
import argparse, json, random, sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOG = HERE / "random_audits.json"
FIRST = "2027-01"
TRACKERS = ("state", "council")


def load(log=LOG):
    return json.loads(Path(log).read_text()) if Path(log).exists() else []


def due(today=None, log=LOG):
    """Trackers whose random audit for this month is not recorded yet."""
    m = (today or date.today()).strftime("%Y-%m")
    return [] if m < FIRST else [t for t in TRACKERS if not any(r["month"] == m and r["tracker"] == t for r in load(log))]


def draw(month, laws, audited, n=40):
    pool = sorted(set(laws) - set(audited))
    pick = random.Random(int(month.replace("-", ""))).sample(pool, min(n, len(pool)))
    return {"month": month, "seed": int(month.replace("-", "")), "pool": len(pool), "A": pick[::2], "B": pick[1::2]}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["due", "draw", "record"])
    ap.add_argument("--month"); ap.add_argument("--out"); ap.add_argument("--tracker", choices=TRACKERS)
    for k in ("correct", "wrong", "not-real", "missed", "laws"):
        ap.add_argument("--" + k, type=int)
    a = ap.parse_args(argv)
    if a.cmd == "due":
        d = due()
        print("random audit: %s" % ("DUE this month for %s (quality/random_audit.py)" % " and ".join(d) if d else "nothing due"))
        return 0
    if not a.month:
        ap.error("--month is needed")
    if a.cmd == "draw":
        laws = {l["key"] for l in json.loads((HERE.parent / "data" / "site" / "laws.json").read_text())}
        r = draw(a.month, laws, json.loads((HERE / "gold.json").read_text())["laws"])
        Path(a.out).write_text(json.dumps(r, indent=1))
        print("random audit %s: %d laws from %d never audited" % (a.month, len(r["A"]) + len(r["B"]), r["pool"]))
        return 0
    if a.tracker is None or None in (a.correct, a.wrong, a.not_real, a.missed, a.laws):
        ap.error("record needs --tracker and all five counts")
    n = a.correct + a.wrong + a.not_real
    row = {"month": a.month, "tracker": a.tracker, "laws": a.laws, "stored": n, "correct": a.correct, "wrong": a.wrong, "not_real": a.not_real, "missed": a.missed,
           "strict": round(100.0 * a.correct / n, 1), "real": round(100.0 * (a.correct + a.wrong) / n, 1), "recall": round(100.0 * (a.correct + a.wrong) / (a.correct + a.wrong + a.missed), 1)}
    LOG.write_text(json.dumps([r for r in load() if (r["month"], r["tracker"]) != (a.month, a.tracker)] + [row], indent=1) + "\n")
    print(row)
    return 0


if __name__ == "__main__":
    sys.exit(main())
