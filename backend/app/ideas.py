"""Ideas to pursue: startups, hackathon projects, GitHub projects and things to learn, ranked for you.

Each idea has 1-10 scores on its kind's rubric; the total (0-100) is their weighted average:
  startup    market, why now, founder fit (you specifically), moat, buildable by you now, YC fit
  hackathon  demo wow, buildable in 36 h, fit, impact
  github     star potential, career signal for your focus track, fit, buildable
  learn      gets you interviews in your lanes, fast to learn, fit, grad-school value (courses and skills)
  research   acceptance odds at its target venue, novelty, doable by you, fit, payoff. Each paper pairs with an
             R&D path, tagged pair:github (an open-source release that earns stars) or pair:startup (a company
             that could raise funding), so the work pays off twice.

Sources: a curated list (ideas_seed.json, written from your projects and research), ideas you add yourself, and
new ones the writing model drafts on request from your profile. Model scores are its estimates, so generated ideas
are marked and you can re-score any idea by hand.
"""
import hashlib
import json
import logging
import re
import threading
import time
from pathlib import Path

from . import config, critic, db, llm, profile as profile_mod

log = logging.getLogger("automa.ideas")
# what the writing model is doing right now, for the app's progress line: one entry per kind or idea id
JOBS: dict[str, dict] = {}
_LLM = threading.Lock()  # one local-model job at a time: parallel ones just slow each other down
# Your curated list lives with your data (git-ignored); a bundled one next to this file is the fallback.
SEED = next((p for p in (config.DATA / "ideas_seed.json", Path(__file__).with_name("ideas_seed.json")) if p.exists()),
            config.DATA / "ideas_seed.json")
KINDS = ("startup", "hackathon", "github", "learn", "research")
RUBRIC = {
    "startup": {"market": 0.20, "why_now": 0.15, "founder_fit": 0.25, "moat": 0.15, "buildability": 0.15,
                "yc_fit": 0.10},
    "hackathon": {"wow": 0.30, "buildability": 0.30, "founder_fit": 0.20, "impact": 0.20},
    "github": {"stars": 0.35, "career": 0.30, "founder_fit": 0.15, "buildability": 0.20},
    "learn": {"internship": 0.35, "speed": 0.25, "founder_fit": 0.15, "grad": 0.25},
    # odds = acceptance at the venue named in f1_note: a workshop or Datasets & Benchmarks track scores higher
    # than a main track. payoff = what the paired release or startup earns on top of the paper.
    "research": {"odds": 0.30, "novelty": 0.20, "feasible": 0.20, "founder_fit": 0.15, "payoff": 0.15},
}
LABELS = {"market": "Market", "why_now": "Why now", "founder_fit": "Fit for you", "moat": "Moat",
          "buildability": "Buildable", "yc_fit": "YC fit", "wow": "Demo wow", "impact": "Impact",
          "stars": "Star potential", "career": "Career signal", "internship": "Gets interviews",
          "speed": "Fast to learn", "grad": "Grad school", "odds": "Acceptance odds", "novelty": "Novelty",
          "feasible": "Doable by you", "payoff": "Stars / funding"}
