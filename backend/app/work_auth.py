"""Work authorization and visa sponsorship questions, read closely enough never to claim something false.

You save two facts: "authorized to work in the United States?" and "will you need sponsorship, now or later?". A form
can ask either one, both at once ("authorized without sponsorship"), the opposite, or about another country. Anything
these two facts don't settle is left for you.
"""
import re

TOPIC = re.compile(
    r"\bsponsor(s|ed|ing|ship)?\b|\bh-?1b\b|\bvisa status\b|\bwork (authori[sz]ation|permit|visa|eligibility)\b|"
    r"\bemployment (authori[sz]ation|eligibility)\b|\bunauthori[sz]ed to work\b|"
    r"\b(authori[sz]ed|eligible|entitled|right|legally (able|allowed|permitted))\b[^.?!]{0,30}\bwork\b|"
    r"\blegally work\b|\bwork legally\b", re.I)

# Georgia, Jordan and Chad are left out: more often a state or a person
_COUNTRIES = (
    "canada|canadian|mexico|united kingdom|great britain|britain|british|england|scotland|wales|ireland|irish|france|french|"
    "germany|german|spain|italy|portugal|netherlands|dutch|belgium|luxembourg|switzerland|swiss|austria|sweden|norway|"
    "denmark|finland|iceland|poland|czech republic|czechia|slovakia|hungary|romania|bulgaria|greece|croatia|serbia|slovenia|"
    "estonia|latvia|lithuania|ukraine|russia|belarus|turkey|türkiye|israel|egypt|morocco|tunisia|nigeria|ghana|kenya|"
    "ethiopia|south africa|saudi arabia|united arab emirates|uae|qatar|kuwait|iran|iraq|syria|lebanon|india|indian|pakistan|"
    "bangladesh|sri lanka|nepal|china|chinese|hong kong|taiwan|japan|japanese|korea|korean|vietnam|thailand|malaysia|"
    "singapore|indonesia|philippines|australia|australian|new zealand|brazil|argentina|chile|colombia|peru|ecuador|"
    "venezuela|uruguay|costa rica|panama|cuba|dominican republic|european union|europe|european|eea|emea|apac|"
    "(?:latin|south|central|north) america")
FOREIGN = re.compile(rf"(?<!new )\b(?:{_COUNTRIES})\b|\b(?:UK|EU|U\.K\.|E\.U\.)(?!\w)|"
                     r"\b(?i:outside|other than) (?i:of )?(?i:the )?(?:U\.?S\.?A?\b|(?i:united states))|"
                     r"\b(?i:any )?(?i:other|another) (?i:countr(?:y|ies))\b")
FOREIGN_NAME = re.compile(rf"(?<!new )\b(?:{_COUNTRIES}|uk|eu)\b", re.I)
US = re.compile(r"\bU\.?\s?S\.?(?:\s?A\.?)?(?!\w)|\bu\.s\.|\b(?i:united states)\b|\b(?i:in the us)\b|\b(?i:usa)\b")
HERE = re.compile(r"\b(the|this|that|your|job'?s?) (country|location|jurisdiction|region)\b|\bcountr(y|ies)\b|"
                  r"\bwhere (this|the) (job|role|position|office)\b|\b(this|the job|the office|the work) location\b", re.I)

NEEDS = re.compile(r"\b(requir\w*|need\w*)\b[^.?!]{0,80}\b(sponsor\w*|h-?1b|visa)\b|"
                   r"\bsponsor\w*\b[^.?!]{0,25}\b(required|needed)\b", re.I)
WITHOUT = re.compile(
    r"\bwithout\b[^.?!]{0,60}\b(sponsor\w*|visa)\b|\b(do|does|will|would|did)(n'?t| not)\s+(\w+\s+){0,6}?(require|need)\b|"
    r"\bnot (now )?(requir\w+|need\w*)\b|\bno (need for |visa |employer )?sponsor\w*\b", re.I)
ASKS_AUTH = re.compile(r"\b(authori[sz]ed|eligible|entitled|legally|right to work|able to work|can you)\b|"
                       r"\bhave\b[^.?!]{0,30}\b(authori[sz]ation|eligibility)\b", re.I)
STRICT = re.compile(r"\bunrestricted\b|\bwithout (any )?(restriction|limitation)s?\b|\bany employer\b|\bfull[- ]time\b|"
                    r"\b(entire|full) (duration|term|internship)\b|\bthroughout\b", re.I)
UNCLEAR = re.compile(r"\b(not|unable|cannot|can'?t|unauthori[sz]ed|ineligible|permanent(ly)?|indefinite(ly)?|expir\w*|proof|"
                     r"documents?|documentation|cpt|opt|ead|type|kind|basis|spouse|if (yes|no|so|not))\b|"
                     r"\b(what|which|when|how|why|describe|explain|specify|list)\b", re.I)
FUTURE = re.compile(r"\b(future|ever|later|at any (time|point))\b", re.I)
NOW_ONLY = re.compile(r"\b(currently|now|today|at this time|presently)\b", re.I)


def is_topic(question: str) -> bool:
    return bool(TOPIC.search(question))


def scope(question: str) -> str:
    """us | foreign | here (the job's own country) | "" (names none)."""
    if FOREIGN.search(question) or FOREIGN_NAME.search(question.replace("work for us", "")):
        return "foreign"
    return "us" if US.search(question) else "here" if HERE.search(question) else ""


