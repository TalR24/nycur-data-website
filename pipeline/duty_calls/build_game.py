#!/usr/bin/env python3
"""Build games/duty-calls/index.html, the Duty Calls game on the Duties Tracker data.

Also writes games/duty-calls/data.json (read by the leaderboard server) and
games/duty-calls/leaderboard/index.html.

Page chrome (header, footer, chrome CSS) is read from games/index.html.
"""
import collections
import datetime
import hashlib
import html
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
# DUTY_CALLS_DATA points the build at another copy of the tracker file. Publish only from the COMMITTED
# obligations.json (git show HEAD:... > file), never from a working copy another job is editing: the
# Dec 25 2026 launch audit caught five laws whose counts differed from the live tracker for that reason.
SOURCE = os.environ.get("DUTY_CALLS_DATA") or os.path.join(ROOT, "tools", "legislation", "implementation", "data", "obligations.json")
HUB = os.path.join(ROOT, "games", "index.html")
OUT = os.path.join(ROOT, "games", "duty-calls", "index.html")
DATA_OUT = os.path.join(ROOT, "games", "duty-calls", "data.json")
BOARD_OUT = os.path.join(ROOT, "games", "duty-calls", "leaderboard", "index.html")
# Optional {"<matter_id>": "short title"} for the folder faces. The test checks length and form.
SHORT_TITLES = os.environ.get("DUTY_CALLS_SHORT_TITLES") or os.path.join(HERE, "short_titles.json")
AGENCIES = ["DOT", "DOHMH", "DOB", "HPD", "DCWP", "NYPD"]
YEARS = list(range(2014, 2027))
LEVELS = {"easy": 55, "normal": 40, "hard": 28}  # percent of standing duties

# Filing labels in the live Duties Tracker table wording.
TODAY = datetime.date.today().isoformat()
FILING_LABEL = {
    "never filed": "Never filed", "overdue": "Overdue", "current": "Up to date",
    "completed": "Completed", "waived": "Waived", "unscheduled": "No schedule",
    "superseded": "Superseded", "unknown": "Not matched to a DORIS report",
}
UNTRACKED = "Not tracked by DORIS"



def law_year(row):
    """The year in the law's number (Local Law 9 of 2020 plays in 2020), else its enactment year.
    47 of 2,183 laws were enacted in the December before the year they are numbered for."""
    import re as _re
    m = _re.search(r"of (\d{4})", row.get("law_number_display") or "")
    return int(m.group(1)) if m else int(row["enactment_date"][:4])


def short_title(title):
    m = re.search(r"\bin relation to ", title or "")
    text = title[m.end():] if m else re.sub(r"^A Local Law ", "", title or "")
    text = text.strip()
    text = text[:1].upper() + text[1:]
    if len(text) <= 110:
        return text
    cut = text[:111].rsplit(" ", 1)[0].rstrip(" ,;:")
    return cut[:110] + "\u2026"


def law_order(law):
    m = re.match(r"Local Law (\d+) of (\d{4})", law["num"])
    return (int(m.group(2)), int(m.group(1))) if m else (9999, 0)


def capacity(standing, once, percent):
    # ceil(percent / 100 * standing + once / 13) in whole numbers
    return (13 * percent * standing + 100 * once + 1299) // 1300


def clean(text):
    """No em dashes or semicolons in on-screen text, including text quoted from the data."""
    return re.sub(r"\s*[;\u2014]\s*", ", ", text or "")


def short_titles():
    if not os.path.exists(SHORT_TITLES):
        return {}
    with open(SHORT_TITLES, encoding="utf-8") as fh:
        return json.load(fh)


def agency_payload(code, rows, shorts):
    names = collections.Counter(r["agency_full"] for r in rows)
    full = names.most_common(1)[0][0]
    laws = collections.OrderedDict()
    for r in rows:
        laws.setdefault(r["matter_id"], []).append(r)
    built = []
    for mid, duties in laws.items():
        first = duties[0]
        standing = [d for d in duties if d["recurrence"] != "one-time"]
        year = law_year(first)
        law = {
            "id": mid,
            "num": first["law_number_display"],
            "title": clean(short_title(first["law_title"])),
            "year": year,
            "url": first["legistar_url"],
            "s": len(standing),
            "o": len(duties) - len(standing),
            "reportLaws": int(any(d["deliverable_type"] == "report" for d in duties)),
            "sample": clean((standing or duties)[0]["action_summary"]),
        }
        if str(mid) in shorts:
            law["short"] = clean(shorts[str(mid)])
        ends = [int(d["law_sunset_date"][:4]) for d in duties if d.get("law_sunset_date")]
        ends = [e for e in ends if year <= e <= 2026]
        if ends:
            law["sunset_year"] = min(ends)
        built.append(law)
    built.sort(key=lambda l: (l["year"], law_order(l)))
    standing = sum(l["s"] for l in built)
    once = sum(l["o"] for l in built)
    # Ongoing and repeating duties in force each year: a law's duties drop out from its sunset year on.
    in_force = [sum(l["s"] for l in built if l["year"] <= year and not (l.get("sunset_year", 9999) <= year and year > l["year"]))
                for year in YEARS]
    filing = collections.Counter()
    for r in rows:
        if r["deliverable_type"] == "report":
            f = r.get("filing")
            label = FILING_LABEL.get(f["status"], f["status"]) if f else UNTRACKED
            if f and f["status"] == "never filed" and (r.get("deadline_date") or "") > TODAY:
                label = "Not yet due"
            filing[label] += 1
    return {
        "code": code, "full": full, "laws": len(built), "duties": len(rows),
        "capacities": {k: capacity(standing, once, p) for k, p in LEVELS.items()},
        "cards": built, "in_force": in_force,
        "filing": sorted(filing.items(), key=lambda kv: (-kv[1], kv[0])),
    }, names


