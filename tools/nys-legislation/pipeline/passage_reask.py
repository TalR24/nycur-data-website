"""Second reading of flagged passages, for laws too long to re-ask whole (Tal, Dec 25 2026; B272).
A whole second reading REPLACES a law's answer and lost good records. This one can only ADD: an agent gets the flagged passages, the records
already held there, and returns the missing records plus a verdict on each stored record a check doubted. Additions go to
data/passage_additions.json and are appended after the law's own records at every ingest, so no stored record is lost or renumbered.

  passage_reask.py queue --out FLAGS.json              live flags of data/reask for laws deferred as too long
  passage_reask.py emit --flags FLAGS.json --tag TAG   packets + lists; prints the workflow args. --hide ID,ID hides stored records (a test)
  passage_reask.py judge --tag TAG                     screen the answers and write packets for an independent judge (one Opus agent per file)
  passage_reask.py apply --tag TAG [--night N]         store only the additions the judge calls real; list the changes it agrees with
  passage_reask.py snapshot / verify --out F           before and after the ingest: every stored record must still be stored
FLAGS.json: {law: [{"check", "sentence", "lead_in"?, "last_item"?} | {"check", "record": obligation_id}]}"""
import argparse, collections, json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import extract_duties as ed
import next_packet_batch as nb

DATA, ROOT = ed.DATA, ed.HERE / "cache" / "passages"
ADDITIONS = DATA / "passage_additions.json"
READ = DATA / "passages_read.json"          # {law: [flag keys]} already read this way, so a flag is sent once
PAD, JOIN, PACKET_CHARS = 1400, 700, 30000
RECORD_CHECKS = {"passive_subject_actor", "d_actor_unresolved", "condition_only_new_matter", "approver_as_actor", "compound_local_actor",
                 "joint_actor_single", "aid_recipient_as_actor", "identifiable_actor_unspecified", "municipality_defined_narrowly"}

NOTE = """
THIS RUN READS PASSAGES, NOT WHOLE LAWS. Each packet holds the passages of one long law where a check found something that may be missing or wrong.
The rules above decide what is a record. On top of them:
- Read every passage in full, not only the flagged sentence. Return in "obligations" ONLY records that are missing: a duty or power of a government body in these passages that is not in ALREADY RECORDED or SET ASIDE BY RULE, in any wording. An empty list is a normal answer: the check that raised a flag is wrong about half the time.
- Only new matter counts. In an amended section that is the text inside {{ }} or a change made by [deleted] text; text reprinted unchanged is never a record. A section of the act that amends nothing is all new.
- Not records: what a form, plan, report, notice or set of regulations must contain (it belongs to the duty to make it); factors to weigh; definitions; findings; a private party's own duty or right (applicants, insurers, employers, hospitals); a passive rule that names no body and directs none; a renamed term or a cross-reference fix; appropriation amounts; an exemption from tax.
- An application, claim or request that must be made on a form a body prescribes is the applicant's act, not a record.
- An added exception ("except", "unless", "shall not apply") is a record only when it frees a public body to act where an existing duty or ban stopped it: a power of that body with extends_existing true.
- One record per duty or power: a list item is its own record only when it is a separate act of the body.
- A quote is copied character for character from the passage as it reads after amendment, 10 to 60 words, never joined across "[ ... ]".
- "flags": one entry for EVERY numbered flag, saying "recorded" (you return it), "already" (a listed record covers it) or "not a record", with the reason in under 15 words.
- "checks": one entry for EVERY record under RECORDS TO CHECK. verdict "ok", "fix" or "not_a_record". With "fix", put only the corrected fields in "fields", from actor_resolved, provision_kind (duty or power), extends_existing. Choose fix or not_a_record only when the text plainly shows it.
"""
ANSWER_SCHEMA = {"type": "object", "required": ["obligations", "flags", "checks"], "properties": {
    "obligations": ed.SCHEMA_V2["properties"]["obligations"],
    "flags": {"type": "array", "items": {"n": "integer", "result": "recorded | already | not a record", "why": "string"}},
    "checks": {"type": "array", "items": {"id": "string", "verdict": "ok | fix | not_a_record", "fields": "object", "why": "string"}}}}


