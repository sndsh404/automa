"""Match scoring + the app's own learning model (no LLM, runs free on every job).

score = 100 * sigmoid(w . features). Weights start hand-tuned and are updated online:
  - swipe right / left on the phone       -> small reward / penalty
  - interview / offer / rejection outcomes -> large reward / penalty  (the "reward when we land it")
So over time the ranking learns what you actually want and what actually converts.
"""
import functools
import json
import math
import re
import time

import docx

from . import answers, db, github, profile as profile_mod

# fixed by you, never learned from swipes: crowded postings always sink
FIXED = {"crowded", "screen_miss", "screen_ok", "early_career"}
DISPLAY_ONLY = {"warm", "upperclass_only", "upperclass_preferred", "later_grad", "tier", "priority", "pref_rank",
                "applicants", "est_applicants", "applicants_known", "age_days", "startup"}  # card labels, never scored or learned
INITIAL_WEIGHTS = {
    "bias": -5.2,
    "role_fit": 3.0,       # what the title says the job is (ML / research / SWE / neuro ...)
    "term_fit": 1.2,
    "skills": 1.5,
    "interest": 0.8,
    "neuro_title": 1.8,    # neuro/BCI in the title itself
    "neuro_company": 0.7,  # neuro/BCI only in the description/company boilerplate
    "category": 0.6,
    "underclass": 1.2,
    "location": 0.2,       # location barely counts: a strong match anywhere beats a weak one nearby
    "fresh": 0.5,
    "research": 0.6,
    "sponsor_risk": -1.2,
    "low_competition": 1.5,  # startups / postings off the big lists: fewer applicants, better odds
    "screen_miss": -4.0,   # the recruiter check says a hard requirement is missing (MS/PhD, a domain) or the role is vague
    "screen_ok": 0.8,      # the recruiter check would shortlist you
    "crowded": -3.0,       # big names, catch-all postings, 75+ LinkedIn applicants: you want no-to-low competition
    "local": 0.3,          # Bay Area: a small nudge only (it is also the most crowded market)
    "connection": 2.0,     # a company with a direct line from your school (profile preferences.connections)
    "near_school": 0.3,    # minutes from you (profile preferences.near_school): a small nudge only
    "pref": 1.5,           # how high the role sits on your list (biosignal > audio/DSP > medtech > imaging > neuro > ...)
    "early_career": 1.0,   # run by an early-career / university-recruiting team: students compete only with students
}
# A posting from a formal early-career program (Sierra's "Early Career" department, "University Recruiting"):
# a recruiting team reads it against other students, not against engineers with years of experience.
EARLY_CAREER = re.compile(r"\b(early[- ]careers?|early[- ]talent|emerging talent|university (?:recruiting|recruitment|"
                          r"programs?|relations|talent|hiring)|campus (?:recruiting|recruitment|hiring|programs?))\b", re.I)
# Commutable from you: small local companies favor candidates who can be on site.
@functools.lru_cache(maxsize=4)
def _near_re(cities: tuple[str, ...]) -> re.Pattern | None:
    return re.compile(r"\b(" + "|".join(re.escape(c) for c in cities) + r")\b", re.I) if cities else None


def near_school(locs: str, prof: dict) -> bool:
    rx = _near_re(tuple(c.strip().lower() for c in prof.get("preferences", {}).get("near_school", []) if c.strip()))
    return bool(rx and rx.search(locs))
BAY_AREA = re.compile(r"\b(bay area|san francisco|south san francisco|san jose|oakland|berkeley|fremont|palo alto|"
                      r"mountain view|sunnyvale|santa clara|menlo park|redwood city|cupertino|milpitas|hayward|"
                      r"san mateo|foster city|emeryville|pleasanton|newark|union city|san ramon|walnut creek|"
                      r"burlingame|san bruno|los gatos|campbell|livermore|daly city|alameda|san carlos|"
                      r"san leandro|dublin, ca|richmond, ca|concord, ca)\b", re.I)
STARTUP = re.compile(r"\b(start-?up|seed[- ]stage|pre-seed|series [abc]\b|early[- ]stage|founding (team|engineer)|"
                     r"small team|y ?combinator|\byc\b|venture[- ]backed)", re.I)
BIG_LISTS = {"simplify", "linkedin", "zapply", "google", "handshake"}  # where most intern applicants find postings
# Household names draw thousands of applicants per intern role no matter where they're posted.
BIG_NAMES = re.compile(r"^(google|alphabet|deepmind|meta|amazon|aws|apple|microsoft|nvidia|netflix|tesla|openai|anthropic|"
                       r"ibm|intel|salesforce|adobe|oracle|uber|lyft|airbnb|stripe|intuit|two sigma|jane street|citadel|"
                       r"hudson river trading|d\. ?e\. shaw|bytedance|tiktok|spacex|palantir|databricks|snowflake|"
                       r"jpmorgan|jp morgan|goldman sachs|morgan stanley|general motors|gm\b|ford|boeing|lockheed|"
                       r"samsung|hp\b|hewlett|dell|cisco|qualcomm|amd\b|advanced micro devices|globalfoundries|"
                       r"boston scientific|medtronic|abbott|johnson ?& ?johnson|visa|mastercard|paypal|capital one|"
                       r"linkedin|snap|pinterest|sony|walmart|disney|verizon|at&t|accenture|deloitte|"
                       r"general electric|ge\b|honeywell|siemens|philips|astrazeneca|pfizer|mcdonald|atlassian|biogen|genentech|amgen|gilead|regeneron|merck|novartis|roche|sanofi|eli lilly|bristol[- ]myers|gsk|bayer|northrop|raytheon|rtx\b|general dynamics|l3harris|western digital|sallie mae)\b", re.I)

HARD_EXCLUDE = re.compile(
    r"\b(u\.?s\.? citizenship (is )?required|security clearance|ts/sci|secret clearance|"
    r"phd|ph\.d|doctoral|postdoc\w*|master'?s|mba|senior|staff|principal|manager|director|"
    # "Data Science R&D Graduate Intern" (Highmark): for grad students. "Undergraduate" has no \b before "graduate".
    r"graduate (intern(ship)?|students?|research (intern|assistant)))\b", re.I)
# Business-function internships: an "AI" in the title ("Partnerships Intern - Healthcare AI") doesn't make them yours
BUSINESS_ROLE = re.compile(r"\b(partnerships?|business development|bizdev|sales|marketing|go[- ]to[- ]market|gtm|"
                           r"account (executive|manager)|investor relations|recruit\w*|legal|accounting)\b", re.I)
NEURO = re.compile(r"\b(neuro\w*|brain|bci|eeg|ecog|neural interface|cognitive (?:neuro)?scien\w+|cortex|spiking|spike sorting|"
                   r"computational neuroscience|electrophysiolog\w*|fmri|brain[- ]computer|neural decoding|"
                   r"neuromorphic)\b", re.I)
# Mind words that only mean the job is about the mind when they're in the TITLE: in descriptions they're
# benefits boilerplate ("mental health coverage", "psychological safety").
MIND_TITLE = re.compile(r"\b(cognition|cognitive|psycholog\w*|psychiatr\w*|mental health|behavioral science)\b", re.I)
WEAK_NEURO = {"brain", "cortex"}  # "the brain of our drones", "Arm Cortex-M": figures of speech / chip names


def neuro_in_text(text: str) -> bool:
    """The description is about neuro work: a specific term (neuro-, BCI, EEG ...), or 'brain' more than once."""
    hits = [m.group(0).lower() for m in NEURO.finditer(text)]
    return any(h not in WEAK_NEURO for h in hits) or len(hits) >= 2


# ---------- not for an F-1 student ----------
# "Visa holders are not eligible" (NIH / NSF programs), "U.S. citizens or permanent residents", ITAR "U.S. person"
CITIZEN_ONLY = re.compile(
    r"u\.?s\.? citizens? (only|required)|must be a u\.?s\.? citizen|permanent residents? only|"
    r"\bitar\b|u\.?s\.? persons?\b[^.]{0,30}\b(only|required|status)|must (be|qualify as) a u\.?s\.? person|"
    r"visa holders? (are )?(not |in)eligible|(not |in)eligible[^.]{0,40}\b(visa|international students?)|"
    r"international students? (are )?(not |in)eligible|"
    # "Individuals with temporary visas such as E, F-1 (including those with OPT or CPT) ... are not eligible for hire"
    r"\bf-?1\b[^.]{0,250}?\b(are |is )?(not |in)eligible|\b(temporary|nonimmigrant) visas?[^.]{0,250}?\b(not |in)eligible|"
    r"(including|even) (those )?(with|on) (opt|cpt)\b[^.]{0,200}?\b(not |in)eligible|"
    r"(not |in)eligible[^.]{0,80}\bf-?1\b|"
    r"(must|need to|required to) be (a )?(u\.?s\.? )?citizens?,? (nationals?,? )?(or|and) (a )?(lawful )?permanent resident|"
    r"(only|open to|available to|restricted to|limited to) (u\.?s\.? )?citizens?,? (nationals?,? )?(or|and) (lawful )?permanent|"
    r"eligib\w*[^.]{0,60}\bcitizens?,? (nationals?,? )?(or|and) (lawful )?permanent residents?|"
    r"(citizenship|green card) (is )?required", re.I)

