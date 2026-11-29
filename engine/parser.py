"""Grammar-first starter parser for IARS (stateless, zero external dependencies)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Mapping, Sequence

# The six research service categories, keyed by the labels used in the world
# snapshot and gold references. Synonyms follow the product vocabulary in
# FYP backend/app/domains/catalogue/browse_parser.py (_SERVICE_PATTERNS); each
# entry is matched literally, so plural forms are listed explicitly.
RESEARCH_SERVICE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "Hair": ("haircut", "haircuts", "hair cut", "hair cuts", "hair trim", "hair trims", "hair salon",
             "hair salons", "hairstyling", "hair styling", "barber", "barbers", "hair"),
    "Nail": ("nail salon", "nail salons", "manicure", "manicures", "pedicure", "pedicures", "mani-pedi",
             "mani", "pedi", "nail art", "gel nails", "nails", "nail"),
    "Facial": ("facial", "facials", "skin care", "skincare", "beauty treatment", "beauty treatments",
               "face treatment", "skin treatment"),
    "Badminton": ("badminton court", "badminton courts", "badminton"),
    "Gym": ("gym", "gyms", "fitness session", "fitness sessions", "fitness class", "fitness classes",
            "fitness", "workout", "workouts", "yoga"),
    "Swimming": ("swimming pool", "swimming pools", "swimming", "swim", "pool"),
}

OUTSIDE_SCOPE_KEYWORDS: tuple[str, ...] = (
    "car wash",
    "car service",
    "plumbing",
    "veterinary",
    "vet",
    "pet grooming",
    "tutoring",
    "flight",
    "hotel",
    "house cleaning",
    # Product-only categories (C7-C10), outside the six research categories
    "karaoke",
    "ktv",
    "basketball",
    "basket ball",
    "tennis",
    "pickleball",
    "pickle ball",
)

UNSUPPORTED_CONDITION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("recurring_booking", re.compile(r"\b(every week|weekly|every month|monthly|recurring)\b", re.I)),
    ("group_booking", re.compile(r"\b(for\s+\d+\s+people|group of \d+|both of us|for two people)\b", re.I)),
    ("waitlist_or_tentative", re.compile(r"\b(waitlist|if possible maybe|not sure yet)\b", re.I)),
)

_WEEKDAYS: dict[str, int] = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "tues": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
}

_MONTHS: dict[str, int] = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

# Filler words ignored when checking whether unresolved meaning remains.
# The second block is the product filler vocabulary (browse_parser._FILLER and
# language.PRODUCT_FILLER): greetings, request verbs and generic booking nouns
# that carry no constraint. Apostrophe forms ("i'm", "let's") are split by the
# residual tokenizer, so only their word parts are listed.
_STOPWORDS = frozenset({
    "i", "me", "my", "we", "need", "want", "would", "like", "to", "book", "a", "an", "the",
    "for", "on", "at", "in", "by", "of", "and", "with", "please", "pls", "can", "you",
    "schedule", "get", "have", "do", "some", "around", "about", "near", "kl", "kuala",
    "lumpur", "city", "centre", "center", "central", "from", "under", "within", "below",
    "max", "maximum", "budget", "limit", "rm", "myr", "ringgit", "km", "kilometers",
    "kilometres", "then", "first", "before", "after", "followed", "next", "this",
    "between", "until", "till", "to", "is", "be", "it", "both", "all", "total",
    # Product filler vocabulary
    "wanna", "plz", "hey", "hi", "hello", "thanks", "thank", "let", "lets", "yes",
    "arrange", "arranging", "organise", "organize", "organising", "organizing",
    "reserve", "reserving", "scheduling", "find", "show", "us", "could", "go", "looking",
    "am", "are", "interested", "shops", "shop", "places", "place", "available",
    "availability", "play", "booking", "service", "services", "session", "sessions",
    "class", "classes", "appointment", "appointments", "slots", "slot", "starting", "start",
    "there", "any", "offer", "offerings",
    # Approximation and distance words (comparators and negations stay residual)
    "ard", "roughly", "approximately", "away", "kms", "kilometer", "kilometre",
})

# Relative day words, including the informal spellings accepted by the product.
_DATE_OFFSETS: dict[str, int] = {
    "today": 0, "tonight": 0, "tonite": 0,
    "tomorrow": 1, "tmr": 1, "tmrw": 1, "2mrw": 1, "2morrow": 1, "tomorow": 1, "tommorow": 1,
    "day after tomorrow": 2,
    "yesterday": -1,
}
_RELATIVE_DATE_RE = re.compile(
    r"\b(day\s+after\s+tomorrow|today|tomorrow|tmrw?|2mrw|2morrow|tomorow|tommorow|tonight|tonite|yesterday)\b",
    re.I,
)
_WEEKDAY_RE = re.compile(
    r"\b(?:(this\s+coming|next|nxt|this|coming|last)\s+)?"
    r"(monday|mon|tuesday|tues?|wednesday|wed|thursday|thu(?:rs?)?|friday|fri|saturday|sat|sunday|sun)\b",
    re.I,
)

# Calendar dates. Word-ordinal days ("the twentieth of July") need "the" or
# "of" beside them, or a year, so ordering words such as "first" are never
# read as days. A four-digit year first ("2025/07/23") can only mean y/m/d.
_MONTH_WORD = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_ORDINAL_UNITS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth")
_DAY_ORDINAL_WORDS: dict[str, int] = {
    word: index for index, word in enumerate((
        *_ORDINAL_UNITS, "tenth", "eleventh", "twelfth", "thirteenth", "fourteenth", "fifteenth",
        "sixteenth", "seventeenth", "eighteenth", "nineteenth", "twentieth"), 1)
}
_DAY_ORDINAL_WORDS.update({f"twenty{joint}{word}": 21 + index
                           for index, word in enumerate(_ORDINAL_UNITS) for joint in ("-", " ")})
_DAY_ORDINAL_WORDS.update({"thirtieth": 30, "thirty-first": 31, "thirty first": 31})
_DAY_WORD = "(?:" + "|".join(re.escape(word).replace(r"\ ", r"\s+")
                             for word in sorted(_DAY_ORDINAL_WORDS, key=len, reverse=True)) + ")"
_YEAR = r"(?:,?\s+(?P<year>\d{4})\b)"
_CALENDAR_DATE_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?P<year>\d{4})(?P<sep>[-/.])(?P<month>\d{1,2})(?P=sep)(?P<day>\d{1,2})(?![\d])"),
    re.compile(rf"\b(?:the\s+)?(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?:\s+day)?\s+(?:of\s+)?"
               rf"(?P<month>{_MONTH_WORD})\b\.?{_YEAR}?", re.I),
    re.compile(rf"\b(?P<month>{_MONTH_WORD})\b\.?\s+(?:the\s+)?(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\b{_YEAR}?", re.I),
    re.compile(rf"\bthe\s+(?P<day>{_DAY_WORD})(?:\s+day)?\s+(?:of\s+)?(?P<month>{_MONTH_WORD})\b\.?{_YEAR}?", re.I),
    re.compile(rf"\b(?P<day>{_DAY_WORD})(?:\s+day)?\s+of\s+(?P<month>{_MONTH_WORD})\b\.?{_YEAR}?", re.I),
    re.compile(rf"\b(?P<month>{_MONTH_WORD})\b\.?\s+the\s+(?P<day>{_DAY_WORD})\b{_YEAR}?", re.I),
    re.compile(rf"\b(?P<month>{_MONTH_WORD})\b\.?\s+(?P<day>{_DAY_WORD}){_YEAR}", re.I),
)

# Clock times: "3pm", "3 p.m.", "3.30pm", "15:30", "noon", "midnight".
# A dot separates minutes only with am/pm; a 24-hour clock needs a colon.
_TIME_ATOM = r"(?P<h>\d{1,2})(?:[:.](?P<m>\d{2}))?\s*(?P<ampm>[ap]\.?m\.?)?"
_CLOCK = r"(?:\d{1,2}(?:[:.]\d{2})?\s*(?:[ap]\.?m\b\.?)?|noon|midnight)"
_EXPLICIT_CLOCK = r"(?:\d{1,2}(?:[:.]\d{2})?\s*[ap]\.?m\b\.?|\d{1,2}:\d{2}|noon|midnight)"
_RANGE_RE = re.compile(
    rf"\b(?:from|between)?\s*({_CLOCK})\s*(?:-|to|–|until|till|and)\s*({_CLOCK})(?!\w)",
    re.I,
)
_AFTER_RE = re.compile(rf"\b(?:after|from|starting(?:\s+(?:from|at))?)\s+({_EXPLICIT_CLOCK})(?!\w)", re.I)
_BEFORE_RE = re.compile(rf"\b(?:before|by|until|till)\s+({_EXPLICIT_CLOCK})(?!\w)", re.I)
# "around 3pm" is approximate: it needs an explicit boundary, so it stays for review.
_APPROXIMATE_TIME_RE = re.compile(
    rf"\b(?:around|ard|about|roughly|approximately)\s+(?:at\s+)?{_EXPLICIT_CLOCK}(?!\w)", re.I)
_BUDGET_PREFIX = (r"(?:under|below|within|up\s+to|less\s+than|no\s+more\s+than|not\s+more\s+than|at\s+most|"
                  r"max(?:imum)?(?:\s+of)?|budget(?:\s+of)?|limit(?:\s+of)?|<=|≤)")
_BUDGET_RE = re.compile(
    rf"(?:\b{_BUDGET_PREFIX}\s*)?\b(?:RM|MYR)\s*(\d+(?:\.\d{{1,2}})?)\b"
    rf"|\b{_BUDGET_PREFIX}\s*(\d+(?:\.\d{{1,2}})?)\s*(?:RM|MYR|ringgit)\b",
    re.I,
)
_DISTANCE_RE = re.compile(
    r"\b(?:(?:within|under|below|up\s+to|at\s+most|less\s+than|no\s+more\s+than|not\s+more\s+than|"
    r"(?:no|not)\s+(?:further|farther)\s+than|max(?:imum)?(?:\s+of)?)\s*|(?:<=|≤)\s*)?"
    r"(\d+(?:\.\d+)?)\s*(?:km|kms|kilomet(?:er|re)s?)\b",
    re.I,
)
_VAGUE_TIME_RE = re.compile(
    r"\b(morning|afternoon|evening|night|tonight|tonite|lunch(?:time)?|dinner(?:time)?|noon|midday|late|early|"
    r"work|class(?:es)?|lectures?|shift|school|training)\b",
    re.I,
)

# Ordering vocabulary.
# Ordering cues between two adjacent service mentions (used to detect contradictions).
# "before 5pm", "after lunch" are times, not ordering.
_ORDER_GAP_LIMIT = 60
_NOT_ORDER_OBJECT = (r"(?!\s*(?:\d|(?:noon|midnight|lunch|dinner|breakfast|work|class|school|morning|afternoon|"
                     r"evening|night|that|this|it|which|then)\b))")
_ORDER_FORWARD_RE = re.compile(
    rf"\b(?:then|afterwards|after\s+(?:that|this|which|it)|followed\s+by|before{_NOT_ORDER_OBJECT})\b|->|=>|→", re.I)
_ORDER_REVERSE_RE = re.compile(rf"\b(?:before\s+(?:that|this|it)|after{_NOT_ORDER_OBJECT})\b", re.I)
_ORDER_ARTICLE = r"(?:(?:a|an|the|my)\s+)?"
_ORDER_NOUN_TAIL = r"(?:\s+(?:sessions?|class(?:es)?|appointments?|slots?)\b)?"
_ORDER_LIST_SEPARATOR = re.compile(
    rf"{_ORDER_NOUN_TAIL}\s*(?:,?\s*(?:(?:and\s+)?then\b|followed\s+by\b|->|=>|→)|,\s*(?:and\s+)?|\band\s+|&)"
    rf"\s*{_ORDER_ARTICLE}", re.I)
# "in this order:", "the sequence is". A bare "order" is a purchase verb, not a header.
_ORDER_HEADER = re.compile(
    r"\b(?P<header>(?:(?:please\s+)?(?:use|follow|keep\s+to|stick\s+to|go\s+in|in|with)\s+)?"
    r"(?:(?:this|that|the|following|my|preferred|exact|same)\s+){1,3}(?:order|sequence)\b"
    r"(?:\s+(?:is|should\s+be|must\s+be|will\s+be)\b)?"
    r"|(?:order|sequence)\b(?:\s+(?:is|should\s+be|must\s+be|will\s+be)\b|(?=\s*[:=])))"
    rf"\s*[:=–—-]?\s*{_ORDER_ARTICLE}$", re.I)
_ORDER_WORD = r"(?:order|sequence)"
_LISTING_VERB = r"(?:listed|list|wrote|written|gave|given|mentioned|named|said|stated|typed|put)"
# A back-reference to the mention order ("in the order listed", "in that order").
_ORDER_REFERENCE = re.compile(
    r"\b(?:(?:please\s+)?(?:do|book|schedule|arrange|keep|take|have|put)\s+"
    r"(?:them|these|those|it\s+all|all\s+(?:of\s+)?them|the\s+services|everything)\s+)?"
    rf"(?:in\s+(?:that|this|the\s+same|the)\s+{_ORDER_WORD}"
    rf"(?:\s+(?:(?:as|that|in\s+which)\s+)?(?:i\s+|they\s+(?:are|were)\s+)?{_LISTING_VERB}(?:\s+(?:them|it|above|here))?"
    r"|\s+(?:above|shown|here))?"
    rf"|in\s+the\s+(?:listed|given|stated|written|same)\s+{_ORDER_WORD})\b", re.I)
_ORDER_REFERENCE_NEGATION = re.compile(
    r"(?:\bnot|n't|\bno\s+need\s+to\s+be|\bany|\bwhatever|\bdoesn't\s+matter|\bdon't\s+care)\s+(?:\w+\s+){0,3}$", re.I)

# A universal subject with a containment verb states that the time window
# applies to every service ("everything should be done within ...", "... for
# both"). A start-only verb ("all must start between") is not matched.
_SCOPE_SUBJECT = (r"(?:every\s*thing|all\s+of\s+(?:it|them|these|those)|(?:each|every)\s+(?:one|of\s+them)"
                  r"|(?:all|both|each|every)(?:\s+(?:of\s+)?(?:the|my|these|those|our))?(?:\s+(?:two|three|2|3))?"
                  r"(?:\s+(?:services?|appointments?|bookings?|sessions?|activities|activity|treatments?|slots?|reservations?))?)")
_SCOPE_MODAL = r"(?:must|should|shall|will|need(?:s)?\s+to|ha(?:ve|s)\s+to|(?:have\s+)?got\s+to|gotta|are\s+to|is\s+to|to)"
_SCOPE_VERB = (r"(?:(?:start|begin|commence)(?:s|ed)?\s*(?:and|&|\+|/)\s*(?:be\s+)?(?:finish(?:ed|es)?|end(?:ed|s)?|done|"
               r"complete(?:d|s)?|over|wrap(?:ped|s)?\s+up)|be\s+(?:done|finished|completed|scheduled|booked)|"
               r"(?:be|happen|take\s+place|fit|fall|occur|stay)(?:s)?)")
_SCOPE_PREPOSITION = r"(?:within|inside|in|during|in\s+the\s+window(?:\s+of)?)"
_PLAN_WINDOW_PREFIX = re.compile(
    rf"\b(?P<scope>{_SCOPE_SUBJECT}(?:\s+{_SCOPE_MODAL})?(?:\s+{_SCOPE_VERB})?(?:\s+{_SCOPE_PREPOSITION})?)\s*$", re.I)
_PLAN_WINDOW_SUFFIX = re.compile(rf"^\s*,?\s*(?P<scope>(?:for|across|applies\s+to)\s+{_SCOPE_SUBJECT})\b", re.I)

# The customer accepts any vendor meeting the stated limits. Every qualifying
# vendor is already acceptable, so this adds no constraint; it is only masked.
# An explicit acceptance cue is required: a bare "any shop" stays ordinary wording.
_VENUE = (r"(?:vendors?|shops?|places?|venues?|providers?|salons?|outlets?|locations?|centres?|centers?|"
          r"business(?:es)?|branch(?:es)?)")
_LIMITS = r"(?:limits?|requirements?|conditions?|criteria|constraints?|rules?)"
_ANY_VENDOR_RE = re.compile(
    r"\b(?:(?:(?:i'?m|we'?re|i\s+am|we\s+are)\s+)?(?:happy|fine|ok(?:ay)?|good)\s+with\s+)?"
    rf"(?:any|whichever|whatever)\s+(?:(?P<qualified>qualifying|suitable|eligible)\s+)?{_VENUE}"
    rf"(?P<clause>\s+(?:(?:that|which)\s+)?(?:meets?|fits?|matches|satisf(?:y|ies)|is\s+within)\s+"
    rf"(?:(?:all\s+(?:of\s+)?)?(?:these|those|the|my|your)\s+)?{_LIMITS})?"
    r"(?P<accept>\s+(?:is|are|will\s+be|would\s+be)\s+(?:acceptable|fine|ok(?:ay)?|good|great)|\s+will\s+do|\s+works)?"
    rf"|\b(?:i\s+|we\s+)?(?:don'?t|do\s+not)\s+mind\s+(?:which|what)\s+{_VENUE}(?:\s+(?:it\s+is|it's))?"
    rf"|\bno\s+(?:particular\s+)?preference\s+(?:for|on|about)\s+(?:the\s+)?{_VENUE}"
    rf"|\b(?:it\s+)?(?:doesn'?t|does\s+not)\s+matter\s+(?:which|what)\s+{_VENUE}", re.I)


@dataclass(frozen=True)
class ParseResult:
    """Output of the deterministic grammar parser."""

    intent: dict[str, Any]
    locked_fields: dict[str, Any]
    source_quotes: dict[str, str]
    unresolved_spans: tuple[str, ...] = ()
    tentative_fields: tuple[str, ...] = ()
    unsupported_conditions: tuple[str, ...] = ()
    outside_research_scope: bool = False
    shop_names_catalogue: tuple[str, ...] = ()

    @property
    def has_required_fields(self) -> bool:
        return bool(self.intent.get("services")) and bool(self.intent.get("date"))

    @property
    def is_ready(self) -> bool:
        return (
            not self.outside_research_scope
            and self.has_required_fields
            and not self.tentative_fields
            and not self.unsupported_conditions
        )

    @property
    def needs_fallback(self) -> bool:
        if self.outside_research_scope or self.unsupported_conditions:
            return False
        if not self.has_required_fields or self.tentative_fields:
            return True
        all_canonical_locked = all(
            f in self.locked_fields for f in ("services", "date", "time", "order", "budget", "distance")
        )
        return bool(self.unresolved_spans) and not all_canonical_locked


def _mask_span(chars: list[str], start: int, end: int) -> None:
    for i in range(start, end):
        chars[i] = " "


def _extract_shop_names(shop_catalogue: Mapping[str, Any]) -> list[str]:
    names: set[str] = set()
    vendors = shop_catalogue.get("vendors", shop_catalogue) if isinstance(shop_catalogue, Mapping) else {}
    entries: Sequence[Any] = (
        list(vendors.values()) if isinstance(vendors, Mapping)
        else (vendors if isinstance(vendors, Sequence) and not isinstance(vendors, (str, bytes)) else ())
    )
    for meta in entries:
        if isinstance(meta, Mapping):
            for key in ("name", "shop_name", "vendor_name", "display_name"):
                if meta.get(key):
                    names.add(str(meta[key]).strip())
            for alias in meta.get("aliases", ()):
                if alias:
                    names.add(str(alias).strip())
        elif isinstance(meta, str) and meta.strip():
            names.add(meta.strip())
    return sorted(names, key=len, reverse=True)


def _service_mentions(text: str, service_synonyms: Mapping[str, Sequence[str]]) -> list[tuple[int, int, str]]:
    """Every non-overlapping service mention as (start, end, service), longest synonym first."""
    found = [(m.start(), m.end(), canonical)
             for canonical, syns in service_synonyms.items() for syn in syns
             for m in re.finditer(rf"\b{re.escape(syn)}\b", text, re.I)]
    mentions: list[tuple[int, int, str]] = []
    for start, end, canonical in sorted(found, key=lambda item: (item[0], item[0] - item[1])):
        if not mentions or start >= mentions[-1][1]:
            mentions.append((start, end, canonical))
    return mentions


def _order_relations(text: str, mentions: Sequence[tuple[int, int, str]]) -> set[tuple[str, str]]:
    """(earlier, later) pairs stated between adjacent mentions of two different services.

    Only short, single-sentence gaps count, and "before 5pm" / "after lunch" are times,
    not ordering, so they are ignored.
    """
    relations: set[tuple[str, str]] = set()
    for (_, left_end, left), (right_start, _, right) in zip(mentions, mentions[1:]):
        gap = text[left_end:right_start]
        if left == right or len(gap) > _ORDER_GAP_LIMIT or re.search(r"[.!?;]", gap):
            continue
        forward = bool(_ORDER_FORWARD_RE.search(gap))
        reverse = bool(_ORDER_REVERSE_RE.search(gap))
        if forward != reverse:
            relations.add((left, right) if forward else (right, left))
    return relations


def _order_chain(relations: set[tuple[str, str]]) -> list[str] | None:
    """The single sequence the (earlier, later) pairs describe, or None if no one sequence does."""
    successor: dict[str, str] = {}
    predecessor: dict[str, str] = {}
    for before, after in relations:
        if successor.get(before, after) != after or predecessor.get(after, before) != before:
            return None  # branching: A before B and A before C, or A and B both before C
        successor[before], predecessor[after] = after, before
    starts = [svc for svc in successor if svc not in predecessor]
    if len(starts) != 1:
        return None  # a cycle, or two separate pairs
    chain = [starts[0]]
    while chain[-1] in successor and len(chain) <= len(successor):
        chain.append(successor[chain[-1]])
    return chain if len(chain) == len(successor) + 1 else None


def _ampm(raw: str) -> str | None:
    m = re.search(r"([ap])\.?m\b\.?", raw, re.I)
    return f"{m.group(1).lower()}m" if m else None


def _parse_clock_token(raw: str, *, fallback_ampm: str | None = None, is_end: bool = False) -> str | None:
    named = raw.strip().lower()
    if named == "noon":
        return "12:00"
    if named == "midnight":
        return "24:00" if is_end else "00:00"
    m = re.fullmatch(_TIME_ATOM, raw.strip(), re.I)
    if not m:
        return None
    if m.group("m") and ":" not in raw and not m.group("ampm"):
        return None  # "8.30" without am/pm is not a clock
    hour = int(m.group("h"))
    minute = int(m.group("m") or 0)
    ampm = (_ampm(m.group("ampm") or "") or fallback_ampm or "").lower()
    if minute > 59 or hour > 24:
        return None
    if ampm == "pm" and 1 <= hour <= 11:
        hour += 12
    elif ampm == "am" and hour == 12:
        hour = 0
    if hour == 24 and minute == 0:
        return "24:00"
    if hour >= 24:
        return None
    return f"{hour:02d}:{minute:02d}"


def _resolve_weekday(ref_date: date, target_weekday: int, *, force_next: bool, skip_today: bool = False) -> date:
    delta = (target_weekday - ref_date.weekday()) % 7
    if delta == 0 and force_next:
        delta = 7
    elif force_next and delta < 7:
        delta += 7
    elif delta == 0 and skip_today:
        delta = 7
    return ref_date + timedelta(days=delta)


def _weekday_date(match: re.Match[str], ref_date: date) -> date | None:
    """Resolve a _WEEKDAY_RE match; "last <weekday>" is not resolved."""
    modifier = re.sub(r"\s+", " ", (match.group(1) or "").lower())
    if modifier == "last":
        return None
    return _resolve_weekday(
        ref_date,
        _WEEKDAYS[match.group(2).lower()],
        force_next=modifier in {"next", "nxt"},
        skip_today=modifier == "coming",
    )


def _calendar_date(text: str, ref_date: date) -> tuple[re.Match[str], date | None] | None:
    """Earliest calendar date in ``text``; the date is None when it does not exist."""
    matches = [m for pattern in _CALENDAR_DATE_RES if (m := pattern.search(text))]
    if not matches:
        return None
    m = min(matches, key=lambda item: (item.start(), -(item.end() - item.start())))
    raw_day, raw_month = m.group("day"), m.group("month")
    day_key = re.sub(r"\s+", " ", raw_day.lower())
    day = _DAY_ORDINAL_WORDS[day_key] if day_key in _DAY_ORDINAL_WORDS else int(raw_day)
    month = int(raw_month) if raw_month.isdigit() else _MONTHS[raw_month.lower()]
    year = int(m.group("year")) if m.group("year") else ref_date.year
    try:
        return m, date(year, month, day)
    except ValueError:
        return m, None


def parse_request(
    request_text: str,
    scenario_clock_iso: str,
    shop_catalogue: Mapping[str, Any],
    *,
    service_synonyms: Mapping[str, Sequence[str]] = RESEARCH_SERVICE_SYNONYMS,
) -> ParseResult:
    """Parse a customer booking request using deterministic grammar rules."""
    clock_date = datetime.fromisoformat(scenario_clock_iso).date()
    masked = list(request_text)

    intent: dict[str, Any] = {
        "services": None,
        "date": None,
        "time": None,
        "order": None,
        "budget": None,
        "distance": None,
    }
    locked: dict[str, Any] = {}
    quotes: dict[str, str] = {}
    tentative: list[str] = []
    unsupported: list[str] = []

    # 1. Shop catalogue matching first (mask matched shop names so field patterns ignore them)
    shop_names = _extract_shop_names(shop_catalogue)
    for shop in shop_names:
        pattern = re.compile(rf"\b{re.escape(shop)}\b", re.I)
        match = pattern.search("".join(masked))
        if match:
            intent["shop"] = shop
            locked["shop"] = shop
            quotes["shop"] = request_text[match.start():match.end()]
            _mask_span(masked, match.start(), match.end())
            break

    text_no_shops = "".join(masked)

    # 2. Outside research scope check
    for kw in OUTSIDE_SCOPE_KEYWORDS:
        if re.search(rf"\b{re.escape(kw)}\b", text_no_shops, re.I):
            return ParseResult(
                intent=intent,
                locked_fields=locked,
                source_quotes=quotes,
                outside_research_scope=True,
                shop_names_catalogue=tuple(shop_names),
            )

    # 3. Unsupported condition checks
    for cond_name, pat in UNSUPPORTED_CONDITION_PATTERNS:
        if pat.search(text_no_shops):
            unsupported.append(cond_name)

    # 4. Services (track first occurrence positions to resolve explicit ordering)
    found_services: list[tuple[int, str, str]] = []
    seen_svcs: set[str] = set()
    for canonical, syns in service_synonyms.items():
        for syn in sorted(syns, key=len, reverse=True):
            match = re.search(rf"\b{re.escape(syn)}\b", "".join(masked), re.I)
            if match and canonical not in seen_svcs:
                seen_svcs.add(canonical)
                quote = request_text[match.start():match.end()]
                found_services.append((match.start(), canonical, quote))
                _mask_span(masked, match.start(), match.end())
                break

    found_services.sort(key=lambda item: item[0])
    if found_services:
        svc_list = [svc for _, svc, _ in found_services]
        intent["services"] = svc_list
        locked["services"] = svc_list
        quotes["services"] = ", ".join(q for _, _, q in found_services)

    # 5. Order. The value lists ordered services in sequence; services not in it are free.
    #    An order header ("in this order: A, B, C") orders every service as mentioned. A
    #    back-reference ("A and B, in that order") orders the services mentioned before it, so
    #    "A and B in that order, plus C" leaves C free. Otherwise only services joined by an ordering cue
    #    ("A then B", "B after A", "make sure A happens before B") are ordered, chained when the
    #    pairs link up. A contradiction, or pairs one sequence cannot express, goes to review.
    mentions = _service_mentions(text_no_shops, service_synonyms)
    relations = _order_relations(request_text, mentions)
    if len(found_services) >= 2:
        mention_order = [svc for _, svc, _ in found_services]
        spans = [(start, start + len(quote)) for start, _, quote in found_services]
        work = "".join(masked)
        header = _ORDER_HEADER.search(work[:spans[0][0]])
        listed = header is not None and all(
            _ORDER_LIST_SEPARATOR.fullmatch(request_text[left_end:right_start])
            for (_, left_end), (right_start, _) in zip(spans, spans[1:])
        )
        # A back-reference needs at least two services before it
        reference = _ORDER_REFERENCE.search(work, spans[1][1])
        if reference and _ORDER_REFERENCE_NEGATION.search(work[:reference.start()]):
            reference = None
        if listed or reference:
            # "in this order: A, B" orders every service; "A and B, in that order" orders the
            # services mentioned before the back-reference
            covered = len(spans) if listed else sum(1 for _, end in spans if end <= reference.start())
            ordered = mention_order[:covered]
            intent["order"] = ordered
            locked["order"] = ordered
            quotes["order"] = request_text[spans[0][0]:spans[covered - 1][1]]
            for cue in (header if listed else None, reference):
                if cue is not None:
                    _mask_span(masked, cue.start(), cue.end())
        elif relations:
            chain = _order_chain(relations)
            if chain is None:
                tentative.append("order")  # e.g. "A before B" and "C before D": no single sequence
            else:
                related = [m for m in mentions if m[2] in chain]
                intent["order"] = chain
                locked["order"] = chain
                quotes["order"] = request_text[related[0][0]:related[-1][1]]
        elif re.search(r"\b(?:first|1st)\b", request_text[spans[0][0]:spans[0][1] + 20], re.I):
            # "gym first, and badminton": the first-named service goes first
            if len(mention_order) == 2:
                intent["order"] = mention_order
                locked["order"] = mention_order
                quotes["order"] = request_text[spans[0][0]:spans[-1][1]]
            else:
                tentative.append("order")  # with 3+ services, the rest are not sequenced

    # 5b. Contradictory order ("A before B ... B before A"): no order can satisfy both,
    #     so the order is not used and goes to review.
    if any((after, before) in relations for before, after in relations):
        intent["order"] = None
        locked.pop("order", None)
        quotes.pop("order", None)
        if "order" not in tentative:
            tentative.append("order")
        unsupported.append("contradictory_order")

    # 6. Date extraction
    work = "".join(masked)
    resolved_date: date | None = None
    date_match: re.Match[str] | None = None
    said_tonight = False

    if calendar := _calendar_date(work, clock_date):
        date_match, resolved_date = calendar
        if resolved_date is None:
            tentative.append("date")  # e.g. "30 February": the stated date does not exist
            unsupported.append("invalid_calendar_date")
    elif m := _RELATIVE_DATE_RE.search(work):
        resolved_date = clock_date + timedelta(days=_DATE_OFFSETS[re.sub(r"\s+", " ", m.group(1).lower())])
        date_match = m
    elif m := _WEEKDAY_RE.search(work):
        resolved_date = _weekday_date(m, clock_date)
        if resolved_date is None:
            tentative.append("date")  # "last Friday" is not resolved
            unsupported.append("past_date_phrase")
        else:
            date_match = m

    if resolved_date is not None and date_match is not None:
        iso_str = resolved_date.isoformat()
        intent["date"] = iso_str
        locked["date"] = iso_str
        quotes["date"] = request_text[date_match.start():date_match.end()]
        _mask_span(masked, date_match.start(), date_match.end())
        said_tonight = date_match.group().lower() in {"tonight", "tonite"}
        # Other day words that agree with the date ("tomorrow, Wednesday, 16 July") are
        # the same evidence. A weekday stated right beside the date must agree with it;
        # a non-adjacent mismatch (small talk such as "hope your Tuesday is good") is
        # left in the residual text.
        work = "".join(masked)
        for m in [*_RELATIVE_DATE_RE.finditer(work), *_WEEKDAY_RE.finditer(work)]:
            if m.re is _RELATIVE_DATE_RE:
                key = re.sub(r"\s+", " ", m.group(1).lower())
                agrees = clock_date + timedelta(days=_DATE_OFFSETS[key]) == resolved_date
            else:
                agrees = (m.group(1) or "").lower() != "last" and _WEEKDAYS[m.group(2).lower()] == resolved_date.weekday()
            if agrees:
                _mask_span(masked, m.start(), m.end())
                said_tonight = said_tonight or m.group().lower() in {"tonight", "tonite"}
                continue
            gap = (request_text[m.end():date_match.start()] if m.end() <= date_match.start()
                   else request_text[date_match.end():m.start()])
            if re.fullmatch(r"[\s,()]*", gap) and "date" not in tentative:
                tentative.append("date")  # e.g. "Friday, 17 July 2025" when 17 July is a Thursday
                locked.pop("date", None)
                unsupported.append("contradictory_date")

    # 7. Time window extraction (explicit numeric times are locked; vague words remain tentative/unresolved)
    work = "".join(masked)
    window: dict[str, str] | None = None
    window_match: re.Match[str] | None = None
    if _APPROXIMATE_TIME_RE.search(work):
        # "around 3pm" gives no boundary: hard-block for review
        tentative.append("time")
        unsupported.append("approximate_time")
    else:
        for m in _RANGE_RE.finditer(work):
            raw_s, raw_e = m.group(1), m.group(2)
            end_ampm = _ampm(raw_e)
            # Only parse as a time range if a token has ":", am/pm, or is noon/midnight
            if not (":" in raw_s or ":" in raw_e or end_ampm or _ampm(raw_s)
                    or re.search(r"noon|midnight", m.group(), re.I)):
                continue
            t_start = _parse_clock_token(raw_s, fallback_ampm=end_ampm)
            t_end = _parse_clock_token(raw_e, is_end=True)
            if t_start and t_end:
                window, window_match = {"start": t_start, "end": t_end}, m
                break
        if window is None and (m := _AFTER_RE.search(work)) and (t_start := _parse_clock_token(m.group(1))):
            window, window_match = {"start": t_start}, m
        if window is None and (m := _BEFORE_RE.search(work)) and (
                t_end := _parse_clock_token(m.group(1), is_end=True)):
            window, window_match = {"end": t_end}, m

    if window is not None and window_match is not None:
        intent["time"] = window
        locked["time"] = window
        quotes["time"] = request_text[window_match.start():window_match.end()]
        _mask_span(masked, window_match.start(), window_match.end())
        # Wording that applies the window to every service ("everything done within", "for both")
        work = "".join(masked)
        if scope := _PLAN_WINDOW_PREFIX.search(work[:window_match.start()]):
            _mask_span(masked, scope.start("scope"), scope.end("scope"))
        elif scope := _PLAN_WINDOW_SUFFIX.match(work[window_match.end():]):
            _mask_span(masked, window_match.end() + scope.start("scope"), window_match.end() + scope.end("scope"))
    elif "time" not in tentative and (said_tonight or _VAGUE_TIME_RE.search(work)):
        # Vague time words carry specification uncertainty: hard-block for review
        tentative.append("time")
        unsupported.append("vague_time")

    # 8. Budget extraction (RM / MYR)
    work = "".join(masked)
    if m := _BUDGET_RE.search(work):
        num = m.group(1) or m.group(2)
        val = float(num)
        budget_val: int | float = int(val) if val.is_integer() else val
        intent["budget"] = budget_val
        locked["budget"] = budget_val
        quotes["budget"] = request_text[m.start():m.end()]
        _mask_span(masked, m.start(), m.end())

    # 9. Distance extraction (km from central KL)
    work = "".join(masked)
    if m := _DISTANCE_RE.search(work):
        val = float(m.group(1))
        dist_val: int | float = int(val) if val.is_integer() else val
        intent["distance"] = dist_val
        locked["distance"] = dist_val
        quotes["distance"] = request_text[m.start():m.end()]
        _mask_span(masked, m.start(), m.end())

    # 10. Any-vendor acceptance ("any vendor is fine") adds no constraint; mask it.
    #     "any shop" alone, without an acceptance cue, stays ordinary wording.
    work = "".join(masked)
    for m in _ANY_VENDOR_RE.finditer(work):
        if m.group().lower().startswith(("any", "whichever", "whatever")) and not (
                m.group("qualified") or m.group("clause") or m.group("accept")):
            continue
        _mask_span(masked, m.start(), m.end())

    # 11. Detect unresolved residual tokens (e.g., typos, colloquial constraints, vague timing)
    residual = "".join(masked)
    residual_tokens = [
        tok
        for tok in re.findall(r"[A-Za-z0-9]+", residual)
        if tok.lower() not in _STOPWORDS and len(tok) > 1
    ]
    unresolved_spans = (" ".join(residual_tokens),) if residual_tokens else ()

    return ParseResult(
        intent=intent,
        locked_fields=locked,
        source_quotes=quotes,
        unresolved_spans=unresolved_spans,
        tentative_fields=tuple(tentative),
        unsupported_conditions=tuple(unsupported),
        outside_research_scope=False,
        shop_names_catalogue=tuple(shop_names),
    )