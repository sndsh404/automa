"""People to network with for internships: your own LinkedIn connections, plus people found publicly at
Neuralink, other dream companies and companies with a role you match, and "hidden gems" who are likely to
answer (alumni, past interns, early-startup founders and engineers, PhD students in comp-neuro labs, recruiters).

Your LinkedIn account is never logged into or automated, and nothing is ever sent for you:
  - your network comes from LinkedIn's own data export (Settings > Data privacy > Get a copy of your data >
    Connections). Only Connections.csv is read from it; emails in it are not stored.
  - everyone else comes from public Google results for linkedin.com/in pages (SerpApi, or Apify's Google
    search when SerpApi's free searches are needed for jobs), about a dozen searches a week.
  - messages are drafted for you to edit and send yourself from the LinkedIn app.
"""
import csv
import hashlib
import io
import logging
import os
import re
import time
import zipfile
from pathlib import Path

import httpx

from . import db, llm, matching, profile as profile_mod

log = logging.getLogger("automa.network")

# Neuralink first, then BCI / neurotech, then labs and AI companies that take interns.
NEURALINK = "Neuralink"
DREAM = [NEURALINK, "Science Corp", "Merge Labs", "Forest Neurotech", "Synchron", "Paradromics",
         "Precision Neuroscience", "Blackrock Neurotech", "Kernel", "Motif Neurotech", "Axoft", "Neurable",
         "Cognixion", "Openwater", "Allen Institute", "Toyota Research Institute", "Numenta", "Reality Labs",
         "Google DeepMind", "Anthropic", "OpenAI", "NVIDIA", "Apple"]
NEUROTECH = set(DREAM[:15])  # the BCI / neuro ones (weigh more than AI labs)

NEURO = re.compile(r"neuro|brain|\bbci\b|neural (?:interface|engineer)|cognitive|\beeg\b|\bemg\b|biosignal|"
                   r"neural decod|electrophysiolog", re.I)
# your lanes beyond neuro (biosignal > audio/DSP > medtech > imaging): read against the company name too, so a
# founder of "The Subvocal Company" or "Wearable Medicine" counts even with a bare "Co-Founder" headline
LANE = re.compile(r"subvocal|silent speech|\bs?emg\b|electromyograph|biosignal|\becg\b|\bekg\b|\bimu\b|wearable|"
                  r"signal processing|\bdsp\b|speech|voice|audio|hearing|acoustic|medical device|medtech|med tech|"
                  r"digital health|health ?tech|biomedical|imaging|sleep|cardio|epilep|prosthe|rehab", re.I)
ML = re.compile(r"machine learning|\bml\b|\bai\b|artificial intelligence|deep learning|computer vision|"
                r"data scien|research (?:scientist|engineer)|\bllm|robotics", re.I)
ENG = re.compile(r"engineer|developer|software|\bswe\b|firmware|embedded|scientist|research", re.I)
RECRUIT = re.compile(r"recruit|talent|university (?:programs|relations)|campus|early career|people partner", re.I)
FOUNDER = re.compile(r"\b(co-?founder|founder|ceo|cto|chief|head of|director of engineering)\b", re.I)
PEER = re.compile(r"\b(intern|student|undergrad\w*|new grad|research assistant|fellow|class of 20\d\d)\b", re.I)
PHD = re.compile(r"ph\.?d|doctoral|postdoc|graduate (?:student|researcher)", re.I)
BAY = re.compile(r"fremont|bay area|san francisco|san jose|palo alto|mountain view|sunnyvale|santa clara|"
                 r"oakland|berkeley|alameda|menlo park|redwood city|stanford|hayward|milpitas", re.I)
NOBODY = re.compile(r"(?!x)x")


def _school_re() -> re.Pattern:
    """Your school (and its short name) for spotting alumni."""
    e = profile_mod.load().get("education", {})
    names = [re.escape(n) for n in (e.get("school", ""), e.get("school_short", "")) if n.strip()]
    return re.compile(r"\b(" + "|".join(names) + r")\b", re.I) if names else NOBODY


def _slug(url: str) -> str:
    m = re.search(r"linkedin\.com/in/([^/?#]+)", url or "", re.I)
    return m.group(1).lower().rstrip("/") if m else ""


def _pid(url: str, name: str = "", company: str = "") -> str:
    s = _slug(url)
    return f"li:{s}" if s else "h:" + hashlib.sha1(f"{name}|{company}".lower().encode()).hexdigest()[:16]


def _clean_url(url: str) -> str:
    s = _slug(url)
    return f"https://www.linkedin.com/in/{s}" if s else url


# ---------- your network: LinkedIn's data export ----------

