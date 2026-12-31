"""HTTP API the phone app talks to. Run: uvicorn app.main:app --host 0.0.0.0 --port 8787"""
import hashlib
import json
import logging
import re
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import BackgroundTasks, Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import assistance, answers, applier, config, critic, db, essay_flow, events, essays, github, ideas, llm, mail, matching, network, notify, opportunities, pipeline, profile, questions, recruiter, sources, upcoming

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
# httpx logs every request URL at INFO, and Apify / SerpApi put your API keys in the URL: keep them out of the log
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


class _Redact(logging.Filter):
    """Mask API keys in anything logged (an exception can quote a request URL that carries one)."""
    KEY = re.compile(r"((?:token|api_key|key)=)[A-Za-z0-9_\-]{12,}|apify_api_[A-Za-z0-9]{10,}")

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        if self.KEY.search(msg):
            record.msg, record.args = self.KEY.sub(lambda m: (m.group(1) or "") + "<redacted>", msg), ()
        return True


for _h in logging.getLogger().handlers:
    _h.addFilter(_Redact())
log = logging.getLogger("automa.api")
app = FastAPI(title="Automa AI")


def auth(authorization: str = Header(default=""), t: str = ""):
    # `t` lets the phone open PDFs/screenshots in the system viewer, which can't send headers.
    if not config.API_TOKEN or (authorization != f"Bearer {config.API_TOKEN}" and t != config.API_TOKEN):
        raise HTTPException(401, "bad token")


A = [Depends(auth)]
# The laptop sleeps, so a run due during sleep must still happen on wake (the default grace is 1 s, which
# silently skipped discovery for days), and restarts must not push discovery another 6 h out.
scheduler = BackgroundScheduler(job_defaults={"misfire_grace_time": None, "coalesce": True})


@app.on_event("startup")
def startup():
    db.init()
    opportunities.init()  # table + the researched list
    ideas.init()  # table + the curated startup / hackathon / GitHub ideas
    events.init()  # San Francisco events from Luma
    profile.load()
    pipeline.recover_interrupted()
    with db.conn() as c:  # day-one questions so the first applications don't stall
        for key, q, opts in answers.seed_questions():
            old = c.execute("SELECT question FROM answers WHERE key=?", (key,)).fetchone()
            if (not old or answers.misread(key, old["question"])) and \
               not c.execute("SELECT 1 FROM inbox WHERE answer_key=? AND resolved=0", (key,)).fetchone():
                c.execute("INSERT INTO inbox(kind,answer_key,title,body,options,created_at) VALUES(?,?,?,?,?,?)",
                          ("question", key, q, "Asked on most applications. Answer once, reused forever.",
                           json.dumps(opts), db.now()))
    # a restart doesn't re-run discovery (it hogs the CPU for minutes) unless the last run is 6 h old
    last = db.kv_get("last_discover", 0)
    first = max(datetime.now() + timedelta(minutes=2), datetime.fromtimestamp(last) + timedelta(hours=6))
    scheduler.add_job(pipeline.discover_and_rank, "interval", hours=6, id="discover", max_instances=1,
                      next_run_time=first)
    scheduler.add_job(pipeline.process_queue, "interval", minutes=20, id="apply", max_instances=1)
    scheduler.add_job(pipeline.daily_upcoming, "cron", hour=8, id="upcoming", max_instances=1)
    scheduler.add_job(pipeline.check_closed, "cron", hour="7,13,19", id="closed", max_instances=1)
    # LinkedIn applicant counts go stale within a day: re-read them for the deck's top cards and your drafts,
    # 40 an hour (each one every 3 h): LinkedIn rate-limits bigger bursts
    scheduler.add_job(pipeline.refresh_applicants, "interval", hours=1, id="applicants", max_instances=1,
                      next_run_time=datetime.now() + timedelta(minutes=5))
    # people: a new LinkedIn export in Downloads is imported within 30 min; public searches run once a week
    scheduler.add_job(network.auto_import, "interval", minutes=30, id="network_import", max_instances=1)
    scheduler.add_job(network.weekly, "cron", day_of_week="sun", hour=10, id="network", max_instances=1)
    # fellowships & grants: pages checked daily (closed / opened / deadline), new ones searched on Saturdays
    scheduler.add_job(opportunities.check_pages, "cron", hour=7, minute=30, id="opps_check", max_instances=1)
    scheduler.add_job(opportunities.weekly, "cron", day_of_week="sat", hour=10, id="opps_search", max_instances=1)
    # events in San Francisco (Luma via Apify): weekly, Sunday morning. Also a check soon after every start:
    # it runs the first search, or brings in a finished search that a restart cut off (no new charge)
    # fresh ideas each week, reviewed by the critic (the local model: about 20 minutes, Sunday before noon)
    scheduler.add_job(ideas.weekly, "cron", day_of_week="sun", hour=11, id="ideas_weekly", max_instances=1)
    # the recruiter check on the top of the deck: soon after start, then every 2 hours (new jobs arrive every 6)
    scheduler.add_job(recruiter.run, "interval", hours=2, id="recruiter", max_instances=1,
                      next_run_time=datetime.now() + timedelta(minutes=3))
    scheduler.add_job(events.weekly, "cron", day_of_week="sun", hour=9, id="events", max_instances=1,
                      next_run_time=datetime.now() + timedelta(minutes=2))
    if mail.enabled():
        scheduler.add_job(pipeline.check_mail, "interval", minutes=30, id="mail", max_instances=1)
    scheduler.start()


@app.get("/health")
def health():
    return {"ok": True}


# ---------- feed (the swipe deck) ----------
@app.get("/feed", dependencies=A)
def feed(limit: int = 20, min_score: float = 0):
    with db.conn() as c:
        taken, roles = pipeline.focus_state(c)
        # fit and focus blended: each step of priority (tier, then your lane list) costs 40 points of fit, so your
        # lanes still lead, but a 97 ML role no longer waits behind every 61 in a lane (priority-first ordering put
        # the whole top of the deck in the 60s-70s). One card per role (the same role is often posted per city).
        # A strong match (85+) at a company that isn't a crowded big name skips the penalty, wherever it is.
        # Good matches posted in the last week come first: applying in the first days is what gets read.
        rows = c.execute("SELECT *, MAX(score) FROM jobs WHERE swipe='' AND active=1 AND score>=? "
                         f"GROUP BY company, title ORDER BY ({matching.fresh_sql()} AND {matching.good_sql()}) DESC, "
                         "(score >= 60 OR json_extract(features, '$.priority') < 1) DESC, "
                         "score - 40 * (CASE WHEN score >= 85 AND COALESCE(json_extract(features, '$.tier'), 3) <= 2 AND COALESCE(json_extract(features, '$.crowded'), 1) < 0.5 THEN 0 "
                         "ELSE COALESCE(json_extract(features, '$.priority'), json_extract(features, '$.tier'), 3) - 1 END) DESC "
                         "LIMIT ?", (min_score, limit * 10)).fetchall()
    out = []
    for r in rows:
        ck, rk = matching.company_key(r["company"]), matching.role_key(r["title"])
        t = json.loads(r["features"] or "{}").get("tier", 3)
        if (ck, rk) in roles or taken.get(ck, 0) >= matching.company_cap(t, ck):
            continue  # already applying there enough, or this role is already in your pipeline
        roles.add((ck, rk))
        taken[ck] = taken.get(ck, 0) + 1  # cards in this deck count toward the company's cap too
        if len(out) >= limit:
            break
        j = db.row(r)
        j["description"] = j["description"][:1500]
        age = matching.age_label(j)
        if age:  # the card lists reasons as lines: no app update needed to show it
            j["reasons"] = [age] + list(j.get("reasons") or [])
        out.append(j)
    return _with_people(out)


