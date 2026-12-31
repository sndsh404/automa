"""Personal answer memory ("personal RAG").

Every application question goes through `resolve()`:
  1. facts derivable from your profile (name, email, school, links, address...)
  2. answers you've given before (canonical keys like veteran_status, or fuzzy-matched past questions)
  3. otherwise -> an inbox question + phone notification; once you answer, it's remembered forever.

No LLM involved, so this costs nothing per application.
"""
import re
from datetime import datetime

from rapidfuzz import fuzz, process

from . import db, profile as profile_mod, work_auth

# (key, pattern, sensitive). Order matters: first match wins.
CANONICAL = [
    # before the name / degree / referral keys they'd otherwise fall into
    ("signature", r"\b(typed |electronic |e-?)?signature\b|\bsign (here|your (full )?name)\b", False),
    ("today_date", r"^(today'?s |current |signature )?date\s*\*?:?$", False),
    ("referrer_name", r"\bif (an? )?(employee )?referr(al|ed)\b.{0,90}\bname\b|\bwho referred you\b|\b(referrer|referring employee)'?s? name\b|"
                      r"\bname of (the )?(referrer|employee who referred)", False),
    ("military", r"\b(served|serve|service) in the (us |u\.s\. )?(military|armed forces)\b|\bmilitary service\b", True),
    ("fulltime_student", r"\bfull[- ]time (academic )?(degree|student|enrollment|program|studies)\b", False),
    ("first_name", r"\b(first|given|legal first) name\b", False),
    ("last_name", r"\b(last|family|sur) ?name\b", False),
    ("preferred_name", r"\bpreferred (first )?name\b", False),
    ("full_name", r"^(full |legal )?name\W*$", False),
    ("email", r"\be-?mail\b", False),
    # Workday's phone block: "Phone Extension" stays empty, "Phone Device Type" is Mobile, "Country Phone Code" is a country
    ("phone_ext", r"\b(phone )?extension\b|^ext\.?$", False),
    ("phone_type", r"\b(phone )?device type\b|\bphone type\b", False),
    ("phone_code", r"\b(country )?phone code\b|\bcountry (calling )?code\b", False),
    # "Mobile" and "Cell number", not "Mobile development experience"
    ("phone", r"\bphone\b(?! (interview|screen|call))|\b(mobile|cell)\b(?!\s+[a-z])|\b(mobile|cell) (number|no\b|tel)", False),
    ("linkedin", r"\blinkedin\b", False),
    ("github", r"\bgithub\b", False),
    ("website", r"\b(website|portfolio|personal site|blog)\b", False),
    # Yes/no questions that mention places ("work in the country where...", "relocate to the city...")
    # must match before the address keys.
    # "What is your current visa status?" asks for the status itself (F-1), not yes/no sponsorship
    ("visa_status", r"^(what is |what's )?(your )?(current )?(visa|immigration) status\??\*?$", True),
    ("sponsorship_future", r"\b(sponsor|sponsorship|h-?1b|visa status)\b", True),
    ("authorized_us", r"\b(legally authorized|authorized to work|eligible to work|work authori[sz]ation)\b", True),
    ("relocate", r"\brelocat", False),
    ("attest", r"\b(i hereby (certify|confirm|acknowledge|attest)|i certify that|i attest that)\b", False),
    ("street", r"\b(street|address line ?1|mailing address|home address|^address)\b", True),
    ("zip", r"\b(zip|postal)\b", False),
    ("city", r"^city\b|\bcity\b", False),
    # the place, not the verb ("Please state your GPA") or "state of the art"
    ("state", r"(?<!please )(?<!clearly )(?<!briefly )\b(state|province)\b(?! of residen)"
              r"(?!ment|[- ](of|your|the|any|if|whether|why|how|which|what|reasons?)\b)|\bstate of residen", False),
    # Your address country, never the export-control "country or countries of which you are a current
    # citizen or national": that one is citizenship (asked below), and answering it with the address is false.
    ("country", r"^(?!.*\b(citizen|citizenship|nationals?|nationality)\b).*\bcountry\b", False),
    ("location", r"\b(current location|where are you (located|based)|location)\b", False),
    ("school", r"\b(school|university|college|institution)\b", False),
    ("degree", r"\bdegree\b|\beducation(al)? level\b|\blevel of education\b|\bhighest (level of )?education\b", False),
    ("major2", r"\b((second|2nd|additional|double) (major|discipline|field of study)|major\s*(2|#2|two))\b", False),
    # not "...limits one or more of your major life activities" (the disability question)
    ("major", r"\b(major(?! life)|field of study|discipline)\b", False),
    ("gpa", r"\bgpa\b", False),
    # Greenhouse education block: "Start date month/year" are school dates, not the internship start.
    ("edu_start_month", r"\b(start date month|education start month)\b", False),
    ("edu_start_year", r"\b(start date year|education start year)\b", False),
    ("grad_month", r"\b(end date month|graduation month|month of graduation)\b(?!\s*(&|and|/)\s*year)", False),
    ("grad_year", r"\b(end date year|graduation year|year (will you|do you) graduate|year of graduation|class of)\b", False),
    ("graduation", r"\b(graduation|graduate|grad date|completion date)\b", False),
    ("intern_season", r"\b(intern(ship)? (season|term)|which (season|term))\b", False),
    # "Which country/countries are you a citizen or national of?" wants a country, while the
    # export-control "Are you a U.S. citizen, national, permanent resident...?" wants Yes/No: separate keys.
    ("citizenship_country", r"\bcountr(y|ies)\b.*\b(citizen|citizenship|nationals?)\b|"
                            r"\b(citizen|citizenship)\b.*\bcountr(y|ies)\b|^nationality\b", True),
    ("citizenship", r"\b(citizen|citizenship)\b", True),
    ("veteran_status", r"\bveteran\b", True),
    ("disability_status", r"\bdisabilit", True),
    ("gender", r"\b(gender|sex)\b", True),
    ("hispanic", r"\bhispanic|latin[oax]\b", True),
    ("race", r"\b(race|ethnicity|racial)\b", True),
    ("pronouns", r"\bpronoun", False),
    ("lgbtq", r"\b(lgbt|sexual orientation|transgender)\b", True),
    ("first_gen", r"\bfirst[- ]generation\b", True),
    ("age_18", r"\b(18 years|at least 18|over 18)\b", False),
    ("how_heard", r"\bhow did you (hear|find|learn)\b", False),
    ("start_date", r"\b(start date|available to start|earliest start|availability)\b", False),
    ("onsite", r"\b(in[- ]office|on[- ]?site|hybrid|in person)\b", False),
    ("salary", r"\b(salary|compensation|pay expectation|hourly rate)\b", False),
    ("background_check", r"\bbackground check\b", False),
    ("non_compete", r"\bnon[- ]compete|restrictive covenant\b", False),
    ("clearance", r"\bsecurity clearance\b", True),
    ("referral", r"\b(referred|referral|employee refer)\b", False),
    ("worked_here_before", r"\b(previously (been )?(employed|worked)|former employee|worked (here|for us|at \w+) before|"
                           r"ever (been )?(employed|worked) (with|for|at|by))\b", False),
]

