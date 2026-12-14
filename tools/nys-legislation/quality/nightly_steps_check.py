"""Standing check that the nightly cycle ran the steps it depends on (Dec 13 2026, after gold went unrebuilt from Nov 14 to Dec 13).

Fails (exit 1) when:
  1. any nightly audit file (quality/nightly/*_A.json or *_B.json) is newer than quality/gold.json: build_gold.py was skipped;
  2. the open not-real records from audits BEFORE the last recorded run rose: the close-out was skipped (records from newer audits are new work, reported).
The open count is recorded in quality/not_real_open.json after each passing run, so it may only stay level or fall.
Usage: nightly_steps_check.py [--quality-dir DIR] [--data-dir DIR] [--no-record]
Prints 'nightly steps: OK ...' or one 'FAIL ...' line per problem."""
import argparse, glob, json, os, sys
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
T = os.path.dirname(HERE)


def gold_stale(quality_dir):
    gp = os.path.join(quality_dir, "gold.json")
    if not os.path.exists(gp):
        return ["gold.json is missing"]
    g = os.path.getmtime(gp)
    newer = [os.path.basename(f) for f in glob.glob(os.path.join(quality_dir, "nightly", "*_[AB].json")) if os.path.getmtime(f) > g + 1]
    return sorted(newer)


def open_count(quality_dir, data_dir, since=None):
    """(older, new): open not-real records whose audit night is before `since` (YYYYMMDD), and those audited on or after it."""
    sys.path.insert(0, quality_dir)
    import close_not_real as cnr
    gold = cnr.load(os.path.join(quality_dir, "gold.json"))
    ovp = os.path.join(quality_dir, "gold_overrides.json")
    kept = set((cnr.load(ovp).get("kept_not_real") or {}).keys()) if os.path.exists(ovp) else set()
    older = new = 0
    for it, _ in cnr.open_items(gold, data_dir, kept):
        night = str((it.get("source") or {}).get("night") or "")
        if since and night[:8].isdigit() and night[:8] >= since:
            new += 1
        else:
            older += 1
    return older, new


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--quality-dir", default=HERE)
    ap.add_argument("--data-dir", default=os.path.join(T, "data"))
    ap.add_argument("--no-record", action="store_true")
    a = ap.parse_args(argv)
    fails = []
    stale = gold_stale(a.quality_dir)
    if stale:
        fails.append("FAIL gold.json is older than %d nightly audit file(s), e.g. %s: run quality/build_gold.py" % (len(stale), stale[0]))
    sp = os.path.join(a.quality_dir, "not_real_open.json")
    prev = json.load(open(sp)) if os.path.exists(sp) else None
    older, new = open_count(a.quality_dir, a.data_dir, prev["date"].replace("-", "") if prev else None)
    n = older + new
    if prev is not None and older > prev["open"]:
        fails.append("FAIL audited not-real records from earlier audits rose from %d (%s) to %d: run quality/close_not_real.py" % (prev["open"], prev["date"], older))
    for f in fails:
        print(f)
    if fails:
        return 1
    if not a.no_record:
        json.dump({"open": n, "date": date.today().isoformat()}, open(sp, "w"), indent=1)
    print("nightly steps: OK (gold current, %d audited not-real records open: %d from earlier audits%s, %d new tonight)" % (n, older, "" if prev is None else " (was %d)" % prev["open"], new))
    return 0


if __name__ == "__main__":
    sys.exit(main())
