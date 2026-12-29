"""Per-job resume tailoring that keeps your exact Word formatting.

The master .docx is copied and only the text of bullet bodies / the headline / skill-line order
is rewritten; fonts, spacing, bold labels and hyperlinks stay untouched. After conversion to PDF
the page count is checked (max 2, or 1 when a posting asks for a one-page resume); if it overflows,
the least relevant bullets are dropped until it fits.

One writing-model call per job (cached; Ollama by default, see llm.py). The model may only
rephrase and re-emphasize; code-level guardrails reject any rewrite that drops a number or
changes length much. Every change is listed in the draft you review on your phone.
"""
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import docx
from rapidfuzz import fuzz
from pypdf import PdfReader

from . import config, db, llm, matching, profile as profile_mod

log = logging.getLogger("automa.tailor")

SYSTEM = """You tailor an undergraduate's resume to one job posting so it shows a clear spike in what THIS job values.
- focus: the 3 things this posting values most (short phrases, e.g. "production ML pipelines").
- relevance: score every bullet 0-10 for how well it proves those things (the top ones get rewritten next).
- headline: the existing headline items reordered so the most relevant come first. Never add new items.
- skills_first: up to 6 individual skill names copied exactly from the SKILLS lines (e.g. "PyTorch"), most
  relevant first, never whole lines.
- Never invent anything: no new tools, metrics, employers, titles, dates or outcomes."""
REWRITE = """Rewrite ONE resume bullet so the part a specific job cares about (JOB VALUES) comes first.
- Reorder and reword what the bullet ALREADY says. Use a posting word only if the bullet already describes
  exactly that thing (e.g. "inference latency" -> "model serving latency" is fine; calling a web form an
  "ML pipeline" is not).
- Same project, same meaning. No new tools, numbers, domains, employers or outcomes. Keep every number.
- Length: {lo}-{hi} characters (the original is {n}).
- If no honest improvement is possible, output the original bullet unchanged.
Output only the bullet text, nothing else."""
JUDGE = """You check a rewritten resume bullet against the original. Answer YES if the rewrite claims anything
the original does not support: a different domain or use case (e.g. "fraud detection" when the original never
says fraud), a new tool, a bigger scope, a new outcome or number. Rewording, reordering and synonyms are fine.
Answer with exactly one word: YES or NO."""
NEUTRAL = set("""built developed designed engineered implemented created delivered deployed shipped launched led drove
integrated integrating leveraged leveraging using utilizing enabling enabled ensuring ensured achieving achieved
delivering improving improved reducing reduced optimizing optimized scalable robust end-to-end production
production-ready including while through across within supporting supported powering powered""".split())
PROMPT_VERSION = 8  # bump when the prompts change so cached plans are regenerated
REWRITE_TOP = 5     # bullets considered for rewriting per job (one small model call each)
REQS = re.compile(r"(what you.ll do|what you will do|you will|responsibilit|what we.re looking for|qualifications|"
                  r"requirements|about you|you have|you.ll need|ideal candidate)", re.I)


def rewrites_enabled() -> bool:
    """Bullet rewording needs a strong model: the local 8B one turned an n8n workflow into "BCI pipelines"
    and its own claim check approved it. auto = only with an API model (AUTOMA_LLM=openai)."""
    mode = os.getenv("AUTOMA_REWRITE_BULLETS", "auto").lower()
    return mode in ("1", "on", "true") or (mode == "auto" and llm.PROVIDER == "openai")


def requirements_excerpt(desc: str, n: int = 1800) -> str:
    """The part of a posting that says what they want (skips the company intro and the benefits)."""
    m = REQS.search(desc)
    start = m.start() if m else 0
    return desc[start:start + n]


def passes_guards(original: str, new: str, posting_words: set[str]) -> str | None:
    """None when a rewrite is safe to use, else the reason it was thrown away."""
    if new.rstrip(" .").lower() == original.rstrip(" .").lower():
        return "unchanged"
    if not (0.8 * len(original) <= len(new) <= 1.1 * len(original)):
        return "length"
    if set(re.findall(r"\d[\d,.%+kK]*", original)) - set(re.findall(r"\d[\d,.%+kK]*", new)):
        return "dropped a number"
    new_words = _words(new) - _words(original) - NEUTRAL
    from_posting = new_words & posting_words
    other = new_words - posting_words
    if len(other) > 1 or len(from_posting) > 3:
        return f"new words {sorted(new_words)}"
    return None


