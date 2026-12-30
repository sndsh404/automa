"""The daily loop: discover -> score -> pick best (swipes + autopilot) -> tailor -> fill -> ask/submit."""
import json
import logging
import re
import threading
import time
from datetime import datetime

from . import applier, config, db, essay_flow, mail, matching, notify, sources, tailor, upcoming

log = logging.getLogger("automa.pipeline")


def _today_start() -> int:
    d = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return int(d.timestamp())


def applied_today() -> int:
    """Applications actually sent today (the counter on the Matches screen)."""
    with db.conn() as c:
        return c.execute("SELECT COUNT(*) n FROM applications WHERE submitted_at>=?",
                         (_today_start(),)).fetchone()["n"]


def drafted_today() -> int:
    """Drafts started today: autopilot's daily quota."""
    with db.conn() as c:
        return c.execute("SELECT COUNT(*) n FROM applications WHERE created_at>=? AND status<>'skipped'",
                         (_today_start(),)).fetchone()["n"]


def backlog() -> int:
    """Drafts waiting on you (review or finish in the in-app browser)."""
    with db.conn() as c:
        return c.execute("SELECT COUNT(*) n FROM applications WHERE status IN "
                         "('queued','tailoring','filling','needs_input','needs_review','manual')").fetchone()["n"]


def queue(job_id: str) -> None:
    with db.conn() as c:
        c.execute("INSERT OR IGNORE INTO applications(job_id,status,created_at,updated_at) VALUES(?,?,?,?)",
                  (job_id, "queued", db.now(), db.now()))


def swipe(job_id: str, direction: str) -> None:
    """right / super (like / star: draft it), left (pass), clear (take back a like or star: keep the application,
    normal order), dislike (changed your mind after reading it: skip its open application too)."""
    stored = {"clear": "auto", "dislike": "left"}.get(direction, direction)
    with db.conn() as c:
        c.execute("UPDATE jobs SET swipe=? WHERE id=?", (stored, job_id))
        if direction == "dislike":
            _skip_open(c, job_id, "You disliked it")
        # only this role's other cities / boards: the full mark_duplicates (with close_twin_drafts) takes ~11 s
        # and holds the write lock, so quick swipes from the phone queued behind it and failed "database is locked"
        mark_role_duplicates(c, job_id)
    matching.learn(job_id, {"clear": "unlike"}.get(direction, direction))
    if direction in ("right", "super"):
        queue(job_id)


def _skip_open(c, job_id: str, note: str) -> None:
    """Stop an application that hasn't been sent (sent ones stay as they are) and clear its inbox items."""
    c.execute(f"UPDATE applications SET status='skipped', notes=?, updated_at=? WHERE job_id=? AND status IN "
              f"('queued','tailoring','filling','needs_input','needs_review','manual','failed')", (note, db.now(), job_id))
    c.execute("UPDATE inbox SET resolved=1 WHERE job_id=? AND resolved=0", (job_id,))


FLAG_REASONS = {"closed": "Closed", "not_real": "Not the employer's posting", "ineligible": "Not eligible",
                "not_relevant": "Not related to you", "other": "Flagged"}