def parse_connections(text: str) -> list[dict]:
    """Connections.csv from the export (a few 'Notes:' lines come before the header)."""
    lines = text.splitlines()
    start = next((i for i, l in enumerate(lines) if l.lstrip("﻿").startswith("First Name")), None)
    if start is None:
        raise ValueError("No 'First Name,Last Name,URL,...' header: is this LinkedIn's Connections.csv?")
    out = []
    for r in csv.DictReader(io.StringIO("\n".join(lines[start:]))):
        name = f'{(r.get("First Name") or "").strip()} {(r.get("Last Name") or "").strip()}'.strip()
        if not name:
            continue
        out.append({"name": name, "url": _clean_url((r.get("URL") or "").strip()),
                    "company": (r.get("Company") or "").strip(), "position": (r.get("Position") or "").strip(),
                    "connected_on": (r.get("Connected On") or "").strip()})
    return out


def _connections_from(path_or_bytes, name: str = "") -> str:
    """Connections.csv text from an export .zip or the .csv itself. Nothing else in the archive is opened."""
    data = path_or_bytes.read_bytes() if isinstance(path_or_bytes, Path) else path_or_bytes
    name = name or (path_or_bytes.name if isinstance(path_or_bytes, Path) else "")
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            member = next((m for m in z.namelist() if m.lower().endswith("connections.csv")), None)
            if not member:
                raise ValueError("This export has no Connections.csv: request it with 'Connections' ticked")
            return z.read(member).decode("utf-8-sig", errors="replace")
    if not name.lower().endswith(".csv") and b"First Name" not in data[:4000]:
        raise ValueError("Upload LinkedIn's export .zip or its Connections.csv")
    return data.decode("utf-8-sig", errors="replace")


def import_connections(data, name: str = "") -> dict:
    rows = parse_connections(_connections_from(data, name))
    added = 0
    with db.conn() as c:
        for r in rows:
            pid = _pid(r["url"], r["name"], r["company"])
            headline = " at ".join(x for x in (r["position"], r["company"]) if x)
            existing = c.execute("SELECT id FROM people WHERE id=?", (pid,)).fetchone()
            if existing:  # someone found publicly before is now (or was always) your connection
                c.execute("UPDATE people SET degree=1, company=COALESCE(NULLIF(?, ''), company), "
                          "position=COALESCE(NULLIF(?, ''), position), headline=COALESCE(NULLIF(?, ''), headline),"
                          " connected_on=?, updated_at=? WHERE id=?",
                          (r["company"], r["position"], headline, r["connected_on"], db.now(), pid))
            else:
                added += 1
                c.execute("INSERT INTO people(id,name,headline,company,position,url,degree,source,connected_on,"
                          "first_seen,updated_at) VALUES(?,?,?,?,?,?,1,'linkedin_export',?,?,?)",
                          (pid, r["name"], headline, r["company"], r["position"], r["url"], r["connected_on"],
                           db.now(), db.now()))
    db.kv_set("network_imported_at", db.now())
    stats = rescore()
    log.info("imported %d connections (%d new)", len(rows), added)
    return {"connections": len(rows), "new": added, **stats}


def _export_candidates() -> list[Path]:
    dirs = [Path.home() / "Downloads", Path(__file__).resolve().parents[2] / "data" / "linkedin"]
    out = []
    for d in dirs:
        if d.is_dir():
            out += [p for p in d.iterdir() if re.search(r"linkedin.*\.zip$|^connections.*\.csv$", p.name, re.I)]
    return sorted(out, key=lambda p: p.stat().st_mtime, reverse=True)


def auto_import() -> dict | None:
    """Imports the newest LinkedIn export in Downloads (or data/linkedin) when it's newer than the last import."""
    for p in _export_candidates():
        if p.stat().st_mtime <= db.kv_get("network_export_mtime", 0):
            return None
        try:
            res = import_connections(p)
        except (ValueError, zipfile.BadZipFile) as e:
            log.info("skipping %s: %s", p.name, e)
            continue
        db.kv_set("network_export_mtime", p.stat().st_mtime)
        return {**res, "file": p.name}
    return None


# ---------- people found publicly (Google results for linkedin.com/in pages) ----------

def _serp_left(key: str) -> int:
    try:  # the account endpoint is free (doesn't use a search)
        return int(httpx.get("https://serpapi.com/account.json", params={"api_key": key}, timeout=20)
                   .json().get("plan_searches_left", 0))
    except Exception:  # noqa: BLE001
        return 0