class Swipe(BaseModel):
    direction: str  # right | left | super | clear (take back a like / star) | dislike (and skip its draft)


@app.post("/jobs/{job_id}/swipe", dependencies=A)
def swipe(job_id: str, s: Swipe):
    if s.direction not in ("right", "left", "super", "clear", "dislike"):
        raise HTTPException(400, "direction")
    pipeline.swipe(job_id, s.direction)
    return {"ok": True, "applied_today": pipeline.applied_today(), "target": config.DAILY_TARGET}


class Flag(BaseModel):
    reason: str        # closed | not_real | ineligible | not_relevant | other
    comment: str = ""


@app.post("/jobs/{job_id}/flag", dependencies=A)
def flag(job_id: str, f: Flag):
    """Closed, a job-matching site's repost, not eligible, not related: hidden for good (and every repost)."""
    if f.reason not in pipeline.FLAG_REASONS:
        raise HTTPException(400, "reason")
    if not pipeline.flag(job_id, f.reason, f.comment[:1000])["ok"]:
        raise HTTPException(404)
    return {"ok": True}


@app.get("/flags", dependencies=A)
def list_flags():
    with db.conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM flags ORDER BY created_at DESC")]


def _with_people(items: list[dict]) -> list[dict]:
    """How many of your LinkedIn connections work at each job's company (a warm intro beats a cold application)."""
    counts = network.company_counts()
    for it in items:
        if it.get("company"):
            it["people"] = counts.get(matching.company_key(it["company"]), 0)
    return items


# ---------- fellowships, scholarships, grants, programs (F-1 eligible) ----------
@app.get("/opportunities", dependencies=A)
def list_opportunities(kind: str = "", view: str = "all", q: str = ""):
    """view: all (not hidden) | saved | applied | hidden. Best first: open and due soon, neuro / AI fit, F-1 explicit."""
    where, args = ["1=1"], []
    where.append({"saved": "status='saved'", "applied": "status='applied'", "hidden": "status='hidden'"}
                 .get(view, "status<>'hidden'"))
    if kind:
        where.append("kind=?")
        args.append(kind)
    if q.strip():
        where.append("(name LIKE ? OR org LIKE ? OR fit LIKE ? OR tags LIKE ?)")
        args += [f"%{q.strip()}%"] * 4
    with db.conn() as c:
        rows = c.execute(f"SELECT * FROM opportunities WHERE {' AND '.join(where)} ORDER BY score DESC LIMIT 300",
                         args).fetchall()
        counts = {r["kind"]: r["n"] for r in c.execute(
            "SELECT kind, COUNT(*) AS n FROM opportunities WHERE status<>'hidden' GROUP BY kind")}
    out = []
    for r in rows:
        d = db.row(r)
        for k in ("page_hash",):
            d.pop(k, None)
        out.append(d)
    return {"items": out, "counts": counts, "searched_at": db.kv_get("opps_search_last", 0)}


class OppStatus(BaseModel):
    status: str          # '' | saved | applied | hidden
    comment: str = ""


@app.post("/opportunities/{opp_id}/status", dependencies=A)
def opportunity_status(opp_id: str, s: OppStatus):
    if s.status not in ("", "saved", "applied", "hidden"):
        raise HTTPException(400, "status")
    with db.conn() as c:
        cur = c.execute("UPDATE opportunities SET status=?, comment=CASE WHEN ?<>'' THEN ? ELSE comment END, "
                        "updated_at=? WHERE id=?", (s.status, s.comment, s.comment[:500], db.now(), opp_id))
    if not cur.rowcount:
        raise HTTPException(404)
    return {"ok": True}


class OppLink(BaseModel):
    url: str
    comment: str = ""


@app.post("/opportunities", dependencies=A)
def add_opportunity(o: OppLink):
    if not re.match(r"https?://", o.url.strip()):
        raise HTTPException(400, "Paste the program's link (https://...)")
    return opportunities.add_link(o.url.strip(), o.comment[:500])


@app.post("/run/opportunities", dependencies=A)
def run_opportunities(bg: BackgroundTasks):
    db.kv_set("opps_search_last", 0)
    bg.add_task(opportunities.discover)
    bg.add_task(opportunities.check_pages)
    return {"ok": True}


# ---------- ideas: startups, hackathon projects, GitHub projects (ranked for you) ----------
@app.get("/ideas", dependencies=A)
def list_ideas(kind: str = "", view: str = "all", q: str = ""):
    """kind: startup | hackathon | github | '' (all). view: all (not hidden) | saved | doing | done | hidden."""
    return {"items": ideas.listing(kind, view, q.strip()), "llm": llm.name() if llm.enabled() else ""}


class IdeaStatus(BaseModel):
    status: str          # '' | saved | doing | done | hidden
    comment: str = ""


@app.post("/ideas/{idea_id}/status", dependencies=A)
def idea_status(idea_id: str, s: IdeaStatus):
    if s.status not in ("", "saved", "doing", "done", "hidden"):
        raise HTTPException(400, "status")
    if not ideas.set_status(idea_id, s.status, s.comment[:500]):
        raise HTTPException(404)
    return {"ok": True}


class IdeaScores(BaseModel):
    scores: dict[str, int]


@app.post("/ideas/{idea_id}/scores", dependencies=A)
def idea_scores(idea_id: str, s: IdeaScores):
    out = ideas.rescore(idea_id, s.scores)
    if out is None:
        raise HTTPException(404)
    return out


class IdeaNew(BaseModel):
    kind: str = "startup"
    title: str
    pitch: str = ""


@app.post("/ideas", dependencies=A)
def add_idea(i: IdeaNew):
    if len(i.title.strip()) < 4:
        raise HTTPException(400, "Give the idea a title")
    return ideas.add_own(i.kind, i.title[:200], i.pitch[:1500])


@app.post("/run/ideas/{idea_id}/critique", dependencies=A)
def run_critique(idea_id: str, bg: BackgroundTasks):
    """The Idea Critic on one research, startup or hackathon idea: public-API evidence, then the writing model."""
    with db.conn() as c:
        r = c.execute("SELECT kind, critique FROM ideas WHERE id=?", (idea_id,)).fetchone()
    if not r:
        raise HTTPException(404)
    if r["kind"] not in critic.CRITICS:
        raise HTTPException(400, "The critic is for research, startup and hackathon ideas")
    if critic.web_checked(r["critique"]):
        raise HTTPException(400, "This verdict was written with a full web search; a local re-run would be weaker, so it's kept")
    if not llm.enabled():
        raise HTTPException(400, "No writing model is set up (AUTOMA_LLM in .env), so the critic can't run")
    bg.add_task(_critique_logged, idea_id)
    return {"ok": True}


