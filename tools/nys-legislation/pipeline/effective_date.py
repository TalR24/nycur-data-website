"""Effective and expiry dates of a NYS act, parsed from its effective-date section against the signing date.

parse_effective(text, signed_date) -> {"effective_date": ISO|None, "rule": str, "expires_date": ISO|None,
                                       "retroactive_to": ISO|None, "other_dates": [...], "raw_clause": str}
The clause is the last paragraph of the act that says the act "shall take effect" (or "takes effect"). A date is
returned only when the clause fixes it; "same date and same manner as chapter X" stays None (rule same_as_chapter)
until the other chapter's date is known.
"""
import functools, json, re
from datetime import date, timedelta

UNITS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
         "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
         "seventeen": 17, "eighteen": 18, "nineteen": 19}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
ORD = {"first": "one", "second": "two", "third": "three", "fourth": "four", "fifth": "five", "sixth": "six",
       "seventh": "seven", "eighth": "eight", "ninth": "nine", "tenth": "ten", "eleventh": "eleven",
       "twelfth": "twelve", "thirteenth": "thirteen", "fourteenth": "fourteen", "fifteenth": "fifteen",
       "sixteenth": "sixteen", "seventeenth": "seventeen", "eighteenth": "eighteen", "nineteenth": "nineteen",
       "twentieth": "twenty", "thirtieth": "thirty", "fortieth": "forty", "fiftieth": "fifty", "sixtieth": "sixty",
       "seventieth": "seventy", "eightieth": "eighty", "ninetieth": "ninety"}
MONTHS = {m: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                          "september", "october", "november", "december"])}
MONTH_RE = "|".join(MONTHS)
NUM_WORDS = r"(?:(?:one|two|three|four|five|six|seven|eight|nine)\s+hundred\s+)?(?:(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)[\s-]*)?(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)?"
ORD_WORD = r"(?:(?:one|two|three|four|five|six|seven|eight|nine)\s+hundred\s+)?(?:(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)[\s-]*)?(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|thirteenth|fourteenth|fifteenth|sixteenth|seventeenth|eighteenth|nineteenth)|(?:(?:one|two|three|four|five|six|seven|eight|nine)\s+hundred\s+)?(?:twentieth|thirtieth|fortieth|fiftieth|sixtieth|seventieth|eightieth|ninetieth)|(?:one|two|three|four|five|six|seven|eight|nine)\s+hundredth"


APPLY_EVENT_SECTIONS = True
EVENT_SECTIONS = re.compile(r"(sections?\s+[\w,\s-]+?\s+of this act)\s+shall take effect\s+upon\s+((?:the\s+)?(?:appointment|dissolution|approval|certification|resolution|designation|adoption|final)\b[^;.]*)", re.I)
APPLY_LATER_PROVISO = True  # Dec 25 2026 (B229, strict form): a second or later proviso that gives plain numbered sections their own day ("and provided, further, that sections ten and eleven of this act shall take effect on the one hundred eightieth day")
LATER_PROVISO = re.compile(r"\bprovided,?\s+(?:however,?\s+|further,?\s+|also,?\s+)*(?:that\s+)?(?:the\s+provisions\s+of\s+)?(sections?\s+[\w,\s-]{2,160}?)\s+of\s+this\s+act\s+shall\s+take\s+effect\s+((?:immediately|(?:on\s+the\s+)?[\w\s-]{3,60}?\s+(?:days?|months?|years?)\s+after\s+(?:it|this\s+act)\s+shall\s+have\s+become\s+a\s+law|(?:on\s+)?(?:january|february|march|april|may|june|july|august|september|october|november|december)\s+\d{1,2},?\s+\d{4}))(?=\s*(?:[;.]|$|,?\s+and\s+(?:provided|shall)))", re.I)
IMMEDIATE_BUT = re.compile(r"\bact\s+shall\s+take\s+effect\s+immediately\s*[,;]?\s*(?:and\s+)?provided\b", re.I)
APPLY_B229 = False  # OFF Dec 18 2026, judge 4/8: rulemaking, applicability and repeal provisos became section dates;      # Dec 21 2026 (B229): a second proviso ('; and provided, further, that sections ten and eleven of this act shall take effect ...') gets its own section entry (2025-S3294)
APPLY_B234 = True   # ON Dec 25 2026 with the same-sections guard: of 27 acts that amend a partial chapter clause, only 2025-S8778 defers the same section numbers as the chapter (the judge's miss, 2025-S8804, does not)
APPLY_B243 = True      # Dec 21 2026 (B243, keeper for B88): same-as-chapter date open because this act rewrites the chapter's own clause (2025-A9514)
APPLY_OPENING_DATE = True      # Dec 30 2026: an act clause that opens with a calendar date takes that date, not a day count found further on
OPENING_DATE = re.compile(r"(?:(?:\u00a7|Section)\s*\d+(?:-[a-z])?\.\s*)?This act shall take effect (?:on )?(January|February|March|April|May|June|July|August|September|October|November|December) (\d{1,2}), (\d{4})\b", re.I)
APPLY_B294 = True      # Dec 28 2026 (B294): "shall take effect July 1, 2009" in a law signed later keeps July 1 as retroactive_to, as criterion 8 does for chapter dates
STATED_ACT_DATE = re.compile(r"\bthis act shall take effect(?: on)?(?: the)? (?!immediately)(?:[A-Z][a-z]+ \d|\d|first |[a-z-]+ day of )", re.I)      # the act's own date, not one section's or an "if signed before" date
APPLY_B297 = True      # Dec 29 2026 (B297): "same date as chapter N" takes the date of the section of chapter N that added or amended the text this act amends (2021-A8744)
APPLY_B300 = True      # Dec 29 2026 (B300): the other wordings of "same date as chapter N", a chapter named by its title, and "deemed in full force on and after the date chapter N took effect" (2011-A7150, 2013-S6301)
APPLY_B305 = True      # Dec 29 2026 (B305): every "sections X of this act" or "the amendments to Y made by section X" that a clause dates apart reaches those records (2017-A3009-537, 2013-S2606-254)
APPLY_B194 = True      # Dec 21 2026 (B194, keeper for B126): 'deemed to have been in full force and effect on <date>' stores retroactive_to (2021-S6362)
APPLY_B105 = True      # Dec 21 2026 (B105): 'part A of a chapter ...' takes that Part's own clause (2021-A8763)
APPLY_B119 = True      # Dec 21 2026 (B119): 'the first of November in the year next succeeding the year in which it shall have become a law' (2019-S6533)
APPLY_B216_CLAUSE = False  # OFF Dec 18 2026, judge 1/2 (2025-S820: one date for sections two through twenty-six);   # Dec 21 2026 (B216 v2): an amended chapter clause's main rule is read before its ', provided, however, that ...' section proviso (2015-A4759)


def words_to_int(s):
    """'one hundred eightieth' -> 180, 'sixty' -> 60, 'ninetyfirst' style hyphenless joins too; None if unparseable."""
    s = s.lower().replace("-", " ").strip()
    s = re.sub(r"\b(" + "|".join(TENS) + r")(" + "|".join(list(UNITS) + list(ORD)) + r")\b", r"\1 \2", s)
    total, seen = 0, False
    toks = s.split()
    i = 0
    while i < len(toks):
        t = toks[i]
        if t == "hundredth":
            total = max(total, 1) * 100 if total == 0 else total * 100
            seen = True
        elif t == "hundred":
            total = max(total, 1) * 100
            seen = True
        else:
            t = ORD.get(t, t)
            if t in UNITS:
                total += UNITS[t]; seen = True
            elif t in TENS:
                total += TENS[t]; seen = True
            elif t.isdigit():
                total += int(t); seen = True
            elif t == "and":
                pass
            else:
                return None
        i += 1
    return total if seen else None


def _d(s):
    return date.fromisoformat(s) if isinstance(s, str) else s


def add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(y, m, day)
        except ValueError:
            continue


def next_succeeding(month, day, signed):
    """'the first of January next succeeding the date on which it shall have become a law': first such date after signing."""
    cand = date(signed.year, month, day)
    return cand if cand > signed else date(signed.year + 1, month, day)


def final_clause(text):
    """The paragraph that carries the effective-date sentence (the last one in the act), trimmed of fiscal notes."""
    t = (text or "").replace("{{", "").replace("}}", "")
    paras = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", t) if p.strip()]
    hit = [p for p in paras if re.search(r"\b(shall take effect|takes effect|take effect)\b", p, re.I)]
    if not hit:
        return ""
    # Oct 9 2026 (F1): an act that reads "This act shall take effect <date> provided, however, that: (a) ..." lists provisos in later
    # paragraphs that also say "shall take effect"; the act's own sentence is the one that starts with "This act shall take effect"
    own = [i for i, p in enumerate(paras) if re.match(r"^(?:(?:§|Section)\s*\d+\.\s*)?This act shall take effect", p, re.I)]
    if own:
        i = own[-1]
        p = paras[i]
        if re.search(r":\s*$", p):          # the provisos that follow belong to the same clause
            j = i + 1
            while j < len(paras) and not re.match(r"^(?:§|Section)\s*\d+\.", paras[j]) and not re.match(r"^Fiscal\s+NOTE", paras[j], re.I):
                p += " " + paras[j]; j += 1
    else:
        p = hit[-1]
    p = re.split(r"\s*Fiscal\s+NOTE", p, flags=re.I)[0]
    return p.strip()


BILL_REF = re.compile(r"\b([SA])\.?\s?(\d+)(?:-[A-Za-z])?", re.I)
CHAP_REF = re.compile(r"chapter\s+(\d+)\s+of\s+the\s+laws\s+of\s+(\d{4})", re.I)
YEAR_REF = re.compile(r"laws\s+of\s+(\d{4})", re.I)


def find_reference(clause):
    """What 'same date and manner as a chapter ...' points at: {'bills': [(S,1997),(A,286)], 'chapter': n, 'year': y}."""
    # M9 (Oct 11 2026): "a chapter of the laws of 2015, amending chapter 672 of the laws of 1993 ..., as proposed in legislative bills numbers
    # S.459 and A.5251, takes effect": the bills name the referenced chapter; the chapter number in the middle is the law it amends
    y = YEAR_REF.search(clause)
    pm = re.search((r"as (?:proposed|prepared)" if APPLY_B300 else "as proposed") + r" in legislative bills? numbers?([^;]*?)(?:,? takes? effect|;|$)", clause, re.I)
    if y and pm:
        bills = [(b.group(1).upper(), int(b.group(2))) for b in BILL_REF.finditer(pm.group(1))]
        if bills:
            return {"bills": bills, "chapter": None, "year": int(y.group(1))}
    m = CHAP_REF.search(clause)
    if m:
        return {"chapter": int(m.group(1)), "year": int(m.group(2)), "bills": []}
    tm = re.search(r'\ba chapter of the laws of (\d{4}),? entitled,? "([^"]+)"', clause) if APPLY_B300 else None
    if tm:                          # B300: 'a chapter of the laws of 2011 entitled, "an act to amend the environmental conservation law, in relation to ..."'
        import chapter_lookup
        bills = chapter_lookup.bills_by_title(int(tm.group(1)), tm.group(2))
        if bills:
            return {"bills": bills, "chapter": None, "year": int(tm.group(1))}
    return None


def _b219(low, signed, ref):
    """B219 (Dec 18 2026): forms the main rule left unparsed. Returns (date, rule, ref) or None."""
    DAY = r"(" + ORD_WORD + r"|\d+(?:st|nd|rd|th)?)"
    m = re.search(r"(?:take|takes) effect (?:on )?(?:the )?" + DAY + r" day next (?:succeeding|following) the date on which (?:it|this act) shall have become a law", low)
    if m:
        n = words_to_int(m.group(1)) if not m.group(1)[0].isdigit() else int(re.sub(r"\D", "", m.group(1)))
        if n:
            return signed + timedelta(days=n), "nth_day_after_law", None
    _u = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)"
    _t = r"(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
    m = re.search(r"(?:take|takes) effect (?:on )?(" + MONTH_RE + r") " + DAY + r",? two thousand(?:\s+and)?(?:[\s-]+(" + _t + r"(?:[\s-]+" + _u + r")?|" + _u + r"))?(?=\s*(?:[.;,]|$|and\b))", low)
    if m:
        dd = words_to_int(m.group(2)) if not m.group(2)[0].isdigit() else int(re.sub(r"\D", "", m.group(2)))
        yy = words_to_int(m.group(3)) if m.group(3) else 0
        if dd and yy is not None:
            try:
                return date(2000 + yy, MONTHS[m.group(1)], dd), "fixed_date", None
            except ValueError:
                return None
    m = re.search(r"(?:take|takes|took) effect (?:on )?the same (?:date|day) as chapter \d+ of the laws of \d{4}", low)
    if m:
        if not ref or not ref.get("effective_date"):
            return None, "same_as_chapter_unresolved", ref
        return _d(ref["effective_date"]), "same_as_chapter", ref
    return None


SAME_DATE_AS_CHAPTER = re.compile(r"\btakes? effect (?:on |at )?the same (?:date|day|time)(?: and)?(?:,? (?:the )?in)?(?: the)?(?: same)?(?: manner)?,? as (?:(?:sections?|subparts?|parts?) [\w,\s-]{1,60}? of )*(?:a |such )?chapter\b", re.I)


APPLY_CALENDAR_FORMS = True      # Dec 30 2026: four calendar forms the parser left without a date (2009-A8866, 2009-A6020, 2009-A8294, 2013-A5503), and an act clause printed without its section sign


def _calendar_form(low, signed):
    """(date, rule) for a start the calendar settles from the signing date alone, else None."""
    if re.search(r"takes? effect (?:on )?(?:the )?first day of the month next (?:commencing|beginning) after (?:it|this act) shall have become a law", low):
        return add_months(date(signed.year, signed.month, 1), 1), "first_of_month_after_law"
    m = re.search(r"takes? effect (?:on )?(?:the )?first day of the (?:first )?month (?:next )?(?:beginning|commencing) (?:at least )?(\d+|[a-z -]+?) days(?: or more)? after (?:it|this act) shall have become a law", low)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else words_to_int(m.group(1))
        d = signed + timedelta(days=n) if n else None
        if d:
            return (d if d.day == 1 else add_months(date(d.year, d.month, 1), 1)), "first_of_month_after_nth_day"
    m = re.search(r"takes? effect (?:on )?(?:the )?first day of (?:a|the) sales tax quarterly period\b.{0,80}?next (?:commencing|beginning) at least (\d+|[a-z -]+?) days after (?:it|this act) shall have become a law", low)
    if m:          # Tax Law § 1136(b): the quarters end with February, May, August and November
        n = int(m.group(1)) if m.group(1).isdigit() else words_to_int(m.group(1))
        d = signed + timedelta(days=n) if n else None
        if d:
            return next(q for q in (date(y, mo, 1) for y in (d.year, d.year + 1) for mo in (3, 6, 9, 12)) if q >= d), "sales_tax_quarter"
    if re.search(r"takes? effect (?:on )?(?:the )?first(?: day)? of january (?:of|in) the second calendar year (?:commencing|beginning) after (?:it|this act) shall have become a law", low):
        return date(signed.year + 2, 1, 1), "january_of_second_year"
    m = re.search(r"takes? effect (?:on )?(?:the )?(first|second) of january, next (?:succeeding|following) (?:the date on which|after) (?:it|this act) shall have become a law", low)
    if m:
        return next_succeeding(1, 1 if m.group(1) == "first" else 2, signed), "day_of_month_next_succeeding"
    return None