# Keys whose answer depends on the company; never reuse across companies.
PER_COMPANY = {"worked_here_before", "referral"}


def normalize(q: str) -> str:
    q = q.lower().replace("*", " ")
    q = re.sub(r"[^a-z0-9 ]+", " ", q)
    return re.sub(r"\s+", " ", q).strip()


# ---------- is a question that contains a keyword really about that fact of yours? ----------
CONTACT_KEYS = {"email", "phone", "phone_ext", "phone_type", "phone_code", "linkedin", "github", "website"}
NAME_KEYS = {"first_name", "last_name", "preferred_name", "full_name"}
PLACE_KEYS = {"street", "zip", "city", "state", "country", "location"}
SCHOOL_KEYS = {"school", "degree", "major", "major2", "gpa", "edu_start_month", "edu_start_year", "grad_month", "grad_year",
               "graduation", "fulltime_student"}
YES_NO_KEYS = {"relocate", "onsite", "age_18", "background_check", "non_compete"}
NOT_ABOUT_YOU = {"referrer_name", "referral", "how_heard", "signature", "attest", "military"}  # may name other people
RELATIVE = re.compile(r"\b(spouse|partner'?s|parents?'?s?|guardian'?s?|relatives?|family members?|mother'?s?|father'?s?|sibling'?s?|"
                      r"brother'?s?|sister'?s?|child(ren)?'?s?|friend'?s?|roommate'?s?)\b")
OTHER_PERSON = re.compile(r"\b(references?'?s?|referees?|emergency|next of kin|supervisor'?s?|professor'?s?|advis[eo]r'?s?|mentor'?s?|"
                          r"coach'?s?|teacher'?s?|counselor'?s?|previous|former|prior|last (employer|company|job|position))\b|"
                          r"\b(company|employer|business|organi[sz]ation|current job)('s)? "
                          r"(name|phone|e-?mail|address|street|website|url|city|state|zip|country|location|linkedin)\b")
THEIR_PERSON = re.compile(r"\b(hiring manager|recruiter|interviewer|manager)('?s)?\b")  # differs at every company
HIGH_SCHOOL = re.compile(r"\b(high|secondary|middle|elementary|preparatory|prep)[- ]?school\b|\bged\b")
OTHER_SCHOOL = re.compile(r"\b(previous|prior|former|other|another|transfer\w*|last|second|additional|graduate|exchange) "
                          r"(school|college|university|institution|degree)s?\b")
OTHER_INBOX = re.compile(r"\b(school|university|college|student|work|business|company)('s)? (e-?mail|phone)\b|\.edu\b")
SCHOOL_DETAIL = re.compile(r"\b(school|university|college|institution|degree|major|discipline)('s)? (\w+ )?"
                           r"(e-?mail|address|street|city|state|zip|country|location|phone|website|url|id|code|start|started|began|begin)\b|"
                           r"\bmajor (projects?|challenges?|responsibilit\w+|achievements?|clients?|strengths?|skills?|gpa)\b")
BIRTH = re.compile(r"\b(birth|born|maiden|origin|passport|tax|home country|permanent)\b")
WISH = re.compile(r"\b(prefer\w*|desired?|which|office|work(ing)?|job|target|choice|interested|willing|want|ideal)\b")
LIVES = re.compile(r"\b(current(ly)?|live|living|reside\w*|residence|based|located|home|mailing)\b")
SKILL = re.compile(r"\b(experience|years|proficien\w*|familiar\w*|skills?|expertise|actions|copilot|marketing|campaigns?|"
                   r"development|design|learning)\b")
REVERSED = re.compile(r"\b(unable|not|unwilling|cannot|can'?t|won'?t|don'?t|wouldn'?t|under|younger|refuse|opposed|object\w*|"
                      r"concerns?|issues?|problems?|prevent\w*|failed|anything)\b")
OPEN_QUESTION = re.compile(r"\b(what|which|when|where|how (many|much|often|long|soon|far))\b")
RELOCATION_HELP = re.compile(r"\brelocation (assistance|package|support|costs?|stipend|expenses|reimbursement|bonus)\b|"
                             r"\byou (require|need)\b.{0,20}\brelocat")
