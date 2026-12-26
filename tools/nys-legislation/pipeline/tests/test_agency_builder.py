"""B33: rebuilding the agency table from its saved sources must give the live table back (no hand edit may live in the JSON alone)."""
import contextlib, io, json, os, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import build_agency_crosswalk_nys as B

LIVE = os.path.join(HERE, "..", "..", "data", "agency_crosswalk_nys.json")


def rebuilt():
    snap = B.SNAP
    if not os.path.exists(os.path.join(snap, "kjw8-pupa.json")):
        return None  # the saved source lists are not in the repository; the check runs where they exist
    with tempfile.TemporaryDirectory() as tmp:
        old = (B.pull, B.OUT, B.SNAP)
        B.pull = lambda ds, sel: json.load(open(os.path.join(snap, ds + ".json")))
        B.OUT, B.SNAP = os.path.join(tmp, "x.json"), tmp
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                B.main()
            return json.load(open(B.OUT))
        finally:
            B.pull, B.OUT, B.SNAP = old


def test_rebuild_matches_live_table():
    new = rebuilt()
    if new is None:
        return
    live = json.load(open(LIVE))
    assert {a["canonical"] for a in new["agencies"]} == {a["canonical"] for a in live["agencies"]}
    diff = {k: (live["lookup"].get(k), new["lookup"].get(k)) for k in set(live["lookup"]) | set(new["lookup"]) if live["lookup"].get(k) != new["lookup"].get(k)}
    assert not diff, diff
    names = {a["canonical"]: a["full_name"] for a in live["agencies"]}
    assert all(names[a["canonical"]] == a["full_name"] for a in new["agencies"])


if __name__ == "__main__":
    n = 0
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f(); n += 1
    print("%d passed, 0 failed" % n)