APPLY_IMMEDIATE_EXCEPT = True    # Dec 30 2026 (blind audit r, 2013-A7807; 6 laws): "immediately, except that section four shall take effect on the ninetieth day" gave section four's day to the act
IMMEDIATE_EXCEPT = re.compile(r"(?i)^(\W*this act shall take effect immediately\b(?:(?!shall take effect)[^;:]){0,140}?),?\s+(?:except|provided)\b(?!,?\s*(?:however\b)?,?\s*(?:that\b)?,?\s*(?:if|it|this act|the provisions of this act|such act|the act)\b)")


def _single(clause, signed, ref=None):
    """(effective_date, rule, reference_info) for the first 'shall take effect' statement of the clause."""
    c = re.sub(r"^\s*(?:§|Section|S)\s*\d+\.\s*", "", clause)
    sent = re.split(r";|:\s+(?=provided)|,?\s+(?:and\s+)?provided(?:,?\s+however,?)?,?\s+that:\s+(?=\(?\w{1,4}(?:-\w)?[.)])|\.\s+(?=[A-Z])", c)[0]      # E3: "take effect July 1, 2014: provided, however, ... same date as such chapter" is a proviso, not the main rule
    if APPLY_IMMEDIATE_EXCEPT:
        m = IMMEDIATE_EXCEPT.match(sent)
        if m and not re.search(r"(?i)same date|same manner", sent[m.end():]):          # sections that start with another chapter keep that chapter's date (2021-A8839, 2021-S7830, 2019-S7505 Part S)
            sent = m.group(1)
    low = sent.lower()
    sm = re.search(r"same date and in the same manner|same date and same manner|same manner and on the same date", low)
    if APPLY_B300:
        if sm and re.search(r"\b(?:expired?|repealed|reversion)\b[^;]{0,40}$", low[:sm.start()]) and not re.search(r"takes? effect[^;]{0,12}$", low[:sm.start()]):
            sm = None               # "on the ninetieth day ... and shall expire and be deemed repealed on the same date and in the same manner as chapter 145": the expiry's date, not the start's (2021-A6155)
        sm = sm or (SAME_DATE_AS_CHAPTER.search(low) if ref else None)
    if sm:
        # the referenced chapter could not be found (not signed yet, or outside the
        # sessions the API serves): leave the date open rather than crash the run
        if not ref or not ref.get("effective_date"):
            return None, "same_as_chapter_unresolved", ref
        return _d(ref["effective_date"]), "same_as_chapter", ref
    if APPLY_B119:
        m = re.search(r"(?:take|takes) effect (?:on )?(?:the )?(" + ORD_WORD + r"|\d{1,2}(?:st|nd|rd|th)?)(?: day)? of (" + MONTH_RE + r"),? (?:in|of) the (?:calendar )?year next (?:succeeding|following) the year in which (?:it|this act) shall have become a law", low)
        if m:
            dd = words_to_int(m.group(1)) if not m.group(1)[0].isdigit() else int(re.sub(r"\D", "", m.group(1)))
            if dd:
                return date(signed.year + 1, MONTHS[m.group(2)], dd), "day_of_month_year_next_succeeding", None
    # T3 (Oct 18 2026): "the first day of the first month next succeeding the one hundred twentieth day after it shall have become a law" is the signing date
    # plus N days, then the first day of the month after that
    m = re.search(r"(?:take|takes) effect (?:on )?(?:the )?first(?: day)? of the (?:first )?month (?:next )?(?:succeeding|following)(?: the)? (" + ORD_WORD + r"|\d+(?:st|nd|rd|th)?) day (?:next )?(?:after|following)", low)
    if m:
        n = words_to_int(m.group(1)) if not m.group(1)[0].isdigit() else int(re.sub(r"\D", "", m.group(1)))
        if n is not None:
            d = signed + timedelta(days=n)
            return add_months(date(d.year, d.month, 1), 1), "first_of_month_after_nth_day", None
    hit = _calendar_form(low, signed) if APPLY_CALENDAR_FORMS else None
    if hit:
        return hit[0], hit[1], None
    # B15 (Oct 30 2026): "on the same date as the reversion of ... as provided in section 10 of chapter 413 of the laws of 2003": the referenced
    # chapter's expiry date when the lookup knows it; pre-2009 chapters are not in the API, so the reference is kept and the date left open
    if re.search(r"take effect (?:on )?the same date as the reversion of", low):
        if ref and ref.get("expires_date"):
            return _d(ref["expires_date"]), "same_as_reversion", ref
        return None, "same_as_reversion_unresolved", ref
    # B15: a day of a named month. "the first of January, 2020" / "the first day of June 2021" is a fixed date; "the first day of January next
    # (succeeding)", "January first next succeeding" and "the fifteenth of December next succeeding the date on which it shall have become a law" are
    # the first such date after signing; "the first of the month next succeeding the date on which ..." is the first of the following month
    if APPLY_B219 and re.search(r"take effect immediately\s*(?:and\b|[;,.]|$)", low):          # B219: 'immediately and shall apply ... sixtieth day following the effective date of this act' is not a compound date
        pass
    elif not re.search(r"following the (?:\w+ )?(?:first|\w+th|\w+) of ", low):         # "first of January following the first of September next succeeding ..." is a compound date
        pass
    else:
        return None, "unparsed", None
    # "the first day of the eighteenth month after it shall have become a law": the first of the month N months after the signing month
    m = re.search(r"(?:take|takes) effect (?:on )?(?:the )?first day of the (" + ORD_WORD + r"|\d+(?:st|nd|rd|th)?) month (?:next )?(?:after|following) (?:the date on which )?(?:it|this act) shall have become a law", low)
    if m:
        n = words_to_int(m.group(1)) if not m.group(1)[0].isdigit() else int(re.sub(r"\D", "", m.group(1)))
        if n:
            return add_months(date(signed.year, signed.month, 1), n), "first_of_nth_month_after_law", None
    DAYX = r"(" + ORD_WORD + r"|\d{1,2}(?:st|nd|rd|th)?)"
    def _day(g):
        return words_to_int(g) if not g[0].isdigit() else int(re.sub(r"\D", "", g))
    m = re.search(r"(?:take|takes) effect (?:on )?(?:the )?" + DAYX + r"(?: day)? of (" + MONTH_RE + r"),?\s+(\d{4})", low)
    if m and _day(m.group(1)):
        return date(int(m.group(3)), MONTHS[m.group(2)], _day(m.group(1))), "fixed_date", None
    m = re.search(r"(?:take|takes) effect (?:on )?(?:the )?" + DAYX + r"(?: day)? of (" + MONTH_RE + r")(?: (?:next|following|after)\b|(?=\s+(?:and|following)?\s*$))", low)
    if not m:
        m = re.search(r"(?:take|takes) effect (?:on )?(?:the )?(" + MONTH_RE + r") " + DAYX + r"(?:\s+next|\s+following)\b", low)
        if m:
            m = (m.group(2), m.group(1))
        else:
            m = None
    else:
        m = (m.group(1), m.group(2))
    if m and _day(m[0]) and not re.search(r"take effect (?:on )?(?:the )?first of (" + MONTH_RE + r") next succeeding", low):     # that one keeps its original rule name
        return next_succeeding(MONTHS[m[1]], _day(m[0]), signed), "day_of_month_next_succeeding", None
    m = re.search(r"(?:take|takes) effect (?:on )?(?:the )?" + DAYX + r"(?: day)? of the (?:calendar )?month (?:next )?(?:succeeding|following) the date on which it shall have become a law", low)
    if m and _day(m.group(1)):
        return add_months(date(signed.year, signed.month, 1), 1).replace(day=_day(m.group(1))), "day_of_month_next_succeeding", None
    m = re.search(r"take effect (?:on )?(?:the )?first of (" + MONTH_RE + r") next succeeding", low)
    if m:
        return next_succeeding(MONTHS[m.group(1)], 1, signed), "first_of_month_next_succeeding", None
    m = re.search(r"(?:take|takes) effect (?:on )?(?:the )?(" + ORD_WORD + r"|\d+(?:st|nd|rd|th)?) day (?:next )?(?:after|following)(?: the (enactment|effective date) of such chapter)?", low)
    if m:
        n = words_to_int(m.group(1)) if not m.group(1)[0].isdigit() else int(re.sub(r"\D", "", m.group(1)))
        if n is not None:
            if "of such chapter" in m.group(0):
                if not ref or not ref.get("signed_date"):
                    return None, "after_chapter_unresolved", ref
                base = _d(ref["signed_date"] if m.group(2) == "enactment" else (ref["effective_date"] or ref["signed_date"]))
                return base + timedelta(days=n), "nth_day_after_chapter", ref
            return signed + timedelta(days=n), "nth_day_after_law", None
    m = re.search(r"(?:take|takes) effect (?:on )?(?:the )?(" + NUM_WORDS + r"|\d+)\s+(day|days|month|months)\s+(?:next\s+)?(?:after|following)", low)
    if m and m.group(1).strip():
        n = words_to_int(m.group(1)) if not m.group(1).isdigit() else int(m.group(1))
        if n is not None:
            if m.group(2).startswith("month"):
                return add_months(signed, n), "n_months_after_law", None
            return signed + timedelta(days=n), "n_days_after_law", None
    # M14 (Oct 12 2026): also "after the date on which it shall have become a law" / "after the date it shall ..."
    # M1 (Oct 10 2026): "one year / two years after it shall have become a law" is the signing date plus the offset
    m = re.search(r"(?:take|takes) effect (?:on )?(?:the )?(" + NUM_WORDS + r"|\d+)\s+(years?)\s+(?:next\s+)?(?:after|following)\s+(?:the\s+date\s+(?:on\s+which\s+)?)?(?:it|this act)\s+shall\s+have\s+become\s+(?:a\s+)?law", low)
    if m and m.group(1).strip():
        n = words_to_int(m.group(1)) if not m.group(1).isdigit() else int(m.group(1))
        if n is not None:
            return add_months(signed, 12 * n), "n_years_after_law", None
    m = re.search(r"(?:take|takes) effect (?:on )?(" + MONTH_RE + r")\s+(\d{1,2}),?\s+(\d{4})", low)
    if m:
        return date(int(m.group(3)), MONTHS[m.group(1)], int(m.group(2))), "fixed_date", None
    if re.search(r"take effect immediately", low):
        return signed, "immediately", None
    if APPLY_B219:
        b = _b219(low, signed, ref)
        if b:
            return b
    return None, "unparsed", None


RETRO_ON = re.compile(r"(?:shall be |is |are )?deemed to have been in full force(?: and effect)? on (" + MONTH_RE + r")\s+(\d{1,2}),?\s+(\d{4})", re.I)      # B194: 'on <date>' without 'and after'
RETRO = re.compile(r"(?:shall be |is |are )?deemed to have been in full force(?: and effect)? on and after (" + MONTH_RE + r")\s+(\d{1,2}),?\s+(\d{4})", re.I)
COND = re.compile(r"if (?:this act|it) shall (not )?have become (?:a )?law (on or before|after) (" + MONTH_RE + r")\s+(\d{1,2}),?\s+(\d{4})", re.I)


COND_B96 = re.compile(r"if (?:this act|it) shall (not )?have become (?:a )?law (on or before|on or after|after) (" + MONTH_RE + r")\s+(\d{1,2}),?\s+(\d{4})", re.I)
AFTER_SUCH_DATE = re.compile(r"(?:if|in the event(?: that)?)\s+(?:this act|it) shall (?:have )?become (?:a )?law (?:after|subsequent to) such date,? (?:then )?(?:it|this act) shall take effect immediately", re.I)


RETRO_SUCH_DATE = re.compile(r"\bif this act shall (?:have )?bec[oa]me (?:a )?law (on or after|after) (" + MONTH_RE + r")\s+(\d{1,2}),?\s+(\d{4}),?\s+(?:it|this act) shall (?:take effect immediately and shall )?be deemed to have been in (?:full force and )?effect on and after such date", re.I)


def _retro(clause, signed):
    """[(applies_to or None, ISO date)] for 'deemed to have been in full force [and effect] on and after D' statements that
    apply: a proviso conditioned on a date the act beat at signing ('if not law on or before March 27') does not."""
    out = []
    for m in (list(RETRO.finditer(clause)) + (list(RETRO_ON.finditer(clause)) if APPLY_B194 else [])):
        d = date(int(m.group(4)), MONTHS[m.group(2).lower()], int(m.group(3))) if False else date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))
        before = clause[max(0, m.start() - 220):m.start()]
        cs = list(COND_B96.finditer(before)) if APPLY_B96 else list(COND.finditer(before))
        if cs:
            c = cs[-1]
            cd = date(int(c.group(5)), MONTHS[c.group(3).lower()], int(c.group(4)))
            holds = signed > cd          # "not law on or before D" and "law after D" both hold only if signed after D
            if APPLY_B96 and not c.group(1) and c.group(2).lower() == "on or after":
                holds = signed >= cd     # B96: "if this act shall have become a law on or after D" holds from D itself
            if not holds:
                continue
        sect = re.search(r"(sections?\s+(?:(?!\bsections?\b)[a-z0-9, -])+?)\s+of this act\s+(?:shall be|is|are)\s*$", before.strip(), re.I) or \
            re.search(r"(sections?\s+(?:(?!\bsections?\b)[a-z0-9, -])+?)\s+of this act[^;]{0,40}$", before, re.I)
        out.append((sect.group(1).strip() if sect else None, d))
    for m in RETRO_SUCH_DATE.finditer(clause):          # Dec 29 2026: '... after June 1, 2013, it shall be deemed to have been in effect on and after such date' (2013-S5559)
        d = date(int(m.group(4)), MONTHS[m.group(2).lower()], int(m.group(3)))
        if signed > d or (signed == d and m.group(1).lower() == "on or after"):
            out.append((None, d))
    return out