def adds_claims(original: str, new: str) -> bool:
    """Second opinion from the model: does the rewrite say anything the original doesn't support?"""
    ans = str(llm.complete(JUDGE, f"ORIGINAL:\n{original}", f"REWRITE:\n{new}", max_tokens=60)).strip().upper()
    return not ans.startswith("NO")


SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string", "description": "Rewritten one-line headline under the name, same length or shorter"},
        "relevance": {"type": "array", "items": {
            "type": "object",
            "properties": {"index": {"type": "integer"}, "score": {"type": "integer"}},
            "required": ["index", "score"], "additionalProperties": False}},
        "skills_first": {"type": "array", "items": {"type": "string"},
                         "description": "Up to 6 existing skills to move to the front of their lines"},
        "focus": {"type": "array", "items": {"type": "string"}, "description": "The 3 things this job values most"},
    },
    "required": ["focus", "headline", "relevance", "skills_first"],
    "additionalProperties": False,
}


def _is_bullet(p) -> bool:
    ppr = p._p.pPr
    return (ppr is not None and ppr.numPr is not None) or p.text.lstrip().startswith(("•", ""))


def resume_units(document) -> dict:
    """Index the editable parts of the resume."""
    paras = document.paragraphs
    headline = next((i for i, p in enumerate(paras[:4]) if "·" in p.text), None)
    bullets = [i for i, p in enumerate(paras) if p.text.strip() and _is_bullet(p)]
    skills, in_skills = [], False
    for i, p in enumerate(paras):
        t = p.text.strip().lower()
        if t == "technical skills":
            in_skills = True
        elif in_skills and t in ("work experience", "experience"):
            break
        elif in_skills and ":" in t:
            skills.append(i)
    return {"headline": headline, "bullets": bullets, "skills": skills}


def _split_label(p) -> tuple[list, list]:
    """Bullet = leading bold runs (label) + body runs."""
    glyphs = ("•", "", "�", "")
    runs = [r for r in p.runs if r.text]
    label, k = [], 0
    while k < len(runs) and runs[k].text.strip() in glyphs and not runs[k].bold:
        k += 1
    while k < len(runs) and runs[k].bold:
        label.append(runs[k])
        k += 1
    body = [r for r in runs[k:]]
    return label, body


def set_body(p, text: str) -> None:
    _, body = _split_label(p)
    if not body:
        return
    lead = " " if body[0].text.startswith(" ") else ""
    body[0].text = lead + text.strip() + " "
    for r in body[1:]:
        r.text = ""


def set_plain(p, text: str) -> None:
    runs = [r for r in p.runs if r.text]
    if runs:
        runs[0].text = text
        for r in runs[1:]:
            r.text = ""


def reorder_skills(p, front: list[str]) -> None:
    label, body = _split_label(p)
    if not body:
        return
    items = [s.strip() for s in "".join(r.text for r in body).split(",") if s.strip()]
    lower_front = [f.lower() for f in front]
    items.sort(key=lambda s: lower_front.index(s.lower()) if s.lower() in lower_front else len(front))
    body[0].text = " " + ", ".join(items)
    for r in body[1:]:
        r.text = ""


def reorder_bullets(paras, bullets: list[int], relevance: dict) -> bool:
    """Within each block of consecutive bullets (one role/project), most relevant first. Moves whole
    paragraphs, so formatting and links are untouched. Returns True if anything moved."""
    blocks, cur = [], []
    for i in bullets:
        if cur and i != cur[-1] + 1:
            blocks.append(cur)
            cur = []
        cur.append(i)
    if cur:
        blocks.append(cur)
    moved = False
    for block in blocks:
        order = sorted(block, key=lambda i: -relevance.get(i, 0))  # stable: ties keep your order
        if order == block:
            continue
        els = [paras[i]._p for i in order]
        anchor = paras[block[0]]._p.getprevious()
        parent = paras[block[0]]._p.getparent()
        for e in els:
            parent.remove(e)
        for e in reversed(els):
            anchor.addnext(e)
        moved = True
    return moved


def body_text(p) -> str:
    _, body = _split_label(p)
    return "".join(r.text for r in body).strip()


