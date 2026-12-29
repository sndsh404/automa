"""Events near you in San Francisco worth going to: neurotech, biosignal and health tech, accessibility, audio and
speech, AI research, hackathons, founder and student career events. Read from Luma (lu.ma) through the Apify actor
solidcode/luma-scraper with your APIFY_TOKEN: public event pages only, no account logged in.

Cost: the actor charges $2.50 per 1,000 events. One weekly run asks only for in-person San Francisco events in the
next 5 weeks, capped at EVENTS_MAX (150 by default, about $0.38), and is skipped when this month's Apify usage is
too close to the plan's limit, so the job sources keep their share of the free $5.

Each event is scored 0-100 for you on your lanes (the 'why' chips say which matched); crypto, pure parties and pricey
tickets score lower. Mark events saved, going or not for me; past events drop off the list.
"""
import hashlib
import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta, timezone

import httpx

from . import apify_sources, db

log = logging.getLogger("automa.events")
ACTOR = "solidcode~luma-scraper"
PRICE_PER_EVENT = 0.0025

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, url TEXT NOT NULL,
    starts_at INTEGER DEFAULT 0, ends_at INTEGER DEFAULT 0, venue TEXT DEFAULT '', address TEXT DEFAULT '',
    hosts TEXT DEFAULT '', price TEXT DEFAULT '', free INTEGER DEFAULT 0, description TEXT DEFAULT '',
    score REAL DEFAULT 0, reasons TEXT DEFAULT '[]',
    status TEXT DEFAULT '',          -- '' | saved | going | hidden
    source TEXT DEFAULT 'luma', first_seen INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