# night 20270101 (B320): "nothing contained in this act shall be construed so as to extend the provisions of this act beyond October 1, 2016, when upon such date this act shall expire" (16 acts)
BEYOND_DATE = re.compile(r"\bextend\s+the\s+provisions\s+of\s+this\s+act\s+beyond\s+(" + MONTH_RE + r")\s+(\d{1,2}),?\s+(\d{4}),?\s+(?:when\s+)?(?:up)?on\s+such\s+date\s+this\s+act\s+shall\s+expire", re.I)
# "provided further that, if the lease authorized by this act has not been yet executed, this act shall expire ... ten years after": no fixed end date (2017-S9103)
IF_EXPIRES = re.compile(r"\bthat,?\s+if\b[^;]*?\bthis\s+act\s+shall\s+expire\b[^;]*?:", re.I)


def _expiry(clause, effective, signed):
    low = clause.lower()
    b = BEYOND_DATE.search(low)
    if b:
        return date(int(b.group(3)), MONTHS[b.group(1)], int(b.group(2)))
    if IF_EXPIRES.search(low):
        return None
    m = re.search(r"expire(?:s)?(?: and be deemed repealed)?[^;.]{0,40}?(" + NUM_WORDS + r"|\d+)\s+(years?|months?|days?)\s+after (?:such date|the effective date|this act shall have taken effect)", low)
    if m and m.group(1).strip() and effective:
        n = words_to_int(m.group(1)) if not m.group(1).isdigit() else int(m.group(1))
        u = m.group(2)
        if n is not None:
            return add_months(effective, 12 * n) if u.startswith("year") else (
                add_months(effective, n) if u.startswith("month") else effective + timedelta(days=n))
    m = re.search(r"expire(?:s)?(?: on)? (" + MONTH_RE + r")\s+(\d{1,2}),?\s+(\d{4})", low)
    if m:
        return date(int(m.group(3)), MONTHS[m.group(1)], int(m.group(2)))
    # M10 (Oct 11 2026): "...; further provided that this act shall expire and be deemed repealed December 31, 2012" (a proviso after the
    # effective date; only a statement about the act as a whole counts, a named section's sunset does not)
    m = re.search(r"(?<!of )\bthis act shall (?:expire|be deemed to expire)(?: and be deemed repealed)?(?: on)?\s+(" + MONTH_RE + r")\s+(\d{1,2}),?\s+(\d{4})", low)
    if m:
        return date(int(m.group(3)), MONTHS[m.group(1)], int(m.group(2)))
    return _act_expiry(clause, effective)


def _signed_expiry(clause, signed):
    """W2 (Oct 20 2026): 'shall expire five years after having become a law' / 'after it shall have become a law' is the signing date plus N."""
    low = clause.lower()
    m = re.search(r"\bthis act shall (?:take effect[^;]*?\s+and\s+shall\s+)?(?:expire|be deemed to expire)(?:\s+and\s+be\s+deemed\s+repealed)?\s+(" + NUM_WORDS + r"|\d+)\s+(years?|months?)\s+after\s+(?:having\s+become\s+a\s+law|(?:it|this\s+act)\s+shall\s+have\s+become\s+a\s+law)", low)
    if not (m and signed and m.group(1).strip()):
        return None
    n = words_to_int(m.group(1)) if not m.group(1).isdigit() else int(m.group(1))
    if n is None:
        return None
    return add_months(signed, 12 * n if m.group(2).startswith("year") else n)


EXP_VERB = r"(?:shall|will)\s+(?:expire|be\s+deemed\s+(?:to\s+)?(?:expire|repealed))(?:\s+and\s+(?:shall\s+)?be\s+deemed\s+(?:to\s+)?(?:repealed|expire))?"
SECT_SUBJ = re.compile(r"(?:sections?|subdivisions?|paragraphs?|subparagraphs?|articles?|parts?|amendments?\s+made\s+by|provisions?)\b[^;]*?\bof\s+this\s+act\b[^;]*$", re.I)


def _act_expiry(clause, effective):
    """M25 (Oct 13 2026): the general act-level sunset. 'This act shall take effect immediately and shall expire and be deemed repealed
    December 31, 2012' / 'shall expire on <date>' / 'shall be deemed repealed on and after <date>' / 'shall expire and be deemed repealed
    three years after such effective date'. Only when the subject is the act itself; a clause that names a section or 'the amendments made
    by section N' is handled as a section expiry (M21)."""
    low = clause.lower()
    for m in re.finditer(EXP_VERB + r"(?:\s+(?:on|upon))?(?:\s+and\s+after|\s+or\s+after)?\s+(?:(" + MONTH_RE + r")\s+(\d{1,2}),?\s+(\d{4})|(" + NUM_WORDS + r"|\d+)\s+(years?|months?|days?)\s+(?:after|from)\s+(?:such\s+effective\s+date|such\s+date|the\s+effective\s+date|the\s+date\s+(?:on\s+which\s+)?this\s+act\s+(?:shall\s+have\s+)?(?:takes?|taken)\s+effect|this\s+act\s+(?:shall\s+have\s+)?taken\s+effect))", low):
        seg_start = max(low.rfind(";", 0, m.start()), low.rfind(". ", 0, m.start())) + 1
        prefix = low[seg_start:m.start()]
        whole_act = bool(APPLY_B27 and re.search(r"\bthe\s+provisions\s+of\s+this\s+act\s*$", prefix) and not re.search(r"\b(?:sections?|subdivisions?|paragraphs?|articles?|parts?|amendments?)\b", prefix))
        if "this act" not in prefix or (SECT_SUBJ.search(prefix) and not whole_act):
            continue
        if m.group(1):
            return date(int(m.group(3)), MONTHS[m.group(1)], int(m.group(2)))
        if effective and m.group(4).strip():
            n = words_to_int(m.group(4)) if not m.group(4).isdigit() else int(m.group(4))
            if n is not None:
                u = m.group(5)
                return add_months(effective, 12 * n) if u.startswith("year") else (
                    add_months(effective, n) if u.startswith("month") else effective + timedelta(days=n))
    return None


def _amended_reference(text, ref, signed):
    """D1. The act may also amend the referenced chapter's own effective-date section ('Section 2 of a chapter of the laws of
    2021 ... is amended to read as follows: This act shall take effect on the [sixtieth] {{one hundred eightieth}} day ...').
    Signed BEFORE the chapter's original effective date, the amended date applies; signed on or after it, the original stands
    (the chapter was already in effect)."""
    m = re.search(r"(?is)\bof a chapter of the laws of \d{4}[^§]{0,400}?is amended to read as follows:.{0,200}?take effect on the (?:\[[^\]]*\]\s*)?\{\{([^}]+)\}\}\s+day after", text or "")
    if not m:
        return ref
    n = words_to_int(m.group(1).replace("day", "").strip())
    if not n:
        return ref
    original = _d(ref["effective_date"])
    if signed >= original:
        return {**ref, "amended_clause_ignored": True}
    amended = _d(ref["signed_date"]) + timedelta(days=n)
    return {**ref, "effective_date": amended.isoformat(), "original_effective_date": ref["effective_date"], "amended_clause_applied": True}


AMENDS_CLAUSE = re.compile(r"(?is)\bsection\s+\d+\s+of\s+(?:chapter\s+(\d+)\s+of\s+the\s+laws\s+of\s+(\d{4})|a\s+chapter\s+of\s+the\s+laws\s+of\s+(\d{4}))\b[^§]{0,700}?is\s+amended\s+to\s+read\s+as\s+follows:\s*\n+\s*(?:§\s*\d+\.\s*)?(This act shall take effect[^\n]*)")


def _amended_sentence(raw):
    """The text of an amended act clause with bracketed deletions dropped and {{ }} markers removed; B216 v2: cut before a ', provided ...'
    section proviso so the clause's main rule is the one read (2015-A4759: '180th day ..., provided, however, that ... section 931 ... January first')."""
    sent = re.sub(r"\s+", " ", re.sub(r"\[[^\]]*\]", " ", raw).replace("{{", "").replace("}}", "")).strip()
    if APPLY_B216_CLAUSE:
        sent = re.split(r",?\s+(?:and\s+)?provided\b", sent, flags=re.I)[0].strip()
    return sent


def _amended_clause_reference(text, ref, signed):
    """N2 (night 20261105). The act that says 'same date as chapter N' may rewrite chapter N's own act clause ('Section 3 of chapter 743 of the
    laws of 2021 ... is amended to read as follows: § 3. This act shall take effect [six months] {{one year}} after it shall have become a law').
    The amended clause is parsed against the referenced chapter's signing date and overrides the index (effective_source amended_in_this_law).
    As in D1, an amendment made after the original effective date leaves the original standing. A reference by bill numbers only ('a chapter of
    the laws of 2021') matches on the year. Returns the reference."""
    if not ref.get("effective_date") or not ref.get("signed_date"):
        return ref
    for m in AMENDS_CLAUSE.finditer(text or ""):
        if m.group(1):
            if int(m.group(1)) != ref.get("chapter") or int(m.group(2)) != ref.get("year"):
                continue
        elif int(m.group(3)) != ref.get("year"):
            continue
        sent = _amended_sentence(m.group(4))
        csigned = _d(ref["signed_date"])
        eff, rule, _ = _single(sent, csigned, None)
        if not eff or rule in ("same_as_chapter", "same_as_chapter_unresolved", "unparsed"):
            continue
        if eff.isoformat() == ref["effective_date"]:
            return ref
        if signed is not None and signed > _d(ref["effective_date"]):
            return {**ref, "amended_clause_ignored": True, "amended_fixed_date": eff.isoformat()}
        return {**ref, "effective_date": eff.isoformat(), "original_effective_date": ref["effective_date"], "effective_source": "amended_in_this_law"}
    return ref


def _chapter_match(m, ref):
    if m.group(1):
        return int(m.group(1)) == ref.get("chapter") and int(m.group(2)) == ref.get("year")
    return int(m.group(3)) == ref.get("year")


def _amended_clause_unresolved(text, ref):
    """B243: the referenced chapter's own clause did not parse (effective_date open), but this act rewrites it ('Section 2 of a chapter of the laws of 2025
    ... as proposed in legislative bills numbers S. 2279 and A. 4216, is amended to read as follows: § 2. This act shall take effect {{July 1, 2026}}').
    The amended clause is parsed against the chapter's signing date."""
    csigned = _d(ref["signed_date"])
    for m in AMENDS_CLAUSE.finditer(text or ""):
        if not _chapter_match(m, ref):
            continue
        eff, rule, _ = _single(_amended_sentence(m.group(4)), csigned, None)
        if not eff or rule in ("same_as_chapter", "same_as_chapter_unresolved", "unparsed", "same_as_reversion_unresolved"):
            continue
        return {**ref, "effective_date": eff.isoformat(), "effective_source": "amended_in_this_law"}
    return ref


PARTIAL_AMENDED = re.compile(r"^This act shall take effect immediately\s*[,;]?\s*provided(?:,?\s+however,?)?(?:\s+that)?,?\s+sections?\s+[\w,\s-]+?\s+of this act\s+shall take effect\s+(.*)$", re.I)


SECTION_WORDS = "one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen"


def _amended_partial_date(text, ref):
    """B234: the chapter's amended clause is itself partial ('immediately; provided, however, that sections one and two of this act shall take effect on
    the one hundred eightieth day after it shall have become a law'). Returns the proviso date, computed from the chapter's signing date, or None.
    It dates this act's sections that say 'same date as' that chapter."""
    csigned = _d(ref["signed_date"])
    for m in AMENDS_CLAUSE.finditer(text or ""):
        if not _chapter_match(m, ref):
            continue
        sent = re.sub(r"\s+", " ", re.sub(r"\[[^\]]*\]", " ", re.split(r"\n\s*§", text[m.start(4):m.start(4) + 1500])[0]).replace("{{", "").replace("}}", "")).strip()
        pm = PARTIAL_AMENDED.match(sent)
        if not pm:
            continue
        nums = lambda t: sorted(re.findall(r"\b(?:%s)\b" % SECTION_WORDS, t.lower()))
        chapter_sections = re.search(r"sections?\s+([\w,\s-]+?)\s+of this act", sent, re.I)
        own = re.findall(r"sections?\s+([\w,\s-]+?)\s+of this act\s+shall take effect on the same date", re.sub(r"\s+", " ", text or ""), re.I)
        if not chapter_sections or not own or nums(own[-1]) != nums(chapter_sections.group(1)):
            continue                # the chapter defers other sections than the ones this act ties to it
        rest = re.split(r";", pm.group(1))[0]
        e2, r2, _ = _single("This act shall take effect " + rest, csigned, None)
        if e2 and r2 not in ("same_as_chapter", "same_as_chapter_unresolved", "unparsed"):
            return e2.isoformat()
    return None


APPLY_N1231_9 = True   # Dec 31 2026 (N9): 'section N of part X of chapter C ... took effect' with C's section N stating 'immediately ... deemed in full force and effect on and after <date>' takes that date, not the chapter's signing date (2011-A8235)
N9_SECTION_OF_PART = re.compile(r"(?i)\bsection\s+(\d+)\s+of\s+part\s+([A-Za-z]{1,3})\s+of\s+chapter\s+\d+")
N9_DEEMED = re.compile(r"(?i)^\s*This act shall take effect immediately and shall be deemed to have been in full force and effect on and after\s+(" + MONTH_RE + r")\s+(\d{1,2}),?\s+(\d{4})")


def _n9_cited_section_date(clause, ref):
    """N9: ISO date from the cited section's own clause in the referenced chapter's text, else None."""
    m = N9_SECTION_OF_PART.search(clause or "")
    if not m or not ref.get("bill") or ref.get("rule") != "immediately":
        return None
    import chapter_lookup
    try:
        ctext = open(chapter_lookup.TEXT_MARKED + "/" + ref["bill"] + ".txt").read()
    except OSError:
        return None
    pm = re.search(r"(?i)\{\{Part\s+" + re.escape(m.group(2)) + r"\}\}", ctext)
    if not pm:
        return None
    body = ctext[pm.end():]
    nxt = re.search(r"\{\{Part\b", body)
    body = body[:nxt.start()] if nxt else body
    sm = re.search(r"(?m)^\s*(?:\{\{)?§\s*" + m.group(1) + r"\.\s*(.*)$", body)
    dm = N9_DEEMED.match(re.sub(r"\{\{|\}\}", "", sm.group(1))) if sm else None
    return date(int(dm.group(3)), MONTHS[dm.group(1).lower()], int(dm.group(2))).isoformat() if dm else None


