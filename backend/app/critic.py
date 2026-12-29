"""Idea Critic: a verdict on an idea before you spend months (or a weekend) on it, for research, startups and hackathons.

  research   pursue / refine / kill on 7 dimensions. The rubric is the idea-critic agent from research-companion
             (github.com/andrehuang/research-companion, MIT License, Copyright (c) 2026 Andre Huang), whose principles
             come from Nicholas Carlini's "How to Win a Best Paper Award". Evidence: arXiv's public API.
  startup    pursue / test / pivot / drop. The scoring is idea-scoring from idea-validation-agents
             (github.com/MaxKmet/idea-validation-agents, MIT License, Copyright (c) 2026 MaxKmet): six dimensions 0-100,
             a weighted average cut by a multiplicative floor (any dimension under 25 can sink the idea), and a Riskiest
             Assumption Test. The failure patterns are from claude-startup-validator
             (github.com/nmsavaliya/claude-startup-validator, MIT License). Evidence: Hacker News (Algolia's public API).
  hackathon  build / tweak / skip, as a hackathon judge would score it. Evidence: GitHub's public repository search and
             Hacker News, to see whether it has been built before.

Automa runs these with its own writing model. A local model can't search the web, so first it pulls real evidence from
the public APIs above and judges against that, not its memory. The critiques in ideas_seed.json were written with a full
web search; those are kept (a local re-run would be weaker), and the card says which kind each verdict is.
"""
import json
import logging
import re
import time
import xml.etree.ElementTree as ET

import httpx

from . import db, llm, profile as profile_mod

log = logging.getLogger("automa.critic")
UA = {"User-Agent": "automa-idea-critic"}
ARXIV = "https://export.arxiv.org/api/query"
ATOM = {"a": "http://www.w3.org/2005/Atom"}
HN = "https://hn.algolia.com/api/v1/search"
GITHUB = "https://api.github.com/search/repositories"
STOP = set("a an and the of for to in on with by from how can does is are be at as into vs via one your you what "
           "when which that this same than more less live phone app your on stage people who lost their own using "
           "it its like".split())
# idea-validation-agents' weights; a dimension under 25 multiplies the score by (d / 25)
STARTUP_WEIGHTS = {"demand": 0.20, "competition": 0.10, "monetization": 0.20, "distribution": 0.20,
                   "retention": 0.15, "founder_fit": 0.15}