CITIZEN_HINTS = ("citizen", "visa", "itar", "person", "international", "green card", "permanent resident")

# ---------- psych-only / bio / surgical roles: not CS + neuro ----------
COMP_TITLE = re.compile(r"\b(machine learning|ml|ai|artificial intelligence|deep learning|software|swe|computational|"
                        r"computer|data|algorithm\w*|signal processing|neural decoding|neuroengineer\w*|bci|"
                        r"brain[- ]computer|developer|programm\w*|backend|full[- ]?stack|robotics|vision|llm|nlp)\b", re.I)
BIO_TITLE = re.compile(r"\b(surg\w*|in[- ]vivo|wet[- ]lab|biolog\w*|biochem\w*|molecular|cell\w*|histolog\w*|"
                       r"clinical|patient|nurs\w*|pharmac\w*|toxicolog\w*|physiolog\w*|child development|animal|"
                       r"veterinar\w*|immunolog\w*|genetic\w*|genomic\w*|chemist\w*|biomedical engineer\w*|"
                       r"behavioral health|counsel\w*|social work)\b", re.I)
BIO_DESC = re.compile(r"\b(in[- ]vivo|wet[- ]lab|rodents?|mice|animal (handling|surgery|models?|husbandry|care)|"
                      r"surgical|surgery|pipett\w*|cell culture|tissue (processing|sectioning|collection)|histolog\w*|"
                      r"immunohisto\w*|western blot\w*|\bpcr\b|dissection|perfusion|stereotax\w*|phlebotom\w*|"
                      r"patient (recruitment|care|interaction|intake)|recruit(ing)? (study )?participants|"
                      r"benchtop testing|bench testing|implant\w*)\b", re.I)
# "Current undergraduate in psychology, cognitive neuroscience, child development, or related field"
MAJOR_REQ = re.compile(r"\b(undergraduate|student|major\w*|degree|enrolled|pursuing|background)s?\b[^.]{0,30}?\b(in|of)\b"
                       r"([^.]{0,160})", re.I)
NON_CS_MAJORS = re.compile(r"psycholog|biolog|child development|nursing|pre-?med|chemistry|life science|"
                           r"biochem|kinesiology|public health|education|social work", re.I)
CS_MAJORS = re.compile(r"computer|software|engineering|mathemat|statistic|data science|physics|computational|"
                       r"electrical|informatics|machine learning", re.I)


def bio_heavy(title: str, desc: str) -> bool:
    """A lab / clinical / psych-only role (wet lab, surgery, patients, psych majors) rather than computing work."""
    # "Biomedical Engineering Intern, Signal Processing" is computing; plain "Biomedical Engineering Intern" is not
    if COMP_TITLE.search(title) and not re.search(r"\b(surg\w*|in[- ]vivo|wet[- ]lab)\b", title, re.I):
        return False
    if BIO_TITLE.search(title):
        return True
    if len({m.group(0).lower() for m in BIO_DESC.finditer(desc)}) >= 2:
        return True
    for m in MAJOR_REQ.finditer(desc):  # the majors it asks for are all non-CS
        span = m.group(3)
        if NON_CS_MAJORS.search(span) and not CS_MAJORS.search(span):
            return True
    return False


# ---------- your role preferences, in your order ----------
# 1-5 is your focus track: signal-processing and algorithm work at health, wearable, hearing / audio and
# medical-device companies, where intern postings draw about half the applicants of 'AI' / SWE titles.
# BCI / neurotech stays on the track but last of it: the hype makes it as crowded as generic SWE.
PREF_LABEL = {1: "Biosignal / health sensing", 2: "Audio / speech / DSP", 3: "Medical devices / health tech",
              4: "Medical imaging", 5: "BCI / neurotech", 6: "AI + physics / scientific computing", 7: "AI + math",
              8: "AI / ML", 9: "AI / ML engineering", 10: "Software engineering", 11: "Computer vision",
              12: "Data science", 13: "AI product", 14: "Other CS", 15: "Off your list",
              5.5: "ML on real-world signals / sensors"}
# right after your lanes: ML whose posting is about sensors, signals, audio, robotics perception or on-device AI.
# Few students have ML + signal processing + hardware, so these draw far fewer qualified applicants than generic AI.
SIGNALS_RANK = 5.5
P_SIGNALS_D = re.compile(r"\b(sensors?|sensor fusion|imu|accelerometers?|gyroscopes?|lidar|radar|time[- ]series|"
                         r"signal processing|dsp|on-device|edge (ai|ml|inference|devices?)|embedded|tinyml|"
                         r"microcontrollers?|robotics|perception|audio|speech|acoustic\w*|physiological|wearables?|"
                         r"biosignals?|kalman|spectr\w+)\b", re.I)
# the crowd: generic AI titles anyone with a RAG demo applies to
GENERIC_AI = re.compile(r"\b(llms?|large language models?|gen(erative)? ?ai|chatbots?|rag|agents?|agentic|"
                        r"prompt\w*|ai engineer\w*|applied ai|ai product|ai/ml engineer\w*|ai developer|"
                        r"ai (automation|operations|operator|solutions|implementation))\b", re.I)
FOCUS_LAST, OTHER, OFF = 5, 14, 15
NEURO_RANK = 5
# body signals: in a title these say the job is health sensing
P_BODY_T = re.compile(r"\b(biosignals?|bio-signals?|s?emg|electromyograph\w*|ecg|ekg|electrocardiogra\w*|ppg|eog|"
                      r"photoplethysmo\w*|physiological (signals?|sensing|data)|wearables?|biosens\w*|"
                      r"biomedical signals?|health sensing|sensing algorithms?|vital signs?|sleep|cardiac|"
                      r"heart rate|glucose|cgm)\b", re.I)
P_BODY_SIG = re.compile(r"\b(biosignals?|bio-signals?|s?emg|electromyograph\w*|ecg|ekg|electrocardiogra\w*|ppg|eog|"
                        r"photoplethysmo\w*|physiological (signals?|sensing|data)|wearables?|biosens\w*|"
                        r"biomedical signals?|heart rate( variability)?|hrv|spo2|vital signs?|sleep staging|"
                        r"continuous glucose|cgm)\b", re.I)
P_DSP = re.compile(r"\b(dsp|digital signal processing|signal processing)\b", re.I)
P_AUDIO = re.compile(r"\b(audio|acoustic\w*|(?<!free )speech|hearing|cochlear|hearables?|microphones?|loudspeakers?|"
                     r"psychoacoustic\w*|beamform\w*|noise (cancell?ation|suppression|reduction)|echo cancell?ation)\b",
                     re.I)
P_ALGO = re.compile(r"\balgorithms?\b", re.I)
# medical imaging: 'imaging' alone is also chip inspection (KLA), so it needs a medical posting
P_IMG_MED = re.compile(r"\b(medical imag\w*|mri|computed tomography|ct (imaging|reconstruction|scans?)|x-?ray|"
                       r"ultrasound|radiolog\w*|patholog\w*|tomograph\w*|mammograph\w*|dicom|pet[/-]ct)\b", re.I)
P_IMAGING = re.compile(r"\b(imaging|image reconstruction|image processing)\b", re.I)
# Hardware-only titles ("Electrical Engineering Co-op - FPGA and Audio Research") aren't your focus track
HW_ONLY = re.compile(r"\b(electrical|fpga|hardware|mechanical|rf|analog|pcb|asic)\b", re.I)
P_HEALTH_T = re.compile(r"\b(health\w*|medical|medicine|medtech|med-tech|biomedical|clinical|radiolog\w*|"
                        r"radiotherap\w*|oncolog\w*|diagnostic\w*|surgical robot\w*|life sciences?|drug discovery|"
                        r"biotech\w*|genomic\w*|patients?)\b", re.I)
# "health" alone is benefits boilerplate in descriptions; these say the product is medical
P_HEALTH_D = re.compile(r"\b(medical devices?|fda|clinical (trials?|data|workflows?|decision|care|teams?)|patients?|"
                        r"hospitals?|healthcare|physicians?|clinicians?|radiolog\w*|radiotherap\w*|diagnos\w*|"
                        r"electronic health records?|ehr|medical imaging|digital health|surgeons?)\b", re.I)
