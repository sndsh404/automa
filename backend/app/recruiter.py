"""The recruiter check: reads the top of your deck the way a recruiter screening intern applicants would.

The fit score only knows whether a title looks like your kind of job and how many resume words the posting
shares; it can't tell that a posting wants an MS/PhD, geospatial experience or CVPR papers. This asks the
writing model, per posting, for the hard requirements, which ones your resume shows, and a verdict
(shortlist / maybe / reject). matching.features() turns the verdict into a fixed score adjustment.
"""
import hashlib
import json
import logging
import re
import threading
import time

from . import db, llm

log = logging.getLogger("automa.recruiter")
_LOCK = threading.Lock()
STATE: dict = {}

with db.conn() as _c:
    _c.execute(
    "CREATE TABLE IF NOT EXISTS recruiter (job_id TEXT PRIMARY KEY, desc_hash TEXT NOT NULL, verdict TEXT NOT NULL, "
    "missing TEXT NOT NULL DEFAULT '[]', reason TEXT NOT NULL DEFAULT '', role_described INTEGER NOT NULL DEFAULT 1, "
        "at INTEGER NOT NULL)")

SYSTEM = """You are a technical recruiter screening applicants for an internship. You are strict and realistic:
you shortlist a resume only if it shows the posting's hard requirements. Reply in JSON."""

PROMPT = """Screen this applicant for the posting below.
1. role_described: does the posting describe THIS role's actual work and requirements? (false for generic
   'talent community' / 'join our team' text, company boilerplate only, or a description of a different role)
2. requirements: the posting's hard requirements (degree level, years, specific domain or tools it says are
   required). For each: met = true only if the resume clearly shows it.
   The applicant is an UNDERGRADUATE: {applicant}. A required current Master's or PhD is NOT met.
   The applicant wants {term}: a posting for a different term is NOT met.
   A posting only for students of a specific school (anything but {school}) is NOT met.
3. verdict: 'shortlist' (meets the hard requirements and has relevant projects), 'maybe' (meets the hard
   requirements but weak on the preferred ones), or 'reject' (misses a hard requirement, or the role isn't
   described). Be honest: most postings are 'maybe' or 'reject' for a sophomore.
4. reason: one sentence a recruiter would write.

POSTING
Company: {company}
Title: {title}
{desc}"""

SCHEMA = {"type": "object", "properties": {
    "role_described": {"type": "boolean"},
    "requirements": {"type": "array", "items": {"type": "object", "properties": {
        "requirement": {"type": "string"}, "met": {"type": "boolean"}}, "required": ["requirement", "met"]}},
    "verdict": {"type": "string", "enum": ["shortlist", "maybe", "reject"]},
    "reason": {"type": "string"}}, "required": ["role_described", "requirements", "verdict", "reason"]}

_cache: dict = {"at": 0.0, "map": {}}


def _hash(job: dict) -> str:
    text = f'{job.get("title")}|{(job.get("description") or "")[:8000]}'.replace("\u2019", "'")  # as features() sees it
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def verdicts() -> dict:
    """job_id -> stored check (cached for 30 s: rescoring reads it once per job)."""
    if time.time() - _cache["at"] > 30:
        with db.conn() as c:
            _cache["map"] = {r["job_id"]: dict(r) for r in c.execute("SELECT * FROM recruiter")}
        _cache["at"] = time.time()
    return _cache["map"]


def for_job(job: dict) -> dict | None:
    v = verdicts().get(job.get("id", ""))
    return v if v and v["desc_hash"] == _hash(job) else None  # a changed posting needs a fresh check


# "Software Engineer Intern - ASU", "(UCLA students)": a posting for one school's students
OTHER_SCHOOL = re.compile(r"(\s[-–(]\s*[A-Z]{2,5}\)?\s*$)|\b(university|college|campus)\b|\bstudents? (of|at) [A-Z]")
OFF_TERM = re.compile(r"\b(fall|winter|spring|autumn)\b", re.I)


def rules(job: dict, verdict: str) -> tuple[str, list[str]]:
    """Strict caps on top of the model, which is too generous with generic startup postings."""
    from . import matching
    title, desc = job.get("title") or "", job.get("description") or ""
    why = []
    from .network import _school_re
    if OTHER_SCHOOL.search(title) and not _school_re().search(title):
        why.append("for one school's students")
    if OFF_TERM.search(title) and not re.search(r"\bsummer\b", title, re.I):
        why.append("not a summer internship")
    if why:
        return "reject", why
    feat = job.get("features") or {}
    if isinstance(feat, str):
        feat = json.loads(feat or "{}")
    # generic SWE / data / other-CS posting with no signals, ML or health work in it: any CS student qualifies,
    # so meeting the requirements is no edge: never better than 'maybe'
    generic = (feat.get("pref_rank") or 14) >= 10 and not matching.P_ML.search(title) \
        and matching._distinct(matching.P_SIGNALS_D, desc) < 3 and matching._distinct(matching.P_HEALTH_D, desc) < 2
    if verdict == "shortlist" and generic:
        return "maybe", ["generic software posting: meeting it is no edge"]
    return verdict, []


