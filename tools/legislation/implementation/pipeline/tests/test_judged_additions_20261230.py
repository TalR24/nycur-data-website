"""Quotes that hold only the object of a duty, and start dates a reader worked out (Dec 30 2026)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import judged_additions as ja  # noqa: E402
import quote_act as qa  # noqa: E402


def rec(**k):
    return {"matter_id": "1", "obligation_id": "1-01", "action_summary": "Include in the plan a description of activities.",
            "quote": "a description of the activities, programs and strategies", "effective_date": None, "deadline_kind": "none", "deadline_date": None, **k}


def test_which_quotes_need_a_reader():
    assert qa.needs_reader(rec())                                            # the object alone
    assert qa.needs_reader(rec(quote="in a form and manner approved by the commissioner"))
    assert qa.needs_reader(rec(action_summary="Provide a report on energy requirements.", quote="an analysis of energy performance requirements"))
    assert not qa.needs_reader(rec(quote="the plan shall include a description of the activities"))
    assert not qa.needs_reader(rec(quote="3. Include a description of the activities"))          # opens with the summary's verb


def test_the_month_of_may_grants_nothing():
    assert qa.needs_reader(rec(action_summary="Submit an annual report.", quote="Not later than May 15, 2018, and annually thereafter on or before May 15, a report including the total"))
    assert qa.needs_reader(rec(action_summary="Make a payment.", quote="six million dollars for the period May first, two thousand fourteen through March thirty-first"))
    assert not qa.needs_reader(rec(quote="the department may 30 days later inspect the site"))


def test_a_verb_counts_only_as_an_act():
    f = "Report the number of referrals."
    assert qa.needs_reader(rec(action_summary=f, quote="commencing with the report due April 1, the number of referrals"))          # "the report" is a noun
    assert qa.needs_reader(rec(action_summary="Determine the form of proof.", quote="proof in a form determined under this section"))          # no doer
    assert not qa.needs_reader(rec(action_summary="Determine the form of proof.", quote="proof in a form determined by the department"))
    assert not qa.needs_reader(rec(action_summary="Determine whether a violation was corrected.", quote="the commission, upon inspection, determines that such owner corrected the violation"))
    assert not qa.needs_reader(rec(action_summary="Submit a report.", quote="by October 1 of each year, submit an annual report to the speaker"))


def test_two_answers_for_one_key_stop_the_build():
    e = [{"key": "k", "id": "a", "effective_date": "2020-01-01"}, {"key": "k", "id": "b", "effective_date": "2021-01-01"}]
    for call in (lambda: ja.add_quote_leads([], e), lambda: ja.add_effective_dates([], [], e)):
        try:
            call()
        except ValueError:
            continue
        raise AssertionError("no error")


def test_a_corrected_date_replaces_the_one_this_file_gave():
    laws = [{"matter_id": "1", "effective_date": None}]
    r = rec()
    ja.add_effective_dates([r], laws, [{"key": qa.settled_key(r), "effective_date": "2021-05-01"}])
    ja.clear_researched_dates(laws)
    assert laws[0] == {"matter_id": "1", "effective_date": None}
    r = rec()          # a rebuild gives each record its law's date, blank again
    ja.add_effective_dates([r], laws, [{"key": qa.settled_key(r), "effective_date": "2021-08-01"}])
    assert (r["effective_date"], laws[0]["effective_date"]) == ("2021-08-01", "2021-08-01")
    kept = [{"matter_id": "2", "effective_date": "2019-01-01"}]
    ja.clear_researched_dates(kept)
    assert kept[0]["effective_date"] == "2019-01-01"          # a date the rule reader found stays


def test_a_settled_answer_ends_when_the_record_changes():
    r = rec()
    assert qa.open_records([r], {qa.settled_key(r)}) == []
    assert qa.open_records([rec(quote="a list of the activities")], {qa.settled_key(r)})
    assert qa.open_records([dict(r, quote_lead="The plan shall include:")], set()) == []


def test_lead_is_added_and_removed_with_its_entry():
    r = rec()
    e = [{"key": qa.settled_key(r), "lead": "The plan shall include:", "place": "joined"}]
    assert ja.add_quote_leads([r], e) == 1 and qa.shown(r).startswith("The plan shall include: a description")
    assert ja.add_quote_leads([r], []) == 0 and "quote_lead" not in r and "quote_lead_place" not in r


def test_date_fills_a_blank_and_never_replaces():
    a, b = rec(deadline_kind="on_effective_date"), rec(quote="x", effective_date="2020-01-01")
    es = [{"key": qa.settled_key(x), "effective_date": "2021-05-01"} for x in (a, b)]
    laws = [{"matter_id": "1", "effective_date": None}]
    assert ja.add_effective_dates([a, b], laws, es) == 1
    assert (a["effective_date"], a["deadline_date"], b["effective_date"]) == ("2021-05-01", "2021-05-01", "2020-01-01")
    assert laws[0]["effective_date"] is None                                 # two start dates, so the law page names none
    c = rec()
    assert ja.add_effective_dates([c], laws, [{"key": qa.settled_key(c), "effective_date": "2021-05-01"}]) == 1 and laws[0]["effective_date"] == "2021-05-01"


def test_stored_records_are_all_settled():
    d = ROOT / "data"
    recs = json.loads((d / "obligations.json").read_text())["obligations"] + json.loads((d / "powers.json").read_text())["powers"]
    left = qa.open_records(recs, set(json.loads((d / "quote_act_ok.json").read_text())["keys"]))
    assert len(left) <= 40, [r["obligation_id"] for r in left][:10]          # a month's new laws can bring a few before a reader settles them


def test_pages_print_the_words():
    for p in ("obligations-table", "powers-table", "law", "deadline-timeline"):
        s = (ROOT / p / "index.html").read_text()
        assert "function lawWords(o)" in s and "esc(o.quote)" not in s and "esc(p.quote)" not in s and "OUTSIDE" in s and "=== 'outside'" in s, p