US_PERSON = re.compile(r"\bcitizens?\b.*\b(permanent resident|green card|national|refugee|asylee|u\.?s\.? person)")


def _asks_for(key: str, n: str, question: str) -> str:
    """The fact this question wants: `key`, a closer one, or
    ask       something only you can answer; reused only for this exact question
    ask_here  the same, but it changes with the company"""
    if key in NOT_ABOUT_YOU:
        return key
    if RELATIVE.search(n):
        return "ask"
    if key == "citizenship":
        if work_auth.scope(question) == "foreign" or re.search(r"\b(not|clearance|dual|hold any|naturali[sz]ed)\b", n):
            return "ask"
        return "us_person" if US_PERSON.search(n) else key
    if key in CONTACT_KEYS | NAME_KEYS | PLACE_KEYS and THEIR_PERSON.search(n):
        return "ask_here"
    if key in CONTACT_KEYS | NAME_KEYS | PLACE_KEYS and OTHER_PERSON.search(n):
        return "ask"
    if key in CONTACT_KEYS and (SKILL.search(n) or OTHER_INBOX.search(n)):
        return "ask"
    if key in PLACE_KEYS:
        if BIRTH.search(n):
            return "ask"
        if key != "street" and WISH.search(n) and not LIVES.search(n):
            return "ask_here"
    if key in SCHOOL_KEYS:
        if HIGH_SCHOOL.search(n) or OTHER_SCHOOL.search(n):
            return "ask"
        if key in ("school", "degree", "major") and not SCHOOL_DETAIL.search(n):
            # "University GPA", "College graduation year": the detail is what they want
            closer = next((k for k, pat, _ in CANONICAL if k in ("gpa", "grad_month", "grad_year", "graduation")
                           and re.search(pat, n)), None)
            if closer:
                return "ask" if re.search(r"\b(and|or)\b|/|&", n) else _asks_for(closer, n, question)
        if SCHOOL_DETAIL.search(n) or (key == "gpa" and re.search(r"\bgpa scale\b|\bmax(imum)?\b|\bmajor\b|\btechnical\b", n)):
            return "ask"
    if key == "start_date" and re.search(r"\b(interview\w*|hours?|weekly|days|times|schedule|employment|previous|prior|last|"
                                         r"current (job|position|role|employer))\b", n):
        return "ask"
    if key == "salary" and re.search(r"\b(current|previous|prior|last|acceptable|agree|comfortable|ok(ay)?)\b", n):
        return "ask"
    if key in YES_NO_KEYS:
        # judge the sentence that asks, not "We do not cover moving costs. Are you willing to relocate?"
        asked = [s for s in re.findall(r"[^.?!]+[?]", n)] or [n]
        if any(REVERSED.search(s) or OPEN_QUESTION.search(s) for s in asked) or RELOCATION_HELP.search(n):
            return "ask"
    return key


def canonical_key(question: str) -> tuple[str | None, bool]:
    """(key, sensitive). A keyword alone isn't enough: "Reference email" has one, but it isn't your email. Such a
    question gets the key "ask:<question>", so it stays blank until you answer that exact question."""
    n = question.lower().strip()
    q = normalize(question)[:120]
    for key, pat, sensitive in CANONICAL:
        if work_auth.is_topic(question) and key == "sponsorship_future":  # every topic question, whatever its keyword
            where, kind = work_auth.scope(question), work_auth.kind(question)
            if where == "here":
                return "auth_here", True
            if where != "foreign" and kind == "authorized":
                return "authorized_us", True
            if where != "foreign" and kind == "sponsorship" and not (
                    work_auth.NOW_ONLY.search(question) and not work_auth.FUTURE.search(question)):
                return "sponsorship_future", True
            return f"ask:{q}" if where else "auth_here", True
        if re.search(pat, n):
            wanted = _asks_for(key, n, question)
            return (f"{wanted}:{q}" if wanted in ("ask", "ask_here") else wanted), sensitive
    return None, False


def is_checked(question: str) -> bool:
    """Questions older versions answered by keyword alone, and may have answered wrongly."""
    key = canonical_key(question)[0] or ""
    return work_auth.is_topic(question) or key.split(":")[0] in ("ask", "ask_here", "us_person")


MONTHS = {m[:3]: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july",
                                                "august", "september", "october", "november", "december"])}
_MY = r"(?:(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+)?(20\d\d)"
_GRAD = r"(?:graduat\w*|class of|grad)(?:\s+date)?"
GRAD_UNTIL = re.compile(rf"{_GRAD}\s+(?:no later than|by|before|prior to|on or before)\s+{_MY}", re.I)
GRAD_FROM = re.compile(rf"{_GRAD}\s+(?:after|no earlier than|on or after)\s+{_MY}", re.I)
GRAD_BETWEEN = re.compile(rf"{_GRAD}\s+(?:between|from)\s+{_MY}\s*(?:and|to|through|-|–)\s*{_MY}", re.I)
# "graduating December 2027 - June 2028", "Graduating in Dec 2027 – July 2029": a range with no "between"
# (read as just "December 2027" before, which hid Sierra's agent internships). \ufffd: a dash lost to encoding.
GRAD_RANGE = re.compile(rf"{_GRAD}\s+(?:in\s+)?{_MY}\s*(?:-|\u2013|\u2014|\ufffd|to|through|until)\s*{_MY}", re.I)
GRAD_OR_LATER = re.compile(rf"{_GRAD}\s+(?:in\s+)?{_MY}\s+or\s+(later|after|earlier|before|sooner)", re.I)
GRAD_IN = re.compile(rf"{_GRAD}\s+(?:in|of|:)?\s*{_MY}(?:\s*(?:or|/|,|and)\s*{_MY})?", re.I)


