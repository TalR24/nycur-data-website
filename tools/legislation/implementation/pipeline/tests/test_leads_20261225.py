"""Dec 25 2026: the five SOFT lead-class checks (lead_classes.py) and the dated/undated merge. Run: python3 pipeline/tests/test_leads_20261225.py"""
import contextlib, io, json, os, sys, tempfile
from pathlib import Path
os.environ.setdefault("ANTHROPIC_API_KEY", "dummy")
P = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P))
import validate_obligations as vo
import extract_obligations as ex

CANDIDATES = P.parents[4] / "nycur-data-premium/planning/inbox/legislation_audit_20261225/candidate_ids.json"
NAMES = ("repeated_sentence_same_agency", "report_named_typed_otherwise", "presentation_typed_report",
         "report_contents_typed_report", "law_without_number")


def rec(oid, quote, kind="action", agency="Health", matter="1"):
    return {"obligation_id": oid, "matter_id": matter, "agency": agency, "quote": quote,
            "deliverable_type": kind, "kind": "duty", "quote_verified": True, "law_number_display": "Local Law 1 of 2026"}


def run_validator(records, laws, texts):
    """soft_detail from a real validator run over an injected data folder."""
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "text").mkdir()
        for mid, t in texts.items():
            (d / "text" / f"{mid}.txt").write_text(t)
        rows = [{"law_number_display": "Local Law 1 of 2026", "file_number": "Int 1", **l} for l in laws]
        (d / "obligations.json").write_text(json.dumps({"obligations": records, "laws": rows}))
        (d / "powers.json").write_text(json.dumps({"powers": []}))
        (d / "laws.json").write_text(json.dumps({"laws": rows}))
        old = vo.DATA, vo.TEXT, sys.argv
        vo.TEXT, sys.argv = d / "text", ["v", "--data-dir", str(d), "--json", str(d / "out.json")]
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                vo.main()
        finally:
            vo.DATA, vo.TEXT, sys.argv = old
        return json.loads((d / "out.json").read_text())["soft_detail"], out.getvalue()


LONG = "The department shall inspect every such building at least once a year."
SUBMIT = "The department shall submit to the mayor and the speaker of the council an annual report on inspections."
SHORT = "shall inspect every building now"   # under 40 alnum characters


def test_checks_injected():
    law = {"matter_id": "1", "law_number": "1"}
    records = [
        rec("a1", LONG), rec("a2", LONG),
        rec("near-a1", SHORT, agency="Parks"), rec("near-a2", "The commissioner " + SHORT + ".", agency="Parks"),
        rec("b1", SUBMIT, agency="Buildings"),
        rec("twin-report", SUBMIT, "report", agency="Finance"), rec("twin-post", SUBMIT, agency="Finance"),
        rec("c1", "The commissioner shall testify before the council each year.", "report"),
        rec("near-c", "The commissioner shall testify on the report before the council.", "report"),
        rec("d1", "Such report shall include the number of inspections.", "report"),
        rec("near-d", "Such report shall be submitted to the mayor.", "report"),
    ]
    laws = [law, {"matter_id": "2", "law_number": "", "law_number_display": "", "file_number": "Int 2"},
            {"matter_id": "3", "law_number": "", "law_number_display": "", "file_number": "Int 3"}]
    soft, out = run_validator(records, laws, {"2": "takes effect upon being submitted for the approval of the\n qualified electors",
                                              "3": "takes effect immediately"})
    ids = lambda name: [line.split(":")[0] for line in soft.get(name, [])]
    assert soft["repeated_sentence_same_agency"] == [
        "a1 + a2 (Local Law 1 of 2026): identical",
        # a submit-and-post twin is still one sentence stored twice, as in the reference logic
        "twin-report + twin-post (Local Law 1 of 2026): identical"], soft["repeated_sentence_same_agency"]
    assert ids("report_named_typed_otherwise") == ["b1"]
    assert ids("presentation_typed_report") == ["c1"]
    assert ids("report_contents_typed_report") == ["d1"]
    assert soft["law_without_number"] == ["matter 2 (Int 2): effect depends on a vote of the electors", "matter 3 (Int 3)"]
    assert "INFO: 11 duty records" in out and "records beyond the first for a sentence stored more than once" in out