CSS = """
body { background: var(--b-cream); }
/* One colour per kind of duty, shared by the desk zones and the folders. */
:root { --dc-once: var(--b-lightblue); --dc-ongoing: color-mix(in srgb, var(--b-brown) 36%, var(--b-surface)); }
#app, #help, #leave, #tip { font-family: var(--b-sans); color: var(--b-ink); line-height: var(--b-lh-tight); }
#app { flex: 1; width: 100%; }
.crumbbar { padding: 12px clamp(20px, 5vw, 48px) 0; }
.crumbbar .breadcrumb { max-width: 1100px; margin: 0 auto; }
:where(#app, #help) a { color: var(--b-link); }
:where(#app, #help) a:hover { color: var(--b-link-hover); }
:where(#app, #help, #leave) button { font: 600 14px var(--b-sans); min-height: 44px; min-width: 44px; padding: 4px 12px; border-radius: var(--b-radius-sm); border: 1px solid var(--b-line-strong); background: var(--b-surface); color: var(--b-ink); cursor: pointer; }
:where(#app, #help) button[aria-pressed="true"] { background: var(--b-ink); border-color: var(--b-ink); color: var(--b-surface); }
:where(#app, #help) button:disabled { color: var(--b-ink-3); background: var(--b-cream); cursor: not-allowed; }
:where(#app, #help, #leave) button.primary { background: var(--b-tangerine-deep); border-color: var(--b-tangerine-deep); color: var(--b-surface); font-size: 18px; padding: 10px 28px; }
:where(#app, #help, #leave) :focus-visible { outline: 3px solid var(--b-tangerine-deep); outline-offset: 2px; }
h1:focus, h2:focus { outline: none; }
.sr { position: absolute; top: 0; left: 0; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
:where(#app, #help, #leave) svg.ic { width: 1em; height: 1em; vertical-align: -0.12em; fill: none; stroke: currentColor; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }

/* ---- title and end screens ---- */
.screen { max-width: 980px; margin: 0 auto; padding: 16px 16px 40px; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 16px; text-align: center; }
.logo { font-family: var(--b-display); font-weight: 500; font-size: clamp(58px, 11vw, 118px); line-height: 1; white-space: nowrap; }
.logo span { display: inline-block; animation: drop 0.7s cubic-bezier(.3,1.5,.5,1) both, bob 2.6s ease-in-out 1s infinite; }
.logo span.alt { color: var(--b-tangerine-deep); }
.logo span.gap { width: 0.25em; }
@keyframes drop { from { transform: translateY(-90px) rotate(-12deg); opacity: 0; } to { transform: none; opacity: 1; } }
@keyframes bob { 50% { transform: translateY(-5px); } }
.tag { font-size: clamp(15px, 2.2vw, 20px); color: var(--b-ink-2); }
.tiles { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 10px; width: 100%; }
.tiles button { display: flex; flex-direction: column; align-items: center; gap: 6px; padding: 12px 6px; box-shadow: var(--b-shadow); }
.tiles button svg { width: 52px; height: 52px; fill: var(--b-marigold); stroke: var(--b-ink); stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
.tiles b { font: 700 21px var(--b-mono); }
.tiles .full { font-size: 11px; font-weight: 400; min-height: 40px; }
.tiles .n { font: 500 12px var(--b-mono); }
.tiles button[aria-pressed="true"] svg { background: var(--b-surface); border-radius: var(--b-radius-sm); }
.tiles button:hover { transform: translateY(-3px); }
.levels { display: flex; gap: 10px; flex-wrap: wrap; justify-content: center; }
.levels button { min-width: 100px; font-size: 16px; }
.levels b { display: block; font: 700 24px var(--b-mono); }
.levels small { font-size: 13px; }
.startrow { display: flex; gap: 12px; flex-wrap: wrap; justify-content: center; align-items: center; }
.rank { font: 500 clamp(36px, 7vw, 64px) var(--b-display); }
.nums { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; width: 100%; }
.nums div { background: var(--b-surface); border: 1px solid var(--b-line); border-radius: var(--b-radius); padding: 12px 6px; }
.nums b { display: block; font: 700 clamp(17px, 4.4vw, 46px) var(--b-mono); white-space: nowrap; }
.nums span { font-size: 13px; color: var(--b-ink-2); }
.nums.four { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.nums.four b { font-size: clamp(17px, 3vw, 32px); }
@media (max-width: 700px) { .nums.four { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.screen .chart-card { width: 100%; text-align: left; flex-shrink: 0; }
.cols { position: relative; display: grid; grid-template-columns: repeat(13, minmax(0, 1fr)); gap: 3px; height: 260px; margin-top: 28px; }
.col { display: flex; flex-direction: column; justify-content: flex-end; text-align: center; height: 100%; }
.col b { font: 600 12px var(--b-mono); position: relative; z-index: 1; align-self: center; background: var(--b-surface); }
.col i { display: block; background: var(--b-tangerine-deep); transform-origin: bottom; animation: grow 0.6s ease-out both; }
@keyframes grow { from { transform: scaleY(0); } }
.cap { position: absolute; left: 0; right: 0; border-top: 3px dashed var(--b-ink); }
.cap span { position: absolute; left: 0; bottom: 2px; font-size: 13px; font-weight: 700; background: var(--b-surface); padding: 0 4px; }
.yrs { display: grid; grid-template-columns: repeat(13, minmax(0, 1fr)); gap: 3px; font: 11px var(--b-mono); color: var(--b-ink-3); text-align: center; margin: 4px 0 12px; }
:where(#app, #help) details { width: 100%; max-width: 660px; }
:where(#app, #help) summary { cursor: pointer; min-height: 44px; padding: 12px 0; font-weight: 600; }
:where(#app, #help) table { border-collapse: collapse; font-size: 14px; background: var(--b-surface); width: 100%; text-align: left; }
:where(#app, #help) th, :where(#app, #help) td { padding: 8px 12px; border-bottom: 1px solid var(--b-line); }
:where(#app, #help) td + td, :where(#app, #help) th + th { text-align: right; font-family: var(--b-mono); }

/* ---- the stage ---- */
.wrap { height: 100vh; height: 100dvh; display: flex; align-items: center; justify-content: center; }
.stage { position: relative; overflow: hidden; width: min(100%, calc(100vh * 1.6)); width: min(100%, calc(100dvh * 1.6)); aspect-ratio: 16 / 10; display: grid;
  grid-template-columns: minmax(0, 79fr) minmax(0, 21fr); grid-template-rows: minmax(0, 15fr) minmax(0, 43fr) 46px minmax(0, 36fr);
  grid-template-areas: "hud hud" "belt belt" "shelf pile" "floor pile"; gap: 6px; padding: 6px; user-select: none; -webkit-user-select: none; }
.hud { grid-area: hud; display: flex; align-items: center; gap: 12px; min-width: 0; background: var(--b-surface); border: 1px solid var(--b-line); border-radius: var(--b-radius); padding: 4px 10px; }
.hall { height: 100%; aspect-ratio: 2 / 1; flex-shrink: 1; min-width: 0; }
.hall svg { width: 100%; height: 100%; }
.yr { flex: 1; min-width: 90px; }
.yr b { font: 500 40px var(--b-display); display: block; }
.prog { height: 10px; background: var(--b-cream); border: 1px solid var(--b-line-strong); border-radius: 5px; overflow: hidden; }
.prog i { display: block; height: 100%; width: 0; background: var(--b-tangerine-deep); }
.stat { text-align: center; min-width: 62px; }
.stat b { display: block; font: 700 26px var(--b-mono); }
.stat span { font-size: 11px; color: var(--b-ink-3); white-space: nowrap; }
.ctl { display: flex; gap: 6px; }
.ctl button { padding: 4px 9px; font-size: 13px; }
.ctl button.primary { padding: 4px 14px; font-size: 14px; }
/* A folder flying in from the chute passes under the top bar's buttons, never over them. */
.ctl button { position: relative; z-index: 6; }
/* Menu stays clickable over the pause and year-closed covers. */
.ctl [data-act="menu"] { position: relative; z-index: 9; }
/* Nothing left this year fits: point at Next year. The ring stays when motion is off. */
.ctl button.attn { box-shadow: 0 0 0 3px var(--b-marigold), 0 0 0 5px var(--b-ink); animation: attn 1s ease-in-out infinite; }
@keyframes attn { 50% { scale: 1.08; } }
@media (prefers-reduced-motion: reduce) { .ctl button.attn { animation: none; } }
.belt { grid-area: belt; position: relative; min-height: 0; border-radius: var(--b-radius); background: var(--b-line); border: 2px solid var(--b-line-strong); }
.belt::before { content: ""; position: absolute; inset: 0; background: repeating-linear-gradient(90deg, transparent 0 34px, var(--b-line-strong) 34px 38px); animation: roll 1.6s linear infinite; }
.belt.scroll { overflow-x: hidden; overflow-y: auto; overscroll-behavior: contain; }
.belt.scroll::before { bottom: auto; height: max(100%, var(--belt-h)); }
.stage.still .belt::before { animation-play-state: paused; }
/* More folders below: a fade and an arrow over the bottom edge of a scrolling belt. */
.more { grid-area: belt; align-self: end; position: relative; z-index: 4; height: 36px; margin: 0 2px 2px; border-radius: 0 0 var(--b-radius) var(--b-radius); background: linear-gradient(transparent, var(--b-line) 85%); pointer-events: none; }
.more[hidden] { display: none; }
.more::after { content: ""; position: absolute; left: 50%; bottom: 4px; translate: -50% 0; width: 26px; height: 18px; background: var(--b-ink); clip-path: polygon(0 0, 50% 55%, 100% 0, 100% 45%, 50% 100%, 0 45%); animation: nudge 1.2s ease-in-out infinite; }
@keyframes nudge { 50% { transform: translateY(3px); } }
@media (prefers-reduced-motion: reduce) { .more::after { animation: none; } }
@keyframes roll { to { background-position: 38px 0; } }
.folder { position: absolute; display: flex; flex-direction: column; justify-content: space-between; align-items: flex-start; gap: 1px; text-align: left; padding: 3px 5px; min-height: 44px; overflow: visible; background: var(--b-marigold); border: 2px solid var(--b-brown); border-radius: 2px 6px 6px 6px; box-shadow: var(--b-shadow-lg); touch-action: manipulation; }
.folder::before { content: ""; position: absolute; left: -2px; top: -8px; width: 40%; height: 8px; background: var(--b-marigold); border: 2px solid var(--b-brown); border-bottom: 0; border-radius: 6px 6px 0 0; }
.folder .ln { font: 700 11px var(--b-mono); white-space: nowrap; max-width: 100%; overflow: hidden; }
.folder .ft { font-size: 11px; font-weight: 500; overflow: hidden; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3; line-height: 13px; flex: 0 1 auto; min-height: 0; }
.folder .ft.short { display: block; overflow: visible; flex: none; align-self: stretch; min-width: 0; }
.folder.once { background: var(--dc-once); border-color: var(--b-topic-transit-ink); }
.folder.once::before, .folder.both::before { background: var(--dc-once); border-color: var(--b-topic-transit-ink); }
.folder.ongoing, .folder.ongoing::before { background: var(--dc-ongoing); border-color: var(--b-brown); }
/* Both kinds: one-time on the left and ongoing on the right, as the desks sit. */
.folder.both { background: linear-gradient(90deg, var(--dc-once) var(--cut), var(--dc-ongoing) var(--cut)); border-color: var(--b-ink-2) var(--b-brown) var(--b-ink-2) var(--b-topic-transit-ink); }
.folder.small .ft { font-size: 10px; line-height: 12px; }
.folder.small { padding: 2px 3px; }
.folder.small .ln { font-size: 10px; }
.folder .bd { display: flex; flex-wrap: wrap; gap: 1px; font: 700 13px var(--b-mono); }
.folder.both .bd { align-self: stretch; }
.folder.both .bd .bs { margin-left: auto; }
.bd span { display: inline-flex; align-items: center; background: var(--b-surface); border-radius: 3px; padding: 0; line-height: 18px; white-space: nowrap; }
.folder .bd svg.ic, .zone h4 svg.ic { width: 16px; height: 16px; }
.bd .ends { background: var(--b-ink); color: var(--b-surface); position: absolute; right: -2px; top: -9px; font-size: 9px; line-height: 12px; padding: 0 3px; }
.folder.shake { animation: shake 0.4s; }
@keyframes shake { 20%, 60% { translate: -8px 0; } 40%, 80% { translate: 8px 0; } }
.shelf { grid-area: shelf; display: flex; align-items: flex-end; gap: 8px; padding: 2px 8px 0; min-width: 0; border: 0; border-bottom: 6px solid var(--b-brown); border-radius: 0; background: var(--b-surface); }
.shelf > span { align-self: center; font-size: 12px; white-space: nowrap; }
.spines { flex: 1; display: flex; align-items: flex-end; height: 34px; min-width: 0; overflow: hidden; }
.spines i { flex: 0 1 12px; min-width: 1px; height: 30px; background: var(--b-marigold); border: 1px solid var(--b-brown); }
.spines i:nth-child(3n) { height: 34px; }
.spines i:nth-child(3n+1) { height: 26px; }
.floor { grid-area: floor; position: relative; display: flex; gap: 6px; min-height: 0; min-width: 0; }
.zone { border-radius: var(--b-radius); border: 1px solid var(--b-line); background: var(--b-surface); min-width: 0; }
.zone h4 { font-size: 12px; text-align: center; padding: 4px 2px 0; white-space: nowrap; }
.zone.bull { flex: 32; } .zone.temp { flex: 26; border: 2px solid var(--b-topic-transit-ink); } .zone.perm { flex: 42; border: 2px solid var(--b-brown); }
.zone.temp h4, .zone.perm h4 { border-radius: 7px 7px 0 0; padding-bottom: 2px; }
.zone.temp h4 { background: var(--dc-once); }
.zone.perm h4 { background: var(--dc-ongoing); }
.floor canvas { position: absolute; left: 0; top: 0; pointer-events: none; }
.pilebox { grid-area: pile; display: flex; flex-direction: column; align-items: stretch; min-height: 0; padding: 4px 6px; border: 2px solid var(--b-line-strong); border-radius: var(--b-radius); }
.pilebox.high { border: 5px solid var(--b-chartreuse); }
.pilebox .head { font-size: 13px; text-align: center; }
.pilebox .head b { font: 700 24px var(--b-mono); margin-left: 4px; }
.stack { flex: 1; position: relative; min-height: 0; overflow: hidden; display: block; }
.stack i { position: absolute; border: 1px solid var(--b-ink); border-radius: 1px; }
.stack i.new { animation: land 0.45s cubic-bezier(.3,1.6,.5,1) both; }
@keyframes land { 0% { transform: translateY(-60px) scale(0.8, 1.6); } 70% { transform: translateY(0) scale(1.25, 0.5); } 100% { transform: none; } }
.quake { animation: quake 0.45s; }
@keyframes quake { 25% { translate: -5px 3px; } 50% { translate: 5px -3px; } 75% { translate: -3px -2px; } }
.float { position: absolute; z-index: 7; font: 700 20px var(--b-mono); pointer-events: none; color: var(--b-ink); text-shadow: 0 0 4px var(--b-surface), 0 0 4px var(--b-surface); animation: rise 1.4s ease-out forwards; }
.float.minus { color: var(--b-brown); }
@keyframes rise { to { transform: translateY(-44px); opacity: 0; } }
.over { position: absolute; inset: 0; z-index: 8; display: flex; align-items: center; justify-content: center; }
.over[hidden] { display: none; }
.stamp { background: var(--b-surface); border: 6px double var(--b-tangerine-deep); border-radius: var(--b-radius); padding: 18px 26px; text-align: center; box-shadow: var(--b-shadow-lg); rotate: -3deg; animation: slam 0.35s cubic-bezier(.3,1.6,.5,1); }
.stamp h2 { font: 500 38px var(--b-display); color: var(--b-tangerine-deep); }
.stamp .nums { margin-top: 10px; }
.stamp .nums div { border: 0; padding: 0 8px; }
.stamp .nums b { font-size: 34px; }
@keyframes slam { from { transform: scale(2.2); opacity: 0; } }
.paused { flex-direction: column; gap: 14px; background: color-mix(in srgb, var(--b-cream) 92%, transparent); }
.paused h2 { font: 500 44px var(--b-display); }
.panel { position: absolute; z-index: 9; grid-column: 1 / -1; grid-row: 2 / -1; right: 2px; top: 0; bottom: 2px; width: min(440px, calc(100% - 4px)); display: flex; flex-direction: column; background: var(--b-surface); border: 2px solid var(--b-ink); border-radius: var(--b-radius); box-shadow: var(--b-shadow-lg); }
.panel[hidden] { display: none; }
.phead { display: flex; justify-content: space-between; align-items: center; padding: 8px 12px; border-bottom: 1px solid var(--b-line); background: var(--b-surface); color: var(--b-ink); }
.panel ul { overflow-y: auto; list-style: none; padding: 0 12px; }
.panel li { display: flex; gap: 10px; align-items: center; justify-content: space-between; padding: 7px 0; border-bottom: 1px solid var(--b-line); font-size: 13px; }
.panel li button { flex-shrink: 0; width: 64px; padding: 4px; }
a.law { display: inline-block; padding: 4px 0; font-weight: 600; }
.panel li.shake { animation: shake 0.4s; }
.panel li small { display: block; font: 11px var(--b-mono); color: var(--b-ink-3); }
#tip { position: fixed; z-index: 20; max-width: min(320px, calc(100vw - 16px)); background: var(--b-ink); color: var(--b-surface); border-radius: var(--b-radius-sm); padding: 8px 10px; font-size: 12px; pointer-events: none; text-align: left; }
.tip[hidden] { display: none; }
.tip b { display: block; margin-bottom: 4px; }
.hint { position: absolute; z-index: 6; max-width: 190px; background: var(--b-ink); color: var(--b-surface); border-radius: var(--b-radius-sm); padding: 8px 10px; font-size: 13px; font-weight: 600; text-align: center; pointer-events: none; animation: bob 1.4s ease-in-out infinite; }
.hintstack { position: absolute; z-index: 6; left: 8px; right: 8px; display: flex; flex-direction: column; align-items: center; gap: 6px; pointer-events: none; }
.hintstack .hint { position: static; max-width: none; padding: 6px 10px; animation: none; }
dialog { margin: auto; max-width: min(440px, calc(100vw - 24px)); border: 2px solid var(--b-ink); border-radius: var(--b-radius); padding: 18px; background: var(--b-surface); color: var(--b-ink); line-height: var(--b-lh-prose); font-size: 15px; }
dialog button { margin-top: 12px; }
#leave { text-align: center; }
#leave h2 { font: 500 28px var(--b-display); margin-bottom: 8px; }
.menurow { align-self: flex-end; }
a.tap { display: inline-flex; align-items: center; min-height: 44px; padding: 0 8px; }
.help { font-size: 13px; }

/* ---- leaderboard form on the end screen ---- */
.post { width: 100%; max-width: 480px; display: flex; flex-direction: column; gap: 8px; background: var(--b-surface); border: 1px solid var(--b-line); border-radius: var(--b-radius); padding: 16px; }
.post h3 { font: 500 22px var(--b-display); }
.post form { display: flex; flex-direction: column; gap: 6px; text-align: left; }
.post label { font-weight: 600; font-size: 14px; }
.post .row { display: flex; gap: 8px; flex-wrap: wrap; }
.post input { flex: 1; min-width: 0; min-height: 44px; font: 16px var(--b-sans); color: var(--b-ink); background: var(--b-surface); border: 1px solid var(--b-line-strong); border-radius: var(--b-radius-sm); padding: 4px 10px; }
.post form button.primary { font-size: 16px; padding: 4px 20px; }
.post form p { font-size: 13px; color: var(--b-ink-2); }
.post [aria-live]:empty { display: none; }
.post [aria-live] { font-weight: 600; }

@media (max-aspect-ratio: 1/1) {
  .screen { gap: 10px; }
  .tiles { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
  .tiles button { padding: 8px 4px; gap: 4px; }
  .tiles button svg { width: 34px; height: 34px; }
  .tiles .full { min-height: 39px; }
  .levels b { font-size: 20px; }
  .levels { gap: 8px; }
  .levels button { min-width: 0; padding: 4px 8px; }
  .stage { width: 100%; height: 100%; aspect-ratio: auto; grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto minmax(0, 1fr) 46px minmax(0, 24%) 84px; grid-template-areas: "hud" "belt" "shelf" "floor" "pile"; gap: 4px; padding: 4px; }
  .hud { flex-wrap: wrap; justify-content: space-between; gap: 2px 6px; padding: 4px 6px; }
  .hall { height: 40px; aspect-ratio: 2 / 1; flex: 0 0 auto; }
  .yr { min-width: 0; flex: 1; }
  .yr b { font-size: 26px; }
  .stat { min-width: 48px; }
  .stat b { font-size: 18px; }
  .ctl { width: 100%; justify-content: flex-end; }
  .ctl button { padding: 4px 6px; font-size: 12px; }
  .stamp { padding: 12px; }
  .stamp h2 { font-size: 30px; }
  .pilebox { flex-direction: row; align-items: center; }
  .pilebox .head { width: 52px; }
  .pilebox .head b { display: block; margin: 0; }
  .stack { align-self: stretch; }
  .hint { max-width: 150px; font-size: 12px; }
  .yrs span { writing-mode: vertical-rl; justify-self: center; }
  .col b { font-size: 9px; }
}
"""