def _critique_logged(idea_id: str) -> None:
    try:
        critic.critique(idea_id)
    except Exception as e:  # noqa: BLE001  (background: the log is where it shows)
        log.warning("critic failed for %s: %s", idea_id, e)


@app.post("/run/ideas", dependencies=A)
def run_ideas(bg: BackgroundTasks, kind: str = "startup", n: int = 5):
    if kind not in ideas.KINDS:
        raise HTTPException(400, "kind")
    if not llm.enabled():
        raise HTTPException(400, "No writing model is set up (AUTOMA_LLM in .env), so new ideas can't be drafted")
    if ideas.jobs().get(kind, {}).get("state") == "running":
        raise HTTPException(400, f"Already drafting {kind} ideas")
    ideas.JOBS[kind] = {"state": "running", "step": "queued", "added": 0, "at": int(time.time())}
    bg.add_task(ideas.generate, kind, max(1, min(n, 8)))
    return {"ok": True}


@app.post("/run/ideas/{idea_id}/rework", dependencies=A)
def run_rework(idea_id: str, bg: BackgroundTasks):
    """Act on a REFINE / PIVOT / TWEAK verdict: a new version written from the critique, then reviewed."""
    with db.conn() as c:
        r = c.execute("SELECT critique FROM ideas WHERE id=?", (idea_id,)).fetchone()
    if not r:
        raise HTTPException(404)
    if not llm.enabled():
        raise HTTPException(400, "No writing model is set up (AUTOMA_LLM in .env), so ideas can't be reworked")
    if not r["critique"]:
        raise HTTPException(400, "Run the critic first: the rework follows its verdict")
    if ideas.jobs().get(idea_id, {}).get("state") == "running":
        raise HTTPException(400, "Already reworking this idea")
    ideas.JOBS[idea_id] = {"state": "running", "step": "queued", "at": int(time.time())}
    bg.add_task(ideas.rework, idea_id)
    return {"ok": True}


@app.get("/ideas/jobs", dependencies=A)
def idea_jobs():
    """What the writing model is doing for Ideas right now (drafting a kind, reworking an idea)."""
    return ideas.jobs()


# ---------- events near you (San Francisco, from Luma) ----------
@app.get("/events", dependencies=A)
def list_events(view: str = "top"):
    """view: top (worth going) | all | saved | going | hidden. Upcoming only."""
    return {"items": events.listing(view), "last_run": events.last_run()}


class EventStatus(BaseModel):
    status: str  # '' | saved | going | hidden


@app.post("/events/{event_id}/status", dependencies=A)
def event_status(event_id: str, s: EventStatus):
    if s.status not in ("", "saved", "going", "hidden"):
        raise HTTPException(400, "status")
    if not events.set_status(event_id, s.status):
        raise HTTPException(404)
    return {"ok": True}


@app.post("/run/events", dependencies=A)
def run_events(bg: BackgroundTasks):
    """Look for new events now (one Luma run, about $0.38 of Apify credit; skipped near the monthly limit)."""
    bg.add_task(events.fetch, True)
    return {"ok": True}


# ---------- people: networking for internships ----------
PEOPLE_VIEWS = {
    "top": "status NOT IN ('hidden','contacted','replied','referred') AND score >= 30",
    "neuralink": "status<>'hidden' AND tags LIKE '%\"Neuralink\"%'",
    "gems": "status NOT IN ('hidden','contacted','replied','referred') AND tags LIKE '%Hidden gem%'",
    "network": "degree=1 AND status<>'hidden'",
    "contacted": "status IN ('contacted','replied','referred','saved')",
}


@app.get("/people", dependencies=A)
def people(view: str = "top", limit: int = 150, q: str = ""):
    """top | neuralink | gems | network | contacted, best first. `q` filters by name / company / headline."""
    where = PEOPLE_VIEWS.get(view)
    if where is None:
        raise HTTPException(400, "view")
    args: list = []
    if q.strip():
        where += " AND (company LIKE ? OR headline LIKE ? OR name LIKE ?)"
        args += [f"%{q.strip()}%"] * 3
    with db.conn() as c:
        rows = c.execute(f"SELECT id,name,headline,company,location,education,url,degree,source,score,tags,reasons,"
                         f"target,status,contacted_at,notes,connected_on FROM people WHERE {where} "
                         f"ORDER BY score DESC, degree DESC LIMIT ?", (*args, limit)).fetchall()
        stats = dict(c.execute("SELECT COUNT(*) AS total, SUM(degree=1) AS network, "
                               "SUM(tags LIKE '%\"Neuralink\"%') AS neuralink, SUM(tags LIKE '%Hidden gem%') AS gems, "
                               "SUM(status IN ('contacted','replied','referred')) AS contacted, "
                               "SUM(status IN ('replied','referred')) AS replied, "
                               "SUM(degree=1 AND company='') AS unknown FROM people").fetchone())
    stats = {k: v or 0 for k, v in stats.items()}
    stats["imported_at"] = db.kv_get("network_imported_at", 0)
    stats["searched_at"] = db.kv_get("network_search_last", 0)
    stats["searching"] = bool(db.kv_get("network_searching", 0))
    due = {p["id"] for p in network.follow_ups()}
    out = []
    for r in rows:
        d = db.row(r)
        d["follow_up"] = d["id"] in due
        out.append(d)
    return {"people": out, "stats": stats}


@app.post("/people/import", dependencies=A)
def people_import(file: UploadFile = File(...)):
    """LinkedIn's data export (.zip) or its Connections.csv, picked on the phone."""
    data = file.file.read(60_000_000)
    try:
        return network.import_connections(data, file.filename or "")
    except (ValueError, KeyError) as e:
        raise HTTPException(400, str(e)) from e


@app.post("/people/import-laptop", dependencies=A)
def people_import_laptop():
    """The newest LinkedIn export in the laptop's Downloads folder (or data/linkedin)."""
    for f in network._export_candidates():
        try:
            return {**network.import_connections(f), "file": f.name}
        except ValueError:
            continue
    raise HTTPException(404, "No LinkedIn export with Connections.csv in the laptop's Downloads yet")


class PeopleSearch(BaseModel):
    companies: list[str] = []  # empty = this week's searches (Neuralink, dream companies, alumni, labs)


def _search(companies: list[str] | None):
    db.kv_set("network_searching", 1)
    try:
        network.find_people(companies, weekly=not companies)
    except Exception as e:  # noqa: BLE001
        log.warning("people search failed: %s", e)
    finally:
        db.kv_set("network_searching", 0)


@app.post("/people/search", dependencies=A)
def people_search(q: PeopleSearch, bg: BackgroundTasks):
    comps = [x.strip()[:80] for x in q.companies if x.strip()][:3]
    if not comps:
        db.kv_set("network_search_last", 0)  # run this week's searches now
    bg.add_task(_search, comps or None)
    return {"ok": True}