def load_stored(sessions=None):
    out = {}
    for y in sessions or ed.PILOT_SESSIONS:
        for folder, name in (("duties", "obligations"), ("powers", "powers")):
            for r in json.load(open(DATA / folder / ("%d.json" % y)))[name]:
                out.setdefault(r["matter_id"], []).append(r)
    return out


def load_dropped(sessions=None):
    out = {}
    for y in sessions or ed.PILOT_SESSIONS:
        for r in json.load(open(DATA / "dropped" / ("%d.json" % y)))["dropped"]:
            out.setdefault(r["matter_id"], []).append(r)
    return out


def flag_key(f):
    return f["check"] + ":" + (f.get("record") or ed.eo.alnum(f["sentence"])[:80])


def find(sentence, text):
    """Offsets of a flagged sentence: the whole of it, else its first or its last 60 characters."""
    clean = re.sub(r"\[[^\[\]]*\]", " ", sentence)
    for s in (sentence, clean, clean[:120], clean[:60], clean[-60:]):
        sp = ed.locate_span(s, text)
        if sp:
            return sp
    return None


def widen(a, b, text, pad=PAD):
    a, b = max(0, a - pad), min(len(text), b + pad)
    i, j = text.rfind("\n", 0, a), text.find("\n", b)
    return (i + 1 if i >= 0 and a - i < 3000 else a), (j if j >= 0 and j - b < 3000 else b)


def passages(spans, text):
    out = []
    for a, b in sorted(widen(a, b, text) for a, b in spans):
        if out and a - out[-1][1] < JOIN:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def queue_flags():
    """Live queue reasons of laws deferred for length. A sentence a stored or dropped record already quotes is settled and is not sent again."""
    late = {x["key"]: x.get("reason", "") for x in json.load(open(DATA / "deferred_skipped.json"))["laws"]}
    stored, dropped, out = load_stored(), load_dropped(), {}
    for y in ed.PILOT_SESSIONS:
        for law, entry in json.load(open(DATA / "reask" / ("%d.json" % y)))["laws"].items():
            if law not in late or nb.LONG_NOT_FIXABLE.search(late[law]):
                continue
            text = (ed.TEXT_MARKED / (law + ".txt")).read_text()
            held = [s for s in (ed.locate_span(r["quote"], text) for r in stored.get(law, []) + dropped.get(law, [])) if s]
            for r in nb.live_reasons(entry):
                for s in r.get("sentences") or []:
                    if r["check"] in RECORD_CHECKS:
                        q = ed.eo.alnum(s)
                        hit = next((x for x in stored.get(law, []) if ed.eo.alnum(x["quote"])[:60] == q[:60]), None)
                        if hit:
                            out.setdefault(law, []).append({"check": r["check"], "record": hit["obligation_id"]})
                        continue
                    sp = find(s, text)
                    if sp and not any(a < sp[1] and b > sp[0] for a, b in held):
                        out.setdefault(law, []).append({"check": r["check"], "sentence": s, **({"lead_in": r["lead_in"], "last_item": r["sentences"][-1]} if r.get("lead_in") else {})})
    done = json.load(open(READ)) if READ.exists() else {}
    out = {k: [f for f in v if flag_key(f) not in done.get(k, [])] for k, v in out.items()}
    return {k: v for k, v in out.items() if v}


