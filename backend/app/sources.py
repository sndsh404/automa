"""Job discovery. All sources here are public, structured, and need no login or bot evasion.

- SimplifyJobs Summer2027 listings.json (structured, ~17k rows, sponsorship flags)
- README tables: zapplyjobs New-Grad-Jobs-2027, LuisaE/opportunities, Julian048/CS-Everything-but-Internships
- Company ATS job-board APIs (Greenhouse / Lever / Ashby): a curated neuro + AI watchlist PLUS every
  board found in any listing's URL (auto-discovered). That's the same source hiring.cafe aggregates,
  with full descriptions, fetched straight from the companies.
- LinkedIn public job search via an Apify actor (optional, needs APIFY_TOKEN; ~$1 per 1,000 jobs).
- Anything you paste/share from the phone (Handshake, LinkedIn, a career page): add_by_link().
"""
import hashlib
import html as html_mod
import json
import os
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

from . import config, db, profile as profile_mod

log = logging.getLogger("automa.sources")
UA = {"User-Agent": "automa-ai/0.1 (personal job tracker)"}
# reading one public job page you chose (like opening it in a browser)
BROWSER_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/130.0 Safari/537.36", "Accept-Language": "en-US,en;q=0.9"}

SIMPLIFY = "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json"
README_LISTS = {
    "zapply": "https://raw.githubusercontent.com/zapplyjobs/New-Grad-Jobs-2027/main/README.md",
    "luisae": "https://raw.githubusercontent.com/LuisaE/opportunities/master/README.md",
    "julian048": "https://raw.githubusercontent.com/Julian048/CS-Everything-but-Internships/main/README.md",
}

# Edit freely. (ats, board_token, company display name)
ATS_WATCHLIST = [
    ("greenhouse", "neuralink", "Neuralink"),
    ("greenhouse", "motifneurotech", "Motif Neurotech"),
    ("ashby", "comind", "CoMind"),            # non-invasive neural monitoring
    ("ashby", "Merge Labs", "Merge Labs"),    # BCI (the board's token has a space)
    ("ashby", "nudge", "Nudge"),              # focused ultrasound neuromodulation
    ("ashby", "tacit", "Tacit"),              # silent speech headphones (RF lip/tongue/jaw sensing)
    ("greenhouse", "anthropic", "Anthropic"),
    ("greenhouse", "scaleai", "Scale AI"),
    ("ashby", "openai", "OpenAI"),
    ("ashby", "cohere", "Cohere"),
]

INTERN_RE = re.compile(r"\b(intern|internship|co-?op|fellow|fellowship|research assistant|scholar|summer|undergrad)\b", re.I)


def _id(source: str, native: str) -> str:
    return f"{source}:{hashlib.sha1(native.encode()).hexdigest()[:16]}"


def upsert(job: dict) -> bool:
    """Insert or refresh a job. Returns True if new."""
    with db.conn() as c:
        exists = c.execute("SELECT 1 FROM jobs WHERE id=?", (job["id"],)).fetchone()
        if exists:
            c.execute(
                "UPDATE jobs SET active=?, description=CASE WHEN ?<>'' THEN ? ELSE description END, "
                "sponsorship=?, deadline=?, date_posted=CASE WHEN ? THEN ? ELSE date_posted END WHERE id=?",
                (int(job.get("active", True)), job.get("description", ""), job.get("description", ""),
                 job.get("sponsorship", ""), job.get("deadline", ""),
                 int(bool(job.get("date_real"))), int(job.get("date_posted", 0)), job["id"]),
            )
            return False
        c.execute(
            "INSERT INTO jobs(id,source,company,title,url,locations,terms,category,sponsorship,description,"
            "deadline,date_posted,active,first_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (job["id"], job["source"], job["company"], job["title"], job["url"],
             json.dumps(job.get("locations", [])), json.dumps(job.get("terms", [])), job.get("category", ""),
             job.get("sponsorship", ""), job.get("description", ""), job.get("deadline", ""),
             int(job.get("date_posted", 0)), int(job.get("active", True)), db.now()),
        )
        return True


def fetch_simplify(client: httpx.Client) -> list[dict]:
    rows = client.get(SIMPLIFY).json()
    cutoff = time.time() - 120 * 86400
    out = []
    for r in rows:
        if not r.get("active") or not r.get("is_visible", True):
            continue
        if r.get("date_posted", 0) < cutoff:
            continue
        out.append({
            "id": _id("simplify", r["id"]), "source": "simplify", "company": r["company_name"],
            "title": r["title"], "url": r["url"], "locations": r.get("locations", []),
            "terms": r.get("terms", []), "category": r.get("category", ""),
            "sponsorship": r.get("sponsorship", ""), "date_posted": r.get("date_posted", 0), "active": True,
        })
    return out


