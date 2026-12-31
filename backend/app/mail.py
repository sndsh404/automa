"""Gmail sync: reads (never sends, deletes or marks read) recruiting emails and updates the tracker.

Uses IMAP with a Google app password (GMAIL_ADDRESS + GMAIL_APP_PASSWORD in .env), so no Google Cloud
project is needed. Every message is matched to one of your applications by company name, then classified
with plain rules (free, no LLM):
  offer > rejected > interview/assessment > confirmation ("we received your application")
"""
import email
import imaplib
import json
import logging
import os
import re
from datetime import datetime, timedelta
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime

from . import db, matching, notify

log = logging.getLogger("automa.mail")

ADDRESS = os.getenv("GMAIL_ADDRESS", "")
PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "")
FIRST_LOOKBACK_DAYS = 45

RULES = [  # first match wins
    ("offer", re.compile(r"pleased to (offer|extend)|offer letter|extend(ing)? (you )?an offer|congratulations.{0,80}offer", re.I | re.S)),
    ("rejected", re.compile(
        # "we've decided not to move forward with your application" (Ashby's default rejection)
        r"unfortunately|not (be )?(moving|move) forward|(decided|chosen|opted) not to (move|go) forward|"
        r"(decided|chosen|opted) not to (proceed|pursue|advance)|won'?t be (moving|proceeding)|"
        r"decided (not )?to (move|proceed|pursue).{0,40}(other|another)|"
        r"other candidates|not (been )?selected|position has (been|now been) filled|will not be (proceeding|moving)|"
        r"regret to inform|no longer (being )?consider|not a (fit|match) at this time", re.I | re.S)),
    # "you applied after our deadline, so you'll be considered in our next round of interviews": still waiting
    ("submitted", re.compile(
        r"(will|you'?ll) be considered (in|for) (our|the) next round|"
        r"(came in|arrived|submitted|applied) after (our|the) .{0,40}deadline", re.I | re.S)),
    ("interview", re.compile(
        r"schedule (an?|your) (interview|call|chat|conversation)|invit(e|ing) you to (an? |the )?(interview|chat|call|next round)|"
        r"phone screen|technical (interview|screen)|online assessment|coding (challenge|assessment|test)|"
        r"hackerrank|codesignal|codility|hirevue|karat|your availability|"
        r"(mov\w*|advanc\w*|proceed\w*) (you )?(forward )?(on )?to the next (round|stage)", re.I | re.S)),
    ("submitted", re.compile(
        r"thank(s| you) for (applying|your application|submitting)|application (has been |was )?(received|submitted)|"
        r"we('ve| have) received your application|received your application|confirm(ing)? (receipt|your application)", re.I | re.S)),
]
JOBISH = re.compile(r"\b(application|applying|applied|candidacy|candidate|position|role|intern(ship)?|recruit\w*)\b", re.I)
ROLE = re.compile(r"\b(?:for|to|in) (?:the|our) (.{4,120}?) (?:role|position|opening|internship|program)\b", re.I)
# Applicant-tracking systems mail on behalf of many employers ("Forterra <no-reply@ats.rippling.com>"),
# so their sender domain says nothing about which company the email is from.
ATS_DOMAIN = re.compile(r"(^|\.)(ats\.rippling\.com|greenhouse(-mail)?\.io|ashbyhq\.com|lever\.co|hire\.lever\.co|"
                        r"myworkday(jobs)?\.com|workday\.com|smartrecruiters\.com|icims\.com|jobvite\.com|"
                        r"bamboohr\.com|workablemail\.com|workable\.com|breezy\.hr|teamtailor\.com|"
                        r"successfactors\.com|taleo\.net|gem\.com|dover\.com|recruitee\.com)$", re.I)