JS = r"""
(function () {
  'use strict';
  var G = CivicGame;
  var DATA = JSON.parse(document.getElementById('data').textContent);
  var TRACKER = '/tools/legislation/implementation/';
  var SECONDS = { easy: 30, normal: 22, hard: 16 };
  var LEVEL_NAMES = { easy: 'Easy', normal: 'Normal', hard: 'Hard' };
  var RANKS = ['Acting Assistant', 'Deputy Commissioner', 'Commissioner', 'Commissioner for Life'];
  var HIGH_PILE = 30;
  var FAST_SECONDS = 1.5;
  var reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  var app = document.getElementById('app');
  var live = document.getElementById('live');
  var tip = document.getElementById('tip');
  var help = document.getElementById('help');
  var leave = document.getElementById('leave');

  var code = 'DOT', level = 'normal', noClock = reduced, muted = false;
  var agency = null, S = null, ui = null;
  var moves = [], demoGame = false;
  var API = 'https://games-api.nycuriosity.com';
  var BOARD = '/games/duty-calls/leaderboard/';
  var VERSIONS = JSON.parse(document.getElementById('versions').textContent);

  // move-log-start
  // Every change a player makes to the game goes through here, so the leaderboard server can replay it.
  // ['s', lawId] staff, ['x', lawId] stop, ['n'] the year closes. A refused move is not recorded.
  function applyMove(agency, state, log, move) {
    var next = move[0] === 'n' ? G.nextYear(agency, state) : (move[0] === 's' ? G.staff : G.stop)(agency, state, move[1]);
    if (next !== state) log.push(move);
    return next;
  }
  // move-log-end

  function $(sel) { return app.querySelector(sel); }
  function esc(s) {
    return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  function num(n) { return n.toLocaleString('en-US'); }
  function byCode(c) { return DATA.filter(function (a) { return a.code === c; })[0]; }
  function card(id) { return agency.cards.filter(function (c) { return c.id === id; })[0]; }
  function say(text) { live.textContent = ''; live.textContent = text; }
  function lawNum(c) { return c.num.replace('Local Law', 'LL'); }

  var ICONS = {
    clock: '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l4 2"/></svg>',
    loop: '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M20 12a8 8 0 1 1-3-6.2"/><path d="M17 2v4.5h-4.5"/></svg>',
    paper: '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3h8l4 4v14H6z"/><path d="M9 12h6M9 16h6"/></svg>'
  };
  var ART = {
    DOT: '<path d="M14 58 26 6h12l12 52z"/><path d="M32 12v8M32 28v8M32 44v8"/>',
    DOHMH: '<path d="M32 56S8 42 8 24a12 12 0 0 1 24-4 12 12 0 0 1 24 4c0 18-24 32-24 32z"/><path d="M32 24v18M23 33h18"/>',
    DOB: '<path d="M18 58V8h6v50zM8 14h50M24 8 8 14M46 14v14"/><rect x="39" y="28" width="14" height="10"/><path d="M10 58h24"/>',
    HPD: '<path d="M6 30 32 8l26 22v28H6z"/><path d="M26 58V40h12v18M14 34h8M42 34h8"/>',
    DCWP: '<path d="M8 8h24l26 26-24 24L8 32z"/><circle cx="20" cy="20" r="5"/><path d="M28 36l6 6 12-12"/>',
    NYPD: '<path d="M32 4 56 14v18c0 15-11 24-24 28C19 56 8 47 8 32V14z"/><path d="M32 18l4 9 10 1-8 7 3 10-9-6-9 6 3-10-8-7 10-1z"/>'
  };

  /* ---------------- sound ---------------- */
  var audio = null;
  function wake() {
    var Ctx = window.AudioContext || window.webkitAudioContext;
    if (!audio && Ctx) audio = new Ctx();
    if (audio && audio.state === 'suspended') audio.resume();
  }
  function tone(from, to, dur, type, vol, delay) {
    if (muted || !audio) return;
    var t = audio.currentTime + (delay || 0);
    var o = audio.createOscillator(), g = audio.createGain();
    o.type = type;
    o.frequency.setValueAtTime(from, t);
    o.frequency.exponentialRampToValueAtTime(to, t + dur);
    g.gain.setValueAtTime(vol, t);
    g.gain.exponentialRampToValueAtTime(0.001, t + dur);
    o.connect(g); g.connect(audio.destination);
    o.start(t); o.stop(t + dur);
  }
  var SFX = {
    staff: function () { tone(330, 880, 0.22, 'triangle', 0.18); },
    buzz: function () { tone(110, 95, 0.3, 'square', 0.12); },
    thud: function () { tone(120, 40, 0.28, 'sine', 0.4); },
    chime: function () { tone(880, 880, 0.35, 'sine', 0.15); tone(1320, 1320, 0.45, 'sine', 0.12, 0.14); },
    stamp: function () { tone(200, 60, 0.18, 'square', 0.15); },
    fanfare: function () { [523, 659, 784, 1047].forEach(function (f, i) { tone(f, f, i === 3 ? 0.7 : 0.2, 'triangle', 0.18, i * 0.16); }); }
  };

  /* ---------------- shared bits ---------------- */
  function helpButton() { return '<button type="button" class="help" data-act="help">How it works</button>'; }
  function focusHeading() { var top = app.getBoundingClientRect().top + window.scrollY; if (window.scrollY > top) window.scrollTo(0, top); var h = $('h1, h2'); if (h) h.focus({ preventScroll: true }); }

  /* ---------------- title ---------------- */
  function titleScreen() {
    ui = null; agency = null; S = null;
    document.body.classList.remove('playing');
    drawTitle();
    focusHeading();
  }
  function drawTitle() {
    var a = byCode(code);
    var logo = 'Duty Calls'.split('').map(function (ch, i) {
      return ch === ' ' ? '<span class="gap"> </span>'
        : '<span class="' + (i > 4 ? 'alt' : '') + '" style="animation-delay:' + (i * 0.06) + 's,' + (1 + i * 0.12) + 's" aria-hidden="true">' + ch + '</span>';
    }).join('');
    app.innerHTML = '<div class="screen"><h1 class="logo" tabindex="-1" aria-label="Duty Calls">' + logo + '</h1>'
      + '<p class="tag">Thirteen years of real New York City laws. One staff that never grows.</p>'
      + '<div class="tiles">' + DATA.map(function (d) {
        return '<button type="button" data-act="agency" data-id="' + d.code + '" aria-pressed="' + (d.code === code) + '">'
          + '<svg viewBox="0 0 64 64" aria-hidden="true">' + ART[d.code] + '</svg><b>' + d.code + '</b><span class="full">' + esc(d.full)
          + '</span><span class="n">' + d.laws + ' laws</span></button>';
      }).join('') + '</div><div class="levels">' + ['easy', 'normal', 'hard'].map(function (l) {
        return '<button type="button" data-act="level" data-id="' + l + '" aria-pressed="' + (l === level) + '">' + LEVEL_NAMES[l] + '<b>' + a.capacities[l] + ' <small>staff</small></b></button>';
      }).join('') + '</div><div class="startrow"><button type="button" role="switch" data-act="clock" aria-checked="' + noClock + '" aria-pressed="' + noClock + '">No clock</button>'
      + '<button type="button" class="primary" data-act="start">Start 2014</button></div>' + helpButton()
      + '<div class="startrow"><a class="tap" href="/games/">All games</a><a class="tap" href="' + BOARD + '">Leaderboard</a></div></div>';
  }

  /* ---------------- game ---------------- */
  function setup() {
    var d = byCode(code);
    agency = Object.assign({}, d, { capacity: d.capacities[level] });
    S = G.newGame();
    moves = [];
  }

  function hall() {
    return '<div class="hall" aria-hidden="true"><svg viewBox="0 0 120 60">'
      + '<g style="fill:var(--b-cream);stroke:var(--b-ink);stroke-width:1.5;stroke-linejoin:round">'
      + '<path d="M38 20 72 4l34 16z"/><rect x="40" y="20" width="64" height="32"/><path d="M36 52h72v6H36z"/>'
      + '<path d="M48 24v26M60 24v26M72 24v26M84 24v26M96 24v26"/></g>'
      + '<path d="M44 36C24 36 20 44 14 60h14c3-11 6-14 16-14z" style="fill:var(--b-tangerine);stroke:var(--b-ink);stroke-width:1.5"/></svg></div>';
  }

  function startGame(demo) {
    setup();
    demoGame = !!demo;
    document.body.classList.add('playing');
    app.innerHTML = '<div class="wrap"><div class="stage">'
      + '<div class="hud">' + hall()
      + '<div class="yr"><b id="year"></b><div class="prog"><i id="prog"></i></div></div>'
      + '<div class="stat"><b id="free"></b><span>staff free</span></div>'
      + '<div class="stat"><b id="pilen"></b><span>on pile</span></div>'
      + '<div class="stat"><b id="score"></b><span>score</span></div>'
      + '<div class="ctl"><button type="button" class="primary" data-act="next">Next year</button>'
      + '<button type="button" data-act="pause">Pause</button><button type="button" data-act="sound" aria-pressed="' + !muted + '">Sound</button>'
      + (document.fullscreenEnabled ? '<button type="button" data-act="full" aria-pressed="' + !!document.fullscreenElement + '">Full screen</button>' : '') + helpButton()
      + '<button type="button" data-act="menu">Menu</button></div></div>'
      + '<div class="belt" id="belt"></div><div class="more" id="more" aria-hidden="true" hidden></div>'
      + '<button type="button" class="shelf" data-act="shelf" aria-label="Shelf"><span>Shelf</span><span class="spines" id="spines"></span></button>'
      + '<div class="floor" id="floor"><div class="zone bull" id="zb"><h4>Bullpen</h4></div><div class="zone temp" id="zt"><h4>' + ICONS.clock + ' One-time</h4></div>'
      + '<div class="zone perm" id="zp"><h4>' + ICONS.loop + ' Ongoing</h4></div><canvas id="cv" aria-hidden="true"></canvas></div>'
      + '<button type="button" class="pilebox" id="pilebox" data-act="pile"><span class="head">Pile<b id="pileb"></b></span><span class="stack" id="stack"></span></button>'
      + '<div class="over" id="stamp" hidden></div>'
      + '<div class="over paused" id="pausebox" hidden><h2>Paused</h2><button type="button" class="primary" data-act="pause">Resume</button></div>'
      + '<div class="panel" id="panel" hidden></div></div></div>';
    ui = {
      stage: $('.stage'), folders: {}, queue: [], figs: [], bits: [], t: 0, spawnT: 0, paused: false, stampLeft: 0,
      panel: null, last: null, frame: 0, piled: {}, colors: colors(), geo: null
    };
    for (var i = 0; i < agency.capacity; i++) ui.figs.push({ kind: 'idle', law: null, slot: i, x: null, y: null, phase: i * 1.7 });
    if (demo) playDemo(demo);
    if (S.over) { endScreen(); return; }
    toStage();
    layout();
    beginYear(!!demo);
    var fonted = ui;
    if (document.fonts) document.fonts.ready.then(function () { if (ui === fonted) { ui.need = null; replaceFolders(); } });
    if (demo) finishDemo(demo);
    else if (S.year === G.FIRST_YEAR) hints();
    var mine = ui;
    window.requestAnimationFrame(function tick(now) {
      if (ui !== mine) return;
      step(now);
      window.requestAnimationFrame(tick);
    });
  }

  function toStage() { var w = $('.wrap'); if (w) w.scrollIntoView({ block: 'start', behavior: 'instant' }); }
  function toggleFull() {
    if (document.fullscreenElement) document.exitFullscreen();
    else document.documentElement.requestFullscreen();
  }

  function playDemo(target) {
    while (!S.over && (target === 'end' || S.year < +target)) S = G.nextYear(agency, G.staffEverythingThatFits(agency, S));
  }
  // Mid year: every folder of the year is on the belt, and the first half that fits is staffed.
  function finishDemo() {
    var now = ui.queue.slice();
    now.forEach(function (q) { spawn(q.id, true); });
    ui.queue = [];
    now.slice(0, Math.ceil(now.length / 2)).forEach(function (q) {
      if (!G.fits(agency, S, q.id)) return;
      S = G.staff(agency, S, q.id);
      ui.folders[q.id].remove();
      delete ui.folders[q.id];
    });
    compact();
    ui.t = SECONDS[level] / 2;
    $('#prog').style.width = '50%';
    sync(true);
    refresh();
  }

  function colors() {
    var css = getComputedStyle(document.documentElement);
    var out = {};
    ['tangerine', 'topic-transit-ink', 'brown', 'line-strong', 'ink', 'marigold'].forEach(function (k) {
      out[k] = css.getPropertyValue('--b-' + k).trim();
    });
    return out;
  }

  /* ---- layout of the figures ---- */
  function layout() {
    var floor = $('#floor'), cv = $('#cv'), dpr = window.devicePixelRatio || 1;
    var w = floor.clientWidth, h = floor.clientHeight;
    cv.width = w * dpr; cv.height = h * dpr;
    cv.style.width = w + 'px'; cv.style.height = h + 'px';
    var ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    var zones = ['#zb', '#zt', '#zp'].map(function (id) {
      var z = $(id), head = z.querySelector('h4').offsetHeight + 4;
      return { x: z.offsetLeft + 5, y: z.offsetTop + head, w: z.clientWidth - 8, h: z.clientHeight - head - 3 };
    });
    var cell = 30;
    var n = agency.capacity;
    while (cell > 4 && zones.some(function (z) { return Math.floor(z.w / cell) * Math.floor(z.h / cell) < n; })) cell -= 0.5;
    ui.geo = { ctx: ctx, w: w, h: h, cell: cell, zones: zones };
    ui.figs.forEach(function (f) { var p = target(f); f.x = p.x; f.y = p.y; });
  }
  function target(f) {
    var g = ui.geo, z = g.zones[f.kind === 'idle' ? 0 : f.kind === 'temp' ? 1 : 2];
    var cols = Math.max(1, Math.floor(z.w / g.cell));
    var pad = (z.w - cols * g.cell) / 2;
    return { x: z.x + pad + (f.slot % cols) * g.cell + g.cell / 2, y: z.y + Math.floor(f.slot / cols) * g.cell + g.cell / 2 };
  }

  // Move figures so the desks match the rules. `keep` holds laws whose sunset staff have not stood up yet.
  function sync(snap, keep) {
    var want = {};
    agency.cards.forEach(function (c) {
      var e = S.cards[c.id];
      if (e && e.status === 'staffed') want[c.id] = { perm: c.s, temp: e.staffedYear === S.year && !S.over ? c.o : 0 };
    });
    (keep || []).forEach(function (id) { want[id] = { perm: card(id).s, temp: 0 }; });
    var have = {};
    var freed = [];
    ui.figs.forEach(function (f, i) {
      if (f.kind === 'idle') return;
      var h = have[f.law] || (have[f.law] = { perm: 0, temp: 0 });
      if (want[f.law] && h[f.kind] < want[f.law][f.kind]) { h[f.kind]++; return; }
      freed.push({ x: f.x, y: f.y, kind: f.kind });
      f.kind = 'idle'; f.law = null; f.slot = i;
    });
    var used = { temp: {}, perm: {} };
    ui.figs.forEach(function (f) { if (f.kind !== 'idle') used[f.kind][f.slot] = true; });
    var next = { temp: 0, perm: 0 };
    var idle = ui.figs.filter(function (f) { return f.kind === 'idle'; });
    Object.keys(want).forEach(function (id) {
      ['perm', 'temp'].forEach(function (kind) {
        for (var k = (have[id] ? have[id][kind] : 0); k < want[id][kind] && idle.length; k++) {
          var f = idle.shift();
          while (used[kind][next[kind]]) next[kind]++;
          used[kind][next[kind]] = true;
          f.kind = kind; f.law = id; f.slot = next[kind];
        }
      });
    });
    if (snap || reduced) ui.figs.forEach(function (f) { var p = target(f); f.x = p.x; f.y = p.y; });
    return freed;
  }

  function burst(list) {
    if (reduced) return;
    list.forEach(function (p) {
      for (var i = 0; i < 4; i++) {
        ui.bits.push({ x: p.x, y: p.y, vx: Math.cos(i * 1.6 + p.x) * 45, vy: -40 - 18 * i, life: 0.9 });
      }
    });
  }

  function draw(dt, now) {
    var g = ui.geo, ctx = g.ctx, c = g.cell, col = ui.colors;
    var still = ui.paused || reduced;
    ctx.clearRect(0, 0, g.w, g.h);
    function person(x, y, color, seated) {
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc(x, y - c * (seated ? 0.14 : 0.22), c * 0.19, 0, 7);
      ctx.fill();
      ctx.fillRect(x - c * 0.22, y + c * (seated ? 0.07 : -0.01), c * 0.44, c * (seated ? 0.24 : 0.42));
    }
    // Empty places left in the bullpen: solid grey chairs for seats taken for good.
    ui.figs.forEach(function (f, i) {
      if (f.kind === 'idle') return;
      var home = target({ kind: 'idle', slot: i });
      if (f.kind === 'perm') {
        ctx.fillStyle = col['line-strong'];
        ctx.fillRect(home.x - c * 0.42, home.y - c * 0.42, c * 0.84, c * 0.84);
      } else {
        ctx.strokeStyle = col['line-strong'];
        ctx.lineWidth = 1;
        ctx.strokeRect(home.x - c * 0.3, home.y - c * 0.3, c * 0.6, c * 0.6);
      }
    });
    ui.figs.forEach(function (f) {
      var p = target(f);
      var k = still ? 1 : Math.min(1, dt * 4.5);
      f.x += (p.x - f.x) * k; f.y += (p.y - f.y) * k;
      var walking = Math.abs(p.x - f.x) + Math.abs(p.y - f.y) > 2;
      var hop = walking ? -Math.abs(Math.sin(now / 70 + f.phase)) * c * 0.3
        : (f.kind === 'perm' || still ? 0 : Math.sin(now / (f.kind === 'temp' ? 110 : 420) + f.phase) * c * 0.06);
      var color = f.kind === 'idle' ? col.tangerine : f.kind === 'temp' ? col['topic-transit-ink'] : col.brown;
      var seated = f.kind === 'perm' && !walking;
      person(f.x, f.y + hop, color, seated);
      if (seated) {
        ctx.fillStyle = col.ink;
        ctx.fillRect(f.x - c * 0.44, f.y + c * 0.32, c * 0.88, Math.max(1, c * 0.11));
      }
    });
    ui.bits = ui.bits.filter(function (b) {
      if (!ui.paused) { b.life -= dt; b.x += b.vx * dt; b.y += b.vy * dt; b.vy += 160 * dt; }
      ctx.fillStyle = col.marigold;
      ctx.strokeStyle = col.brown;
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.arc(b.x, b.y, 3, 0, 7); ctx.fill(); ctx.stroke();
      return b.life > 0;
    });
  }

  /* ---- folders ---- */
  // The height the year's tallest folder needs at the narrowest width, measured on a hidden folder.
  function tallest(width) {
    var key = S.year + ':' + width;
    if (!ui.need || ui.need.key !== key) {
      var h = 44;
      agency.cards.forEach(function (c) {
        if (c.year !== S.year) return;
        var probe = folderEl(c);
        probe.classList.add('small');
        probe.style.visibility = 'hidden';
        probe.style.width = width + 'px';
        probe.querySelector('.ln').textContent = c.num.replace('Local Law ', '').replace(' of ', '/');
        $('#belt').appendChild(probe);
        h = Math.max(h, fit(probe, c, 0, 200, 10));
        probe.remove();
      });
      ui.need = { key: key, h: h };
    }
    return ui.need.h;
  }
  function beltSlots(n) {
    // Smaller slots cut off badges, short titles or law numbers, so such a year scrolls instead.
    var belt = $('#belt'), w = belt.clientWidth - 12, h = belt.clientHeight - 8, best = null;
    var minW = w > 600 ? 104 : 86, minH = tallest(minW - 4) + 6;
    for (var rows = 1; rows <= 8; rows++) {
      var cols = Math.max(1, Math.ceil(n / rows));
      // Keep a sensible minimum number of columns so quiet years do not make giant folders.
      cols = Math.max(cols, w > 600 ? 7 : 3);
      var sw = w / cols, sh = h / Math.max(rows, 2);
      var score = Math.min(sw / 1.25, sh);
      if (sw < minW || sh < minH) continue;
      if (!best || score > best.score) best = { rows: rows, cols: cols, sw: sw, sh: sh, h: h, score: score };
    }
    if (best) return best;
    var across = Math.max(1, Math.floor(w / minW)), down = Math.ceil(n / across);
    return { scroll: true, rows: down, cols: across, sw: w / across, sh: minH + 8, h: down * (minH + 8) };
  }
  function kindOf(c) { return c.s && c.o ? 'both' : c.o ? 'once' : 'ongoing'; }
  // Set the folder's text size and return the height its number, title and badges need, up to `max`.
  function fit(el, c, h, max, from) {
    var ft = el.querySelector('.ft'), ln = el.querySelector('.ln'), bd = el.querySelector('.bd');
    function rest() { return ln.offsetHeight + bd.offsetHeight + 10; }
    el.style.height = '';
    if (c.short) {
      // The short title is shown whole in at most 3 lines: step the type down until it fits.
      ft.style.overflowWrap = '';
      var size = from || 12;
      for (; size >= 7; size--) {
        ft.style.fontSize = size + 'px';
        ft.style.lineHeight = (size + 3) + 'px';
        if (ft.scrollWidth <= ft.clientWidth && ft.offsetHeight <= 3 * (size + 3) && rest() + ft.offsetHeight <= max) break;
      }
      if (size < 7) ft.style.overflowWrap = 'anywhere';
      return Math.min(max, Math.max(h, rest() + ft.offsetHeight));
    }
    ft.style.display = '';
    var line = el.classList.contains('small') ? 12 : 13;
    h = Math.min(max, Math.max(h, rest() + line));
    var lines = Math.max(0, Math.min(3, Math.floor((h - rest()) / line)));
    ft.style.webkitLineClamp = String(lines);
    if (!lines) ft.style.display = 'none';
    return h;
  }
  // This year's laws whose folders are on the belt, in the order they arrived.
  function onBelt() { return agency.cards.filter(function (c) { return c.year === S.year && ui.folders[c.id]; }); }
  // A scrolling belt closes the gap a folder leaves, so the first row is never empty while folders remain.
  function compact() {
    if (!$('#belt').classList.contains('scroll')) return;
    if (onBelt().length) replaceFolders();
    else $('#belt').style.setProperty('--belt-h', '0px');
  }
  function showMore() {
    var belt = $('#belt'), edge = belt.scrollTop + belt.clientHeight;
    $('#more').hidden = !(belt.classList.contains('scroll') && onBelt().some(function (c) {
      var el = ui.folders[c.id];
      return el.offsetTop + el.offsetHeight > edge + 1;
    }));
  }
  // Two-colour folders: blue takes about the one-time share, moved as needed so each badge sits on its own colour.
  function cutColours(el, c) {
    if (!c.s || !c.o) return;
    var once = el.querySelector('.b1'), ongoing = el.querySelector('.bs');
    var low = once.offsetLeft + once.offsetWidth, high = ongoing.offsetLeft;
    var share = el.clientWidth * c.o / (c.s + c.o);
    el.style.setProperty('--cut', Math.round(low <= high ? Math.min(high, Math.max(low, share)) : low) + 'px');
  }
  function replaceFolders() {
    var list = agency.cards.filter(function (c) { return c.year === S.year; });
    list.forEach(function (c, i) { if (ui.folders[c.id]) place(ui.folders[c.id], c, i, list.length); });
  }
  function place(el, c, index, n) {
    var belt = $('#belt');
    var s = beltSlots(n);
    belt.classList.toggle('scroll', !!s.scroll);
    // Measured again now that a scrollbar, if any, has taken its width.
    s = beltSlots(n);
    // A scrolling belt fills row by row from the top with the folders still on it, and is only as tall as they are.
    if (s.scroll) index = onBelt().indexOf(c);
    belt.style.setProperty('--belt-h', (s.scroll ? Math.ceil(onBelt().length / s.cols) * s.sh + 10 : s.h + 8) + 'px');
    var col = s.scroll ? index % s.cols : Math.floor(index / s.rows);
    var row = s.scroll ? Math.floor(index / s.cols) : s.rows - 1 - (index % s.rows);
    var size = 0.8 + 0.2 * Math.min(1, Math.sqrt((c.s + c.o) / 14));
    var w = Math.max(48, Math.min(160, s.sw - 8) * size), h = Math.max(44, Math.min(124, s.sh - 12) * size);
    // A crowded year on a narrow screen uses the whole slot, so the law number is never cut off.
    if (s.sw < 100) { w = s.sw - 4; h = Math.max(44, Math.min(90, s.sh - 10)); }
    w = Math.max(w, Math.min(s.sw - 4, s.sw >= 104 ? 100 : 84));
    el.style.width = w + 'px';
    el.classList.toggle('small', h < 74 || w < 72);
    // Narrow folders write the law number as 155/2023 so it is never cut off.
    el.querySelector('.ln').textContent = w < 110 ? c.num.replace('Local Law ', '').replace(' of ', '/') : lawNum(c);
    // Scrolling rows need room under each folder for the next row's tab.
    h = fit(el, c, h, Math.min(124, s.sh - (s.scroll ? 10 : 6)));
    // Fill from the pile end (right) toward the chute, standing on the belt.
    var x = 6 + (s.cols - 1 - col) * s.sw + (s.sw - w) / 2;
    var y = s.scroll ? 10 + row * s.sh
      : Math.max(10, s.h - (s.rows - row) * s.sh + s.sh - h - 2 - (s.rows === 1 ? (s.h - s.sh) / 2 : 0));
    el.style.left = x + 'px';
    el.style.top = y + 'px';
    el.style.height = h + 'px';
    cutColours(el, c);
    return { x: x, y: y };
  }
  function folderEl(c) {
    var el = document.createElement('button');
    el.type = 'button';
    el.className = 'folder ' + kindOf(c);
    el.setAttribute('data-act', 'folder');
    el.setAttribute('data-id', c.id);
    var words = c.title.split(' ');
    var label = c.num + '. ' + c.title + '. ' + (c.s ? c.s + ' ongoing. ' : '') + (c.o ? c.o + ' one-time. ' : '')
      + (c.reportLaws ? 'Report. ' : '') + (c.sunset_year ? 'Ends ' + c.sunset_year + '.' : '');
    el.setAttribute('aria-label', label);
    var face = c.short || words.slice(0, 5).join(' ').replace(/[,.:\u2026]+$/, '') + (words.length > 5 ? '\u2026' : '');
    el.innerHTML = '<span class="ln">' + esc(lawNum(c)) + '</span><span class="ft' + (c.short ? ' short' : '') + '">' + esc(face) + '</span><span class="bd">'
      + (c.o ? '<span class="b1">' + ICONS.clock + c.o + '</span>' : '') + (c.s ? '<span class="bs">' + ICONS.loop + c.s + '</span>' : '')
      + (c.reportLaws ? '<span>' + ICONS.paper + '</span>' : '') + (c.sunset_year ? '<span class="ends">ends ' + c.sunset_year + '</span>' : '') + '</span>';
    return el;
  }
  function spawn(id, instant) {
    var c = card(id);
    if (G.statusOf(S, id) !== 'new') return;
    var el = folderEl(c);
    $('#belt').appendChild(el);
    ui.folders[id] = el;
    var list = agency.cards.filter(function (x) { return x.year === S.year; });
    var at = place(el, c, list.indexOf(c), list.length);
    if (!instant && !reduced && el.animate) {
      var from = -at.x + 20;
      el.animate([
        { transform: 'translate(' + from + 'px,' + (-at.y - 90) + 'px) scale(0.6)', offset: 0 },
        { transform: 'translate(' + from + 'px,0) scale(1.18,0.78)', offset: 0.22 },
        { transform: 'translate(' + (from * 0.85) + 'px,0) scale(0.95,1.05)', offset: 0.32 },
        { transform: 'translate(0,0) scale(1)', offset: 1 }
      ], { duration: 1800, easing: 'ease-out' });
    }
  }

  // Send a copy of a folder across the stage to the shelf or the pile.
  function fly(el, to) {
    if (reduced || !el.animate) return;
    var a = el.getBoundingClientRect(), b = to.getBoundingClientRect(), s = ui.stage.getBoundingClientRect();
    var ghost = document.createElement('div');
    ghost.className = el.classList.contains('folder') ? el.className : 'folder';
    ghost.innerHTML = el.innerHTML;
    ghost.style.cssText = '--cut:' + el.style.getPropertyValue('--cut') + ';left:' + (a.left - s.left) + 'px;top:' + (a.top - s.top) + 'px;width:' + a.width + 'px;height:' + a.height + 'px;z-index:5;pointer-events:none';
    ui.stage.appendChild(ghost);
    ghost.animate([{ transform: 'none', opacity: 1 }, { transform: 'translate(' + (b.left + b.width / 2 - a.left - a.width / 2) + 'px,' + (b.top + b.height / 2 - a.top - a.height / 2) + 'px) scale(0.15)', opacity: 0.5 }],
      { duration: 600, easing: 'cubic-bezier(.5,0,.8,.6)' }).onfinish = function () { ghost.remove(); };
  }

  function floatAt(el, text, minus) {
    var a = el.getBoundingClientRect(), s = ui.stage.getBoundingClientRect();
    var f = document.createElement('span');
    f.className = 'float' + (minus ? ' minus' : '');
    f.textContent = text;
    f.style.left = Math.max(4, Math.min(s.width - 70, a.left - s.left + a.width / 2 - 20)) + 'px';
    f.style.top = Math.max(40, a.top - s.top + a.height / 3) + 'px';
    ui.stage.appendChild(f);
    window.setTimeout(function () { f.remove(); }, 1500);
  }

  /* ---- HUD, shelf, pile ---- */
  function refresh() {
    $('#free').textContent = agency.capacity - G.load(agency, S);
    var piled = G.pile(agency, S);
    $('#pilen').textContent = piled.length;
    $('#pileb').textContent = piled.length;
    $('#score').textContent = num(S.score + G.pendingScore(agency, S));
    $('#spines').innerHTML = agency.cards.filter(function (c) { return G.statusOf(S, c.id) === 'staffed'; }).map(function (c) {
      return '<i data-id="' + esc(c.id) + '"></i>';
    }).join('');
    stack(piled);
  }

  function stack(piled) {
    var box = $('#stack'), w = box.clientWidth, h = box.clientHeight, n = piled.length;
    var cols = w > 250 ? 8 : 3, lh = 12;
    while (Math.ceil(n / cols) * lh > h - 2) {
      if (lh > 6) lh -= 1; else cols += 1;
    }
    var cw = w / cols;
    var shades = ['var(--b-brown)', 'var(--b-tangerine)', 'var(--b-marigold)', 'var(--b-lightblue)'];
    var seen = {};
    box.innerHTML = piled.slice().sort(function (a, b) { return a.year - b.year; }).map(function (c, i) {
      var fresh = !ui.piled[c.id];
      seen[c.id] = true;
      return '<i class="' + (fresh && !reduced ? 'new' : '') + '" style="left:' + ((i % cols) * cw + 1 + (i % 3)) + 'px;bottom:' + (Math.floor(i / cols) * lh)
        + 'px;width:' + Math.max(4, cw - 6) + 'px;height:' + Math.max(3, lh - 1) + 'px;background:' + shades[c.year % 4] + '"></i>';
    }).join('');
    ui.piled = seen;
    $('#pilebox').classList.toggle('high', n >= HIGH_PILE);
    $('#pilebox').setAttribute('aria-label', 'Pile ' + n);
  }

  function quake(el) {
    if (reduced) return;
    el.classList.remove('quake');
    void el.offsetWidth;
    el.classList.add('quake');
  }

  /* ---- the year ---- */
  function beginYear(quiet) {
    var year = S.year;
    ui.t = 0; ui.spawnT = 0; ui.fast = null;
    Object.keys(ui.folders).forEach(function (id) { ui.folders[id].remove(); });
    ui.folders = {};
    $('#belt').scrollTop = 0;
    $('#belt').classList.remove('scroll');
    var list = agency.cards.filter(function (c) { return c.year === year; });
    var gap = noClock ? 0.14 : 0.7 * SECONDS[level] / Math.max(1, list.length);
    ui.queue = list.map(function (c, i) { return { id: c.id, at: 0.3 + i * gap }; });
    $('#year').textContent = year;
    var freed = sync(quiet);
    if (!quiet && S.released.length) { SFX.chime(); burst(freed); }
    refresh();
    $('#prog').style.width = '0';
    say(String(year));
  }

  function endYear() {
    if (ui.stampLeft > 0 || S.over) return;
    closePanel();
    hideTip();
    ui.queue.forEach(function (q) { spawn(q.id, true); });
    ui.queue = [];
    var year = S.year;
    var free = agency.capacity - G.load(agency, S);
    var staffed = agency.cards.filter(function (c) {
      var e = S.cards[c.id];
      return e && e.status === 'staffed' && e.staffedYear === year;
    }).length;
    var missed = agency.cards.filter(function (c) { return c.year === year && G.statusOf(S, c.id) === 'new'; });
    var before = G.pile(agency, S).length;
    var score = S.score + G.pendingScore(agency, S);
    missed.forEach(function (c) {
      var el = ui.folders[c.id];
      if (el) { fly(el, $('#pilebox')); el.remove(); delete ui.folders[c.id]; }
    });
    S = applyMove(agency, S, moves, ['n']);
    var pileNow = G.pile(agency, S).length;
    var freed = sync(false, S.released);
    burst(freed);
    refresh();
    if (missed.length) SFX.thud(); else SFX.stamp();
    if (S.score < score) floatAt($('#pilebox'), '\u2212' + num(score - S.score), true);
    if (Math.floor(pileNow / 10) > Math.floor(before / 10)) quake(ui.stage);
    var box = $('#stamp');
    box.innerHTML = '<div class="stamp"><h2>' + year + ' closed</h2><div class="nums"><div><b>' + staffed + '</b><span>staffed</span></div><div><b>'
      + missed.length + '</b><span>piled</span></div><div><b>' + free + '</b><span>staff free</span></div></div></div>';
    box.hidden = false;
    ui.stampLeft = 2;
    say(year + ' closed');
  }

  function drawClock() { $('#prog').style.width = Math.min(100, 100 * ui.t / SECONDS[level]) + '%'; }
  // Once the year's last law has arrived: point at Next year when this year's laws no longer fit, and close the
  // year quickly when all of them are staffed and nothing on the pile fits either.
  function pace() {
    var arrived = !ui.queue.length;
    $('[data-act="next"]').classList.toggle('attn', arrived && G.yearStuck(agency, S));
    if (noClock) return;
    var done = arrived && G.yearStaffed(agency, S)
      && !G.pile(agency, S).some(function (c) { return G.fits(agency, S, c.id); });
    if (ui.fast && !done) {
      ui.t = ui.fast.from;
      ui.fast = null;
      drawClock();
    } else if (!ui.fast && done && !ui.panel && SECONDS[level] - ui.t > FAST_SECONDS) {
      ui.fast = { from: ui.t, rate: (SECONDS[level] - ui.t) / FAST_SECONDS };
      say('All of this year\u2019s laws are staffed. Closing the year.');
    }
  }

  function step(now) {
    var dt = ui.last === null ? 0 : Math.min(0.1, (now - ui.last) / 1000);
    ui.last = now;
    var held = ui.paused || help.open || leave.open;
    ui.stage.classList.toggle('still', held || !!ui.panel);
    if (!held && ui.stampLeft > 0) {
      ui.stampLeft -= dt;
      if (ui.stampLeft <= 0) {
        $('#stamp').hidden = true;
        if (S.over) { endScreen(); SFX.fanfare(); return; }
        beginYear(false);
      }
    } else if (!held) {
      pace();
      if (!ui.panel) {
        ui.spawnT += dt;
        while (ui.queue.length && ui.queue[0].at <= ui.spawnT) spawn(ui.queue.shift().id, false);
        if (!noClock) {
          ui.t += dt * (ui.fast ? ui.fast.rate : 1);
          drawClock();
          if (ui.t >= SECONDS[level]) endYear();
        }
      }
    }
    showMore();
    draw(dt, now);
  }

  /* ---- actions ---- */
  function staffLaw(id, el) {
    var c = card(id);
    if (!G.fits(agency, S, id)) {
      SFX.buzz();
      el.classList.remove('shake'); void el.offsetWidth; el.classList.add('shake');
      say('Not enough staff');
      return false;
    }
    var before = S.score + G.pendingScore(agency, S);
    S = applyMove(agency, S, moves, ['s', id]);
    var gain = S.score + G.pendingScore(agency, S) - before;
    floatAt(el, '+' + gain);
    fly(el, $('#spines'));
    SFX.staff();
    if (ui.folders[id]) { ui.folders[id].remove(); delete ui.folders[id]; compact(); }
    sync(false);
    refresh();
    say(c.num + ' staffed');
    return true;
  }

  function panelRows(kind) {
    var list = kind === 'pile' ? G.pile(agency, S).slice().reverse()
      : agency.cards.filter(function (c) {
        // A one-time law from an earlier year holds no staff, so there is nothing to stop.
        return G.statusOf(S, c.id) === 'staffed' && (c.s > 0 || S.cards[c.id].staffedYear === S.year);
      }).reverse();
    if (ui.pick) list.sort(function (a, b) { return (b.id === ui.pick) - (a.id === ui.pick); });
    return list.map(function (c) {
      return '<li><div>' + esc(c.num) + ' ' + esc(c.title) + '<small>' + (c.s ? c.s + ' ongoing ' : '') + (c.o ? c.o + ' one-time' : '') + (c.sunset_year ? ', ends ' + c.sunset_year : '') + '</small><a class="law" href="' + esc(c.url) + '" target="_blank" rel="noopener">Read the law</a></div>'
        + '<button type="button" data-act="' + (kind === 'pile' ? 'restaff' : 'stop') + '" data-id="' + esc(c.id) + '"' + '>'
        + (kind === 'pile' ? 'Staff' : 'Stop') + '</button></li>';
    }).join('');
  }
  function openPanel(kind, pick) {
    if (ui.paused || ui.stampLeft > 0) return;
    ui.panel = kind; ui.pick = pick || null;
    var p = $('#panel');
    p.innerHTML = '<div class="phead"><h3>' + (kind === 'pile' ? 'Pile' : 'Shelf') + '</h3><button type="button" data-act="close">Close</button></div><ul>' + panelRows(kind) + '</ul>';
    p.hidden = false;
    p.querySelector('button').focus();
  }
  function closePanel() {
    if (!ui || !ui.panel) return;
    ui.panel = null;
    $('#panel').hidden = true;
  }
  function redrawPanel() {
    var ul = $('#panel ul'), y = ul.scrollTop;
    ul.innerHTML = panelRows(ui.panel);
    ul.scrollTop = y;
  }

  function hints() {
    var s = ui.stage.getBoundingClientRect();
    // Upright and short screens get one stack over the desks, clear of the folders.
    var stacked = null;
    if (window.matchMedia('(max-aspect-ratio: 1/1), (max-height: 500px)').matches) {
      stacked = document.createElement('div');
      stacked.className = 'hintstack';
      ui.stage.appendChild(stacked);
      stacked.style.top = ($('#floor').getBoundingClientRect().top - s.top + 4) + 'px';
    }
    [['Click a law to staff it.', '#belt', 0.2, 0.15], ['Staff on one-time work come back.', '#zt', 0.5, 0.3], ['Staff on ongoing work stay until the law ends or you stop it.', '#zp', 0.55, 0.3]].forEach(function (h) {
      var r = $(h[1]).getBoundingClientRect();
      var el = document.createElement('div');
      el.className = 'hint';
      el.textContent = h[0];
      if (stacked) { stacked.appendChild(el); return; }
      ui.stage.appendChild(el);
      var x = r.left - s.left + r.width * h[2] - el.offsetWidth / 2;
      el.style.left = Math.max(4, Math.min(s.width - el.offsetWidth - 4, x)) + 'px';
      el.style.top = (r.top - s.top + r.height * h[3]) + 'px';
    });
  }
  function dropHints() {
    if (ui) Array.prototype.forEach.call(app.querySelectorAll('.hint, .hintstack'), function (h) { h.remove(); });
  }

  function togglePause() {
    if (!ui) return;
    closePanel();
    hideTip();
    ui.paused = !ui.paused;
    $('#pausebox').hidden = !ui.paused;
    if (ui.paused) $('#pausebox button').focus();
  }
  function toggleSound() {
    muted = !muted;
    var b = $('[data-act="sound"]');
    if (b) b.setAttribute('aria-pressed', String(!muted));
  }

  /* ---------------- end ---------------- */
  // Rank thresholds are set around what the three difficulties can reach (about 25 to 65 percent).
  function rankFor(share) { return RANKS[share < 0.35 ? 0 : share < 0.45 ? 1 : share < 0.6 ? 2 : 3]; }
  function chart() {
    var c = agency.in_force;
    var max = Math.max.apply(null, c.concat(agency.capacity));
    return '<section class="chart-card c-lg"><div class="c-head"><h3 class="c-title">' + 'Laws passed since 2014 left ' + agency.code + ' with '
      + num(c[c.length - 1]) + ' ongoing or repeating duties by 2026</h3></div><div class="c-plot"><div class="cols">'
      + c.map(function (v, i) {
        return '<div class="col"><b>' + num(v) + '</b><i style="height:' + (92 * v / max) + '%;animation-delay:' + (i * 0.08) + 's"></i></div>';
      }).join('')
      + '<div class="cap" style="bottom:' + (92 * agency.capacity / max) + '%"><span>Your staff</span></div></div><div class="yrs">'
      + c.map(function (v, i) { return '<span>' + (G.FIRST_YEAR + i) + '</span>'; }).join('') + '</div></div></section>';
  }

  function endScreen() {
    var r = G.results(agency, S);
    ui = null;
    hideTip();
    document.body.classList.remove('playing');
    var rank = rankFor(r.carriedOut / r.duties);
    app.innerHTML = '<div class="screen"><div class="menurow"><button type="button" data-act="menu">Menu</button></div><h2 class="rank" tabindex="-1">' + rank + '</h2>'
      + '<div class="nums four"><div><b>' + num(r.carriedOut) + ' of ' + num(r.duties) + '</b><span>duties carried out</span></div>'
      + '<div><b>' + num(r.pileLaws) + '</b><span>laws left on the pile</span></div>'
      + '<div><b>' + r.ranOutYear + '</b><span>year your staff ran out</span></div>'
      + '<div><b>' + num(r.score) + '</b><span>score</span></div></div>'
      + postBox()
      + chart()
      + '<p>Every folder was a real local law. See what each one requires in the <a href="' + TRACKER + '" target="_blank" rel="noopener">Duties Tracker</a>.</p>'
      + '<details><summary>What the City\'s records show for this agency\'s required reports</summary>'
      + '<table><thead><tr><th scope="col">Filing status</th><th scope="col">Duties</th></tr></thead><tbody>'
      + agency.filing.map(function (f) { return '<tr><td>' + esc(f[0]) + '</td><td>' + num(f[1]) + '</td></tr>'; }).join('')
      + '</tbody></table></details>'
      + '<div class="startrow"><button type="button" class="primary" data-act="again">Play again</button>'
      + '<button type="button" data-act="another">Try another agency</button><button type="button" data-act="copy">Copy my result</button></div>'
      + '<a class="tap" href="' + BOARD + '">Leaderboard</a>'
      + helpButton() + '</div>';
    ui = null;
    var text = 'I ran ' + agency.code + ' for 13 years in Duty Calls: ' + r.carriedOut + ' of ' + r.duties + ' duties carried out, ' + r.pileLaws + ' laws left on the pile.';
    $('[data-act="copy"]').setAttribute('data-text', text);
    wirePost();
    focusHeading();
    say(rank);
  }

  /* ---------------- leaderboard ---------------- */
  // The server's name rules (length, Latin letters, at least two of them). Its blocked-word list stays on the server.
  function cleanName(raw) {
    var n = String(raw).normalize('NFC').trim().replace(/\s+/g, ' ');
    var length = Array.from(n).length;
    if (length < 2 || length > 20) return null;
    if (!/^(?:(?=\p{Script=Latin})\p{L}\p{M}{0,3}|[0-9 .'\u2019-])+$/u.test(n)) return null;
    if ((n.match(/\p{L}/gu) || []).length < 2) return null;
    if (/\p{Default_Ignorable_Code_Point}/u.test(n)) return null;
    return n;
  }
  function postBox() {
    if (demoGame) return '';
    if (noClock) return '<p>Games played with the clock off are not ranked.</p>';
    return '<section class="post"><h3>Put your score on the leaderboard</h3><form novalidate><label for="pname">Name</label>'
      + '<div class="row"><input id="pname" type="text" autocomplete="nickname" aria-describedby="phelp"><button type="submit" class="primary">Post score</button></div>'
      + '<p id="phelp">2 to 20 characters. Your name and score will be public.</p></form><p id="pmsg" aria-live="polite"></p></section>';
  }
  // a random key for this browser, so an approved name stays with the player who earned it
  function playerKey() {
    try {
      var key = window.localStorage.getItem('dutyCallsPlayer');
      // a stored value that is not a key is replaced, or every post from this browser would wait for review
      if (!key || key.length !== 36 || !/^[0-9a-f-]+$/.test(key)) {
        key = window.crypto.randomUUID();
        window.localStorage.setItem('dutyCallsPlayer', key);
      }
      return key;
    } catch (e) { return undefined; }
  }
  function wirePost() {
    var form = $('.post form');
    if (!form) return;
    var input = $('#pname'), button = form.querySelector('button'), msg = $('#pmsg');
    var game = { agency: agency.code, difficulty: level, moves: moves.slice() };
    var board = agency.code + ' ' + LEVEL_NAMES[level];
    try { input.value = window.localStorage.getItem('dutyCallsName') || ''; } catch (e) { /* storage is off */ }
    var badName = 'That name can\'t be used. Try another.';
    function fail(status, error) {
      button.disabled = false;
      msg.textContent = error === 'name_not_allowed' || error === 'invalid name' ? badName
        : status === 429 || error === 'rate_limited' ? 'Too many tries. Wait a minute and try again.'
        : status === 409 && error === 'stale_page' ? 'The game was just updated. Reload the page and play again to post a score.'
        : status === 409 && error === 'duplicate' ? 'This game is already on the leaderboard.'
        : status === 409 ? 'The leaderboard is updating. Try again in a few minutes.'
        : 'The leaderboard could not be reached. Try again.';
    }
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      if (button.disabled) return;
      msg.textContent = '';
      var player = cleanName(input.value);
      if (player === null) { fail(0, 'invalid name'); return; }
      button.disabled = true;
      window.fetch(API + '/scores', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: player, agency: game.agency, difficulty: game.difficulty, clock: true, moves: game.moves,
          data_version: VERSIONS.data_version, logic_version: VERSIONS.logic_version, player: playerKey() })
      }).then(function (res) {
        return res.json().catch(function () { return {}; }).then(function (body) {
          if (res.status !== 201) { fail(res.status, body.error); return; }
          try { window.localStorage.setItem('dutyCallsName', player); } catch (e) { /* storage is off */ }
          form.remove();
          var link = document.createElement('a');
          link.href = BOARD + '?agency=' + game.agency + '&difficulty=' + game.difficulty;
          link.className = 'tap';
          link.textContent = 'See the leaderboard';
          msg.textContent = 'You are number ' + body.position + ' on the ' + board + ' board. '
            + (body.name_pending === true ? 'Your name will appear after it is reviewed. ' : '');
          msg.appendChild(link);
          link.focus({ preventScroll: true });
        });
      }).catch(function () { fail(0); });
    });
  }

  function copy(button) {
    var text = button.getAttribute('data-text');
    function done() { button.textContent = 'Copied'; say('Copied'); }
    function fallback() {
      var t = document.createElement('textarea');
      t.value = text;
      document.body.appendChild(t);
      t.select();
      if (document.execCommand('copy')) done();
      t.remove();
    }
    if (navigator.clipboard) navigator.clipboard.writeText(text).then(done, fallback);
    else fallback();
  }

  /* ---------------- tooltip ---------------- */
  var press = null, held = false;
  function showTip(el) {
    if (!ui) return;
    var c = card(el.getAttribute('data-id'));
    tip.innerHTML = '<b>' + esc(c.title) + '</b>' + esc(c.sample);
    tip.hidden = false;
    var r = el.getBoundingClientRect();
    var y = r.top - tip.offsetHeight - 12;
    tip.style.left = Math.max(8, Math.min(window.innerWidth - tip.offsetWidth - 8, r.left)) + 'px';
    tip.style.top = (y < 26 ? r.bottom + 6 : y) + 'px';
  }
  function hideTip() { tip.hidden = true; window.clearTimeout(press); }
  function folderOf(e) { return e.target.closest ? e.target.closest('.folder[data-id]') : null; }
  app.addEventListener('mouseover', function (e) { var f = folderOf(e); if (f) showTip(f); });
  app.addEventListener('mouseout', function (e) { if (folderOf(e)) hideTip(); });
  app.addEventListener('focusin', function (e) { var f = folderOf(e); if (f && f.matches(':focus-visible')) showTip(f); });
  app.addEventListener('focusout', function (e) { if (folderOf(e)) hideTip(); });
  app.addEventListener('pointerdown', function (e) {
    held = false;
    var f = folderOf(e);
    if (f && e.pointerType === 'touch') press = window.setTimeout(function () { held = true; showTip(f); }, 450);
  });
  app.addEventListener('pointerup', function () { window.clearTimeout(press); });
  app.addEventListener('pointercancel', function () { window.clearTimeout(press); });
  app.addEventListener('contextmenu', function (e) { if (folderOf(e)) e.preventDefault(); });

  /* ---------------- input ---------------- */
  document.addEventListener('click', function (e) {
    var b = e.target.closest('button[data-act]');
    dropHints();
    if (!b) return;
    wake();
    var act = b.getAttribute('data-act'), id = b.getAttribute('data-id');
    if (act === 'help') { hideTip(); help.showModal(); return; }
    if (act === 'closehelp') { help.close(); return; }
    if (act === 'agency' || act === 'level' || act === 'clock') {
      if (act === 'agency') code = id;
      else if (act === 'level') level = id;
      else noClock = !noClock;
      drawTitle();
      $('[data-act="' + act + '"]' + (id ? '[data-id="' + id + '"]' : '')).focus({ preventScroll: true });
      return;
    }
    if (act === 'start' || act === 'again') { startGame(null); return; }
    if (act === 'another') { titleScreen(); return; }
    if (act === 'copy') { copy(b); return; }
    if (act === 'stay') { leave.close(); return; }
    if (act === 'leave') { leave.close(); titleScreen(); return; }
    if (act === 'menu') {
      if (!ui) titleScreen();
      else { hideTip(); leave.showModal(); }
      return;
    }
    if (!ui) return;
    if (act === 'pause') togglePause();
    else if (act === 'sound') toggleSound();
    else if (act === 'full') toggleFull();
    else if (ui.paused || ui.stampLeft > 0) return;
    else if (act === 'folder') {
      if (held) { held = false; return; }
      hideTip();
      var next = b.nextElementSibling;
      if (staffLaw(id, b)) {
        var to = (next && next.isConnected && next) || $('.folder[data-id]');
        if (to) to.focus({ preventScroll: true });
        hideTip();
      }
    } else if (act === 'next') endYear();
    else if (act === 'pile') openPanel('pile');
    else if (act === 'shelf') openPanel('shelf', e.target.getAttribute('data-id'));
    else if (act === 'close') closePanel();
    else if (act === 'restaff') {
      if (staffLaw(id, b.closest('li'))) { redrawPanel(); $('#panel button').focus(); }
    } else if (act === 'stop') {
      S = applyMove(agency, S, moves, ['x', id]);
      say(card(id).num + ' stopped');
      burst(sync(false));
      fly(b.closest('li'), $('#pilebox'));
      SFX.thud();
      var before = Object.keys(ui.piled).length;
      refresh();
      if (Math.floor(G.pile(agency, S).length / 10) > Math.floor(before / 10)) quake(ui.stage);
      redrawPanel();
      $('#panel button').focus();
    }
  });
  document.addEventListener('keydown', function (e) {
    dropHints();
    if (!ui || help.open || leave.open || e.metaKey || e.ctrlKey || e.altKey) return;
    var k = e.key.toLowerCase();
    if (k === 'p') togglePause();
    else if (k === 'm') toggleSound();
    else if (k === 'escape') closePanel();
  });
  // Escape closes the dialog on its own, which counts as Keep playing.
  leave.addEventListener('close', function () {
    var menu = ui && $('[data-act="menu"]');
    if (menu) menu.focus({ preventScroll: true });
  });
  leave.addEventListener('keydown', function (e) {
    if (e.key !== 'Tab') return;
    var buttons = Array.prototype.slice.call(leave.querySelectorAll('button'));
    var at = buttons.indexOf(document.activeElement);
    e.preventDefault();
    buttons[(at + (e.shiftKey ? -1 : 1) + buttons.length) % buttons.length].focus();
  });
  document.addEventListener('fullscreenchange', function () {
    var b = $('[data-act="full"]');
    if (b) b.setAttribute('aria-pressed', String(!!document.fullscreenElement));
    window.setTimeout(toStage, 200);
  });
  var resizing = null;
  window.addEventListener('resize', function () {
    window.clearTimeout(resizing);
    resizing = window.setTimeout(function () {
      if (!ui) return;
      dropHints();
      layout();
      replaceFolders();
      refresh();
    }, 150);
  });

  // ?demo=DOT:normal:2019 or ?demo=DOT:hard:end auto-plays "staff everything that fits" with the clock off.
  var demo = /[?&]demo=([A-Z]+):(easy|normal|hard):(\d{4}|end)/.exec(window.location.search);
  if (demo && byCode(demo[1])) {
    code = demo[1]; level = demo[2]; noClock = true;
    // after the deferred site.js has added its nav bar, so the scroll to the stage lands
    document.addEventListener('DOMContentLoaded', function () { startGame(demo[3]); });
  } else {
    titleScreen();
  }
})();
"""