def google(queries: list[str]) -> list[tuple[str, dict]]:
    """(query, {title, url, snippet}) for each organic result. SerpApi while it keeps 60 searches/month spare for
    Google Jobs, else Apify's Google search actor."""
    key = os.getenv("SERPAPI_KEY", "") or os.getenv("SERP_API_KEY", "")
    out: list[tuple[str, dict]] = []
    if key and _serp_left(key) - len(queries) >= 60:
        with httpx.Client(timeout=60) as c:
            for q in queries:
                try:
                    r = c.get("https://serpapi.com/search.json",
                              params={"engine": "google", "q": q, "hl": "en", "gl": "us", "api_key": key})
                    r.raise_for_status()
                except httpx.HTTPError as e:
                    log.warning("people search failed: %s", type(e).__name__)
                    continue
                out += [(q, {"title": o.get("title", ""), "url": o.get("link", ""), "snippet": o.get("snippet", ""),
                             "source": o.get("source", ""),
                             # LinkedIn results carry [location, position, company] here
                             "extensions": ((o.get("rich_snippet") or {}).get("top") or {}).get("extensions") or []})
                        for o in r.json().get("organic_results", [])]
        return out
    if os.getenv("APIFY_TOKEN"):
        from .apify_sources import run_actor
        items = run_actor("apify~google-search-scraper",
                          {"queries": "\n".join(queries), "resultsPerPage": 10, "maxPagesPerQuery": 1,
                           "countryCode": "us", "languageCode": "en", "mobileResults": False}, max_wait=600)
        for it in items:
            q = (it.get("searchQuery") or {}).get("term", "")
            out += [(q, {"title": o.get("title", ""), "url": o.get("url", ""), "snippet": o.get("description", ""),
                         "source": "LinkedIn" if "linkedin.com/in/" in (o.get("url") or "") else ""})
                    for o in it.get("organicResults", [])]
        return out
    raise RuntimeError("Add SERPAPI_KEY or APIFY_TOKEN to .env to find people beyond your own network")


GOOGLE_REDIRECT = re.compile(r"^https://www\.google\.com/(?:goto|url)\?")
# "Software Engineer Intern. Neuralink. Sep 2024 - Dec 2024" / "... Jan 2023 - Present"
EXPERIENCE = re.compile(r"([A-Z][^.;·]{2,80}?)\.\s+([A-Z][^.;·]{1,60}?)\.\s+((?:[A-Z][a-z]{2} )?\d{4})"
                        r"(?:\s*-\s*(Present|(?:[A-Z][a-z]{2} )?\d{4}))?")


def experiences(snippet: str) -> list[dict]:
    """Past and current roles Google shows for a LinkedIn profile: [{title, company, start, current}]."""
    out = []
    for i, (t, co, start, end) in enumerate(EXPERIENCE.findall(snippet or "")):
        t = re.sub(r"^(Experience|Education)\s*[;:?·]?\s*", "", t.strip())
        # no end date shown (Google's short "Title. Company. Mar 2025 ;" form): only the first is the current one
        out.append({"title": t, "company": co.strip(), "start": start, "current": end == "Present" or (not end and i == 0)})
    return out


def parse_result(res: dict) -> dict | None:
    """'Jane Doe - Software Engineer @ Neuralink' + Google's [location, position, company] and the snippet's
    'Title. Company. Mon YYYY - Present' entries. Only LinkedIn profile results."""
    url = res.get("url", "")
    linkedin = bool(_slug(url)) or (str(res.get("source", "")).startswith("LinkedIn") and GOOGLE_REDIRECT.match(url))
    if not linkedin:
        return None
    title = re.sub(r"\s*[|\-–]\s*LinkedIn\s*$", "", res.get("title", "")).strip()
    parts = [p.strip() for p in re.split(r"\s+[-–]\s+", title) if p.strip()]
    if len(parts) < 2 or len(parts[0]) > 50 or re.search(r"\b(jobs?|hiring|careers?|interview)\b", parts[0], re.I):
        return None
    snip = res.get("snippet", "")
    fields = dict((k.lower(), v.strip(" ·.")) for k, v in
                  re.findall(r"(Experience|Education|Location):\s*([^·?]+)", snip))
    ext = [e for e in res.get("extensions") or [] if "follower" not in e and "connection" not in e]
    loc = next((e for e in ext if "," in e or re.search(r"\b(Area|United States)\b", e)), "")
    headline = " - ".join(parts[1:])
    m = re.search(r"(?:@\s*|\bat\s+)([A-Z][\w&.' -]{1,40}?)(?:\s*[|,·]|$)", headline)
    exps = experiences(snip)
    cur = next((e for e in exps if e["current"]), None)
    company = (fields.get("experience") or (ext[-1] if len(ext) >= 2 and ext[-1] != loc else "")
               or (cur or {}).get("company", "") or (m.group(1).strip() if m else ""))
    position = (cur or {}).get("title", "") or (ext[-2] if len(ext) >= 3 else "")
    past = [f'{e["title"]} at {e["company"]} ({e["start"][-4:]})' for e in exps if not e["current"]][:4]
    return {"name": parts[0], "headline": headline, "company": company, "position": position,
            "education": fields.get("education", ""), "location": fields.get("location", "").split(". ")[0][:60] or loc,
            "snippet": snip[:500], "past": past, "url": _clean_url(url)}