"""

# what to ask Luma for: the city feed's AI and tech events, plus searches in your lanes
SEARCHES = ["neurotech", "brain computer interface", "neuroscience", "digital health", "healthtech", "medtech",
            "wearables", "biotech", "accessibility", "speech AI", "audio", "AI research", "hackathon",
            "robotics", "physics", "student founders", "careers"]

# lane: (weight, pattern). A matched lane adds its weight once; the total is capped at 100.
LANES = {
    "Neurotech / BCI": (34, r"\b(neuro\w*|bci|brain[- ]computer|brain|eeg|emg|semg|neural interface|cognitive)\b"),
    "Biosignal / wearables": (28, r"\b(biosignal|wearables?|sensors?|ecg|ppg|biometric|physiolog\w*|signal processing)\b"),
    "Health / medtech": (24, r"\b(health ?tech|digital health|medtech|medical|clinical|healthcare|biotech|patients?|"
                             r"bio ?(tech|engineering)|life sciences?)\b"),
    "Accessibility": (26, r"\b(accessibility|assistive|disabilit\w*|a11y|aac|deaf|blind|als)\b"),
    "Audio / speech": (22, r"\b(audio|speech|voice|hearing|acoustic\w*|dsp)\b"),
    "Hackathon": (24, r"\bhack(athon|ers?|ing night)?\b|\bbuildathon\b"),
    "AI research": (14, r"\b(research|paper(s| reading)?|arxiv|neurips|icml|machine learning|deep learning|"
                        r"ml |foundation models?|llms?|agents?)\b"),
    "Physics / science": (10, r"\b(physics|quantum|astro(nomy|physics)|cosmolog\w*|particle|scientists?)\b"),
    "Careers / students": (16, r"\b(career|recruit\w*|intern(ship)?s?|students?|university|college|job fair|"
                               r"hiring|new grads?|mentor\w*)\b"),
    "Founders": (8, r"\b(founders?|startups?|demo day|pitch|yc|venture)\b"),
    "Chess": (8, r"\bchess\b"),
    "Hiking": (5, r"\bhik(e|ing)\b"),
}
DOWN = [(-30, r"\b(crypto|web3|blockchain|token|nft|defi|solana|ethereum|bitcoin|memecoin)\b"),
        (-12, r"\b(happy hour|party|mixer|rooftop|dj|drinks|brunch|wine|yoga|run club)\b"),
        (-8, r"\b(sales|marketing|growth hacking|real estate|investors? only|lps?)\b")]


def init() -> None:
    with db.conn() as c:
        c.executescript(SCHEMA)


def score(e: dict) -> tuple[float, list[str]]:
    text = f"{e.get('title', '')} {e.get('hosts', '')} {e.get('description', '')[:3000]}".lower()
    title = e.get("title", "").lower()
    s, why = 0.0, []
    for lane, (w, pat) in LANES.items():
        n = len(re.findall(pat, text))
        if re.search(pat, title):  # in the title: it's what the event is about
            s, why = s + w * 1.25, why + [lane]
        elif n >= 2:               # a theme of the description
            s, why = s + w * 0.8, why + [lane]
        elif n == 1:               # a passing mention
            s += w * 0.3
    for w, pat in DOWN:
        if re.search(pat, title) or len(re.findall(pat, text)) >= 2:
            s += w
    if e.get("free"):
        s += 5
    price = _price_number(e.get("price", ""))
    if price and price > 50:
        s -= 10
    days = (e.get("starts_at", 0) - time.time()) / 86400
    if 0 <= days <= 14:
        s += 4
    return round(max(0.0, min(100.0, s)), 1), why


def _price_number(p: str) -> float | None:
    m = re.search(r"(\d+(?:\.\d+)?)", p or "")
    return float(m.group(1)) if m else None


def _ts(v) -> int:
    if not v:
        return 0
    if isinstance(v, (int, float)):
        return int(v / 1000 if v > 1e12 else v)
    try:
        return int(datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _get(d: dict, *paths, default=""):
    """First non-empty value among dotted paths ('venue.name')."""
    for path in paths:
        v = d
        for part in path.split("."):
            v = v.get(part) if isinstance(v, dict) else None
        if v not in (None, "", [], {}):
            return v
    return default


def _normalize(raw: dict) -> dict | None:
    title = str(_get(raw, "name", "title", "event.name") or "").strip()
    url = str(_get(raw, "url", "eventUrl", "event.url") or "")
    if url and not url.startswith("http"):
        url = f"https://lu.ma/{url.lstrip('/')}"
    if not url and _get(raw, "slug", "event.slug"):
        url = f"https://lu.ma/{_get(raw, 'slug', 'event.slug')}"
    if not (title and url):
        return None
    hosts = _get(raw, "hosts", "organizers", "calendar.name", "hostName", default=[])
    if isinstance(hosts, list):
        hosts = ", ".join(str(h.get("name") if isinstance(h, dict) else h) for h in hosts[:4] if h)
    venue = _get(raw, "venue.name", "location.name", "geoAddressInfo.address", "location", "venueName", default="")
    address = _get(raw, "venue.address", "location.address", "geoAddressInfo.full_address", "address", default="")
    if isinstance(venue, dict):
        venue = venue.get("name") or venue.get("address") or ""
    if isinstance(address, dict):
        address = address.get("full_address") or address.get("address") or ""
    t = raw.get("ticketing") if isinstance(raw.get("ticketing"), dict) else {}
    lo, hi = t.get("minPrice"), t.get("maxPrice")
    free = bool(t.get("isFree")) or bool(_get(raw, "isFree", "free", default=False))
    price = "" if free else (f"${lo:g}" + (f"-${hi:g}" if hi and hi != lo else "") if isinstance(lo, (int, float)) and lo
                             else str(_get(raw, "price", "priceText", default="")))
    notes = [n for n, on in (("sold out", t.get("isSoldOut")), ("approval needed", t.get("requiresApproval"))) if on]
    if notes:
        price = f"{price or 'Free' if free else price} ({', '.join(notes)})".strip()
    desc = _get(raw, "description", "descriptionText", "event.description", "summary", default="")
    cats = raw.get("categoryNames") or []
    if cats:
        desc = f"[{', '.join(map(str, cats))}] {desc}"
    if isinstance(desc, (dict, list)):
        desc = json.dumps(desc)[:4000]
    if str(_get(raw, "eventType", "locationType", default="")).lower() in ("virtual", "online"):
        return None
    return {"id": "luma:" + hashlib.sha1(url.split("?")[0].encode()).hexdigest()[:16], "title": title[:200],
            "url": url.split("?")[0], "starts_at": _ts(_get(raw, "startAt", "start_at", "startDate", "start", "date")),
            "ends_at": _ts(_get(raw, "endAt", "end_at", "endDate", "end")), "venue": str(venue)[:200],
            "address": str(address)[:300], "hosts": str(hosts)[:300],
            "price": (price or "Free") if free else str(price)[:60], "free": int(free), "description": re.sub(r"\s+", " ", str(desc))[:6000]}


def _budget_ok(estimate: float) -> bool:
    """Skip the run when it would push this month's Apify usage past the plan limit (with 30 cents to spare)."""
    try:
        r = httpx.get(f"{apify_sources.API}/users/me/limits", timeout=20,
                      headers={"Authorization": f"Bearer {apify_sources._token()}"})
        d = r.json().get("data", {})
        used = float(d.get("current", {}).get("monthlyUsageUsd") or 0)
        limit = float(d.get("limits", {}).get("maxMonthlyUsageUsd") or 5)
    except Exception as e:  # noqa: BLE001  (can't tell: run anyway, the actor is capped)
        log.warning("apify usage check failed: %s", e)
        return True
    if used + estimate > limit - 0.30:
        log.info("events: skipped, Apify usage $%.2f of $%.2f this month", used, limit)
        return False
    return True


def _finished_run() -> dict | None:
    """This week's Luma run that finished on Apify but never reached the database (the server restarted
    while it ran): importing it costs nothing, where a new run costs about $0.40."""
    try:
        r = httpx.get(f"https://api.apify.com/v2/acts/{ACTOR}/runs", params={"desc": 1, "limit": 5}, timeout=30,
                      headers={"Authorization": f"Bearer {apify_sources._token()}"})
        runs = r.json()["data"]["items"]
    except Exception as e:  # noqa: BLE001
        log.warning("events: couldn't list Luma runs: %s", e)
        return None
    week = datetime.now(timezone.utc) - timedelta(days=6.5)
    for run in runs:
        started = datetime.fromisoformat(run["startedAt"].replace("Z", "+00:00"))
        if started < week:
            break
        if run["status"] == "SUCCEEDED":
            return None if db.kv_get("events_luma_dataset") == run["defaultDatasetId"] else run
    return None