TEXT_FIELDS = ("pitch", "problem", "why_now", "edge", "first_step", "competition", "risks", "f1_note")
# your lanes (biosignal, audio / DSP, medical devices, imaging, neuro): small tiebreak bonus
FOCUS_TAGS = {"biosignal", "wearables", "audio", "speech", "dsp", "medtech", "imaging", "health", "neuro", "eeg"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS ideas (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL,
    pitch TEXT DEFAULT '', problem TEXT DEFAULT '', why_now TEXT DEFAULT '', edge TEXT DEFAULT '',
    first_step TEXT DEFAULT '', competition TEXT DEFAULT '', risks TEXT DEFAULT '', f1_note TEXT DEFAULT '',
    tags TEXT DEFAULT '[]', scores TEXT DEFAULT '{}', score REAL DEFAULT 0,
    source TEXT DEFAULT 'curated',  -- curated | generated | you
    status TEXT DEFAULT '',         -- '', saved, doing, done, hidden
    comment TEXT DEFAULT '', first_seen INTEGER NOT NULL, updated_at INTEGER NOT NULL,
    critique TEXT DEFAULT ''        -- the Idea Critic's verdict (critic.py), JSON
);
"""


def init() -> None:
    with db.conn() as c:
        c.executescript(SCHEMA)
        if "critique" not in {r[1] for r in c.execute("PRAGMA table_info(ideas)")}:
            c.execute("ALTER TABLE ideas ADD COLUMN critique TEXT DEFAULT ''")
    seed()


def total(kind: str, scores: dict, tags: list | None = None) -> float:
    """0-100: the weighted average of the rubric scores (missing ones count as 5), +2 for your focus track."""
    rub = RUBRIC.get(kind, RUBRIC["startup"])
    avg = sum(w * max(1.0, min(10.0, float(scores.get(k, 5)))) for k, w in rub.items())
    bonus = 2 if FOCUS_TAGS & {t.lower() for t in (tags or [])} else 0
    return round(min(100.0, avg * 10 + bonus), 1)


def _id(kind: str, title: str) -> str:
    return f"{kind}-" + hashlib.sha1(re.sub(r"\W+", " ", title.lower()).strip().encode()).hexdigest()[:10]


def _upsert(c, idea: dict, source: str, refresh: bool = True) -> bool:
    kind = idea.get("kind") if idea.get("kind") in KINDS else "startup"
    iid = idea.get("id") or _id(kind, idea["title"])
    tags = [str(t) for t in idea.get("tags") or []][:8]
    scores = {k: v for k, v in (idea.get("scores") or {}).items() if k in RUBRIC[kind]}
    vals = {f: str(idea.get(f, "") or "")[:1200] for f in TEXT_FIELDS}
    row = c.execute("SELECT source, critique FROM ideas WHERE id=?", (iid,)).fetchone()
    crit = idea.get("critique")
    if crit and (not row or _newer(crit, row["critique"])):  # a newer curated critique wins; a newer re-run stays
        c.execute("UPDATE ideas SET critique=? WHERE id=?", (json.dumps(crit), iid)) if row else None
    if row:
        if refresh and row["source"] == source:  # newer research refreshes the text, keeps your status and notes
            c.execute(f"UPDATE ideas SET kind=?, title=?, {', '.join(f + '=?' for f in TEXT_FIELDS)}, tags=?, scores=?,"
                      " score=?, updated_at=? WHERE id=?",
                      (kind, idea["title"][:200], *vals.values(), json.dumps(tags), json.dumps(scores),
                       total(kind, scores, tags), db.now(), iid))
        return False
    c.execute(f"INSERT INTO ideas(id, kind, title, {', '.join(TEXT_FIELDS)}, tags, scores, score, source, first_seen,"
              f" updated_at) VALUES({', '.join('?' * (len(TEXT_FIELDS) + 9))})",
              (iid, kind, idea["title"][:200], *vals.values(), json.dumps(tags), json.dumps(scores),
               total(kind, scores, tags), source, db.now(), db.now()))
    if crit:
        c.execute("UPDATE ideas SET critique=? WHERE id=?", (json.dumps(crit), iid))
    return True


def _newer(crit: dict, stored: str) -> bool:
    try:
        return int(crit.get("at", 0)) > int(json.loads(stored or "{}").get("at", 0))
    except (ValueError, TypeError, AttributeError):
        return True


def seed() -> int:
    """Loads the curated list (re-run whenever ideas_seed.json changes)."""
    if not SEED.exists():
        return 0
    stamp = SEED.stat().st_mtime
    if db.kv_get("ideas_seed_mtime", 0) == stamp:
        return 0
    n = 0
    with db.conn() as c:
        for idea in json.loads(SEED.read_text(encoding="utf-8")).get("ideas", []):
            if idea.get("title"):
                n += _upsert(c, idea, "curated")
    db.kv_set("ideas_seed_mtime", stamp)
    return n


def listing(kind: str = "", view: str = "all", q: str = "") -> list[dict]:
    where, args = [], []
    if kind in KINDS:
        where.append("kind=?")
        args.append(kind)
    if view in ("saved", "doing", "done", "hidden"):
        where.append("status=?")
        args.append(view)
    else:
        where.append("status<>'hidden'")
    if view == "new":  # drafted or reworked in the last 2 weeks, newest first
        where.append("source='generated' AND first_seen>?")
        args.append(db.now() - 14 * 86400)
    if q:
        where.append("(title LIKE ? OR pitch LIKE ? OR tags LIKE ? OR edge LIKE ?)")
        args += [f"%{q}%"] * 4
    # crowded ideas sink (your rule: unserved problems only): a crowded critic verdict costs 30 points
    crowd = ("(CASE WHEN json_extract(critique, '$.crowded') = 1 THEN 30 ELSE 0 END)")
    order = "first_seen DESC, score DESC" if view == "new" else f"score - {crowd} DESC, title"
    with db.conn() as c:
        rows = c.execute(f"SELECT * FROM ideas WHERE {' AND '.join(where)} ORDER BY {order} LIMIT 300",
                         args).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["tags"], d["scores"] = json.loads(d["tags"] or "[]"), json.loads(d["scores"] or "{}")
        d["critique"] = critic.shape(d.get("critique") or "", d["kind"])
        d["rubric"] = [{"key": k, "label": LABELS[k], "weight": w, "value": d["scores"].get(k)}
                       for k, w in RUBRIC[d["kind"]].items()]
        out.append(d)
    return out


def set_status(iid: str, status: str, comment: str = "") -> bool:
    with db.conn() as c:
        cur = c.execute("UPDATE ideas SET status=?, comment=CASE WHEN ?<>'' THEN ? ELSE comment END, updated_at=? "
                        "WHERE id=?", (status, comment, comment, db.now(), iid))
    return cur.rowcount > 0


def rescore(iid: str, scores: dict) -> dict | None:
    """Your own judgment replaces the estimate, dimension by dimension."""
    with db.conn() as c:
        r = c.execute("SELECT kind, scores, tags FROM ideas WHERE id=?", (iid,)).fetchone()
        if not r:
            return None
        cur = json.loads(r["scores"] or "{}")
        cur.update({k: max(1, min(10, int(v))) for k, v in scores.items() if k in RUBRIC[r["kind"]]})
        s = total(r["kind"], cur, json.loads(r["tags"] or "[]"))
        c.execute("UPDATE ideas SET scores=?, score=?, updated_at=? WHERE id=?", (json.dumps(cur), s, db.now(), iid))
    return {"scores": cur, "score": s}


# ---------- the writing model ----------

def _about_you() -> str:
    """What the model knows about you: your profile's interests and the general resume's text."""
    import docx
    p = profile_mod.load()
    try:
        resume = "\n".join(profile_mod.resume_paragraphs(p["resume"]["master_docx"]))
    except Exception:  # noqa: BLE001
        resume = ""
    interests = ", ".join(k for k, w in sorted(p.get("interests", {}).items(), key=lambda kv: -kv[1])[:25])
    about = p.get("about") or "A student looking for internships (see the resume)."
    notes = f"\nTHE PERSON'S NOTES\n{p['ideas_context']}" if p.get("ideas_context") else ""
    return f"ABOUT THE PERSON\n{about}\nInterests: {interests}{notes}\n\nRESUME\n{resume[:7000]}"


def _schema(kind: str) -> dict:
    props = {"title": {"type": "string"}, **{f: {"type": "string"} for f in TEXT_FIELDS},
             "tags": {"type": "array", "items": {"type": "string"}},
             "scores": {"type": "object", "properties": {k: {"type": "integer"} for k in RUBRIC[kind]},
                        "required": list(RUBRIC[kind])}}
    item = {"type": "object", "properties": props, "required": ["title", "pitch", "edge", "first_step", "scores"]}
    return {"type": "object", "properties": {"ideas": {"type": "array", "items": item}}, "required": ["ideas"]}


# Your rule for every list (startups, hackathons, GitHub, research): go where the crowd isn't.
UNSERVED = ("THE RULE: YC funds founders who find an unserved problem, not ones who out-spend a funded company. "
            "Only propose ideas where no well-funded company, big lab or crowded field already owns the core. Prefer "
            "users and niches they ignore (clinical voice loss, accessibility, low-cost hardware, open benchmarks, "
            "tooling the field lacks). In 'competition', name the closest funded player and say exactly why this "
            "problem is still unserved; if it is not, do not propose it.\n")

GUIDE = {
    "startup": "startup ideas a YC partner would fund: a painful problem, a clear buyer, a reason it works now, and "
               "a reason THIS founder wins. Score market, why_now, founder_fit, moat, buildability (can this "
               "sophomore build a working version in 3 months), yc_fit.",
    "hackathon": "hackathon projects buildable in 36 hours by one or two people that demo live and win health, "
                 "accessibility, neurotech or science tracks. Score wow, buildability, founder_fit, impact.",
    "github": "open-source projects likely to earn many GitHub stars AND signal expertise for neuro / biosignal / "
              "health / physics internships. THE PLAN: one main project (see the person's notes) plus "
              "bridges that reuse the same pipeline (sensor, filtering, on-device model, int8) on a NEW signal; "
              "no unrelated domains or demos. Each idea must say which pipeline step it reuses. Score stars, "
              "career, founder_fit, buildability.",
    "learn": "courses, books or skills (free or cheap, with the exact resource to start) that would most help this "
             "person land signal-processing / algorithm internships at health, wearable, hearing / audio and "
             "medical-device companies. Put why it matters in 'problem', which postings ask for it in 'why_now', "
             "what the person already has in 'edge', the first resource in 'first_step', more resources in "
             "'competition', pitfalls in 'risks', and the time it takes in 'f1_note'. Score internship, speed, "
             "founder_fit, grad.",
    "research": "research papers this person could realistically get accepted at NeurIPS, ICML, ICLR, their "
                "workshops or Datasets & Benchmarks tracks, or the best-fitting specialist venue (Interspeech, "
                "ICASSP, EMBC, CHI, ASSETS, UIST), built on the person's real projects. Each paper must pair with an "
                "R&D path: an open-source release that earns GitHub stars, or a startup that could raise funding. "
                "Add the tag 'pair:github' or 'pair:startup' and name the release or company in 'pitch'. Put the "
                "research question and hypothesis in 'problem', the gap in recent work in 'why_now', what the "
                "person already has in 'edge', the first experiment in 'first_step', the closest prior work in "
                "'competition', reviewer objections and ethics needs (IRB for human data) in 'risks', and the "
                "target venue, track and deadline in 'f1_note'. Score odds (acceptance at that venue: a solo "
                "undergraduate's NeurIPS main-track paper is 2-3, a strong workshop paper 6-7), novelty, feasible "
                "(one undergraduate, limited compute, about 4-6 months), founder_fit, payoff.",
}


def _job(key: str, **kw) -> None:
    JOBS[key] = {**JOBS.get(key, {}), **kw, "at": int(time.time())}


def jobs() -> dict:
    """Running and recently finished model jobs (the last 30 minutes)."""
    now = time.time()
    return {k: v for k, v in JOBS.items() if v.get("state") == "running" or now - v.get("at", 0) < 1800}


def lessons(kind: str) -> str:
    """What the critic has already said about this kind of idea: the patterns to avoid and the directions to keep,
    so new drafts don't repeat ideas that were dropped for the same reason."""
    if kind not in critic.CRITICS:
        return ""
    bad, good, crowded = [], [], []
    with db.conn() as c:
        rows = c.execute("SELECT title, critique, status FROM ideas WHERE kind=? AND critique<>''", (kind,)).fetchall()
    for r in rows:
        try:
            cr = json.loads(r["critique"])
        except ValueError:
            continue
        v = cr.get("verdict", "")
        if cr.get("crowded"):  # a funded company or crowded field owns it: avoid the whole space, not just the idea
            crowded.append(f"- {r['title']}: {(cr.get('against') or cr.get('reasoning') or '')[:220]}")
        elif v in ("DROP", "KILL", "SKIP") or r["status"] == "hidden":
            bad.append(f"- {r['title']}: {(cr.get('against') or cr.get('reasoning') or '')[:220]}")
        elif v in ("PURSUE", "BUILD", "TEST", "PIVOT", "REFINE", "TWEAK"):
            good.append(f"- {r['title']} ({v}): {(cr.get('next_question') or cr.get('nugget') or '')[:200]}")
    out = ""
    if crowded:
        out += ("CROWDED SPACES (a funded company or crowded field owns them); stay out of these spaces entirely, "
                "including variations:\n" + "\n".join(crowded[:12]) + "\n")
    if bad:
        out += "THE CRITIC REJECTED THESE; don't propose anything that fails the same way:\n" + "\n".join(bad[:12]) + "\n"
    if good:
        out += "DIRECTIONS THE CRITIC SAW PROMISE IN (go further, don't copy):\n" + "\n".join(good[:10]) + "\n"
    return out


def _review(ids: list[str], key: str) -> None:
    """The local critic on each new idea, so nothing reaches you unreviewed."""
    for k, iid in enumerate(ids, 1):
        _job(key, step=f"reviewing {k} of {len(ids)}")
        try:
            critic.critique(iid)
        except Exception as e:  # noqa: BLE001  (the idea stays, just without a verdict)
            log.warning("ideas: review of %s failed: %s", iid, e)


def generate(kind: str = "startup", n: int = 5, review: bool = True) -> dict:
    """Drafts n new ideas of one kind with the writing model (duplicates skipped), learning from the critic's past
    verdicts, then runs the critic on each draft."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    if not llm.enabled():
        raise llm.Unavailable("no writing model configured (AUTOMA_LLM=none)")
    _job(kind, state="running", step="waiting for the model", added=0, error="")
    with _LLM:
        try:
            return _generate(kind, n, review)
        except Exception as e:  # noqa: BLE001
            log.warning("ideas: drafting %s failed: %s", kind, e)
            _job(kind, state="failed", error=str(e)[:200])
            return {"kind": kind, "added": 0, "error": str(e)[:200]}


def _generate(kind: str, n: int, review: bool) -> dict:
    _job(kind, step=f"drafting {n} ideas")
    with db.conn() as c:
        have = [r["title"] for r in c.execute("SELECT title FROM ideas WHERE kind=?", (kind,))]
    prompt = (f"Propose {n} NEW {GUIDE[kind]}\n{UNSERVED}{lessons(kind)}Use only real facts from the resume for 'edge' (never invent "
              f"experience). Name real competitors in 'competition' if you know them, else say 'unknown: check'. "
              f"Scores are integers 1-10; be harsh: most ideas are 4-7, and a crowded market scores moat <= 4. "
              f"For startups, f1_note says what the F-1 visa allows (unpaid research and open source are fine; "
              f"working on a company needs CPT or OPT; ask the school's DSO). Skip anything like these existing "
              f"ideas: {'; '.join(have)[:3000]}")
    out = llm.complete("You are a blunt YC partner and research mentor. Reply in JSON.", _about_you(), prompt,
                       schema=_schema(kind), max_tokens=5000)
    new_ids = []
    with db.conn() as c:
        for idea in (out or {}).get("ideas", [])[:n]:
            if not idea.get("title") or any(_similar(idea["title"], h) for h in have):
                continue
            idea["kind"] = kind
            if _upsert(c, idea, "generated", refresh=False):
                new_ids.append(_id(kind, idea["title"]))
                have.append(idea["title"])
    log.info("ideas: generated %d %s ideas", len(new_ids), kind)
    _job(kind, added=len(new_ids))
    if review and kind in critic.CRITICS:
        _review(new_ids, kind)
    _job(kind, state="done", step="")
    return {"kind": kind, "added": len(new_ids), "ids": new_ids}


ACT = {"REFINE": "refine", "PIVOT": "pivot", "TWEAK": "tweak"}
HOW = {
    "refine": "Keep the core question but fix every weakness the critic named: sharpen the claim, add the missing "
              "baseline or comparison, and make the first experiment the critic's suggested test.",
    "pivot": "Keep what the critic called the strongest case FOR, and change what sank it: a different buyer, wedge, "
             "market or business model, as the critic's reasoning suggests. The new version must answer the "
             "strongest case AGAINST.",
    "tweak": "Keep the build, but change what the judges' check flagged: make the 30-second demo moment unmistakable, "
             "cut the risky parts, and make it fresh where it said it has been seen before.",
}


def rework(iid: str) -> dict:
    """Applies the critic's verdict: a REFINE / PIVOT / TWEAK becomes a new version of the idea written from the
    critique, reviewed in turn. The original is kept under Hidden with a note pointing to the new one."""
    if not llm.enabled():
        raise llm.Unavailable("no writing model configured (AUTOMA_LLM=none)")
    with db.conn() as c:
        r = c.execute("SELECT * FROM ideas WHERE id=?", (iid,)).fetchone()
    if not r:
        raise KeyError(iid)
    idea, kind = dict(r), r["kind"]
    cr = json.loads(idea.get("critique") or "{}")
    how = HOW.get(ACT.get(cr.get("verdict", ""), ""), HOW["refine"])
    _job(iid, state="running", step="waiting for the model", new_id="", new_title="", error="")
    with _LLM:
        try:
            _job(iid, step="rewriting it from the critique")
            text = "\n".join(f"{k.upper()}: {idea[k]}" for k in ("title", *TEXT_FIELDS) if idea.get(k))
            crit = "\n".join(f"{k.upper()}: {cr[k]}" for k in ("verdict", "reasoning", "nugget", "for", "against",
                                                               "next_question") if cr.get(k))
            dims = "\n".join(f"- {k}: {v.get('signal')} ({v.get('note', '')})" if isinstance(v, dict) else f"- {k}: {v}"
                             for k, v in (cr.get("dimensions") or {}).items())
            schema = _schema(kind)["properties"]["ideas"]["items"]
            out = llm.complete(
                "You are a blunt YC partner and research mentor. Reply in JSON.", _about_you(),
                f"Write the next version of this {kind} idea. {how}\nGive it a NEW title that says what changed. "
                f"Use only real facts from the resume for 'edge'. Scores 1-10, harsh.\n\nTHE IDEA\n{text}\n\n"
                f"THE CRITIC'S VERDICT\n{crit}\n{dims}\n\n{UNSERVED}{GUIDE.get(kind, '')}",
                schema=schema, max_tokens=3000) or {}
            if not out.get("title"):
                raise ValueError("the writing model returned no idea")
            if _similar(out["title"], idea["title"]) and out["title"].strip().lower() == idea["title"].strip().lower():
                out["title"] += " (v2)"
            out["kind"] = kind
            out["tags"] = [*(out.get("tags") or [])[:6], "reworked"]
            with db.conn() as c:
                _upsert(c, out, "generated", refresh=False)
                new_id = _id(kind, out["title"])
                c.execute("UPDATE ideas SET status='saved', comment=? WHERE id=?",
                          (f"Reworked from “{idea['title']}” after its {cr.get('verdict', '')} verdict", new_id))
                c.execute("UPDATE ideas SET status='hidden', comment=?, updated_at=? WHERE id=?",
                          (f"Reworked into “{out['title']}”", db.now(), iid))
            _job(iid, new_id=new_id, new_title=out["title"])
            if kind in critic.CRITICS:
                _review([new_id], iid)
            _job(iid, state="done", step="")
            log.info("ideas: reworked %s -> %s", iid, new_id)
            return {"id": new_id, "title": out["title"]}
        except Exception as e:  # noqa: BLE001
            log.warning("ideas: rework of %s failed: %s", iid, e)
            _job(iid, state="failed", error=str(e)[:200])
            return {"error": str(e)[:200]}


def weekly() -> dict:
    """Sunday: three fresh, reviewed ideas of each kind, so the list keeps moving without asking."""
    if not llm.enabled():
        return {"ok": False}
    return {k: generate(k, 3).get("added", 0) for k in ("research", "startup", "hackathon", "github")}


def add_own(kind: str, title: str, pitch: str = "", score_with_model: bool = True) -> dict:
    """Your own idea; the writing model scores it on the rubric when one is configured."""
    kind = kind if kind in KINDS else "startup"
    idea = {"kind": kind, "title": title.strip(), "pitch": pitch.strip(), "scores": {}, "tags": []}
    if score_with_model and llm.enabled():
        schema = _schema(kind)["properties"]["ideas"]["items"]
        try:
            filled = llm.complete(
                "You are a blunt YC partner and research mentor. Reply in JSON.", _about_you(),
                f"Evaluate this {kind} idea for this person. Keep the title. Fill every field honestly (use only "
                f"real facts from the resume for 'edge'); scores 1-10, harsh.\nTITLE: {title}\nPITCH: {pitch}",
                schema=schema, max_tokens=2500)
            idea.update({k: v for k, v in (filled or {}).items() if k != "title" and v})
            idea["pitch"] = pitch.strip() or idea.get("pitch", "")
        except Exception as e:  # noqa: BLE001  (saved unscored: still useful)
            log.warning("idea scoring failed: %s", e)
    with db.conn() as c:
        _upsert(c, idea, "you", refresh=False)
        iid = _id(kind, idea["title"])
        c.execute("UPDATE ideas SET status='saved' WHERE id=?", (iid,))
    return {"id": iid, "scored": bool(idea.get("scores"))}


def _similar(a: str, b: str) -> bool:
    wa, wb = set(re.findall(r"[a-z]{4,}", a.lower())), set(re.findall(r"[a-z]{4,}", b.lower()))
    return bool(wa and wb) and len(wa & wb) / min(len(wa), len(wb)) >= 0.6
