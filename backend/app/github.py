"""Your public GitHub repos (official API, no login needed; set GITHUB_TOKEN to raise rate limits).

Used as extra context for essay drafts and as extra skill terms for matching.
"""
import os
import re
import time

import httpx

from . import db, profile as profile_mod


def username() -> str | None:
    m = re.search(r"github\.com/([A-Za-z0-9-]+)", profile_mod.load()["links"].get("github", ""))
    return m.group(1) if m else None


def refresh(force: bool = False) -> list[dict]:
    if not force and time.time() - db.kv_get("github_refreshed", 0) < 86400:
        return db.kv_get("github_repos", [])
    user = username()
    if not user:
        return []
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "automa-ai"}
    if os.getenv("GITHUB_TOKEN"):
        headers["Authorization"] = f'Bearer {os.getenv("GITHUB_TOKEN")}'
    with httpx.Client(headers=headers, timeout=30) as c:
        repos = c.get(f"https://api.github.com/users/{user}/repos", params={"per_page": 100, "sort": "pushed"}).json()
        if not isinstance(repos, list):
            return db.kv_get("github_repos", [])  # rate limited; keep the last copy
        out = []
        for r in repos:
            if r.get("fork"):
                continue
            out.append({"name": r["name"], "description": r.get("description") or "", "url": r["html_url"],
                        "topics": r.get("topics", []), "stars": r.get("stargazers_count", 0),
                        "languages": [r["language"]] if r.get("language") else [],
                        "pushed_at": r.get("pushed_at")})
    db.kv_set("github_repos", out)
    db.kv_set("github_refreshed", int(time.time()))
    return out


def skill_terms() -> set[str]:
    terms = set()
    for r in db.kv_get("github_repos", []):
        terms.update(t.lower().replace("-", " ") for t in r.get("topics", []))
        terms.update(l.lower() for l in r.get("languages", []))
    return {t for t in terms if 1 < len(t) < 40}