HOW = (
    "The laws, duties, and dates come from the NYC Council Duties Tracker at data.nycuriosity.com. The staff number "
    "is a game rule set from the agency's ongoing and repeating duties, an average year of one-time duties, "
    "and the difficulty you chose. It is not the agency's headcount, and real duties differ widely in the work they take."
)

TITLE = "Duty Calls: Run a New York City Agency Through 13 Years of Real Laws | NYCuriosity"
DESCRIPTION = ("A browser game built on the NYC Council Duties Tracker. Staff real local laws at one of six "
               "City agencies and see what ongoing duties do to a fixed staff.")
OG_TITLE = "Duty Calls: can your staff keep up with 13 years of new laws?"
URL = "https://data.nycuriosity.com/games/duty-calls/"
OG_IMAGE = "https://data.nycuriosity.com/assets/og/duty-calls.jpg"

PAGE = """<!DOCTYPE html>
<!-- Generated by pipeline/duty_calls/build_game.py. Do not edit by hand. -->
<html lang="en">
<head>
<meta charset="UTF-8">
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="manifest" href="/site.webmanifest">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="theme-color" content="#170C03">
<title>%(title)s</title>
<meta name="description" content="%(description)s">
<link rel="canonical" href="%(url)s">
<meta property="og:type" content="website">
<meta property="og:url" content="%(url)s">
<meta property="og:title" content="%(og_title)s">
<meta property="og:description" content="%(description)s">
<meta property="og:image" content="%(og_image)s">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:image" content="%(og_image)s">
<link href="https://fonts.googleapis.com/css2?family=Playfair+Display:wght@400;500;600;700&amp;family=JetBrains+Mono:wght@400;500;600;700&amp;family=Inter:wght@400;500;600;700&amp;display=swap" rel="stylesheet">
<link rel="stylesheet" href="/assets/brand.css">
<link rel="stylesheet" href="/assets/chart.css">
<style>%(chrome)s</style>
<style>%(css)s</style>
<script defer src="/assets/site.js?v=20261226"></script>
%(beacon)s
</head>
<body>
%(header)s
<div class="crumbbar"><div class="breadcrumb"><a href="/">Data</a><span>\u203a</span><a href="/games/">Games</a><span>\u203a</span><span>Duty Calls</span></div></div>
<main id="app"><div class="screen"><h1 class="logo">Duty Calls</h1></div></main>
<div class="sr" id="live" aria-live="polite"></div>
<div class="tip" id="tip" role="tooltip" hidden></div>
<dialog id="help" aria-label="How it works"><p>%(how)s</p><button type="button" data-act="closehelp">Close</button></dialog>
<dialog id="leave" aria-labelledby="leaveh"><h2 id="leaveh">Leave this game?</h2><p>Your progress in this game will be lost.</p><div class="startrow"><button type="button" data-act="leave">Leave game</button><button type="button" class="primary" data-act="stay" autofocus>Keep playing</button></div></dialog>
%(footer)s
<script type="application/json" id="data">%(blob)s</script>
<script type="application/json" id="versions">%(versions)s</script>
<script>
%(logic)s
%(js)s</script>
</body>
</html>
"""


