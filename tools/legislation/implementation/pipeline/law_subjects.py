"""Subjects for the Council trackers: one primary subject per law, kept in data/law_subjects.json,
apart from obligations.json and powers.json. The Duties Table, the Powers Table and the law page read the
file, and the monthly tracker refresh routine runs this script for new laws. Nothing here calls a model or
the API.

  validate                    exit 1 when a law in laws.json has no subject, or an entry breaks the list
  emit-packets DIR            packets for laws in laws.json that have no subject yet (the monthly step)
  ingest DIR                  check the answers in DIR/results/ and add them to data/law_subjects.json
  import FILE                 one-off: load a checked assigned.json from the pilot (replaces all entries)

Packet mode on the Max plan: subagents answer DIR/packet_NN.json into DIR/results/packet_NN.json,
reading DIR/criteria.md, which emit-packets writes from the list and rules stored in the data file."""
import json, sys, os, glob, collections, datetime

IMPL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(IMPL, 'data')
SUBJECTS_FILE = os.path.join(DATA, 'law_subjects.json')
FLAGS = {'single_property_transfer'}
KEEP = ('primary', 'secondary', 'topic_tags', 'flags', 'confidence')


def load(path=SUBJECTS_FILE):
    return json.load(open(path))


def law_ids(data_dir=DATA):
    return [str(l['matter_id']) for l in json.load(open(os.path.join(data_dir, 'laws.json')))['laws']]


def entry_errors(m, r, names, tags):
    errs = []
    if r.get('primary') not in names: errs.append(f'{m}: primary off the list: {r.get("primary")!r}')
    sec = r.get('secondary') or []
    if len(sec) > 2: errs.append(f'{m}: more than two secondary subjects')
    if any(s not in names or s == 'No subject' for s in sec): errs.append(f'{m}: secondary off the list: {sec}')
    if r.get('primary') in sec: errs.append(f'{m}: primary repeated as secondary')
    if len(set(sec)) != len(sec): errs.append(f'{m}: secondary repeated')
    if any(t not in tags for t in r.get('topic_tags') or []): errs.append(f'{m}: topic tag off the list')
    if any(f not in FLAGS for f in r.get('flags') or []): errs.append(f'{m}: unknown flag')
    if r.get('confidence') not in ('high', 'medium', 'low'): errs.append(f'{m}: confidence missing')
    return errs


def check(doc, ids):
    """Return (hard errors, info lines). A law with no subject is a hard error."""
    names = {s['name'] for s in doc['subjects']}; tags = set(doc['topic_tags']); laws = doc['laws']
    errs = [f'{m}: law has no subject' for m in ids if m not in laws]
    errs += [f'{m}: subject stored for a law that is not in laws.json' for m in laws if m not in set(ids)]
    for m, r in laws.items(): errs += entry_errors(m, r, names, tags)
    if 'No subject' not in names: errs.append('the list has no "No subject" value')
    used = collections.Counter(r.get('primary') for r in laws.values())
    info = [f'{len(laws)} laws with a subject, {len(ids)} laws in laws.json',
            f'No subject: {used["No subject"]} | low confidence: {sum(1 for r in laws.values() if r.get("confidence") == "low")}',
            'subjects with no law: ' + (', '.join(sorted(n for n in names if not used[n])) or 'none')]
    return errs, info


def criteria_text(doc):
    out = ['# Subject criteria for the Council trackers', '', '## Subjects']
    out += [f'{i}. **{s["name"]}.** {s["definition"]}' for i, s in enumerate(doc['subjects'], 1)]
    out += ['', '## Rules'] + [f'{i}. {r}' for i, r in enumerate(doc['rules'], 1)]
    out += ['', '## Answer format, per law',
            '`matter_id`, `primary` (one subject name exactly as written above), `secondary` (zero to two subject names), '
            '`topic_tags` (usually empty), `flags` (usually empty; the only flag is `single_property_transfer`), '
            '`confidence` (`high`, `medium` or `low`), `note` (one line, required when confidence is not high).']
    return '\n'.join(out) + '\n'


def packets(ids, data_dir=DATA):
    laws = {str(l['matter_id']): l for l in json.load(open(os.path.join(data_dir, 'laws.json')))['laws']}
    duties = collections.defaultdict(list); powers = collections.defaultdict(list)
    for o in json.load(open(os.path.join(data_dir, 'obligations.json')))['obligations']:
        duties[str(o['matter_id'])].append(f"{o['agency']}: {o['action_summary']}")
    for o in (json.load(open(os.path.join(data_dir, 'powers.json'))).get('powers') or []):
        powers[str(o['matter_id'])].append(f"{o.get('agency')}: {o.get('action_summary')}")
    return [{'matter_id': m, 'law': laws[m].get('law_number_display') or laws[m].get('file_number'),
             'year': (laws[m].get('enactment_date') or '')[:4], 'committee': laws[m].get('committee'),
             'title': laws[m].get('title'), 'summary': laws[m].get('summary') or '',
             'duties': duties[m][:30], 'duties_total': len(duties[m]), 'powers': powers[m][:15], 'powers_total': len(powers[m]),
             'law_text_file': os.path.join(IMPL, 'pipeline', 'cache', 'text', m + '.txt')} for m in ids]