class Lookup(BaseModel):
    ids: list[str] = []  # empty = the next 30 connections whose company isn't known


@app.post("/people/lookup", dependencies=A)
def people_lookup(q: Lookup, bg: BackgroundTasks):
    """LinkedIn's export no longer says where connections work: look it up from their public profiles."""
    def run():
        db.kv_set("network_searching", 1)
        try:
            network.lookup(q.ids[:30] or None)
        except Exception as e:  # noqa: BLE001
            log.warning("connection lookup failed: %s", e)
        finally:
            db.kv_set("network_searching", 0)
    if q.ids:  # one person: answer right away
        return network.lookup(q.ids[:5])
    bg.add_task(run)
    return {"ok": True}


@app.get("/people/{person_id}/draft", dependencies=A)
def people_draft(person_id: str):
    try:
        return network.draft_messages(person_id)
    except KeyError as e:
        raise HTTPException(404) from e


class PersonStatus(BaseModel):
    status: str
    notes: str | None = None


@app.post("/people/{person_id}/status", dependencies=A)
def people_status(person_id: str, s: PersonStatus):
    if s.status not in network.STATUSES:
        raise HTTPException(400, "status")
    if not network.set_status(person_id, s.status, s.notes):
        raise HTTPException(404)
    return {"ok": True}


# ---------- inbox (questions / approvals / manual steps) ----------
# What you starred / liked first, then your focus priority (network > neuro > near school > rest), then fit.
PRIORITY_SQL = "COALESCE(json_extract(j.features, '$.priority'), json_extract(j.features, '$.tier'), 3)"
PREF_SQL = "json_extract(j.features, '$.pref_rank')"
RANK_SQL = f"CASE j.swipe WHEN 'super' THEN 0 WHEN 'right' THEN 1 ELSE 2 END, {PRIORITY_SQL}, j.score DESC"


@app.get("/inbox", dependencies=A)
def inbox():
    with db.conn() as c:
        rows = c.execute("SELECT i.*, j.company, j.title AS job_title, j.url, j.score, j.swipe, "
                         f"{PRIORITY_SQL} AS priority, {PREF_SQL} AS pref_rank FROM inbox i "
                         "LEFT JOIN jobs j ON j.id=i.job_id WHERE resolved=0 "
                         f"ORDER BY {RANK_SQL}, i.created_at").fetchall()
    return _with_people([db.row(r) for r in rows])


@app.post("/assistance", dependencies=A)
def report_assistance(report: assistance.Report):
    try:
        result = assistance.update(report)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if result and result["alert"]:
        notify.send(f'Action needed - {result["company"]}', f'{result["title"]} - {result["count"]} items to review',
                    {"tab": "inbox", "job_id": report.job_id, "item_id": str(result["item"])})
    return {"item": result["item"] if result else None}


class Answer(BaseModel):
    answer: str = ""
    action: str = "answer"  # answer | done | dismiss


@app.post("/inbox/{item_id}", dependencies=A)
def resolve_inbox(item_id: int, a: Answer):
    with db.conn() as c:
        it = db.row(c.execute("SELECT * FROM inbox WHERE id=?", (item_id,)).fetchone())
    if not it:
        raise HTTPException(404)
    with db.conn() as c:
        if it["kind"] == "question" and a.action == "answer":
            answers.remember(it["answer_key"], it["title"], a.answer, sensitive=answers.canonical_key(it["title"])[1])
            c.execute("UPDATE inbox SET resolved=1 WHERE answer_key=? AND resolved=0", (it["answer_key"],))
        else:
            c.execute("UPDATE inbox SET resolved=1 WHERE id=?", (item_id,))
            if (it["kind"] == "followup" and a.action == "confirm" and not it["resolved"]
                    and (it["payload"] or {}).get("finish_reason") == "confirmation"):
                c.execute("UPDATE applications SET status='submitted', notes='', updated_at=? "
                          "WHERE job_id=? AND status='unconfirmed'", (db.now(), it["job_id"]))
            if it["kind"] == "manual_step" and a.action == "done":
                c.execute("UPDATE applications SET status='submitted', updated_at=? WHERE job_id=?",
                          (db.now(), it["job_id"]))
    if it["kind"] == "question" and a.action == "answer":
        applier.refresh_open_drafts()  # the new answer also fills that question in drafts already waiting
    return {"ok": True}


# ---------- application drafts (human in the loop) ----------
def _app(job_id: str) -> dict:
    with db.conn() as c:
        r = c.execute("SELECT a.status, a.draft, a.notes, a.resume_path, j.company, j.title, j.url, j.description, j.score, j.swipe, j.locations "
                      "FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.job_id=?", (job_id,)).fetchone()
    if not r:
        raise HTTPException(404)
    d = db.row(r)
    d["draft"] = json.loads(d["draft"] or "{}")
    if not d["draft"].get("resume") and (d["resume_path"] or "").startswith("{"):
        d["draft"]["resume"] = json.loads(d["resume_path"])
    return d


EXPLAIN = """You help a student fill out an internship application. Explain in 2-3 short sentences what this
question is asking and what a good, truthful answer looks like. Plain English. If it asks for a link or profile,
say which site. Never invent facts about the student. No preamble."""


@app.get("/applications/{job_id}/explain", dependencies=A)
def explain(job_id: str, fkey: str):
    """What a form question means, in context: the form's own hint, a fixed explanation for common vague ones,
    otherwise the writing model's explanation (cached)."""
    a = _app(job_id)
    f = next((x for x in a["draft"].get("fields", []) if x["fkey"] == fkey), None)
    if not f:
        raise HTTPException(404, "field")
    text = answers.explain_question(f["label"], f.get("help", ""), a["company"], a["title"])
    if not text and llm.enabled():
        key = "explain|" + hashlib.sha1(f'{a["company"]}|{a["title"]}|{f["label"]}'.encode()).hexdigest()
        with db.conn() as c:
            hit = c.execute("SELECT value FROM llm_cache WHERE key=?", (key,)).fetchone()
        if hit:
            text = hit["value"]
        else:
            try:
                q = f'Company: {a["company"]}\nRole: {a["title"]}\nQuestion: {f["label"]}\n'
                if f.get("help"):
                    q += f'Form hint: {f["help"]}\n'
                if f.get("options"):
                    q += "Choices: " + "; ".join(f["options"][:12]) + "\n"
                text = re.sub(r"<think>.*?</think>", "", str(llm.complete(EXPLAIN, q, "Explain this question."
                                                                            , max_tokens=300)), flags=re.S).strip()
                with db.conn() as c:
                    c.execute("INSERT OR REPLACE INTO llm_cache(key,value,created_at) VALUES(?,?,?)", (key, text, db.now()))
            except Exception as e:
                log.warning("explain failed: %s", e)
    return {"help": f.get("help", ""), "explanation": text or ""}