def _ym(mon: str | None, year: str, end: bool) -> tuple[int, int]:
    return int(year), MONTHS[mon.lower()[:3]] if mon else (12 if end else 1)


def grad_fit(description: str, prof: dict | None = None) -> str | None:
    """Which of your graduation dates ("YYYY-MM") this posting's window allows: the default when it fits or
    the posting says nothing, else the first option that fits. None: none of your dates fit."""
    edu = (prof or profile_mod.load())["education"]
    options = [edu["graduation"]] + [o for o in edu.get("graduation_options", []) if o != edu["graduation"]]
    lo, hi, years = (0, 0), (9999, 12), None
    for m in [*GRAD_BETWEEN.finditer(description or ""), *GRAD_RANGE.finditer(description or "")]:
        lo, hi = max(lo, _ym(m[1], m[2], False)), min(hi, _ym(m[3], m[4], True))
    for m in GRAD_UNTIL.finditer(description or ""):
        hi = min(hi, _ym(m[1], m[2], True))
    for m in GRAD_FROM.finditer(description or ""):
        lo = max(lo, _ym(m[1], m[2], False))
    for m in GRAD_OR_LATER.finditer(description or ""):  # "graduating December 2027 or later"
        if m[3].lower() in ("later", "after"):
            lo = max(lo, _ym(m[1], m[2], False))
        else:
            hi = min(hi, _ym(m[1], m[2], True))
    if (lo, hi) == ((0, 0), (9999, 12)):  # only "graduating in 2028" / "class of 2030 or 2031" style
        found = [int(y) for m in GRAD_IN.finditer(description or "") for y in (m[2], m[4]) if y]
        years = set(found) or None
    for o in options:
        y, mo = map(int, o.split("-"))
        if lo <= (y, mo) <= hi and (years is None or y in years):
            return o
    return None


def _from_profile(key: str, precise_address: bool, grad: str | None = None) -> str | None:
    p = profile_mod.load()
    addr = p["addresses"]["precise" if precise_address else "default"]
    edu = p["education"]
    grad_y, grad_m = ((grad or edu.get("graduation") or "") + "-").split("-")[:2]
    start_y, start_m = ((edu.get("start") or "") + "-").split("-")[:2]
    months = ["January", "February", "March", "April", "May", "June", "July", "August",
              "September", "October", "November", "December"]

    def mon(m: str) -> str:
        return months[int(m) - 1] if m.isdigit() and 1 <= int(m) <= 12 else ""

    values = {
        "first_name": p["name"]["first"],
        "last_name": p["name"]["last"],
        "preferred_name": p["name"]["preferred"],
        "full_name": f'{p["name"]["first"]} {p["name"]["last"]}',
        "email": p["email"],
        "phone": p["phone"],
        "phone_type": "Mobile",
        "phone_code": p["addresses"]["default"]["country"],
        "linkedin": p["links"]["linkedin"],
        "github": p["links"]["github"],
        "website": p["links"]["website"] or p["links"]["github"],
        "street": p["addresses"]["precise"]["street"],
        "zip": addr.get("zip") or p["addresses"]["precise"]["zip"],
        "city": addr["city"],
        "state": addr["state"],
        "country": addr["country"],
        "location": f'{p["addresses"]["default"]["city"]}, {p["addresses"]["default"]["state"]}',
        "school": edu["school"],
        "degree": edu["degree"],
        "major": edu["major"],
        "major2": (parts(edu["major"]) + ["", ""])[1],
        "gpa": edu["gpa"],
        "graduation": f"{mon(grad_m)} {grad_y}".strip(),
        "grad_month": mon(grad_m),
        "grad_year": grad_y,
        "edu_start_month": mon(start_m),
        "edu_start_year": start_y,
        "attest": "Yes",  # "I certify this application is true": you still see it in every draft
        "visa_status": p.get("work_auth", {}).get("status", ""),
        "signature": f'{p["name"]["first"]} {p["name"]["last"]}',
        "today_date": datetime.now().strftime("%m/%d/%Y"),
        # still studying: graduation is ahead of today
        "fulltime_student": "Yes" if grad_m.isdigit() and (int(grad_y), int(grad_m)) > (datetime.now().year, datetime.now().month) else "",
    }
    return values.get(key) or None


def misread(key: str, question: str) -> bool:
    """A shared fact whose last saved question wasn't asking for it. Older versions saved a corrected "authorized without
    sponsorship? No" as "needs sponsorship: No". Such a row is ignored, never changed: startup() asks you again."""
    if key.startswith(("ask", "q:", "essay:")):
        return False
    now = canonical_key(question)[0] or ""
    return now.startswith("ask") or (key in ("authorized_us", "sponsorship_future") and now != key)


def _work_auth(question: str, key: str, options: list[str], company: str, locations) -> dict:
    """Your saved answer to this exact question, else what your two saved facts prove, else blank."""
    country = work_auth.country_of(locations, US_STATES.values())
    named = work_auth.scope(question)
    saved = _stored(key) if key.startswith("ask:") else None
    val = saved or work_auth.answer(question, _stored("authorized_us"), _stored("sponsorship_future"), country)
    if named != "us" and named != "foreign" and (key == "auth_here" or country == "foreign"):
        key = None  # "the country of this job": true for one job only, so never remembered
    # "Are you authorized to work?" on a job whose country isn't known: show it under "Check these"
    sure = saved or named == "us" or country == "us"
    chosen = None
    if val:
        chosen = work_auth.pick(val, options) if work_auth.yes_no(val) else pick_option(val, options)
    return {"answer": chosen, "key": key, "confidence": 0.97 if chosen else 0,
            "source": ("memory" if sure else "fuzzy") if chosen else "unknown", "sensitive": True}