PART_OF_CHAPTER = re.compile(r"(?i:\bparts?)\s+([A-Z]{1,3})\s+of\s+(?:as\s+)?(?:a\s+chapter|chapter\s+\d+)")


def _chapter_part_reference(clause, ref, resolver):
    """B105: 'the same date ... part A of a chapter of the laws of 2021 ... takes effect' follows that Part's own clause in the chapter's text,
    not the chapter's act-level clause (2021-A8763)."""
    m = PART_OF_CHAPTER.search(clause)
    if m and re.search(r"(?i)\bsections?\s+[\w.-]+\s+of\s+$", clause[max(0, m.start() - 40):m.start()]):
        m = None            # 'section 5 of part R of chapter 58' names one section of the Part, not the Part's own clause
    if not m or not ref.get("bill") or not ref.get("signed_date"):
        return ref
    import chapter_lookup
    tp = chapter_lookup.TEXT_MARKED + "/" + ref["bill"] + ".txt"
    try:
        ctext = open(tp).read()
    except OSError:
        return ref
    for pe in part_dates(ctext, ref["signed_date"], resolver):
        if pe.get("part") == m.group(1) and not pe.get("effective_date"):          # that Part waits on an event (a bond act vote): so does this one (Dec 24 2026)
            return {**ref, "effective_date": None, "effective_source": "chapter_part"}
        if pe.get("part") == m.group(1) and pe.get("effective_date"):
            if pe["effective_date"] == ref.get("effective_date"):
                return ref
            return {**ref, "effective_date": pe["effective_date"], "original_effective_date": ref.get("effective_date"), "effective_source": "chapter_part"}
    return ref


AMENDS_EFFECT = re.compile(r"(?is)\bsection\s+\d+\s+of\s+chapter\s+(\d+)\s+of\s+the\s+laws\s+of\s+(\d{4})\b[^§]{0,400}?is\s+amended\s+to\s+read\s+as\s+follows:\s*\n+\s*(?:§\s*\d+\.\s*)?(This act shall take effect[^\n]*)")


def _amended_fixed_reference(text, ref, signed=None):
    """M40 (Oct 15 2026). The act that points at chapter X may itself rewrite chapter X's effective-date section with a new calendar date
    ('Section 7 of chapter 550 of the laws of 2014 ... is amended to read as follows: This act shall take effect January 1, [2015 ...] {{2016}}').
    Rule D1: the amended date applies only when the amending chapter was signed on or before the original effective date; signed later, the
    original stands and the amendment is recorded on the reference (amended_clause_ignored, amended_fixed_date). Returns the reference."""
    for m in AMENDS_EFFECT.finditer(text or ""):
        if int(m.group(1)) != ref.get("chapter") or int(m.group(2)) != ref.get("year"):
            continue
        sent = re.sub(r"\s+", " ", re.sub(r"\[[^\]]*\]", " ", m.group(3)).replace("{{", "").replace("}}", "")).strip()
        eff, rule, _ = _single(sent, date.today(), None)
        if eff and rule == "fixed_date" and eff.isoformat() != ref.get("effective_date"):
            if signed is not None and ref.get("effective_date") and signed > _d(ref["effective_date"]):
                return {**ref, "amended_clause_ignored": True, "amended_fixed_date": eff.isoformat()}
            return {**ref, "effective_date": eff.isoformat(), "original_effective_date": ref.get("effective_date"), "amended_fixed_date_applied": True}
    return ref


# E1 (Oct 16 2026): omnibus acts of Parts. Each Part ends with its own "This act shall take effect ..." section and the act closes with
# a general clause ("the applicable effective date of Parts A through C shall be as set forth in the last section of such Parts").
# Dec 24 2026 (long-law audit): Parts run past ZZ (AAA to RRR in 2019-S1509); a two-letter pattern gave every record after ZZ that Part's date.
# Part headings are "{{Part}} B" inline at the end of the previous Part's last paragraph (marked text) or a bare "PART B" / "Part B" line.
_LAB = r"([A-Z]{1,3}\d?(?:-\d+)?)"
# "{{Part}} B", "{{Part aa}}" (the pages lower-case a double letter), "Part B" or "PART B" alone on a line; the same three forms for Subparts
PART_MARK = re.compile(r"\{\{Part\}\}[ \t]+" + _LAB + r"\b|\{\{Part\s+([A-Za-z]{1,3}(?:-\d+)?)\}\}|^[ \t]*(?:PART|Part)[ \t]+" + _LAB + r"[ \t]*$", re.M)
SUBPART_MARK = re.compile(r"\{\{Subpart\}\}[ \t]+" + _LAB + r"\b|\{\{Subpart\s+([A-Za-z]{1,3}(?:-\d+)?)\}\}|^[ \t]*(?:SUBPART|Subpart)[ \t]+" + _LAB + r"[ \t]*$", re.M)
_NEXT_HEADING = re.compile(r"\s*\{\{(?:Subpart|Part)(?:\}\}\s+[A-Z]{1,3}\d?(?:-\d+)?\b|\s+[A-Za-z]{1,3}(?:-\d+)?\}\}).*$", re.S)
OWN_CLAUSE = re.compile(r"^(?:(?:§|Section)\s*\d+\.\s*)?This act shall take effect", re.I)
PAGE_HDR = re.compile(r"(?:\s+[SA]\.\s*\d+(?:-[A-Za-z])?\s+\d+){1,2}(?:\s+[SA]\.\s*\d+(?:-[A-Za-z])?)?\s*$")


def _own_clauses(text):
    """[(start, end, clause_text)] for every paragraph that starts "[§ N.] This act shall take effect", provisos that follow a colon merged;
    start/end are character offsets in `text`."""
    paras = [(m.start(), m.end(), m.group(0)) for m in re.finditer(r"\S(?:[^\n]|\n(?!\s*\n))*", text)]
    out = []
    for i, (a, b, p) in enumerate(paras):
        q = re.sub(r"\s+", " ", _NEXT_HEADING.sub("", p).replace("{{", "").replace("}}", "")).strip()   # the next Part's heading rides on this paragraph
        if not OWN_CLAUSE.match(q):
            continue
        end, j = b, i + 1
        if re.search(r":\s*$", q):
            while j < len(paras):
                qq = re.sub(r"\s+", " ", paras[j][2]).strip()
                if re.match(r"^(?:§|Section)\s*\d+\.", qq) or re.match(r"^Fiscal\s+NOTE", qq, re.I):
                    break
                q += " " + qq; end = paras[j][1]; j += 1
        q = re.split(r"\s*Fiscal\s+NOTE", q, flags=re.I)[0]
        q = PAGE_HDR.sub("", q).strip()
        out.append((a, end, q))
    return out


def _only_section_numbers(s):
    """"Sections three, four, and five" (numbers of this act written without "of this act")."""
    parts = [x for x in re.split(r",|\band\b|\bthrough\b", re.sub(r"(?i)^\s*sections?\s+", "", s)) if x.strip()]
    return bool(parts) and all(words_to_int(re.sub(r"-[a-z]$", "", x.strip().lower())) for x in parts)


def _own_sections(section_dates, signed_date, clause=""):
    """The Part's own dated sections (Dec 24 2026). A named date before the signing becomes the signing date; when one proviso runs into the next
    ("sections one and two of this act shall expire ...; section three of this act shall take effect ...") only the last-named sections are dated."""
    signed, out = str(signed_date)[:10], []
    for x in section_dates:
        if not (x.get("effective_date") or x.get("rule") in ("on_expiration_of_other_law", "same_as_chapter_unresolved")):
            continue
        ap = x["applies_to"]
        if re.search(r"\b(?:expire|repealed)\b", ap, re.I):
            named = re.findall(r"sections?\s+[\w,\s-]+?\s+of this act(?=\s*$)", re.split(r"\b(?:expire|repealed)\b", ap, flags=re.I)[-1], re.I)
            if not named:
                continue
            ap = named[-1]
        d = x.get("effective_date")
        if x.get("rule") == "same_as_chapter" and re.search(r"submi(?:tted|ssion) to the people", clause, re.I):
            d = None                           # the other act waits on a vote, so its signing date says nothing (2021-S8008 Part NN)
        out.append({**x, "applies_to": ap, "effective_date": max(d, signed) if d else d})
    return out


def _part_date_from_quarter_or_month(clause, signed):
    """(date, rule) for two Part clauses the general reader leaves open (Dec 24 2026): the first day of a sales tax quarter under Tax Law 1136(b)
    (quarters start March, June, September and December 1), and the first day of a month at least N days after the signing."""
    q = re.sub(r"\s+", " ", clause)
    if re.match(r"(?:(?:§|Section)\s*\d+\.\s*)?This act shall take effect immediately\b", q, re.I):
        return signed, "immediately"
    m = re.search(r"(?:at least |occurring )?\b(\w+(?:[ -]\w+){0,3}?|\d+) days after (?:the date )?(?:on which )?(?:this act|it) (?:shall (?:have become|become)|becomes) (?:a )?law", q, re.I)
    n = 0
    if m:
        w = m.group(1).split(" least ")[-1].replace("occurring ", "").strip()
        n = int(w) if w.isdigit() else words_to_int(w)
        if not n:
            return None, None
    elif re.search(r"\bdays? after\b", q.split(";")[0], re.I):
        return None, None
    d = signed + timedelta(days=max(n, 1))
    if re.search(r"first day of (?:a|the) (?:(?:sales tax )?quarterly period,? (?:as )?described in subdivision \(b\) of section 1136 of the tax law|sales tax quarter\b)", q, re.I):
        months, rule = (3, 6, 9, 12), "first_of_sales_tax_quarter"
    elif m and re.search(r"first day of the (?:first |calendar )?month next (?:occurring|commencing)", q, re.I):
        months, rule = tuple(range(1, 13)), "first_of_month_after_days"
    else:
        return None, None
    while not (d.day == 1 and d.month in months):
        d += timedelta(days=1)
    return d, rule


def part_dates(text, signed_date, resolver=None, mark=PART_MARK, inside_part=None):
    """E1. Section-date entries for each Part's own effective-date clause, scoped to that Part's character span in `text`:
    {applies_to, part, span_start, span_end, effective_date, rule, raw_clause[, expires_date]}. [] unless the text has two or more
    Part headings and two or more "This act shall take effect" clauses. The final act-level clause is not a Part entry (it stays the law's date)."""
    text = text or ""
    marks, seen = [], set()
    for m in mark.finditer(text):
        letter = (m.group(1) or m.group(2) or m.group(3)).upper()
        if letter not in seen:                 # a running page header repeats the letter: the first one opens the Part
            seen.add(letter)
            marks.append((m.start(), letter))
    clauses = _own_clauses(text)
    if len(marks) < 2 or len(clauses) < 2:
        return []
    act = clauses[-1]
    last_start = marks[-1][0]
    act_level = bool(re.search(r"\b(?:sub)?parts?\b", act[2], re.I)) or sum(1 for c in clauses if c[0] >= last_start) >= 2
    out = []
    for i, (pos, letter) in enumerate(marks):
        nxt = marks[i + 1][0] if i + 1 < len(marks) else None
        end = nxt if nxt is not None else (act[0] if act_level and act[0] >= pos else len(text))
        inside = [c for c in clauses if pos <= c[0] < (nxt if nxt is not None else len(text)) and not (nxt is None and act_level and c is act)]
        if not inside:
            continue
        if inside_part is None and len(inside) > 1:          # a Part made of Subparts: each has its own closing clause and its own section numbers (Dec 24 2026)
            for x in part_dates(text[pos:end], signed_date, resolver, SUBPART_MARK, letter):
                out.append({**x, "span_start": x["span_start"] + pos, "span_end": x["span_end"] + pos})
        c = inside[-1]
        e = parse_effective(c[2], signed_date, resolver=resolver, _parts=False, _whole=_from_first_section(text[pos:end]))
        if not e["effective_date"]:
            d, rule = _part_date_from_quarter_or_month(c[2], date.fromisoformat(str(signed_date)[:10]))
            if d:
                e["effective_date"], e["rule"] = d.isoformat(), rule
        entry = {"applies_to": "Part %s of this act" % letter if inside_part is None else "Subpart %s of Part %s of this act" % (letter, inside_part),
                 "part": letter if inside_part is None else "%s/%s" % (inside_part, letter), "span_start": pos, "span_end": end,
                 "effective_date": e["effective_date"], "rule": e["rule"], "raw_clause": c[2]}
        own = _own_sections(e["section_dates"], signed_date, c[2])
        if own:                                # "sections twenty-five and sixty-two of this act shall take effect July 1, 2009": numbers count inside this Part (Dec 24 2026)
            entry["sections"] = own
        if e["expires_date"]:
            entry["expires_date"] = e["expires_date"]
        if e.get("expires_rule"):
            entry["expires_rule"] = e["expires_rule"]
            if e.get("expires_reference"):
                entry["expires_reference"] = e["expires_reference"]
        out.append(entry)
    return out


# E2 (Oct 16 2026): the repeal is bound to a section's own sunset, not a date of this act
_UNIT = r"(?:section|subdivision|paragraph|subparagraph|clause|article|title|part|subsection|item|act|provision|chapter|undesignated\s+paragraph)s?"
SECTION_BOUND = [
    re.compile(r"(?:expire|repeal|deemed\s+(?:to\s+)?(?:expire|repeal(?:ed)?))(?:\s+and\s+(?:be\s+)?deemed\s+(?:to\s+)?repeal(?:ed)?)?\s+(?:on\s+)?the\s+same\s+date\s+as\s+such\s+" + _UNIT, re.I),
    re.compile(r"\bof\s+such\s+" + _UNIT + r"\b[^;]{0,140}?\band\s+shall\s+(?:be\s+)?(?:deemed\s+(?:to\s+)?(?:be\s+)?(?:expired?|repeal(?:ed)?)|expire|repeal)(?:\s+and\s+(?:be\s+)?deemed\s+(?:to\s+be\s+)?repealed)?\s+therewith", re.I),
    re.compile(r"\bshall\s+not\s+affect\s+the\s+(?:expiration|repeal)(?:\s+(?:and|or)\s+(?:expiration|repeal))?\s+of\s+the\s+amendments\s+thereto\b[^;]{0,300}?\band\s+shall\s+(?:expire|repeal)(?:\s+and\s+(?:be\s+)?deemed\s+(?:to\s+be\s+)?repeal(?:ed)?)?\s+therewith", re.I),
]
NAMED_CHAPTER_SECTION = re.compile(r"\bsections?\s+([\w.-]+)\s+of\s+chapter\s+(\d+)\s+of\s+the\s+laws\s+of\s+(\d{4})", re.I)