BOARD_TITLE = "Duty Calls Leaderboard: Top Scores by Agency | NYCuriosity"
BOARD_DESCRIPTION = ("The highest verified scores in Duty Calls, the game built on the NYC Council Duties Tracker, "
                     "ranked for each of six City agencies at three difficulty levels.")
BOARD_URL = URL + "leaderboard/"
CONTACT = "tal@nycuriosity.com"

BOARD_CSS = """
body { background: var(--b-cream); }
.pill-nav { background: var(--b-surface); border-bottom: 1px solid var(--b-line); padding: 10px clamp(12px, 5vw, 48px); display: flex; gap: 8px; flex-wrap: wrap; justify-content: safe center; }
.pill-nav button { font: 600 14px var(--b-sans); min-height: 44px; min-width: 44px; padding: 4px 12px; border-radius: var(--b-radius-pill); border: 1px solid var(--b-line-strong); background: var(--b-cream); color: var(--b-ink-2); cursor: pointer; }
.pill-nav button[aria-pressed="true"] { background: var(--b-ink); border-color: var(--b-ink); color: var(--b-surface); }
.board { flex: 1; width: 100%; padding: clamp(20px, 4vw, 40px) clamp(8px, 5vw, 48px); }
.charts-inner { max-width: 1100px; margin: 0 auto; display: flex; flex-direction: column; align-items: flex-start; gap: 16px; font-family: var(--b-sans); color: var(--b-ink); }
.board .chart-card { width: 100%; }
.board table { width: 100%; border-collapse: collapse; font-size: 14px; text-align: left; }
.board th, .board td { padding: 10px 12px; border-bottom: 1px solid var(--b-line); vertical-align: top; }
.board th { font-size: 12px; color: var(--b-ink-3); vertical-align: bottom; }
.board td.n { font-family: var(--b-mono); }
.board td.who { overflow-wrap: anywhere; font-weight: 600; }
#state:empty { display: none; }
.play { display: inline-flex; align-items: center; min-height: 44px; padding: 8px 24px; border-radius: var(--b-radius-sm); background: var(--b-tangerine-deep); color: var(--b-surface); font-weight: 600; text-decoration: none; }
.note { font-size: 13px; color: var(--b-ink-2); }
.note a { color: var(--b-link); }
@media (max-width: 560px) {
  .pill-nav { gap: 4px; padding-left: 8px; padding-right: 8px; }
  .pill-nav button { font-size: 13px; padding: 4px 6px; }
  .board table { font-size: 12px; }
  .board th, .board td { padding: 8px 3px; }
  .board th { font-size: 10px; }
}
"""