def _citizenship(key: str) -> str | None:
    """"Are you a US citizen?" and "a US citizen, permanent resident or refugee?" have different answers."""
    with db.conn() as c:
        rows = {r["key"]: r for r in c.execute("SELECT key, question, answer FROM answers WHERE key IN ('citizenship','us_person')")
                if not misread(r["key"], r["question"])}
    own = rows.get("citizenship")
    # older versions saved both wordings under `citizenship`
    asked_wide = bool(own and US_PERSON.search(own["question"].lower()))
    if key == "us_person":
        if rows.get("us_person"):
            return rows["us_person"]["answer"]
        return own["answer"] if own and (asked_wide or work_auth.yes_no(own["answer"]) == "Yes") else None
    if own and not (asked_wide and work_auth.yes_no(own["answer"]) == "Yes"):
        return own["answer"]
    return "No" if work_auth.yes_no((rows.get("us_person") or {"answer": ""})["answer"]) == "No" else None


def _stored(key: str) -> str | None:
    with db.conn() as c:
        r = c.execute("SELECT question, answer FROM answers WHERE key=?", (key,)).fetchone()
    return r["answer"] if r and r["answer"] not in (None, "") and not misread(key, r["question"]) else None


FILLER = set("a an the of in with for to and or your you do does did have has had are is was were please what which how many much "
             "any at on by my i we our this that be can will would us if enter provide select list".split())


def _same_subject(a: str, b: str) -> bool:
    """Similar wording isn't enough: "years of Python" and "years of Java" differ in the one word that matters."""
    x, y = (set(normalize(t).split()) - FILLER for t in (a, b))
    if x - y and y - x:
        return False
    return x == y or not (re.search(r"\byears?\b|\bhow (many|much|long)\b|\bexperience\b|\bproficien", f"{a} {b}", re.I))


def _fuzzy_stored(question: str) -> tuple[str | None, float]:
    with db.conn() as c:
        rows = c.execute("SELECT key, question, answer FROM answers WHERE answer IS NOT NULL "
                         "AND key NOT LIKE 'essay:%' AND key NOT LIKE 'ask%' AND sensitive=0").fetchall()
    if not rows:
        return None, 0
    choices = {r["key"]: normalize(r["question"]) for r in rows}
    hit = process.extractOne(normalize(question), choices, scorer=fuzz.token_set_ratio)
    words = len(normalize(question).split())
    if words == 1:  # "Status", "Date": a subset of any long question, so whole-string only
        hit = process.extractOne(normalize(question), choices, scorer=fuzz.ratio)
    elif words == 2:  # "SAT Score" may match "SAT or ACT Score", never a long question that merely contains it
        short = {k: q for k, q in choices.items() if len(q.split()) <= 5}
        hit = process.extractOne(normalize(question), short, scorer=fuzz.token_set_ratio) if short else None
    if hit and hit[1] >= 90 and _same_subject(question, hit[0]):
        ans = next(r["answer"] for r in rows if r["key"] == hit[2])
        return ans, hit[1] / 100
    return None, 0


# Never "the closest": Example Bay University != Example State University,
# Computer Science != Computer Engineering.
US_STATES = dict(zip(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND "
    "OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split(),
    ["Alabama", "Alaska", "Arizona", "Arkansas", "California", "Colorado", "Connecticut", "Delaware",
     "District of Columbia", "Florida", "Georgia", "Hawaii", "Idaho", "Illinois", "Indiana", "Iowa", "Kansas",
     "Kentucky", "Louisiana", "Maine", "Maryland", "Massachusetts", "Michigan", "Minnesota", "Mississippi",
     "Missouri", "Montana", "Nebraska", "Nevada", "New Hampshire", "New Jersey", "New Mexico", "New York",
     "North Carolina", "North Dakota", "Ohio", "Oklahoma", "Oregon", "Pennsylvania", "Rhode Island",
     "South Carolina", "South Dakota", "Tennessee", "Texas", "Utah", "Vermont", "Virginia", "Washington",
     "West Virginia", "Wisconsin", "Wyoming"]))
STRICT = {"school", "major", "major2"}
NO_OTHER = {"major", "major2"}  # "Other" says nothing about what you study: list your first major instead


NEGATION = re.compile(r"\b(no|not|don'?t|do not|none|never|decline|prefer not)\b", re.I)
OPT_OUT = re.compile(r"\b(decline|(do not|don'?t|not) (wish|want|care) to|prefer not|choose not|rather not)\b", re.I)
SYNONYMS = {"man": "male", "woman": "female", "male": "man", "female": "woman"}


def parts(value: str) -> list[str]:
    """The pieces of a combined answer: "Computer Science + Mathematics" -> both majors."""
    return [p.strip() for p in re.split(r"\s*(?:\+|/|&|\band\b)\s*", value) if p.strip()]
# The whole option must be the escape hatch: "Other (please specify)" yes, "Other Cast, Bihar, India" (a city) no.
OTHER = re.compile(r"^\s*(others?|not listed|none of the above|my (school|university) is not listed|n/?a)\s*([-:(/].*)?$",
                   re.I)


# Degree levels, most specific first: fuzzy matching alone maps "Bachelor of Science" to the MBA option.
DEGREE_LEVELS = [("mba", r"\bm\.?b\.?a\b|business administration"), ("phd", r"\bph\.?\s?d|doctor of philosophy|doctoral"),
                 ("md", r"\bm\.?d\.?\b|doctor of medicine"), ("jd", r"\bj\.?d\.?\b|juris doctor"),
                 ("master", r"\bmaster'?s?\b|\bm\.?\s?[sa]\.?\b|\bmeng\b"),
                 ("bachelor", r"\bbachelor'?s?\b|\bb\.?\s?[sa]\.?\b|\bbeng\b|undergrad"), ("associate", r"\bassociate'?s?\b")]