# not bare "accelerator" (AI chips) or "plasma" (semiconductor etch)
P_PHYS_X = re.compile(r"\b(particle physics|nuclear|fusion energy|plasma physics|astro\w*|cosmolog\w*|"
                      r"particle accelerators?|accelerator physics|"
                      r"particle detectors?|radiation (detect\w*|transport)|computational physics|scientific computing|"
                      r"computational science|monte carlo|physics[- ]informed|numerical simulation)\b", re.I)


def _distinct(rx: re.Pattern, text: str) -> int:
    return len({m.group(0).lower() for m in rx.finditer(text)})
P_AI = re.compile(r"\b(ai|a\.i\.|artificial intelligence|llms?|large language models?|generative|genai|deep learning|"
                  r"neural networks?|foundation models?|nlp|reinforcement learning|agentic)\b", re.I)
P_ML = re.compile(r"\b(machine learning|ml|statistical (learning|model\w*)|predictive model\w*)\b", re.I)
P_RESEARCH = re.compile(r"\b(research\w*|scientist|applied scien\w*|inference|kernels?|evals?|evaluation|"
                        r"benchmark\w*|mts|member of technical staff)\b", re.I)
P_COMP = re.compile(r"\b(computational|software|programming|python|matlab|c\+\+|algorithms?|signal processing|coding|"
                    r"computer science|neural decoding|neuroengineer\w*|bci|brain[- ]computer|simulation|"
                    r"data (pipelines?|engineering))\b", re.I)
P_ENG = re.compile(r"\b(engineer\w*|mlops|infrastructure|platform|developer|systems|inference|deployment)\b", re.I)
P_PRODUCT = re.compile(r"\b(product (manag\w*|develop\w*|owner|analyst)|\bapm\b|\bpm\b)\b", re.I)
P_SWE = re.compile(r"\b(software|swe|sde|back-?end|front-?end|full[- ]?stack|developer|web|mobile|ios|android|"
                   r"application engineer\w*|devtools?)\b", re.I)
P_DATA = re.compile(r"\b(data scien\w*|analytics|data analy\w*|data engineer\w*|business intelligence)\b", re.I)
P_MATH = re.compile(r"\b(math\w*|numerical|optimization|operations research|quant\w*|statistic\w*|cryptograph\w*)\b", re.I)
P_PHYS = re.compile(r"\b(physics|physical sciences?|quantum)\b", re.I)
P_CV = re.compile(r"\b(computer vision|vision|perception|imaging|image processing|3d reconstruction|slam)\b", re.I)
P_OTHER = re.compile(r"\b(robotics|embedded|firmware|security|cyber\w*|cloud|devops|infrastructure|platform|systems|"
                     r"network\w*|computer|computing|technolog\w*|research|engineer\w*|it|stem|instructor|teaching|"
                     r"tutor\w*|educator|automation|autonomy|hardware)\b", re.I)


def pref_rank(title: str, desc: str, neuro_t: bool, neuro_d: bool, bio: bool) -> int:
    """Where this role sits on your list (1 = biosignal / health sensing ... 14 = other CS, 15 = not on it)."""
    rank = _pref_rank(title, desc, neuro_t, neuro_d, bio)
    # "IT Intern, AI and Operations", "SG&A AI Implementation", "Electrical Design Automation - AI": the AI is a side note
    if rank < OTHER and (ROLE_WEAK.search(title) or re.search(r"\b(sg&a|implementation|operations)\b", title, re.I)) \
            and not re.search(r"\b(software|machine learning|ml|research|scien\w*|signal processing|dsp|algorithm\w*|"
                              r"speech (recognition|processing|synthesis)|audio|imaging|data scien\w*)\b", title, re.I):
        return OTHER
    if rank <= 7 and rank != NEURO_RANK and HW_ONLY.search(title) and \
            not re.search(r"\b(software|machine learning|ml|ai|data|algorithm\w*|computational|signal processing|dsp)\b",
                          title, re.I):
        return OTHER
    return rank


def _pref_rank(title: str, desc: str, neuro_t: bool, neuro_d: bool, bio: bool) -> int:
    t, d = title, desc
    # brain / mind in the title: BCI / neurotech, if there is computing in it
    if neuro_t and not bio:
        if P_AI.search(t) or P_ML.search(t) or P_COMP.search(t) or P_SWE.search(t) or P_AI.search(d) \
                or P_ML.search(d) or P_COMP.search(d):
            return NEURO_RANK
        return OFF  # neuro / psych without computing in it
    ai, ml = P_AI.search(t), P_ML.search(t)
    computing_t = ai or ml or P_COMP.search(t) or P_SWE.search(t) or P_DATA.search(t) or P_RESEARCH.search(t) \
        or P_ENG.search(t) or P_ALGO.search(t)
    ai_d = P_AI.search(d) or P_ML.search(d)
    computing = computing_t or ai_d or P_COMP.search(d)
    # a technical title that can point at any lane once the posting says what the signals are
    tech_t = ai or ml or P_SWE.search(t) or P_RESEARCH.search(t) or P_ALGO.search(t) or P_DSP.search(t)
    # 1: body signals and health sensing (EMG / ECG / PPG / wearables / sleep)
    if P_BODY_T.search(t) and computing:
        return 1
    # "wearables" alone is AR / VR glasses: the posting must name a body signal too
    body = {m.group(0).lower() for m in P_BODY_SIG.finditer(d)}
    if tech_t and len(body) >= 2 and any(not w.startswith("wearable") for w in body):
        return 1
    # 2: audio / speech / hearing, and signal processing
    if P_AUDIO.search(t) and computing:
        return 2
    if P_DSP.search(t) and computing and not neuro_d:  # "Signal Processing Intern" at Neuralink is BCI (5)
        return 2
    if tech_t and _distinct(P_AUDIO, d) >= 3:
        return 2
    # "Diagnostics & Calibration" at a chip company: a title word that is only 'diagnostic' needs a medical posting
    health_t = {m.group(0).lower() for m in P_HEALTH_T.finditer(t)}
    if health_t and all(w.startswith("diagnostic") for w in health_t) and _distinct(P_HEALTH_D, d) < 2:
        health_t = set()
    health_d = _distinct(P_HEALTH_D, d)
    # 4: medical imaging (before 3, which every medical title would also match)
    if (P_IMG_MED.search(t) or (P_IMAGING.search(t) and (health_t or health_d >= 2))) \
            and (computing or re.search(r"\b(reconstruction|image (analysis|processing))\b", t, re.I)):
        return 4
    if (ai or ml or P_CV.search(t) or P_RESEARCH.search(t) or P_ALGO.search(t)) and _distinct(P_IMG_MED, d) >= 2 \
            and health_d >= 2:
        return 4
    # 3: medical devices / health tech with computing in it
    if health_t and (ai or ml or P_COMP.search(t) or P_SWE.search(t) or P_DATA.search(t) or P_ALGO.search(t)
                     or P_RESEARCH.search(t) or (P_ENG.search(t) and ai_d)):
        return 3
    if (ai or ml or P_SWE.search(t) or P_DATA.search(t) or P_RESEARCH.search(t) or P_ALGO.search(t)) \
            and health_d >= 3:
        return 3
    # 5: a neuro company, from its description: computing roles there
    if neuro_d and not bio and (computing_t or P_COMP.search(d)):
        return NEURO_RANK
    # 6: physics / scientific computing
    phys_t = P_PHYS.search(t) or P_PHYS_X.search(t)
    if phys_t and (computing_t or ai_d or P_COMP.search(d)):
        return 6
    if (ai or ml or P_RESEARCH.search(t)) and _distinct(P_PHYS_X, d) >= 2:
        return 6
    # 7: math with computing in it
    if (ai or ml) and P_MATH.search(t):
        return 7
    if P_MATH.search(t) and (re.search(r"\b(computational|numerical|applied|scientific comput\w*|quant\w*)\b", t, re.I)
                             or ai_d):
        return 7
    # ML on real-world signals: an ML / CV / research title whose posting is about sensors, audio or robotics
    if (ai or ml or P_CV.search(t) or P_RESEARCH.search(t) or P_ALGO.search(t)) and not P_PRODUCT.search(t) \
            and not GENERIC_AI.search(t) and _distinct(P_SIGNALS_D, d) >= 3:
        return SIGNALS_RANK
    if P_PRODUCT.search(t) and (ai or ml):
        return 13
    if P_CV.search(t) and not (P_AI.search(t.replace("vision", "")) or ml):
        return 11
    if (ai or ml) and P_ENG.search(t) and not re.search(r"\bresearch\b", t, re.I):
        return 9
    if ai or ml:
        return 8
    if P_SWE.search(t):
        return 10
    if P_DATA.search(t):
        return 12
    if P_CV.search(t):
        return 11
    # "Research Intern", "Applied Science Intern", "Inference Engineering" at an AI company: AI / ML work
    ai_desc = len(P_AI.findall(d)) + len(P_ML.findall(d))
    if P_RESEARCH.search(t) and ai_desc >= 3:
        return 9 if P_ENG.search(t) and not re.search(r"\bresearch\b", t, re.I) else 8
    if P_OTHER.search(t) or P_MATH.search(t):
        return OTHER
    return OFF