CRITICS = {
    "research": {
        "dims": [("novelty", "Novelty", "Weeks / Months / Years"), ("impact", "Impact", "Low / Medium / High"),
                 ("timing", "Timing", "Too Early / Well-Timed / Too Late"),
                 ("feasibility", "Feasibility", "High Risk / Medium Risk / Low Risk"),
                 ("landscape", "Competition", "Crowded / Moderate / Open"),
                 ("nugget", "The nugget", "Clear / Fuzzy / Missing"),
                 ("narrative", "Narrative", "Compelling / Workable / Weak")],
        "verdicts": ("PURSUE", "REFINE", "KILL"),
        "evidence": "arXiv",
        "system": """You are an Idea Critic: an adversarial but constructive research sparring partner. Stress-test the
idea before the researcher invests months. Be honest, not harsh; be specific (name papers and groups); separate the idea
from the person; say when your confidence is low. Give KILL when it is the honest answer (the most valuable thing you can
do is prevent six months on a dead end) and PURSUE enthusiastically when the idea is strong. Reply in JSON.""",
        "guide": """Evaluate the idea on these 7 dimensions, each with a signal and a 1-2 sentence assessment:
1 novelty (Weeks/Months/Years): if they don't do this, how long until someone else does? Compare against the EVIDENCE
  below; if a paper already does the core idea, say so plainly and name it.
2 impact (Low/Medium/High): can you write a compelling conclusion now? "Our method improves X% on Y" is low impact.
3 timing (Too Early/Well-Timed/Too Late): is the field ready, or already crowded?
4 feasibility (High Risk/Medium Risk/Low Risk): the single riskiest assumption, and can it be tested in a week with
  this person's resources?
5 landscape (Crowded/Moderate/Open): the top groups likely to work on it, and this person's unfair advantage.
6 nugget (Clear/Fuzzy/Missing): the key insight in one sentence.
7 narrative (Compelling/Workable/Weak): can it make a skeptical reader care?
Then: the strongest argument for, the strongest argument against, the verdict (PURSUE, REFINE or KILL) with 2-3
sentences of reasoning, and the one testable question to resolve next (an experiment to run or a search to do, never
"think more"). Only cite papers from the evidence or the idea's own text; never invent a paper.""",
    },
    "startup": {
        "dims": [("demand", "Demand", ""), ("competition", "Competition (open-ness)", ""),
                 ("monetization", "Monetization", ""), ("distribution", "Distribution", ""),
                 ("retention", "Retention", ""), ("founder_fit", "Founder fit", "")],
        "verdicts": ("PURSUE", "TEST", "PIVOT", "DROP"),
        "evidence": "Hacker News",
        "system": """You are a venture analyst stress-testing a startup idea before the founder spends months on it.
Be honest and specific (name companies, numbers and channels); a single catastrophic weakness kills a startup no matter
how strong the rest is. Reply in JSON.""",
        "guide": """Score six dimensions 0-100 (integers), each with a 1-2 sentence specific note:
demand (real, felt desire with evidence: complaints, searches, people paying for workarounds; speculation only = 0-14),
competition (HIGHER = MORE OPEN: low saturation with clear gaps 75-100; dominant incumbents, no differentiation 0-24;
  minus 15 if a FAANG-class company owns the category),
monetization (unit economics: willingness to pay vs cost to acquire; no pricing evidence = 0-9),
distribution (a channel that reaches buyers cheaply; paid-only 15-39; none identified 0-14; +10 for a founder edge),
retention (habit and repeat use; disposable 15-39),
founder_fit (domain match and builder skill of THIS founder; visa limits, if any, count here).
Check these failure patterns and name any that apply in 'against': solution looking for a problem; accuracy dependency
trap; enterprise sales cycle death; integration complexity hell; data moat delusion; horizontal trap; pricing
misalignment; market timing failure; regulatory blindside; founder-market mismatch.
Then: the wedge in one sentence ('nugget': who pays, for what, why now), the strongest argument for, the strongest
argument against, 2-3 sentences of reasoning, and in 'next_question' the Riskiest Assumption (highest criticality x
uncertainty) with its test: at most 2 weeks and $100, a behavioral signal (what people do, not say), and a numeric pass
threshold set in advance. Use the EVIDENCE below; never invent a company or a number.""",
    },
    "hackathon": {
        "dims": [("wow", "Demo wow", "High / Medium / Low"),
                 ("buildability", "Buildable in 36 h", "Low Risk / Medium Risk / High Risk"),
                 ("impact", "Impact", "High / Medium / Low"), ("originality", "Originality",
                                                               "Fresh / Seen Before / Overdone"),
                 ("track_fit", "Track fit", "Strong / Moderate / Weak"),
                 ("demo_risk", "On-stage risk", "Low / Medium / High")],
        "verdicts": ("BUILD", "TWEAK", "SKIP"),
        "evidence": "GitHub + Hacker News",
        "system": """You are a seasoned hackathon judge and mentor (health, accessibility, neurotech and science tracks).
Stress-test the project before the builder commits a weekend. Be honest and specific; name past projects. Reply in
JSON.""",
        "guide": """Rate six dimensions, each with a signal and a 1-2 sentence specific note:
wow (High/Medium/Low): will the live demo make judges lean forward in 30 seconds?
buildability (Low Risk/Medium Risk/High Risk): can 1-2 people build a working demo in 36 hours? Name the part most
  likely to break at 3 a.m.
impact (High/Medium/Low): a real user with a real problem, credible to a clinical or accessibility judge.
originality (Fresh/Seen Before/Overdone): compare with the EVIDENCE below (past repositories and posts).
track_fit (Strong/Moderate/Weak): which prize tracks it fits.
demo_risk (Low/Medium/High): what can go wrong on stage (lighting, noise, hardware, Wi-Fi), and the fallback.
Then: the 30-second demo moment in one sentence ('nugget'), the strongest reason to build it, the strongest reason not
to, the verdict (BUILD, TWEAK with the change named, or SKIP) with 2-3 sentences of reasoning, and in 'next_question'
what to prototype in the first 2 hours to know it will work, with a pass condition. Never invent a project.""",
    },
}