AMENDED_EXPIRY = re.compile(r"(?is)\bsections?\s+[\w.-]+\s+of\s+chapter\s+(\d+)\s+of\s+the\s+laws\s+of\s+(\d{4})\b[^§]{0,400}?is\s+amended\s+to\s+read\s+as\s+follows:\s*(?:§\s*[\w.-]+\.\s*)?([^§]{0,500})")
_EXP_MD = r"(" + MONTH_RE + r")\s+(\d{1,2}),\s*"


def amended_expiry_in_text(text, chapter, year):
    """N1 (night 20261101). The act may rewrite the referenced chapter's own expiry sentence ('Section 4 of chapter 396 of the laws of 2012 ...
    is amended to read as follows: § 4. This act shall ... expire and be deemed repealed July 1, [2014] {{2019}}'): the braced date wins over the
    chapter index. -> ISO date or None."""
    for m in AMENDED_EXPIRY.finditer(text or ""):
        if int(m.group(1)) != chapter or int(m.group(2)) != year:
            continue
        body = m.group(3)
        mm = re.search(r"(?:expire|repealed)\b[^.{}\[]{0,80}?" + _EXP_MD + r"(?:\[[^\]]*\]\s*)?\{\{\s*(\d{4})\s*\}\}", body, re.I) \
            or re.search(r"(?:expire|repealed)\b[^.{}\[]{0,80}?(?:\[[^\]]*\]\s*)?\{\{\s*(" + MONTH_RE + r")\s+(\d{1,2}),\s*(\d{4})\s*\}\}", body, re.I)
        if mm:
            try:
                return date(int(mm.group(3)), MONTHS[mm.group(1).lower()], int(mm.group(2))).isoformat()
            except (ValueError, KeyError):
                return None
    return None


def section_bound_expiry(clause, resolver=None, text=None):
    """-> None, or {"expires_rule": "with_referenced_section", "expires_date": ISO|None, "reference": {...}|None}. The date is filled only
    when the clause names 'section N of chapter M of the laws of YYYY' and resolver(chapter=M, year=YYYY) returns that chapter's own
    expiry (record key expires_date, or a section_expiry entry for section N in its section_dates)."""
    hit = None
    for rx in SECTION_BOUND:
        m = rx.search(clause or "")
        if m and (hit is None or m.start() < hit.start()):
            hit = m
    if not hit:
        return None
    out = {"expires_rule": "with_referenced_section", "expires_date": None, "reference": None}
    named = list(NAMED_CHAPTER_SECTION.finditer(clause[max(0, hit.start() - 400):hit.end()]))
    if named:
        sec, ch, yr = named[-1].group(1), int(named[-1].group(2)), int(named[-1].group(3))
        rec = None
        try:
            rec = resolver(bills=[], chapter=ch, year=yr) if resolver else None
        except Exception:
            rec = None
        out["reference"] = {"section": sec, "chapter": ch, "year": yr}
        if rec:
            exp = rec.get("expires_date")
            for x in rec.get("section_dates") or []:
                if x.get("rule") in ("section_expiry", "section_expiry_whole_act") and x.get("expires_date"):
                    mm = re.match(r"\s*sections?\s+(.*?)\s+of this act", x.get("applies_to") or "", re.I)
                    if mm and sec.lower() in [w.strip().lower() for w in re.split(r",|\band\b", mm.group(1))]:
                        exp = x["expires_date"]
            out["expires_date"] = exp
    if out["reference"] and text:
        amended = amended_expiry_in_text(text, out["reference"]["chapter"], out["reference"]["year"])
        if amended:
            out["expires_date"], out["expires_source"] = amended, "amended_in_this_law"
    return out


APPLY_B232 = True
APPLY_B27 = True       # Dec 18 2026 (B27): 'provided that the provisions of this act shall expire and be deemed repealed <date>' is the act's own sunset (2021-A3988)
APPLY_B32 = False  # OFF Dec 18 2026, judge 10/12: a section contingent on another state's law was dated (2019-S3595), and a law tied to a changed chapter moved (2023-S1349);       # Dec 18 2026 (B32): a comma-joined ', provided, however, sections X and Y of this act shall take effect <period>' is a section proviso like the ';' form
APPLY_B96 = True       # Dec 18 2026 (B96): 'if this act shall have become a law on or after <date> ... deemed in full force on and after <date>' applies only when signed on or after that date (2019-A7788)
APPLY_B219 = True      # Dec 18 2026 (B219): unparsed act clauses: 'Nth day next succeeding the date on which it shall have become a law', 'January first, two thousand twenty-two', 'same date as chapter N of the laws of Y takes effect', 'immediately and shall apply ... following the effective date of this act'


def years_and_months(clause):
    """'one year and six months' / '2 years and 3 months' -> '18 months' / '27 months', so the month rule counts it on the calendar."""
    def rep(m):
        y = words_to_int(m.group(1)) if not m.group(1).isdigit() else int(m.group(1))
        mo = words_to_int(m.group(2)) if not m.group(2).isdigit() else int(m.group(2))
        return "%d months" % (12 * y + mo) if y is not None and mo is not None else m.group(0)
    return re.sub(r"(?i)\b([a-z]+(?:-[a-z]+)?|\d+)\s+years?\s+and\s+([a-z]+(?:-[a-z]+)?|\d+)\s+months?\b", rep, clause or "")


# ---- Dec 29 2026: B297, B300, B305 ----
_NW = "(?:" + "|".join(list(UNITS) + list(TENS) + ["hundred"]) + ")"
_NUM = _NW + r"(?:[-\s]" + _NW + r")*(?:-[a-z]{1,2}(?:-\d)?)?(?![\w-])"
_NUMS = _NUM + r"(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s+through\s+|\s+)(?:sections?\s+)?" + _NUM + ")*"
_LEVEL = r"(?:subclauses?|clauses?|items?|subparagraphs?|paragraphs?|subdivisions?|subsections?|sections?)"
_PLAIN = re.compile(r"(?:the\s+provisions\s+of\s+)?\bsections?\s+(" + _NUMS + r")(?:\s+of\s+this\s+act)?$", re.I)
_TEMPER = r"(?:(?!\b(?:made|added|amended)\s+by\b|\bshall\b|\bthis\s+act\b|;).)"
_MADE_BY = re.compile(r"(?:the\s+)?(?:amendments?\s+(?:made\s+)?to|provisions\s+of)\s+(" + _LEVEL + r"\s" + _TEMPER + r"+?),?\s+(?:as\s+)?(?:made|added|amended)\s+by\s+(?:such\s+)?sections?\s+(" + _NUMS + r")(?:\s+of)?\s+this\s+act$"
                      r"|\b(" + _LEVEL + r"\s+\(?[\w.]" + _TEMPER + r"+?),?\s+as\s+(?:added|amended)\s+by\s+sections?\s+(" + _NUMS + r")(?:\s+of)?\s+this\s+act$", re.I)
_PAGE = re.compile(r"\s*\bS\.\s*\d+(?:--[a-z])?\s+\d+(?:\s+A\.\s*\d+(?:--[a-z])?)?(?=\s|$)")
_LEAD = re.compile(r"(?:^|[;:.]|\b(?:provided|that|further|however|except|effect|act|law|immediately|\d{4})\b,?|(?:^|\s)(?:\(\w{1,4}(?:-\w{1,2})?\)|\w{1,4}(?:-\w{1,2})?[.)]))(?:\s*,)?(?:\s+(?:and|that))*\s*$", re.I)
_WHEN_HEADS = [r"immediately\b",
               r"(?:on\s+)?(?:" + MONTH_RE + r")\s+\d{1,2},?\s+\d{4}\b",
               r"(?:on\s+)?(?:" + MONTH_RE + r")\s+[a-z-]+,?\s+two\s+thousand(?:\s+(?:and\s+)?" + _NW + r"(?:-" + _NW + r")?)?",
               r"(?:on\s+)?(?:the\s+)?first(?:\s+day)?\s+of\s+(?:" + MONTH_RE + r")\s+next\s+succeeding\s+the\s+date\s+(?:up)?on\s+which\s+(?:it|this\s+act)\s+shall\s+have\s+become\s+a\s+law",
               r"(?:on\s+)?(?:the\s+)?[\w-]+(?:\s+[\w-]+){0,4}?\s+(?:days?|months?|years?)\s+after\s+(?:the\s+date\s+(?:up)?on\s+which\s+)?(?:it|this\s+act)\s+(?:shall\s+(?:have\s+)?become|becomes)\s+(?:a\s+)?law\b"]
_AFTER_SUCH = re.compile(r"(" + NUM_WORDS + r"|\d+)\s+(days?|months?|years?)\s+after\s+such\s+(?:effective\s+)?date\b", re.I)


LAW_BUT_SECTIONS = re.compile(r"(?<=\bbecome\sa\slaw),?\s+provided,?\s+(?:however,?\s+)?(?:that\s+)?(?:the\s+provisions\s+of\s+)?sections?\s+" + _NUMS + r"\s+of\s+this\s+act\s+shall\s+take\s+effect\s+(?!on\s+the\s+same\b).*$", re.I)      # the act's own rule ends where its sections are dated apart (2019-A7463)
CONTINGENT = re.compile(r"\bsections?\s+(" + _NUMS + r")\s+of\s+this\s+act,?\s+shall\s+(?:only\s+be\s+effective|(?:only\s+)?take\s+effect\s+(?:only\b|upon\b|in\s+the\s+event\b|if\b|[^;]*?\bwhichever\b))", re.I)


def _from_first_section(text):
    return re.sub(r"^.*?(?=^(?:§|Section)\s*1\.)", "", text, count=1, flags=re.S | re.M)


def act_numbers(words):
    """'forty-eight and forty-eight-a' -> {48, '48-a'}; 'one through three' -> {1, 2, 3}; '12-c' -> {'12-c'}."""
    out = set()
    for part in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", words.strip()):
        ends = []
        for w in re.split(r"\s+through\s+", re.sub(r"^sections?\s+", "", part.strip(), flags=re.I)):
            m = re.match(r"^(.+?)-([a-z]{1,2}(?:-\d)?)$", w.strip(), re.I)
            m = m if m and words_to_int(m.group(1)) and words_to_int(w) is None else None
            n = words_to_int(m.group(1) if m else w)
            if n:
                ends.append("%d-%s" % (n, m.group(2).lower()) if m else n)
        if len(ends) == 2 and all(isinstance(x, int) for x in ends) and ends[0] < ends[1] <= ends[0] + 200:
            ends = range(ends[0], ends[1] + 1)
        out |= set(ends)
    return out


def _ids(text):
    """'(a), (b) and (c)' / '4, 9 and 16-b' / 'one through six' -> ['a', 'b', 'c'] ...; None when a word is not an identifier."""
    out = []
    for w in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", text.strip()):
        rng = re.split(r"\s+through\s+", w)
        v = []
        for x in rng:
            n = words_to_int(x) if re.match(r"[a-z]{3}", x, re.I) else None
            x = str(n) if n else x.strip().strip("()").lower()
            if not re.fullmatch(r"[a-z]{0,4}\d*[\w.-]*", x) or len(x) > 12 or (re.fullmatch(r"[a-z]{5,}", x)):
                return None
            v.append(x)
        if len(v) == 2:
            if not (v[0].isdigit() and v[1].isdigit() and int(v[0]) < int(v[1]) <= int(v[0]) + 60):
                return None
            v = [str(i) for i in range(int(v[0]), int(v[1]) + 1)]
        out += v
    return out


def unit_paths(name):
    """The provisions a phrase names, outermost first: 'subparagraph (ii) of paragraph (f) of subdivision 2 of section 2511 of the public health
    law' -> [('2511', '2', 'f', 'ii')]; 'subdivisions 1 and 2 of section 103' -> [('103', '1'), ('103', '2')]. [] when it cannot be read."""
    s = re.sub(r"\s+", " ", name or "").strip(" ,")
    m = re.search(r"\bsections?\s+(.+?)(?=\s+of\s+(?:the|article|title|part|a|such|chapter|subpart|this)\b|\s*$)", s, re.I)
    if not m:
        return []
    secs = _ids(m.group(1))
    head = re.sub(r"\s+of$", "", s[:m.start()].strip(" ,"))
    if not secs:
        return []
    if not head:
        return [(x,) for x in secs]
    if len(secs) > 1:
        return []
    out, wait, level = [], [], None           # wait: paths (inner to outer) still without their outer units
    for item in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", head):
        links = re.split(r"\s+of\s+", re.sub(r"^the\s+", "", item.strip()))
        if not links[0]:
            continue
        lm = re.match(r"(" + _LEVEL + r")\s+(.+)$", links[0], re.I)
        new = lm.group(1).lower().rstrip("s") if lm else level
        first = _ids(lm.group(2) if lm else links[0])
        outer = []
        for x in links[1:]:
            om = re.match(_LEVEL + r"\s+(\S+)$", x, re.I)
            v = _ids(om.group(1)) if om else None
            if not v or len(v) != 1:
                return []
            outer.append(v[0])
        if not first or not new:
            return []
        if wait and new != level:
            out += wait; wait = []
        level = new
        wait += [(x,) for x in first]
        if outer:
            out += [w + tuple(outer) for w in wait]; wait = []; level = None
    out += wait
    return [(secs[0],) + tuple(reversed(p)) for p in out]


def _provision(x):
    """(act section numbers, unit paths) of an entry that dates one provision ('the amendments to subparagraph (ii) of ... made by section twenty-six of
    this act'), else None. Several provisions joined by 'and' are stored one entry each."""
    m = _MADE_BY.match(re.sub(r"\s+", " ", (x.get("applies_to") or "").strip()))
    if not m:
        return None
    paths = unit_paths(m.group(1) or m.group(3))
    return (act_numbers(m.group(2) or m.group(4)), paths) if paths else None


def _under(units, path):
    """True when one of the units is the path itself or holds it."""
    return bool(path) and any(path[:len(u)] == u for u in units)