def resolve(url: str) -> str:
    """Google's redirect link -> the linkedin.com/in/ profile it points to (LinkedIn itself is never fetched)."""
    if not GOOGLE_REDIRECT.match(url or ""):
        return url
    try:
        loc = httpx.get(url, follow_redirects=False, timeout=15, headers={"User-Agent": "Mozilla/5.0"}).headers.get("location", "")
    except httpx.HTTPError:
        loc = ""
    return _clean_url(loc) if _slug(loc) else ""


def _mentions(company: str, *texts: str) -> bool:
    k = re.escape(company.lower())
    return any(re.search(rf"\b{k}\b", (t or "").lower()) for t in texts)


def open_roles() -> dict[str, dict]:
    """company_key -> your best open match there (on your role list, not big-name, not passed on)."""
    with db.conn() as c:
        rows = c.execute(
            "SELECT id, company, title, url, score FROM jobs WHERE active=1 AND swipe NOT IN ('left','flag','dup') "
            "AND COALESCE(json_extract(features,'$.pref_rank'),15) <= 12 AND COALESCE(json_extract(features,'$.tier'),3) <= 2 "
            "AND score >= 55 ORDER BY COALESCE(json_extract(features,'$.priority'),3), score DESC LIMIT 400").fetchall()
    out: dict[str, dict] = {}
    for r in rows:
        out.setdefault(matching.company_key(r["company"]), dict(r))
    return out


# Small companies in your lanes, where a founder or a recruiter reads every message: 3 a week in rotation.
LANE_QUERIES = [
    '{li} ("EMG" OR "biosignal" OR "wearable") (founder OR "co-founder") startup "Bay Area"',
    '{li} ("silent speech" OR "subvocal" OR "speech neuroprosthesis") (founder OR engineer OR researcher)',
    '{li} ("medical device" OR medtech) ("university recruiter" OR "early careers" OR "campus recruiter")',
    '{li} ("audio" OR "speech" OR "DSP") ("machine learning") (founder OR "head of") startup',
    '{li} ("EEG" OR "ECG" OR "wearable health") (founder OR CTO) ("YC" OR "Y Combinator" OR "seed")',
    '{li} (medtech OR "digital health" OR "health tech") ("technical recruiter" OR "talent acquisition") "Bay Area"',
    '{li} ("hearing" OR "hearing aid" OR "acoustic") ("machine learning" OR "signal processing") (founder OR recruiter)',
    '{li} ("medical imaging" OR "ultrasound") startup (founder OR "head of engineering") "Bay Area"',
]


def weekly_queries(extra_companies: list[str] | None = None) -> list[str]:
    """~12 searches: Neuralink every week, 3 other dream companies in rotation, alumni, comp-neuro labs, and the
    companies behind your best open matches."""
    li = "site:linkedin.com/in"
    school = profile_mod.load().get("education", {}).get("school", "")
    # Neuralink is already most of your network: two searches a week, the rest go to your other lanes
    qs = [f'{li} "Neuralink" (intern OR recruiter OR "talent acquisition")',
          f'{li} "Neuralink" (Stanford OR Berkeley OR "San Jose State" OR "{school}")']
    rot = db.kv_get("network_rotation", 0)
    others = DREAM[1:]
    for i in range(2):
        co = others[(rot + i) % len(others)]
        qs.append(f'{li} "{co}" (intern OR engineer OR scientist OR recruiter)')
    db.kv_set("network_rotation", (rot + 2) % len(others))
    lrot = db.kv_get("network_lane_rotation", 0)
    for i in range(3):
        qs.append(LANE_QUERIES[(lrot + i) % len(LANE_QUERIES)].format(li=li))
    db.kv_set("network_lane_rotation", (lrot + 3) % len(LANE_QUERIES))
    qs += [f'{li} "{school}" (neuroscience OR "machine learning" OR "software engineer" OR startup)',
           f'{li} "computational neuroscience" ("PhD student" OR "research assistant") (Stanford OR Berkeley OR UCSF)']
    feed = [r["company"] for r in list(open_roles().values())[:2]]
    for co in (extra_companies or []) + feed:
        qs.append(f'{li} "{co}" (engineer OR recruiter OR founder OR intern)')
    return qs