# ---------- postings that aren't the employer's own (job-matching sites, other schools' boards) ----------
ATS_HOSTS = re.compile(r"greenhouse\.io|lever\.co|ashbyhq\.com|myworkdayjobs\.com|myworkdaysite\.com|workday\.com|"
                       r"smartrecruiters|icims\.com|jobvite|workable\.com|bamboohr|rippling|breezy\.hr|recruitee|"
                       r"jazzhr|applytojob|taleo|successfactors|oraclecloud|paylocity|ultipro|ukg\.|adp\.com|"
                       r"dayforce|gem\.com|eightfold|pinpointhq|teamtailor|personio|wellfound|workatastartup|"
                       r"ycombinator\.com|join\.com|zintellect\.com|usajobs\.gov|linkedin\.com/jobs|joinhandshake|"
                       r"hiring\.cafe|careers-page|jobs\.jobvite|hire\.withgoogle|recruiting\.paylocity|"
                       r"brassring|avature|phenompeople|csod\.com|governmentjobs|interviewexchange|myjobs\.adp", re.I)


def _host(url: str) -> str:
    m = re.match(r"https?://([^/?#]+)", url or "")
    return (m.group(1) if m else "").lower().removeprefix("www.")


def reposted(job: dict) -> bool:
    """A Google Jobs hit that only links to a reposting site (talents.vaia.com, jobmesh.io, bebee.com, another
    university's career board), not the company's own careers page or ATS."""
    if job["source"] != "google":
        return False
    url = job.get("url") or ""
    if ATS_HOSTS.search(url):
        return False
    host = re.sub(r"[^a-z0-9]", "", _host(url).rsplit(".", 1)[0])
    words = [w for w in re.findall(r"[a-z0-9]+", company_key(job.get("company", ""))) if len(w) >= 3]
    return not any(w in host for w in words)


def names_company(job: dict) -> bool:
    """The link itself mentions the company (host or path). A repost of a connection's job is still kept only
    when it does: interninsider.me/internships/figure/... listed under TetraMem is someone else's posting."""
    url = (job.get("url") or "").lower().split("?")[0]
    words = [w for w in re.findall(r"[a-z0-9]+", company_key(job.get("company", ""))) if len(w) >= 3]
    return any(w in re.sub(r"[^a-z0-9/]", "", url) for w in words)


@functools.lru_cache(maxsize=1)
def _flag_memory(stamp: int) -> tuple[frozenset, frozenset]:
    """(company, role) pairs and hosts you've flagged: they never come back, in any city or repost."""
    roles, hosts = set(), set(db.kv_get("blocked_hosts", []))
    with db.conn() as c:
        for r in c.execute("SELECT company, title FROM flags"):
            roles.add((company_key(r["company"]), role_key(r["title"])))
    return frozenset(roles), frozenset(hosts)


_flag_check = [0.0, 0]


def flag_memory() -> tuple[frozenset, frozenset]:
    # the version is read at most every 5 s (a database read per job made a full rescore 40% slower)
    if time.time() - _flag_check[0] > 5:
        _flag_check[:] = [time.time(), db.kv_get("flags_version", 0)]
    return _flag_memory(_flag_check[1])


# Grad-only postings ("currently enrolled in an M.S. or Ph.D.") whose titles don't say so.
GRAD_ONLY = re.compile(r"\b(enrolled|pursuing|candidates?|students?)\b[^.]{0,40}?(\bm\.?s\.?\b|\bmaster'?s\b|"
                       r"\bph\.?\s?d|\bgraduate (degree|program|student))|"
                       r"\b(current|during your|as a) (ph\.?\s?d|doctoral|master'?s)\b|"  # "Current PhD candidate"
                       # "Must be graduating with a Master's degree" (Expedia), "must be pursuing a PhD"
                       r"\bgraduating with (a |an )?(master'?s|m\.?s\.?|ph\.?\s?d\.?|doctoral)\b|"
                       # "Masters or Ph.D. student" (Boston Scientific), "PhD/MS candidates"
                       r"\b(master'?s|m\.?s\.?|ph\.?\s?d\.?)\s*(or|/|and)\s*(master'?s|m\.?s\.?|ph\.?\s?d\.?)\s*(students?|candidates?)\b|"
                       r"\bmust (be pursuing|be enrolled in|hold|have) (a |an )?(master'?s|ph\.?\s?d\.?|doctoral)\b|"
                       # "ideal for a PhD student in their 3rd year or above or a postdoctoral researcher"
                       r"\b(ideal for|open to|designed for|intended for|must be|for) (a |an |current |advanced )*"
                       r"(ph\.?\s?d\.?|doctoral|master'?s|graduate) (students?|candidates?)\b|"
                       r"\b(ph\.?\s?d\.?|doctoral) (students?|candidates?) in (their|the) "
                       r"(\d(st|nd|rd|th)?|second|third|fourth|final) year|"
                       # "We are seeking a highly motivated PhD research intern" (Toyota Research Institute)
                       r"\b(seeking|looking for|hiring) (a |an )?([\w-]+ ){0,3}(ph\.?\s?d\.?|doctoral)(-level)? "
                       r"(level )?(research )?(interns?|students?|candidates?)\b", re.I)
# Boards that shorten the title keep the full one in the link: ".../Applied-Science-Intern---Masters---2027"
DEGREE_SLUG = re.compile(r"\b(phd|doctoral|masters|mba)\b", re.I)


def link_degree(url: str) -> bool:
    from urllib.parse import urlparse
    path = [x for x in urlparse(url or "").path.split("/") if x]
    return bool(path) and bool(DEGREE_SLUG.search(re.sub(r"[-_+]+", " ", path[-1])))


# A senior job description behind an intern title ("BS/MS/PhD ... with 8+ years work experience").
SENIOR_YEARS = re.compile(r"\b([5-9]|1\d)\+? years( of)?( (professional|industry|relevant|work|full[- ]time))+"
                          r"( software)?( engineering)? experience|\bwith ([5-9]|1\d)\+? years\b", re.I)
UNDERGRAD_OK = re.compile(r"\b(bachelor'?s?|b\.?s\.?|b\.?a\.?|undergrad\w*|bs/ms|ba/bs)\b", re.I)
# "juniors and seniors", "rising seniors": strict unless the same sentence only prefers them or sophomores are named
# (find the phrase, then widen to its sentence: a leading [^.]* made this quadratic and 98% of scoring time)
UPPERCLASS = re.compile(r"\b(juniors?\s*(?:and|or|&|/)\s*seniors?|rising (?:juniors?|seniors?))\b", re.I)


def upperclass(desc: str) -> str:
    """'only' (juniors/seniors only), 'preferred', or '' (open to you as a sophomore)."""
    desc = desc or ""
    m = UPPERCLASS.search(desc)
    if not m or re.search(r"\bsophomores?\b", desc, re.I):
        return ""
    start, end = desc.rfind(".", 0, m.start()) + 1, desc.find(".", m.end())
    sentence = desc[start:end if end != -1 else len(desc)]
    return "preferred" if re.search(r"\bprefer|\bideal|\bplus\b", sentence, re.I) else "only"


UNDERCLASS = re.compile(r"\b(sophomores?|freshm[ae]n|first[- ]year|second[- ]year|underclass\w*)\b", re.I)
UNDERCLASS_TITLE = re.compile(r"\b(explore|step|asdi|first play|path|sophomore|freshman|underclass\w*)\b", re.I)
ROLE_STRONG = re.compile(r"\b(machine learning|ml|ai|artificial intelligence|deep learning|research|neuro\w*|bci|brain|"
                         r"computational|data scien\w*|computer vision|software|swe|backend|back-end|full[- ]?stack|"
                         r"infrastructure|mlops|llm|nlp|applied scien\w*|signal processing|dsp|algorithm\w*|audio|"
                         r"acoustic\w*|speech|biosignal\w*|wearables?|imaging|medical devices?|health sensing)\b", re.I)
ROLE_MEDIUM = re.compile(r"\b(data|platform|cloud|devops|embedded software|firmware|quant\w* research|"
                         r"engineering|developer|technolog\w*|stem|fellow\w*|instructor|teaching|tutor\w*|educator)\b",
                         re.I)