_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")


def parse_readme_table(source: str, md: str) -> list[dict]:
    """Generic markdown-table parser: first column = name/company, first link = apply URL."""
    out, header = [], []
    for line in md.splitlines():
        if not line.startswith("|"):
            header = [] if not line.strip() else header
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if all(set(c) <= set("-: ") for c in cells):
            continue
        if not header:
            header = [re.sub(r"[*_]", "", c).lower() for c in cells]
            continue
        row = dict(zip(header, cells))
        links = _LINK.findall(line)
        if not links:
            continue
        url = links[-1][1] if "apply" in "".join(header) else links[0][1]
        first = cells[0]
        name_link = _LINK.search(first)
        company = re.sub(r"[*_✨🔥]", "", name_link.group(1) if name_link else first).strip()
        title = re.sub(r"[*_]", "", row.get("role") or row.get("position") or company).strip()
        desc = " ".join(v for k, v in row.items() if k in ("description", "note", "year", "approximate deadline"))
        out.append({
            "id": _id(source, url), "source": source, "company": company, "title": title, "url": url,
            "locations": [row["location"]] if row.get("location") else [],
            "sponsorship": "Offers Sponsorship" if "sponsor" in row.get("visa", "").lower() else "",
            "description": _LINK.sub(r"\1", desc), "deadline": row.get("approximate deadline", ""),
            "date_posted": int(time.time()), "active": True,
        })
    return out


def _epoch(iso: str | None) -> int:
    """'2026-12-20T13:53:38-05:00' -> unix seconds; 0 when missing or unreadable."""
    from datetime import datetime
    try:
        return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()) if iso else 0
    except ValueError:
        return 0


def fetch_ats(client: httpx.Client, ats: str, token: str, company: str, interns_only: bool = True) -> list[dict]:
    out = []
    if ats == "greenhouse":
        data = client.get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true").json()
        for j in data.get("jobs", []):
            out.append({"native": str(j["id"]), "title": j["title"], "url": j["absolute_url"],
                        "loc": (j.get("location") or {}).get("name", ""), "desc": j.get("content", ""),
                        "dept": ", ".join(d.get("name", "") for d in j.get("departments") or []),
                        "posted": _epoch(j.get("first_published") or j.get("updated_at"))})
    elif ats == "lever":
        for j in client.get(f"https://api.lever.co/v0/postings/{token}?mode=json").json():
            out.append({"native": j["id"], "title": j["text"], "url": j["hostedUrl"],
                        "loc": j.get("categories", {}).get("location", ""), "desc": j.get("descriptionPlain", ""),
                        "dept": ", ".join(filter(None, (j.get("categories", {}).get(k) for k in ("department", "team")))),
                        "posted": int(j["createdAt"] / 1000) if j.get("createdAt") else 0})
    elif ats == "ashby":
        data = client.get(f"https://api.ashbyhq.com/posting-api/job-board/{token}").json()
        for j in data.get("jobs", []):
            out.append({"native": j["id"], "title": j["title"], "url": j.get("applyUrl") or j["jobUrl"],
                        "loc": j.get("location", ""), "desc": j.get("descriptionPlain", ""),
                        "dept": ", ".join(filter(None, (j.get("department"), j.get("team")))),
                        "posted": _epoch(j.get("publishedAt"))})
    if out:  # an empty answer may be a hiccup: never read it as "everything closed"
        LIVE_POSTINGS[(ats, token.lower())] = {str(j["native"]).lower() for j in out}
    jobs = []
    for j in out:
        if interns_only and not INTERN_RE.search(j["title"]):
            continue
        jobs.append({
            "id": _id(ats, f"{token}:{j['native']}"), "source": ats, "company": company, "title": j["title"],
            "url": j["url"], "locations": [j["loc"]] if j["loc"] else [],
            # the department ("Early Career", "University Recruiting") is often the only sign of a student program
            "description": ((f"Department: {j['dept']}. " if j.get("dept") else "") + _text(j["desc"]))[:20000],
            # the board's own publish date: "posted this week" is your first priority, so never the day we found it
            "date_posted": j.get("posted") or int(time.time()), "date_real": bool(j.get("posted")),
            "active": True,
        })
    return jobs


BOARD_PATTERNS = [
    ("greenhouse", re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_app\?for=)?([A-Za-z0-9_-]+)")),
    ("lever", re.compile(r"jobs\.lever\.co/([A-Za-z0-9_.-]+)")),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)")),
]