def flag(job_id: str, reason: str, comment: str = "") -> dict:
    """You flagged a posting: hide it and every repost of the role, stop its draft, and remember why
    (a reposting site is blocked for good; 'not related' teaches the ranking)."""
    with db.conn() as c:
        j = c.execute("SELECT company, title, url FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not j:
            return {"ok": False}
        c.execute("INSERT OR REPLACE INTO flags(job_id,reason,comment,company,title,url,created_at) VALUES(?,?,?,?,?,?,?)",
                  (job_id, reason, comment.strip(), j["company"], j["title"], j["url"], db.now()))
        c.execute("UPDATE jobs SET swipe='flag', active=CASE WHEN ? THEN 0 ELSE active END WHERE id=?",
                  (int(reason != "not_relevant"), job_id))
        note = FLAG_REASONS.get(reason, "Flagged") + (f": {comment.strip()}" if comment.strip() else "")
        _skip_open(c, job_id, f"You flagged it. {note}")
        mark_role_duplicates(c, job_id)  # this role's reposts only: the full scan took ~10 s per flag
    if reason == "not_real":  # the link goes to a job-matching site: never take postings from it again
        host = matching._host(j["url"])
        if host and not matching.ATS_HOSTS.search(j["url"]):
            db.kv_set("blocked_hosts", sorted(set(db.kv_get("blocked_hosts", [])) | {host}))
    if reason in ("not_relevant", "other"):
        matching.learn(job_id, "flag")
    db.kv_set("flags_version", db.kv_get("flags_version", 0) + 1)  # matching reloads what you've flagged
    return {"ok": True}


def refresh_applicants(limit: int = 40, every_h: float = 3) -> dict:
    """LinkedIn's applicant count was read once, when a posting was found: 'first 25' on day one is 200+ a day
    later. Re-read it for the deck's best LinkedIn cards and your open drafts, then rescore.
    Counts live in kv 'applicants_live', not in the description: editing that would void the recruiter check."""
    now = time.time()
    checked = {k: t for k, t in db.kv_get("applicants_checked", {}).items() if now - t < 7 * 86400}
    live = {k: v for k, v in db.kv_get("applicants_live", {}).items() if k in checked}
    with db.conn() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT DISTINCT j.id, j.url, j.score FROM jobs j LEFT JOIN applications a ON a.job_id=j.id "
            "WHERE j.active=1 AND j.url LIKE '%linkedin.com%' AND ((j.swipe IN ('', 'auto') AND j.score >= 50) "
            "OR a.status IN ('queued', 'needs_review', 'manual')) ORDER BY j.score DESC")]
    rows = [r for r in rows if now - checked.get(r["id"], 0) > every_h * 3600][:limit]
    updates, closed = sources.linkedin_applicants(rows)
    with db.conn() as c:
        for i in closed:
            c.execute("UPDATE jobs SET active=0 WHERE id=?", (i,))
            _skip_open(c, i, "Closed: LinkedIn says it's no longer accepting applications")
    checked.update({i: int(now) for i in list(updates) + closed})
    live.update(updates)
    db.kv_set("applicants_checked", checked)
    db.kv_set("applicants_live", live)
    if updates:
        matching.rescore_all(list(updates))
    log.info("applicant refresh: %d of %d postings updated, %d closed", len(updates), len(rows), len(closed))
    return {"checked": len(rows), "updated": len(updates), "closed": len(closed)}


def check_closed(limit: int = 200) -> dict:
    """Open applications and liked jobs whose posting has closed since: skip them before you spend time there."""
    with db.conn() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT j.id, j.url FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.status IN "
            "('queued','needs_input','needs_review','manual') ORDER BY a.updated_at DESC LIMIT ?", (limit,))]
    closed = [r["id"] for r in rows if sources.posting_closed(r["url"])]
    # JavaScript sites look blank to the plain fetch: read those in a real browser
    js = [r for r in rows if r["id"] not in closed and not any(h in r["url"] for h in sources.API_HOSTS)]
    gone = sources.browser_closed([r["url"] for r in js])
    closed += [r["id"] for r in js if r["url"] in gone]
    with db.conn() as c:
        for i in closed:
            c.execute("UPDATE jobs SET active=0 WHERE id=?", (i,))
            _skip_open(c, i, "Closed: the posting is no longer open")
    log.info("closed check: %d of %d postings closed", len(closed), len(rows))
    return {"checked": len(rows), "closed": len(closed)}


def _tier(r) -> int:
    feat = json.loads(r["features"] or "{}")
    return feat.get("tier") or matching.tier(feat, {"company": r["company"]})


def _priority(r) -> float:
    feat = json.loads(r["features"] or "{}")
    return feat.get("priority") or matching.priority(feat, {"company": r["company"]})