def test_contained_pair():
    pairs = vo.lead_classes.repeated_sentence_pairs([rec("x", LONG), rec("y", "In addition, " + LONG)])
    assert [p[0] for p in pairs] == ["contained"]


def dated(quote, date="", recurrence="annual", text=""):
    return {"agency": "Health", "deliverable_type": "report", "quote": quote, "deadline_kind": "fixed_date",
            "deadline_date": date, "recurrence": recurrence, "deadline_text": text}


def test_merge_dated_undated():
    for first, second in ((dated("No later than December 18, " + LONG), dated(LONG, "2026-12-18", text="Dec 18")),
                          (dated(LONG, "2026-12-18", text="Dec 18"), dated("No later than December 18, " + LONG))):
        obs = [first, second]
        assert ex.merge_split_list_duplicates(obs) == 1
        assert obs[0]["quote"].startswith("No later") and obs[0]["deadline_date"] == "2026-12-18"
        assert obs[0]["deadline_text"] == "Dec 18"


def test_merge_still_blocked():
    for a, b in ((dated(LONG, "2026-12-18"), dated("Also " + LONG, recurrence="semiannual")),
                 (dated(LONG, "2026-12-18"), dated("Also " + LONG, "2027-12-18"))):
        obs = [a, b]
        assert ex.merge_split_list_duplicates(obs) == 0 and len(obs) == 2


def test_merge_dropped_record_takes_nothing_more():
    # a is absorbed by b; c, dated differently from b, must not be absorbed by the dropped a
    a, b, c = dated("Also " + LONG), dated("And also " + LONG, "2026-12-18"), dated(LONG, "2027-01-01")
    obs = [a, b, c]
    assert ex.merge_split_list_duplicates(obs) == 1 and obs == [b, c]


def test_class_a_stays_within_one_law():
    pairs = vo.lead_classes.repeated_sentence_pairs([rec("x", LONG, matter="1"), rec("y", LONG, matter="2")])
    assert pairs == [], pairs


def test_class_b_edges():
    lc = vo.lead_classes
    flag = lambda o: lc.report_named_typed_otherwise(o, set())  # no twin, so each condition stands alone
    assert flag(rec("b", SUBMIT))
    assert flag(rec("report-first", "The department shall submit a report to the mayor on inspections.")), "report-first order"
    assert not flag(rec("typed-report", SUBMIT, "report")), "typed report"
    assert not flag(dict(rec("reprint", SUBMIT), quotes_restated_text=True)), "reprint"
    assert not flag(rec("copy", "The department shall submit to the mayor a copy of the report on inspections.")), "copy of the report"


def test_class_c_needs_report_type():
    assert not vo.lead_classes.presentation_typed_report(rec("c", "The commissioner shall testify before the council each year."))


def test_class_d_edges():
    flag = vo.lead_classes.report_contents_typed_report
    contents = "Such report shall include the number of inspections."
    assert flag(rec("d", contents, "report"))
    assert not flag(rec("typed-action", contents)), "typed action"
    assert not flag(rec("typed-action-item", "the number of inspections;")), "typed action list item"
    assert flag(rec("item", "the number of inspections;", "report")), "bare list item"
    assert not flag(rec("submits", "Such report shall include the number of inspections and the commissioner shall post it.",
                        "report")), "submitting verb"
    briefing = rec("class-c", "Such briefing shall be disaggregated by borough.", "report")
    assert vo.lead_classes.presentation_typed_report(briefing)
    assert not flag(briefing), "class C record"


