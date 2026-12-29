#!/usr/bin/env python3
"""
Write one real page per community board at board/<slug>/index.html, with the
profile already in the HTML and its own title, description and canonical.

    python3 pipeline/build_static_board_pages.py     # from tools/community-boards/member-tracker/

The page content comes from board/board.js itself, run in headless Chromium by
shared/prerender_profiles.py from board/index.html (needs Playwright:
`pip install playwright && playwright install chromium`). The JS runs again on
load and re-renders from live data. refresh_cb_member_data.yml runs this after
build_tracker_data.py and commits the board/ folder with the data.
"""

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
SITE_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "CNAME").is_file())  # repo root by marker, safe across folder moves
sys.path.insert(0, str(SITE_ROOT / "shared"))
from prerender_profiles import SUFFIX, Profile, prerender  # noqa: E402

BOARD_DIR = HERE / "board"
URL_ROOT = "/" + BOARD_DIR.relative_to(SITE_ROOT).as_posix() + "/"
GENERATOR = "tools/community-boards/member-tracker/pipeline/build_static_board_pages.py"
REGIONS = ("headerTitle", "crumbBoard", "heroTitle", "heroDesc", "heroPills", "mainContent")
# The roster is the board's own public roster and member names are what people
# search, so it is written in full. Set to 10 to apply the site's table cap.
ROSTER_STATIC_ROWS = None
MIN_DESC, MAX_DESC = 110, 160
PADDING = " Term limits and upcoming openings included."


def squash(text):
    return re.sub(r"\s+", " ", text or "").strip()


def neighborhoods(text):
    """Split the dataset's neighborhood string: commas, and a final "and"."""
    parts = [squash(p) for p in (text or "").split(",")]
    parts = [re.sub(r"^and ", "", p) for p in parts if p]
    if parts:
        parts[-1:] = [p for p in re.split(r" and ", parts[-1]) if p]
    seen, unique = set(), []
    for p in parts:  # the dataset repeats a name now and then (Queens CB 8, Fresh Meadows)
        if p.lower() not in seen:
            seen.add(p.lower())
            unique.append(p)
    return unique


def hood_phrases(hoods):
    """All neighborhoods, then the first k (k >= 2) plus a count of the rest."""
    if not hoods:
        return
    if len(hoods) < 3:
        yield " and ".join(hoods)
    else:
        yield ", ".join(hoods[:-1]) + ", and " + hoods[-1]
    for k in range(len(hoods) - 1, 1, -1):
        rest = len(hoods) - k
        yield "%s, and %d more neighborhood%s" % (", ".join(hoods[:k]), rest, "" if rest == 1 else "s")


def plural(n, one, many):
    return "%d %s" % (n, one if n == 1 else many)


def people_sentence(chair, dm, members, committees):
    """The sentence after the neighborhoods, in one of the three forms."""
    items = []
    if chair:
        items.append("Chair " + chair)
    if dm:
        items.append(("district manager " if items else "District manager ") + dm)
    if members:
        items.append(plural(members, "member", "members") + " on the published roster")
    if committees:
        items.append(plural(committees, "committee", "committees"))
    if not items:
        return ""
    items[0] = items[0][0].upper() + items[0][1:]
    if len(items) == 1:
        body = items[0]
    elif len(items) == 2:
        body = " and ".join(items)
    else:
        body = ", ".join(items[:-1]) + ", and " + items[-1]
    return body if body.endswith(".") else body + "."


def describe(board, member_total):
    """(description, form number 1-3, padded) by the order in the spec."""
    name = "%s Community Board %d" % (board["borough"], board["number"])
    chair = squash((board.get("chair") or {}).get("name"))
    dm = squash(board.get("district_manager"))
    if dm.lower() == "vacant":  # the CAU dataset writes an empty post as a name
        dm = ""
    # a partial roster (6 names of 50) is shown on the page with its caveats, never as a count here
    if (board.get("coverage") or {}).get("roster") != "full":
        member_total = 0
    committees = len(board.get("committees") or [])
    hoods = neighborhoods(board.get("neighborhoods"))
    forms = [(chair, dm, member_total, committees), (chair, dm, member_total, 0), (chair, dm, 0, 0)]

    def longest(form, suffix):
        sentence = people_sentence(*form)
        for phrase in list(hood_phrases(hoods)) or [""]:
            lead = "%s covers %s." % (name, phrase) if phrase else ""
            text = " ".join(t for t in (lead, sentence) if t) + suffix
            if len(text) <= MAX_DESC:
                return text
        return None

    for suffix in ("", PADDING):
        for number, form in enumerate(forms, 1):
            text = longest(form, suffix)
            if text and MIN_DESC <= len(text):
                return text, number, bool(suffix)
    # Nothing reaches the minimum (a board with one neighborhood and no named leadership).
    # A short description is a warning in the SEO check; raising here would stop the
    # monthly refresh before its data commit.
    text = longest(forms[0], PADDING) or longest(forms[2], PADDING) or (name + "." + PADDING)
    print("WARNING: short description (%d characters) for %s" % (len(text), name), file=sys.stderr)
    return text, 0, True


def load():
    boards = json.loads((HERE / "data" / "boards.json").read_text(encoding="utf-8"))["boards"]
    members = json.loads((HERE / "data" / "members.json").read_text(encoding="utf-8"))["members"]
    totals = {}
    for m in members:
        if m.get("source") != "cau":
            totals[m["cd"]] = totals.get(m["cd"], 0) + 1
    return boards, totals


def profile(board, member_total):
    title = "%s Community Board %d Members and Leadership%s" % (board["borough"], board["number"], SUFFIX)
    return Profile(board["cd"], URL_ROOT + board["slug"] + "/", title, describe(board, member_total)[0])


def main():
    boards, totals = load()
    profiles = [profile(b, totals.get(b["cd"], 0)) for b in boards]
    result = prerender(SITE_ROOT, BOARD_DIR / "index.html", profiles, REGIONS, GENERATOR, BOARD_DIR,
                       row_cap_overrides={"#rosterTable": ROSTER_STATIC_ROWS})
    print("board pages: %d boards, %d written, %d unchanged, %d removed"
          % (len(profiles), len(result["written"]), result["unchanged"], len(result["removed"])))


if __name__ == "__main__":
    main()
