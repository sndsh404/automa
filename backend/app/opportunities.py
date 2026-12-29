"""Fellowships, scholarships, grants, research programs, campus ambassador roles and similar options an
international (F-1) undergraduate can actually apply to.

  - a researched starting list (opportunities_seed.json): each entry was checked on the program's own page,
    with the eligibility sentence quoted. Programs closed to F-1 students are kept out on purpose.
  - a weekly Google search for new ones; every hit's page is read and kept only if nothing on it shuts out
    international students (citizens / green card only, "must be authorized to work without sponsorship" ...).
  - a daily look at each page: closed postings are marked, and a page that changes usually means it opened.

F-1 note: scholarships, grants and unpaid programs are fine. Paid work for a US organization (a stipend for
services, a paid ambassador role) needs CPT or on-campus authorization: those are marked.
"""
import hashlib
import json
import logging
import re
import time
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx

from . import config, db, matching

log = logging.getLogger("automa.opps")
# Your researched list lives with your data (git-ignored); a bundled one next to this file is the fallback.
SEED = next((p for p in (config.DATA / "opportunities_seed.json", Path(__file__).with_name("opportunities_seed.json"))
             if p.exists()), config.DATA / "opportunities_seed.json")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) automa-ai/0.1"}

KINDS = ("fellowship", "scholarship", "grant", "ambassador", "program", "summer_school", "competition",
         "conference_grant")

SCHEMA = """
CREATE TABLE IF NOT EXISTS opportunities (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, org TEXT DEFAULT '', kind TEXT DEFAULT 'program',
    url TEXT NOT NULL, international TEXT DEFAULT 'unclear',   -- yes | unclear
    eligibility TEXT DEFAULT '', f1_note TEXT DEFAULT '', amount TEXT DEFAULT '', deadline TEXT DEFAULT '',
    cycle TEXT DEFAULT '', open_status TEXT DEFAULT 'unknown',  -- open | closed | rolling | unknown
    year_level TEXT DEFAULT '', fit TEXT DEFAULT '', tags TEXT DEFAULT '[]',
    source TEXT DEFAULT 'curated',  -- curated | search | you
    status TEXT DEFAULT '',         -- '', saved, applied, hidden
    comment TEXT DEFAULT '', score REAL DEFAULT 0,
    page_hash TEXT DEFAULT '', page_changed_at INTEGER, checked_at INTEGER,
    first_seen INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
"""


def _id(url: str) -> str:
    u = urlparse(url)
    return "op:" + hashlib.sha1(f"{u.netloc.lower().removeprefix('www.')}{u.path.rstrip('/').lower()}".encode()).hexdigest()[:16]


def init() -> None:
    with db.conn() as c:
        c.executescript(SCHEMA)
    seed()