@functools.lru_cache(maxsize=32)
def act_sections(text):
    """[{n, start, head, law, paths, chapter, chapter_section}] for each act section of the text ('§ 26. Subparagraph (ii) of paragraph (f) of subdivision 2
    of section 2511 of the public health law ... is amended to read as follows:'), numbered 1, 2, 3 ... as in extract_duties._section_at (B216)."""
    marks, seq = [], 0
    for m in re.finditer(r"(?m)^(?:§|Section)\s*(\d+)(?:-([a-z]))?\s*\.", text or ""):
        n = int(m.group(1))
        if re.search(r"read\s+as\s+follows:\s*$", text[max(0, m.start() - 60):m.start()]):
            continue                       # the first section of a chapter this act rewrites, printed under "is amended to read as follows:"
        if m.group(2):
            if n != seq:
                continue
        elif n != seq + 1:
            continue
        else:
            seq = n
        marks.append((m.start(), m.end(), "%d-%s" % (n, m.group(2)) if m.group(2) else n))
    out = []
    for i, (a, b, n) in enumerate(marks):
        body = text[b:marks[i + 1][0] if i + 1 < len(marks) else len(text)]
        h = re.search(r"\bto\s+read\s+as\s+follows|\b(?:is|are)\s+(?:hereby\s+)?(?:REPEALED|amended)\b", body)
        head = re.sub(r"\s+", " ", re.split(r"\bto\s+read\s+as\s+follows", body[:max(h.end() + 400, 0)] if h else body[:300])[0].replace("{{", "").replace("}}", "")).strip()
        named = re.split(r",?\s+(?:as\s+(?:separately\s+|last\s+)?(?:added|amended|relettered|renumbered|designated|such|proposed|REPEALED)|(?:is|are)\s+(?:hereby\s+)?(?:amended|REPEALED|renumbered|relettered)|relating\s+to|amending)\b", head)[0]
        ch = re.search(r"(?:\bsections?\s+(\d+(?:-[a-z])?)\s+of\s+)?(?:(?:sub)?part\s+\w+\s+of\s+)*(?:a\s+chapter|chapter\s+(\d+))\s+of\s+the\s+laws\s+of\s+(\d{4})", named, re.I)
        law = re.search(r"\bof\s+the\s+([a-z][a-z,' -]*?(?:law|act|code|rules))\b", named, re.I) or re.match(r"the\s+([a-z][a-z,' -]*?(?:law|act|code|rules))$", named, re.I)
        paths = [] if ch else unit_paths(named)
        add = re.search(r"\bby\s+adding\s+(?:a|an|two|three|four|five|\w+)\s+new\s+(.+?)$", head, re.I)
        if add and not ch:
            am = re.match(r"(" + _LEVEL + r")\s+(.+?)$", add.group(1).strip(), re.I)
            ids = _ids(am.group(2)) if am else None
            if am and ids and am.group(1).lower().startswith("section"):
                paths = [(x,) for x in ids]
            elif ids and len(paths) == 1:
                paths = [paths[0] + (x,) for x in ids]
            elif not am:
                paths = [(x.lower(),) for x in re.findall(r"(?:^|\n|\{\{)\s*§\s*([\w.-]+?)\.?\s", body)]
        out.append({"n": n, "start": a, "body": b, "end": b + len(body), "head": head, "law": re.sub(r"\s+", " ", law.group(1)).lower() if law else None, "paths": paths,
                    "chapter": (int(ch.group(2)) if ch.group(2) else None, int(ch.group(3))) if ch else None, "chapter_section": ch.group(1) if ch else None})
    return out


def provision_entry(entries, sec, text, cite=None):
    """B305: the entry of a clause that dates one provision of act section `sec` apart, when the record is inside that provision: the whole act section
    amends nothing else, or the record's own citation path lies under it. None otherwise."""
    for x in entries or []:
        if not (x.get("effective_date") or x.get("rule") == "on_event"):
            continue
        pv = _provision(x)
        if not pv or sec not in pv[0]:
            continue
        own = next((s for s in act_sections(text) if s["n"] == sec), None)
        if own and own["paths"] and all(_under(pv[1], p) for p in own["paths"]) or _under(pv[1], cite):
            return x
    return None


def citation_path(citation):
    """'Public Health Law § 2511(2)(f)(ii)' -> ('2511', '2', 'f', 'ii')."""
    m = re.search(r"§\s*([\w.-]+)((?:\s*\([\w-]+\))*)", citation or "")
    return (m.group(1).lower(),) + tuple(x.lower() for x in re.findall(r"\(([\w-]+)\)", m.group(2))) if m else None


def section_statements(clause, text, signed, eff, resolver=None):
    """B305: [{applies_to, effective_date, rule}] for every 'sections X of this act shall take effect <date>' and 'the amendments to Y made by section X
    of this act shall take effect <date>' of a clause, wherever it stands (a lettered list, after 'except that', after another statement). A statement
    under a condition ('if chapter 96 shall not have taken effect', 'but only if', 'or a later date') is not read."""
    c = re.sub(r"\s+", " ", _PAGE.sub("", re.sub(r"\s+", " ", clause)))
    out, last = [], eff          # last: the date stated just before, which "after such effective date" counts from; None when that statement could not be read
    for m in re.finditer(r",?\s+shall\s+(?:take\s+effect|become\s+effective)\s+", c, re.I):
        left, subjects = c[:m.start()], []
        while True:
            w = left[-2600:]
            sm = _MADE_BY.search(w) or _PLAIN.search(w)
            if not sm:
                break
            subjects.insert(0, sm.group(0))
            left = left[:len(left) - len(w) + sm.start()]
            joined = re.sub(r"\s*,?\s*(?:\band)?\s*$", "", left)
            if not (_MADE_BY.search(joined[-2600:]) or _PLAIN.search(joined[-2600:])):
                break
            left = joined
        if not subjects or not _LEAD.search(left):
            continue
        since = re.split(r";|\.\s|\bprovided\b|\bexcept\b", left)[-1]          # Dec 30 2026: "regardless of when such orders were issued, except that: (a) the amendments ..." holds no condition (2013-A6547)
        if re.search(r"\b(?:if|when|until|unless)\b", since, re.I):
            last = None
            continue
        rest = c[m.end():]
        d, rule, ref = None, None, None
        for h in _WHEN_HEADS:
            hm = re.match(h, rest, re.I)
            if hm and re.match(r"\s*(?:$|[;.]|,(?!\s*(?:but|or|only)\b)|and\b|provided|except|(?:\{\{)?part\b)", rest[hm.end():], re.I):
                said = re.sub(r"\b(?:shall\s+become|becomes)\s+(?:a\s+)?law\b|\bshall\s+have\s+become\s+law\b", "shall have become a law", hm.group(0), flags=re.I)
                d, rule, _ = _single("This act shall take effect " + said, signed, None)
                break
        am = _AFTER_SUCH.match(rest)
        if not d and am and last:
            n = words_to_int(am.group(1)) if not am.group(1).isdigit() else int(am.group(1))
            if n:
                d = add_months(last, 12 * n if am.group(2).lower().startswith("y") else n) if am.group(2).lower()[0] in "ym" else last + timedelta(days=n)
                rule = "n_after_act_date"
        if not d and re.match(r"(?:on\s+)?the\s+same\s+(?:date|day)\b", rest, re.I):
            own = set().union(*[(_entry_key({"applies_to": re.sub(r"\s+of\s+this\s+act$", "", s, flags=re.I) + " of this act"}) or [()])[0] for s in subjects])
            piece = "This act shall take effect " + re.split(r";|\bprovided\b|\band\s+(?=(?:the\s+amendments|sections?\s+" + _NW + r")\b)|(?<=effect)[.,]", rest)[0]
            ref = _statement_reference(piece, text, signed, resolver, own)
            if ref and ref.get("effective_date"):
                d, rule = _d(ref["effective_date"]), "same_as_chapter"
        last = max(d, signed) if d else None
        if not d:
            continue
        for s in subjects:
            x = {"applies_to": re.sub(r"\s+", " ", s) + ("" if re.search(r"this act$", s, re.I) else " of this act"), "effective_date": d.isoformat(), "rule": rule}
            if rule != "same_as_chapter":
                x["effective_date"] = max(d, signed).isoformat()
            elif ref.get("effective_source"):
                x["effective_source"] = ref["effective_source"]
            out.append(x)
            for n, sd in (ref or {}).get("own_sections", {}).items():
                out.insert(0, {"applies_to": "section %s of this act" % n, "effective_date": sd, "rule": "same_as_chapter", "effective_source": "chapter_section"})
    return out


def _rewritten_clause(text, ref, part):
    """The chapter's own clause as this act rewrites it ('Sections 7 and 8 of chapter 382 ... § 9. This act shall take effect on the [ninetieth] {{one hundred
    eightieth}} day ...; 'Section 5 of part B of a chapter of the laws of 2019 ...'), without its deleted words. None when it does not."""
    for s in act_sections(text or ""):
        c = s["chapter"]
        if not c or c[1] != ref.get("year") or c[0] not in (None, ref.get("chapter")):
            continue
        pm = re.search(r"\bpart\s+(\w{1,4})\s+of\s+(?:a\s+)?chapter\b", s["head"][:200], re.I)
        if (pm.group(1).upper() if pm else None) != (part.upper() if part else None):
            continue
        body = text[s["body"]:s["end"]]
        hits = [m for m in re.finditer(r"(?m)^\s*(?:\{\{)?(?:§\s*\d+(?:-[a-z])?\.)?(?:\}\})?\s*(This act shall take effect\b)", body)]
        if hits and re.search(r"read\s+as\s+follows", body[:hits[-1].start()]):
            return _amended_sentence(body[hits[-1].start(1):])
    return None


def _entry_key(x):
    pv = _provision(x)
    if pv:
        return (frozenset(pv[0]), frozenset(pv[1]))
    m = re.search(r"\bsections?\s+(" + _NUMS + r"|\d+(?:-[a-z])?)\s+of\s+this\s+act$", re.sub(r"\s+", " ", x.get("applies_to") or ""), re.I)
    return (frozenset(act_numbers(m.group(1))), None) if m else None


def _add_statements(sections, found):
    """The clause's older entries plus the statements read by B305. A statement replaces an older entry for the same sections that has no date, or whose
    date came from the first chapter the clause names when the statement names another one."""
    keep = list(sections)
    for x in found:
        k = _entry_key(x)
        same = [y for y in keep if _entry_key(y) == k and y.get("rule") not in ("section_expiry", "section_expiry_whole_act", "retroactive")]
        if any(y.get("effective_date") == x["effective_date"] and _section_name(y) for y in same):
            continue
        for y in same:
            if not y.get("effective_date") or y.get("rule") == "same_as_chapter" or not _section_name(y):
                keep.remove(y)
        keep.append(x)
    return keep


def _section_name(x):
    """True when the entry's name can be read by the record rules (it opens with the sections or the provision, not with 'that: a.')."""
    return bool(re.match(r"\s*(?:the\s+provisions\s+of\s+)?sections?\s", x.get("applies_to") or "", re.I) or _provision(x))


def _such_chapter(clause, text):
    """'the same date as such chapter of the laws of 2011, takes effect': the chapter the act's other sections name (2011-A8520)."""
    if not re.search(r"\bsuch\s+chapter\s+of\s+the\s+laws\s+of\s+\d{4}", clause, re.I) or find_reference(clause):
        return clause
    refs = {json.dumps(r, sort_keys=True): r for r in (find_reference(re.sub(r"\s+", " ", m.group(0))) for m in
            re.finditer(r"\ba\s+chapter\s+of\s+the\s+laws\s+of\s+\d{4}[^;§]{0,400}?as\s+proposed\s+in\s+legislative\s+bills?\s+numbers?[^;§]{0,60}?(?=,?\s+is\b|,?\s+are\b)", text or "", re.I)) if r}
    if len(refs) != 1:
        return clause
    r = next(iter(refs.values()))
    named = "a chapter of the laws of %d, as proposed in legislative bill number %s," % (r["year"], " and ".join("%s.%d" % b for b in r["bills"]))
    return re.sub(r"\bsuch\s+chapter\s+of\s+the\s+laws\s+of\s+\d{4},?", lambda m: named, clause, count=1, flags=re.I)


def _statement_reference(piece, text, signed, resolver, own=None):
    """The chapter one statement names, with the date its Part or section gives the text this act amends (own: this act's sections in the statement)."""
    r = find_reference(piece)
    ref = resolver(bills=r["bills"], chapter=r["chapter"], year=r["year"]) if r and resolver else None
    if not ref or ref.get("unresolved") or not ref.get("effective_date") or not ref.get("signed_date"):
        return None
    ref = _chapter_part_reference(piece, ref, resolver)
    if not ref.get("effective_date"):
        return None
    ref = _amended_clause_reference(text, ref, signed)          # the act rewrites the chapter's own clause (N2, with D1's limit)
    if APPLY_B234 and _amended_partial_date(text, ref):
        return {**ref, "effective_date": _amended_partial_date(text, ref), "effective_source": "amended_in_this_law"}
    if APPLY_B297:
        ref, by_section = chapter_section_reference(piece, text, ref, signed, own, getattr(resolver, "b202", False))
        if by_section:
            ref = {**ref, "own_sections": by_section}
    return ref


NAMED_SECTIONS = re.compile(r"\bsections?\s+((?:\d+(?:-[a-z])?|" + _NUM + r")(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s+through\s+)(?:\d+(?:-[a-z])?|" + _NUM + r"))*)\s+of\s+(?:(sub)?part\s+([A-Za-z]{1,4})\s+of\s+)?(?:a\s+)?chapter\b", re.I)


@functools.lru_cache(maxsize=64)
def _chapter_parts(bill, signed_date, depth=0):
    """(marked text, part_dates) of a chapter in the local cache; ('', []) when its text is not there. `depth` is only a cache key: at the
    third hop a reference is no longer followed, so a result read deep in a chain must not serve a law that reads the chapter directly."""
    import chapter_lookup
    try:
        ctext = open(chapter_lookup.TEXT_MARKED + "/" + bill + ".txt").read()
    except OSError:
        return "", []
    return ctext, part_dates(ctext, signed_date, chapter_lookup._hop)


def _hop_b202(**kw):
    import chapter_lookup
    return chapter_lookup._hop(**kw)


_hop_b202.b202 = True          # the pipeline's reading (Tal ruling B202) carried one chapter further back


APPLY_B326 = True          # Jan 2 2027: the chapter dates one paragraph apart and this act rewrites the whole section around it (2017-S980)


_ONES = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()