ROLE_WEAK = re.compile(r"\b(it|helpdesk|hardware|electrical|ic design|analog|mechanical|histopath\w*|sales|marketing|"
                       r"design(er)?|business|finance|accounting|hr|recruit\w*|supply chain|supplier|manufacturing|legal|"
                       r"operations|technician|facilities|audit|tax|pharmac\w*|nurs\w*|clinical|therap\w*|speech|"
                       r"patient care|medical assistant|dental|veterinar\w*)\b", re.I)
NON_US = re.compile(r"\b(canada|uk|united kingdom|london|toronto|vancouver|montreal|india|bangalore|bengaluru|"
                    r"hyderabad|germany|berlin|munich|france|paris|ireland|dublin|singapore|japan|tokyo|china|"
                    r"australia|sydney|netherlands|amsterdam|israel|tel aviv|poland|mexico|brazil|switzerland|zurich|"
                    r"spain|madrid|korea|seoul|emea|apac|noida|gurgaon|gurugram|pune|chennai|delhi|mumbai|kolkata|"
                    r"ahmedabad|lagos|nairobi|cairo|dubai|karachi|lahore|dhaka|manila|jakarta|hanoi|"
                    r"ho chi minh|bogota|buenos aires|sao paulo|lisbon|warsaw|kyiv|bucharest|istanbul)\b|"
                    r",\s*(uk|fr|sg|au)\s*$", re.I)  # never CA / IN / DE: California, Indiana, Delaware
RESEARCH = re.compile(r"\b(research|fellow(ship)?|lab|scholar|reu|surf|summer program)\b", re.I)
INTERN = re.compile(r"\b(intern(ship)?|co-?op|fellow(ship)?|research assistant|scholar|summer program|reu)\b", re.I)
CATEGORY = {"ai/ml/data": 1.0, "data science, ai & machine learning": 1.0, "software": 0.7,
            "software engineering": 0.7, "quant": 0.4, "hardware": 0.3, "product": 0.2}


@functools.lru_cache(maxsize=1)
def resume_terms() -> tuple[str, ...]:
    """Skill terms parsed from the resume's skills section ('Technical Skills', 'Skills', 'Skills & Tools' ...):
    'Languages: Python, C++' lines, or plain comma lists."""
    from .history import HEADINGS
    p = profile_mod.load()
    terms, in_skills = set(), False
    for text in profile_mod.resume_paragraphs(p["resume"]["master_docx"]):
        t = text.strip()
        if re.fullmatch(r"(technical )?skills( (&|and) \w+)?|skills summary|core skills", t, re.I):
            in_skills = True
            continue
        if in_skills and HEADINGS.match(t):
            break
        if in_skills and ("," in t or ":" in t):
            for item in re.split(r",|\(|\)|;", t.split(":", 1)[-1]):
                item = item.strip().lower()
                if 1 < len(item) < 40:
                    terms.add(item)
    return tuple(sorted(terms))


@functools.lru_cache(maxsize=4)
def _skill_pattern(skills: frozenset) -> re.Pattern:
    """One pattern for every skill (longest first), so each posting is scanned once instead of once per skill."""
    alts = "|".join(re.escape(s) for s in sorted(skills, key=len, reverse=True)) or "(?!x)x"
    return re.compile(rf"(?<![a-z])(?:{alts})(?![a-z])")


@functools.lru_cache(maxsize=4)
def _interest_pattern(keys: frozenset) -> re.Pattern:
    """Every interest keyword in one pattern. Lookarounds (not findall overlap) so 'neuroscience' and
    'computational neuroscience' both count when the longer one appears."""
    alts = "|".join(re.escape(k) for k in sorted(keys, key=len, reverse=True)) or "(?!x)x"
    return re.compile(rf"(?=\b({alts})\b)")


def all_skills() -> set[str]:
    """Resume skills + GitHub languages/topics."""
    return set(resume_terms()) | github.skill_terms()


def _term_fit(terms: list[str], prefs: list[str]) -> float:
    if not terms:
        return 0.5
    best = 0.0
    for t in terms:
        if t in prefs:
            best = max(best, 1.0 - 0.15 * prefs.index(t))
        elif t == "N/A":
            best = max(best, 0.4)
    return best


_LIVE = {"at": 0.0, "counts": {}}


def _applicants(job: dict) -> int | None:
    """LinkedIn applicants: today's count from the hourly refresh (pipeline.refresh_applicants), else the one
    read when the posting was found. None = not a LinkedIn posting."""
    from .apify_sources import applicants
    if time.time() - _LIVE["at"] > 30:  # rescoring reads it once per job: cache it briefly
        _LIVE.update(at=time.time(), counts=db.kv_get("applicants_live", {}))
    live = _LIVE["counts"].get(job.get("id", ""))
    return applicants(live) if live else applicants(job.get("description", ""))


# Where most intern applicants live or look: a posting only in a smaller city draws far fewer.
HUBS = re.compile(r"\b(san francisco|bay area|new york|nyc|seattle|boston|austin|los angeles|chicago|mountain view|"
                  r"palo alto|sunnyvale|san jose|menlo park|redmond|cambridge)\b", re.I)
REMOTE = re.compile(r"\bremote\b", re.I)
# Competition bands on the (real or estimated) applicant count: your #2 priority after "posted this week".
BANDS = ((10, "god", "under 10 applicants"), (20, "gold", "under 20 applicants"), (40, "low", "under 40 applicants"),
         (75, "ok", "under 75 applicants"), (10 ** 9, "crowded", "75+ applicants"))


def posted_days(job: dict) -> float:
    """Days since the board says it was posted (else since automa first saw it)."""
    t = job.get("date_posted") or job.get("first_seen") or 0
    return max((time.time() - t) / 86400, 0) if t else 30.0


def startup(job: dict, company_posts: int) -> bool:
    return job["source"] == "yc" or bool(STARTUP.search(job.get("description") or "")) or (
        job["source"] in ("ashby", "lever") and company_posts <= 5 and not BIG_NAMES.match(job["company"].strip()))


def est_applicants(job: dict, company_posts: int, rank: float = 14) -> tuple[int, bool]:
    """(applicants, known). LinkedIn's count when there is one; otherwise a guess from who the company is, where
    the posting is listed, the kind of role, the location and how long it has been up. A big name's team role in
    a smaller city can still be a quiet posting; a startup's generic AI role on the big lists after a month is not."""
    n = _applicants(job)
    if n is not None:
        return n, True
    title, big = job.get("title", ""), BIG_NAMES.match(job["company"].strip())
    if big:
        base = 150 if team_specific(title) else 400
    elif job["source"] == "yc":
        base = 20
    else:
        base = 120 if company_posts > 20 else 70 if company_posts > 5 else 35
        if startup(job, company_posts):
            base *= 0.7
    if job["source"] in BIG_LISTS:
        base *= 1.5  # listed where every intern applicant looks
    if GENERIC_AI.search(title) and rank > SIGNALS_RANK and _distinct(P_SIGNALS_D, job.get("description") or "") < 3:
        base *= 1.4  # anyone with a RAG demo applies
    locs = " ".join(job.get("locations") or [])
    if REMOTE.search(locs):
        base *= 1.5
    elif locs and not HUBS.search(locs):
        base *= 0.6
    # most applicants arrive in the first two weeks: a day-old posting has a fraction of its eventual crowd
    # (on the big lists the crowd arrives within days: Simplify / LinkedIn subscribers apply the first morning)
    d = posted_days(job)
    growth = min(1.0, 0.4 + d / 5) if job["source"] in BIG_LISTS else min(1.0, 0.15 + d / 10)
    return max(1, round(base * growth)), False


def band(n: int) -> tuple[str, str]:
    return next((k, label) for lim, k, label in BANDS if n < lim)


def crowded(job: dict, company_posts: int, lc: float = 0, rank: float = 14) -> float:
    """0..1 from the real or estimated applicant count. Hurts the score hard (weight -3)."""
    n, _ = est_applicants(job, company_posts, rank)
    c = 1.0 if n >= 200 else 0.6 if n >= 75 else 0.3 if n >= 40 else 0.0
    if rank <= FOCUS_LAST:  # your lanes: a crowd of generic applicants, and you're the specialist (even at 200+)
        c = min(c, 0.3)
    return c


def early_career(job: dict) -> bool:
    return bool(EARLY_CAREER.search(f'{job.get("title", "")} {job.get("category", "")} {job.get("description") or ""}'))


def low_competition(job: dict, company_posts: int, rank: float = 14) -> float:
    """0..1: under 10 applicants (god tier) 1.0, under 20 (gold) 0.85, under 40 0.6, under 75 0.3, else 0."""
    n, _ = est_applicants(job, company_posts, rank)
    return 1.0 if n < 10 else 0.85 if n < 20 else 0.6 if n < 40 else 0.3 if n < 75 else 0.0


