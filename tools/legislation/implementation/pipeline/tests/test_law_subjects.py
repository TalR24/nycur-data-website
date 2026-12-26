"""Standing check for data/law_subjects.json (Dec 25 2026). Stdlib only.
The committed file must pass, and each injected failure must be caught.
Run: python3 tools/legislation/implementation/pipeline/tests/test_law_subjects.py"""
import copy, json, os, sys, tempfile, shutil
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import law_subjects as ls

DOC = ls.load(); IDS = ls.law_ids()


# A law the monthly step has not reached yet has no subject. That is a tracked count in
# validate_obligations.py (law_without_subject), never a failure here, so the tests run on the laws that have one.
IDS = [m for m in IDS if m in DOC['laws']]


def errs_after(change):
    d = copy.deepcopy(DOC); change(d); return ls.check(d, IDS)[0]


def test_committed_file_passes():
    errs, _ = ls.check(DOC, IDS)
    assert not errs, errs[:5]
    assert len(IDS) >= 2000   # a wiped or truncated file fails here


def test_law_without_subject_fails():
    first = IDS[0]
    errs = errs_after(lambda d: d['laws'].pop(first))
    assert errs == [f'{first}: law has no subject'], errs


def test_new_law_in_laws_json_fails():
    errs, _ = ls.check(DOC, IDS + ['99999999'])
    assert errs == ['99999999: law has no subject'], errs


def test_bad_entries_fail():
    m = IDS[1]
    cases = {
        'off list': lambda d: d['laws'][m].update(primary='Housing'),
        'three secondary': lambda d: d['laws'][m].update(primary='Health', secondary=['Schools', 'Jails', 'Policing']),
        'primary as secondary': lambda d: d['laws'][m].update(primary='Health', secondary=['Health']),
        'No subject as secondary': lambda d: d['laws'][m].update(primary='Health', secondary=['No subject']),
        'bad tag': lambda d: d['laws'][m].update(topic_tags=['bike lanes']),
        'bad flag': lambda d: d['laws'][m].update(flags=['odd']),
        'no confidence': lambda d: d['laws'][m].update(confidence=None),
        'stray law': lambda d: d['laws'].update({'1': dict(d['laws'][m])}),
    }
    for name, change in cases.items():
        assert errs_after(change), f'not caught: {name}'


def test_near_misses_pass():
    m = IDS[1]
    assert not errs_after(lambda d: d['laws'][m].update(primary='No subject', secondary=[], topic_tags=[], flags=[]))
    assert not errs_after(lambda d: d['laws'][m].update(primary='Health', secondary=['Schools', 'Jails'], topic_tags=['lead'], flags=['single_property_transfer']))


def test_ingest_refuses_bad_answers_and_adds_good_ones():
    tmp = tempfile.mkdtemp()
    try:
        path = os.path.join(tmp, 'law_subjects.json'); d = copy.deepcopy(DOC); gone = IDS[2]; d['laws'].pop(gone)
        json.dump(d, open(path, 'w')); os.makedirs(os.path.join(tmp, 'p', 'results'))
        json.dump([gone], open(os.path.join(tmp, 'p', 'ids.json'), 'w'))
        ans = os.path.join(tmp, 'p', 'results', 'packet_01.json')
        json.dump([{'matter_id': gone, 'primary': 'Housing', 'confidence': 'high'}], open(ans, 'w'))
        assert ls.ingest(os.path.join(tmp, 'p'), path) == 1
        assert gone not in json.load(open(path))['laws']
        json.dump([], open(ans, 'w'))   # an unanswered law is left for the next run and blocks nothing
        assert ls.ingest(os.path.join(tmp, 'p'), path) == 0
        assert gone not in json.load(open(path))['laws']
        json.dump([{'matter_id': gone, 'primary': 'Health', 'secondary': ['Schools'], 'confidence': 'medium', 'note': 'x'}], open(ans, 'w'))
        assert ls.ingest(os.path.join(tmp, 'p'), path) == 0
        got = json.load(open(path))
        assert got['laws'][gone] == {'primary': 'Health', 'secondary': ['Schools'], 'topic_tags': [], 'flags': [], 'confidence': 'medium'}, got['laws'][gone]
        assert not ls.check(got, IDS)[0]
    finally:
        shutil.rmtree(tmp)


def test_criteria_text_carries_every_subject_and_rule():
    t = ls.criteria_text(DOC)
    assert all(s['name'] in t for s in DOC['subjects']) and all(r in t for r in DOC['rules'])


def test_page_options_and_methodology_examples_are_on_the_list():
    names = {s['name'] for s in DOC['subjects']}
    for f, key in (('obligations.json', 'obligations'), ('powers.json', 'powers')):
        rows = json.load(open(os.path.join(ls.DATA, f)))[key]
        shown = set()
        for o in rows:
            r = DOC['laws'].get(str(o['matter_id']))
            if r: shown.update([r['primary']] + (r.get('secondary') or []))
        shown.discard('No subject')
        assert shown and shown <= names, (f, shown - names)
    assert {'Homelessness and rental assistance', 'Schools', 'Housing conditions', 'Policing'} <= names
    assert len(names - {'No subject'}) == 40   # the methodology heading states the list size


if __name__ == '__main__':
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith('test_'):
            try: fn(); print('ok  ', name)
            except Exception as e: fails += 1; print('FAIL', name, repr(e)[:300])
    print(f'{sum(1 for n in globals() if n.startswith("test_")) - fails} passed, {fails} failed')
    sys.exit(1 if fails else 0)