def _schema(kind: str) -> dict:
    cfg = CRITICS[kind]

    def dim(words: str) -> dict:  # a rubric word (research, hackathon) or a 0-100 score (startup)
        sig = {"type": "integer"} if not words else {"type": "string", "enum": words.split(" / ")}
        return {"type": "object", "properties": {"signal": sig, "note": {"type": "string"}},
                "required": ["signal", "note"]}
    props = {"nugget": {"type": "string"},
             "dimensions": {"type": "object", "properties": {k: dim(w) for k, _, w in cfg["dims"]},
                            "required": [k for k, _, _ in cfg["dims"]]},
             "for": {"type": "string"}, "against": {"type": "string"},
             "verdict": {"type": "string", "enum": list(cfg["verdicts"])}, "reasoning": {"type": "string"},
             "next_question": {"type": "string"}}
    return {"type": "object", "properties": props, "required": list(props)}


def startup_score(dims: dict) -> tuple[int, str]:
    """idea-validation-agents' idea-scoring: weighted average x the floor penalty, then its verdict thresholds."""
    vals = {}
    for k in STARTUP_WEIGHTS:
        try:
            vals[k] = max(0.0, min(100.0, float(str((dims.get(k) or {}).get("signal", 0)).split("/")[0])))
        except ValueError:
            vals[k] = 0.0
    base = sum(vals[k] * w for k, w in STARTUP_WEIGHTS.items())
    floor = 1.0
    for v in vals.values():
        if v < 25:
            floor *= v / 25
    score = round(max(0.0, min(100.0, base * floor)))
    verdict = "PURSUE" if score >= 75 else "TEST" if score >= 55 else "PIVOT" if score >= 35 else "DROP"
    return score, verdict


# ---------- evidence from public APIs ----------

def _title_terms(idea: dict) -> list[str]:
    """The title's own words, in order (what a product or project is called), minus filler."""
    words = lambda t: [w for w in re.findall(r"[A-Za-z][A-Za-z0-9-]{1,}", re.sub(r"\(.*?\)", "", t))
                       if w.lower() not in STOP]
    head = words(idea["title"].split(":")[0])  # "Product: what it does" -> the name, unless the name is one word
    return head if len(head) >= 2 else words(idea["title"])


def _terms(idea: dict) -> list[str]:
    """Search words: the tags (minus pair:* and broad lanes) first, then the longest title words."""
    tags = [t for t in idea.get("tags") or [] if ":" not in t and t.lower() not in ("biosignal", "neuro", "health")]
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9-]{2,}", idea["title"]) if w.lower() not in STOP]
    words.sort(key=len, reverse=True)
    out = []
    for w in tags + words:
        if w.lower() not in (x.lower() for x in out):
            out.append(w)
    return out


