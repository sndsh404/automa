"""Your work history and education as structured entries, read from the master resume.

Workday-style forms ("My Experience") want one entry per job: title, company, location, dates and a
description. The resume is the single source of truth, so this re-reads it each time instead of
keeping a second copy that could drift.
"""
import re
from pathlib import Path

from docx import Document

from . import profile

MONTHS = {m: i for i, m in enumerate(
    "january february march april may june july august september october november december".split(), 1)}
MON = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
RANGE = re.compile(rf"({MON}\s+\d{{4}}|\d{{1,2}}/\d{{4}})\s*[–—-]\s*({MON}\s+\d{{4}}|\d{{1,2}}/\d{{4}}|present|current|now)\s*$", re.I)
HEADINGS = re.compile(r"^(work experience|experience|professional experience|employment|achievements|awards|"
                      r"projects|education|technical skills|skills|leadership|publications|activities)$", re.I)


def _month(s: str) -> dict | None:
    """'September 2025' or '9/2025' -> {month: 9, year: 2025}; 'Present' -> None."""
    s = s.strip().lower()
    m = re.match(r"(\d{1,2})/(\d{4})", s)
    if m:
        return {"month": int(m.group(1)), "year": int(m.group(2))}
    m = re.match(r"([a-z]+)\.?\s+(\d{4})", s)
    if m:
        name = next((k for k in MONTHS if k.startswith(m.group(1)[:3])), None)
        if name:
            return {"month": MONTHS[name], "year": int(m.group(2))}
    return None


def _split(line: str) -> tuple[str, str]:
    """'Acme AI        Boston, Massachusetts' -> ('Acme AI', 'Boston, Massachusetts')."""
    parts = [p.strip() for p in re.split(r"\t+|\s{3,}", line.strip()) if p.strip()]
    return (parts[0], parts[-1]) if len(parts) > 1 else (line.strip(), "")


def _lines(docx: Path) -> list[str]:
    return [t.replace("\xa0", " ").rstrip() for t in profile.resume_paragraphs(str(docx))]


def experience(docx: Path | None = None) -> list[dict]:
    lines = _lines(docx or Path(profile.load()["resume"]["master_docx"]))
    try:
        start = next(i for i, l in enumerate(lines) if re.match(r"^(work |professional )?experience$", l.strip(), re.I))
    except StopIteration:
        return []
    jobs, cur = [], None
    i = start + 1
    while i < len(lines):
        line = lines[i].strip()
        if HEADINGS.match(line):
            break
        rng = RANGE.search(line)
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        prev = lines[i - 1] if i - 1 > start else ""
        if rng and prev and _split(prev)[1] and not _split(nxt)[1]:
            # company line first: "Acme Lab      Austin, Texas" then "Research Assistant   Jan 2026 - Present"
            company, location = _split(prev)
            if cur is not None and cur["bullets"] and cur["bullets"][-1] == re.sub(r"^[•●▪\-–]\s*", "", prev.strip()):
                cur["bullets"].pop()
            end = _month(rng.group(2))
            cur = {"title": line[:rng.start()].strip(), "company": company, "location": location,
                   "start": _month(rng.group(1)), "end": end, "current": end is None, "bullets": []}
            jobs.append(cur)
            i += 1
            continue
        if rng:  # "Founding Engineer: AI Systems & Full Stack      September 2025 – August 2026"
            company, location = _split(nxt) if nxt else ("", "")
            end = _month(rng.group(2))
            cur = {"title": line[:rng.start()].strip(), "company": company, "location": location,
                   "start": _month(rng.group(1)), "end": end, "current": end is None, "bullets": []}
            jobs.append(cur)
            i += 2
            continue
        if cur is not None:
            cur["bullets"].append(re.sub(r"^[•●▪\-–]\s*", "", line))
        i += 1
    for j in jobs:
        j["description"] = "\n".join(f"• {plain(b)}" for b in j["bullets"])
    return jobs


# Resume link markers: "[platform]", "[playlist]" are just hyperlink anchors, so drop them; "on [it]",
# "2k US [users]" are words in the sentence, so keep the word.
LINK_ONLY = re.compile(r"\s*\[(platform|playlist|repo|product|github link|link|demo|paper|video|site|website)\]", re.I)


def plain(s: str) -> str:
    """Workday (and other ATSs) reject  < > [ ] " { } \\  in text boxes."""
    s = LINK_ONLY.sub("", s)
    s = re.sub(r"\[([^\]]*)\]", r"\1", s)
    s = s.replace('"', "'").replace("“", "'").replace("”", "'").replace("\\", "/")
    s = re.sub(r"[<>{}\[\]]", "", s)
    return re.sub(r"\s+([.,;])", r"\1", s).strip()


def education() -> list[dict]:
    e = profile.load()["education"]
    y = lambda s: {"month": int(s[5:7]), "year": int(s[:4])} if s and len(s) >= 7 else None
    majors = [m.strip() for m in re.split(r"\s*(?:\+|/|&|\band\b)\s*", e.get("major", "")) if m.strip()]
    return [{"school": e.get("school", ""), "degree": e.get("degree", ""), "majors": majors,
             "gpa": e.get("gpa", ""), "start": y(e.get("start", "")), "end": y(e.get("graduation", ""))}]