def emit(out_dir, size=30):
    doc = load(); todo = [m for m in law_ids() if m not in doc['laws']]
    os.makedirs(os.path.join(out_dir, 'results'), exist_ok=True)
    open(os.path.join(out_dir, 'criteria.md'), 'w').write(criteria_text(doc))
    pk = packets(todo)
    for i in range(0, len(pk), size):
        json.dump(pk[i:i + size], open(os.path.join(out_dir, f'packet_{i // size + 1:02d}.json'), 'w'), indent=1, ensure_ascii=False)
    json.dump(todo, open(os.path.join(out_dir, 'ids.json'), 'w'))
    print(f'{len(todo)} laws without a subject, {-(-len(todo) // size)} packets in {os.path.abspath(out_dir)}')
    print(f'answers go to {os.path.abspath(os.path.join(out_dir, "results"))}/packet_NN.json')


def ingest(in_dir, path=SUBJECTS_FILE):
    doc = load(path); names = {s['name'] for s in doc['subjects']}; tags = set(doc['topic_tags'])
    ids = set(json.load(open(os.path.join(in_dir, 'ids.json')))); rows = []
    for f in sorted(glob.glob(os.path.join(in_dir, 'results', 'packet_*.json'))): rows += json.load(open(f))
    seen = collections.Counter(str(r.get('matter_id')) for r in rows)
    unanswered = sorted(m for m in ids if m not in seen)   # left for the next run; counted by validate_obligations.py
    if unanswered: print(f'no answer for {len(unanswered)} laws, left without a subject: {", ".join(unanswered[:20])}')
    errs = [f'{m}: answered twice' for m, c in seen.items() if c > 1]
    errs += [f'{m}: not in the packets' for m in seen if m not in ids]
    for r in rows: errs += entry_errors(r.get('matter_id'), r, names, tags)
    if errs:
        print(f'ingest refused: {len(errs)} errors'); [print('  ', e) for e in errs[:40]]; return 1
    for r in rows:
        doc['laws'][str(r['matter_id'])] = {k: r.get(k) or ([] if k != 'confidence' else None) for k in KEEP} | {'primary': r['primary'], 'confidence': r['confidence']}
    doc['updated'] = datetime.date.today().isoformat()
    json.dump(doc, open(path, 'w'), indent=1, ensure_ascii=False)
    print(f'added {len(rows)} laws, {len(doc["laws"])} in the file'); return 0


def import_pilot(assigned, list_file, path=SUBJECTS_FILE):
    lst = json.load(open(list_file))
    doc = {'note': 'One primary subject per Council local law, with up to two secondary subjects. Read by the Duties Table, the Powers Table and the law page.',
           'list_approved': 'Tal, Dec 25 2026', 'updated': datetime.date.today().isoformat(),
           'subjects': lst['subjects'], 'topic_tags': lst['topic_tags'], 'rules': lst['rules'], 'laws': {}}
    for r in json.load(open(assigned)):
        doc['laws'][str(r['matter_id'])] = {'primary': r['primary'], 'secondary': r.get('secondary') or [],
                                            'topic_tags': r.get('topic_tags') or [], 'flags': r.get('flags') or [], 'confidence': r['confidence']}
    json.dump(doc, open(path, 'w'), indent=1, ensure_ascii=False)
    print(f'wrote {len(doc["laws"])} laws to {path}')


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'validate'
    if cmd == 'validate':
        errs, info = check(load(), law_ids())
        [print(i) for i in info]
        waiting = [e for e in errs if e.endswith(': law has no subject')]   # not a failure: the next run assigns them
        errs = [e for e in errs if e not in waiting]
        if waiting: print(f'laws without a subject yet: {len(waiting)}')
        print(f'HARD FAILURES: {len(errs)}'); [print('  ', e) for e in errs[:40]]
        return 1 if errs else 0
    if cmd == 'emit-packets': emit(argv[2]); return 0
    if cmd == 'ingest': return ingest(argv[2])
    if cmd == 'import': import_pilot(argv[2], argv[3]); return 0
    print(__doc__); return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