def _arxiv(terms: list[str], n: int) -> list[dict]:
    seen, out = set(), []
    for k in (4, 3, 2):
        if len(terms) < k:
            continue
        q = " AND ".join(f'all:"{t}"' if "-" in t else f"all:{t}" for t in terms[:k])
        try:
            r = httpx.get(ARXIV, params={"search_query": q, "max_results": n, "sortBy": "relevance"}, timeout=30,
                          headers=UA)
            r.raise_for_status()
            for e in ET.fromstring(r.text).findall("a:entry", ATOM):
                url = (e.findtext("a:id", "", ATOM) or "").strip()
                if url and url not in seen:
                    seen.add(url)
                    out.append({"title": " ".join((e.findtext("a:title", "", ATOM) or "").split()), "url": url,
                                "date": (e.findtext("a:published", "", ATOM) or "")[:10],
                                "text": " ".join((e.findtext("a:summary", "", ATOM) or "").split())[:600]})
        except Exception as ex:  # noqa: BLE001  (no evidence: the critique still runs, and says so)
            log.warning("arxiv search failed (%s): %s", q, ex)
        if len(out) >= 6:
            break
        time.sleep(3)  # arXiv asks for at most one request every three seconds
    return out


def _hn(terms: list[str], n: int) -> list[dict]:
    out = []
    for k in (3, 2):
        if len(terms) < k:
            continue
        try:
            r = httpx.get(HN, params={"query": " ".join(terms[:k]), "tags": "story", "hitsPerPage": n},
                          timeout=20, headers=UA)
            r.raise_for_status()
            for h in r.json().get("hits", []):
                if re.search(r"who is hiring|who wants to be hired|freelancer\?", h.get("title") or "", re.I):
                    continue
                title = h.get("title") or h.get("story_title") or ""
                text = re.sub(r"<[^>]+>", " ", h.get("comment_text") or h.get("story_text") or "")
                out.append({"title": title, "url": f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                            "date": (h.get("created_at") or "")[:10], "text": " ".join(text.split())[:400],
                            "points": h.get("points") or 0})
        except Exception as ex:  # noqa: BLE001
            log.warning("hn search failed: %s", ex)
        if len(out) >= 5:
            break
    return out


def _github(terms: list[str], n: int) -> list[dict]:
    for k in (3, 2):
        if len(terms) < k:
            continue
        try:
            r = httpx.get(GITHUB, params={"q": " ".join(terms[:k]), "sort": "stars", "per_page": n}, timeout=20,
                          headers={**UA, "Accept": "application/vnd.github+json"})
            r.raise_for_status()
            items = r.json().get("items", [])
            if items:
                return [{"title": f"{i['full_name']} ({i['stargazers_count']} stars)", "url": i["html_url"],
                         "date": (i.get("pushed_at") or "")[:10], "text": (i.get("description") or "")[:300]}
                        for i in items]
        except Exception as ex:  # noqa: BLE001
            log.warning("github search failed: %s", ex)
    return []


def evidence(kind: str, idea: dict, n: int = 10) -> list[dict]:
    terms = _terms(idea) if kind == "research" else _title_terms(idea)
    if kind == "research":
        out = _arxiv(terms, n)
        out.sort(key=lambda p: p["date"], reverse=True)
    elif kind == "startup":
        out = _hn(terms, n)
    else:
        out = _github(terms, 8) + _hn(terms, 6)
    return out[:n + 4]


# ---------- running and storing ----------

def web_checked(raw: str) -> bool:
    """A verdict written with a full web search: a local re-run would be weaker, so it isn't replaced."""
    try:
        by = json.loads(raw or "{}").get("by", "")
    except ValueError:
        return False
    return "web search" in by and "no web search" not in by


CROWD_NOTE = ("\nYOUR RULE: YC funds founders who find an unserved problem, not ones who out-spend a funded company. "
              "If a funded company, big lab or crowded field already owns the core of this idea, say so by name and rate "
              "the competition dimension at its worst; never give the top verdict to a crowded idea.")