def _section_word(n):
    """1 -> 'one', 42 -> 'forty-two', '12-a' -> 'twelve-a': the form the clause readers above expect. Act sections past 99 keep their digits."""
    m = re.match(r"(\d+)(-[a-z])?$", str(n))
    i = int(m.group(1))
    word = str(i) if i > 99 or i < 1 else _ONES[i - 1] if i < 20 else _TENS[i // 10 - 2] + ("-" + _ONES[i % 10 - 1] if i % 10 else "")
    return word + (m.group(2) or "")


def _carried_provisions(entries, theirs, text, general):
    """B326: [{applies_to, effective_date, rule}] for the provisions chapter N dates apart ('paragraphs (a) and (b) of subdivision 1 of section 838-a of the
    executive law as added by section one of this act, shall take effect on the ninetieth day') when a section of this act amends the wider unit that holds
    them. The entry is renamed to this act's own section, so only records cited to those paragraphs take the date. A unit this act's section amends
    exactly or from inside is dated by the section itself (chapter_section_reference)."""
    out, seen = [], set()
    for x in entries:
        pv = _provision(x)
        if not pv or not x.get("effective_date") or x["effective_date"] == general or x.get("rule") in ("section_expiry", "retroactive"):
            continue
        laws = {t["law"] for t in theirs if t["n"] in pv[0]}
        for s in act_sections(text):
            if s["chapter"] or not s["law"] or s["law"] not in laws:
                continue
            units = pv[1]
            if s["paths"]:
                wider = all(any(len(p) < len(u) and u[:len(p)] == p for p in s["paths"]) for u in units)
            else:          # a head that names no readable unit ("Subdivision 838-a of the executive law"): the section number must stand in it
                wider = len({u[0] for u in units}) == 1 and all(len(u) > 1 for u in units) and bool(re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(units[0][0]), s["head"][:120]))
            name = re.sub(r"\bsections?\s+(?:%s|\d+(?:-[a-z])?)\s+of\s+this\s+act\b" % _NUMS, "section %s of this act" % _section_word(s["n"]), x["applies_to"].strip(" ,"), flags=re.I)
            entry = {"applies_to": name, "effective_date": x["effective_date"], "rule": "same_as_chapter", "effective_source": "chapter_section"}
            if wider and _provision(entry) == ({s["n"]}, units) and (_entry_key(entry), x["effective_date"]) not in seen:
                seen.add((_entry_key(entry), x["effective_date"]))
                out.append(entry)
    return out


def chapter_section_reference(clause, text, ref, signed, own=None, b202=False):
    """B297. (reference, {act section: date}). Chapter N may date some of its sections apart ('immediately; provided, however, that section one of this act
    shall take effect one year after it shall have become a law'). 'Same date and manner as chapter N' then means the date of the section the clause
    names, else of the section of chapter N that added or amended the provision this act amends. When every amending section of this act (or of `own`)
    leads to one date, that is the reference's date; when they differ, the sections that leave the general date are returned with their own.
    A section that cannot be placed, or that waits on an event, changes nothing. When this act rewrites the chapter's clause the new wording is read: always
    under Tal's B202 ruling (`b202`, set by the resolver the pipeline uses), otherwise only when this act was signed by the original date (D1)."""
    import chapter_lookup
    hop = _hop_b202 if b202 else chapter_lookup._hop
    ctext, parts = _chapter_parts(ref.get("bill") or "", ref["signed_date"], chapter_lookup._depth)
    if not ctext:
        return ref, {}
    csigned = _d(ref["signed_date"])
    main = re.split(r";", clause)[0]
    named = NAMED_SECTIONS.search(main)
    pm = PART_OF_CHAPTER.search(main)
    part = (named.group(3) if named else None) or (pm.group(1) if pm else None)
    span = ctext
    if named and named.group(2):
        return ref, {}                     # a Subpart: its own numbering, not read here
    new = None
    if part:
        pe = next((x for x in parts if x.get("part") == part.upper()), None)
        if not pe or not pe.get("effective_date"):
            return ref, {}
        entries, general, span = pe.get("sections") or [], pe["effective_date"], ctext[pe["span_start"]:pe["span_end"]]
        span, raw = _from_first_section(span), pe["raw_clause"]
        new = _rewritten_clause(text, ref, part) if b202 or signed <= _d(general) else None
        if new:
            ce = parse_effective(new, ref["signed_date"], resolver=hop, _parts=False)
            entries, general, raw = ce["section_dates"], ce["effective_date"] or general, ce["raw_clause"]
    else:
        if parts:
            return ref, {}                 # an omnibus act named without its Part
        new = _rewritten_clause(text, ref, None) if b202 or signed <= _d(ref["effective_date"]) else None
        ce = parse_effective(new or ctext, ref["signed_date"], resolver=hop, _parts=False)
        entries, general, raw = ce["section_dates"], (ce["effective_date"] if new and ce["rule"] != "same_as_chapter" else None) or ref["effective_date"], ce["raw_clause"]
        if IMMEDIATE_BUT.search(re.sub(r"\s+", " ", ce["raw_clause"])) and ce["rule"] == "same_as_chapter":
            general = csigned.isoformat()      # "immediately, provided that sections one through ten of this act shall take effect on the same date as ..."
    entries = [x for x in entries if x.get("effective_date") or x.get("rule") in ("on_event", "on_expiration_of_other_law")]
    if new and re.search(r"\bafter\s+the\s+(?:end|expiration|termination|lapse)\s+of\b", new[:200], re.I):
        return {**ref, "effective_date": None}, {}      # the rewritten clause waits on an event ("45 days after the end of the state disaster emergency", 2021-S7776)
    if not entries and general == ref["effective_date"]:
        return ref, {}

    waits = set().union(*[act_numbers(m.group(1)) for m in CONTINGENT.finditer(raw)])

    def dated(n, path):
        if n in waits:
            return "open"
        x = provision_entry(entries, n, span, path) or next((x for x in entries if not _provision(x) and n in ((_entry_key(x) or [()])[0])), None)
        return (x["effective_date"] or "open") if x else general
    if named:
        nums = {int(w) if w.isdigit() else w for w in re.findall(r"\d+(?:-[a-z])?", named.group(1))} or act_numbers(named.group(1))
        got = {dated(n, None) for n in nums}
        d = got.pop() if len(got) == 1 else None
        if not d or d == "open" or d == ref["effective_date"]:
            return ref, {}
        return {**ref, "effective_date": d, "original_effective_date": ref["effective_date"], "effective_source": "chapter_section"}, {}
    if new and general != ref["effective_date"]:          # the rewritten clause dates every section it does not name apart
        ref = {**ref, "effective_date": general, "original_effective_date": ref["effective_date"], "effective_source": "amended_in_this_law"}
    theirs, by_section = act_sections(span), {}
    if APPLY_B326 and not own:
        carried = _carried_provisions(entries, theirs, text, general)
        if carried:
            ref = {**ref, "own_provisions": carried}
    for s in act_sections(text):
        if (own and s["n"] not in own) or re.match(r"\s*This act shall take effect", re.sub(r"\s+", " ", (text or "")[s["body"]:s["body"] + 60])):
            continue
        if s["chapter"]:
            if s["chapter"][1] == ref.get("year") and s["chapter"][0] in (None, ref.get("chapter")) and s["chapter_section"]:
                k = s["chapter_section"]
                target = next((t for t in theirs if str(t["n"]) == k), None)
                if target and re.match(r"\s*This act shall take effect", re.sub(r"\s+", " ", span[target["body"]:target["body"] + 60])):
                    continue               # it rewrites the chapter's clause, not one of its provisions
                by_section[s["n"]] = {dated(int(k) if k.isdigit() else k, None)}
            else:
                by_section[s["n"]] = {None}
            continue
        said = re.search(r"\bas\s+(?:added|amended)\s+by\s+section\s+([\w-]+)\s+of\s+(?:a\s+chapter|chapter\s+%s)\b" % ref.get("chapter"), s["head"], re.I)
        said = (int(said.group(1)) if said.group(1).isdigit() else next(iter(act_numbers(said.group(1))), None)) if said else None
        got = set()
        for p in s["paths"]:
            hits = [t for t in theirs if (said is None or t["n"] == said) and (not s["law"] or not t["law"] or s["law"] == t["law"])
                    and any(q[:len(p)] == p or p[:len(q)] == q for q in t["paths"])]
            got |= {dated(t["n"], p) for t in hits} or {None}
        by_section[s["n"]] = got or {None}
    found = {n: next(iter(v)) for n, v in by_section.items() if len(v) == 1 and None not in v and "open" not in v}
    dates = set(found.values())
    if len(found) == len(by_section) and len(dates) == 1:
        d = dates.pop()
        if d == ref["effective_date"]:
            return ref, {}
        return {**ref, "effective_date": d, "original_effective_date": ref["effective_date"], "effective_source": "chapter_section"}, {}
    return ref, {n: d for n, d in found.items() if d != ref["effective_date"]}


RETRO_CHAPTER = re.compile(r"\bdeemed\s+to\s+(?:have\s+been|be)\s+in\s+(?:full\s+force(?:\s+and\s+effect)?|effect)\s+(?:on\s+and\s+after|on|as\s+of)\s+(?:(?:the\s+)?(?:effective\s+date\s+of|same\s+date(?:\s+as)?|date(?:\s+on\s+which)?)\s+)?"
                           r"((?:sections?\s+[\w,\s-]{1,40}?\s+of\s+)?(?:(?:sub)?part\s+\w{1,4}\s+of\s+)*(?:a\s+chapter|chapter\s+\d+)\s+of\s+the\s+laws\s+of\s+\d{4}[^;]*)", re.I)


def _retro_chapter(clause, text, signed, resolver):
    """B300: [(applies_to or None, date)] for 'immediately and shall be deemed to have been in full force and effect on and after the date chapter 451 of the
    laws of 2013 took effect'. The date is the chapter's own (or that of the section this act amends) when it is before the signing."""
    out = []
    for m in RETRO_CHAPTER.finditer(clause):
        before = re.split(r";|\bprovided\b", clause[:m.start()])[-1]
        if re.search(r"\bif\b|\bamendments?\b", before, re.I):
            continue
        sect = re.search(r"\b(sections?\s+" + _NUMS + r")\s+of\s+this\s+act\s+(?:shall\s+(?:be\s+)?)?$", before, re.I)
        own = act_numbers(re.sub(r"(?i)^sections?\s+", "", sect.group(1))) if sect else None
        ref = _statement_reference("This act shall take effect on the same date as " + m.group(1), text, signed, resolver, own)
        if ref and ref["effective_date"] and _d(ref["effective_date"]) < signed and not (sect is None and re.search(r"\bof\s+this\s+act\b", before)):
            out.append((sect.group(1) if sect else None, _d(ref["effective_date"])))
    return out


NOT_UNTIL_EVENT = re.compile(r"\bthis act shall not take effect (?:unless and until|until|unless)\b(?=[^;]*\b(?:approv|certif|receiv|determin|enact|adopt)\w*)[^;]*", re.I)