def packets_of(law, flags, text, stored, dropped, hide=()):
    """[(packet body without the answer line, flag count, checked ids)] for one law, split at PACKET_CHARS of passage text."""
    stored = [r for r in stored if r["obligation_id"] not in hide]
    by_id, items, seen = {r["obligation_id"]: r for r in stored}, [], set()
    for f in flags:
        rec = by_id.get(f.get("record"))
        s = rec["quote"] if rec else f.get("sentence")
        sp = find(s, text) if s else None
        if not sp or (f.get("record") or sp) in seen:
            continue
        seen.add(f.get("record") or sp)
        span = [sp]
        lead, last = (find(f[k], text) if f.get(k) else None for k in ("lead_in", "last_item"))
        if lead and 0 <= sp[0] - lead[0] < 15000:
            span.append((lead[0], max(sp[1], last[1] if last and last[1] - lead[0] < 15000 else 0)))
        items.append((min(a for a, _ in span), max(b for _, b in span), f, s, rec))
    ps = passages([(a, b) for a, b, *_ in items], text)
    groups, size = [[]], 0
    for p in ps:
        if groups[-1] and size + p[1] - p[0] > PACKET_CHARS:
            groups.append([]); size = 0
        groups[-1].append(p); size += p[1] - p[0]
    meta = {k: law[k] for k in ("session", "print_no", "chapter_number", "chapter_year", "signed_date", "title")}
    out = []
    for g in groups:
        if not g:
            continue
        inside = lambda sp: sp and any(a <= sp[0] < b for a, b in g)
        body, lines, n, checks = [], [], 0, []
        for a, b in g:
            head = ed.section_of_span((a, a + 1), text)[0]
            body.append("--- PASSAGE" + (" (from the act section headed: %s)" % re.sub(r"\s+", " ", head)[:500] if head and head[:80] not in text[a:b] else "") + "\n" + text[a:b])
        for a, b, f, s, rec in items:
            if not inside((a, b)):
                continue
            if rec:
                checks.append(rec["obligation_id"])
            else:
                n += 1; lines.append("%d. %s" % (n, re.sub(r"\s+", " ", s)[:400]))
        show = lambda r: "- %s | %s | %s | extends_existing %s | %s" % (r["obligation_id"], r.get("kind"), r.get("agency_full") or r.get("agency"), str(bool(r.get("extends_existing"))).lower(), re.sub(r"\s+", " ", r["quote"])[:300])
        here = [r for r in stored if inside(ed.locate_span(r["quote"], text))]
        gone = [d for d in dropped if d.get("obligation_id") not in hide and inside(ed.locate_span(d.get("quote") or "", text))]
        out.append(("LAW: %s\n%s\n\nDEFINITIONS IN THE LAW:\n%s\n\nPASSAGES:\n%s\n\nALREADY RECORDED in these passages:\n%s\n\nSET ASIDE BY RULE (do not return):\n%s\n\nFLAGS (sentences a check found without a record):\n%s\n\nRECORDS TO CHECK:\n%s\n" % (
            law["key"], json.dumps(meta), ed.law_definitions.defining_sentences(text) or "(none found)", "\n\n[ ... ]\n\n".join(body),
            "\n".join(show(r) for r in here) or "(none)", "\n".join("- " + re.sub(r"\s+", " ", d["quote"])[:220] for d in gone) or "(none)",
            "\n".join(lines) or "(none)", "\n".join(checks) or "(none)"), n, checks))
    return out