def test_law_needs_both_number_fields():
    missing = vo.lead_classes.missing_law_number
    assert not missing({"law_number": "5", "law_number_display": "Local Law 5 of 2026"})
    assert missing({"law_number": "5", "law_number_display": ""})
    assert missing({"law_number": "", "law_number_display": "Local Law 5 of 2026"})


def test_merge_blocked_by_deadline_kind():
    obs = [dated(LONG, "2026-12-18"), dict(dated("Also " + LONG), deadline_kind="relative")]
    assert ex.merge_split_list_duplicates(obs) == 0 and len(obs) == 2


def test_merge_keeps_survivor_deadline_text():
    obs = [dated("Also " + LONG, text="by year end"), dated(LONG, "2026-12-18", text="Dec 18")]
    assert ex.merge_split_list_duplicates(obs) == 1
    assert obs[0]["deadline_date"] == "2026-12-18" and obs[0]["deadline_text"] == "by year end", obs


FIXTURE = Path(__file__).with_name("fixture_leads_20261225.json")


def test_lead_records_fixture():
    """The seven records and one law behind the leads, frozen as they stood on Dec 25 2026,
    so a later data fix cannot break this test."""
    lc = vo.lead_classes
    fx = json.loads(FIXTURE.read_text())
    obs = fx["records"]
    keys = lc.report_keys(obs)
    pairs = [{a["obligation_id"], b["obligation_id"]} for _, a, b in lc.repeated_sentence_pairs(obs)]
    assert {"6566079-20", "6566079-111"} in pairs, pairs
    assert [o["obligation_id"] for o in obs if lc.report_named_typed_otherwise(o, keys)] == ["3458227-01"]
    assert {o["obligation_id"] for o in obs if lc.presentation_typed_report(o)} == {"4725354-17", "4725354-18"}
    assert {o["obligation_id"] for o in obs if lc.report_contents_typed_report(o)} == {"7717530-ov01", "5656484-01"}
    assert [l["matter_id"] for l in fx["laws"] if lc.missing_law_number(l)] == ["6702301"]
    two = [dict(o) for o in obs if o["obligation_id"] in ("6566079-20", "6566079-111")]
    assert ex.merge_split_list_duplicates(two) == 1 and two[0]["deadline_date"] == "2026-12-18", two


def test_flagged_contents_record_is_not_screened_again():
    import lead_classes as lc
    o = {"deliverable_type": "report", "quote": "such report shall include the number of complaints received"}
    assert lc.report_contents_typed_report(o)
    assert not lc.report_contents_typed_report(dict(o, amends_existing_report=True))


def test_set_where_picks_one_of_two_records_sharing_a_sentence():
    import extract_obligations as X
    q = "The board shall meet at least 2 times per year and shall hold an annual public hearing"
    recs = [{"obligation_id": "9-01", "matter_id": "9", "agency": "DEP", "quote": q, "deliverable_type": "other", "recurrence": "semiannual"},
            {"obligation_id": "9-02", "matter_id": "9", "agency": "DEP", "quote": q, "deliverable_type": "outreach or education", "recurrence": "semiannual"}]
    ov = {"9": {"add": [], "remove": [], "set": [{"quote_prefix": q, "agency": "DEP", "where": {"deliverable_type": "outreach or education"}, "fields": {"recurrence": "annual"}}]}}
    for _ in range(2):
        _, rep = X.apply_record_overrides(recs, "9", ov)
        assert [r["recurrence"] for r in recs] == ["semiannual", "annual"] and not rep, (recs, rep)
    ov["9"]["set"][0]["where"] = {"deliverable_type": "report"}
    _, rep = X.apply_record_overrides(recs, "9", ov)
    assert rep and rep[0]["status"] == "stale", rep