# (ats, board token) -> every posting id the board listed on this run, filled by fetch_ats
LIVE_POSTINGS: dict[tuple[str, str], set[str]] = {}
POSTING_ID = re.compile(r"(?:/jobs/|[?&](?:token|gh_jid)=)(\d{5,})|/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.I)


def posting_id(url: str) -> str | None:
    m = POSTING_ID.search(url)
    return (m.group(1) or m.group(2)).lower() if m else None


def link_closed(client: httpx.Client, url: str) -> bool:
    """A posting can leave its board's list yet still take applications by direct link (Lever and Ashby
    'unlisted' postings), so open the link: closed only when the board itself says so. Unreadable counts as open."""
    try:
        r = client.get(url)
    except Exception:
        return False
    if r.status_code in (404, 410):
        return True
    if r.status_code != 200:
        return False
    if "greenhouse.io" in str(r.url):
        return "error=true" in str(r.url)
    if "ashbyhq.com" in str(r.url):
        return '"posting":null' in r.text.replace(" ", "")
    return False


def removed_from_boards() -> list[str]:
    """Active jobs whose board was read on this run, no longer lists them, and whose own link says closed.
    Jobs on boards that weren't read, or whose URL carries no posting id, are left alone."""
    if not LIVE_POSTINGS:
        return []
    from concurrent.futures import ThreadPoolExecutor
    unlisted = []
    with db.conn() as c:
        for r in c.execute("SELECT id, url FROM jobs WHERE active=1"):
            b = board_of(r["url"])
            live = LIVE_POSTINGS.get((b[0], b[1].lower())) if b else None
            pid = posting_id(r["url"]) if live else None
            if pid and pid not in live:
                unlisted.append((r["id"], r["url"]))
    with httpx.Client(headers=UA, timeout=20, follow_redirects=True) as client, ThreadPoolExecutor(16) as pool:
        shut = list(pool.map(lambda j: link_closed(client, j[1]), unlisted))
    gone = [i for (i, _), s in zip(unlisted, shut) if s]
    with db.conn() as c:
        for i in gone:
            c.execute("UPDATE jobs SET active=0 WHERE id=?", (i,))
    return gone


def board_of(url: str) -> tuple[str, str] | None:
    for ats, pat in BOARD_PATTERNS:
        m = pat.search(url)
        if m and m.group(1).lower() not in ("embed", "jobs", "v1"):
            return ats, m.group(1)
    return None


def known_boards() -> list[tuple[str, str, str]]:
    """Every Greenhouse/Lever/Ashby board seen in any job URL so far, plus the watchlist."""
    boards = {(a, t): c for a, t, c in ATS_WATCHLIST}
    with db.conn() as c:
        for r in c.execute("SELECT url, company FROM jobs"):
            b = board_of(r["url"])
            if b and b not in boards:
                boards[b] = r["company"]
    return [(a, t, c) for (a, t), c in boards.items()]


def fetch_linkedin(client: httpx.Client) -> list[dict]:
    """LinkedIn's public job search through Apify (no LinkedIn login, so your account is never at risk)."""
    token = os.getenv("APIFY_TOKEN", "")
    last = db.kv_get("linkedin_last_run", 0)
    if not token or time.time() - last < 22 * 3600:  # once a day keeps it inside Apify's free monthly credit
        return []
    window = "past24Hours" if last else "pastWeek"
    db.kv_set("linkedin_last_run", int(time.time()))
    # "keywords" or "keywords @ location"
    searches = [s.strip() for s in os.getenv("LINKEDIN_SEARCHES", "").split(";") if s.strip()] or [
        # mind / neuro first, then AI startups near school: the roles you most want and fewest people apply to
        "computational neuroscience intern", "brain computer interface intern", "neurotechnology intern",
        "cognitive science research intern", "neuroscience machine learning intern",
        "machine learning intern @ San Francisco Bay Area", "AI research intern @ San Francisco Bay Area",
        "AI startup intern @ San Francisco Bay Area", "machine learning intern summer 2027",
        "software engineer intern sophomore",
    ]
    # Companies with a direct line from your school: most never post on the boards and lists above.
    searches += [f'{c["company"]} intern' for c in profile_mod.load()["preferences"].get("connections", [])]
    per = int(os.getenv("LINKEDIN_PER_SEARCH", "10"))  # ~13 searches x 10 a day stays inside the free credit
    out = []
    for q in searches:
        keywords, _, location = (s.strip() for s in q.partition("@"))
        r = client.post("https://api.apify.com/v2/acts/curious_coder~linkedin-jobs-scraper/run-sync-get-dataset-items",
                        params={"token": token}, timeout=300,
                        json={"keywords": keywords, "location": location or "United States", "datePosted": window,
                              "limitPerSource": per, "scrapeCompany": False})
        r.raise_for_status()
        for j in r.json():
            apply = j.get("applyUrl") or ""
            out.append({
                "id": _id("linkedin", str(j.get("id") or j.get("link"))), "source": "linkedin",
                "company": j.get("companyName", ""), "title": j.get("title", ""),
                # External apply link when the company has one; otherwise it's LinkedIn Easy Apply (manual).
                "url": apply if apply.startswith("http") else j.get("link", ""),
                "locations": [j["location"]] if j.get("location") else [],
                "description": (j.get("descriptionText") or "")[:20000], "date_posted": int(time.time()),
                "active": True,
            })
    return out


AGGREGATORS = re.compile(r"^(handshake|linkedin|hiring ?cafe|indeed|glassdoor|google|wellfound|simplify|"
                         r"ziprecruiter|jobs?|careers?|just a moment.*|attention required.*|access denied.*)$", re.I)
CHALLENGE = re.compile(r"just a moment|attention required|checking your browser|access denied|enable javascript", re.I)
LINKEDIN_ID = re.compile(r"linkedin\.com/(?:.*?[?&]currentJobId=|(?:[^?#]*/)?jobs/view/(?:[^/?#]*-)?)(\d{6,})")


def _real_company(name: str) -> str:
    """'' for a job board's or bot-check page's name ('Handshake', 'Just a moment...'), else the name."""
    name = (name or "").strip()
    return "" if not name or AGGREGATORS.match(name) else name


def _linkedin_job(client: httpx.Client, url: str) -> dict | None:
    """Title / company / description from LinkedIn's public (logged-out) job page: no account involved."""
    m = LINKEDIN_ID.search(url)
    if not m:
        return None
    for attempt in range(2):  # it rate-limits now and then; one retry is enough
        r = client.get(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{m.group(1)}")
        if r.status_code == 200:
            break
        time.sleep(2)
    else:
        return None
    h = r.text
    pick = lambda pat: (re.search(pat, h, re.S | re.I) or [None, ""])[1]
    title = _text(pick(r'<h2[^>]*top-card-layout__title[^>]*>(.*?)</h2>'))
    company = _text(pick(r'topcard__org-name-link[^>]*>(.*?)</a>') or pick(r'topcard__flavor[^>]*>(.*?)</span>'))
    # the description has nested <div>s: take everything up to the show-more button / end of its section
    desc = max((_text(pick(p)) for p in (
        r'show-more-less-html__markup[^>]*>(.*?)(?:<button[^>]*show-more-less-html__button|</section>)',
        r'show-more-less-html__markup[^>]*>(.*?)</div>')), key=len)
    loc = _text(pick(r'topcard__flavor--bullet[^>]*>(.*?)</span>'))
    if not title:
        return None
    return {"title": title, "company": company, "description": desc, "locations": [loc] if loc else []}


def _ld_job(html: str) -> dict | None:
    """The schema.org JobPosting most career pages embed for Google: exact title, company, description."""
    for block in LD_JSON.findall(html):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        for d in (data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []):
            if isinstance(d, dict) and d.get("@type") == "JobPosting":
                org = d.get("hiringOrganization") or {}
                loc = d.get("jobLocation") or {}
                loc = loc[0] if isinstance(loc, list) and loc else loc
                addr = (loc.get("address") or {}) if isinstance(loc, dict) else {}
                place = ", ".join(x for x in (addr.get("addressLocality"), addr.get("addressRegion")) if x) \
                    if isinstance(addr, dict) else ""
                return {"title": _text(d.get("title", "")), "company": org.get("name", "") if isinstance(org, dict)
                        else str(org), "description": _text(d.get("description", "")), "locations": [place] if place else []}
    return None


GOOGLE_JOBS_SEARCHES = [  # Google's job index: company career sites, Handshake-only and niche boards included
    "neuroscience intern", "brain computer interface intern", "cognitive science intern",
    "machine learning intern San Francisco Bay Area", "AI research intern 2027",
]
AGGREGATOR_HOSTS = re.compile(r"linkedin\.com|indeed\.com|glassdoor\.com|ziprecruiter\.com|monster\.com|"
                              r"simplyhired\.com|talent\.com|jooble|bebee|learn4good|adzuna|vaia\.com|jobmesh|"
                              r"jobright|lensa|jobleads|whatjobs|recruit\.net|careerbuilder|dice\.com|salary\.com|"
                              r"joblist|ladders|jobgether|wayup|builtin|tealhq|snagajob|jobrapido|lifeworq|startup\.jobs|prosple|career\.[a-z]+\.edu", re.I)


def fetch_google_jobs(client: httpx.Client) -> list[dict]:
    """Google Jobs through SerpApi (needs SERPAPI_KEY; its free plan covers a few searches a day).
    Once a day; prefers the company's own apply link (career site / Greenhouse / Lever) over job boards."""
    key = os.getenv("SERPAPI_KEY", "") or os.getenv("SERP_API_KEY", "")
    last = db.kv_get("google_jobs_last_run", 0)
    if not key or time.time() - last < 22 * 3600:
        return []
    db.kv_set("google_jobs_last_run", int(time.time()))
    searches = [s.strip() for s in os.getenv("GOOGLE_JOBS_SEARCHES", "").split(";") if s.strip()] or GOOGLE_JOBS_SEARCHES
    searches = list(searches)
    # Your connections (school ties, past offers / interviews) rarely post on the big boards: search each by
    # name once a week, which keeps the total inside SerpApi's free monthly searches.
    if time.time() - db.kv_get("google_connections_last_run", 0) > 6.5 * 86400:
        db.kv_set("google_connections_last_run", int(time.time()))
        # the name alone: "<company> intern" misses fellowships and roles posted under a parent (Kempner -> Harvard)
        searches += [c["company"] for c in profile_mod.load()["preferences"].get("connections", [])]
    out = []
    for q in searches:
        r = client.get("https://serpapi.com/search.json", timeout=60,
                       params={"engine": "google_jobs", "q": q, "location": "United States", "hl": "en",
                               "api_key": key})
        r.raise_for_status()
        for j in r.json().get("jobs_results", []):
            links = [o.get("link", "") for o in j.get("apply_options", []) if o.get("link")]
            # only the employer's own posting (careers page / ATS): job-matching sites repost stale, closed or
            # wrongly-attributed jobs (a Neuralink role filed under NeuroTechX, a UW program on Auburn's board)
            direct = [l for l in links if not AGGREGATOR_HOSTS.search(l)]
            from .matching import ATS_HOSTS
            direct.sort(key=lambda l: not ATS_HOSTS.search(l))
            if not direct:
                continue
            url = direct[0]
            # Google's job_id changes between runs: key on the link itself so a repeat run doesn't add copies
            out.append({"id": _id("google", re.sub(r"[?&]utm_[^&#]*", "", url)), "source": "google",
                        "company": j.get("company_name", ""), "title": j.get("title", ""), "url": url,
                        "locations": [j["location"]] if j.get("location") else [],
                        "description": (j.get("description") or "")[:20000], "date_posted": int(time.time()),
                        "active": True})
    return out


def add_by_link(url: str, title: str = "", company: str = "", description: str = "",
                page_title: str = "") -> dict:
    """A job you found yourself (Handshake, LinkedIn, a career page). Fetches details when the page allows.
    Paste the link of the JOB POSTING (not your profile)."""
    company = _real_company(company)
    job = None
    b = board_of(url)
    if b:
        ats, token = b
        with httpx.Client(headers=UA, timeout=60, follow_redirects=True) as client:
            try:
                for j in fetch_ats(client, ats, token, company or token, interns_only=False):
                    if j["url"].split("?")[0].rstrip("/") in url or url.split("?")[0].rstrip("/") in j["url"]:
                        job = j
                        break
            except Exception as e:
                log.warning("board lookup failed for %s: %s", url, e)
    if not job:
        found = None
        with httpx.Client(headers=BROWSER_UA, timeout=30, follow_redirects=True) as client:
            try:
                found = _linkedin_job(client, url)
                if not found and "joinhandshake.com" not in url:  # Handshake is behind your login
                    html = client.get(url).text
                    found = _ld_job(html)
                    if not found:
                        m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
                        t = re.sub(r"\s+", " ", m.group(1)).strip() if m else ""
                        page_title = page_title or ("" if CHALLENGE.search(t) else t)
            except httpx.HTTPError as e:
                log.info("couldn't read %s: %s", url, e)
        found = found or {}
        # "Title | Company | Handshake", "Company hiring Title in City | LinkedIn": the page title names both
        pt = re.sub(r"\s[–—]\s[^|]*", "", page_title or "")  # drop "— Fairborn, OH"
        pt = re.sub(r"\s*\|\s*(linkedin|handshake)( jobs)?\s*$", "", pt, flags=re.I).strip()
        hiring = re.match(r"(.+?) hiring (.+?)(?: in .+)?$", pt)          # "Acme hiring ML Intern in SF"
        at = re.match(r"(.+) at ([^|]+)$", pt)                           # "ML Intern - Summer at Acme"
        parts = [p.strip() for p in re.split(r"\s[|-]\s", pt) if p.strip() and not AGGREGATORS.match(p.strip())]
        guess_title, guess_company = ((hiring.group(2), hiring.group(1)) if hiring else
                                      (at.group(1), at.group(2)) if at else
                                      (parts[0], parts[1]) if len(parts) >= 2 else (parts[0] if parts else "", ""))
        job = {"id": _id("manual", url), "source": "manual",
               "company": (company or _real_company(found.get("company", "")) or _real_company(guess_company)
                           or (b[1].replace("-", " ").title() if b else ""))[:80],  # jobs.ashbyhq.com/<company>/...
               "title": (found.get("title") or title or guess_title or url)[:160], "url": url,
               "description": (found.get("description") or description)[:20000],
               "locations": found.get("locations") or [], "date_posted": int(time.time()), "active": True}
    job["source"] = "manual"
    upsert(job)
    return job


# ---------- deep-score: fetch descriptions for postings that came without one ----------
WORKDAY = re.compile(r"https://([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([^/?#]+)/(job/[^?#]+)")
LD_JSON = re.compile(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", re.S | re.I)
MIN_DESC = 300  # shorter than this is a login wall or a JS shell, not a description


def _text(h: str) -> str:
    h = html_mod.unescape(h)
    h = re.sub(r"<(script|style|noscript|svg|head|nav|footer)[^>]*>.*?</\1>", " ", h, flags=re.S | re.I)
    return re.sub(r"\s+", " ", html_mod.unescape(re.sub(r"<[^>]+>", " ", h))).strip()


def _page_description(page: str) -> str:
    """A JobPosting's description from schema.org JSON-LD (most career sites), else the page text."""
    for m in LD_JSON.finditer(page):
        try:
            data = json.loads(m.group(1).strip())
        except json.JSONDecodeError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for it in items:
            if isinstance(it, dict) and it.get("@type") == "JobPosting" and it.get("description"):
                return _text(it["description"])
    main = re.search(r"<main[^>]*>(.*?)</main>", page, re.S | re.I)  # skip the site's menus when we can
    return _text(main.group(1) if main and len(main.group(1)) > 2000 else page)


def _same_posting(a: str, b: str) -> bool:
    a, b = a.split("?")[0].rstrip("/"), b.split("?")[0].rstrip("/")
    return a in b or b in a or a.rsplit("/", 1)[-1] == b.rsplit("/", 1)[-1]


def fetch_description(client: httpx.Client, url: str, boards: dict) -> tuple[str, bool]:
    """(description, gone). `boards` caches whole ATS boards so each is fetched once per run."""
    b = board_of(url)
    if b:
        if b not in boards:
            try:
                boards[b] = fetch_ats(client, b[0], b[1], b[1], interns_only=False)
            except Exception:
                boards[b] = None
        if boards[b] is not None:
            hit = next((j for j in boards[b] if _same_posting(j["url"], url)), None)
            return (hit["description"], False) if hit else ("", True)  # the board lists every open job
    w = WORKDAY.match(url)
    if w:
        tenant, wd, site, path = w.groups()
        r = client.get(f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/{path}")
        if r.status_code in (404, 410):
            return "", True
        if r.status_code == 200:
            info = r.json().get("jobPostingInfo", {})
            return _text(info.get("jobDescription", ""))[:20000], info.get("canApply") is False
    r = client.get(url)
    if r.status_code in (404, 410):
        return "", True
    if r.status_code != 200 or "html" not in r.headers.get("content-type", ""):
        return "", False
    text = _page_description(r.text)
    if CLOSED.search(text[:3000]):
        return "", True
    return (text[:20000] if len(text) >= MIN_DESC else ""), False


# "This opportunity is closed" (Zintellect), "No longer accepting applications" (LinkedIn), "job not found" ...
CLOSED = re.compile(r"no longer (accepting applications|available|open|active|being accepted)|position has been filled|"
                    r"job (is )?closed|this (job|position|opportunity|posting|role|requisition|vacancy) (is|has) "
                    r"(now )?(closed|expired|been filled|been removed|been closed)|applications? (are|is) (now )?closed|"
                    r"(job|posting|position) (was )?not found|this job (has )?expired|opportunity is closed|"
                    r"(job |posting )?has expired|the application deadline has passed|not (currently )?accepting (applications|candidates)|(page|job) you are looking for (doesn.t|does not|no longer) exist",
                    re.I)


# Boards whose closed state the plain fetch above reads reliably (their API lists every open job, or a 404).
API_HOSTS = ("greenhouse.io", "lever.co")  # Workday's feed can say open after the page is gone


def browser_closed(urls: list[str], wait_ms: int = 3500) -> set[str]:
    """Open each page in a real headless browser and read it: JavaScript sites (Eightfold, Ashby, iCIMS ...)
    look blank to a plain fetch, so their 'No longer accepting applications' banner is only visible here.
    A page that won't load counts as open."""
    from playwright.sync_api import sync_playwright
    closed: set[str] = set()
    if not urls:
        return closed
    with sync_playwright() as pw:
        browser = None
        for opts in ({}, {"channel": "msedge"}, {"channel": "chrome"}):  # bundled browser may be missing
            try:
                browser = pw.chromium.launch(headless=True, **opts)
                break
            except Exception:
                continue
        if browser is None:
            log.warning("closed check: no browser available for JavaScript pages")
            return closed
        page = browser.new_page(user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                           "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
        for url in urls:
            try:
                resp = page.goto(url, timeout=25000, wait_until="domcontentloaded")
                if resp is not None and resp.status in (404, 410):
                    closed.add(url)
                    continue
                page.wait_for_timeout(wait_ms)  # let the app render
                full = page.evaluate("() => document.body ? document.body.innerText : ''")
                text = full[:4000] + " " + full[-1500:]  # SmartRecruiters puts "this job has expired" at the bottom
                if CLOSED.search(text) or re.search(r"\b(page|job) not found\b|\b404\b[^.]{0,40}not found", text, re.I):
                    closed.add(url)
            except Exception as e:
                log.info("closed check: couldn't load %s: %s", url[:80], e)
        browser.close()
    return closed


def posting_closed(url: str) -> bool:
    """True only when the posting clearly says it's closed (or is gone from its board / 404). A page we can't read
    (bot check, timeout) counts as open."""
    try:
        with httpx.Client(headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) automa-ai/0.1"},
                          timeout=20, follow_redirects=True) as client:
            return fetch_description(client, url, {})[1]
    except Exception:
        return False


APPLICANT_CAPTION = re.compile(r"num-applicants__caption[^>]*>(.*?)</", re.I | re.S)
LINKEDIN_CLOSED = re.compile(r"closed-job__flavor--closed", re.I)  # its own "No longer accepting applications" label


def linkedin_applicants(jobs: list[dict], pause: float = 5) -> tuple[dict, list[str]]:
    """Today's applicant count for each LinkedIn posting, from its public (logged-out) page: no account involved.
    Returns ({job id: 'Over 200 applicants'}, [job ids that say they're closed]). Stops at LinkedIn's rate limit."""
    updates, closed = {}, []
    with httpx.Client(headers=BROWSER_UA, timeout=20, follow_redirects=True) as client:
        for j in jobs:
            m = LINKEDIN_ID.search(j["url"] or "")
            if not m:
                continue
            try:
                r = client.get(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{m.group(1)}")
                if r.status_code == 429:  # it allows short bursts: one minute's rest, then one more try
                    time.sleep(60)
                    r = client.get(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{m.group(1)}")
            except httpx.HTTPError:
                continue
            if r.status_code == 429:
                log.info("applicant refresh: LinkedIn rate limit after %d postings", len(updates))
                break
            if r.status_code == 200:
                if LINKEDIN_CLOSED.search(r.text):
                    closed.append(j["id"])
                elif cap := APPLICANT_CAPTION.search(r.text):
                    updates[j["id"]] = _text(cap.group(1))
            time.sleep(pause)
    return updates, closed


def _save_description(job_id: str, desc: str, gone: bool) -> None:
    with db.conn() as c:
        c.execute("UPDATE jobs SET description=CASE WHEN ?<>'' THEN ? ELSE description END, desc_fetched=1, "
                  "active=CASE WHEN ? THEN 0 ELSE active END WHERE id=?", (desc, desc, int(gone), job_id))


def deep_score(limit: int = 150, min_score: float = 45) -> dict:
    """Fetch full descriptions for the best postings that only had a title (GitHub lists), so the
    ranking can check skills, sponsorship and citizenship rules instead of guessing from the title."""
    with db.conn() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT id, url FROM jobs WHERE active=1 AND description='' AND desc_fetched=0 AND "
            "(swipe='' AND score>=? OR id IN (SELECT job_id FROM applications WHERE status='queued')) "
            "ORDER BY score DESC LIMIT ?", (min_score, limit))]
    boards: dict = {}
    found = gone = 0
    with httpx.Client(headers={**UA, "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) automa-ai/0.1"},
                      timeout=25, follow_redirects=True) as client:
        # one board fetch per company first, then the rest in parallel
        for r in rows:
            b = board_of(r["url"])
            if b and b not in boards:
                fetch_description(client, r["url"], boards)

        def one(r):
            try:
                return r["id"], *fetch_description(client, r["url"], boards)
            except Exception as e:
                log.info("description fetch failed %s: %s", r["url"][:80], e)
                return r["id"], "", False
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(one, rows))
    for job_id, desc, is_gone in results:
        _save_description(job_id, desc, is_gone)
        found += bool(desc)
        gone += is_gone
    return {"tried": len(rows), "found": found, "closed": gone}


def ensure_description(job: dict) -> dict:
    """Right before tailoring: a resume can only be tailored to a posting we've actually read."""
    if job.get("description") or job.get("desc_fetched"):
        return job
    with httpx.Client(headers={**UA, "User-Agent": "Mozilla/5.0 automa-ai/0.1"}, timeout=25, follow_redirects=True) as client:
        try:
            desc, gone = fetch_description(client, job["url"], {})
        except Exception:
            desc, gone = "", False
    _save_description(job["id"], desc, False)  # gone is decided by the form step, not here
    return {**job, "description": desc or job.get("description", "")}


# Neurotech companies with no public job API: their own listing page, one job link per opening. Only titles that
# look like an internship (INTERN_RE) are opened for their description. (company, listing page, link pattern, base)
PAGE_BOARDS = [
    ("Kernel", "https://www.kernel.com/careers", r'href="(/careers/[a-z0-9-]+)"', "https://www.kernel.com"),
    ("Science Corporation", "https://science.xyz/careers/open-positions/",
     r'href="(?:https?://science\.xyz)?(/careers/[a-z0-9-]+-\d+)/?"', "https://science.xyz"),
    ("Precision Neuroscience", "https://careers.kula.ai/precision-neuroscience",
     r'(/precision-neuroscience/\d+-[a-z0-9-]+)', "https://careers.kula.ai"),
    ("Paradromics", "https://paradromicsinc.applytojob.com/",
     r'(https://paradromicsinc\.applytojob\.com/apply/[A-Za-z0-9]+/[A-Za-z0-9-]+)', ""),
]


def _slug_title(url: str) -> str:
    """'/careers/in-vivo-research-technician-153' -> 'In Vivo Research Technician'."""
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    slug = re.sub(r"^\d+-|-\d+$", "", slug)
    caps = {"ml": "ML", "ai": "AI", "fpga": "FPGA", "qa": "QA", "bci": "BCI", "rf": "RF", "it": "IT", "ui": "UI",
            "ux": "UX", "eeg": "EEG", "emg": "EMG", "pcb": "PCB", "asic": "ASIC", "r&d": "R&D"}
    return " ".join(caps.get(w.lower(), w if w.isupper() else w.capitalize())
                    for w in slug.replace("_", "-").split("-") if w)


def fetch_page_boards(client: httpx.Client) -> list[dict]:
    jobs = []
    for company, page, pattern, base in PAGE_BOARDS:
        try:
            html = client.get(page, headers=BROWSER_UA).text
        except Exception as e:  # noqa: BLE001
            log.warning("%s careers page failed: %s", company, e)
            continue
        links = sorted({base + m for m in re.findall(pattern, html)})
        if company == "Kernel":  # its listing links include the index pages themselves
            links = [u for u in links if not u.endswith(("/careers", "/careers/open-positions"))]
        for url in links:
            title = _slug_title(url)
            if not INTERN_RE.search(title):
                continue
            try:
                desc = _page_description(client.get(url, headers=BROWSER_UA).text)
            except Exception:  # noqa: BLE001  (listed is enough; the description comes later)
                desc = ""
            jobs.append({"id": _id("careerpage", url), "source": "careerpage", "company": company, "title": title,
                         "url": url, "locations": [], "description": desc[:20000], "date_posted": int(time.time()),
                         "active": True})
    return jobs


def discover() -> dict:
    """Pull every source. Returns counts per source."""
    LIVE_POSTINGS.clear()
    counts = {}
    with httpx.Client(headers=UA, timeout=60, follow_redirects=True) as client:
        batches = []
        try:
            batches.append(("simplify", fetch_simplify(client)))
        except Exception as e:  # one dead source must not stop the rest
            log.warning("simplify failed: %s", e)
        for name, url in README_LISTS.items():
            try:
                batches.append((name, parse_readme_table(name, client.get(url).text)))
            except Exception as e:
                log.warning("%s failed: %s", name, e)
        # Apify actors: LinkedIn (with applicant counts), Handshake, YC Work at a Startup, hiring.cafe
        from . import apify_sources
        for name, fetch in apify_sources.FETCHERS:
            try:
                batches.append((name, fetch()))
            except Exception as e:  # one dead source must not stop the rest
                log.warning("%s/apify failed: %s", name, e)
        try:
            batches.append(("google", fetch_google_jobs(client)))
        except Exception as e:
            log.warning("google jobs/serpapi failed: %s", e)
        try:
            batches.append(("careerpages", fetch_page_boards(client)))
        except Exception as e:
            log.warning("career pages failed: %s", e)
        for ats, token, company in known_boards()[: int(os.getenv("MAX_BOARDS", "900"))]:
            try:
                batches.append((f"{ats}:{token}", fetch_ats(client, ats, token, company)))
            except Exception as e:
                log.warning("%s/%s failed: %s", ats, token, e)
    for name, jobs in batches:
        counts[name] = sum(upsert(j) for j in jobs)
    return counts