def emit(flags, tag, hide=(), per_chunk=8):
    out = ROOT / tag
    (out / "results").mkdir(parents=True, exist_ok=True)
    (out / "rules.txt").write_text(ed.build_prompt(2)[0] + "\n" + NOTE + "\nANSWER FORMAT, for every packet: ONLY a JSON object matching this schema, written to the exact path on the packet's last line:\n" + json.dumps(ANSWER_SCHEMA) + "\n")
    sessions = sorted({int(k[:4]) for k in flags})
    signed = {l["key"]: l for l in ed.signed_laws(sessions)}
    stored, dropped, man, made = load_stored(sessions), load_dropped(sessions), {}, []
    for law in sorted(flags):
        text = (ed.TEXT_MARKED / (law + ".txt")).read_text()
        for i, (body, n, checks) in enumerate(packets_of(signed[law], flags[law], text, stored.get(law, []), dropped.get(law, []), hide), 1):
            name = "%s__p%d" % (law, i)
            p = out / (name + ".txt"); p.write_text(body + "\nANSWER: follow rules.txt and write ONLY the JSON object to the exact path %s\n" % (out / "results" / (name + ".json")))
            man[name] = {"law": law, "flags": n, "checks": checks}; made.append(p)
    (out / "manifest.json").write_text(json.dumps(man, indent=1)); (out / "flags.json").write_text(json.dumps(flags, ensure_ascii=False))
    lists = 0
    for i in range(0, len(made), per_chunk):
        (out / ("%03d.lst" % lists)).write_text("\n".join(map(str, made[i:i + per_chunk])) + "\n"); lists += 1
    return {"session": "passages " + tag, "rules": str(out / "rules.txt"), "dir": str(out), "count": lists}, {"laws": len(flags), "packets": len(made), "KB": sum(p.stat().st_size for p in made) // 1000,
            "flags": sum(m["flags"] for m in man.values()), "checks": sum(len(m["checks"]) for m in man.values())}


def read_answers(tag):
    """({law: [obligation]}, [(law, check)], [problems]). An answer must parse, fit the record schema and account for every flag and every check."""
    out, man = ROOT / tag, json.loads((ROOT / tag / "manifest.json").read_text())
    adds, checks, bad = collections.OrderedDict(), [], []
    for name, m in man.items():
        f = out / "results" / (name + ".json")
        try:
            raw = json.loads(f.read_text())
        except (FileNotFoundError, json.JSONDecodeError) as e:
            bad.append("%s: %s" % (name, type(e).__name__)); continue
        obs = raw.get("obligations")
        if not ed.eo.validate_against_schema({"effective_clause": {"kind": "other", "offset": None, "fixed_date": None, "text": ""}, "obligations": obs, "excluded_sentences": []}, ed.SCHEMA_V2):
            bad.append(name + ": records do not fit the schema"); continue
        if len(raw.get("flags") or []) < m["flags"]:
            bad.append("%s: %d of %d flags answered" % (name, len(raw.get("flags") or []), m["flags"]))
        if not set(m["checks"]) <= {c.get("id") for c in raw.get("checks") or []}:
            bad.append(name + ": a record to check has no verdict")
        adds.setdefault(m["law"], []).extend(obs)
        checks += [(m["law"], c) for c in raw.get("checks") or [] if c.get("id") in m["checks"]]
    return adds, checks, bad


def screen(law, obs, text, held, gone):
    """(kept, refused): refuses a quote not in the law, one a stored record already covers, and one a rule already set aside."""
    kept, refused, taken = [], [], [s for s in (ed.locate_span(q, text) for q in held) if s]
    out = [s for s in (ed.locate_span(q, text) for q in gone) if s]
    lap = lambda s, spans: any(min(s[1], b) - max(s[0], a) > 0.5 * min(s[1] - s[0], b - a) for a, b in spans)
    for o in obs:
        sp = ed.locate_span(o.get("quote") or "", text)
        why = "quote not in the law" if not sp else "already stored" if lap(sp, taken) else "set aside by rule" if lap(sp, out) else None
        if why:
            refused.append((why, o))
        else:
            kept.append(o); taken.append(sp)
    return kept, refused