# Top-level names on purpose: renderBoard is callable from the console and from browser checks.
BOARD_JS = r"""
var LEVEL_IDS = ['easy', 'normal', 'hard'];
var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
var choice = { agency: 'DOT', difficulty: 'normal' };
var boards = null;

function shortDate(iso) {
  var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || '');
  return m ? MONTHS[+m[2] - 1] + ' ' + +m[3] + ', ' + m[1] : '';
}
// Player names are untrusted: every cell is set with textContent.
function renderBoard(rows) {
  var body = document.getElementById('rows');
  body.textContent = '';
  rows.forEach(function (r, i) {
    var tr = document.createElement('tr');
    [['n', i + 1], ['who', r.name], ['n', Number(r.score).toLocaleString('en-US')], ['', r.rank_title],
      ['n', r.ran_out_year === null ? 'Never' : r.ran_out_year], ['', shortDate(r.created_at)]].forEach(function (cell) {
      var td = document.createElement('td');
      td.className = cell[0];
      td.textContent = cell[1];
      tr.appendChild(td);
    });
    body.appendChild(tr);
  });
  document.getElementById('card').hidden = !rows.length;
  document.getElementById('state').textContent = rows.length ? '' : 'No scores yet. Play a game to be the first.';
}
function show() {
  Array.prototype.forEach.call(document.querySelectorAll('.pill-nav button'), function (b) {
    b.setAttribute('aria-pressed', String(choice[b.getAttribute('data-key')] === b.getAttribute('data-id')));
  });
  if (boards) renderBoard((boards[choice.agency] || {})[choice.difficulty] || []);
}
(function () {
  var query = new URLSearchParams(window.location.search);
  var agency = query.get('agency'), difficulty = query.get('difficulty');
  if (document.querySelector('[data-key="agency"][data-id="' + String(agency).replace(/[^A-Z]/g, '') + '"]')) choice.agency = agency;
  if (LEVEL_IDS.indexOf(difficulty) >= 0) choice.difficulty = difficulty;
  Array.prototype.forEach.call(document.querySelectorAll('.pill-nav button'), function (b) {
    b.addEventListener('click', function () {
      choice[b.getAttribute('data-key')] = b.getAttribute('data-id');
      window.history.replaceState(null, '', '?agency=' + choice.agency + '&difficulty=' + choice.difficulty);
      show();
    });
  });
  show();
  // A request that hangs counts as failed after 10 seconds.
  var abort = new AbortController();
  var timer = window.setTimeout(function () { abort.abort(); }, 10000);
  window.fetch('https://games-api.nycuriosity.com/leaderboard', { signal: abort.signal }).then(function (res) {
    if (!res.ok) throw new Error(res.status);
    return res.json();
  }).then(function (data) {
    if (!data.boards) throw new Error('no boards');
    window.clearTimeout(timer);
    boards = data.boards;
    show();
  }).catch(function () {
    document.getElementById('state').textContent = 'The leaderboard could not be loaded. Try again in a minute.';
  });
})();
"""