def focus_state(c) -> tuple[dict, set]:
    """(company key -> applications that count toward its cap, every (company, role) already drafted or skipped)."""
    taken, roles = {}, set()
    for r in c.execute("SELECT j.company, j.title, a.status FROM applications a JOIN jobs j ON j.id=a.job_id"):
        ck = matching.company_key(r["company"])
        roles.add((ck, matching.role_key(r["title"])))
        if r["status"] not in ("skipped", "failed"):
            taken[ck] = taken.get(ck, 0) + 1
    return taken, roles

POSTING_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
POSTING_NUM = re.compile(r"(?<![\d])\d{7,}(?![\d])|\bR-?\d{5,}\b", re.I)


def same_posting(c, job_id: str) -> list[str]:
    """Other tracked jobs that are the same posting, found through another board (e.g. Simplify's ?embed=true
    link and the company's own Ashby link): a UUID is unique on its own, a numeric id only within one company."""
    row = c.execute("SELECT url, company FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row or not row["url"]:
        return []
    out = set()
    for u in POSTING_UUID.findall(row["url"]):
        out |= {r["id"] for r in c.execute("SELECT id FROM jobs WHERE url LIKE ?", (f"%{u}%",))}
    for n in POSTING_NUM.findall(row["url"]):
        out |= {r["id"] for r in c.execute("SELECT id FROM jobs WHERE url LIKE ? AND lower(company)=lower(?)",
                                           (f"%{n}%", row["company"]))}
    out.discard(job_id)
    return sorted(out)

DONE = ("submitted", "interview", "offer", "rejected")


def close_twin_drafts(c) -> int:
    """An open draft whose posting you already applied to through another board's copy takes that copy's status."""
    n = 0
    for r in c.execute(f"SELECT job_id, status FROM applications WHERE status IN ({','.join('?'*len(DONE))})", DONE).fetchall():
        for i in same_posting(c, r["job_id"]):
            n += c.execute("UPDATE applications SET status=?, notes='Same posting as one you already applied to', "
                           "updated_at=? WHERE job_id=? AND status IN ('queued','approved','needs_review','manual')",
                           (r["status"], db.now(), i)).rowcount
            c.execute("UPDATE inbox SET resolved=1 WHERE job_id=? AND kind IN ('manual_step','review_draft','followup')", (i,))
    return n


def mark_duplicates(c) -> int:
    """Hide every posting of a role you've already decided on (swiped, drafted or skipped), whatever its city."""
    decided = {(matching.company_key(r["company"]), matching.role_key(r["title"]))
               for r in c.execute("SELECT company, title FROM jobs WHERE swipe NOT IN ('', 'dup')")}
    dups = [r["id"] for r in c.execute("SELECT id, company, title FROM jobs WHERE swipe='' AND score>=0")
            if (matching.company_key(r["company"]), matching.role_key(r["title"])) in decided]
    c.executemany("UPDATE jobs SET swipe='dup' WHERE id=?", [(i,) for i in dups])
    close_twin_drafts(c)  # the same posting found on two boards: applying to one settles both
    return len(dups)


def mark_role_duplicates(c, job_id: str) -> int:
    """After one swipe: hide the other postings of that same role (other cities, other boards). Nothing else
    changed, so this skips the full scan and close_twin_drafts (a swipe never marks anything submitted)."""
    j = c.execute("SELECT company, title FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not j:
        return 0
    key = (matching.company_key(j["company"]), matching.role_key(j["title"]))
    dups = [r["id"] for r in c.execute("SELECT id, company, title FROM jobs WHERE swipe='' AND score>=0 AND id<>?",
                                       (job_id,))
            if (matching.company_key(r["company"]), matching.role_key(r["title"])) == key]
    c.executemany("UPDATE jobs SET swipe='dup' WHERE id=?", [(i,) for i in dups])
    return len(dups)


def autopilot() -> int:
    """Fill the day's quota from your focus tiers: tier first, fit second, at most MAX_PER_COMPANY per
    employer (TikTok = ByteDance, Amazon Science = Amazon), one posting per role. Big names only when you star."""
    # no piling up: nothing new while MAX_BACKLOG drafts already wait on you, except your connections
    # (past offers / interviews, school ties): they still get drafted within the daily target
    daily = config.DAILY_TARGET - drafted_today()
    room = min(daily, config.MAX_BACKLOG - backlog())
    if daily <= 0:
        return 0
    picked = []
    with db.conn() as c:
        mark_duplicates(c)
        taken, roles = focus_state(c)
        rows = c.execute(
            # connections (school ties, past offers / interviews) get drafted from a lower fit score, and so do
            # your focus lanes 1-4 (biosignal, audio / DSP, medical devices, imaging): their titles rarely say
            # "ML" or "software", so the learned score underrates them while they draw half the applicants
            "SELECT id, company, title, features FROM jobs WHERE swipe='' AND active=1 AND "
            "(score>=? OR (json_extract(features, '$.priority') < 1 AND score>=45) "
            "OR (json_extract(features, '$.pref_rank') <= 4 AND score>=?)) "
            "AND COALESCE(json_extract(features, '$.pref_rank'), 14) <= 14 "  # matching.OTHER: on your list
            # postings from the last week get today's drafts first
            f"ORDER BY {matching.fresh_sql()} DESC, "
            "COALESCE(json_extract(features, '$.priority'), json_extract(features, '$.tier'), 3), score DESC",
            (config.AUTOPILOT_MIN_SCORE, config.AUTOPILOT_LANE_MIN_SCORE)).fetchall()
        for r in rows:
            if len(picked) >= daily:
                break
            is_connection = (json.loads(r["features"] or "{}").get("priority") or 9) < 1  # on-track connection
            if len(picked) >= room and not is_connection:
                continue
            ck, rk = matching.company_key(r["company"]), matching.role_key(r["title"])
            t = _tier(r)
            if t > config.AUTOPILOT_MAX_TIER or (ck, rk) in roles or taken.get(ck, 0) >= matching.company_cap(t, ck):
                continue
            picked.append(r["id"])
            roles.add((ck, rk))
            taken[ck] = taken.get(ck, 0) + 1
        for i in picked:
            c.execute("UPDATE jobs SET swipe='auto' WHERE id=?", (i,))
        mark_duplicates(c)
    for i in picked:
        queue(i)
    return len(picked)


OPEN = ("queued", "needs_input", "needs_review", "manual")


def refocus(dry_run: bool = False) -> dict:
    """Trim the open queue to the same rules autopilot follows: one posting per role, at most MAX_PER_COMPANY
    per employer (submitted ones count first), big names only if you swiped right / starred.
    Starred (★) drafts are always kept. Nothing is deleted: trimmed drafts become 'skipped' with a note."""
    with db.conn() as c:
        open_ids = [r["job_id"] for r in c.execute(
            f"SELECT job_id FROM applications WHERE status IN ({','.join('?' * len(OPEN))})", OPEN)]
    matching.rescore_all(open_ids)  # with today's rules, not the ones they were drafted under
    with db.conn() as c:
        rows = c.execute(
            "SELECT a.job_id, a.status, j.company, j.title, j.score, j.swipe, j.features FROM applications a "
            "JOIN jobs j ON j.id=a.job_id").fetchall()
        taken, roles, keep, skip = {}, set(), [], []
        for r in rows:  # what's already sent (or rejected / interviewing) is fixed and counts first
            if r["status"] not in OPEN + ("skipped", "failed"):
                ck = matching.company_key(r["company"])
                taken[ck] = taken.get(ck, 0) + 1
                roles.add((ck, matching.role_key(r["title"])))
        open_rows = sorted((r for r in rows if r["status"] in OPEN),
                           key=lambda r: (r["swipe"] != "super", r["swipe"] != "right", _priority(r), -r["score"]))
        for r in open_rows:
            ck, rk = matching.company_key(r["company"]), matching.role_key(r["title"])
            why = None
            t = _tier(r)
            if (ck, rk) in roles:
                why = "same role as another application"
            elif r["swipe"] != "super":
                if r["score"] < 0:
                    why = "no longer eligible (grad-only, postdoc, citizenship...)"
                elif r["swipe"] != "right" and t > config.AUTOPILOT_MAX_TIER:
                    why = "big company, not starred"
                elif taken.get(ck, 0) >= matching.company_cap(t, ck):
                    why = f"already applying at {r['company']}"
            if why:
                skip.append((r, why))
                continue
            keep.append(r)
            roles.add((ck, rk))
            taken[ck] = taken.get(ck, 0) + 1
        if not dry_run:
            c.executemany("UPDATE applications SET status='skipped', notes=?, updated_at=? WHERE job_id=?",
                          [(f"Refocus: {why}", db.now(), r["job_id"]) for r, why in skip])
            c.executemany("UPDATE inbox SET resolved=1 WHERE job_id=? AND resolved=0", [(r["job_id"],) for r, _ in skip])
            mark_duplicates(c)
    reasons = {}
    for _, why in skip:
        k = "company cap reached" if why.startswith("already") else why
        reasons[k] = reasons.get(k, 0) + 1
    return {"kept": len(keep), "skipped": len(skip), "why": reasons,
            "kept_list": [(r["company"], r["title"], _tier(r)) for r in keep]}


def discover_and_rank() -> dict:
    db.kv_set("last_discover", int(time.time()))
    counts = sources.discover()
    removed = sources.removed_from_boards()
    with db.conn() as c:
        for i in removed:
            _skip_open(c, i, "Closed: the company took the posting down")
    log.info("discover: %d postings gone from their boards", len(removed))
    matching.rescore_all()
    deep = sources.deep_score()  # read the top title-only postings, then rank again with what they say
    scored = matching.rescore_all()
    picked = autopilot()
    with db.conn() as c:
        fresh = c.execute("SELECT COUNT(*) n FROM jobs WHERE swipe='' AND score>=60").fetchone()["n"]
        # just posted and a good fit, not alerted before: these are worth opening the app for today
        new = c.execute(f"SELECT id, company, title FROM jobs WHERE swipe IN ('', 'auto') AND active=1 AND "
                        f"{matching.fresh_sql()} AND {matching.good_sql()} ORDER BY score DESC").fetchall()
    alerted = set(db.kv_get("fresh_alerted", []))
    new = [r for r in new if r["id"] not in alerted]
    if new:
        names = ", ".join(r["company"] for r in new[:3]) + (f" +{len(new) - 3}" if len(new) > 3 else "")
        notify.send(f"Just posted: {len(new)} match{'es' if len(new) > 1 else ''}",
                    f"{names}. Posted this week: apply today while early applicants get read.",
                    {"tab": "swipe"}, urgent=True)
        db.kv_set("fresh_alerted", (list(alerted) + [r["id"] for r in new])[-2000:])
    elif fresh:
        notify.send("New matches", f"{fresh} matches waiting to swipe; autopilot queued {picked}.", {"tab": "swipe"})
    return {"new": counts, "removed": len(removed), "deep_score": deep, "scored": scored, "autopilot_queued": picked}


TRANSIENT = re.compile(r"ERR_NAME_NOT_RESOLVED|ERR_INTERNET_DISCONNECTED|ERR_NETWORK_CHANGED|ERR_CONNECTION_"
                       r"|ERR_TIMED_OUT|ConnectError|ConnectTimeout|ReadTimeout|Timeout \d+ms exceeded.*goto")
_browser_lock = threading.Lock()


def recover_interrupted() -> int:
    """After a restart: resume work that was cut off. An interrupted SUBMIT is never retried
    automatically (it may have gone through), it comes back to you to check."""
    with db.conn() as c:
        n = c.execute("UPDATE applications SET status='queued', updated_at=? WHERE status IN ('tailoring','filling')",
                      (db.now(),)).rowcount
        n += c.execute("UPDATE applications SET status='needs_review', notes=?, updated_at=? WHERE status='submitting'",
                       ("Interrupted while submitting. Check the site or your email before approving again.",
                        db.now())).rowcount
        n += c.execute("UPDATE applications SET status='queued', notes='retrying after a network error', updated_at=? "
                       "WHERE status='failed' AND notes LIKE '%ERR_NAME_NOT_RESOLVED%'", (db.now(),)).rowcount
    return n  # one headless browser at a time (scheduler + approvals)


def _job_row(job_id: str) -> tuple[dict, dict]:
    with db.conn() as c:
        r = c.execute("SELECT a.*, j.* FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.job_id=?",
                      (job_id,)).fetchone()
    job = db.row(r)
    job["id"] = r["job_id"]
    return job, dict(r)


def process_queue(limit: int = 5) -> list[tuple[str, str]]:
    """Draft queued applications (tailor + fill, never submit) and submit the ones you approved."""
    with db.conn() as c:
        ids = [r["job_id"] for r in c.execute(
            "SELECT a.job_id FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.status IN ('queued','approved') "
            "ORDER BY a.status='approved' DESC, j.swipe='super' DESC, "
            "COALESCE(json_extract(j.features, '$.priority'), json_extract(j.features, '$.tier'), 3), j.score DESC LIMIT ?", (limit,))]
    done = []
    for job_id in ids:
        job, app = _job_row(job_id)
        with _browser_lock:
            try:
                if app["status"] == "approved":
                    status = _submit(job, app)
                else:
                    if sources.posting_closed(job["url"]):
                        with db.conn() as c:
                            c.execute("UPDATE jobs SET active=0 WHERE id=?", (job_id,))
                            _skip_open(c, job_id, "Closed: the posting is no longer open")
                        done.append((job_id, "closed"))
                        continue
                    applier._set_status(job_id, "tailoring")
                    job = sources.ensure_description(job)
                    resume = tailor.tailor(job)
                    applier._set_status(job_id, "filling", resume_path=json.dumps(resume))
                    status = applier.prepare_draft(job, resume)
            except Exception as e:
                if TRANSIENT.search(str(e)):  # laptop offline / DNS blip: try again on the next run
                    log.warning("network problem for %s, will retry: %s", job_id, str(e)[:120])
                    applier._set_status(job_id, "approved" if app["status"] == "approved" else "queued",
                                        notes="retrying after a network error")
                    status = "retry"
                else:
                    log.exception("application step failed for %s", job_id)
                    applier._set_status(job_id, "failed", notes=str(e)[:500])
                    status = "failed"
        if status == "needs_review" and app["status"] != "approved":  # a new draft, not a failed submit
            try:  # outside the browser lock: writing takes minutes, and an approved submit must not wait for it
                essay_flow.prepare(job)
            except Exception:  # the filled form is still worth reviewing
                log.exception("essays failed for %s", job_id)
            applier.announce(job)
        done.append((job_id, status))
        time.sleep(2)
    return done


def _submit(job: dict, app: dict) -> str:
    draft = json.loads(app["draft"] or "{}")
    approved = draft.get("approved", {})
    resume = draft.get("resume", {})
    path = resume.get("master_pdf") if approved.get("use_master") else (resume.get("pdf") or resume.get("docx"))
    applier._set_status(job["id"], "submitting")
    return applier.submit_final(job, approved.get("values", {}), path)


def submit_now(job_id: str) -> str:
    """Called right after you approve, so you see the result within a minute."""
    with _browser_lock:
        job, app = _job_row(job_id)
        if app["status"] != "approved":
            return app["status"]
        return _submit(job, app)


def check_mail() -> dict:
    try:
        return mail.sync()
    except Exception as e:  # wrong app password, Gmail down: log it, try again next run
        log.warning("gmail sync failed: %s", e)
        return {"error": str(e)[:200]}


def daily_upcoming() -> int:
    return upcoming.check_pages()