@app.get("/applications/{job_id}/draft", dependencies=A)
def get_draft(job_id: str):
    a = _app(job_id)
    resume = a["draft"].get("resume", {})
    essay_flow.settle(a["draft"])
    # Fields that were blank when the draft was made: fill them from answers you've given since.
    repeated = answers.repeated_labels(a["draft"].get("fields", []))
    for f in a["draft"].get("fields", []):
        if answers.label_key(f["label"]) in repeated:
            f["repeated"] = True
        if f["source"] == "blank" and f.get("answer_key") and f["kind"] != "file" and not f.get("essay"):
            applier.refill(f, a["company"], a["locations"])
        elif applier.doubtful(f, a["company"], a["locations"]):  # drafted before questions were read this closely
            f.update(source="fuzzy", note="Check this one: automa may have misread the question.")
        route = questions.of_field(f)[0]
        if route in questions.YOURS:
            if f["source"] in ("memory", "profile"):  # an older draft put a profile fact here: show it, don't hide it
                f.update(source="fuzzy", note="This may need your own words: automa filled in a profile fact.")
            f["route"] = route
            if route == "essay" or f["kind"] == "textarea":
                f["limits"] = essay_flow.limits_of(f)
            continue
        # "Role applying for": it's the posting's own title
        if f["source"] == "blank" and f["kind"] == "text" and re.search(
                r"\b(role|position)\b.{0,20}\bapplying\b|^(role|position)( title)?\*?$", f["label"], re.I):
            f.update(value=a["title"], source="profile")
    return {"job_id": job_id, "status": a["status"], "company": a["company"], "title": a["title"], "url": a["url"],
            "score": a["score"], "swipe": a["swipe"], "notes": a["notes"], "fields": a["draft"].get("fields", []),
            "captcha": a["draft"].get("captcha", False), "missing": essay_flow.count_missing(a["draft"]),
            "blocked": a["draft"].get("blocked", []), "ai_ban": a["draft"].get("ai_ban", ""),
            "humanizer": bool(essay_flow.humanizer()), "edits": a["draft"].get("edits") or {"values": {}, "confirmed": {}},
            "resume": {"changes": resume.get("changes", []), "pages": resume.get("pages"),
                       "fit_summary": resume.get("fit_summary", ""), "model": resume.get("model", "none"), "variant": resume.get("variant", "default"),
                       "has_master": bool(resume.get("master_pdf"))}}


class Edits(BaseModel):
    values: dict[str, str] = {}     # fkey -> your text, only where it differs from the draft
    confirmed: dict[str, str] = {}  # fkey -> the exact essay text you tapped "Looks good" on


@app.put("/applications/{job_id}/edits", dependencies=A)
def save_edits(job_id: str, e: Edits):
    """Keep what you typed and approved so far, so leaving the review screen loses nothing. Submits nothing."""
    return {"ok": db.update_draft(job_id, lambda d: d.update(edits=e.model_dump()))}


class Approval(BaseModel):
    values: dict[str, str]          # fkey -> final value (your edits included)
    use_master_resume: bool = False  # reject the tailored resume, send the original
    remember: bool = True            # save your edits to answer memory for next time
    confirmed: dict[str, str] = {}   # fkey -> the essay text you tapped "Looks good" on