JUDGE_NOTE = """You are an independent judge. Another reader proposes changes to a database of the duties and powers New York State laws give public bodies. Expect some to be wrong.
Read %s fully first: it decides what is a record, a duty, a power and an extension. Then judge every item below on its law text alone.
For a NEW item: verdict "real" (a duty or power of a public body, created or changed by new matter in {{ }} or by a [deletion], or in an act section that amends nothing, and not covered by a listed stored record), "not_real" or "duplicate".
For a CHANGE item (the reader says a stored record is wrong): verdict "agree" or "disagree".
Always give kind (duty or power), agency (the body that holds it, as the law names it) and extends_existing as the text supports them, and why in under 20 words.
Write ONLY a JSON array to %s, one entry per item: {"i": number, "verdict": "...", "kind": "duty|power", "agency": "...", "extends_existing": true|false, "why": "..."}.

"""


def proposals(tag):
    """Screened additions and doubted-record changes of a tag, in a fixed order: [{"i", "law", "new"| "check", ...}]."""
    adds, checks, bad = read_answers(tag)
    stored, dropped, out = load_stored(), load_dropped(), []
    held = json.load(open(ADDITIONS))["laws"] if ADDITIONS.exists() else {}
    refused_n = collections.Counter()
    for law, obs in adds.items():
        kept, refused = screen(law, obs, (ed.TEXT_MARKED / (law + ".txt")).read_text(), [r["quote"] for r in stored.get(law, [])] + [p["quote"] for p in held.get(law, [])], [d.get("quote") or "" for d in dropped.get(law, [])])
        refused_n.update(w for w, _ in refused); out += [{"law": law, "new": o} for o in kept]
    by_id = {r["obligation_id"]: r for rs in stored.values() for r in rs}
    out += [{"law": l, "check": c, "record": {k: by_id[c["id"]].get(k) for k in ("obligation_id", "quote", "kind", "agency", "actor_raw", "extends_existing")}} for l, c in checks if c["verdict"] != "ok" and c["id"] in by_id]
    for i, x in enumerate(out):
        x["i"] = i
    return out, refused_n, bad