SUFFIX = re.compile(r"\b(inc|llc|ltd|corp|corporation|co|company|technologies|labs?|group|the)\b\.?", re.I)
# Statuses an email may move an application out of, per kind (never downgrades an offer).
MOVES = {
    "submitted": {"queued", "tailoring", "filling", "needs_review", "manual", "approved", "submitting", "unconfirmed", "failed"},
    "interview": {"submitted", "manual", "needs_review", "approved", "submitting", "unconfirmed", "failed"},
    "rejected": {"submitted", "manual", "needs_review", "approved", "submitting", "unconfirmed", "failed", "interview"},
    "offer": {"submitted", "manual", "needs_review", "approved", "submitting", "unconfirmed", "failed", "interview", "rejected"},
}


def enabled() -> bool:
    return bool(ADDRESS and PASSWORD)


def _dec(v: str | None) -> str:
    return str(make_header(decode_header(v))) if v else ""


def _body(msg: email.message.Message) -> str:
    parts = msg.walk() if msg.is_multipart() else [msg]
    plain, html = "", ""
    for p in parts:
        ctype = p.get_content_type()
        if p.get_content_maintype() == "multipart" or p.get("Content-Disposition", "").startswith("attachment"):
            continue
        try:
            text = p.get_payload(decode=True).decode(p.get_content_charset() or "utf-8", "ignore")
        except Exception:
            continue
        if ctype == "text/plain":
            plain += text
        elif ctype == "text/html":
            html += text
    if not plain and html:
        plain = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
        plain = re.sub(r"<[^>]+>", " ", plain)
    return re.sub(r"\s+", " ", plain).strip()[:6000]


def _norm(company: str) -> str:
    return re.sub(r"\s+", " ", SUFFIX.sub(" ", re.sub(r"[^\w\s&]", " ", company.lower()))).strip()


def classify(subject: str, body: str) -> str | None:
    text = f"{subject}\n{body}"
    if not JOBISH.search(text) and not re.search(
            r"\b(?:complete|take|start) (?:your|the) (?:online|coding|technical) assessment\b", subject, re.I):
        return None
    for kind, pat in RULES:
        if pat.search(text):
            return kind
    return None


GENERIC = {"intern", "internship", "summer", "fall", "spring", "winter", "the", "and", "of", "for", "co", "op"}


def _words(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", t.lower()) if w not in GENERIC and not w.isdigit()}


def same_role(a: str, b: str) -> bool:
    """Most of the distinctive words of the shorter title appear in the other one."""
    x, y = _words(a), _words(b)
    small = min(x, y, key=len)
    return not small or len(x & y) / len(small) >= 0.7


def match_application(sender: str, subject: str, body: str, apps: list[dict]) -> dict | None:
    """The application this email is about: company name in sender, subject or body; title breaks ties."""
    name, addr = parseaddr(sender)
    domain = addr.split("@")[-1].lower()
    if ATS_DOMAIN.search(domain):
        domain = ""
    hay_head = f"{name} {subject}".lower()
    hay_body = body[:3000].lower()
    role = ROLE.search(f"{subject} {body[:1500]}")
    role = role.group(1) if role else ""
    best, best_score = None, 0.0
    for a in apps:
        co = _norm(a["company"])
        if len(co) < 3:
            continue
        pat = re.compile(rf"(?<![a-z0-9]){re.escape(co)}(?![a-z0-9])")
        s = 0.0
        if domain and co.replace(" ", "") in domain.replace("-", ""):
            s += 3
        if pat.search(hay_head):
            s += 2
        if pat.search(hay_body):
            s += 1
        if not s:
            continue
        if role:  # the email names a role: it must be this one (you may have applied to another role yourself)
            if not same_role(role, a["title"]):
                continue
            s += 1
        else:
            words = [w for w in re.findall(r"[a-z]{4,}", a["title"].lower()) if w not in ("intern", "internship", "summer")]
            s += 0.2 * sum(w in hay_head or w in hay_body for w in words)
        s += len(co) / 1000  # prefer the more specific company name
        if s > best_score:
            best, best_score = a, s
        elif s == best_score:
            # Never attach a follow-up to a role based on database order.
            best = None
    return best


def _apps() -> list[dict]:
    with db.conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT a.job_id, a.status, j.company, j.title FROM applications a JOIN jobs j ON j.id=a.job_id "
            "WHERE a.status NOT IN ('skipped') ORDER BY a.updated_at DESC")]