def test_reports_without_filing_counts_only_counted_reports():
    import extract_obligations as X
    recs = [{"deliverable_type": "report"}, {"deliverable_type": "report", "filing": {"status": "overdue"}},
            {"deliverable_type": "report", "amends_existing_report": True}, {"deliverable_type": "report", "amends_existing_report": True, "filing": {"status": "current"}},
            {"deliverable_type": "other", "filing": {"status": "never filed"}}]
    assert X.report_counts(recs) == (2, 2) and X.reports_without_filing(recs) == 1


def test_judged_records_leave_the_screens_and_return_when_the_type_changes():
    import lead_classes as lc
    o = {"matter_id": "9", "agency": "DOT", "deliverable_type": "report", "quote": "such report shall include the number of complaints received"}
    b = dict(o, quote="such report shall include the number of complaints received and closed")
    saved = lc._JUDGED
    try:
        lc._JUDGED = {}
        assert lc.report_contents_typed_report(o) and len(lc.repeated_sentence_pairs([o, b])) == 1
        lc._JUDGED = {"report_contents_typed_report": {lc.record_key(o)}, "repeated_sentence_same_agency": {lc.pair_key(b, o)}}
        assert not lc.report_contents_typed_report(o) and lc.repeated_sentence_pairs([o, b]) == []
        assert lc.report_contents_typed_report(dict(o, agency="DEP"))          # another agency's copy is unread
        assert lc.repeated_sentence_pairs([o, dict(b, quote=b["quote"] + " each year")])  # a different pair is unread
    finally:
        lc._JUDGED = saved


def test_off_list_deadline_kind_without_a_date_becomes_none():
    for kind in (None, "annual", "event", "ongoing"):
        o = {"deadline_kind": kind, "deadline_date": None, "deadline_text": "on an annual basis"}
        assert ex.normalize_deadline_kind(o) and o["deadline_kind"] == "none" and o["deadline_text"]
    dated = {"deadline_kind": "annual", "deadline_date": "2020-01-01"}
    assert not ex.normalize_deadline_kind(dated) and dated["deadline_kind"] == "annual"   # left for a reader
    ok = {"deadline_kind": "fixed_date", "deadline_date": None}
    assert not ex.normalize_deadline_kind(ok)


def test_same_sentence_in_two_sections_is_not_merged():
    q = "No later than March 1, 2017 and every March 1 thereafter, the department shall publish a report which shall include:"
    base = {"agency": "NYPD", "deliverable_type": "report", "deadline_kind": "fixed_date", "deadline_date": "2017-03-01", "recurrence": "annual"}
    two = [dict(base, quote=q, citation="NYC Admin. Code § 14-165(c)"), dict(base, quote="d. AED report. " + q, citation="NYC Admin. Code § 14-165(d)")]
    assert ex.merge_split_list_duplicates(two) == 0 and len(two) == 2
    same = [dict(base, quote=q, citation="NYC Admin. Code § 14-165(c)"), dict(base, quote="c. " + q, citation="Section 14-165")]
    assert ex.merge_split_list_duplicates(same) == 1          # a prefix names the same section
    blank = [dict(base, quote=q, citation=""), dict(base, quote="c. " + q, citation="NYC Admin. Code § 14-165(c)")]
    assert ex.merge_split_list_duplicates(blank) == 1         # no citation on one side: the old rule


def test_keep_one_remove_is_idempotent():
    """A remove with "keep": 2 run twice keeps the survivor (the second run sees one record)."""
    import extract_obligations as X
    recs = [{"obligation_id": "9-01", "matter_id": "9", "agency": "DOT", "quote": "The department shall post the list"},
            {"obligation_id": "9-02", "matter_id": "9", "agency": "DOT", "quote": "The department shall post the list on its website each year"}]
    ov = {"9": {"set": [], "add": [], "remove": [{"quote_prefix": "The department shall post the list", "agency": "DOT", "keep": 2}]}}
    X.apply_record_overrides(recs, "9", ov)
    assert [r["obligation_id"] for r in recs] == ["9-02"], recs
    X.apply_record_overrides(recs, "9", ov)
    assert [r["obligation_id"] for r in recs] == ["9-02"], recs