# ---------- focus: tiers, one company at a time, no duplicate roles ----------
COMPANY_ALIASES = {"tiktok": "bytedance", "amazon science": "amazon", "amazon web services": "amazon",
                   "aws": "amazon", "google deepmind": "google", "deepmind": "google", "alphabet": "google",
                   "hewlett packard enterprise": "hpe", "hp iq": "hp", "intuitive surgical": "intuitive",
                   "chemanager international": "sandia national laboratories"}  # Sandia CSRI reposts
COMPANY_SUFFIX = re.compile(r"\b(research america|america|inc|llc|ltd|corp|corporation|co|company|the|labs?|"
                            r"technologies|technology|science|sciences)\b")


def company_key(name: str) -> str:
    """One key per employer: 'Amazon Science' = 'Amazon', 'TikTok' = 'ByteDance', 'Pangram Labs' = 'Pangram'."""
    k = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9& ]", " ", (name or "").lower())).strip()
    for alias, key in COMPANY_ALIASES.items():
        if k == alias or k.startswith(alias + " "):
            return key
    return re.sub(r"\s+", " ", COMPANY_SUFFIX.sub(" ", k)).strip() or k


ROLE_NOISE = re.compile(r"\b(20\d\d|summer|fall|spring|winter|undergraduate|bs|ms|ba|united states|us|usa|remote|"
                        r"hybrid|onsite|hq|new york|intern|internship|co op|coop|program|the|and|of|for|a|an|"
                        r"jan|start|grads?)\b")


def role_key(title: str) -> str:
    """Same internship posted per city / per term / with reordered words:
    'IA Research Engineer (Kernels) Intern' = 'IA Research Engineer Intern - Kernels',
    'Summer Intern 2027 - Software Development Engineer Intern' = 'Software Development Engineer Intern'."""
    t = re.sub(r"[^a-z0-9 ]", " ", (title or "").lower().replace("co-op", "coop"))
    t = re.sub(r"\bengineering\b", "engineer", ROLE_NOISE.sub(" ", t))
    return " ".join(sorted(set(t.split())))


def company_cap(t: int, ck: str = "") -> int:
    """Applications allowed per employer: 2 at a focus company, 1 anywhere else, no limit at Neuralink."""
    from . import config
    if ck and any(ck.startswith(u) for u in config.UNCAPPED):
        return 999
    return config.MAX_PER_COMPANY if t == 1 else 1


def is_neuro(feat: dict) -> bool:
    """Computing work on the brain (not psych-only or wet lab): in the title, or at a smaller neuro company."""
    if feat.get("pref_rank") != NEURO_RANK:
        return False
    return bool(feat.get("neuro_title") or (feat.get("neuro_company") and feat.get("low_competition", 0) >= 0.3))


FRESH_MAX_APPLICANTS = 75  # past this, being early no longer gets you read


def fresh_sql(p: str = "") -> str:
    """SQL: first seen in the last FRESH_HOURS and not posted earlier than that (date_posted 0 = unknown), and
    still uncrowded: new and already 200 applicants a day in gets no head start.
    `p` is a table prefix like 'j.'."""
    from . import config
    cut = int(time.time() - config.FRESH_HOURS * 3600)
    return (f"({p}first_seen >= {cut} AND ({p}date_posted = 0 OR {p}date_posted >= {cut}) AND "
            f"COALESCE(json_extract({p}features, '$.crowded'), 0) < 0.6 AND "
            f"COALESCE(json_extract({p}features, '$.applicants'), -1) < {FRESH_MAX_APPLICANTS})")


def good_sql(p: str = "") -> str:
    """SQL: worth applying to today: a 60+ fit, a focus lane (1-4) at the lane draft bar, or a connection."""
    from . import config
    return (f"({p}score >= 60 OR (COALESCE(json_extract({p}features, '$.pref_rank'), 14) <= 4 AND "
            f"{p}score >= {config.AUTOPILOT_LANE_MIN_SCORE}) OR json_extract({p}features, '$.priority') < 1)")


def age_label(job: dict) -> str:
    """'Posted 9h ago: apply today' for a fresh posting, else ''."""
    from . import config
    seen = job.get("first_seen") or 0
    feat = job.get("features") if isinstance(job.get("features"), dict) else {}
    if feat.get("crowded", 0) >= 0.6 or feat.get("applicants", -1) >= FRESH_MAX_APPLICANTS:
        return ""  # new but already crowded: no "apply today" push
    hours = (time.time() - (job.get("date_posted") or seen)) / 3600
    if not seen or hours > config.FRESH_HOURS or time.time() - seen > config.FRESH_HOURS * 3600:
        return ""
    when = f"{max(int(hours), 1)}h" if hours < 48 else f"{int(hours // 24)} days"
    return f"Posted {when} ago: apply today, early applicants get read first"


def priority(feat: dict, job: dict) -> float:
    """Sort key, lower first. Your order (Dec 2026): 1. posted in the last week, 2. few applicants (under 10 god
    tier, under 20 gold; estimated when LinkedIn has no count), 3. an early-career program, 4. a startup / small
    team. Your role list (biosignal ... other CS) only breaks ties. A network connection on your track still
    comes first (under 1)."""
    rank = feat.get("pref_rank", OTHER)
    if feat.get("connection") and feat.get("role_fit", 0) >= 0.55:
        return 0.8 + 0.1 * (rank - 1) / (OTHER - 1)
    age = feat.get("age_days", 30)
    comp = {"god": 0, "gold": 0.15, "low": 0.3, "ok": 0.45, "crowded": 0.6}[band(feat.get("est_applicants", 999))[0]]
    return round(1 + (0 if age <= 7 else 0.8) + comp + (0 if feat.get("early_career") else 0.12)
                 + (0 if feat.get("startup") else 0.08)
                 + 0.1 * (min(rank, OTHER) - 1) / (OTHER - 1) + (0.3 if rank >= OFF else 0), 3)


def focus_track(feat: dict) -> bool:
    """Biosignal, audio / DSP, medical devices, medical imaging or neuro with computing in it (list #1-5)."""
    return (feat.get("pref_rank") or OFF) <= FOCUS_LAST


# "Software Development Engineer Intern - Summer 2027": the catch-all posting thousands apply to. A team in the
# title ("- Robotics", "- AWS Database", "- Optimus") is a smaller pool with a hiring manager reading it.
_GENERIC_SUFFIX = re.compile(r"^(summer|fall|spring|winter|20\d\d|co-?op|intern(ship)?|undergrad\w*|university|"
                             r"new grad|early career|students?|usa?|remote|multiple locations|[\s,/&()-])+$", re.I)


def team_specific(title: str) -> bool:
    parts = re.split(r"\s+[-–|,:]\s+|\s*\(", title or "", maxsplit=1)
    return len(parts) > 1 and not _GENERIC_SUFFIX.match(parts[1].strip(" )"))


def tier(feat: dict, job: dict) -> int:
    """1 = your focus (school connection, or a non-big AI+neuro / Bay Area startup), 2 = other smaller or
    less-crowded companies, 3 = big names and everything else. Fit only orders jobs within a tier."""
    if feat.get("connection"):
        return 1
    if BIG_NAMES.match((job.get("company") or "").strip()):
        # where your school's interns got in (Tesla, Amazon): team roles join the less-crowded tier
        if feat.get("warm") and (team_specific(job.get("title", "")) or feat.get("low_competition", 0) >= 0.3):
            return 2
        # a focus-track team at a big company (Meta's EMG wristband, Medtronic AI) draws far fewer applicants
        # than its catch-all SWE posting
        # (but not a catch-all posting whose description merely mentions the brain)
        return 2 if focus_track(feat) and (feat.get("pref_rank") != NEURO_RANK or feat.get("neuro_title")) else 3
    lc = feat.get("low_competition", 0)
    # neuro in the title counts on its own; neuro only in the description counts for smaller companies
    # biosignal / audio / medical device / imaging roles (#1-4) count at any company that isn't a household name
    # near school counts for small local companies (TetraMem), not mid-size ones (Workday, KLA)
    # location no longer decides the tier: a less-crowded company is a better bet in Boston than in SF
    if is_neuro(feat) or feat.get("pref_rank", OFF) < NEURO_RANK or feat.get("pref_rank") == SIGNALS_RANK or lc >= 0.5:
        return 1
    if lc >= 0.3:
        return 2
    return 3


