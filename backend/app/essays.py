"""Short-answer / cover-letter drafts built from YOUR story bank, resume and GitHub projects.

The draft appears inside the application draft on your phone; you edit it, and only the text
you approve is submitted (and remembered for that company + question).
"""
import re
import docx

from . import db, llm, profile as profile_mod

SYSTEM = """You draft short application answers for an undergraduate, in their own plain voice.
Use ONLY facts from the resume, projects and story bank provided. Do not invent experiences, numbers,
people or feelings. Describe each project exactly as the sources do; never upgrade a claim (a sensor that
reads muscle signals does not read the brain). Write concretely: one specific story, what they did, what they learned, why this
place. No cliches, no "I am passionate about", no em dashes, no lists. Respect the word limit strictly.
The JOB section describes the job being applied for: its company, products, tools and tasks are NOT the
applicant's experience. Never say the applicant worked at, for or with that company, or used its tools, unless
the resume says so. WRITING SAMPLES show how the applicant writes: match their voice and sentence length, but never take facts
from them. Keep each project's data type (signals, images, text, audio) as the sources say. For "describe a project" questions, pick one real project from the sources.
Output only the answer text."""


def stories() -> list[dict]:
    return db.kv_get("stories", [])


def save_stories(items: list[dict]) -> None:
    db.kv_set("stories", items)


def samples() -> list[str]:
    """Two or three things you wrote yourself: drafts copy their voice, never their facts."""
    return db.kv_get("writing_samples", [])


def save_samples(items: list[str]) -> None:
    db.kv_set("writing_samples", [str(t).strip()[:3000] for t in items if str(t).strip()][:3])


def _context() -> str:
    p = profile_mod.load()
    resume = "\n".join(profile_mod.resume_paragraphs(p["resume"]["master_docx"])) or "(no resume added yet)"
    repos = "\n".join(f'- {r["name"]}: {r.get("description") or ""} ({", ".join(r.get("languages", []))})'
                      for r in db.kv_get("github_repos", [])[:15])
    bank = "\n\n".join(f'## {s.get("title", "")}\n{s.get("text", "")}' for s in stories())
    return f"RESUME:\n{resume}\n\nGITHUB PROJECTS:\n{repos or '(none)'}\n\nSTORY BANK:\n{bank or '(empty)'}"


def _claims_company(text: str, company: str) -> bool:
    """'At Shure, I processed...' / 'I worked at Shure': experience at the place being applied to."""
    co = re.escape(company.strip()) if company.strip() else ""
    if not co:
        return False
    return bool(re.search(rf"\b(at|for|with) {co}\b,?\s+I\b(?! (would|want|hope|could|can|will|look|am (eager|excited|interested)))"
                          rf"|\bI\b[^.]{{0,25}}\b(worked|interned|was|served)\b[^.]{{0,15}}\b(at|for|with) {co}\b", text, re.I))


def draft(company: str, role: str, question: str, word_limit: int = 150, posting: str = "", details: str = "") -> str:
    prompt = (f"JOB BEING APPLIED FOR (not the applicant's experience)\nCompany: {company}\nRole: {role}\n"
              f"Posting excerpt: {posting[:2000]}\n\nQUESTION TO ANSWER: {question}\nWord limit: {word_limit}")
    if details.strip():
        prompt += f"\n\nDETAILS THE APPLICANT GAVE FOR THIS QUESTION (true, build the answer on them):\n{details.strip()[:3000]}"
    context = _context()
    if samples():
        context += "\n\nWRITING SAMPLES (voice only, not facts):\n" + "\n---\n".join(samples())
    text = llm.complete(SYSTEM, context, prompt, max_tokens=2000)
    if _claims_company(text, company):  # small local models mix the posting into the applicant's story: once more
        text = llm.complete(SYSTEM, context, prompt + f"\n\nYour last draft said the applicant already worked at {company}. "
                            "They have not. Use only their own projects and jobs from the resume and story bank.", max_tokens=2000)
    return text