def test_exact_remove_spares_a_near_identical_survivor():
    """Once the duplicate is gone, an exact remove must not take the record that reads almost the same."""
    import extract_obligations as X
    q = "The commissioner shall deny any application that is incomplete and shall notify the applicant in writing of the denial"
    recs = [{"obligation_id": "9-01", "matter_id": "9", "agency": "DOF", "quote": q + "."},
            {"obligation_id": "9-02", "matter_id": "9", "agency": "DOF", "quote": "c. " + q}]
    entry = {"quote_prefix": "c. " + q, "agency": "DOF"}
    for flag, left in ((True, ["9-01"]), (False, [])):
        r = [dict(x) for x in recs]; ov = {"9": {"set": [], "add": [], "remove": [dict(entry, exact=flag)]}}
        X.apply_record_overrides(r, "9", ov); assert [x["obligation_id"] for x in r] == ["9-01"], r
        X.apply_record_overrides(r, "9", ov); assert [x["obligation_id"] for x in r] == left, (flag, r)


def test_judged_type_and_flag_reach_an_override_added_record():
    """An add entry marked type_judged retypes the record it already created, and carries the amends flag."""
    import extract_obligations as X
    rec = {"obligation_id": "9-ov01", "matter_id": "9", "agency": "DOT", "quote": "The department shall submit a report", "deliverable_type": "other"}
    add = {"matter_id": "9", "agency": "DOT", "quote": "The department shall submit a report", "deliverable_type": "report", "amends_existing_report": True}
    recs = [dict(rec)]; added, _ = X.apply_record_overrides(recs, "9", {"9": {"set": [], "remove": [], "add": [dict(add)]}})
    assert not added and recs[0]["deliverable_type"] == "other" and recs[0]["amends_existing_report"] is True
    recs = [dict(rec)]; added, _ = X.apply_record_overrides(recs, "9", {"9": {"set": [], "remove": [], "add": [dict(add, type_judged=True)]}})
    assert not added and recs[0]["deliverable_type"] == "report" and "type_judged" not in recs[0]


def test_contingent_flag_only_for_listed_matter():
    assert ex.contingent_fields("6702301") == {"law_contingent": "voter approval"}
    assert ex.contingent_fields("1") == {}
    assert {"law_contingent"} <= ex._JOINED_KEYS


def test_reports_total_excludes_amending_records():
    report = {"deliverable_type": "report"}
    records = [report, dict(report, amends_existing_report=True), {"deliverable_type": "other", "amends_existing_report": True}]
    assert ex.report_counts(records) == (1, 1)


def test_standing_counts_leave_out_contingent():
    import build_static_snapshots as bss
    base = {"agency": "DOT", "agency_matched": True, "matter_id": "1", "recurrence": "annual", "obligation_id": "x",
            "deliverable_type": "report"}
    obs = [base, dict(base, law_contingent="voter approval"),
           dict(base, law_contingent="voter approval", law_sunset_date="2000-01-01")]
    got, old = {}, bss.put
    bss.put = lambda path, key, html: got.__setitem__(key, html)
    try:
        bss.build_workload({"obligations": obs})
        bss.build_timeline({"obligations": obs})
        bss.build_obligations_table({"obligations": obs})
    finally:
        bss.put = old
    assert (got["aw-recurring"], got["ot-recurring"], got["dt-cnt-recurring"]) == ("1", "1", "(1)"), got
    assert got["aw-lapsed"] == "" and got["ot-lapsed"] == "", got


if __name__ == "__main__":
    fs = [f for n, f in list(globals().items()) if n.startswith("test_")]
    failed = 0
    for f in fs:
        try:
            f()
            print("ok  ", f.__name__)
        except AssertionError as e:
            failed += 1
            print("FAIL", f.__name__, e)
    print("%d passed, %d failed" % (len(fs) - failed, failed))
    sys.exit(1 if failed else 0)
