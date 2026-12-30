"""Job sources scraped through Apify actors (APIFY_TOKEN). No account of yours is ever logged in: these read
public listings. Each runs on its own cadence so the monthly total stays inside Apify's free $5 credit:

  source        actor                                  price             cadence  ~jobs/run
  LinkedIn      valig/linkedin-jobs-scraper            $0.40 / 1k        daily    ~150 (plus applicant counts)
  Handshake     maximedupre/handshake-jobs-scraper     $0.05 / 1k        daily    ~60  (public listings; slow)
  YC startups   nomad-agent/ycombinator-was-scraper    $0.10 / 1k        daily    ~90  (Work at a Startup)
  hiring.cafe   blackfalcondata/hiringcafe-scraper     $1.15 / 1k        3 days   ~60  (direct ATS apply links)
"""
import logging
import os
import re
import time

import httpx

from . import db, profile as profile_mod

log = logging.getLogger("automa.apify")
API = "https://api.apify.com/v2"

# Mind / neuro first, then AI near school, then the general nets. Override per source with env vars (";"-separated).
FOCUS = ["neuroscience intern", "brain computer interface intern", "cognitive science intern",
         "machine learning intern", "AI research intern", "software engineer intern"]


def _token() -> str:
    return os.getenv("APIFY_TOKEN", "")


def _due(name: str, hours: float) -> bool:
    """True (and marks the run) when this source hasn't run for `hours`."""
    key = f"apify_last_{name}"
    if time.time() - db.kv_get(key, 0) < hours * 3600:
        return False
    db.kv_set(key, int(time.time()))
    return True


def run_actor(actor: str, payload: dict, max_wait: int = 900, token: str = "") -> list[dict]:
    """Start an actor run, wait for it (polling, so slow actors don't time out) and return its dataset items."""
    # the token goes in a header, never the URL: URLs end up in error messages and logs
    with httpx.Client(timeout=90, headers={"Authorization": f"Bearer {token or _token()}"}) as c:
        # the actor's own run timeout can be shorter than a real search needs: give it the same budget we wait
        r = c.post(f"{API}/acts/{actor}/runs", params={"waitForFinish": 60, "timeout": max_wait}, json=payload)
        if r.status_code >= 400:
            raise RuntimeError(f"{actor}: {r.status_code} {r.text[:300]}")
        run = r.json()["data"]
        t0 = time.time()
        while run["status"] in ("READY", "RUNNING") and time.time() - t0 < max_wait + 60:
            run = c.get(f"{API}/actor-runs/{run['id']}", params={"waitForFinish": 60}).json()["data"]
        if run["status"] != "SUCCEEDED":  # a timed-out run still keeps what it found
            log.warning("%s run %s: %s", actor, run["id"], run["status"])
            if run["status"] in ("READY", "RUNNING"):
                c.post(f"{API}/actor-runs/{run['id']}/abort")
        items = c.get(f"{API}/datasets/{run['defaultDatasetId']}/items", params={"clean": 1}).json()
    log.info("%s: %d items ($%s)", actor, len(items), run.get("usageTotalUsd"))
    return items if isinstance(items, list) else []


def _searches(env: str, default: list[str]) -> list[str]:
    return [s.strip() for s in os.getenv(env, "").split(";") if s.strip()] or default


def _id(source: str, raw: str) -> str:
    import hashlib
    return f"{source}:{hashlib.sha1(str(raw).encode()).hexdigest()[:16]}"


def _first(d: dict, *keys, default=""):
    for k in keys:
        v = d.get(k)
        if isinstance(v, dict):
            v = v.get("name") or v.get("title") or v.get("url") or ""
        if v:
            return v
    return default


def _locs(v) -> list[str]:
    if isinstance(v, list):
        return [str(_first(x, "name", "label", "city") if isinstance(x, dict) else x) for x in v if x][:5]
    return [str(v)] if v else []


def _job(source: str, raw_id, company, title, url, locations, description, note: str = "") -> dict | None:
    if not (title and url):
        return None
    desc = (f"{note}\n\n" if note else "") + (description or "")
    return {"id": _id(source, raw_id or url), "source": source, "company": str(company or "")[:120],
            "title": str(title)[:200], "url": url, "locations": _locs(locations), "description": desc[:20000],
            "date_posted": int(time.time()), "active": True}


# ---------- LinkedIn (cheaper actor, plus how many people already applied) ----------
APPLICANTS = re.compile(r"(\d[\d,]*)\s+applicants?", re.I)


