#!/usr/bin/env python3
"""Build data/law_links.json: which cited code sections have a page on BetaNYC's Law Reader.

Duties and powers cite "NYC Admin. Code § 21-955(j)" or "NYC Charter § 2204(c)(1)".
Law Reader (https://law.beta.nyc, MIT, BetaNYC) has one page per section at
/admin-code/sections/<number> and /charter/sections/<number>. The pages link a
citation only when its section is listed here, so a section newer than Law
Reader's copy shows as plain text instead of a dead link.

Source: BetaNYC/nyc-charter-laws-rules data/index/json/{admin_code,charter}.json.
If the fetch fails, the existing file is kept and the script exits 0 with a warning,
so a Law Reader outage never blocks the monthly refresh.

Usage (from tools/legislation/implementation/):
    python3 pipeline/build_law_links.py            # fetch the index and write
    python3 pipeline/build_law_links.py --index-dir DIR   # use local copies
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(HERE), "data")
OUT = os.path.join(DATA, "law_links.json")
RAW = "https://raw.githubusercontent.com/BetaNYC/nyc-charter-laws-rules/main/data/index/json/"
BOOKS = {"admin-code": "admin_code.json", "charter": "charter.json"}

# "NYC Admin. Code § 21-955(j)" -> ("admin-code", "21-955"); assets/law-links.js uses the same two
# patterns (test_law_links_20261214.py checks they match byte for byte):
#   CITE       book then section, anywhere: "N.Y.C. Charter § 2204(b)", "Section 2 (amending NYC Admin. Code § 3-131(a))"
#   CITE_AFTER section then book: "Section 1, § 1133(d)(1) of the New York City Charter"
# Building, Fire and Existing Building Code citations and a bare "Charter §" are never linked.
CITE = re.compile(r"(?:NYC|N\.Y\.C\.|New York City) (Admin\. Code|Administrative Code|Charter) §\s*([0-9][0-9A-Za-z.\-]*?)(?=\(|\s|$|,|;)")
CITE_AFTER = re.compile(r"§\s*([0-9][0-9A-Za-z.\-]*?)(?=\(|\s|$|,|;)[^§]*? of the (?:New York City|NYC|N\.Y\.C\.) (Charter|Administrative Code)")
BOOK_OF = {"Admin. Code": "admin-code", "Administrative Code": "admin-code", "Charter": "charter"}
SLUG_SAFE = re.compile(r"^[0-9a-z][0-9a-z.\-]*$")


def section_key(citation):
    s = (citation or "").strip()
    m = CITE.search(s)
    if m:
        book, num = m.group(1), m.group(2)
    else:
        m = CITE_AFTER.search(s)
        if not m:
            return None
        num, book = m.group(1), m.group(2)
    num = num.rstrip(".-").lower()
    return (BOOK_OF[book], num) if SLUG_SAFE.match(num) else None


def load_index(name, index_dir):
    if index_dir:
        with open(os.path.join(index_dir, name), encoding="utf-8") as f:
            return json.load(f)
    req = urllib.request.Request(RAW + name, headers={"User-Agent": "nycur-law-links"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def reader_sections(records):
    out = set()
    for x in records:
        m = re.match(r"^§\s*(\S+)$", x.get("citation") or "")
        if m:
            out.add(m.group(1).lower())
    return out


def cited_keys():
    keys, total, codified = set(), 0, 0
    for name, key in (("obligations.json", "obligations"), ("powers.json", "powers")):
        with open(os.path.join(DATA, name), encoding="utf-8") as f:
            rows = json.load(f).get(key) or []
        for r in rows:
            total += 1
            k = section_key(r.get("citation"))
            if k:
                codified += 1
                keys.add(k)
    return keys, total, codified


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--index-dir", help="folder holding admin_code.json and charter.json")
    args = ap.parse_args()

    try:
        have = {book: reader_sections(load_index(fn, args.index_dir)) for book, fn in BOOKS.items()}
    except Exception as e:  # network or format failure: keep the last good file
        print(f"WARNING: Law Reader index unavailable ({e}); keeping {OUT}", file=sys.stderr)
        return 0
    if min(len(v) for v in have.values()) < 100:
        print(f"WARNING: Law Reader index looks truncated {[(b, len(v)) for b, v in have.items()]}; keeping {OUT}", file=sys.stderr)
        return 0

    try:
        keys, total, codified = cited_keys()
    except Exception as e:  # unreadable tracker data: keep the last good file, never fail the refresh
        print(f"WARNING: could not read obligations/powers ({e}); keeping {OUT}", file=sys.stderr)
        return 0
    if codified < 1000:   # 7,868 on Dec 14 2026; an empty or truncated tracker file must not wipe the links
        print(f"WARNING: only {codified} records cite the Charter or Admin Code; keeping {OUT}", file=sys.stderr)
        return 0
    linked = {b: sorted(n for (bb, n) in keys if bb == b and n in have[b]) for b in BOOKS}
    missing = sorted(f"{b}/{n}" for (b, n) in keys if n not in have[b])
    out = {
        "source": "https://law.beta.nyc (BetaNYC, MIT); index from github.com/BetaNYC/nyc-charter-laws-rules",
        "built_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "base_url": "https://law.beta.nyc",
        "sections": linked,
        "not_in_reader": missing,
    }
    try:  # built_at changes only when the content does, so a no-change month commits nothing
        old = json.load(open(OUT, encoding="utf-8"))
        if {k: old.get(k) for k in out if k != "built_at"} == {k: v for k, v in out.items() if k != "built_at"}:
            out["built_at"] = old.get("built_at", out["built_at"])
    except (OSError, ValueError):
        pass
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
        f.write("\n")
    n_linked = sum(len(v) for v in linked.values())
    print(f"records {total}; with a code citation {codified}; distinct sections {len(keys)}; "
          f"on Law Reader {n_linked}; not on Law Reader {len(missing)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