def features(job: dict, prof: dict, skills: set[str] | None = None) -> dict | None:
    """Returns feature dict, or None if the job is a hard no (ineligible / wrong level)."""
    # curly apostrophes ("Master’s") slipped past the degree filters
    job = {**job, "title": (job.get("title") or "").replace("\u2019", "'"),
           "description": (job.get("description") or "").replace("\u2019", "'")}
    title = job["title"]
    text = f'{title} {job.get("category", "")} {job.get("description", "")}'
    low = text.lower()
    manual = job["source"] == "manual"  # you added it yourself: never filter it out
    bio = bio_heavy(title, job.get("description") or "")
    if manual:
        pass
    elif HARD_EXCLUDE.search(title) or link_degree(job.get("url", "")):
        return None
    elif (reposted(job) and not (connection(job, prof) and names_company(job))) or _host(job.get("url", "")) in flag_memory()[1]:
        return None  # a job-matching / reposting site, not the employer's own posting
    elif (company_key(job["company"]), role_key(title)) in flag_memory()[0]:
        return None  # you flagged this role (closed / not for you): never again, in any city
    elif bio:
        return None  # wet lab, surgery, patients, psych-only majors: not CS + neuro
    elif GRAD_ONLY.search(job.get("description") or "") and not UNDERGRAD_OK.search(job.get("description") or ""):
        return None
    elif SENIOR_YEARS.search(job.get("description") or ""):
        return None
    elif answers.grad_fit(job.get("description") or "", prof) is None:
        return None  # its graduation window fits none of your possible graduation dates
    elif any(k in title.lower() for k in prof["preferences"]["exclude_keywords"]):
        return None
    elif not (INTERN.search(title) or job["source"] in ("luisae", "julian048")):
        return None
    terms = job.get("terms") or []
    if not manual and terms and all(t.startswith(("Summer 2026", "Fall 2026")) for t in terms):
        return None  # already past
    # sources without a term field (YC, Handshake): "Research Intern (Summer 2026)" in the title is over too
    if not manual and re.search(r"\b(summer|spring|fall) 2026\b", title, re.I) and "2027" not in title:
        return None
    if not manual and re.search(r"\b(pvt\.?|private) (ltd|limited)\b", job["company"], re.I):
        return None  # an Indian private limited company: the role is in India
    if not manual and (NON_US.search(title) or (job.get("locations") and all(NON_US.search(l) for l in job["locations"]))):
        return None

    desc = job.get("description", "").lower()
    skills = skills if skills is not None else all_skills()
    # Postings without a description (most GitHub lists) are matched on title+category only.
    skill_text = desc or f'{title} {job.get("category", "")}'.lower()
    hits = len(set(_skill_pattern(frozenset(skills)).findall(skill_text)))  # distinct skills named
    skill_norm = 6 if desc else 2
    interests = {k.lower(): w for k, w in prof["interests"].items()}
    interest = sum(interests.get(k, 0) for k in set(_interest_pattern(frozenset(interests)).findall(low)))
    if BUSINESS_ROLE.search(title) or (ROLE_WEAK.search(title) and not ROLE_STRONG.search(title)):
        role = 0.1
    elif ROLE_STRONG.search(title):
        role = 1.0
    elif ROLE_MEDIUM.search(title):
        role = 0.55
    else:
        role = 0.3
    locs = " ".join(job.get("locations") or []).lower()
    pref_locs = [l.lower() for l in prof["preferences"]["locations_preferred"]]
    age_days = (time.time() - job.get("date_posted", 0)) / 86400 if job.get("date_posted") else 30
    neuro_title = bool(NEURO.search(title) or MIND_TITLE.search(title))
    neuro_desc = not neuro_title and neuro_in_text(low.replace(job["company"].lower(), ""))
    rank = pref_rank(title, job.get("description") or "", neuro_title, neuro_desc, bio)
    upper = upperclass(job.get("description", ""))
    feat = {
        "bias": 1.0,
        "role_fit": role,
        "term_fit": _term_fit(terms, prof["preferences"]["terms"]),
        "skills": min(hits / skill_norm, 1.0),
        "interest": min(interest / 8, 1.0),
        "neuro_title": 1.0 if neuro_title else 0.0,
        # the company's own name doesn't count: Brain Co. is an applied-AI company
        "neuro_company": 1.0 if neuro_desc else 0.0,
        "category": CATEGORY.get(job.get("category", "").lower(), 0.5),
        "underclass": 1.0 if (UNDERCLASS_TITLE.search(title) or UNDERCLASS.search(desc)) else 0.0,
        "early_career": 1.0 if early_career(job) else 0.0,
        "location": 1.0 if (not locs or any(l in locs for l in pref_locs)) else 0.4,
        "fresh": math.exp(-max(age_days, 0) / 10),
        "research": 1.0 if RESEARCH.search(title) else 0.0,
        "review_eligibility": job.get("sponsorship") == "U.S. Citizenship is Required" or
                              (any(k in low for k in CITIZEN_HINTS) and bool(CITIZEN_ONLY.search(low))),
        "sponsor_risk": 1.0 if job.get("sponsorship") == "Does Not Offer Sponsorship" else 0.0,
        "low_competition": (lc := low_competition(job, job.get("_company_posts", 99), rank)),
        "crowded": crowded(job, job.get("_company_posts", 99), lc, rank),
        "local": 1.0 if BAY_AREA.search(locs) else 0.0,
        "near_school": 1.0 if (near_school(locs, prof) and not BIG_NAMES.match(job["company"].strip())) else 0.0,
        "connection": 1.0 if (conn := connection(job, prof)) and not conn.get("less_competitive_only") else 0.0,
        # a big company where people from your school got in: an option, but only for its team-specific roles
        "warm": 1.0 if conn and conn.get("less_competitive_only") else 0.0,
        "pref": max(0.0, 1 - (rank - 1) / (OTHER - 1)) if rank < OFF else 0.0,
        "pref_rank": rank,
        "applicants": -1 if (apps := _applicants(job)) is None else apps,  # LinkedIn, -1 unknown
        "est_applicants": (est := est_applicants(job, job.get("_company_posts", 99), rank))[0],
        "applicants_known": 1.0 if est[1] else 0.0,
        "age_days": round(posted_days(job), 1),
        "startup": 1.0 if startup(job, job.get("_company_posts", 99)) else 0.0,
        # shown on the card, not scored: you decide whether to apply as a junior
        "upperclass_only": 1.0 if upper == "only" else 0.0,
        "upperclass_preferred": 1.0 if upper == "preferred" else 0.0,
        "later_grad": 0.0 if answers.grad_fit(job.get("description", ""), prof) == prof["education"]["graduation"]
        else 1.0,
    }
    from . import recruiter
    chk = recruiter.for_job(job)
    if chk:
        feat["screen_miss"] = {"reject": 1.0, "maybe": 0.5, "shortlist": 0.0}[chk["verdict"]]
        feat["screen_ok"] = 1.0 if chk["verdict"] == "shortlist" else 0.0
    feat["tier"] = tier(feat, job)
    feat["priority"] = priority(feat, job)
    return feat


def connection(job: dict, prof: dict) -> dict | None:
    """The preferences.connections entry for this job's company, or your school named in the posting."""
    company = job["company"].lower()
    for c in prof["preferences"].get("connections", []):
        name = c["company"].lower()
        if name in company or (len(company) >= 6 and company in name):
            return c
        # e.g. Kempner Institute roles are posted by "Harvard University": match its name in the posting itself
        text = f'{job.get("title", "")} {(job.get("description") or "")[:2000]}'.lower()
        if any(re.search(rf"\b{re.escape(a.lower())}\b", text) for a in c.get("aliases", [])):
            return c
    school = prof["education"]["school"]
    if school and school.lower() in (job.get("description") or "").lower():
        return {"company": job["company"], "why": f"the posting mentions {school}"}
    return None


LEARNED = tuple(k for k in INITIAL_WEIGHTS if k not in FIXED and k != "bias")
BAND = 0.25
POSITIVE, NEGATIVE = ("right", "super"), ("left", "flag", "dislike", "unlike")


def _band(k: str, v: float) -> float:
    """Swipes move a weight at most 25% from its hand-set value. Unbounded, 440 noes against 84 yeses drove every
    weight down and no job in the deck scored over 30 (Dec 2026)."""
    lo, hi = sorted(((1 - BAND) * INITIAL_WEIGHTS[k], (1 + BAND) * INITIAL_WEIGHTS[k]))
    return max(lo, min(hi, v))


def _normalized(raw: dict) -> dict:
    """Swipes reshape which features matter, not how high scores run: the learned weights keep the hand-set total,
    so 70 still means a strong match and the autopilot / 'good' thresholds keep working."""
    w = dict(INITIAL_WEIGHTS)
    w.update({k: _band(k, raw.get(k, INITIAL_WEIGHTS[k])) for k in LEARNED})
    total = sum(abs(w[k]) for k in LEARNED)
    f = sum(abs(INITIAL_WEIGHTS[k]) for k in LEARNED) / total if total else 1.0
    return {**w, **{k: w[k] * f for k in LEARNED}}