def sync() -> dict:
    """Read new mail since the last run and apply what it says to the tracker."""
    if not enabled():
        return {"enabled": False}
    apps = _apps()
    if not apps:
        return {"enabled": True, "checked": 0, "updated": 0}
    state = db.kv_get("gmail_state", {})
    seen = updated = 0
    imap = imaplib.IMAP4_SSL("imap.gmail.com")
    try:
        imap.login(ADDRESS, PASSWORD)
        typ, data = imap.select("INBOX", readonly=True)  # readonly: nothing is marked read
        v = imap.response("UIDVALIDITY")[1][0]  # reading it consumes it
        validity = v.decode() if v else ""
        last = state.get("last_uid", 0) if state.get("validity") == validity else 0
        if last:
            typ, data = imap.uid("search", None, f"UID {last + 1}:*")
        else:
            since = (datetime.now() - timedelta(days=FIRST_LOOKBACK_DAYS)).strftime("%d-%b-%Y")
            typ, data = imap.uid("search", None, f"SINCE {since}")
        uids = [int(u) for u in data[0].split() if int(u) > last]
        for uid in uids[-500:]:
            typ, raw = imap.uid("fetch", str(uid), "(BODY.PEEK[])")
            if typ != "OK" or not raw or not isinstance(raw[0], tuple):
                continue
            msg = email.message_from_bytes(raw[0][1])
            seen += 1
            updated += _handle(msg, apps)
            last = max(last, uid)
        state = {"validity": validity, "last_uid": last, "at": db.now()}
        db.kv_set("gmail_state", state)
    finally:
        try:
            imap.logout()
        except Exception:
            pass
    return {"enabled": True, "checked": seen, "updated": updated}


def _handle(msg: email.message.Message, apps: list[dict]) -> int:
    msg_id = msg.get("Message-ID", "") or f'{msg.get("Date")}{msg.get("Subject")}'
    with db.conn() as c:
        if c.execute("SELECT 1 FROM emails WHERE msg_id=?", (msg_id,)).fetchone():
            return 0
    subject, sender = _dec(msg.get("Subject")), _dec(msg.get("From"))
    body = _body(msg)
    kind = classify(subject, body)
    if not kind:
        return 0
    app = match_application(sender, subject, body, apps)
    if not app:
        return 0
    try:
        received = int(parsedate_to_datetime(msg.get("Date")).timestamp())
    except Exception:
        received = db.now()
    with db.conn() as c:
        c.execute("INSERT OR IGNORE INTO emails(msg_id,job_id,kind,subject,sender,snippet,received_at) "
                  "VALUES(?,?,?,?,?,?,?)", (msg_id, app["job_id"], kind, subject[:300], sender[:200], body[:500], received))
        cur = c.execute("SELECT status FROM applications WHERE job_id=?", (app["job_id"],)).fetchone()["status"]
        if cur == kind == "submitted":
            c.execute("UPDATE inbox SET resolved=1 WHERE job_id=? AND kind='followup' AND title='Check submission'",
                      (app["job_id"],))
        if cur == kind or cur not in MOVES[kind]:
            return 0
        c.execute("UPDATE applications SET status=?, updated_at=?, notes=? WHERE job_id=?",
                  (kind, db.now(), f"From email: {subject[:200]}", app["job_id"]))
        c.execute("UPDATE inbox SET resolved=1 WHERE job_id=? AND kind IN ('manual_step','review_draft','followup')", (app["job_id"],))
        if kind == "interview":
            assessment = re.search(r"assessment|coding (challenge|test)|hackerrank|codesignal|codility|hirevue",
                                   subject + " " + body[:1200], re.I)
            reason = "assessment" if assessment else "interview"
            task = c.execute("INSERT INTO inbox(kind,job_id,title,body,payload,created_at) VALUES('followup',?,?,?,?,?)",
                      (app["job_id"], "Assessment" if assessment else "Interview", subject[:200],
                       json.dumps({"finish_reason": reason}), db.now())).lastrowid
    app["status"] = kind
    matching.learn(app["job_id"], kind)
    title = {"submitted": "Application confirmed", "interview": "Interview / assessment",
             "rejected": "Rejection", "offer": "Offer!"}[kind]
    target = {"tab": "inbox", "job_id": app["job_id"], "item_id": str(task)} if kind == "interview" else {"tab": "tracker"}
    notify.send(f'{title}: {app["company"]}', subject[:180], target, urgent=kind in ("interview", "offer"))
    return 1