def find_people(companies: list[str] | None = None, weekly: bool = False) -> dict:
    """Runs the searches and saves everyone whose public result really ties them to the company searched."""
    if weekly:
        if time.time() - db.kv_get("network_search_last", 0) < 6.5 * 86400:
            return {"skipped": "searched this week"}
        db.kv_set("network_search_last", int(time.time()))
        queries = weekly_queries()
    else:
        li = "site:linkedin.com/in"
        queries = [q for co in companies or [] for q in
                   (f'{li} "{co}" (engineer OR scientist OR intern)', f'{li} "{co}" (recruiter OR founder OR "head of")')]
    found = new = 0
    for q, res in google(queries):
        p = parse_result(res)
        if not p:
            continue
        m = re.search(r'site:linkedin\.com/in "([^"]+)"', q)
        target = m.group(1) if m else ""
        # keep only people the result itself ties to the company (or school / field) searched for
        if target and not _mentions(target, p["headline"], p["company"], p["snippet"], p["education"]):
            continue
        if not p["company"] and target and (target in DREAM or target in (companies or [])):
            p["company"] = target  # a company search (not the school / field ones) that names them
        p["url"] = resolve(p["url"])
        if not p["url"]:  # couldn't get the profile link: open a LinkedIn search for them instead
            from urllib.parse import quote
            p["url"] = "https://www.linkedin.com/search/results/people/?keywords=" + quote(f'{p["name"]} {p["company"]}')
        found += 1
        pid = _pid(p["url"], p["name"], p["company"])
        with db.conn() as c:
            if c.execute("SELECT 1 FROM people WHERE id=?", (pid,)).fetchone():
                # a connection from the export (no company / title since Dec 2026) gets them from the search
                c.execute("UPDATE people SET snippet=?, location=COALESCE(NULLIF(?, ''), location), "
                          "education=COALESCE(NULLIF(?, ''), education), headline=COALESCE(NULLIF(headline, ''), ?), "
                          "company=COALESCE(NULLIF(company, ''), ?), position=COALESCE(NULLIF(position, ''), ?), "
                          "query=?, updated_at=? WHERE id=?",
                          (_snip(p), p["location"], p["education"], p["headline"], p["company"],
                           p["position"] or p["headline"], q, db.now(), pid))
            else:
                new += 1
                c.execute("INSERT INTO people(id,name,headline,company,position,location,education,url,degree,source,"
                          "query,snippet,first_seen,updated_at) VALUES(?,?,?,?,?,?,?,?,0,'google',?,?,?,?)",
                          (pid, p["name"], p["headline"], p["company"], p["position"] or p["headline"], p["location"],
                           p["education"], p["url"], q, _snip(p), db.now(), db.now()))
    stats = rescore()
    log.info("people search: %d queries, %d matches, %d new", len(queries), found, new)
    return {"queries": len(queries), "found": found, "new": new, **stats}


def _snip(p: dict) -> str:
    """The snippet, with past roles spelled out first (scoring reads 'Past: ... Intern at Neuralink (2023)')."""
    return ("Past: " + "; ".join(p["past"]) + " | " if p.get("past") else "") + p["snippet"]


def lookup(person_ids: list[str] | None = None, limit: int = 30) -> dict:
    """Where your connections work: LinkedIn's export stopped including company and title (Dec 2026), so each
    connection's own public profile is looked up on Google (one search each; the newest connections first)."""
    with db.conn() as c:
        if person_ids:
            marks = ",".join("?" * len(person_ids))
            rows = c.execute(f"SELECT id, name, url FROM people WHERE id IN ({marks})", person_ids).fetchall()
        else:
            rows = c.execute("SELECT id, name, url FROM people WHERE degree=1 AND company='' AND url LIKE '%/in/%' "
                             "AND COALESCE(query,'')<>'lookup' ORDER BY first_seen DESC, rowid DESC LIMIT ?",
                             (limit,)).fetchall()
    by_query = {f"site:linkedin.com/in/{_slug(r['url'])}": dict(r) for r in rows if _slug(r["url"])}
    if not by_query:
        return {"looked_up": 0, "found": 0}
    found = 0
    for q, res in google(list(by_query)):
        who = by_query.get(q)
        p = parse_result(res)
        if not who or not p or _slug(resolve(res.get("url", "")) or "") not in ("", _slug(who["url"])):
            continue
        if p["name"].split(" ")[0].lower() != who["name"].split(" ")[0].lower():
            continue  # a different person's page
        found += 1
        with db.conn() as c:
            c.execute("UPDATE people SET headline=?, company=?, position=?, location=COALESCE(NULLIF(?, ''), location), "
                      "education=COALESCE(NULLIF(?, ''), education), snippet=?, updated_at=? WHERE id=?",
                      (p["headline"], p["company"], p["position"] or p["headline"], p["location"], p["education"],
                       _snip(p), db.now(), who["id"]))
        by_query.pop(q, None)
    with db.conn() as c:  # not found: don't spend a search on them again automatically
        for who in by_query.values():
            c.execute("UPDATE people SET query='lookup' WHERE id=?", (who["id"],))
    rescore()
    log.info("connection lookup: %d searched, %d found", len(rows), found)
    return {"looked_up": len(rows), "found": found}