BOARD_PAGE = """<!DOCTYPE html>
<!-- Generated by pipeline/duty_calls/build_game.py. Do not edit by hand. -->
<html lang="en">
<head>
<meta charset="UTF-8">
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="manifest" href="/site.webmanifest">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="theme-color" content="#170C03">
<title>%(title)s</title>
<meta name="description" content="%(description)s">
<link rel="canonical" href="%(url)s">
<meta property="og:type" content="website">
<meta property="og:url" content="%(url)s">
<meta property="og:title" content="%(title)s">
<meta property="og:description" content="%(description)s">
<meta property="og:image" content="%(og_image)s">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:image" content="%(og_image)s">
<link href="https://fonts.googleapis.com/css2?family=Playfair+Display:wght@400;500;600;700&amp;family=JetBrains+Mono:wght@400;500;600;700&amp;family=Inter:wght@400;500;600;700&amp;display=swap" rel="stylesheet">
<link rel="stylesheet" href="/assets/brand.css">
<link rel="stylesheet" href="/assets/chart.css">
<style>%(chrome)s</style>
<style>%(css)s</style>
<script defer src="/assets/site.js?v=20261226"></script>
%(beacon)s
</head>
<body>
%(header)s
<div class="hero"><div class="hero-inner">
<div class="breadcrumb"><a href="/">Data</a><span>\u203a</span><a href="/games/">Games</a><span>\u203a</span><a href="/games/duty-calls/">Duty Calls</a><span>\u203a</span><span>Leaderboard</span></div>
<h1>Who got the most done with a fixed staff?</h1>
<p>Every score here was checked against the game's rules before it was listed, and each board ranks one agency at one difficulty.</p>
</div></div>
<div class="pill-nav" role="group" aria-label="Agency">%(agencies)s</div>
<div class="pill-nav" role="group" aria-label="Difficulty">%(levels)s</div>
<main class="board"><div class="charts-inner">
<p id="state" aria-live="polite"></p>
<div class="chart-card c-lg" id="card" hidden><table><thead><tr><th scope="col">#</th><th scope="col">Name</th><th scope="col">Score</th><th scope="col">Rank</th><th scope="col">Staff ran out</th><th scope="col">Date</th></tr></thead><tbody id="rows"></tbody></table></div>
<a class="play" href="/games/duty-calls/">Play Duty Calls</a>
<p class="note">Names are chosen by players and reviewed before they appear. To report a name, email <a href="mailto:%(contact)s">%(contact)s</a>.</p>
</div></main>
%(footer)s
<script>%(js)s</script>
</body>
</html>
"""