def degree_level(text: str) -> str | None:
    return next((lvl for lvl, rx in DEGREE_LEVELS if re.search(rx, text, re.I)), None)


def other_option(options: list[str]) -> str | None:
    """The form's escape hatch for answers missing from its list."""
    return next((o for o in options if OTHER.match(o)), None)


def pick_option(answer: str, options: list[str], strict: bool = False) -> str | None:
    """Map a remembered answer onto the dropdown/radio options a form offers."""
    if not options:
        return answer
    a = answer.strip().lower()
    for o in options:
        if o.strip().lower() == a:
            return o
    # "United States" is the country, not "United States Minor Outlying Islands" (Workday lists both)
    if a in ("united states", "united states of america", "usa", "us", "u.s.", "u.s.a."):
        hit = next((o for o in options if re.match(r"^\s*(united states of america|united states|usa|u\.?s\.?a?\.?)\b(?!\s+minor)",
                                                     o, re.I)), None)
        if hit:
            return hit
    # "CA" -> "California": a two-letter state code never fuzzy-matches a long option.
    full = US_STATES.get(answer.strip().upper())
    if full:
        return next((o for o in options if o.strip().lower() in (full.lower(), f"{full.lower()} ({a})")
                     or re.match(rf"^{full}\b", o.strip(), re.I)), None) or next(
            (o for o in options if o.strip().upper() == answer.strip().upper()), None)
    if strict:  # exact, or the option is this answer plus a qualifier: "Computer Science (B.S.)"
        firsts = [(o, o.split("\n")[0].strip().lower()) for o in options]
        return next((o for o, f in firsts if f == a), None) or next(
            (o for o, f in firsts if f.startswith(a) and not f[len(a):len(a) + 1].isalnum()), None)
    yes = a in ("yes", "y", "true")
    no = a in ("no", "n", "false")
    if yes or no:
        for o in options:
            ol = o.lower()
            if (yes and ol.startswith("yes")) or (no and ol.startswith("no")):
                return o
        if yes:  # single-checkbox consents: "I agree", "I acknowledge", ...
            agree = re.compile(r"^\s*i (agree|acknowledge|understand|certify|consent|confirm|accept)\b", re.I)
            hit = next((o for o in options if agree.match(o)), None)
            if hit:
                return hit
    # Dates: never pick an option from another year ("May 2028" must not become "May - Aug 2027").
    year = re.search(r"\b(19|20)\d\d\b", answer)
    if year and any(re.search(r"\b(19|20)\d\d\b", o) for o in options):
        options = [o for o in options if year.group(0) in o]
        if not options:
            return None
        month = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", answer, re.I)
        in_month = [o for o in options if month and re.search(rf"\b{month.group(1)}", o, re.I)]
        options = in_month or options
        if len(options) == 1:
            return options[0]
    # Same meaning in other words: "Man" is "Male".
    for word, same in SYNONYMS.items():
        if a == word:
            hit = next((o for o in options if o.strip().lower() == same), None)
            if hit:
                return hit
    # Never flip a no into a yes: "No, I am not a veteran" must not become "I identify as ... protected veteran".
    # ...and never turn an answer into "I don't wish to answer" unless that was the answer
    if not OPT_OUT.search(answer) and any(not OPT_OUT.search(o) for o in options):
        options = [o for o in options if not OPT_OUT.search(o)]
    negated = [o for o in options if NEGATION.search(o)]
    if NEGATION.search(answer) and negated:
        if len(negated) == 1:  # the only "no" there is
            return negated[0]
        options = negated
    elif not NEGATION.search(answer) and len(negated) < len(options):
        options = [o for o in options if o not in negated]
    # A general answer that fits several specific options ("Asian" -> East / South / Southeast Asian) is your call.
    if len([o for o in options if re.search(rf"\b{re.escape(a)}\b", o.lower())]) > 1:
        return None
    lvl = degree_level(answer)
    if lvl and any(degree_level(o) for o in options):
        same = [o for o in options if degree_level(o) == lvl]
        return process.extractOne(answer, same, scorer=fuzz.WRatio)[0] if same else None
    hit = process.extractOne(answer, options, scorer=fuzz.WRatio)
    return hit[0] if hit and hit[1] >= 75 else None


HOW_HEARD_PREF = [r"job board", r"internet|online|web", r"job (site|search)", r"company (web)?site|career (site|page)",
                  r"^\s*other\b"]
EDU_STATUS = re.compile(r"(education(al)? |degree |enrollment |academic |school |student )?status", re.I)
GPA_MIN = re.compile(r"\b(gpa|grade point average)\b.{0,40}?\b([1-4]\.\d{1,2})\b|\b([1-4]\.\d{1,2})\b.{0,20}\b(gpa|grade point average)\b", re.I)


def _special(question: str, options: list[str], grad: str | None) -> str | None:
    """Questions answered from your profile by reasoning, not lookup: an education 'Status' list,
    'a minimum GPA of 3.0?'."""
    if not options:
        return None
    prof = profile_mod.load()
    edu = prof["education"]
    gy, gm = (grad or edu["graduation"]).split("-")
    terms = {normalize(t) for t in prof["preferences"].get("terms", [])}
    if normalize(question) in terms:  # a term checkbox ("Summer 2027") in a list of terms: one you want
        return next((o for o in options if normalize(o) == normalize(question)), None)
    if EDU_STATUS.fullmatch(normalize(question)):
        studying = (int(gy), int(gm)) > (datetime.now().year, datetime.now().month)
        rx = r"in progress|currently|enrolled|pursuing|attending|expected|student" if studying else r"graduated|completed"
        return next((o for o in options if re.search(rx, o, re.I)), None)
    m = GPA_MIN.search(question)
    if m and pick_option("Yes", options) and edu.get("gpa"):
        need = float(m.group(2) or m.group(3))
        return pick_option("Yes" if float(edu["gpa"]) >= need else "No", options)
    return None