def crowd_rule(kind: str, out: dict) -> dict:
    """Unserved problems only: a crowded idea is marked crowded and never gets the top verdict."""
    dims = out.get("dimensions") or {}
    sig = lambda k: (dims.get(k) or {}).get("signal") if isinstance(dims.get(k), dict) else dims.get(k)  # noqa: E731
    if kind == "research":
        crowded, top, down = sig("landscape") == "Crowded", ("PURSUE",), "REFINE"
    elif kind == "hackathon":
        crowded, top, down = sig("originality") == "Overdone", ("BUILD",), "TWEAK"
    elif kind == "startup":
        try:
            crowded = int(sig("competition")) < 40
        except (TypeError, ValueError):
            crowded = False
        top, down = ("PURSUE", "TEST"), "PIVOT"
    else:
        return out
    out["crowded"] = 1 if crowded else 0
    if crowded and out.get("verdict") in top:
        out["verdict"] = down
        out["reasoning"] = ("Crowded: a funded company or crowded field owns this, and the rule is unserved "
                            "problems only. " + (out.get("reasoning") or ""))
    return out


def critique(iid: str, force: bool = False) -> dict:
    """Runs the critic for the idea's kind and stores the result on it."""
    from . import ideas  # ideas imports this module for shape()
    if not llm.enabled():
        raise llm.Unavailable("no writing model configured (AUTOMA_LLM=none)")
    with db.conn() as c:
        r = c.execute("SELECT * FROM ideas WHERE id=?", (iid,)).fetchone()
    if not r:
        raise KeyError(iid)
    kind = r["kind"]
    if kind not in CRITICS:
        raise ValueError(f"no critic for {kind} ideas")
    if web_checked(r["critique"]) and not force:
        raise PermissionError("this idea has a web-searched verdict; a local re-run would be weaker")
    cfg = CRITICS[kind]
    idea = dict(r)
    idea["tags"] = json.loads(idea["tags"] or "[]")
    found = evidence(kind, idea)
    text = "\n".join(f"{k.upper()}: {idea[k]}" for k in ("title", *ideas.TEXT_FIELDS) if idea.get(k))
    ev = "\n".join(f"- [{e['date']}] {e['title']} ({e['url']}): {e['text']}" for e in found) or \
        f"({cfg['evidence']} returned nothing: say the evidence is unchecked)"
    context = f"{ideas._about_you()[:5000]}\n\nTHE IDEA\n{text}\n\nEVIDENCE FROM {cfg['evidence'].upper()}\n{ev}"
    notes = profile_mod.load().get("ideas_context", "")
    out = llm.complete(cfg["system"], context, cfg["guide"] + CROWD_NOTE + (f"\nTHE PERSON'S NOTES: {notes}" if notes else ""), schema=_schema(kind), max_tokens=3000) or {}
    if kind == "startup":  # the verdict follows the scoring algorithm, not the model's mood
        out["score"], out["verdict"] = startup_score(out.get("dimensions") or {})
    if out.get("verdict") not in cfg["verdicts"]:
        raise ValueError("the writing model returned no verdict")
    crowd_rule(kind, out)
    out["papers"] = [{k: e[k] for k in ("title", "url", "date")} for e in found[:6]]
    out["by"] = f"{llm.name()} · {cfg['evidence']} only, no web search"
    out["at"] = db.now()
    save(iid, out)
    log.info("critic: %s -> %s", iid, out["verdict"])
    return out


def save(iid: str, crit: dict) -> None:
    with db.conn() as c:
        c.execute("UPDATE ideas SET critique=?, updated_at=? WHERE id=?", (json.dumps(crit), db.now(), iid))


def shape(raw: str, kind: str) -> dict | None:
    """The stored critique as the app shows it: dimensions in order, with their labels."""
    cfg = CRITICS.get(kind)
    try:
        d = json.loads(raw or "")
    except ValueError:
        return None
    if not cfg or not isinstance(d, dict) or d.get("verdict") not in cfg["verdicts"]:
        return None
    dims = d.get("dimensions") or {}
    d["dimensions"] = [{"key": k, "label": label, "signal": str((dims.get(k) or {}).get("signal", "")),
                        "note": (dims.get(k) or {}).get("note", "")} for k, label, _ in cfg["dims"]]
    d["evidence"] = cfg["evidence"]
    return d
