"""Duties to dedicate parkland that a law states as a condition of its own authorization (Tal, Dec 26 2026).

"The authorization in section one of this act shall be effective only upon the condition that the town of Malta dedicate an amount equal to the fair
market value ... to the acquisition of new parklands" requires the same act as "the town shall dedicate", so both are duties of the town. The model
stores the condition in some laws and leaves it out in most, so code reads the clause: conditions(text, stored) returns raw records in the shape
passage additions use, and add_passage_records appends them. A clause whose lands a later section already orders dedicated is the same act, once.
"""
import re

SPACE = re.compile(r"\s+")
INLINE_PAGE = re.compile(r"\b[SA]\. ?\d+(?:-+[A-Za-z])?\s+\d+(?:\s+[SA]\. ?\d+(?:-+[A-Za-z])?)?(?=\s)")
REPEALED = re.compile(r"(?<!\{)\[[^\[\]]{1,1500}\]")        # old law the act takes out
PAGE = re.compile(r"\n[ \t]*(?:[SA]\. ?\d+(?:-+[A-Z])?|CHAP\. \d+|EXPLANATION-+|LBD\d+)[^\n]*(?:\n[^\n]*(?:is old law to be omitted|LBD\d+)[^\n]*)*\n")
SECTION = re.compile(r"(?:^|\n|(?<=\s)|(?<=\{\{))\s*(?:\{\{)?(?:§|S|Section)\s+(\d+(?:-[a-z])?)\.\s")
PART = re.compile(r"\n\s*(SUB)?PART\s+([A-Z]{1,3})\s*\n")
NAME = r"(?!(?:and|acquires?|dedicat\w+|convey|shall|in|county)\b)[A-Za-z][\w.'-]*(?:\s+(?!(?:and|acquires?|dedicat\w+|convey|shall|in|county)\b)[A-Za-z][\w.'-]*){0,3}?"
BODY = r"(?:the\s+)?(?:(?:city|town|village|county)\s+of\s+" + NAME + r"|city|" + NAME + r"\s+(?:school|park)\s+district)"
PLACE = r"(?:,?\s+(?:in\s+the\s+)?county\s+of\s+" + NAME + r"|,\s+" + NAME + r"\s+county)?"
ACT = r"(?:(?:acquires?|acquires?\s[^.;]{3,320}?)\s+and\s+)?dedicat(?:es?|ed|ing)\b"
TRIGGER = re.compile(r"\bcondition(?:ed)?\s+(?:that|on|upon)\b", re.I)
WINDOW = 520                                           # characters after "condition that" in which the body and its act must appear
CONDITION = re.compile(r"(?P<body>" + BODY + ")" + PLACE + r",?\s+(?:and\s+(?:that\s+)?(?P<also>" + BODY + r")\s+)?(?:shall\s+)?(?P<act>" + ACT + r")", re.I)
END = re.compile(r"(?<=[a-z)])[.;:](?=\s)|¶|\s(?:\{\{)?§|\.(?:\}\})")
SUBJECT = re.compile(r"\b(?:park|recreation|open\s+space)", re.I)
MONEY = re.compile(r"\bdedicat(?:es?|ed|ing)\s+(?:the\s+difference|an\s+amount\s+equal|(?:all\s+)?(?:the\s+)?proceeds|the\s+fair\s+market\s+value|an\s+amount\s+of\s+money)", re.I)
SHORTFALL = re.compile(r"\bdifferen|\bequal\s+(?:to\s+)?such\s+fair|\bless\s+than|\bif\s+the\s+(?:fair|value)", re.I)
ORDERED = re.compile(r"\bshall\b.{0,140}\bdedicat|\bshall\s+be\b.{0,40}\bdedicated\b", re.I | re.S)
MAX_WORDS = 60


def _flat(s):
    return SPACE.sub(" ", re.sub(r"(?<=[a-z])-\s+(?=[a-z])", "", s)).strip()


def _key(s):
    return re.sub(r"[^a-z]", "", s.lower())


def _summary(act):
    if SHORTFALL.search(act[:160]):
        return "Dedicate the difference in value to new parkland or park improvements, a condition of the authorization."
    if MONEY.search(act):
        return "Dedicate the %s to new parkland or park improvements, a condition of the authorization." % ("proceeds" if "proceeds" in act.lower() else "required amount")
    if re.search(r"\bcapital\s+improvements?\b", act, re.I):
        return "Dedicate replacement parkland or make park improvements, a condition of the authorization."
    return "Dedicate replacement land as parkland, a condition of the authorization."


def _reprinted(text, at, head, parts):
    """True when the condition sits in text an "is amended to read as follows" reprints: in the section it amends, or in the Part or section printed right after it."""
    if head and re.search(r"\bamended\s+(?:to\s+read|by\s+adding)", text[head.start():at]):
        return True
    part = next((h for h in reversed(parts) if h.start() < at and not h.group(1)), None)
    return any(h and re.search(r"\bamended\s+to\s+read\s+as\s+follows:?[\s¶{]*$", text[max(0, h.start() - 60):h.start()]) for h in (head, part))