def _per_company_default(base: str, company: str) -> str:
    """Never worked there / no referral, unless your resume or your connections say otherwise (then: ask)."""
    from . import matching
    ck = matching.company_key(company)
    p = profile_mod.load()
    if base == "worked_here_before":
        from . import history
        hist = " ".join(str(v) for v in (p.get("resume") or {}).values()).lower()
        try:
            past = {matching.company_key(j.get("company", "")) for j in history.experience()}
        except Exception:  # noqa: BLE001  (no resume yet)
            past = set()
        return "" if ck in past or ck in hist else "No"
    if base == "referral":
        for c in p["preferences"].get("connections", []):
            if matching.company_key(c["company"]) == ck and re.search(r"referr", c.get("why", ""), re.I):
                return ""  # someone there referred you: you name them
        return "No"
    return ""


def resolve(question: str, options: list[str] | None = None, company: str = "",
            precise_address: bool = False, two_majors: bool = False, grad: str | None = None,
            locations=None) -> dict:
    """Returns {answer, key, confidence, source}. answer None means: ask the user.
    two_majors: the form also has a second-major field, so this one gets only your first major.
    grad: the graduation date ("YYYY-MM") that fits this posting (grad_fit), when it isn't your default.
    locations: where the job is, for "authorized to work in this country?"."""
    options = options or []
    key, sensitive = canonical_key(question)
    if work_auth.is_topic(question) and key != "visa_status":
        return _work_auth(question, key or "", options, company, locations)
    asks_you = (key or "").startswith(("ask:", "ask_here:"))
    special = None if asks_you else _special(question, options, grad)
    if special:
        return {"answer": special, "key": None, "confidence": 0.95, "source": "profile"}
    if (key or "").startswith("ask_here:"):
        key = f"ask_here:{company.lower()}:{key.split(':', 1)[1]}" if company else None
        if not key:
            return {"answer": None, "key": None, "confidence": 0, "source": "unknown", "sensitive": sensitive}
    if key in PER_COMPANY and company:
        key = f"{key}:{company.lower()}"
    if key:
        base = key.split(":")[0]
        val = _citizenship(key) if key in ("citizenship", "us_person") else \
            _from_profile(base, precise_address, grad) or _stored(key)
        if not val and base in PER_COMPANY and company:
            val = _per_company_default(base, company)
        if val and base == "salary" and re.search(r"\b(annual|yearly|per year|a year|base salary)\b", question, re.I) \
                and re.fullmatch(r"\$?\d{1,3}(\.\d+)?", val.strip()):
            val = str(round(float(val.strip("$ ")) * 2080))  # your saved hourly rate, as a full-time year
        if base in ("graduation", "grad_year", "grad_month") and options and pick_option("Yes", options):
            # "Is your expected graduation date between June 2027 and June 2028?"
            when = grad or profile_mod.load()["education"]["graduation"]
            if GRAD_BETWEEN.search(question) or GRAD_UNTIL.search(question) or GRAD_FROM.search(question):
                fits = grad_fit(question, {"education": {"graduation": when}}) is not None
                return {"answer": pick_option("Yes" if fits else "No", options), "key": key,
                        "confidence": 0.95, "source": "memory"}
        if val and base == "major" and two_majors:
            val = parts(val)[0]
        if val:
            chosen = pick_option(val, options, strict=base in STRICT)
            if not chosen and base == "major" and options and len(parts(val)) > 1:
                chosen = pick_option(parts(val)[0], options, strict=True)  # one-choice list: your first major
                if chosen:
                    return {"answer": chosen, "key": key, "confidence": 0.95, "source": "memory",
                            "note": f"'{val}' isn't in their list, so your first major '{chosen}' was picked"}
            if not chosen and options and base == "location":  # an education block's country list
                chosen = pick_option(profile_mod.load()["addresses"]["default"]["country"], options)
            if not chosen and options and base == "how_heard":  # their list rarely has your exact words
                chosen = next((o for rx in HOW_HEARD_PREF for o in options if re.search(rx, o, re.I)), None)
            if chosen:
                return {"answer": chosen, "key": key, "confidence": 0.97, "source": "memory"}
            other = other_option(options) if base in STRICT and base not in NO_OTHER else None
            if other:
                return {"answer": other, "key": key, "confidence": 0.9, "source": "memory",
                        "note": f"'{val}' isn't in their list, so '{other}' was picked"}
    else:
        val, conf = _fuzzy_stored(question)
        if val:
            chosen = pick_option(val, options)
            if chosen:
                return {"answer": chosen, "key": None, "confidence": conf, "source": "fuzzy"}
    return {"answer": None, "key": key or f"q:{normalize(question)[:120]}", "confidence": 0,
            "source": "unknown", "sensitive": sensitive}


def remember(key: str, question: str, answer: str, sensitive: bool = False) -> None:
    with db.conn() as c:
        c.execute(
            "INSERT INTO answers(key,question,answer,sensitive,updated_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET answer=excluded.answer, question=excluded.question, "
            "updated_at=excluded.updated_at",
            (key, question, answer, int(sensitive), db.now()),
        )


def essay_key(company: str, question: str) -> str:
    return f"essay:{company.lower()}:{normalize(question)[:120]}"