def fetch_linkedin() -> list[dict]:
    if not _token() or not _due("linkedin", 22):
        return []
    searches = _searches("LINKEDIN_SEARCHES", [
        "computational neuroscience intern", "brain computer interface intern", "neurotechnology intern",
        "cognitive science research intern", "neuroscience machine learning intern",
        "machine learning intern @ San Francisco Bay Area", "AI research intern @ San Francisco Bay Area",
        "AI startup intern @ San Francisco Bay Area", "machine learning intern summer 2027",
        "software engineer intern sophomore",
    ])
    searches += [f'{c["company"]} intern' for c in profile_mod.load()["preferences"].get("connections", [])]
    per = int(os.getenv("LINKEDIN_PER_SEARCH", "15"))
    out = []
    for q in searches:
        keywords, _, location = (s.strip() for s in q.partition("@"))
        try:
            items = run_actor("valig~linkedin-jobs-scraper", {"keywords": keywords, "location": location or "United States",
                                                              "datePosted": "r604800", "limit": per})
        except Exception as e:
            log.warning("linkedin %r failed: %s", q, e)
            continue
        for j in items:
            count = str(j.get("applicationsCount") or "")
            note = f"[LinkedIn: {count}]" if count else ""
            job = _job("linkedin", j.get("id") or j.get("url"), j.get("companyName"), j.get("title"),
                       j.get("applyUrl") or j.get("url"), j.get("location"), j.get("description"), note)
            if job:
                out.append(job)
    return out


def applicants(description: str) -> int | None:
    """'[LinkedIn: 59 applicants]' -> 59; 'Over 200 applicants' -> 200."""
    m = APPLICANTS.search((description or "")[:200])
    return int(m.group(1).replace(",", "")) if m else None


# ---------- Handshake (public listings only) ----------
def fetch_handshake() -> list[dict]:
    if not _token() or not _due("handshake", 22):
        return []
    out = []
    try:
        items = run_actor("maximedupre~handshake-jobs-scraper", {
            "keywords": _searches("HANDSHAKE_SEARCHES", ["neuroscience intern", "machine learning intern",
                                                         "software engineer intern"]),
            "countries": ["United States"], "employmentTypes": ["internship"], "postedWithinDays": 21,
            "maxDiscoveryItems": int(os.getenv("HANDSHAKE_MAX", "90"))}, max_wait=1800)
    except Exception as e:
        log.warning("handshake failed: %s", e)
        return []
    for j in items:
        job = _job("handshake", _first(j, "id", "jobId", "url"),
                   _first(j, "employerName", "employer", "companyName", "company"),
                   _first(j, "title", "jobTitle", "name"),
                   _first(j, "applyUrl", "applicationUrl", "externalApplyUrl", "url", "jobUrl"),
                   _first(j, "locations", "location", default=[]), _first(j, "description", "descriptionText"))
        if job:
            out.append(job)
    return out


# ---------- YC Work at a Startup ----------
def fetch_yc() -> list[dict]:
    if not _token() or not _due("yc", 22):
        return []
    out = []
    try:
        items = run_actor("nomad-agent~ycombinator-was-scraper", {
            # broad on purpose: its location / type / date filters drop most real internships (3 results vs 74);
            # our own scoring removes non-US and non-intern roles
            "queries": _searches("YC_SEARCHES", ["intern"]),
            "dedupe": {"enabled": False, "key": ""},  # we dedupe ourselves; theirs hides jobs delivered on earlier runs
            "maxItems": int(os.getenv("YC_MAX", "120"))})
    except Exception as e:
        log.warning("yc failed: %s", e)
        return []
    for j in items:
        job = _job("yc", j.get("id") or j.get("url"), j.get("company"), j.get("title"), j.get("url"),
                   j.get("locations"), j.get("description"), "[YC startup: Work at a Startup]")
        if job:
            out.append(job)
    return out


# ---------- hiring.cafe (direct ATS apply links) ----------
def fetch_hiringcafe() -> list[dict]:
    if not _token() or not _due("hiringcafe", 70):
        return []
    out = []
    for q in _searches("HIRINGCAFE_SEARCHES", ["neuroscience intern", "machine learning intern", "AI research intern"]):
        try:
            items = run_actor("blackfalcondata~hiringcafe-scraper", {
                "query": q, "country": "US", "commitmentTypes": ["Internship"], "postedWithinDays": 30,
                "maxResults": int(os.getenv("HIRINGCAFE_PER_SEARCH", "20")), "includeDetails": True,
                "deliverWithoutDescription": False})
        except Exception as e:
            log.warning("hiringcafe %r failed: %s", q, e)
            continue
        for j in items:
            if "intern" not in f'{j.get("commitment", "")} {j.get("commitmentTypes", "")} {j.get("title", "")}'.lower():
                continue
            job = _job("hiringcafe", j.get("jobId"), j.get("companyName") or j.get("company"), j.get("title"),
                       j.get("applyUrl") or j.get("portalUrl"), j.get("location"), j.get("description"))
            if job:
                out.append(job)
    return out


FETCHERS = [("linkedin", fetch_linkedin), ("handshake", fetch_handshake), ("yc", fetch_yc),
            ("hiringcafe", fetch_hiringcafe)]