def _llm_plan(job: dict, document, units: dict, variant: str = "default") -> dict:
    key = hashlib.sha1(f'{llm.name()}|{PROMPT_VERSION}|{variant}|{job["id"]}|{job.get("description", "")[:4000]}'.encode()).hexdigest()
    with db.conn() as c:
        hit = c.execute("SELECT value FROM llm_cache WHERE key=?", (key,)).fetchone()
    if hit:
        return json.loads(hit["value"])

    paras = document.paragraphs
    # Body text only: the model must not see link labels like "[platform]" (they're kept as real links).
    bullets = "\n".join(f"[{i}] {body_text(paras[i])}" for i in units["bullets"])
    skills = "\n".join(paras[i].text.strip() for i in units["skills"])
    headline = paras[units["headline"]].text.strip() if units["headline"] is not None else ""
    posting = f'{job["company"]} - {job["title"]}\nLocations: {", ".join(job.get("locations") or [])}\n\n{job.get("description", "")[:6000]}'
    for attempt in range(2):  # the local model occasionally returns broken JSON; one retry fixes it
        try:
            plan = llm.complete(SYSTEM, f"HEADLINE:\n{headline}\n\nSKILLS:\n{skills}\n\nBULLETS:\n{bullets}",
                                f"JOB POSTING:\n{posting}", schema=SCHEMA, max_tokens=8000)
            break
        except json.JSONDecodeError:
            if attempt:
                raise
    plan["rewrites"] = _rewrite_top(job, paras, units, plan) if rewrites_enabled() else []
    with db.conn() as c:
        c.execute("INSERT OR REPLACE INTO llm_cache(key,value,created_at) VALUES(?,?,?)",
                  (key, json.dumps(plan), db.now()))
    return plan


def _rewrite_top(job: dict, paras, units: dict, plan: dict) -> list[dict]:
    """Rewrite the bullets that best prove what the job values, one at a time (small models do this far
    better than rewriting a whole resume in one JSON answer). Unsafe rewrites get one retry, then are dropped."""
    score = {r["index"]: r["score"] for r in plan.get("relevance", []) if isinstance(r, dict)}
    top = sorted((i for i in units["bullets"] if score.get(i, 0) >= 5), key=lambda i: -score[i])[:REWRITE_TOP]
    focus = "; ".join(plan.get("focus", [])[:3])
    excerpt = requirements_excerpt(job.get("description", ""))
    posting_words = _words(f'{job["title"]} {job.get("description", "")}')
    out = []
    for i in top:
        original = body_text(paras[i])
        new = str(llm.complete(REWRITE.format(n=len(original), lo=int(len(original) * 0.9), hi=int(len(original) * 1.05)),
                               f"JOB: {job['company']} - {job['title']}\nJOB VALUES: {focus}\nPOSTING EXCERPT:\n{excerpt}",
                               f"BULLET:\n{original}", max_tokens=400)).strip().strip('"').lstrip("-• ").strip()
        why = passes_guards(original, new, posting_words) or ("claims something new" if adds_claims(original, new) else None)
        if not why:
            out.append({"index": i, "body": new})
        elif why != "unchanged":
            log.info("rewrite rejected (%s): %s", why, new[:80])
    return out


_word = threading.Lock()  # one Word instance at a time: parallel COM conversions trip over each other


def to_pdf(docx_path: Path) -> Path | None:
    pdf = docx_path.with_suffix(".pdf")
    try:
        if sys.platform == "win32":
            # Word is driven over COM, which must be initialised on every thread. Scheduler and request
            # threads never were, so every conversion failed with "CoInitialize has not been called".
            import pythoncom
            from docx2pdf import convert
            with _word:
                pythoncom.CoInitialize()
                try:
                    convert(str(docx_path), str(pdf))
                finally:
                    pythoncom.CoUninitialize()
        else:
            soffice = shutil.which("soffice") or shutil.which("libreoffice")
            if not soffice:
                return None
            subprocess.run([soffice, "--headless", "--convert-to", "pdf", "--outdir", str(docx_path.parent),
                            str(docx_path)], check=True, timeout=120, capture_output=True)
    except Exception as e:
        log.warning("pdf conversion failed: %s", e)
        return None
    return pdf if pdf.exists() else None


def page_count(pdf: Path) -> int:
    return len(PdfReader(str(pdf)).pages)


def _drop_paragraph(p) -> None:
    p._p.getparent().remove(p._p)


def fit_summary(focus: list[str], relevance_by_text: dict[str, int]) -> str:
    """Why you fit, built only from the posting's priorities and your own top bullets quoted verbatim.
    The model wrote this freely before and invented experience (e.g. "sensor fusion")."""
    top = [t for t, r in sorted(relevance_by_text.items(), key=lambda kv: -kv[1]) if r >= 6][:2]
    parts = []
    if focus:
        parts.append("This job values: " + "; ".join(f.strip() for f in focus[:3]) + ".")
    if top:
        parts.append("Your closest experience: " + " / ".join(
            f'"{t.strip()[:140]}{"..." if len(t.strip()) > 140 else ""}"' for t in top))
    return " ".join(parts)


