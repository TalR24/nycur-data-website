"""Does the sentence a record quotes still stand in today's State law? (Tal, Dec 24 2026; pilot in quality/pilots/). No model: the Open Legislation API serves
each body of law whole, so a sentence is looked for in its cited section, then in the rest of that law.
Statuses: same (word for word), close (at least 85% of its four-word runs: usually a later date or a renumbered citation), moved (standing in another section),
reworded (40 to 85%), gone (under 40%: amended out, repealed or expired), future (its law has not taken effect). Records whose citation names no coded section
(act-only provisions, city codes) get no entry.
A fifth item is the day the State's own note says the provision ends ("* NB Repealed September 1, 2027"), when there is one.
Usage: current_text.py [--laws COR,EDN] [--out FILE]   writes data/current_text.json {"as_of", "records": {id: [status, lawId, section, quote mark]}, "counts", "unmapped"}"""
import argparse, collections, functools, json, re, sys, zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import deadline_rules  # noqa: E402

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data"
SESSIONS = range(2009, 2027, 2)
CITE = re.compile(r"(.+?)\s*§+\s*(\d[\w.]*(?:-[a-z0-9]+)*)", re.I)
ALIAS = {"cplr": "CVP", "civil practice law and rules": "CVP", "civil practice law rules": "CVP", "scpa": "SCP", "eptl": "EPT", "spca": "SCP", "vtl": "VAT"}