def emails_for(job_id: str) -> list[dict]:
    with db.conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT kind, subject, sender, snippet, received_at FROM emails WHERE job_id=? ORDER BY received_at DESC",
            (job_id,))]


# ---------- one-time codes (Greenhouse "security code", Lever / Ashby / Workday verification) ----------
CODE_SUBJECT = re.compile(r"\b(code|verif\w*|security|confirm\w*|one[- ]time|otp|passcode)\b", re.I)
CODE_WORD = re.compile(r"(?:code|passcode|otp)\b", re.I)
CODE_TOKEN = re.compile(r"\b[A-Za-z0-9]{4,10}\b")


def extract_code(subject: str, body: str) -> str | None:
    """The one-time code in a verification email, or None: the first code-looking token (has a digit, or
    is 6+ capitals) within 160 characters after the word 'code'."""
    for text in (subject or "", body or ""):
        for m in CODE_WORD.finditer(text):
            for t in CODE_TOKEN.findall(text[m.end():m.end() + 160]):
                if re.search(r"\d", t) and not re.fullmatch(r"(19|20)\d\d|\d{1,3}", t) or (t.isupper() and len(t) >= 6):
                    return t
    return None


def wait_for_code(company: str, since: float, timeout: int = 180, poll: int = 8) -> str | None:
    """Poll the inbox (read-only) for a verification code that arrived after `since` (epoch seconds),
    preferring one that names the company. Used right after a site says 'we emailed you a code'."""
    import time
    if not enabled():
        return None
    key = _norm(company)
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(poll)
        try:
            imap = imaplib.IMAP4_SSL("imap.gmail.com")
            imap.login(ADDRESS, PASSWORD)
            imap.select("INBOX", readonly=True)
            day = datetime.fromtimestamp(since).strftime("%d-%b-%Y")
            typ, data = imap.uid("search", None, f"SINCE {day}")
            uids = [u for u in data[0].split()][-25:]
            found = []
            for uid in reversed(uids):  # newest first
                typ, raw = imap.uid("fetch", uid, "(BODY.PEEK[])")
                if typ != "OK" or not raw or not isinstance(raw[0], tuple):
                    continue
                msg = email.message_from_bytes(raw[0][1])
                try:
                    when = parsedate_to_datetime(msg.get("Date")).timestamp()
                except Exception:
                    continue
                if when < since - 60:  # a little slack for clock skew
                    continue
                subject, body = _dec(msg.get("Subject")), _body(msg)
                if not CODE_SUBJECT.search(subject) and not CODE_SUBJECT.search(body[:400]):
                    continue
                code = extract_code(subject, body)
                if code:
                    names_company = key and key in _norm(f"{subject} {body[:1500]} {msg.get('From', '')}")
                    found.append((not names_company, -when, code))
            imap.logout()
            if found:
                return sorted(found)[0][2]
        except Exception as e:
            log.warning("code lookup failed: %s", e)
    return None