def essay_answer(company: str, question: str) -> str | None:
    return _stored(essay_key(company, question))


def saved_essay(company: str, question: str, min_score: float = 88) -> str | None:
    """Your saved answer to this company's question, even when the page words it a little differently
    ('... Please limit your response to 500 words.'). Only this company's answers: another company's
    'why us' must never be reused. None when nothing close is saved."""
    from rapidfuzz import fuzz
    from . import matching
    ck = matching.company_key(company or "")
    q = normalize(question)
    if not ck or len(q) < 15:
        return None
    with db.conn() as c:
        rows = c.execute("SELECT key, question, answer FROM answers WHERE key LIKE 'essay:%' AND answer <> ''").fetchall()
    best, best_s = None, 0.0
    for r in rows:
        if matching.company_key(r["key"].split(":", 2)[1]) != ck:
            continue
        sq = normalize(r["question"])
        if len(sq) < 15:
            continue
        sc = fuzz.token_set_ratio(q, sq)
        if sc > best_s:
            best, best_s = r["answer"], sc
    return best if best_s >= min_score else None


def all_answers() -> list[dict]:
    with db.conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM answers ORDER BY updated_at DESC")]


def seed_questions() -> list[tuple[str, str, list[str]]]:
    """Questions asked on almost every US application. Answer these once on day one."""
    return [
        ("authorized_us", "Are you legally authorized to work in the United States?", ["Yes", "No"]),
        ("sponsorship_future", "Will you now or in the future require visa sponsorship (e.g. H-1B)?", ["Yes", "No"]),
        ("veteran_status", "Protected veteran status",
         ["I am not a protected veteran", "I identify as one or more of the classifications of protected veteran", "I don't wish to answer"]),
        ("disability_status", "Disability status",
         ["No, I don't have a disability", "Yes, I have a disability (or previously had a disability)", "I don't wish to answer"]),
        ("gender", "Gender", ["Male", "Female", "Non-binary", "Decline to self-identify"]),
        ("hispanic", "Are you Hispanic/Latino?", ["Yes", "No", "Decline to self-identify"]),
        ("race", "Race/Ethnicity", ["Asian", "Black or African American", "White", "Two or more races", "Decline to self-identify"]),
        ("how_heard", "How did you hear about this position?", ["Job board", "Company website", "LinkedIn", "Handshake", "University"]),
        ("start_date", "When can you start a Summer 2027 internship?", []),
        ("relocate", "Are you willing to relocate for the internship?", ["Yes", "No"]),
        ("onsite", "Are you able to work on-site / hybrid?", ["Yes", "No"]),
        ("age_18", "Are you at least 18 years old?", ["Yes", "No"]),
        ("salary", "Expected hourly pay / salary (leave 'Open' to avoid anchoring)", []),
        ("background_check", "Are you willing to undergo a background check?", ["Yes", "No"]),
        ("pronouns", "Pronouns (optional)", []),
        ("intern_season", "Which internship season are you applying for?", ["Summer 2027", "Fall 2027", "Spring 2027"]),
    ]


# ---------- "what is this question asking?" ----------
QUESTION_HINTS = [  # (pattern on the label, explanation). {company} / {title} are filled in.
    (r"work ?at ?a ?start ?up",
     "Your profile link on Y Combinator's job board, Work at a Startup (workatastartup.com). {company} is likely a "
     "YC company, so they look candidates up there. If you have one, paste its URL; if not, it's usually optional: "
     "leave it blank, or make one in ~10 minutes (it reuses your resume) and paste the link."),
    (r"role (you('| a)re )?applying|position (you('| a)re )?applying|which (role|position)",
     "The job you're applying for. Answer with the posting's title: \"{title}\"."),
    (r"how did you (hear|find|learn)|where did you (hear|find)|source",
     "Where you found the job. Pick the true one (e.g. LinkedIn, Handshake, Google, the company site, a friend)."),
    (r"refer",
     "If someone at {company} referred you, their name; otherwise leave it blank or write \"N/A\"."),
    (r"portfolio|personal (web)?site|website",
     "A link that shows your work: your GitHub (github.com/...) or a personal site. GitHub is fine for engineering roles."),
    (r"salary|compensation|pay expectation|hourly rate",
     "Your expected pay. For internships, a range is safest, e.g. the posting's listed range, or \"Open / flexible\"."),
    (r"start date|available to start|availability|when can you start",
     "The earliest date you could begin. For a summer internship, the week after your spring semester ends."),
    (r"notice period", "How long before you could start after accepting. As a student: \"Available after the semester\"."),
    (r"pronoun", "Optional: the pronouns you use (e.g. he/him). You can skip it."),
    (r"cover letter", "A short letter on why {company} and this role. Optional unless marked required."),
    (r"anything else|additional information|is there anything",
     "Optional free space. A one-line note on why {company} specifically, or leave blank."),
    (r"years of (professional )?experience", "Full-time years. As a student, internships count only if they ask; otherwise 0-1."),
]


def explain_question(label: str, help_text: str, company: str, title: str) -> str | None:
    """A fixed plain-English explanation for common vague questions, or None."""
    low = (label or "").lower()
    for pat, text in QUESTION_HINTS:
        if re.search(pat, low):
            return text.format(company=company or "the company", title=title or "the role")
    return None


def label_key(label: str) -> str:
    return normalize(re.sub(r"[*✱]+\s*$", "", label or "").strip())


def repeated_labels(fields):
    from collections import Counter
    counts = Counter(label_key(f.get("label", "")) for f in fields)
    return {k for k, n in counts.items() if n > 1} | {
        label_key(f["label"]) for f in fields if f.get("repeated")}
