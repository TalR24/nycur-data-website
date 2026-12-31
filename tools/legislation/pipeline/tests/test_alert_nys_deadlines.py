"""The State part of the members' monthly email reads the deadline timeline: next dates, no monthly duties, each date announced once (Dec 31 2026)."""
import json
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import send_alerts as sa  # noqa: E402

REAL = sa.NYS_SITE


def window(rows, today, days=45):
    root = Path(tempfile.mkdtemp()) / "data" / "site"
    root.mkdir(parents=True)
    (root / "deadlines_ahead.json").write_text(json.dumps({"rows": rows}))
    sa.NYS_SITE = root
    try:
        return sa.load_nys_upcoming(today, today + timedelta(days=days))[0]
    finally:
        sa.NYS_SITE = REAL


def row(i, dd, **k):
    return {"i": i, "dd": dd, "dk": "fixed_date", "a": "X", **k}


def test_next_dates():
    t = date(2026, 12, 31)
    rows = [row("yearly", "2010-02-01", n=12), row("monthly", "2010-02-01", n=1), row("ended", "2010-02-01", n=12, e="2020-01-01"),
            row("once", "2027-01-15"), row("far", "2027-06-01"), row("two", "2016-01-10", ds=["2016-01-10", "2027-02-10"])]
    got = {r["i"]: r["key"] for r in window(rows, t)}
    assert got == {"yearly": "yearly@2027-02-01", "once": "once@2027-01-15", "two": "two@2027-02-10"}


def test_each_date_is_announced_once_and_a_yearly_duty_returns():
    rows = [row("yearly", "2010-02-01", n=12)]
    t = date(2026, 12, 31)
    known = set(sa.nys_state(set(), window(rows, t), t))
    later = date(2027, 1, 28)
    assert [r for r in window(rows, later) if r["key"] not in known] == []
    nxt = date(2028, 1, 2)
    assert [r["key"] for r in window(rows, nxt) if r["key"] not in known] == ["yearly@2028-02-01"]
    assert sa.nys_state(known, window(rows, nxt), nxt) == ["yearly@2028-02-01"]


def test_the_stored_timeline():
    t = date.fromisoformat(json.loads((REAL / "deadlines_ahead.json").read_text())["as_of"])
    rows, full = sa.load_nys_upcoming(t, t + timedelta(days=45))
    assert len(rows) > 50 and len(full) > 500
    assert len({r["key"] for r in rows}) == len(rows) and all(r["ln"].startswith("Chapter ") and r["n"] != 1 if r.get("n") else True for r in rows)


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_")]
    for f in tests:
        f()
    print("%d passed, 0 failed" % len(tests))