def _is_power(o):
    return "power" in (o.get("provision_kind"), o.get("kind")) or o.get("kind_rule") == "power" or (o.get("kind_model") == "power" and o.get("kind_rule") != "duty")


def _the_city(before):
    """The nearest city named before the condition, which is the one "the city" stands for."""
    named = re.findall(r"\bcity\s+of\s+(" + NAME + r")(?=[\s,.;])(?:\s+(york|rochelle|falls|beach|vernon|plains|springs)\b)?", before, re.I)
    return "the city of " + _flat(" ".join(x for x in named[-1] if x)) if named else "the city"


def _clean(s):
    """The clause as one line, cut where a printed page header interrupts it."""
    s = _flat(s.replace("{{", "").replace("}}", "").split("¶")[0])
    s = " ".join(s.split()[:MAX_WORDS])
    return re.sub(r"(?:[\s,;:]+(?:and|or|the|of|to|in|for|an?|by|at|addition))+$", "", s.rstrip(",;: ")).rstrip(",;: ")


def conditions(text, stored):
    """Raw duty records for every parkland dedication condition in the text that `stored` (the law's answer) does not already hold."""
    if "condition" not in text or not re.search("dedicat", text, re.I):
        return []
    text = REPEALED.sub(" ", INLINE_PAGE.sub(" ¶ ", PAGE.sub("\n ¶ \n", text)))
    out, heads, parts = [], list(SECTION.finditer(text)), list(PART.finditer(text))
    duties = [o for o in stored if not _is_power(o)]
    for t in TRIGGER.finditer(text):
        first = CONDITION.search(text, t.end(), t.end() + WINDOW)
        if not first or "§" in text[t.end():first.start()]:
            continue
        end = END.search(text, first.end())
        while end and end.group(0) == "¶" and end.start() < first.end() + 40:
            end = END.search(text, end.end())          # a page header right after the verb does not end the clause
        stop = end.start() if end else min(len(text), first.end() + 500)
        if not SUBJECT.search(text[t.start():stop]):
            continue
        head = max((h for h in heads if h.start() < t.start()), key=lambda h: h.start(), default=None)
        if _reprinted(text, t.start(), head, parts) and sum(len(x.split()) for x in re.findall(r"\{\{([^}]*)\}\}", text[t.start():stop])) < 4:
            continue                                   # an earlier act's condition, reprinted with no new requirement
        before = [h for h in parts if h.start() < t.start()]
        part = next((h for h in reversed(before) if not h.group(1)), None)
        sub = before[-1] if before and before[-1].group(1) else None
        where = "Section %s of the act" % (head.group(1) if head else "1")
        if part or sub:
            where = "%s§ %s" % (("Part %s, " % part.group(2) if part else "") + ("Subpart %s, " % sub.group(2) if sub else ""), head.group(1) if head else "1")
        acts = [first] + list(CONDITION.finditer(text, first.end(), stop))          # "dedicate the proceeds and, in addition, ... shall dedicate the lands"
        for n, m in enumerate(acts):
            upto = acts[n + 1].start() if n + 1 < len(acts) else stop
            act = _flat(text[m.start("act"):upto])
            quote, money = _clean(text[m.start("body"):upto]), bool(MONEY.search(act))
            same, core = _key(quote)[:90], _key(act)[:90]
            if any(same in _key(o.get("quote") or "") for o in duties + out):
                continue
            for b in dict.fromkeys(_flat(b) for b in (m.group("body"), m.group("also")) if b):
                if b.lower() == "the city":
                    b = _the_city(text[part.start() if part else 0:t.start()])
                place = _key(re.sub(r"(?i)^the\s+", "", b))
                if any(core in _key(o.get("quote") or "") and place in _key(o.get("actor_raw") or "") for o in duties):
                    continue                           # stored with a quote that starts at "dedicate"
                if not money and any(o.get("tag") != "parkland condition" and ORDERED.search(o.get("quote") or "") and not SHORTFALL.search(o["quote"]) and place in _key("%s %s" % (o.get("actor_raw"), o["quote"])) for o in duties):
                    continue                           # a later section orders the same lands dedicated: one act, one record
                repeats = re.search(r"\bproceeds\b", act, re.I) and re.search(r"\b(?:leases?|rent\w*|licen[sc]es?)\b", act, re.I)
                out.append({"actor_raw": b, "actor_resolved": re.sub(r"(?i)^the\s+", "", b), "actor_unit": None, "action_summary": _summary(act),
                            "deliverable_type": "other", "citation": where, "quote": quote, "deadline": {"kind": "none", "fixed_date": None, "offset": None, "text": None},
                            "recurrence": "ongoing" if repeats else "one-time", "affected_groups": [], "provision_kind": "duty", "extends_existing": False, "tag": "parkland condition"})
    return out