def board_page(payload):
    button = '<button type="button" data-key="%s" data-id="%s" aria-pressed="false"%s>%s</button>'
    agencies = "".join(button % ("agency", a["code"], ' aria-label="%s" title="%s"' % ((html.escape(a["full"]),) * 2), a["code"])
                       for a in payload)
    levels = "".join(button % ("difficulty", k, "", k.capitalize()) for k in LEVELS)
    return BOARD_PAGE % dict(chrome_parts(), title=BOARD_TITLE, description=BOARD_DESCRIPTION, url=BOARD_URL,
                             og_image=OG_IMAGE, css=BOARD_CSS, js=BOARD_JS, agencies=agencies, levels=levels, contact=CONTACT)


def digest(data):
    return hashlib.sha256(data).hexdigest()[:12]


def chrome_parts():
    """Header, footer, chrome CSS and analytics tag, copied from the Games hub."""
    with open(HUB, encoding="utf-8") as fh:
        hub = fh.read()

    def grab(pattern):
        return re.search(pattern, hub, re.S).group(0)

    header = grab(r"<header>.*?</header>")
    for old, new in (('<a href="/" class="back-link">\u2190 Home</a>', '<a href="/games/" class="back-link">\u2190 All games</a>'),
                     ('<p class="site-header-title">Games</p>', '<p class="site-header-title">Duty Calls</p>')):
        assert old in header, old
        header = header.replace(old, new)
    return {
        "header": header,
        "footer": grab(r"<footer>.*?</footer>"),
        "chrome": re.search(r'<style id="chrome">(.*?)</style>', hub, re.S).group(1),
        "beacon": grab(r"<!-- Cloudflare Web Analytics -->.*?<!-- End Cloudflare Web Analytics -->"),
    }


def main():
    with open(SOURCE, encoding="utf-8") as fh:
        source = json.load(fh)
    rows = source["obligations"]
    month = datetime.date.fromisoformat(source["generated_at"][:10]).strftime("%B %Y")
    kinds = collections.Counter(r["kind"] for r in rows)
    print("rows in file: %d, by kind: %s" % (len(rows), dict(kinds)))
    payload, problems = [], []
    shorts = short_titles()
    print("%-6s %5s %7s %9s %9s %5s %7s %5s %7s %9s %8s" % (
        "agency", "laws", "duties", "standing", "one-time", "easy", "normal", "hard", "sunset", "max/year", "outside"))
    for code in AGENCIES:
        mine = [r for r in rows if r["kind"] == "duty" and r["agency"] == code]
        inside = [r for r in mine if 2014 <= law_year(r) <= 2026]
        data, names = agency_payload(code, inside, shorts)
        payload.append(data)
        # Direct count from the source rows, separate from the card sums
        standing = sum(1 for r in inside if r["recurrence"] != "one-time")
        once = len(inside) - standing
        laws = len({r["matter_id"] for r in inside})
        cards = data["cards"]
        cs, co = sum(c["s"] for c in cards), sum(c["o"] for c in cards)
        if (cs, co, len(cards)) != (standing, once, laws):
            problems.append(code)
        caps = data["capacities"]
        for level, percent in LEVELS.items():
            if caps[level] != math.ceil(round(percent / 100 * standing + once / 13, 9)):
                problems.append(code + " capacity " + level)
        per_year = collections.Counter(c["year"] for c in cards)
        print("%-6s %5d %7d %9d %9d %5d %7d %5d %7d %9d %8d" % (
            code, laws, len(inside), standing, once, caps["easy"], caps["normal"], caps["hard"],
            sum(1 for c in cards if "sunset_year" in c), max(per_year.values()), len(mine) - len(inside)))
        other = {n: k for n, k in names.items() if n != data["full"]}
        if other:
            print("       other agency_full values under %s: %s (unmatched rows: %d)" % (
                code, other, sum(1 for r in inside if not r.get("agency_matched"))))
    for data in payload:
        print("filing %-6s %s" % (data["code"], ", ".join("%s %d" % (k, v) for k, v in data["filing"])))
    for data in payload:
        total = sum(c["s"] for c in data["cards"])
        print("in force 2026 %-6s %d (all %d, subtracted for sunsets %d)" % (
            data["code"], data["in_force"][-1], total, total - data["in_force"][-1]))
    if problems:
        print("MISMATCH: %s" % problems)
        return 1
    print("law sums match direct counts for all %d agencies" % len(payload))
    cards = [c for data in payload for c in data["cards"]]
    print("laws without a short title: %d of %d" % (sum(1 for c in cards if "short" not in c), len(cards)))
    with open(os.path.join(HERE, "game_logic.js"), "rb") as fh:
        logic_bytes = fh.read()
    logic = logic_bytes.decode("utf-8")
    # The leaderboard server compares both: the rules as games_worker/sync_logic.py hashes them, and the game data.
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    versions = {"data_version": digest(canonical.encode("utf-8")), "logic_version": digest(logic_bytes)}
    blob = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write(PAGE % dict(chrome_parts(), css=CSS, blob=blob, logic=logic, js=JS, versions=json.dumps(versions),
                             how=HOW + " Data as of %s." % month,
                             title=TITLE, description=DESCRIPTION, og_title=OG_TITLE, url=URL, og_image=OG_IMAGE))
    with open(DATA_OUT, "w", encoding="utf-8") as fh:
        json.dump(dict(versions, agencies=payload), fh, ensure_ascii=False, separators=(",", ":"))
    os.makedirs(os.path.dirname(BOARD_OUT), exist_ok=True)
    with open(BOARD_OUT, "w", encoding="utf-8") as fh:
        fh.write(board_page(payload))
    print("data_version %(data_version)s logic_version %(logic_version)s" % versions)
    for path in (OUT, DATA_OUT, BOARD_OUT):
        print("wrote %s (%d KB)" % (path, os.path.getsize(path) // 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main())