def _applicant() -> dict:
    """Who is being screened, from your profile."""
    from . import profile as profile_mod
    p = profile_mod.load()
    e, auth = p.get("education", {}), p.get("work_auth", {})
    bits = [f'{e.get("degree") or "BS"} {e.get("major") or ""}'.strip()]
    if (e.get("graduation") or "")[:4]:
        bits.append(f'class of {e["graduation"][:4]}')
    if e.get("gpa"):
        bits.append(f'GPA {e["gpa"]} (a GPA minimum at or below it is met)')
    if auth.get("status"):
        bits.append(f'work authorization: {auth["status"]}')
    terms = p.get("preferences", {}).get("terms") or ["the term the posting names"]
    return {"applicant": ", ".join(bits), "term": terms[0].upper(), "school": e.get("school") or "the applicant's school"}


def check(job: dict) -> dict:
    from .ideas import _about_you
    out = llm.complete(SYSTEM, _about_you()[:6500], PROMPT.format(
        company=job["company"], title=job["title"], desc=(job.get("description") or "")[:6000], **_applicant()),
        schema=SCHEMA, max_tokens=1500) or {}
    if out.get("verdict") not in ("shortlist", "maybe", "reject"):
        raise ValueError("no verdict")
    if not out.get("role_described", True):
        out["verdict"] = "reject"
    missing = [r["requirement"] for r in out.get("requirements", []) if not r.get("met")][:5]
    if missing and out["verdict"] == "shortlist":
        out["verdict"] = "maybe"  # a missed hard requirement is never a shortlist
    out["verdict"], why = rules(job, out["verdict"])
    missing = (why + missing)[:5]
    with db.conn() as c:
        c.execute("INSERT OR REPLACE INTO recruiter VALUES (?,?,?,?,?,?,?)",
                  (job["id"], _hash(job), out["verdict"], json.dumps(missing), (out.get("reason") or "")[:300],
                   1 if out.get("role_described", True) else 0, db.now()))
    _cache["at"] = 0
    return out


def run(limit: int = 30, min_score: float = 70) -> dict:
    """Checks the top unchecked jobs of the deck, then rescores them."""
    from . import matching
    if not llm.enabled() or not _LOCK.acquire(blocking=False):
        return {"ok": False, "reason": "busy or no model"}
    try:
        with db.conn() as c:
            rows = [db.row(r) for r in c.execute(
                "SELECT * FROM jobs WHERE active=1 AND swipe='' AND score>=? ORDER BY score DESC LIMIT ?",
                (min_score, limit * 4))]
        todo = [j for j in rows if not for_job(j)][:limit]
        done = []
        for k, j in enumerate(todo, 1):
            STATE.update(state="running", step=f"{k}/{len(todo)}: {j['company']}", at=int(time.time()))
            try:
                v = check(j)
                done.append(j["id"])
                log.info("recruiter: %s / %s -> %s", j["company"], j["title"][:50], v["verdict"])
            except Exception as e:  # noqa: BLE001
                log.warning("recruiter check failed for %s: %s", j["id"], e)
        if done:
            matching.rescore_all(done)
        STATE.update(state="done", step=f"checked {len(done)}", at=int(time.time()))
        return {"ok": True, "checked": len(done)}
    finally:
        _LOCK.release()


def reapply_rules() -> int:
    """Applies rules() to the stored checks (after the rules change), then rescores those jobs."""
    from . import matching
    changed = []
    with db.conn() as c:
        rows = c.execute("SELECT r.*, j.title, j.description, j.features FROM recruiter r JOIN jobs j ON j.id=r.job_id").fetchall()
        for r in rows:
            v, why = rules(dict(r), r["verdict"])
            if v != r["verdict"]:
                miss = (why + json.loads(r["missing"] or "[]"))[:5]
                c.execute("UPDATE recruiter SET verdict=?, missing=? WHERE job_id=?", (v, json.dumps(miss), r["job_id"]))
                changed.append(r["job_id"])
    _cache["at"] = 0
    if changed:
        matching.rescore_all(changed)
    return len(changed)