def tailor(job: dict, use_llm: bool = True) -> dict:
    """Create data/resumes/<job>.docx (+ .pdf). Returns {docx, pdf, pages, fit_summary, changes, master_pdf}."""
    prof = profile_mod.load()
    variant, master = pick_master(job, prof)
    safe = re.sub(r"[^A-Za-z0-9]+", "_", f'{job["company"]}_{job["title"]}')[:80]
    name = prof.get("name") or {}
    who = "_".join(x for x in (name.get("last", ""), name.get("first", "")) if x) or "Resume"
    out = config.RESUMES / f"{who}_{safe}.docx"

    if not Path(master).is_file():
        raise FileNotFoundError(f"No resume at {master}: put your .docx resume there or set resume.master_docx in "
                                f"your profile")
    document = docx.Document(str(master))
    units = resume_units(document)
    paras = document.paragraphs
    plan = {"rewrites": [], "relevance": [], "skills_first": [], "fit_summary": "", "headline": "",
            "one_page_required": False}
    if use_llm and llm.enabled():
        try:
            plan = _llm_plan(job, document, units, variant)
        except Exception as e:  # fall back to the untouched master rather than blocking the application
            log.warning("tailoring LLM call failed, using master resume: %s", e)

    changes = []
    allowed = set(units["bullets"])
    posting_words = _words(f'{job["title"]} {job.get("description", "")}')
    existing_skills = {s.strip().lower(): s.strip() for i in units["skills"]
                       for s in re.split(r",|\(|\)", paras[i].text.split(":", 1)[-1]) if s.strip()}
    plan["skills_first"] = [existing_skills[s.strip().lower()] for s in plan.get("skills_first", [])
                            if s.strip().lower() in existing_skills][:6]
    for rw in plan.get("rewrites", [])[:REWRITE_TOP]:
        i = rw["index"]
        if i not in allowed:
            continue
        original = body_text(paras[i])
        new = re.sub(r"\s*\[[^\]]{1,20}\]\s*$", "", rw["body"].strip())  # stray link labels
        if passes_guards(original, new, posting_words):
            continue
        if new != original:
            set_body(paras[i], new)
            changes.append({"what": "bullet", "before": original, "after": new})
    rel = {r["index"]: r["score"] for r in plan.get("relevance", []) if isinstance(r, dict)}
    if rel and reorder_bullets(paras, units["bullets"], rel):
        changes.append({"what": "bullets reordered", "before": "",
                        "after": "In each role, the bullets most relevant to this job now come first."})
    if plan.get("headline") and units["headline"] is not None:
        old = paras[units["headline"]].text
        # The headline may only reorder/drop your existing highlights; every item must already be in it.
        old_items = [x.strip() for x in re.split(r"[·�]", old) if x.strip()]
        new_items = [x.strip() for x in re.split(r"[·�|]", plan["headline"]) if x.strip()]
        same = all(any(fuzz.ratio(n.lower(), o.lower()) >= 85 for o in old_items) for n in new_items)
        if same and new_items and len(plan["headline"]) <= len(old) * 1.05 and plan["headline"].strip() != old.strip():
            set_plain(paras[units["headline"]], " · ".join(
                next(o for o in old_items if fuzz.ratio(n.lower(), o.lower()) >= 85) for n in new_items))
            changes.append({"what": "headline (reordered)", "before": old, "after": paras[units["headline"]].text})
        elif not same:
            log.info("rejected headline with new claims: %s", plan["headline"][:100])
    if units["headline"] is not None and not any(ch["what"].startswith("headline") for ch in changes):
        # the model's headline was missing or invented claims: reorder your own highlights by fit instead
        old = paras[units["headline"]].text
        new = rank_headline(old, f'{job["title"]} {job["title"]} {job.get("description", "")}')
        if new:
            set_plain(paras[units["headline"]], new)
            changes.append({"what": "headline (reordered)", "before": old, "after": new})
    if plan.get("skills_first"):
        changes.append({"what": "skills", "before": "", "after": "Moved to front: " + ", ".join(plan["skills_first"])})
        for i in units["skills"]:
            reorder_skills(paras[i], plan["skills_first"])
    document.save(str(out))

    one_page = re.search(r"\b(one|1|single)[- ]page\b", job.get("description", ""), re.I)
    max_pages = 1 if one_page else int(prof["resume"].get("max_pages", 2))
    pdf = to_pdf(out)
    pages = page_count(pdf) if pdf else None
    # bullets may have been reordered: look relevance up by text, at each bullet's position in the saved file
    by_text = {paras[i].text: rel.get(i, 5) for i in units["bullets"]}
    saved = docx.Document(str(out)).paragraphs
    relevance = {i: by_text.get(saved[i].text, 5) for i in units["bullets"]}
    droppable = sorted(units["bullets"], key=lambda i: relevance.get(i, 5))
    # Remove least relevant bullets until it fits (at most 8).
    tries = 0
    while pdf and pages and pages > max_pages and droppable and tries < 8:
        document = docx.Document(str(out))
        idx = droppable.pop(0)
        changes.append({"what": "removed (to fit page limit)", "before": document.paragraphs[idx].text, "after": ""})
        _drop_paragraph(document.paragraphs[idx])
        droppable = [i - 1 if i > idx else i for i in droppable]
        document.save(str(out))
        pdf = to_pdf(out)
        pages = page_count(pdf) if pdf else None
        tries += 1
    return {"docx": str(out), "pdf": str(pdf) if pdf else None, "pages": pages,
            "fit_summary": fit_summary(plan.get("focus", []), by_text), "changes": changes, "master_pdf": master_pdf(master),
            "model": llm.name() if changes else "none", "variant": variant}