# ---------- ranking ----------

AMBIGUOUS = {"Kernel", "Apple"}  # common words: only counted when it's their employer


def _dream_of(text: str, employer: bool = True) -> str:
    t = (text or "").lower().strip()
    for co in DREAM:
        k = re.escape(co.lower())
        if employer and re.match(rf"{k}\b", t):
            return co
        if not employer and co not in AMBIGUOUS and re.search(rf"(?:@|\bat|\bex-|\bformer(?:ly)?|\bprev\.?)\s*{k}\b", t):
            return co
    return ""


def _past_intern(snippet: str) -> str:
    """'Neuralink (2023)' when the profile shows an internship at a dream company that has ended."""
    m = re.search(r"Past: ([^|]*)\|", snippet or "")
    for entry in (e.strip() for e in (m.group(1).split("; ") if m else [])):
        if re.search(r"\bintern|co-?op\b", entry, re.I):
            co = _dream_of(entry.split(" at ")[-1])
            if co:
                return f"{co} ({entry[-5:-1]})"
    return ""


def score_person(p: dict, roles: dict[str, dict], school: re.Pattern, links: dict[str, dict]) -> dict:
    """0-100 by how much they can help (Neuralink > neurotech > a company with your open match > the rest) and
    how likely they answer (your connection, alumni, a past intern, a small-startup founder, a recruiter)."""
    text = " ".join(str(p.get(k) or "") for k in ("headline", "position", "company", "snippet", "education"))
    role_text = " ".join(str(p.get(k) or "") for k in ("headline", "position"))
    company = p.get("company") or ""
    ck = matching.company_key(company)
    tags, why, s = [], [], 0.0
    interned = _past_intern(p.get("snippet") or "")
    dream = _dream_of(company) or _dream_of(role_text, employer=False) or interned.split(" (")[0]
    # "ex-" only when they say so (a company field like "Science" for Science Corp is still a current job)
    former = bool(dream) and not _dream_of(company) and bool(re.search(r"\b(ex-|former|prev)", role_text, re.I))
    if dream == NEURALINK:
        s += 45
        tags.append("Neuralink")
        why.append("Ex-Neuralink" if former else "At Neuralink")
    elif dream:
        s += 34 if dream in NEUROTECH else 26
        tags.append("Dream company")
        why.append(f"{'Ex-' if former else 'At '}{dream}")
    role = roles.get(ck)
    if role:
        s += 26 if not dream else 10
        tags.append("Open role")
        base = re.sub(r"\b(intern(ship)?|summer|20\d\d|[-,()])", " ", role["title"].lower()).split()
        if base and all(w in text.lower() for w in base) and PEER.search(text):
            s += 12
            why.append(f"Held the same role you're applying to ({role['title']}): ask what the interviews covered")
        else:
            why.append(f"{company} has a role you match: {role['title']}")
    conn = links.get(ck)
    if conn:
        s += 18
        why.append(f"{company} is one of your school connections ({conn.get('why', '')})")
    lane = bool(LANE.search(f"{role_text} {company}"))
    if NEURO.search(role_text):
        s += 14
        tags.append("Neuro")
    elif lane:
        s += 14
        tags.append("Your lane")
    elif ML.search(role_text):
        s += 9
    elif ENG.search(role_text):
        s += 5
    path = ""
    if interned:
        s += 14
        path = f"Interned at {interned}: knows exactly how that intern hiring works"
    elif RECRUIT.search(role_text) and not re.search(r"clinical|patient|trial|participant", role_text, re.I):
        s += 16 if (dream or role) else 6
        path = "Recruiter: the direct line to interviews"
    elif PEER.search(role_text):
        s += 12
        path = "A student / intern: peers answer most and know how they got in"
    elif PHD.search(role_text):
        s += 10 if NEURO.search(text) else 5
        path = "PhD student / postdoc: labs often take undergrad research assistants"
    elif FOUNDER.search(role_text) and not matching.BIG_NAMES.match(company.strip()):
        s += 12
        path = "Founder / team lead: has a real say in hiring interns"
    if path:
        why.append(path)
    if p.get("degree") == 1:
        s += 30
        tags.append("Your network")
        why.insert(0, "Already your LinkedIn connection")
    if school.search(text):
        s += 22
        tags.append("Alumni")
        why.append("Went to your school")
    if BAY.search(p.get("location") or "") or BAY.search(p.get("snippet") or ""):
        s += 4
    if not (dream or role or conn or lane or NEURO.search(text) or ML.search(role_text)):
        s = min(s, 30)  # someone with no tie to your goals stays low even if they're a connection
    # reachable and well placed: an alum / peer / PhD / small-team founder / recruiter tied to your goals, or a
    # connection of yours at a dream company, one with your open match, or a founder / recruiter in your lanes
    tied = bool(dream or role or lane or NEURO.search(text))
    gem = (p.get("degree") != 1 and bool(path or "Alumni" in tags) and tied) \
        or (p.get("degree") == 1 and bool(dream or role or (path and tied)))
    if gem and s >= 40:
        tags.append("Hidden gem")
    return {"score": round(min(s, 100), 1), "tags": tags, "reasons": why, "target": dream or (company if role else "")}