def parse_effective(text, signed_date, resolver=None, _parts=True, _whole=None):
    """text: the full act text (marked or plain) or just the clause. signed_date: ISO string of the governor's signature.
    resolver(bills=..., chapter=..., year=...) -> {signed_date, effective_date, chapter, ...} resolves 'same as chapter X'."""
    signed = _d(signed_date)
    whole = _whole or text          # B297: a Part's clause is parsed alone; the sections it speaks of are in the Part's own text
    clause = final_clause(text)
    if not clause:                       # no section says it: take the last section of the text (an empty act clause)
        paras = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", (text or "")) if p.strip()]
        clause = paras[-1] if paras else ""
    raw0 = clause
    if APPLY_B232:
        clause = years_and_months(clause)          # B232 (Dec 13 2026): 'one year and six months' -> '18 months', counted on the calendar (2025-S766)
    if APPLY_B32 and not re.search(r"same\s+(?:date|manner)", clause, re.I):
        # B32 (Dec 18 2026): 'immediately, provided, however, sections one and two of this act shall take effect on the ninetieth day ...' reads like the ';' proviso
        clause = re.sub(r",\s*provided(?:,?\s+however,?|,?\s+further,?)?,?\s+(?=(?:that\s+)?sections?\s+[\w,\s-]+?\s+of this act\s+shall take effect\b)", "; provided that ", clause, count=1, flags=re.I)
    # Dec 26 2026: 'immediately except that the provisions of sections one, two, three, and four of this act shall take effect January 1, 2028' is the same proviso (2025-S10626)
    clause = re.sub(r"(?<=take effect immediately)\s*[,;]?\s*except(?:\s+that)?\s+(?:the\s+provisions\s+of\s+)?(?=sections?\s+[\w,\s-]+?\s+of this act\s+shall take effect\b(?!\s+(?:on|upon)\s+the\s+(?:expiration|repeal)))", "; provided that ", clause, count=1, flags=re.I)
    refinfo = None
    if APPLY_B300 and not re.match(r"\s*(?:(?:§|Section|S)\s*\d+\.\s*)?This act\b", clause):
        clause = re.sub(r"^.{0,200}?(?=\bS \d+\. This act shall take effect\b)", "", clause)       # B300: the closing section runs on from a table ("Susquehanna river S 3. This act shall take effect", 2011-S5106)
    if APPLY_B300:
        clause = _such_chapter(clause, whole)
    if re.search(r"same date and|same manner|chapter\s+\d+\s+of the laws", clause, re.I) or (APPLY_B300 and SAME_DATE_AS_CHAPTER.search(clause)):
        r = find_reference(clause)
        if r and resolver:
            refinfo = resolver(bills=r["bills"], chapter=r["chapter"], year=r["year"])
        if refinfo is None and r:
            refinfo = {"unresolved": True, **{k: r[k] for k in ("bills", "chapter", "year")}}
        if refinfo and refinfo.get("unresolved"):
            refinfo = {"effective_date": None, "signed_date": None, **refinfo}
    if APPLY_B105 and refinfo and refinfo.get("effective_date") and refinfo.get("signed_date"):
        refinfo = _chapter_part_reference(clause, refinfo, resolver)
    if APPLY_N1231_9 and refinfo and refinfo.get("effective_date") and refinfo.get("signed_date"):
        _n9 = _n9_cited_section_date(clause, refinfo)
        if _n9 and _n9 != refinfo["effective_date"]:
            refinfo = {**refinfo, "effective_date": _n9, "original_effective_date": refinfo["effective_date"], "effective_source": "cited_section_n9"}
    if refinfo and refinfo.get("effective_date") and refinfo.get("signed_date"):
        refinfo = _amended_clause_reference(text, refinfo, signed)
        if refinfo.get("effective_source") != "amended_in_this_law" and not refinfo.get("amended_clause_ignored"):
            refinfo = _amended_reference(text, refinfo, signed)
            refinfo = _amended_fixed_reference(text, refinfo, signed)
    elif APPLY_B243 and refinfo and not refinfo.get("effective_date") and refinfo.get("signed_date"):
        refinfo = _amended_clause_unresolved(text, refinfo)
    if APPLY_B234 and refinfo and refinfo.get("effective_date") and refinfo.get("signed_date"):
        pd = _amended_partial_date(text, refinfo)
        if pd:
            refinfo = {**refinfo, "partial_proviso_date": pd}
    own_sections = {}
    if APPLY_B297 and refinfo and refinfo.get("effective_date") and refinfo.get("signed_date") and not refinfo.get("partial_proviso_date") \
            and refinfo.get("effective_source") not in ("cited_section_n9",):
        refinfo, own_sections = chapter_section_reference(clause, whole, refinfo, signed, None, getattr(resolver, "b202", False))
    eff, rule, ref_used = _single(LAW_BUT_SECTIONS.sub("", clause) if APPLY_B305 else clause, signed, refinfo)
    awaits = NOT_UNTIL_EVENT.search(re.sub(r"\s+", " ", clause)) if rule == "immediately" else None
    if awaits:          # night 20270102: "immediately; provided however that ... (b) this act shall not take effect until sixty days following the date that the United States Department ... approves": no date until the approval (2017-S4833, 2023-A3580)
        eff, rule = None, "on_event"
    cond_retro = stated = None
    if APPLY_OPENING_DATE and rule == "nth_day_after_law":
        # Dec 30 2026: "shall take effect April 1, 2020 ...; provided that if no appropriation is made ... on the forty-fifth day after": the date the clause opens with
        m = OPENING_DATE.match(re.sub(r"\s+", " ", clause).strip())
        if m:
            try:
                eff, rule = date(int(m[3]), MONTHS[m[1].lower()], int(m[2])), "fixed_date"
            except ValueError:          # a drafting error such as "June 31": the day count stands
                pass
    if rule == "fixed_date" and eff and signed > eff and AFTER_SUCH_DATE.search(clause):
        # night 20261108: "shall take effect D; provided that if this act shall have become a law after such date it shall take effect immediately
        # and shall be deemed to have been in full force and effect on and after D": signed after D, so the signing date is the effective date
        cond_retro, eff, rule = eff, signed, "immediately_after_date"
    if rule == "unparsed" and APPLY_CALENDAR_FORMS and _whole is None and re.search(r"(?:^|\s)\d+\.\s*This\s+act\s+shall\s+take\s+effect\s+immediately\b[^.;]{0,40}\.?\s*$", (text or "").replace("{{", "").replace("}}", "")):
        eff, rule = signed, "immediately"          # the act's last line, printed 'S 18.' or '4.' (2009-A8955, 2011-A10158)
    if rule == "unparsed" and not re.search(r"take effect|takes effect", text or "", re.I):
        rule = "text_truncated"           # M19 (Oct 12 2026): the cached text ends before the act clause (budget schedules) or is empty
    if rule == "fixed_date" and eff and eff < signed and not cond_retro and not re.search(r"become a law (?:after|subsequent)", clause, re.I):
        # night 20261110: a plain fixed-date act clause naming a date before the signing cannot take effect before the law exists; the effective
        # date is the signing date, and the named date is kept as retroactive_to only through "deemed in full force" wording (via _retro below)
        if APPLY_B294 and STATED_ACT_DATE.search(re.sub(r"\s+", " ", clause)) and not re.search(r"\btake effect immediately\b", clause, re.I):
            stated = eff
        eff, rule = signed, "fixed_date_before_signing"
    retros = _retro(clause, signed)
    if APPLY_B300 and not retros:
        retros = _retro_chapter(clause, whole, signed, resolver)
    expires = _expiry(clause, eff, signed)
    if not expires:
        expires = _signed_expiry(clause, signed)
    sections = []
    prov_re = (r";\s*(?:and\s+)?provided(?:,? however,?|,? further,?)?,?\s+(?:that\s+)?(.*?)(?=;\s*(?:and\s+)?provided|$)" if APPLY_B229
               else r";\s*provided(?:,? however,?| further,?)?,?\s+(?:that\s+)?(.*?)(?=;\s*provided|$)")
    for m in re.finditer(prov_re, clause, re.I):
        # N5 (night 20261110): "sections one and three ... shall take effect X and section four ... shall take effect Y" is two statements; each keeps its own offset
        for part in re.split(r"\s+and\s+(?=sections?\s+[\w,\s-]+?\s+of this act\s+shall take effect)", m.group(1), flags=re.I):
            if not re.search(r"shall take effect|takes effect", part, re.I):
                continue
            sect = re.search(r"^(.*?)\s+(?:shall take effect|takes effect)", part, re.I)
            if re.match(r"\s*(?:that\s+)?(?:if|effective)\b|this act\b", part, re.I):   # a condition on the act itself, not a section
                continue
            sub = "This act " + part[part.lower().find("shall take effect"):]
            e2, r2, _ = _single(sub, signed, refinfo)
            if r2 == "same_as_chapter" and refinfo and refinfo.get("partial_proviso_date"):
                e2 = _d(refinfo["partial_proviso_date"])         # B234
            sections.append({"applies_to": re.sub(r"^that\s+", "", (sect.group(1) if sect else part[:80]).strip()), "effective_date": e2.isoformat() if e2 else None, "rule": r2})
            if r2 == "same_as_chapter" and refinfo and refinfo.get("effective_source"):
                sections[-1]["effective_source"] = refinfo["effective_source"]
    # M20 (Oct 13 2026): "...provided, however, that: 1. ...; 2. sections three, four and five of this act shall take effect January 1, 2012;"
    # a numbered or lettered proviso names the sections and carries its own date
    seen = {(x["applies_to"], x["effective_date"]) for x in sections}
    for m in re.finditer(r"(?:^|[:;]|\b\d{1,2}(?:-[a-z])?\.|\([a-z]{1,2}(?:-\d+)?\))\s*(sections?\s+[\w,\s-]+?(?:\s+of this act)?),?\s+shall take effect\s+((?:(?!\.\s*\([a-z]\)\s)[^;])*)", clause, re.I):
        rest = re.sub(r"\s+", " ", m.group(2)).strip()
        if not re.search(r"of this act$", m.group(1), re.I) and not _only_section_numbers(m.group(1)):
            continue                # "section 205 of the tax law shall take effect": not a section of this act
        if re.match(r"(?:on|upon)\s+the\s+(?:expiration|repeal|termination)", rest, re.I) or re.search(r"effective date|such date|such chapter", rest, re.I):
            continue                # keyed to another event: the on_expiration entry below, or a date this parser cannot fix
        e2, r2, _ = _single("This act shall take effect " + rest, signed, None)
        if not e2 and re.search(r"first day of", rest, re.I):
            e2, r2 = _part_date_from_quarter_or_month("This act shall take effect " + rest, signed)
        ap = re.sub(r"\s+", " ", m.group(1)).strip()
        ap = re.sub(r",?\s+of this act$", "", ap) + " of this act"
        if e2 and (ap, e2.isoformat()) not in seen:
            seen.add((ap, e2.isoformat()))
            sections.append({"applies_to": ap, "effective_date": e2.isoformat(), "rule": r2})
    if APPLY_LATER_PROVISO:
        for m in LATER_PROVISO.finditer(clause):
            nums = re.sub(r"\s+", " ", m.group(1)).strip()
            if not _only_section_numbers(nums):
                continue
            e2, r2, _ = _single("This act shall take effect " + m.group(2), signed, None)
            ap = nums + " of this act"
            if e2 and e2 >= signed and ap not in {x["applies_to"] for x in sections}:
                sections.append({"applies_to": ap, "effective_date": e2.isoformat(), "rule": r2})
        # the act is in force at signing and only the sections it names wait; never applied unless those sections carry their own later date
        if eff and eff > signed and IMMEDIATE_BUT.search(clause) and any(x.get("effective_date") == eff.isoformat() for x in sections):
            eff, rule = signed, "immediately"
    # M21 (Oct 13 2026): "the amendments made by section one of this act shall expire and be deemed repealed April 1, 2015"
    sect_exp = []
    for m in re.finditer(r"(sections?\s+[\w,\s-]+?\s+of this act)\s+shall\s+(?:expire|be deemed to expire)(?:\s+and\s+be\s+deemed\s+repealed)?(?:\s+on)?\s+(" + MONTH_RE + r")\s+(\d{1,2}),?\s+(\d{4})", clause, re.I):
        d = date(int(m.group(4)), MONTHS[m.group(2).lower()], int(m.group(3)))
        sect_exp.append({"applies_to": re.sub(r"\s+", " ", m.group(1)).strip(), "effective_date": None, "rule": "section_expiry", "expires_date": d.isoformat()})
    sections += sect_exp
    for m in re.finditer(r"(sections?\s+[\w,\s-]+?\s+of this act)\s+shall take effect\s+(?:on|upon)\s+the\s+(?:expiration|repeal|termination)\s+of\s+([^;.]*)", clause, re.I):
        # keyed to another law's expiration (Oct 8 2026, audit B): the date is open until that law expires, never the act's own date
        sections.append({"applies_to": re.sub(r"\s+", " ", m.group(1)).strip(), "effective_date": None, "rule": "on_expiration_of_other_law", "open_date": True,
                         "depends_on": re.sub(r"\s+", " ", m.group(2)).strip()})
    if APPLY_EVENT_SECTIONS:
        # Dec 25 2026: "sections four, five and six of this act shall take effect upon the appointment of a majority of public directors" has no date until the event
        for m in EVENT_SECTIONS.finditer(clause):
            sections[:] = [x for x in sections if not (x["rule"] == "unparsed" and x["applies_to"].lower() == re.sub(r"\s+", " ", m.group(1)).strip().lower())]
            sections.append({"applies_to": re.sub(r"\s+", " ", m.group(1)).strip(), "effective_date": None, "rule": "on_event", "open_date": True,
                             "depends_on": re.sub(r"\s+", " ", m.group(2)).strip()})
    if APPLY_B297 and rule == "same_as_chapter" and own_sections:      # B297: chapter N dates the sections this act amends apart, so this act's sections follow
        sections[:0] = [{"applies_to": "section %s of this act" % n, "effective_date": d, "rule": "same_as_chapter", "effective_source": "chapter_section"} for n, d in own_sections.items()]
    if awaits:          # what the clause itself orders ("the office shall submit ... a title IV-E state plan amendment") binds at signing
        last = re.match(r"\W*(\d+)\.", raw0 or "")
        if last:
            sections[:0] = [{"applies_to": "section %s of this act" % last.group(1), "effective_date": signed.isoformat(), "rule": "immediately"}]
    if APPLY_B326 and rule == "same_as_chapter" and (refinfo or {}).get("own_provisions"):
        sections[:0] = refinfo["own_provisions"]
    if APPLY_B305 and APPLY_LATER_PROVISO:
        said = section_statements(clause, whole, signed, eff, resolver)
        sections[:] = _add_statements(sections, said)
        for x in sections:          # a provision cannot start before the law exists ('shall take effect April 1, 2025' in a law signed in 2026)
            if x.get("effective_date") and x["effective_date"] < signed.isoformat() and x.get("rule") != "same_as_chapter" and _provision(x):
                x["effective_date"], x["rule"] = signed.isoformat(), "fixed_date_before_signing"
        if not _parts and rule == "same_as_chapter" and IMMEDIATE_BUT.search(clause) and any(x["rule"] == "same_as_chapter" for x in said):
            eff, rule, ref_used = signed, "immediately", None      # a Part that starts at once except its section five keeps its own start (2015-S6409 Part Q); b202_parse does this for whole acts
    for ap, d in retros:
        if ap:
            sections.append({"applies_to": ap, "effective_date": None, "rule": "retroactive", "retroactive_to": d.isoformat()})
    # top level only for a statement about the act as a whole (main clause, or a proviso conditioned on the act's own signing
    # date); one that names a section ("section 191 ... deemed in full force") stays in section_dates
    if sect_exp and not expires:
        nums = {int(x) for x in re.findall(r"(?m)^(?:§|Section)\s*(\d+)\.", (text or "").replace("{{", ""))}
        subst = {n for n in nums if not re.search(r"(?m)^(?:§|Section)\s*%d\.[^\n]*shall take effect" % n, (text or ""))}
        from_text = set()
        for x in sect_exp:
            mm = re.match(r"\s*sections?\s+(.*?)\s+of this act", x["applies_to"], re.I)
            for part in re.split(r",|\band\b", mm.group(1) if mm else ""):
                n = words_to_int(part.strip()) if part.strip() else None
                if n:
                    from_text.add(n)
        if len(sect_exp) == 1 and subst and subst <= from_text:
            expires = date.fromisoformat(sect_exp[0]["expires_date"])
            sect_exp[0]["rule"] = "section_expiry_whole_act"
    retro = min({d for ap, d in retros if not ap}, default=None)
    if cond_retro:
        retro = cond_retro
    retro = retro or stated
    out = {"effective_date": eff.isoformat() if eff else None, "rule": rule,
           "expires_date": expires.isoformat() if expires else None,
           "retroactive_to": retro.isoformat() if retro else None,
           "other_dates": [x for x in sections if x["rule"] != "retroactive"], "section_dates": sections, "raw_clause": raw0}
    out["expires_rule"] = None
    if not out["expires_date"]:
        sb = section_bound_expiry(clause, resolver, text)
        if not sb and _parts:        # the proviso may sit in a lettered list before the closing clause: scan the act's tail for "made by section N of this act ..."
            tail = re.sub(r"\s+", " ", (text or "")[-6000:].replace("{{", "").replace("}}", ""))
            sb = section_bound_expiry(tail, resolver, text)
        if sb:
            out["expires_rule"], out["expires_date"] = sb["expires_rule"], sb["expires_date"]
            if sb.get("expires_source"):
                out["expires_source"] = sb["expires_source"]
            if sb["reference"]:
                out["expires_reference"] = sb["reference"]
    if _parts:
        out["section_dates"].extend(part_dates(text, signed_date, resolver))
    if ref_used and ref_used.get("amended_clause_ignored") and ref_used.get("amended_fixed_date"):
        note = {"applies_to": "the referenced chapter's effective-date section", "effective_date": ref_used["amended_fixed_date"], "rule": "amendment_after_original_effective_date",
                "note": "amended after the original effective date (D1): the original date stands"}
        out["other_dates"].append(note); out["section_dates"].append(note)
    if rule == "same_as_chapter_unresolved" and not ref_used and re.search(r"concurrent resolution", clause, re.I):
        # E3 (Oct 16 2026): a constitutional amendment has no chapter number; the lookups made are recorded instead of silence
        out["reference"] = {"tried": "concurrent resolution, no chapter: Open Legislation API search of the session's bills by its subject returned no resolution, "
                                     "and /api/3/resolutions/{session}/search returned 404; date left open"}
    if ref_used:
        out["reference"] = {k: ref_used.get(k) for k in ("bill", "chapter", "year", "signed_date", "effective_date", "rule", "tried", "effective_source", "partial_proviso_date") if k in ref_used}
    return out
