"""Does the sentence a record quotes still stand in today's State law? (Tal, Dec 24 2026; pilot in quality/pilots/). No model: the Open Legislation API serves
each body of law whole, so a sentence is looked for in its cited section, then in the rest of that law.
Statuses: same (word for word), close (at least 85% of its four-word runs: usually a later date or a renumbered citation), moved (standing in another section),
reworded (40 to 85%), gone (under 40%: amended out, repealed or expired), future (its law has not taken effect). Records whose citation names no coded section
(act-only provisions, city codes) get no entry.
Usage: current_text.py [--laws COR,EDN] [--out FILE]   writes data/current_text.json {"as_of", "records": {id: [status, lawId, section, quote mark]}, "counts", "unmapped"}"""
import argparse, collections, json, re, sys, zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data"
SESSIONS = range(2009, 2027, 2)
CITE = re.compile(r"(.+?)\s*§+\s*(\d[\w.]*(?:-[a-z0-9]+)*)", re.I)
ALIAS = {"cplr": "CVP", "civil practice law and rules": "CVP", "civil practice law rules": "CVP", "scpa": "SCP", "eptl": "EPT", "spca": "SCP", "vtl": "VAT"}


def norm(s):
    s = re.sub(r"\\n", "\n", s or "")
    return re.sub(r"\W+", " ", re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", s)).lower().strip()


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
        stack = [tree["documents"]]
        while stack:
            n = stack.pop()
            if n.get("docType") == "SECTION" and not n.get("repealed"):
                self.sec[n["locationId"].upper()] = " %s " % norm(n.get("text"))
            stack += reversed((n.get("documents") or {}).get("items") or [])
        self.by_gram = collections.defaultdict(set)
        for k, t in self.sec.items():
            for g in grams(t.split()):
                self.by_gram[g].add(k)

    def score(self, q, k):
        t = self.sec[k]
        return 1.0 if " %s " % q in t else sum(k in self.by_gram.get(g, ()) for g in grams(q.split())) / len(grams(q.split()))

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
            for k, _ in c.most_common(3):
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
    out, today, active = {}, date.today().isoformat(), {}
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
    counts = collections.Counter(v[0] for v in out.values())
    json.dump({"as_of": today, "records_total": total, "counts": dict(counts), "unmapped": unmapped.most_common(40), "records": out}, open(a.out, "w"), separators=(",", ":"))
    print("current text: %d of %d records checked in %d laws, %s; unmapped names: %s" % (len(out), total, len(active), dict(counts), unmapped.most_common(12)))


if __name__ == "__main__":
    main()