# What each headline highlight proves, as words a posting that wants it would use.
HEADLINE_HINTS = {
    "vision": "computer vision cv image images video perception multimodal",
    "disability": "accessibility assistive healthcare health clinical medical patients neuro neuroscience brain "
                  "bci neurotech cognitive psychology mental",
    "research": "research researcher scientist science neuroscience neuro brain cognitive experiments "
                "publications papers modeling models deep learning",
    "voice": "voice speech audio conversational agents agent",
    "backend": "backend full-stack fullstack platform django api apis services product users",
    "authorization": "security auth permissions safety tooling",
    "mcp": "mcp agents agentic llm llms tools tooling",
    "rag": "rag retrieval search ranking embeddings vector nlp llm llms language",
}


def rank_headline(old: str, job_text: str) -> str | None:
    """Your own headline highlights, most relevant to this job first (nothing added, nothing reworded).
    Returns None when the order wouldn't change."""
    items = [x.strip() for x in re.split(r"[·�]", old) if x.strip()]
    if len(items) < 2:
        return None
    posting = _words(job_text)

    def fit(item: str) -> int:
        words = _words(item)
        for k, hint in HEADLINE_HINTS.items():
            if k in item.lower():
                words |= set(hint.split())
        return len(words & posting)

    ranked = sorted(items, key=lambda it: -fit(it))  # stable: ties keep your order
    return None if ranked == items else " · ".join(ranked)


def pick_master(job: dict, prof: dict) -> tuple[str, Path]:
    """Which version of your resume this job starts from: the track version for the job's place on your role
    list (neuro, health, physics, math, ml: profile resume.variants[*].ranks), else the first variant whose
    keywords the posting uses, else the general resume (software engineering and the rest)."""
    text = f'{job["title"]} {job.get("description", "")[:6000]}'.lower()
    feat = job.get("features") or {}
    if isinstance(feat, str):
        try:
            feat = json.loads(feat or "{}")
        except ValueError:
            feat = {}
    if not feat.get("pref_rank") and job.get("title"):  # not scored yet: rank it the same way matching does
        title, desc = job["title"], job.get("description") or ""
        nt = bool(matching.NEURO.search(title) or matching.MIND_TITLE.search(title))
        nd = not nt and matching.neuro_in_text(desc.lower())
        feat = {"pref_rank": matching.pref_rank(title, desc, nt, nd, matching.bio_heavy(title, desc))}
    variants = {n: v for n, v in prof["resume"].get("variants", {}).items() if Path(v["docx"]).exists()}
    rank = feat.get("pref_rank")
    for name, v in variants.items():
        if rank in v.get("ranks", []):
            return name, Path(v["docx"])
    if rank is None or rank > matching.OTHER:  # only a job off your list falls back to keywords
        for name, v in variants.items():
            if any(k in text for k in v.get("keywords", [])):
                return name, Path(v["docx"])
    return "default", Path(prof["resume"]["master_docx"])


def _words(text: str) -> set[str]:
    return {w.rstrip(".-") for w in re.findall(r"[a-z][a-z+#.-]{3,}", text.lower())}


def master_pdf(master: Path) -> str | None:
    """PDF of the untouched base resume, for when you reject the tailored version."""
    out = config.RESUMES / f"master_{master.stem}.docx"
    pdf = out.with_suffix(".pdf")
    if not pdf.exists() or pdf.stat().st_mtime < master.stat().st_mtime:
        shutil.copy(master, out)
        to_pdf(out)
    return str(pdf) if pdf.exists() else None