def kind(question: str) -> str:
    """authorized | sponsorship | without (authorized and no sponsorship) | strict (authorized with no limits) | unclear."""
    needs, sponsor = bool(NEEDS.search(question)), bool(re.search(r"\bsponsor|\bh-?1b\b|\bvisa\b", question, re.I))
    if len(re.findall(r"\?", question)) > 1:
        return "unclear"  # two questions, one box
    if re.search(r"\b(do|will|would|did) you not\b|\b(don'?t|won'?t|wouldn'?t|didn'?t|aren'?t) you\b", question, re.I):
        return "unclear"  # "Do you not require sponsorship?": yes and no can each mean either
    if WITHOUT.search(question):
        rest = WITHOUT.sub(" ", question)
        return "unclear" if UNCLEAR.search(rest) or re.search(r"\bor\b.*\b(authori[sz]ed|eligible)\b", rest, re.I) else "without"
    if UNCLEAR.search(question):
        return "unclear"
    if sponsor:
        asks_both = re.search(r"\b(are|do|can) you\b[^?]{0,30}\b(authori[sz]ed|eligible|entitled|legally)\b", question, re.I)
        return "sponsorship" if needs and not asks_both else "unclear"
    if not ASKS_AUTH.search(question):
        return "unclear"  # "Work authorization status", "Do you have a work permit?": not the fact you saved
    return "strict" if STRICT.search(question) else "authorized"


def yes_no(value: str | None) -> str:
    m = re.match(r"\s*(yes|no|true|false|y|n)\b", value or "", re.I)
    return "" if not m else "Yes" if m[1].lower() in ("yes", "true", "y") else "No"


def answer(question: str, authorized: str | None, sponsorship: str | None, job_country: str = "") -> str | None:
    """Yes / No from your two saved facts, or None: you decide. job_country: us | foreign | "" (unknown)."""
    where = scope(question)
    if where == "foreign" or (where != "us" and job_country == "foreign") or (where == "here" and job_country != "us"):
        return None
    k, auth, needs = kind(question), yes_no(authorized), yes_no(sponsorship)
    if k == "authorized":
        return auth or None
    if k == "sponsorship":
        if needs == "Yes" and NOW_ONLY.search(question) and not FUTURE.search(question):
            return None  # you'll need it later: that doesn't say you need it today
        return needs or None
    if k == "unclear":
        return None
    if auth == "No":
        return "No"
    if auth == "Yes" and needs == "No":
        return "Yes"
    # authorized now, sponsorship later: only "... now or in the future" has one true answer
    return "No" if k == "without" and needs == "Yes" and FUTURE.search(question) else None


def pick(value: str, options: list[str]) -> str | None:
    """The one option that says just this. "Yes, without sponsorship" next to "Yes, with sponsorship" is your call."""
    if not options:
        return value
    same = [o for o in options if yes_no(o) == value]
    if len(same) != 1:
        return None
    plain = re.sub(r"^\W*(yes|no)\b\W*", "", same[0].strip(), flags=re.I)
    return None if re.search(r"\b(without|with|but|sponsor\w*|visa|citizen|resident|green card|opt|cpt)\b", plain, re.I) \
        and not _restates(value, plain) else same[0]


def _restates(value: str, rest: str) -> bool:
    """"Yes, I will require sponsorship" / "No, I do not require sponsorship": the option only repeats its yes or no."""
    if re.search(r"\b(but|however|without)\b", rest, re.I):
        return False
    says_no = bool(re.search(r"\b(not|don'?t|won'?t|no)\b", rest, re.I))
    return says_no == (value == "No") and bool(re.search(r"\b(requir\w*|need\w*|sponsor\w*)\b", rest, re.I))


_STATES = ("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK "
           "OR PA RI SC SD TN TX UT VT VA WA WV WI WY").replace(" ", "|")
_PROVINCE = re.compile(r",\s*(ON|BC|QC|AB|MB|SK|NS|NB)\b|\b(Toronto|Vancouver|Montr[eé]al|Ottawa|Calgary|Waterloo|London|Berlin|"
                       r"Munich|Paris|Amsterdam|Dublin|Zurich|Tel Aviv|Bangalore|Bengaluru|Hyderabad|Tokyo|Seoul|Sydney|"
                       r"Melbourne|Beijing|Shanghai|Shenzhen)\b")


def country_of(locations, state_names=()) -> str:
    """us when every listed place is in the US, foreign when any is abroad, "" when it can't be told ("Remote")."""
    places = [str(x) for x in (locations or []) if str(x).strip()] if isinstance(locations, (list, tuple)) else []
    names = "|".join(map(re.escape, state_names)) or "(?!)"
    in_us = re.compile(rf",\s*(?:{_STATES})\b|\b(?:{names})\b|\bNYC\b|\bSan Francisco\b")
    if any(FOREIGN.search(p) or FOREIGN_NAME.search(p) or (_PROVINCE.search(p) and not US.search(p) and not in_us.search(p))
           or re.search(r",\s*(ON|BC|QC|AB|MB|SK|NS|NB)\b", p) for p in places):
        return "foreign"
    return "us" if places and all(US.search(p) or in_us.search(p) for p in places) else ""