def _upsert(c, o: dict, source: str) -> bool:
    oid = _id(o["url"])
    row = c.execute("SELECT source, status FROM opportunities WHERE id=?", (oid,)).fetchone()
    vals = (o.get("name", "")[:200], o.get("org", "")[:120], o.get("kind") if o.get("kind") in KINDS else "program",
            o["url"], o.get("international_f1") or o.get("international") or "unclear",
            (o.get("eligibility_quote") or o.get("eligibility") or "")[:800], o.get("f1_note", "")[:400],
            o.get("amount", "")[:120], o.get("deadline", "")[:10], o.get("cycle", "")[:160],
            o.get("status_open") or o.get("open_status") or "unknown", o.get("year_level", "")[:120],
            o.get("fit", "")[:300], json.dumps(o.get("tags") or []))
    if row:
        if row["source"] == "curated" or source == "curated":  # newer research refreshes the facts, keeps your status
            c.execute("UPDATE opportunities SET name=?, org=?, kind=?, url=?, international=?, eligibility=?, f1_note=?,"
                      " amount=?, deadline=?, cycle=?, open_status=?, year_level=?, fit=?, tags=?, updated_at=? WHERE id=?",
                      (*vals, db.now(), oid))
        return False
    c.execute("INSERT INTO opportunities(name,org,kind,url,international,eligibility,f1_note,amount,deadline,cycle,"
              "open_status,year_level,fit,tags,id,source,first_seen,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (*vals, oid, source, db.now(), db.now()))
    return True


# Programs only for one gender or identity group (women-in-tech scholarships, "for Black / Latinx students" ...):
# never listed. You can't apply to most of them, and the rest just add noise.
GROUP_ONLY = re.compile(
    r"\b(women|woman|female|girls?|gender[- ](restricted|focused|expansive|minorit\w+)|transgender|non-?binary|"
    r"black|african[- ]american|hispanic|latin[aox@]\w*|lgbt\w*|queer|indigenous|native american|"
    r"underrepresented (minorit\w+|groups?)|hbcu|first[- ]generation)\b", re.I)


def group_only(*texts) -> bool:
    return bool(GROUP_ONLY.search(" ".join(str(t) for t in texts if t)))


def seed() -> int:
    """Loads the researched list (re-run whenever opportunities_seed.json changes)."""
    if not SEED.exists():
        return 0
    stamp = SEED.stat().st_mtime
    if db.kv_get("opps_seed_mtime", 0) == stamp:
        return 0
    data = json.loads(SEED.read_text(encoding="utf-8"))
    n = 0
    with db.conn() as c:
        for o in data.get("eligible", []):
            if o.get("url") and group_only(o.get("name"), " ".join(o.get("tags") or []), o.get("eligibility")):
                c.execute("DELETE FROM opportunities WHERE id=?", (_id(o["url"]),))
                continue
            if o.get("url") and (o.get("international_f1") or "unclear") in ("yes", "unclear"):
                o["status_open"] = o.get("status")
                n += _upsert(c, o, "curated")
        # anything the research found closed to F-1 students is removed if it slipped in before
        for o in data.get("ineligible", []):
            if o.get("url"):
                c.execute("DELETE FROM opportunities WHERE id=? AND status=''", (_id(o["url"]),))
    db.kv_set("opps_seed_mtime", stamp)
    rescore()
    return n


# ---------- ranking ----------

FIT = {"neuro": 30, "bci": 30, "neurotech": 30, "computational neuroscience": 30, "ai": 18, "ml": 18,
       "safety": 12, "research": 10, "cs": 8}


def _deadline(o: dict) -> date | None:
    try:
        return datetime.strptime(o.get("deadline") or "", "%Y-%m-%d").date()
    except ValueError:
        return None


def score(o: dict, today: date | None = None) -> float:
    """Open and due soon, a strong fit (neuro > AI > research), explicitly open to F-1 students, money attached."""
    today = today or date.today()
    tags = [t.lower() for t in json.loads(o["tags"]) if isinstance(t, str)] if isinstance(o.get("tags"), str) else []
    text = f"{o.get('name', '')} {o.get('fit', '')} {o.get('org', '')}".lower()
    s = 20.0
    s += max([FIT.get(t, 0) for t in tags] + [0])
    if matching.NEURO.search(text):
        s += 15
    s += 15 if o.get("international") == "yes" else 0
    d = _deadline(o)
    if o.get("open_status") == "closed" or (d and d < today):
        s -= 35  # stays listed (it'll come back next cycle), at the bottom
    elif d:
        days = (d - today).days
        s += 25 if days <= 30 else 15 if days <= 75 else 6
    elif o.get("open_status") in ("open", "rolling"):
        s += 12
    if o.get("kind") == "ambassador":
        s += 10  # one or a few per school: you compete with your campus, not the country
    if re.search(r"\$\s?\d|stipend|paid|funded|travel", o.get("amount", "") or "", re.I):
        s += 6
    if re.search(r"junior|senior|graduate student|phd", o.get("year_level", "") or "", re.I) and \
            not re.search(r"sophomore|any|all|first|second", o.get("year_level", "") or "", re.I):
        s -= 15  # likely not yet for a sophomore
    if o.get("source") == "search":
        s -= 5  # found by search, not hand-checked
    return round(s, 1)


def rescore() -> None:
    with db.conn() as c:
        for r in c.execute("SELECT * FROM opportunities").fetchall():
            c.execute("UPDATE opportunities SET score=? WHERE id=?", (score(dict(r)), r["id"]))


# ---------- reading a program page ----------

POSITIVE = re.compile(r"international (undergraduate )?students? (are|is) (also )?(welcome|eligible|encouraged)|"
                      r"open to (all|international) (students|applicants)|regardless of (citizenship|nationality)|"
                      r"\bf-?1\b|students of all nationalities|no citizenship requirement|"
                      r"(citizens|students) (of|from) (any|all) countr", re.I)
SPONSOR = re.compile(r"(authorized|authorization) to work in the (u\.?s\.?|united states)[^.]{0,80}"
                     r"without[^.]{0,30}sponsorship|will not sponsor|unable to sponsor", re.I)
UNDERGRAD = re.compile(r"undergrad|bachelor|first[- ]year|sophomore|college students?|university students?", re.I)
CLOSED = re.compile(r"applications? (are|is) (now )?closed|no longer accepting|deadline has passed|"
                    r"applications? for (the )?20\d\d[^.]{0,40} (are|is) closed|program (has been )?discontinued", re.I)
DATE = re.compile(r"(?:deadline|due|apply by|applications? close[sd]?|submit by)[^.]{0,40}?"
                  r"((?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2},? 20\d\d)", re.I)


def page_text(url: str, client: httpx.Client) -> str:
    r = client.get(url)
    r.raise_for_status()
    html = r.text
    return re.sub(r"\s+", " ", re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", html, flags=re.S | re.I))


def read_page(url: str, client: httpx.Client) -> dict:
    """International eligibility, closed or not, and a deadline, from the page itself."""
    text = page_text(url, client)
    m = matching.CITIZEN_ONLY.search(text) or SPONSOR.search(text)
    pos = POSITIVE.search(text)
    d = DATE.search(text)
    deadline = ""
    if d:
        for fmt in ("%B %d %Y", "%b %d %Y"):
            try:
                deadline = datetime.strptime(re.sub(r"[.,]", "", d.group(1)).title(), fmt).date().isoformat()
                break
            except ValueError:
                continue
    quote = ""
    hit = pos or m
    if hit:
        a = max(0, hit.start() - 120)
        quote = text[a:hit.end() + 120].strip()
    return {"international": "no" if m and not pos else "yes" if pos else "unclear", "quote": quote,
            "closed": bool(CLOSED.search(text)), "deadline": deadline, "undergrad": bool(UNDERGRAD.search(text)),
            "hash": hashlib.sha1(text[:50000].encode()).hexdigest(), "title": ""}


def check_pages(limit: int = 120) -> dict:
    """Daily: closed / reopened / deadline on each listed page (yours first). A changed page often means it opened."""
    from . import notify
    with db.conn() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT * FROM opportunities WHERE status<>'hidden' ORDER BY status='saved' DESC, score DESC LIMIT ?", (limit,))]
    changed, closed = [], 0
    with httpx.Client(headers=UA, timeout=25, follow_redirects=True) as client:
        for o in rows:
            try:
                info = read_page(o["url"], client)
            except Exception:  # noqa: BLE001  (a site that blocks bots: keep the researched facts)
                continue
            upd = {"checked_at": db.now(), "page_hash": info["hash"]}
            if info["closed"] and o["open_status"] != "closed":
                upd["open_status"] = "closed"
                closed += 1
            elif not info["closed"] and o["open_status"] == "closed" and o["page_hash"] and o["page_hash"] != info["hash"]:
                upd["open_status"] = "open"  # was closed and the page changed: likely the new cycle
            if info["deadline"] and info["deadline"] >= date.today().isoformat() and info["deadline"] != o["deadline"]:
                upd["deadline"] = info["deadline"]
            if info["international"] == "no" and o["source"] == "search":
                upd["status"] = "hidden"
                upd["comment"] = "Page says citizens / work authorization only"
            if o["page_hash"] and o["page_hash"] != info["hash"]:
                upd["page_changed_at"] = db.now()
                if o["status"] == "saved" or o["source"] == "curated":
                    changed.append(o["name"])
            with db.conn() as c:
                c.execute(f"UPDATE opportunities SET {', '.join(k + '=?' for k in upd)} WHERE id=?", (*upd.values(), o["id"]))
    rescore()
    if changed:
        notify.send("Fellowships", f"{len(changed)} program page(s) changed, may be open: {', '.join(changed[:3])}",
                    {"opps": 1})
    return {"checked": len(rows), "closed": closed, "changed": len(changed)}


# ---------- finding new ones ----------

QUERIES = [
    '"international students" eligible undergraduate fellowship artificial intelligence 2027',
    'undergraduate scholarship computer science "international students are eligible" 2027',
    'AI company "campus ambassador" OR "student ambassador" program apply 2027 university students',
    'undergraduate summer research program neuroscience "international students" 2027',
    'brain computer interface OR neurotechnology student grant OR fellowship undergraduate 2027',
    'AI safety fellowship undergraduates apply 2027 stipend',
    '"undergraduate" "travel grant" neuroscience OR "machine learning" conference 2027',
    # one or a few per school: far less competitive than internships (Claude Campus, GitHub Campus Experts ...)
    '"campus leader" OR "campus lead" OR "campus strategist" OR "student builder" AI startup program apply 2027',
    'tech company student ambassador program "one per campus" OR "per university" apply',
    # company scholarships like Generation Google: backups if internships don't come through
    'tech company scholarship undergraduate computer science 2027 "international students" eligible',
]
SKIP_HOSTS = re.compile(r"reddit|quora|youtube|facebook|instagram|tiktok|x\.com|twitter|linkedin\.com|indeed|"
                        r"glassdoor|ziprecruiter|medium\.com|wikipedia|pinterest", re.I)
# list articles, scholarship-directory blogs, reposts of a program's page and paid "conference" mills
JUNK_HOSTS = re.compile(r"scholars4dev|echelonscholars|kompeaa|prismcv|atomgrants|\w+conf(erence)?s?\.(com|org)|waset|"
                        r"scholarshipdb|opportunitydesk|opportunitiesforafricans|youthop|mladiinfo|internshala|"
                        r"collegevine|niche\.com|bold\.org|fastweb|scholarships\.com|unigo|chegg|careerkarma", re.I)
JUNK_TITLE = re.compile(r"^(top )?\d+\+? |^you searched|\bhigh school\b|\bbest \d+|\blist of\b|\bguide\b", re.I)


def _ruled_out() -> list[str]:
    """Names of programs the research found closed to F-1 students (so a repost of them isn't added back)."""
    try:
        data = json.loads(SEED.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [re.sub(r"\s*\(.*?\)", "", o.get("name", "")).strip().lower() for o in data.get("ineligible", []) if o.get("name")]


OPP_WORD = re.compile(r"fellowship|scholarship|grant|ambassador|summer (school|research|program)|research program|"
                      r"\bprogram\b|award|residency|scholars", re.I)


def _kind(text: str) -> str:
    t = text.lower()
    for k, w in (("ambassador", "ambassador"), ("scholarship", "scholarship"), ("conference_grant", "travel grant"),
                 ("grant", "grant"), ("fellowship", "fellow"), ("summer_school", "summer school"),
                 ("competition", "competition")):
        if w in t:
            return k
    return "program"


def discover(weekly: bool = True) -> dict:
    """~7 searches a week; each hit's page is read and kept only when nothing on it rules out F-1 students."""
    if weekly and time.time() - db.kv_get("opps_search_last", 0) < 6.5 * 86400:
        return {"skipped": "searched this week"}
    db.kv_set("opps_search_last", int(time.time()))
    from .network import google
    results = google(QUERIES)
    seen, added = set(), 0
    ruled_out = _ruled_out()
    with httpx.Client(headers=UA, timeout=20, follow_redirects=True) as client:
        for q, r in results:
            url, title = r.get("url", ""), r.get("title", "")
            if re.match(r"https://www\.google\.com/(goto|url)", url):
                try:  # Google's redirect link: its Location header is the real page (not fetched yet)
                    url = client.get(url, follow_redirects=False).headers.get("location", "")
                except httpx.HTTPError:
                    url = ""
            host = urlparse(url).netloc
            if not url.startswith("http") or SKIP_HOSTS.search(host) or url in seen:
                continue
            seen.add(url)
            if not OPP_WORD.search(f"{title} {r.get('snippet', '')}") or JUNK_HOSTS.search(host) or JUNK_TITLE.search(title):
                continue
            if group_only(title, r.get("snippet", "")):
                continue  # a program for one gender / identity group
            if any(n and len(n) > 8 and n in title.lower() for n in ruled_out):
                continue  # a repost of a program that's closed to F-1 students
            with db.conn() as c:
                if c.execute("SELECT 1 FROM opportunities WHERE id=?", (_id(url),)).fetchone():
                    continue
            try:
                info = read_page(url, client)
            except Exception:  # noqa: BLE001
                continue
            if info["international"] == "no" or not info["undergrad"] or info["closed"] or group_only(info["quote"]):
                continue
            name = re.sub(r"\s*[|\-–]\s*[^|\-–]{0,40}$", "", title).strip() or title
            tags = [t for t, rx in (("neuro", matching.NEURO), ("ai", re.compile(r"\bai\b|artificial intelligence|machine learning", re.I)),
                                    ("safety", re.compile(r"ai safety|alignment", re.I)))
                    if rx.search(f"{title} {r.get('snippet', '')}")]
            o = {"name": name, "org": host.removeprefix("www."), "kind": _kind(f"{title} {r.get('snippet', '')}"),
                 "url": url, "international": info["international"], "eligibility": info["quote"],
                 "deadline": info["deadline"], "fit": r.get("snippet", "")[:300], "tags": tags,
                 "f1_note": "Found by search: check the eligibility section yourself before applying."}
            with db.conn() as c:
                added += _upsert(c, o, "search")
    rescore()
    log.info("opportunity search: %d results, %d new", len(results), added)
    return {"results": len(results), "new": added}


def add_link(url: str, comment: str = "") -> dict:
    with httpx.Client(headers=UA, timeout=25, follow_redirects=True) as client:
        try:
            info = read_page(url, client)
            title = re.search(r"<title[^>]*>(.*?)</title>", client.get(url).text, re.S | re.I)
            name = re.sub(r"\s+", " ", title.group(1)).strip()[:150] if title else url
        except Exception:  # noqa: BLE001
            info, name = {"international": "unclear", "quote": "", "deadline": ""}, url
    o = {"name": name, "org": urlparse(url).netloc.removeprefix("www."), "kind": _kind(name), "url": url,
         "international": "unclear" if info["international"] == "no" else info["international"],
         "eligibility": info["quote"], "deadline": info.get("deadline", ""),
         "f1_note": "The page mentions citizenship / work authorization: check it." if info["international"] == "no" else ""}
    with db.conn() as c:
        _upsert(c, o, "you")
        c.execute("UPDATE opportunities SET status='saved', comment=? WHERE id=?", (comment, _id(url)))
    rescore()
    return {"id": _id(url), "name": name, "international": info["international"]}


def weekly() -> dict:
    try:
        return discover()
    except Exception as e:  # noqa: BLE001
        log.warning("opportunity search failed: %s", e)
        return {"error": str(e)}
