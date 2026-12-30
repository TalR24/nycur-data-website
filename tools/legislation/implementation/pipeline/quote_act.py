"""Does a stored quote show the act, or only the object, the condition or a list item? Shared by both trackers (Dec 30 2026).

"a description of the activities" is a true quote of a duty to include it, and a reader cannot check the duty from it. The first check passed any quote that
held one word of the summary's verb, which let about a thousand State quotes through. Now a quote passes by itself only when it carries a word of command or
grant in a finite form ("shall", "may", "is authorized to"; never the month of May), or carries the summary's own verb as an act: at its opening, in its plain
form near the opening, or with its doer ("determined by the department"). Every other quote needs a reader, whose answer is kept:
  a `lead`     the law's own words for the act, shown beside the quote
  `outside`    the act prints only a list item, and its sentence stands in the existing statute
  a settled key (settled_key below) in quote_act_ok.json: a reader found that the quote shows the act in other words, or that nothing in the law does."""
import hashlib
import re

FINITE = re.compile(r"\b(?:shall|must|may|cannot|(?:is|are) to|(?:is|are|be) (?:hereby |further |also )*(?:authorized|empowered|directed|required|permitted|appropriated|responsible)"
                    r"|authorized and (?:directed|empowered)|has the (?:power|authority|duty))\b", re.I)
STOP_WORDS = "the and for with that this from its their any such now through not under other than each into until upon"


def alnum(s):
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\{\{|\}\}", "", s or "").lower())


def stem(w):
    return re.sub(r"(?:ing|ed|es|s|e|y|ies|ion|ation)$", "", w.lower())[:6]


def toks(s):
    return [stem(w) for w in re.findall(r"[A-Za-z]{3,}", re.sub(r"\{\{|\}\}", "", s or ""))]


STOP = set(toks(STOP_WORDS))


MAY_MONTH = re.compile(r"\bMay(?=,?\s+(?:\d|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|\w+teenth|twent|thirt))|(?<=\bof )May\b|(?<=\bin )May\b")
WILL = re.compile(r"\b(?:will|(?:is|are) hereby)\b", re.I)
NOUN_BEFORE = re.compile(r"\b(?:an?|the|such|any|each|every|its|their|this|that|no|of|annual|written|first|final|quarterly|with|for|per|by|\w+al)\s+$", re.I)          # "an annual report" is no act
DOER_AFTER = re.compile(r"[^.;:]{0,60}?\b(?:by|on the recommendation of)\s+(?!means|mail|regulation|rule)", re.I)
DOER_BEFORE = re.compile(r"\b(?:the|such|an?|any|each)\s+(?:[\w'-]+,?\s+){1,8}$", re.I)
OBJECT_AFTER = re.compile(r"\s+(?:that|whether|the|a|an|such|any|it|to|in|or|otherwise|not)\b", re.I)


def shows_act(rec):
    """The summary's verb stands in the quote as an act, not as a noun or a loose participle ("proof in a form determined ..." names no doer)."""
    q = re.sub(r"\{\{|\}\}", "", rec.get("quote") or "")
    words = [w for w in re.findall(r"[A-Za-z]{3,}", rec.get("action_summary") or "") if stem(w) not in STOP]
    if WILL.search(q):
        return True
    if not words or stem(words[0]) not in toks(rec.get("action_summary"))[:4]:
        return False
    verb, plain = stem(words[0]), words[0].lower()
    if verb in toks(" ".join(re.sub(r"^\W*(?:\(?[a-z0-9ivx]{1,4}[).]\s*)+", "", q).split()[:2])):
        return True
    opening = len(" ".join(q.split()[:14]))
    for m in re.finditer(r"[A-Za-z]{3,}", q):
        w = m.group(0)
        if w.lower() == plain and m.start() < opening and not NOUN_BEFORE.search(q[:m.start()]):
            return True
        if stem(w) != verb:
            continue
        if w.endswith(("ed", "en")) and DOER_AFTER.match(q[m.end():]):
            return True
        if w.endswith("s") and not w.endswith("ss") and DOER_BEFORE.search(q[:m.start()]) and OBJECT_AFTER.match(q[m.end():]):
            return True
    return False


def needs_reader(rec):
    q = re.sub(r"\{\{|\}\}", "", rec.get("quote") or "")
    return bool(q) and not FINITE.search(MAY_MONTH.sub(" ", q)) and not shows_act(rec)


def settled_key(rec):
    """Changes when the law, the quote or the summary does, so an answer never outlives what was read."""
    return hashlib.sha1("|".join((str(rec.get("matter_id")), alnum(rec.get("quote")), alnum(rec.get("action_summary")))).encode()).hexdigest()[:14]


def open_records(recs, settled):
    return [r for r in recs if needs_reader(r) and not r.get("quote_lead") and r.get("quote_lead_place") != "outside" and settled_key(r) not in settled]


def shown(rec):
    """What a page prints; the pages carry the same rule in JavaScript (lawWords)."""
    q, lead, p = rec["quote"], rec.get("quote_lead"), rec.get("quote_lead_place")
    if not lead:
        return q
    return {"joined": f"{lead} {q}", "next": f"{q} {lead}", "after": f"{q} \u2026 {lead}"}.get(p, f"{lead} \u2026 {q}")