def weights() -> dict:
    return _normalized(db.kv_get("weights_v2", {}))


def _balance(event: str, pos: int, neg: int) -> float:
    """A yes counts as much as a no in total, however few yeses there are: the score stays 'how good a match',
    not 'how likely any swipe is a yes'."""
    if event not in POSITIVE + NEGATIVE or not (pos and neg):
        return 1.0
    return max(0.25, min(4.0, (pos + neg) / (2 * (pos if event in POSITIVE else neg))))


def _swipe_counts() -> tuple[int, int]:
    with db.conn() as c:
        return (c.execute(f"SELECT COUNT(*) FROM jobs WHERE swipe IN {POSITIVE}").fetchone()[0],
                c.execute(f"SELECT COUNT(*) FROM jobs WHERE swipe IN {NEGATIVE}").fetchone()[0])


def _step(raw: dict, feat: dict, event: str, bal: float, lr: float = 0.05) -> None:
    y, weight = REWARDS[event]
    p = score(feat, _normalized(raw)) / 100
    step = lr * weight * bal * (y - p)
    for k in LEARNED:
        if feat.get(k):
            raw[k] = _band(k, raw.get(k, INITIAL_WEIGHTS[k]) + step * feat[k])


def relearn() -> dict:
    """Replay every past swipe from the hand-set weights under the current rules (run once after changing them)."""
    pos, neg = _swipe_counts()
    with db.conn() as c:
        hist = c.execute("SELECT swipe, features FROM jobs WHERE swipe IN ('right','super','left','flag') "
                         "AND features IS NOT NULL AND features <> '{}' ORDER BY first_seen").fetchall()
    raw: dict = {}
    for r in hist:
        _step(raw, json.loads(r["features"]), r["swipe"], _balance(r["swipe"], pos, neg))
    db.kv_set("weights_v2", raw)
    return weights()


def score(feat: dict, w: dict | None = None) -> float:
    w = w or weights()
    z = sum(w.get(k, 0) * v for k, v in feat.items())
    return round(100 / (1 + math.exp(-z)), 1)


def reasons(feat: dict, job: dict) -> list[str]:
    r = []
    t = feat.get("tier") or tier(feat, job)
    rank = feat.get("pref_rank")
    if rank and rank < OFF:
        r.append(f"Your list #{rank:g}: {PREF_LABEL[rank]}" + (" (focus track)" if rank <= FOCUS_LAST else ""))
    elif rank == OFF:
        r.append("Not on your role list")
    r.append({1: "Top focus: biosignal / audio-DSP / medical device / imaging / neuro, a less-crowded startup, or your network",
              2: "Smaller, less-crowded company" if not BIG_NAMES.match((job.get("company") or "").strip())
              else "Big company, but a focus-track or school-tie team: a smaller pool",
              3: "Big company: many applicants, drafted only if you star it"}[t])
    if feat.get("neuro_title"):
        r.append("Neuro / BCI role")
    elif feat.get("neuro_company"):
        r.append("Neuro / BCI company")
    if feat.get("role_fit", 0) >= 1:
        r.append("Role matches your track (ML / research / SWE)")
    elif feat.get("role_fit", 1) <= 0.1:
        r.append("Role is outside your core track")
    if feat["underclass"]:
        r.append("Built for sophomores / underclassmen")
    if feat.get("early_career"):
        r.append("Early-career program: read against other students (prioritized)")
    if feat["skills"] >= 0.5:
        r.append("Strong skill overlap with your resume")
    elif feat["skills"] > 0:
        r.append("Some skill overlap")
    if feat["research"]:
        r.append("Research / fellowship track")
    if feat["term_fit"] >= 0.85:
        r.append("Right term (Summer 2027)")
    if "age_days" in feat:
        d = feat["age_days"]
        r.insert(0, f"Posted {'today' if d < 1 else f'{d:.0f} days ago'}" + (" (this week: top priority)" if d <= 7 else ""))
    elif feat["fresh"] > 0.6:
        r.append("Posted in the last few days")
    if feat.get("review_eligibility"):
        r.insert(0, "Review citizenship or work authorization requirements in the posting")
    if feat["sponsor_risk"]:
        r.append("Review the employer's sponsorship policy")
    if job.get("sponsorship") == "Offers Sponsorship":
        r.append("Offers sponsorship")
    from . import recruiter
    chk = recruiter.for_job(job)
    if chk:
        miss = json.loads(chk["missing"] or "[]")
        r.insert(0, {"shortlist": "Recruiter check: you'd likely be shortlisted",
                     "maybe": "Recruiter check: possible, weak on some requirements",
                     "reject": "Recruiter check: unlikely"}[chk["verdict"]]
                 + (f" (missing: {'; '.join(miss[:3])})" if miss else "")
                 + ("" if chk["role_described"] else " (the posting doesn't describe the role)"))
    if feat.get("applicants", -1) >= FRESH_MAX_APPLICANTS:
        n = feat["applicants"]
        r.append(f"LinkedIn: {'over 200' if n >= 200 else n} applicants already"
                 + (" (your lane, so it stays up: lead with your matching project)" if (rank or 99) <= FOCUS_LAST else ""))
    if "est_applicants" in feat:
        n, (b, label) = feat["est_applicants"], band(feat["est_applicants"])
        tag = {"god": "God tier: ", "gold": "Gold tier: "}.get(b, "Crowded: " if b == "crowded" else "")
        r.insert(1 if "age_days" in feat else 0,
                 f"{tag}{n} applicants" + ("" if feat.get("applicants_known") else
                                           f" (estimate: {label}, from the company, listing, location and age)"))
    if feat.get("startup"):
        r.append("Startup / small team")
    if feat.get("warm"):
        c = connection(job, profile_mod.load()) or {}
        r.append(f'Your school: {c.get("why", "people from your school got in here")}'
                 + ("" if t == 2 else " (catch-all posting, so still a long shot)"))
    if feat.get("connection"):
        c = connection(job, profile_mod.load())
        r.insert(0, f"Your network: {c['why']}" if c else "Your network")
    if feat.get("near_school"):
        r.append("Near school")
    elif feat.get("local"):
        r.append("Bay Area")
    if feat.get("upperclass_only"):
        r.append("Juniors/seniors only: apply only if you'll count as one")
    elif feat.get("upperclass_preferred"):
        r.append("Prefers juniors/seniors (sophomores can apply)")
    if feat.get("later_grad"):
        r.append("Fits your later graduation date: the application will use it")
    return r


def rescore_all(job_ids: list[str] | None = None) -> int:
    """Rescore every unseen job, or just job_ids (e.g. the open queue, whatever their swipe)."""
    prof, w, skills = profile_mod.load(), weights(), all_skills()  # read before the write transaction below
    with db.conn() as c:
        if job_ids is None:
            rows = c.execute("SELECT * FROM jobs WHERE active=1 AND swipe=''").fetchall()
        else:
            rows = [c.execute("SELECT * FROM jobs WHERE id=?", (i,)).fetchone() for i in job_ids]
            rows = [r for r in rows if r]
        posts = {r["company"].lower(): r["n"] for r in c.execute(
            "SELECT company, COUNT(*) n FROM jobs WHERE active=1 GROUP BY lower(company)")}
    updates = []  # scored outside the write transaction, so the server is never locked out for long
    for r in rows:
        job = db.row(r)
        job["_company_posts"] = posts.get(job["company"].lower(), 99)
        f = features(job, prof, skills)
        updates.append((-1, "[]", "{}", job["id"]) if f is None else
                       (score(f, w), json.dumps(reasons(f, job)), json.dumps(f), job["id"]))
    with db.conn() as c:
        c.executemany("UPDATE jobs SET score=?, reasons=?, features=? WHERE id=?", updates)
    return sum(u[0] != -1 for u in updates)


# Reward signal per event. Larger magnitude = stronger update.
REWARDS = {"right": (1, 1.0), "super": (1, 2.0), "left": (0, 1.0), "unlike": (0, 0.5), "dislike": (0, 1.5),
           "flag": (0, 2.0),
           "interview": (1, 4.0), "offer": (1, 10.0), "rejected": (0, 0.5)}


def learn(job_id: str, event: str, lr: float = 0.05) -> None:
    if event not in REWARDS:
        return
    with db.conn() as c:
        r = c.execute("SELECT features FROM jobs WHERE id=?", (job_id,)).fetchone()
    feat = json.loads(r["features"] or "{}") if r else {}
    if not feat:
        return
    raw = db.kv_get("weights_v2", {})
    _step(raw, feat, event, _balance(event, *_swipe_counts()), lr)
    db.kv_set("weights_v2", raw)