def rescore() -> dict:
    import json
    roles = open_roles()
    school = _school_re()
    links = {matching.company_key(c["company"]): c for c in
             profile_mod.load()["preferences"].get("connections", [])}
    with db.conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM people")]
        for p in rows:
            r = score_person(p, roles, school, links)
            c.execute("UPDATE people SET score=?, tags=?, reasons=?, target=? WHERE id=?",
                      (r["score"], json.dumps(r["tags"]), json.dumps(r["reasons"]), r["target"], p["id"]))
    return {"people": len(rows)}


def company_counts() -> dict[str, int]:
    """company_key -> how many of your LinkedIn connections work there (shown on job cards)."""
    with db.conn() as c:
        rows = c.execute("SELECT company FROM people WHERE degree=1 AND company<>''").fetchall()
    out: dict[str, int] = {}
    for r in rows:
        k = matching.company_key(r["company"])
        out[k] = out.get(k, 0) + 1
    return out


# ---------- messages (drafted, never sent) ----------

NOTE_MAX = 200  # LinkedIn's limit for a note on a connection request from a free account

SYSTEM = """You write short LinkedIn outreach for an undergraduate looking for a Summer 2027 internship.
Use ONLY facts from the student's resume / projects / story bank and from the person's public headline.
Never invent shared history, numbers or compliments; never claim the student met or knows the person.
Describe projects exactly as the sources do (never upgrade what a project measures or does).
Plain, warm, specific. Banned: "passion", "passionate", "aligns with", "I hope this finds you well",
"reach out", em dashes. Name ONE concrete thing the student built (from the story bank or resume) in under
15 words, and ONE specific thing about the person from their headline or "why them" (for example that they
interned there, or held the role being applied to). Ask for one small thing: a 15-minute chat, how they got
in, what the interviews covered, or a referral only when a matching open role is given."""


def _facts() -> dict:
    p = profile_mod.load()
    e = p.get("education", {})
    return {"school": e.get("school", ""), "short": e.get("school_short") or e.get("school", ""),
            "major": e.get("major", ""), "year": (e.get("year") or "").lower()}


def _template(p: dict, role: dict | None) -> dict:
    f = _facts()
    first = (p.get("name") or "").split(" ")[0]
    co = p.get("company") or p.get("target") or "your team"
    major = f["major"].replace("Computer Science", "CS")
    me = f"{major} {f['year']}" + (f" at {f['short']}" if f["short"] else "")
    why = " ".join(p.get("reasons") or [])
    prof = profile_mod.load()
    project = (prof.get("pitch") or "").rstrip(".") or "I've been building ML projects"
    focus = prof.get("focus") or "ML"
    city = ((prof.get("addresses") or {}).get("default") or {}).get("city", "")
    interned = re.search(r"Interned at (.+?) \((\d{4})\)", why)
    if role and "Held the same role" in why:
        note = f"Hi {first}, I'm a {me} applying to {co}'s {role['title']} role, which I saw you held. Could I ask you a couple of questions about it?"
    elif interned:
        note = f"Hi {first}, I'm a {me} aiming for a {interned.group(1)} internship. I saw you interned there in {interned.group(2)} and would love to hear how you got in."
    elif "Recruiter" in why:
        note = f"Hi {first}, I'm a {me} building {focus} projects, hoping to intern at {co} in Summer 2027. Would love to connect."
    elif role:
        note = f"Hi {first}, I'm a {me} applying to {co}'s {role['title']} role. Would love to connect and hear about your work there."
    elif "Went to your school" in why:
        note = f"Hi {first}, I'm a {me} too, working on {focus}. Would love to connect and hear how you got to where you are."
    else:
        note = f"Hi {first}, I'm a {me}. {project}, and I'd love to learn how you got into {co}. Open to connecting?"
    if len(note) > NOTE_MAX:
        note = f"Hi {first}, I'm a {me} hoping to intern at {co} in Summer 2027. Would love to connect and learn from your path."
    if len(note) > NOTE_MAX:
        note = f"Hi {first}, I'm a {me} hoping to intern at {co}. Would love to connect."
    hello = "thanks for connecting! " if p.get("degree") != 1 else ""
    msg = (f"Hi {first}, {hello}I'm a {me}{' in ' + city if city else ''}, focused on {focus}. "
           f"{project}, and I'm looking for a Summer 2027 internship. ")
    if role:
        msg += (f"I'm applying to {co}'s {role['title']} role. If you think I'd be a fit, would you be open to "
                f"referring me, or sharing what the team looks for? Happy to send my resume.")
    else:
        msg += (f"I'd really value 15 minutes to hear how you got to {co} and what you'd do in my place as a "
                f"sophomore. Any advice helps.")
    return {"note": note[:NOTE_MAX], "message": msg, "source": "template"}