def recover() -> dict:
    """At startup: bring in a finished run the last restart cut off."""
    if not apify_sources._token() or not (run := _finished_run()):
        return {"ok": False, "reason": "nothing to recover"}
    items = httpx.get(f"https://api.apify.com/v2/datasets/{run['defaultDatasetId']}/items",
                      params={"clean": 1}, timeout=60,
                      headers={"Authorization": f"Bearer {apify_sources._token()}"}).json()
    out = _store(items if isinstance(items, list) else [])
    db.kv_set("events_luma_dataset", run["defaultDatasetId"])
    log.info("events: recovered run %s, %d events, %d new", run["id"], out["fetched"], out["new"])
    return out


def fetch(force: bool = False) -> dict:
    """One weekly Luma run for San Francisco; returns how many events were new."""
    if not apify_sources._token():
        return {"ok": False, "reason": "no APIFY_TOKEN"}
    cap = int(os.getenv("EVENTS_MAX", "150"))
    if not force and not apify_sources._due("events_luma", 24 * 6.5):
        return recover() if _finished_run() else {"ok": False, "reason": "ran this week"}
    if not _budget_ok(cap * PRICE_PER_EVENT):
        return {"ok": False, "reason": "Apify budget"}
    db.kv_set("apify_last_events_luma", int(time.time()))  # a manual run counts as this week's
    today = date.today()
    items = apify_sources.run_actor(ACTOR, {
        "lumaUrls": ["https://lu.ma/sf"], "searchQueries": SEARCHES, "discoverCity": "sf", "category": "all",
        "eventType": "in_person", "pricing": "all", "dateFrom": today.isoformat(),
        "dateTo": (today + timedelta(days=35)).isoformat(), "scrapeEventDetails": True,
        "includeFeaturedGuests": False, "maxEventsPerUrl": 25, "maxResults": cap}, max_wait=1200)
    out = _store(items)
    run = _finished_run()  # the run just stored: don't import it twice
    if run:
        db.kv_set("events_luma_dataset", run["defaultDatasetId"])
    return out


def _store(items: list[dict]) -> dict:
    new = 0
    with db.conn() as c:
        for raw in items:
            e = _normalize(raw)
            if not e:
                continue
            e["score"], why = score(e)
            row = c.execute("SELECT id FROM events WHERE id=?", (e["id"],)).fetchone()
            cols = ("title", "url", "starts_at", "ends_at", "venue", "address", "hosts", "price", "free",
                    "description", "score")
            if row:
                c.execute(f"UPDATE events SET {', '.join(k + '=?' for k in cols)}, reasons=?, updated_at=? WHERE id=?",
                          (*[e[k] for k in cols], json.dumps(why), db.now(), e["id"]))
            else:
                c.execute(f"INSERT INTO events(id, {', '.join(cols)}, reasons, first_seen, updated_at) "
                          f"VALUES({', '.join('?' * (len(cols) + 4))})",
                          (e["id"], *[e[k] for k in cols], json.dumps(why), db.now(), db.now()))
                new += 1
    log.info("events: %d from Luma, %d new", len(items), new)
    return {"ok": True, "fetched": len(items), "new": new}


def listing(view: str = "top") -> list[dict]:
    """top: worth going (score >= 30) · all · saved · going · hidden. Upcoming only, best first."""
    where = ["(starts_at = 0 OR starts_at > ?)"]
    args: list = [int(time.time()) - 3 * 3600]
    if view in ("saved", "going", "hidden"):
        where.append("status=?")
        args.append(view)
    else:
        where.append("status<>'hidden'")
        if view == "top":
            where.append("score >= 30")
    order = "starts_at" if view in ("saved", "going") else "score DESC, starts_at"
    with db.conn() as c:
        rows = c.execute(f"SELECT * FROM events WHERE {' AND '.join(where)} ORDER BY {order} LIMIT 200",
                         args).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["reasons"] = json.loads(d["reasons"] or "[]")
        d["description"] = d["description"][:600]
        out.append(d)
    return out


def set_status(eid: str, status: str) -> bool:
    with db.conn() as c:
        cur = c.execute("UPDATE events SET status=?, updated_at=? WHERE id=?", (status, db.now(), eid))
    return cur.rowcount > 0


def last_run() -> int:
    return int(db.kv_get("apify_last_events_luma", 0) or 0)


def weekly() -> dict:
    try:
        return fetch()
    except Exception as e:  # noqa: BLE001
        log.warning("events fetch failed: %s", e)
        return {"ok": False, "reason": str(e)[:200]}