def norm(s):
    s = re.sub(r"\\n", "\n", s or "")
    return re.sub(r"\W+", " ", re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", s)).lower().strip()


MONTHS = "january february march april may june july august september october november december".split()
NOTE = re.compile(r"(?m)^\s*\*+\s*(NB [^\n]+(?:\n {2,}[a-z0-9][^\n]{0,60})?)?")
END_NOTE = re.compile(r"(?i)^NB (?:expire[sd]?|repealed|terminate[sd]?)(?: and (?:deemed )?repealed)? (%s) (\d{1,2}), ?(\d{4})" % "|".join(MONTHS))


@functools.lru_cache(maxsize=64)
def noted(text):
    """(the section's letters and digits run together, where each stands, [(start, end, day)] of the starred passages a State note ends)."""
    text = re.sub(r"\\n", "\n", text)
    at = [m.start() for m in re.finditer(r"[A-Za-z0-9]", text)]
    opens, spans, a, last, ended = [], [], None, 0, False
    for m in NOTE.finditer(text):
        if not m[1]:
            opens.append(m.start()); a = None
            continue
        d = END_NOTE.match(re.sub(r"\s+", " ", m[1]))
        if a is None or text[last:m.start()].strip() or (d and ended and opens):          # notes printed one after another speak of the same passage, until a second end
            a, ended = opens.pop() if opens else None, False
        last, ended = m.end(), ended or bool(d) or bool(re.match(r"(?i)NB effective until\b", m[1]))
        if d and a is not None:
            spans.append((a, m.end(), "%s-%02d-%02d" % (d[3], MONTHS.index(d[1].lower()) + 1, int(d[2]))))
    return "".join(text[i] for i in at).lower(), at, spans


def note_end(text, quote):
    """The day a State note ends the starred passage the quote stands in, else None. A passage opens with "* " and closes with "* NB ...". The words may also stand
    in a second version of the passage that follows, so every copy counts: one copy with no end means the duty goes on."""
    if "NB" not in (text or ""):
        return None
    flat, at, spans = noted(text)
    if not spans:
        return None
    w = re.findall(r"[a-z0-9]+", re.sub(r"\{\{|\}\}", "", quote).lower())
    runs = ["".join(w[i:i + 5]) for i in range(max(1, len(w) - 4))]
    copies = collections.Counter()          # how many of the quote's runs stand in each passage, by the notes that end it
    for x in runs:
        found, p = set(), flat.find(x)
        while p >= 0:
            found.add(tuple(k for k, (a, z, _) in enumerate(spans) if a <= at[p] <= z)); p = flat.find(x, p + 1)
        copies.update(found)
    if not copies:
        return None
    most = max(copies.values())
    days = [min((spans[k][2] for k in c), default=None) for c, n in copies.items() if n >= 0.85 * most]
    return None if None in days else max(days)


TENS = re.compile(r"(?i)(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)\W*$")


def date_words_stand(text, words):
    """Whether the deadline's own words still stand in the section. The duty's sentence can stay the same while a later law moves the date in the lead above it."""
    raw = re.sub(r"\\n", "\n", text)
    flat, at, _ = noted(text)

    def stands(x, cut=None):
        w = "".join(re.findall(r"[a-z0-9]+", x.lower()))
        p = flat.find(w[:cut])
        while p >= 0:
            after = raw[at[p + len(w[:cut]) - 1] + 1:][:20]
            if cut and len(w) > cut or not re.match(r"[A-Za-z0-9]", after) and not (TENS.search(x) and re.match(r"(?i)[-\s]*(?:one|two|three|four|five|six|seven|eight|nine)\b", after)):
                return True          # "two thousand twenty" does not stand in "two thousand twenty-five", nor "June 1" in "June 15"
            p = flat.find(w[:cut], p + 1)
        return not w
    words = re.sub(r"\{\{|\}\}", "", words or "")
    return all(stands(x, 70) for x in words.split("...")) and all(stands(m[0]) for m in deadline_rules.FULL.finditer(re.sub(r"\s+", " ", words)))


def mark(quote):
    """Ties a result to its sentence: a re-ask can give the same id to another one."""
    return "%08x" % zlib.crc32((quote or "").encode("utf-8"))


def name_key(s):
    s = re.sub(r"&", " and ", (s or "").lower())
    s = re.sub(r"\b(?:new york state|new york|the|state)\b", " ", s)
    return re.sub(r"[^a-z]", "", re.sub(r"\b(?:law|act|and)\b", " ", s))


def law_index(items):
    idx = {}
    for x in items:
        idx.setdefault(name_key(x["name"]), x["lawId"])
    return idx


def law_of(cite, idx):
    """(law id, section) of a citation such as 'Education Law § 921-a(3)', or (None, name) when the name is no coded law."""
    m = CITE.match(cite or "")
    if not m:
        return None, None
    name = re.sub(r"\s+", " ", m[1]).strip(" ,(").lower()
    return (ALIAS.get(re.sub(r"[^a-z ]", "", name).strip()) or idx.get(name_key(name))), m[2].upper() if idx else None


def grams(words):
    return {" ".join(words[i:i + 4]) for i in range(max(1, len(words) - 3))}


class Law:
    def __init__(self, tree):
        self.active, self.sec = (tree.get("lawVersion") or {}).get("activeDate"), collections.OrderedDict()
        self.raw = {}
        stack = [tree["documents"]]
        while stack:
            n = stack.pop()
            if n.get("docType") == "SECTION" and not n.get("repealed"):
                self.sec[n["locationId"].upper()] = " %s " % norm(n.get("text"))
                self.raw[n["locationId"].upper()] = n.get("text") or ""
            stack += reversed((n.get("documents") or {}).get("items") or [])
        self.by_gram = collections.defaultdict(set)
        for k, t in self.sec.items():
            for g in grams(t.split()):
                self.by_gram[g].add(k)

    def score(self, q, k):
        t = self.sec[k]
        return 1.0 if " %s " % q in t else sum(k in self.by_gram.get(g, ()) for g in grams(q.split())) / len(grams(q.split()))

    def end(self, quote, k):
        """The State's end note for a quote found in section k. Laws print twin sections under one number (Nassau's and Suffolk's § 1111-b): when the same words
        stand in twins whose notes differ, a day that has passed is given, so that a reader settles which one it is, and otherwise none."""
        q, base = norm(quote), k.split("*")[0]
        twins = {note_end(self.raw[s], quote) for s in self.sec if s.split("*")[0] == base and self.score(q, s) >= self.score(q, k)}
        if len(twins) == 1:
            return twins.pop()
        past = [d for d in twins if d and d < date.today().isoformat()]
        return min(past) if past else None

    def find(self, quote, sec):
        """(status, section) of a quote cited to sec; a section number may be shared by several texts (99-N*2)."""
        q = norm(quote)
        here = [k for k in self.sec if k == sec or k.split("*")[0] == sec]
        best = max(((self.score(q, k), k) for k in here), default=(0, None))
        if best[0] >= 1:
            return "same", best[1]
        if best[0] >= .85:
            return "close", best[1]
        if len(q.split()) >= 10:                    # a shorter sentence can stand in many sections by chance
            c = collections.Counter(k for g in grams(q.split()) for k in self.by_gram.get(g, ()))
            for k, _ in sorted(c.items(), key=lambda x: (-x[1], x[0]))[:3]:          # ties in a fixed order, so two runs give the same answer
                if k not in here and self.score(q, k) >= .85:
                    return "moved", k
        return ("reworded" if best[0] >= .4 else "gone"), best[1]


def main(argv=None):
    sys.path.insert(0, str(HERE)); import openleg
    ap = argparse.ArgumentParser(); ap.add_argument("--laws"); ap.add_argument("--out", default=str(DATA / "current_text.json")); a = ap.parse_args(argv)
    idx = law_index(openleg.get("/api/3/laws", {"limit": 1000})["result"]["items"])
    todo, unmapped, total = collections.defaultdict(list), collections.Counter(), 0
    for y in SESSIONS:
        for k, key in (("duties", "obligations"), ("powers", "powers")):
            for r in json.load(open(DATA / k / ("%d.json" % y)))[key]:
                total += 1
                lid, sec = law_of(r.get("citation"), idx)
                if lid:
                    todo[lid].append((r, sec))
                elif sec:
                    unmapped[CITE.match(r["citation"])[1][:60]] += 1
    out, today, active, moved_dates = {}, date.today().isoformat(), {}, []
    ids = sorted(todo if not a.laws else set(a.laws.split(",")) & set(todo))
    pool = ThreadPoolExecutor(max_workers=3)          # the API allows 4 requests in flight per key
    trees = pool.map(lambda lid: openleg.get("/api/3/laws/" + lid, {"full": "true"})["result"], ids)
    for lid, tree in zip(ids, trees):
        law = Law(tree); active[lid] = law.active
        for r, sec in todo[lid]:
            st, k = law.find(r["quote"], sec)
            if st in ("gone", "reworded") and str(r.get("effective_date") or "")[:10] > today:
                st = "future"
            out[r["obligation_id"]] = [st, lid, k or "", mark(r["quote"])]
            end = law.end(r["quote"], k) if st in ("same", "close", "moved", "reworded") else None
            if end:
                out[r["obligation_id"]].append(end)
            if st in ("same", "close", "moved") and r.get("deadline_text") and r.get("deadline_date") and law.raw.get(k) and not date_words_stand(law.raw[k], r["deadline_text"]):
                moved_dates.append(r["obligation_id"])
    counts = collections.Counter(v[0] for v in out.values())
    json.dump({"as_of": today, "records_total": total, "counts": dict(counts), "unmapped": unmapped.most_common(40), "date_words_gone": moved_dates, "records": out}, open(a.out, "w"), separators=(",", ":"))
    print("current text: %d of %d records checked in %d laws, %s; unmapped names: %s" % (len(out), total, len(active), dict(counts), unmapped.most_common(12)))


if __name__ == "__main__":
    main()