def draft_messages(person_id: str) -> dict:
    import json
    with db.conn() as c:
        r = c.execute("SELECT * FROM people WHERE id=?", (person_id,)).fetchone()
    if not r:
        raise KeyError(person_id)
    p = db.row(r)
    role = open_roles().get(matching.company_key(p.get("company") or ""))
    out = _template(p, role)
    if not llm.enabled():
        return out
    key = "msg:" + hashlib.sha1(json.dumps([p["id"], p["headline"], p["company"], role and role["id"]]).encode()).hexdigest()
    with db.conn() as c:
        hit = c.execute("SELECT value FROM llm_cache WHERE key=?", (key,)).fetchone()
    if hit:
        return json.loads(hit["value"])
    from . import essays
    prompt = (f"PERSON: {p['name']}\nHeadline: {p['headline']}\nCompany: {p['company']}\n"
              f"Public profile snippet: {p.get('snippet') or ''}\nWhy them: {'; '.join(p.get('reasons') or [])}\n"
              f"Already connected: {'yes' if p['degree'] == 1 else 'no'}\n"
              f"Matching open role: {role['title'] + ' (' + role['url'] + ')' if role else 'none'}\n"
              f"Student: {json.dumps(_facts())}. {profile_mod.load().get('about', '')} "
              f"(Never mention visa status.)\n\n"
              f"Write message = a LinkedIn direct message of 60-110 words, in the first person, to send once "
              f"connected. Start with 'Hi <first name>,'.")
    schema = {"type": "object", "properties": {"message": {"type": "string"}}, "required": ["message"]}
    try:
        res = llm.complete(SYSTEM, essays._context(), prompt, schema=schema, max_tokens=800)
        msg = (res.get("message") or "").strip()
        first = (p.get("name") or "").split(" ")[0]
        if not msg.startswith(f"Hi {first}") or len(msg) > 1200 or re.search(r"—|passion|aligns with", msg, re.I):
            return out
        res = {"note": out["note"], "message": msg, "source": llm.name()}
    except Exception as e:  # noqa: BLE001  (model off or slow: the template is still a good start)
        log.info("message draft fell back to template: %s", e)
        return out
    with db.conn() as c:
        c.execute("INSERT OR REPLACE INTO llm_cache(key,value,created_at) VALUES(?,?,?)", (key, json.dumps(res), db.now()))
    return res


STATUSES = ("", "saved", "contacted", "replied", "referred", "hidden")


def set_status(person_id: str, status: str, notes: str | None = None) -> bool:
    with db.conn() as c:
        cur = c.execute("UPDATE people SET status=?, contacted_at=CASE WHEN ?='contacted' AND contacted_at IS NULL "
                        "THEN ? ELSE contacted_at END, notes=COALESCE(?, notes), updated_at=? WHERE id=?",
                        (status, status, db.now(), notes, db.now(), person_id))
    return cur.rowcount > 0


def follow_ups(days: int = 7) -> list[dict]:
    with db.conn() as c:
        return [dict(r) for r in c.execute("SELECT id, name, company FROM people WHERE status='contacted' AND "
                                           "contacted_at < ?", (db.now() - days * 86400,))]


def weekly() -> dict:
    """Scheduled: new export in Downloads, this week's searches, and a nudge for unanswered messages."""
    from . import notify
    res = {"import": auto_import()}
    try:
        res["search"] = find_people(weekly=True)
    except Exception as e:  # noqa: BLE001
        log.warning("people search failed: %s", e)
    due = follow_ups()
    if due and time.time() - db.kv_get("network_nudge_last", 0) > 3 * 86400:
        db.kv_set("network_nudge_last", int(time.time()))
        names = ", ".join(p["name"].split(" ")[0] for p in due[:3])
        notify.send("Follow up", f"{len(due)} people haven't answered in a week ({names}). A short nudge works.",
                    {"tab": "people"})
    return res