@app.post("/applications/{job_id}/approve", dependencies=A)
def approve(job_id: str, ap: Approval, bg: BackgroundTasks):
    a = _app(job_id)
    if a["status"] not in ("needs_review", "failed"):
        raise HTTPException(409, f"application is {a['status']}")
    draft = a["draft"]
    if not draft.get("fields"):
        raise HTTPException(422, "This draft is empty (the form didn't load). Use Finish in app browser instead.")
    by_key = {f["fkey"]: f for f in draft.get("fields", [])}
    for key, field in by_key.items():
        value = ap.values.get(key, "")
        if value and (field.get("essay") or field.get("route") == "essay" or field["kind"] == "textarea"):
            if field.get("error") and value == field.get("value"):
                raise HTTPException(422, f'The site rejected this answer. Edit or clear it: {field["label"][:80]}')
            limits = essay_flow.limits_of(field)
            if not essay_flow.fits(value, limits) or (limits.get("chars") and
                    len(value.encode("utf-16-le")) // 2 > limits["chars"]):
                raise HTTPException(422, f'Shorten this answer to fit the form and review again: {field["label"][:80]}')
    uploads = [f["label"][:80] for f in by_key.values()
               if f["required"] and f["kind"] == "file" and
               not essay_flow.complete(f, ap.values.get(f["fkey"], ""))]
    if uploads:
        raise HTTPException(422, "Upload required documents on the live form: " + ", ".join(uploads[:5]))
    missing = [f["label"][:80] for f in by_key.values()
               if f["required"] and f["kind"] != "file" and not ap.values.get(f["fkey"], "").strip()]
    broken = [f["label"][:80] for f in by_key.values()  # the site rejected this value and you didn't change it
              if f.get("error") and f["required"] and ap.values.get(f["fkey"], "") == f.get("value")]
    for f in by_key.values():
        if f.get("error") and not f["required"] and ap.values.get(f["fkey"], "") == f.get("value"):
            ap.values[f["fkey"]] = ""
    if missing or broken:
        raise HTTPException(422, "; ".join(
            (["Still empty: " + ", ".join(missing[:5])] if missing else []) +
            (["Not accepted by the site, please change: " + ", ".join(broken[:5])] if broken else [])))
    unread = essay_flow.unconfirmed(draft, ap.values, ap.confirmed)
    if unread:
        raise HTTPException(422, 'Read each essay and tap "Looks good" first: ' + ", ".join(unread[:5])
                            + ". (No such button? Update the app.)")
    if ap.remember:
        repeated = answers.repeated_labels(list(by_key.values()))
        for k, v in ap.values.items():
            f = by_key.get(k)
            if f and answers.label_key(f["label"]) in repeated:
                continue
            if f and f.get("answer_key") and v.strip() and f["kind"] != "file" and (v != f.get("value") or f.get("essay")):
                saved_as = f["answer_key"]
                if answers.is_checked(f["label"]):  # an older draft may hold the wrong key: a corrected "without
                    # sponsorship?" must not overwrite your saved sponsorship answer
                    saved_as = answers.resolve(f["label"], f.get("options"), a["company"], locations=a["locations"])["key"]
                key = questions.memory_key(questions.of_field(f)[0], saved_as, a["company"],
                                           f["label"], v.strip(), f.get("options"))
                if key:
                    answers.remember(key, f["label"], v.strip(), sensitive=answers.canonical_key(f["label"])[1])
    draft["edits"] = {"values": ap.values, "confirmed": ap.confirmed}  # still there if the submit fails
    draft["approved"] = {"values": ap.values, "use_master": ap.use_master_resume, "at": db.now()}
    with db.conn() as c:
        c.execute("UPDATE applications SET status='approved', draft=?, updated_at=? WHERE job_id=?",
                  (json.dumps(draft), db.now(), job_id))
        c.execute("UPDATE inbox SET resolved=1 WHERE job_id=? AND kind='review_draft'", (job_id,))
    bg.add_task(pipeline.submit_now, job_id)
    return {"ok": True, "status": "approved"}


@app.post("/applications/{job_id}/skip", dependencies=A)
def skip(job_id: str):
    with db.conn() as c:
        c.execute("UPDATE applications SET status='skipped', updated_at=? WHERE job_id=?", (db.now(), job_id))
        c.execute("UPDATE inbox SET resolved=1 WHERE job_id=?", (job_id,))
    return {"ok": True}


@app.post("/applications/{job_id}/closed", dependencies=A)
def mark_closed(job_id: str):
    """The posting says it no longer takes applications (seen by the browser extension, e.g. on LinkedIn,
    which hides that from logged-out checks). Sent applications stay as they are."""
    with db.conn() as c:
        c.execute("UPDATE jobs SET active=0 WHERE id=?", (job_id,))
        pipeline._skip_open(c, job_id, "Closed: the posting is no longer open")
    return {"ok": True}


class EssayReq(BaseModel):
    fkey: str
    word_limit: int = 0  # 0: the form's own limit


@app.post("/applications/{job_id}/essay", dependencies=A)
def essay(job_id: str, r: EssayReq):
    a = _app(job_id)
    f = next((x for x in a["draft"].get("fields", []) if x["fkey"] == r.fkey), None)
    if not f:
        raise HTTPException(404, "field")
    try:
        return {"draft": essays.draft(a["company"], a["title"], f["label"],
                                     r.word_limit or essay_flow.word_target(essay_flow.limits_of(f)), a["description"])}
    except llm.Unavailable as e:
        raise HTTPException(503, str(e))


class RedoReq(BaseModel):
    fkey: str
    details: str = ""  # your answers to the questions it asked
    ask: bool = False  # check your stories first and ask when they have nothing


@app.post("/applications/{job_id}/essay/redo", dependencies=A)
def essay_redo(job_id: str, r: RedoReq, bg: BackgroundTasks):
    """Write (and humanize) one essay in the background: it takes longer than a phone request may last."""
    a = _app(job_id)
    f = essay_flow.field_of(a["draft"], r.fkey)
    if not f:
        raise HTTPException(404, "field")
    if not llm.enabled():
        raise HTTPException(503, "no writing model configured (AUTOMA_LLM=none)")
    if a["status"] not in ("needs_review", "failed"):
        raise HTTPException(409, f"application is {a['status']}")
    if essay_flow.begin_redo(job_id, r.fkey, r.details.strip()):
        job = {"id": job_id, "company": a["company"], "title": a["title"], "description": a["description"]}
        bg.add_task(essay_flow.redo, job, r.fkey, r.details.strip(), r.ask)
    return {"ok": True}


@app.get("/applications/{job_id}/essay", dependencies=A)
def essay_state(job_id: str, fkey: str):
    """What the phone polls while an essay is being written."""
    a = _app(job_id)
    essay_flow.settle(a["draft"])
    f = essay_flow.field_of(a["draft"], fkey)
    if not f:
        raise HTTPException(404, "field")
    return {"value": f.get("value", ""), "source": f["source"], "essay": f.get("essay")}


class FreeEssayReq(BaseModel):
    question: str
    word_limit: int = 150
    job_id: str = ""
    company: str = ""
    title: str = ""
    posting: str = ""


@app.post("/essay/draft", dependencies=A)
def essay_free(r: FreeEssayReq):
    """'Draft from my stories' for any question on any page (the browser extension): your saved answer for this
    company's question first, else a new draft; the posting comes from the job you're tracking, else the page."""
    company, title, posting = r.company, r.title, r.posting
    if r.job_id:
        with db.conn() as c:
            row = c.execute("SELECT company, title, description FROM jobs WHERE id=?", (r.job_id,)).fetchone()
        if row:
            company, title, posting = row["company"], row["title"], row["description"] or posting
    saved = answers.saved_essay(company, r.question)  # a draft you already saved for this company's question
    if saved:
        return {"draft": saved, "saved": True}
    try:
        return {"draft": essays.draft(company, title, r.question[:1000], max(20, min(r.word_limit, 1000)), posting or "")}
    except llm.Unavailable as e:
        raise HTTPException(503, str(e))


@app.get("/applications/{job_id}/resume", dependencies=A)
def resume_file(job_id: str, which: str = "tailored"):
    resume = _app(job_id)["draft"].get("resume", {})
    path = resume.get("master_pdf") if which == "master" else resume.get("pdf")
    if (not path or not Path(path).exists()) and which != "master" and resume.get("docx") and Path(resume["docx"]).exists():
        from . import tailor  # the PDF was never made (conversion failed back then): make it now
        pdf = tailor.to_pdf(Path(resume["docx"]))
        path = str(pdf) if pdf else None
        if path:
            with db.conn() as c:
                r = c.execute("SELECT draft FROM applications WHERE job_id=?", (job_id,)).fetchone()
                d = json.loads(r["draft"] or "{}")
                d.setdefault("resume", {})["pdf"] = path
                c.execute("UPDATE applications SET draft=? WHERE job_id=?", (json.dumps(d), job_id))
    if not path or not Path(path).exists():
        raise HTTPException(404)
    # Never hand the phone a .docx: it uploads the bytes as a PDF and forms reject it
    # ("file contents don't match the file extension").
    return FileResponse(path, filename=Path(path).name, media_type="application/pdf")


class ManualJob(BaseModel):
    url: str
    title: str = ""
    company: str = ""
    description: str = ""  # sent by the in-app browser, which can read pages behind a login (Handshake)
    page_title: str = ""   # the tab title: "Title | Company | Handshake" names the company
    apply_now: bool = True


@app.post("/jobs/manual", dependencies=A)
def add_job(m: ManualJob):
    """Paste/share a link from Handshake, LinkedIn or any career page."""
    job = sources.add_by_link(m.url.strip(), m.title, m.company, m.description, m.page_title)
    matching.rescore_all([job["id"]])  # just this job: a full rescore takes minutes and locks the database
    if m.apply_now:
        pipeline.swipe(job["id"], "super")
    return {"ok": True, "job_id": job["id"], "company": job["company"], "title": job["title"]}


@app.get("/settings/llm", dependencies=A)
def llm_settings():
    return {"provider": llm.PROVIDER, "model": llm.name(), "enabled": llm.enabled()}


# ---------- answer memory ----------
@app.get("/answers", dependencies=A)
def list_answers():
    return answers.all_answers()


class AnswerUpdate(BaseModel):
    question: str
    answer: str


@app.put("/answers/{key}", dependencies=A)
def put_answer(key: str, a: AnswerUpdate):
    answers.remember(key, a.question, a.answer)
    return {"ok": True}


# ---------- tracker ----------
@app.get("/applications", dependencies=A)
def applications():
    with db.conn() as c:
        rows = c.execute("SELECT a.id AS app_id, a.status, a.created_at, a.updated_at, a.notes, a.screenshot, "
                         "j.id AS job_id, j.company, j.title, j.url, j.score, j.swipe, "
                         "(SELECT kind || '|' || subject FROM emails e WHERE e.job_id=a.job_id "
                         " ORDER BY received_at DESC LIMIT 1) AS last_email "
                         f", {PRIORITY_SQL} AS priority, {PREF_SQL} AS pref_rank "
                         "FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.status<>'skipped' "
                         # offers / interviews on top, rejections at the bottom; in between, what you liked first
                         "ORDER BY CASE a.status WHEN 'offer' THEN 0 WHEN 'interview' THEN 1 "
                         "WHEN 'rejected' THEN 3 WHEN 'failed' THEN 3 ELSE 2 END, "
                         f"{RANK_SQL}, a.updated_at DESC").fetchall()
    return _with_people([dict(r) for r in rows])


class PageUrls(BaseModel):
    urls: list[str]


def _url_key(u: str) -> tuple[str, str]:
    from urllib.parse import urlparse
    p = urlparse(u.strip())
    path = re.sub(r"/(application|apply)/?$", "", p.path.rstrip("/"), flags=re.I)
    return p.netloc.lower().removeprefix("www."), path.lower()


@app.post("/applications/match", dependencies=A)
def match_page(pu: PageUrls):
    """Which tracked job the browser extension's tab (or a form frame inside it) belongs to."""
    keys = {_url_key(u) for u in pu.urls if u.startswith("http")}
    # posting ids in the URL: Ashby/Lever UUIDs, Greenhouse numeric ids (also ?gh_jid=), Workday R-numbers
    ids = {m for u in pu.urls for m in re.findall(
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|(?<![\d])\d{7,}(?![\d])|\bR-?\d{5,}\b", u, re.I)}
    sql = ("SELECT j.id AS job_id, j.company, j.title, j.url, a.status FROM jobs j "
           "LEFT JOIN applications a ON a.job_id=j.id WHERE {} "
           "ORDER BY a.status IS NULL, a.status='skipped', j.score DESC LIMIT 50")
    with db.conn() as c:
        cands = []
        for host, path in keys:
            if path:
                cands += c.execute(sql.format("j.url LIKE ?"), (f"%{host}{path}%",)).fetchall()
        for i in ids:
            cands += c.execute(sql.format("j.url LIKE ?"), (f"%{i}%",)).fetchall()
    cands.sort(key=lambda r: (r["status"] is None, r["status"] == "skipped"))  # a live application first
    for r in cands:  # exact host+path first, then a shared posting id
        if _url_key(r["url"]) in keys:
            return dict(r)
    return dict(cands[0]) if cands else {"job_id": None}


@app.get("/applications/{job_id}/emails", dependencies=A)
def application_emails(job_id: str):
    return mail.emails_for(job_id)


class StatusUpdate(BaseModel):
    status: str  # interview | rejected | offer | submitted | ...


@app.patch("/applications/{job_id}", dependencies=A)
def set_status(job_id: str, s: StatusUpdate):
    with db.conn() as c:
        ids = [job_id] + pipeline.same_posting(c, job_id)
        for i in ids:
            if i != job_id and not c.execute("SELECT 1 FROM applications WHERE job_id=?", (i,)).fetchone():
                continue  # the copy was never queued: nothing to update
            c.execute("UPDATE applications SET status=?, updated_at=? WHERE job_id=?", (s.status, db.now(), i))
            if s.status not in ("queued", "needs_review"):  # done on the site: nothing left to do in the inbox
                c.execute("UPDATE inbox SET resolved=1 WHERE job_id=? AND kind IN ('manual_step','review_draft','followup')", (i,))
    matching.learn(job_id, s.status)  # outcome = reward signal for the ranking model
    return {"ok": True, "also": ids[1:]}


@app.get("/applications/{job_id}/screenshot", dependencies=A)
def screenshot(job_id: str):
    with db.conn() as c:
        r = c.execute("SELECT screenshot FROM applications WHERE job_id=?", (job_id,)).fetchone()
    if not r or not r["screenshot"] or not Path(r["screenshot"]).exists():
        raise HTTPException(404)
    return FileResponse(r["screenshot"])


@app.get("/stats", dependencies=A)
def stats():
    with db.conn() as c:
        by = {r["status"]: r["n"] for r in c.execute("SELECT status, COUNT(*) n FROM applications GROUP BY status")}
        pending = c.execute("SELECT COUNT(*) n FROM inbox WHERE resolved=0").fetchone()["n"]
        unseen = c.execute("SELECT COUNT(*) n FROM jobs WHERE swipe='' AND score>=60").fetchone()["n"]
    return {"applied_today": pipeline.applied_today(), "target": config.DAILY_TARGET, "by_status": by,
            "inbox": pending, "matches_waiting": unseen, "weights": matching.weights()}


# ---------- profile / resume / stories / upcoming ----------
@app.get("/profile", dependencies=A)
def get_profile():
    return profile.load()


@app.get("/profile/history", dependencies=A)
def get_history():
    """Jobs and education as entries, for Workday-style 'My Experience' pages."""
    from . import history
    p = profile.load()
    return {"experience": history.experience(), "education": history.education(), "links": p.get("links", {}),
            "languages": p.get("languages") or []}


@app.put("/profile", dependencies=A)
def put_profile(patch: dict):
    p = profile.update(patch)
    matching.resume_terms.cache_clear()
    return p


@app.post("/resume", dependencies=A)
def upload_resume(file: UploadFile = File(...)):
    if not file.filename.lower().endswith(".docx"):
        raise HTTPException(400, "Upload the .docx (it is used as the formatting template)")
    dest = config.DATA / f"master_{db.now()}.docx"
    with dest.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    profile.update({"resume": {"master_docx": str(dest)}})
    matching.resume_terms.cache_clear()
    matching.rescore_all()
    return {"ok": True, "path": str(dest)}


@app.get("/stories", dependencies=A)
def get_stories():
    return essays.stories()


@app.put("/stories", dependencies=A)
def put_stories(items: list[dict]):
    essays.save_stories(items)
    return {"ok": True}


@app.get("/writing-samples", dependencies=A)
def get_samples():
    return essays.samples()


@app.put("/writing-samples", dependencies=A)
def put_samples(items: list[str]):
    essays.save_samples(items)
    return {"ok": True}


@app.get("/upcoming", dependencies=A)
def get_upcoming():
    return upcoming.list_upcoming()


class Device(BaseModel):
    token: str


@app.post("/devices", dependencies=A)
def device(d: Device):
    notify.register_device(d.token)
    return {"ok": True}


# ---------- in-app browser autofill (Workday, Handshake, LinkedIn, CAPTCHA pages) ----------
class PageField(BaseModel):
    ref: str
    label: str = ""
    tag: str = "input"
    type: str = "text"
    role: str = ""
    name: str = ""
    id: str = ""
    options: list[str] = []
    value: str = ""


class PageFields(BaseModel):
    job_id: str = ""
    company: str = ""
    fields: list[PageField]


# Form prompts are advisory and cannot establish the applicant's eligibility.
NO_SPONSOR = re.compile(r"\b(not|unable to|cannot|can'?t|do not|don'?t|will not|won'?t|does not)\s+(currently\s+)?(be\s+)?"
                        r"(sponsor\w*|provid\w* (visa |work )?sponsorship|offer\w* (visa |work )?sponsorship)|"
                        r"\bno (visa |work )?sponsorship\b|\bsponsorship (is )?not (available|provided|offered)\b", re.I)


SECRET = re.compile(r"password|passcode|\bssn\b|social security|verification code|\botp\b", re.I)  # never stored


def _company(pf: PageFields) -> str:
    if pf.job_id:
        with db.conn() as c:
            r = c.execute("SELECT company FROM jobs WHERE id=?", (pf.job_id,)).fetchone()
        if r:
            return r["company"]
    return pf.company


def _drafted_values(job_id: str, ambiguous=None) -> dict[str, str]:
    """This application's draft answers by question, for the in-app browser."""
    if not job_id:
        return {}
    with db.conn() as c:
        r = c.execute("SELECT a.draft, j.company, j.locations FROM applications a JOIN jobs j ON j.id=a.job_id "
                      "WHERE a.job_id=?", (job_id,)).fetchone()
    if not r or not r["draft"]:
        return {}
    r = db.row(r)
    out = {}
    draft = json.loads(r["draft"])
    edits = draft.get("edits") or {}
    repeated = answers.repeated_labels(draft.get("fields", []))
    if ambiguous is not None:
        ambiguous.update(repeated)
    mine, confirmed = edits.get("values") or {}, edits.get("confirmed") or {}
    for f in draft.get("fields", []):
        v = str(mine.get(f["fkey"], f.get("value")) or "").strip()
        if f.get("essay") and confirmed.get(f["fkey"], "").strip() != v:
            continue  # written by the AI and you haven't approved it yet: keep it off the live form
        # autosave stores untouched fields too: only a changed value, or your approval, makes a doubtful one yours
        untouched = f["fkey"] not in mine or (mine[f["fkey"]] == f.get("value") and not draft.get("approved"))
        if untouched and applier.doubtful(f, r["company"], r["locations"]):
            continue
        if f["fkey"] not in mine and f.get("source") != "essay" and questions.of_field(f)[0] in questions.YOURS:
            continue  # an older draft put a profile fact in an essay question
        k = answers.label_key(f.get("label", ""))
        # skip bare labels like "Yes" / "Name": too generic to match a page field by text alone
        if k not in repeated and v and f.get("kind") != "file" and len(k) >= 6 and f["label"] != "(unlabeled)":
            out.setdefault(k, v)
    return out


@app.post("/autofill/resolve", dependencies=A)
def autofill_resolve(pf: PageFields):
    """The phone's browser sends the fields it sees; answer each from profile + memory (never guesses)."""
    company = _company(pf)
    with db.conn() as c:  # the posting decides which of your graduation dates goes on the form
        r = c.execute("SELECT description, locations FROM jobs WHERE id=?", (pf.job_id,)).fetchone() if pf.job_id else None
    job = {"company": company, "description": r["description"] if r else "",
           "locations": db.row(r)["locations"] if r else []}
    fields = [f.model_dump() for f in pf.fields]
    keys = {answers.canonical_key(f["label"])[0] for f in fields}
    precise, two_majors = "street" in keys, "major2" in keys
    ambiguous = answers.repeated_labels(fields)
    drafted = _drafted_values(pf.job_id, ambiguous)
    out, kinds = {}, {}
    for f in fields:
        if answers.label_key(f["label"]) in ambiguous:
            continue
        if SECRET.search(f"{f['label']} {f['name']} {f['type']}"):
            continue
        f["kind"] = applier._kind(f)
        if f["kind"] == "file":
            continue
        # What you reviewed in the app wins: essays drafted for this application live only in its draft,
        # so memory alone left fields like "What can we look at?" empty in the browser.
        mine = drafted.get(answers.label_key(f["label"]))
        if mine:
            out[f["ref"]] = mine
            continue
        p = applier._propose(f, job, precise, two_majors)
        if p["value"]:
            out[f["ref"]] = p["value"]
            kinds[f["ref"]] = (p.get("answer_key") or "").split(":")[0]
    # kinds lets the page pick from a search dropdown the same way drafts do (a major never falls back to Other)
    res = {"values": out, "kinds": kinds}
    if any(NO_SPONSOR.search(f["label"]) for f in fields):
        res["warning"] = "Review the employer's sponsorship requirements before applying."
    return res


@app.post("/autofill/remember", dependencies=A)
def autofill_remember(pf: PageFields):
    """Save what you typed on the page, so the next application fills it for you."""
    company = _company(pf)
    with db.conn() as c:
        r = c.execute("SELECT locations FROM jobs WHERE id=?", (pf.job_id,)).fetchone() if pf.job_id else None
    where = db.row(r)["locations"] if r else []
    saved = 0
    ambiguous = answers.repeated_labels([f.model_dump() for f in pf.fields])
    _drafted_values(pf.job_id, ambiguous)
    for f in pf.fields:
        if answers.label_key(f.label) in ambiguous:
            continue
        d = f.model_dump()
        if not f.value.strip() or SECRET.search(f"{f.label} {f.name} {f.type}") or not f.label.strip():
            continue
        d["kind"] = applier._kind(d)
        if d["kind"] == "file" or len(f.label) > 300:
            continue
        route = questions.decide(f.label, d["kind"], f.options)[0]
        key = None
        if route not in questions.YOURS:
            res = answers.resolve(f.label, f.options, company, locations=where)
            if res["answer"] and res["answer"].strip() == f.value.strip():
                continue  # already known
            key = res["key"]
        key = questions.memory_key(route, key, company, f.label, f.value.strip(), f.options)
        if key:
            answers.remember(key, f.label, f.value.strip(), sensitive=answers.canonical_key(f.label)[1])
            saved += 1
    return {"saved": saved}


@app.get("/ext/content.js", dependencies=A)
def extension_script():
    """The extension's page script, for the phone's in-app browser: one fill / Workday / essay logic for both,
    and a fix to the extension reaches the phone without a new app build."""
    from fastapi.responses import PlainTextResponse
    path = config.ROOT / "extension" / "content.js"
    return PlainTextResponse(path.read_text(encoding="utf-8"), media_type="application/javascript")


@app.get("/resume/master", dependencies=A)
def master_resume_file():
    """Your original resume as PDF, for applying from the in-app browser to jobs without a draft."""
    from . import tailor
    pdf = tailor.master_pdf(Path(profile.load()["resume"]["master_docx"]))
    if not pdf or not Path(pdf).exists():
        raise HTTPException(404)
    return FileResponse(pdf, filename=Path(pdf).name)


# ---------- manual triggers ----------
@app.post("/run/discover", dependencies=A)
def run_discover():
    github.refresh()
    return pipeline.discover_and_rank()


@app.post("/run/check-closed", dependencies=A)
def run_check_closed():
    return pipeline.check_closed()


@app.post("/run/mail", dependencies=A)
def run_mail():
    return pipeline.check_mail()


@app.get("/mail/status", dependencies=A)
def mail_status():
    return {"enabled": mail.enabled(), "address": mail.ADDRESS, **db.kv_get("gmail_state", {})}


@app.post("/run/deep-score", dependencies=A)
def run_deep_score(limit: int = 150):
    r = sources.deep_score(limit)
    matching.rescore_all()
    return r


@app.post("/run/apply", dependencies=A)
def run_apply(limit: int = 3):
    return pipeline.process_queue(limit)