def judge_packets(tag, per=35):
    d = ROOT / tag / "judge"; (d / "results").mkdir(parents=True, exist_ok=True)
    items, refused, bad = proposals(tag)
    (d / "items.json").write_text(json.dumps(items, indent=1, ensure_ascii=False))
    stored, files = load_stored(), []
    for n in range(0, len(items), per):
        f = d / ("%02d.txt" % (n // per)); body = []
        for x in items[n:n + per]:
            text = (ed.TEXT_MARKED / (x["law"] + ".txt")).read_text()
            o = x.get("new") or x["record"]; sp = ed.locate_span(o["quote"], text) or (0, 0)
            a, b = widen(*sp, text, 900)
            head = re.sub(r"\s+", " ", ed.section_of_span(sp, text)[0] or "")[:350]
            near = ["%s (%s, %s): %s" % (r["obligation_id"], r["kind"], r["agency"], r["quote"][:200]) for r in stored.get(x["law"], []) if (lambda s: s and s[0] < b and s[1] > a)(ed.locate_span(r["quote"], text))]
            what = ("NEW: %s of %s, extends_existing %s" % (o["provision_kind"], o["actor_resolved"], o["extends_existing"])) if "new" in x else "CHANGE to stored %s of %s, extends_existing %s: %s %s (%s)" % (o["kind"], o["agency"], o["extends_existing"], x["check"]["verdict"], json.dumps(x["check"].get("fields") or {}), x["check"].get("why"))
            body.append("### ITEM %d | %s\n%s\nQUOTE: %s\nACT SECTION: %s\nLAW TEXT: %s\nSTORED NEARBY:\n%s\n" % (x["i"], x["law"], what, o["quote"], head, text[a:b][:5000], "\n".join(near[:12]) or "(none)"))
        f.write_text(JUDGE_NOTE % (DATA.parent / "quality" / "criteria.md", d / "results" / (f.stem + ".json")) + "\n".join(body)); files.append(str(f))
    print(json.dumps({"items": len(items), "new": sum("new" in x for x in items), "refused": dict(refused), "problems": bad, "files": files}))


def apply_judged(tag, night, dry):
    """Store what the judge confirmed: additions with the judge's kind and extension, and agreed changes as a review list (pins are written by hand)."""
    d = ROOT / tag / "judge"; items = json.loads((d / "items.json").read_text()); v = {}
    for f in sorted((d / "results").glob("*.json")):
        v.update({x["i"]: x for x in json.loads(f.read_text())})
    missing = [x["i"] for x in items if x["i"] not in v]
    if missing:
        raise SystemExit("%d items have no verdict: %s" % (len(missing), missing[:20]))
    store = json.load(open(ADDITIONS)); n = collections.Counter(); differ = []
    for x in items:
        j = v[x["i"]]; n[("new " if "new" in x else "change ") + j["verdict"]] += 1
        if "new" in x and j["verdict"] == "real":
            o = {**x["new"], "provision_kind": j["kind"], "extends_existing": bool(j["extends_existing"]), "tag": night or tag}
            if ed.eo.alnum(j["agency"]) != ed.eo.alnum(o["actor_resolved"]):
                differ.append((x["i"], x["law"], o["actor_resolved"], j["agency"]))
            if o["quote"] not in [p["quote"] for p in store["laws"].get(x["law"], [])]:
                store["laws"].setdefault(x["law"], []).append(o)
    if not dry:
        ed.dump_atomic(store, ADDITIONS, indent=1, ensure_ascii=False)
        done = json.load(open(READ)) if READ.exists() else {}
        for law, fs in json.loads((ROOT / tag / "flags.json").read_text()).items():
            done[law] = sorted(set(done.get(law, [])) | {flag_key(f) for f in fs})
        ed.dump_atomic(done, READ, indent=0)
    print(dict(n)); print("agency named differently:"); [print("  ", d_) for d_ in differ]
    print("agreed changes:"); [print("  ", x["law"], json.dumps(x["record"]["obligation_id"]), x["check"]["verdict"], x["check"].get("fields"), "|", v[x["i"]]["agency"], v[x["i"]]["kind"], v[x["i"]]["why"]) for x in items if "check" in x and v[x["i"]]["verdict"] == "agree"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["queue", "emit", "judge", "apply", "snapshot", "verify"])
    for f in ("--out", "--flags", "--tag", "--night"):
        ap.add_argument(f)
    ap.add_argument("--hide", default=""); ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.cmd == "queue":
        q = queue_flags(); Path(a.out).write_text(json.dumps(q, indent=1, ensure_ascii=False))
        print(len(q), "laws", collections.Counter(f["check"] for v in q.values() for f in v))
    elif a.cmd == "emit":
        args, size = emit(json.load(open(a.flags)), a.tag, set(filter(None, a.hide.split(","))))
        print(json.dumps(args)); print(json.dumps(size))
    elif a.cmd == "judge":
        judge_packets(a.tag)
    elif a.cmd == "apply":
        apply_judged(a.tag, a.night, a.dry_run)
    else:
        now = {r["obligation_id"]: r["quote"] for rs in load_stored().values() for r in rs}
        if a.cmd == "snapshot":
            Path(a.out).write_text(json.dumps(now)); print(len(now), "records"); return
        old = json.load(open(a.out))
        quotes = collections.defaultdict(set)
        for i, q in now.items():
            quotes[i.rsplit("-", 1)[0]].add(ed.eo.alnum(q))
        lost = [i for i, q in old.items() if ed.eo.alnum(q) not in quotes[i.rsplit("-", 1)[0]]]
        moved = [i for i, q in old.items() if i not in lost and ed.eo.alnum(now.get(i, "")) != ed.eo.alnum(q)]
        print("before %d, after %d, new %d, lost %d, renumbered %d" % (len(old), len(now), len(set(now) - set(old)), len(lost), len(moved)))
        [print("  LOST %s %s" % (i, old[i][:120])) for i in lost[:60]]; [print("  RENUMBERED " + i) for i in moved[:20]]


if __name__ == "__main__":
    main()
