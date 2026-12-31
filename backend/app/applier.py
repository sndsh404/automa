"""Fill application forms on company ATS pages with Playwright (Greenhouse, Lever, Ashby).

Human in the loop, always:
  1. prepare_draft()  fills the form in a throwaway browser, never submits, and sends you the
                      complete draft (every field, its value and where it came from, the tailored resume).
  2. you edit / approve on the phone.
  3. submit_final()   re-fills exactly what you approved and submits.
Never guesses: unknown fields come to you blank. CAPTCHAs are never bypassed. Workday / iCIMS /
Taleo need per-company accounts, so they become manual steps with the tailored resume ready.
"""
import json
import logging
import re

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

import time

from . import answers, config, db, essay_flow, mail, notify, profile, questions

log = logging.getLogger("automa.applier")

FIELDS_JS = """
() => {
  const out = [];
  const vis = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const labelFor = el => {
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) return l.innerText; }
    const al = el.getAttribute('aria-label'); if (al) return al;
    const lb = el.getAttribute('aria-labelledby');
    if (lb) { const t = lb.split(' ').map(i => document.getElementById(i)?.innerText || '').join(' '); if (t.trim()) return t; }
    for (let node = el, i = 0; i < 4 && node.parentElement; i++, node = node.parentElement) {
      for (let sib = node.previousElementSibling; sib; sib = sib.previousElementSibling) {
        if (sib.matches('label, legend') && sib.innerText.trim()) return sib.innerText;
      }
    }
    // Lever: the question is in .application-label beside .application-field (whose empty text read as the label)
    const lq = el.closest('.application-question');
    if (lq) { const l = lq.querySelector('.application-label'); if (l && l.innerText.trim()) return l.innerText; }
    const wrap = el.closest('label, fieldset, .field, .application-question, [class*="field"], [class*="question"]');
    if (wrap) { const lg = wrap.querySelector('legend, label, .text, [class*="label"]'); if (lg && lg.innerText) return lg.innerText; return wrap.innerText.slice(0, 200); }
    return el.name || el.placeholder || '';
  };
  // A radio group with no <fieldset><legend>: the question is the text just before the box holding all options
  // (Lever read its first option, "Yes" / "PhD", as the question).
  const groupLabel = group => {
    let box = group[0].parentElement;
    while (box && !group.every(g => box.contains(g))) box = box.parentElement;
    for (let node = box, i = 0; node && i < 4; i++, node = node.parentElement) {
      for (let sib = node.previousElementSibling; sib; sib = sib.previousElementSibling) {
        if (sib.querySelector('input, select, textarea')) break;
        const t = (sib.innerText || '').replace(/\\s+/g, ' ').trim();
        if (t && t.length < 300) return t;
      }
    }
    return '';
  };
  // The hint / description a form shows under a question ("Paste your workatastartup.com profile link").
  const helpFor = (el, label) => {
    const parts = [];
    const ph = el.getAttribute('placeholder');  // skip generic ones: "Type here...", "https://example.com"
    if (ph && !/example|type here|^select|^enter|start typing|your answer|^[.\\s]*$/i.test(ph)) parts.push(ph);
    const db = el.getAttribute('aria-describedby');
    if (db) db.split(' ').forEach(i => { const t = document.getElementById(i)?.innerText; if (t) parts.push(t); });
    const wrap = el.closest('.ashby-application-form-field-entry, .application-question, .field, fieldset, [class*="question"], [class*="field"]');
    if (wrap) wrap.querySelectorAll('[class*="description"], [class*="help"], [class*="hint"], [class*="subtitle"], small')
      .forEach(d => { const t = d.innerText; if (t && t.length < 400) parts.push(t); });
    const norm = t => t.replace(/\\s+/g, ' ').replace(/[*\\s]+$/, '').trim();
    const lab = norm(label || '');
    const uniq = [...new Set(parts.map(norm))].filter(t => t && t !== lab && !lab.includes(t) && !t.includes(lab)
      && !/^select\\b|type here|example\\.com/i.test(t));
    return uniq.join(' · ').slice(0, 400);
  };
  let n = 0;
  const seenRadio = new Set();
  for (const el of document.querySelectorAll('input, select, textarea')) {
    const type = (el.type || el.tagName).toLowerCase();
    if (['hidden','submit','button','search'].includes(type)) continue;
    if (type !== 'file' && !vis(el)) continue;
    if (el.getAttribute('aria-hidden') === 'true' || (el.tabIndex === -1 && type !== 'file')) continue;
    el.setAttribute('data-automa', String(++n));
    const f = { ref: String(n), tag: el.tagName.toLowerCase(), type, name: el.name || '', id: el.id || '',
                label: (labelFor(el) || '').replace(/\\s+/g, ' ').trim(),
                required: el.required || el.getAttribute('aria-required') === 'true' || /\\*\\s*$/.test(labelFor(el) || ''),
                role: el.getAttribute('role') || '', value: el.value || '', maxlen: el.maxLength > 0 ? el.maxLength : 0 };
    f.help = helpFor(el, f.label);
    if (el.tagName === 'SELECT' && el.selectedIndex >= 0 && !el.value &&
        !/^(select|choose|please select|--)/i.test(el.options[el.selectedIndex].text.trim()))
      f.value = el.options[el.selectedIndex].text.trim();
    if (el.tagName === 'SELECT') f.options = [...el.options].map(o => o.text.trim()).filter(t => t && !/^select/i.test(t));
    if (type === 'radio' || type === 'checkbox') {
      if (seenRadio.has(el.name) && el.name) continue;
      seenRadio.add(el.name);
      const group = el.name ? [...document.querySelectorAll(`input[name="${CSS.escape(el.name)}"]`)] : [el];
      f.options = group.map(g => { g.setAttribute('data-automa-opt', String(n)); return (document.querySelector(`label[for="${CSS.escape(g.id)}"]`)?.innerText || g.value || '').trim(); });
      f.value = f.options[group.findIndex(g => g.checked || g.matches('[aria-checked=true],[aria-selected=true]'))] || '';
      const fs = el.closest('fieldset');
      if (fs && fs.querySelector('legend')) f.label = fs.querySelector('legend').innerText.trim();
      else if (!f.label || f.options.some(o => o && f.label.startsWith(o))) f.label = groupLabel(group) || f.label;
    }
    out.push(f);
  }
  // Ashby Yes/No questions: two buttons over a hidden checkbox
  for (const box of document.querySelectorAll('.ashby-application-form-input-yesno')) {
    const entry = box.closest('.ashby-application-form-field-entry');
    const lab = entry && entry.querySelector('label');
    const ref = String(++n);
    const btns = [...box.querySelectorAll('button')];
    btns.forEach((b) => b.setAttribute('data-automa-opt', ref));
    const on = btns.find(b => b.matches('[aria-pressed=true],[aria-checked=true],[aria-selected=true]'));
    out.push({ ref, tag: 'input', type: 'radio', name: '', id: '', label: (lab ? lab.innerText : '').replace(/\\s+/g, ' ').trim(),
               required: !!(lab && /required/.test(lab.className)), role: '', value: on ? on.innerText.trim() : '',
               options: btns.map((b) => b.innerText.trim()) });
  }
  return out;
}
"""

FORM_READY = "input[type=email], input[type=text], input[type=tel], textarea"
# The challenge frames of reCAPTCHA (api2 *and* enterprise, which Ashby uses), hCaptcha and Cloudflare. reCAPTCHA keeps
# its bframe on the page, hidden, until it challenges you, so only a *visible* frame counts (see _captcha).
CAPTCHA = ("iframe[src*='recaptcha'][src*='bframe'], iframe[src*='hcaptcha.com'][title*='challenge'], "
           "iframe[src*='hcaptcha.com'][src*='frame=challenge'], iframe[src*='challenges.cloudflare']")
# "Are you enrolled at the University of Waterloo and eligible for its co-op term?": a program for one school's students.
OTHER_SCHOOL_ONLY = re.compile(
    r"\b(currently )?(enrolled|a student) at (the )?(university of [a-z]+( [a-z]+)?|[a-z]+ (university|college|institute))"
    r"\b.{0,80}\b(co-?op|eligible|work term|program)", re.I)


def _captcha(page) -> bool:
    """A CAPTCHA challenge is showing (not just loaded and hidden)."""
    try:
        frames = page.locator(CAPTCHA)
        return any(frames.nth(i).is_visible() for i in range(frames.count()))
    except Exception:
        return False
SUCCESS = re.compile(r"(thank(s| you) for (applying|your application)|application (has been |was )?"
                     r"(successfully )?(submitted|received)|we('ve| have) received your application|"
                     r"your application (has been|was) (sent|submitted|received))", re.I)
VERIFY_CODE = re.compile(r"(security|verification|confirmation) code (was |has been )?(sent|emailed)|"
                         r"enter the [\w-]+ code", re.I)
SUBMIT_BUTTON = "button[type=submit], input[type=submit], button:has-text('Submit')"
FORM_ERRORS = "[role=alert], .error:visible, .field-error:visible, [class*='error-message']:visible"
# where a site wants the code it emailed you: one box per character, or one field
CODE_BOXES = "input[maxlength='1']:visible"
CODE_INPUT = ("input[autocomplete='one-time-code']:visible, input[name*='code' i]:visible, "
              "input[id*='code' i]:visible, input[id*='security' i]:visible, "
              "input[aria-label*='code' i]:visible, input[placeholder*='code' i]:visible")
CODE_CONFIRM = ("button:has-text('Verify'):visible, button:has-text('Confirm'):visible, "
                "button:has-text('Continue'):visible")


def enter_email_code(page, company: str, since: float) -> str | None:
    """The site emailed you a one-time code: read it from your inbox (read-only), type it in and submit again.
    Returns the code used, or None if no code arrived / there was nowhere to put it."""
    code = mail.wait_for_code(company, since)
    if not code:
        return None
    boxes = page.locator(CODE_BOXES)
    if boxes.count() >= 4:
        if boxes.count() >= len(code):
            for i, ch in enumerate(code):
                boxes.nth(i).fill(ch)
        else:
            boxes.first.click()
            page.keyboard.type(code, delay=80)
    else:
        field = page.locator(CODE_INPUT).first
        if field.count() == 0:
            return None
        field.fill(code)
    page.wait_for_timeout(600)
    confirm = page.locator(CODE_CONFIRM)
    button = confirm.first if confirm.count() else page.locator(SUBMIT_BUTTON).first
    if button.count() and button.is_visible():
        button.click()
    else:
        page.keyboard.press("Enter")
    return code


def ats_of(url: str) -> str:
    u = url.lower()
    for key, pat in (("greenhouse", "greenhouse.io"), ("lever", "lever.co"), ("ashby", "ashbyhq.com"),
                     ("workday", "myworkdayjobs"), ("icims", "icims.com"), ("taleo", "taleo.net"),
                     ("smartrecruiters", "smartrecruiters.com"), ("linkedin", "linkedin.com"),
                     ("handshake", "joinhandshake.com")):
        if pat in u:
            return key
    return "other"


def _apply_url(url: str, ats: str) -> str:
    if ats == "lever" and not url.rstrip("/").endswith("/apply"):
        return url.rstrip("/") + "/apply"
    if ats == "ashby" and "/application" not in url:
        return url.rstrip("/") + "/application"
    return url


def _options_locator(page, el):
    """Options belonging to THIS dropdown (pages often hold other hidden option lists)."""
    lb = el.get_attribute("aria-controls") or el.get_attribute("aria-owns")
    if lb:
        return page.locator(f'[id="{lb}"] [role=option]')
    return page.locator("[role=option]:visible")


def _combobox_options(page, ref: str) -> list[str]:
    """React-select style dropdowns only render options after a click."""
    el = page.locator(f'[data-automa="{ref}"]')
    try:
        el.click(timeout=3000)
        page.wait_for_timeout(400)
        opts = [o.strip() for o in _options_locator(page, el).all_inner_texts() if o.strip()]
        page.keyboard.press("Escape")
        page.mouse.click(5, 5)  # make sure the menu is closed before the next dropdown
        page.wait_for_timeout(200)
        # long lists (schools, countries) are type-to-search: treat as free text
        return opts if 0 < len(opts) <= 40 else []
    except Exception:
        return []


def _set_status(job_id: str, status: str, **extra) -> None:
    sets = ", ".join(f"{k}=?" for k in extra)
    with db.conn() as c:
        c.execute(f"UPDATE applications SET status=?, updated_at=?{', ' + sets if sets else ''} WHERE job_id=?",
                  (status, db.now(), *extra.values(), job_id))


def _inbox(kind: str, job: dict, title: str, body: str = "", options=None, answer_key: str = "",
           payload: dict | None = None) -> int:
    with db.conn() as c:
        dup = c.execute("SELECT id FROM inbox WHERE resolved=0 AND kind=? AND job_id=? AND answer_key=? AND title=?",
                        (kind, job["id"], answer_key, title)).fetchone()
        if dup:
            return dup["id"]
        cur = c.execute("INSERT INTO inbox(kind,job_id,answer_key,title,body,options,payload,created_at) VALUES(?,?,?,?,?,?,?,?)",
                  (kind, job["id"], answer_key, title, body, json.dumps(options or []), json.dumps(payload or {}), db.now()))
        return cur.lastrowid


def _field_key(f: dict, seen: dict) -> str:
    """Stable id for a field across page loads: normalized label + occurrence index."""
    base = answers.normalize(f["label"])[:80] or f'{f["type"]}:{f.get("id") or f.get("name")}'
    n = seen.get(base, 0)
    seen[base] = n + 1
    return f"{base}#{n}"


def _kind(f: dict) -> str:
    if f["type"] == "file":
        return "file"
    if f["tag"] == "textarea":
        return "textarea"
    if f["tag"] == "select" or (f["role"] == "combobox" and f.get("options")):
        return "select"
    if f["type"] in ("radio", "checkbox"):
        return "choice"
    if f["role"] == "combobox":
        return "search"  # type-to-search dropdown (schools, countries)
    return "text"


# Recheck the live DOM before upload. A rerender can move or replace a file input.
RESUME_REF_JS = r"""
() => {
    const candidates = [...document.querySelectorAll('input[type=file]')].filter(i => {
      // Do not infer a document type from a nearby field's label or the order of uploads.
      const linked = (i.getAttribute('aria-labelledby') || '').split(/\s+/).map(id => document.getElementById(id)?.textContent);
      const normalize = value => (value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '')
        .replace(/([a-z])([A-Z])/g, '$1 $2').replace(/[_-]/g, ' ').trim();
      const labels = [...i.labels].map(l => l.textContent).concat(linked, i.getAttribute('aria-label'))
        .map(normalize).filter(Boolean);
      const ids = [i.name, i.id, i.getAttribute('data-automation-id')].map(normalize);
      const resume = /\b(resume|cv|curriculum vitae)\b/i;
      const conflict = /cover\s*letter|transcript|portfolio|additional|other\s*doc|supporting|reference|certificate|writing\s*sample|diploma|proof of|passport|do not|don't|not a resume|instead of/i;
      // A machine identifier must never override a conflicting visible or accessible label.
      if ([...labels, ...ids].some(x => conflict.test(x))) return false;
      return labels.length ? labels.some(x => resume.test(x)) &&
        labels.every(x => resume.test(x) || /^(upload|attach|choose file|browse|required)[ *:]*$/i.test(x))
        : ids.some(x => resume.test(x));
    });
    const input = candidates[0];
    if (candidates.length !== 1 || input.matches(':disabled') || input.files.length ||
        (input.accept && !input.accept.split(',').some(x => ['.pdf', 'application/pdf', 'application/*', '*/*'].includes(x.trim().toLowerCase()))))
      return null;
    return input.dataset.automa || null;
}
"""


def _open_form(pw, job: dict):
    ats = ats_of(job["url"])
    browser = pw.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1280, "height": 2000})
    try:
        page.goto(_apply_url(job["url"], ats), wait_until="networkidle", timeout=45000)
    except PWTimeout:
        pass
    apply_btn = page.locator("a:has-text('Apply'), button:has-text('Apply for this job')").first
    if ats == "greenhouse" and apply_btn.count() and not page.locator("input[type=file]").count():
        apply_btn.click()
        page.wait_for_timeout(1500)
    # Ashby renders the form with JavaScript after the page "loads": wait for real inputs, reload once if needed.
    for attempt in range(2):
        try:
            page.wait_for_selector(FORM_READY, state="visible", timeout=20000)
            page.wait_for_timeout(1000)
            break
        except PWTimeout:
            if attempt == 0:
                page.reload(wait_until="networkidle", timeout=45000)
    fields = page.evaluate(FIELDS_JS)
    resume_ref = page.evaluate(RESUME_REF_JS)
    for field in fields:
        if field["type"] == "file":
            field["resume_target"] = field["ref"] == resume_ref
    seen: dict = {}
    for f in fields:
        if f["role"] == "combobox" and not f.get("options"):
            f["options"] = _combobox_options(page, f["ref"])
        f["fkey"] = _field_key(f, seen)
        f["kind"] = _kind(f)
    return browser, page, fields


class NotInList(ValueError):
    """Your answer isn't one of the form's choices and it offers no way to say "other"."""


def _click_option(page, el, text: str) -> None:
    """Click the option whose text IS `text`. Substring matching picked "Christian Brothers University" for "Other"."""
    opts = _options_locator(page, el)
    texts = [t.strip() for t in opts.all_inner_texts()]
    want = text.strip().lower()
    idx = next((i for i, t in enumerate(texts) if t.lower() == want), None)
    if idx is None:
        idx = next((i for i, t in enumerate(texts) if t.split("\n")[0].strip().lower() == want.split("\n")[0]), None)
    if idx is None:
        raise NotInList(f"'{text}' is not among the options shown")
    opts.nth(idx).click(timeout=5000)


def _suggestion_for(value: str, suggestions: list[str]) -> str | None:
    """The search suggestion that is this value: exact, else one that starts with it as whole words
    ("United States" -> "United States +1", "San Francisco" -> "San Francisco, California, United States"),
    preferring your own state/country over namesakes ("San Francisco, Cebu, Philippines"), then the shortest."""
    v = value.strip().lower()
    firsts = [(s, s.split("\n")[0].strip().lower()) for s in suggestions]
    exact = next((s for s, f in firsts if f == v), None)
    if exact or not v:
        return exact
    starts = [s for s, f in firsts if f.startswith(v) and not f[len(v):len(v) + 1].isalnum()]
    if not starts:
        return None
    addr = profile.load()["addresses"]["default"]
    hints = [h.lower() for h in (addr.get("country"), addr.get("state")) if h]
    return min(starts, key=lambda s: (-sum(bool(re.search(rf"\b{re.escape(h)}\b", s.lower())) for h in hints), len(s)))


CUSTOM_ENTRY = re.compile(r"^\s*(create|add|use|enter|select)\b", re.I)  # "Create 'Example State University'"


def _fill(page, f: dict, value: str, resume_path: str, key: str | None = None) -> str | None:
    """Put one value into one field. Returns the option actually picked when it differs. Raises on failure."""
    el = page.locator(f'[data-automa="{f["ref"]}"]')
    if f["kind"] == "file":
        if value != "resume" or not f.get("resume_target") or page.evaluate(RESUME_REF_JS) != f["ref"]:
            raise ValueError("Cannot identify one empty resume field. Attach it manually.")
        el.set_input_files(resume_path)
        page.wait_for_timeout(1500)
        if el.count() != 1 or not el.evaluate("e => !!e.files?.length"):
            raise ValueError("Could not verify the resume upload. Check it on the live form.")
    elif f["kind"] == "choice":
        group = page.locator(f'[data-automa-opt="{f["ref"]}"]')
        if f.get("value") or group.evaluate_all(
                "els => els.some(e => e.checked || e.defaultChecked || e.matches('[aria-pressed=true],[aria-checked=true],[aria-selected=true]'))"):
            raise ValueError("An answer is already selected. Review it on the site.")
        idx = f["options"].index(value)
        opt = page.locator(f'[data-automa-opt="{f["ref"]}"]').nth(idx)
        if opt.evaluate("e => e.tagName") == "BUTTON":
            if opt.get_attribute("aria-pressed") != "true":
                opt.click()
        else:
            opt.check()
    elif f["tag"] == "select":
        if f.get("value") or el.evaluate(r"""e => [...e.selectedOptions].some(o =>
                o.value !== '' || (o.text.trim() && !/^(select|choose|please select|--)(?:\s|$|[.:-])/i.test(o.text.trim())))"""):
            raise ValueError("An answer is already selected. Review it on the site.")
        el.select_option(label=value)
    elif f["role"] == "combobox":
        if f.get("value") or el.get_attribute("aria-valuetext") or el.input_value() or el.evaluate("""e => !!e.closest('[class*="control"]')?.querySelector(
                '[class*="singleValue"], [class*="single-value"], [class*="multiValue"]')"""):
            raise ValueError("An answer is already selected. Review it on the site.")
        el.click(timeout=8000)
        if value.strip().lower() in ("yes", "no"):
            if not f.get("options"):
                el.fill(value)
                page.wait_for_timeout(1200)
            options = _options_locator(page, el)
            matches = [i for i, text in enumerate(options.all_inner_texts())
                       if text.strip().lower() == value.strip().lower()]
            if len(matches) != 1:
                raise NotInList("Select the exact screening answer manually.")
            options.nth(matches[0]).click(timeout=5000)
        elif f.get("options"):
            _click_option(page, el, value)
        else:
            # type-to-search: only click a matching suggestion; never press Enter (it can submit the form).
            # Order: your exact answer, then your own entry where the field allows adding one, then (a combined
            # major) its first part, then Other - except for a major, where "Other" says nothing about you.
            el.fill(value)
            page.wait_for_timeout(1200)
            suggestions = [o.strip() for o in _options_locator(page, el).all_inner_texts()]
            pick = _suggestion_for(value, suggestions)
            custom = None if pick else next((s for s in suggestions if CUSTOM_ENTRY.match(s)
                                             and value.strip().lower() in s.lower()), None)
            if custom:
                _click_option(page, el, custom)
                return None  # the field now holds your own text
            for part in ([] if pick or len(answers.parts(value)) < 2 else answers.parts(value)[:1]):
                el.fill(part)
                page.wait_for_timeout(1200)
                suggestions = [o.strip() for o in _options_locator(page, el).all_inner_texts()]
                pick = _suggestion_for(part, suggestions)
            for fallback in ([] if pick or key == "major" else ["Other", "Not Listed", "None"]):
                el.fill(fallback)
                page.wait_for_timeout(1200)
                suggestions = [o.strip() for o in _options_locator(page, el).all_inner_texts()]
                pick = answers.other_option([s.split("\n")[0] for s in suggestions])
                if pick:
                    break
            if not pick:
                el.fill("")
                raise NotInList(f"'{value}' is not in their list" + ("" if key == "major" else
                                                                       " and the form has no Other / Not listed option"))
            _click_option(page, el, pick)
            return pick
    else:
        expected = _field_text(f, value)
        if el.input_value():
            raise ValueError("An answer is already present. Review it on the site.")
        if el.evaluate("(e, text) => e.maxLength >= 0 && text.length > e.maxLength", expected):
            raise ValueError("Answer exceeds the field limit. Shorten it and review again.")
        el.fill(expected)
        if el.input_value() != expected:
            raise ValueError("The site changed the answer. Review it before submitting.")


def _field_text(f: dict, value: str) -> str:
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    return normalized if f["kind"] == "textarea" else re.sub(r"\s*\n\s*", " ", normalized)


def _propose(f: dict, job: dict, precise: bool, two_majors: bool = False, allow_ai: bool = False) -> dict:
    """What the agent wants to put in a field, and where that answer came from."""
    label = f["label"]
    if f["kind"] == "file":
        if f.get("resume_target"):
            return {"value": "resume", "source": "resume"}
        return {"value": "", "source": "file"}
    opts = f.get("options") or []
    route, certain = questions.decide(label, f["kind"], opts, allow_ai)
    if route in questions.YOURS:
        saved = answers.essay_answer(job["company"], label) or ""
        out = {"value": saved, "source": "essay" if route == "essay" or saved else "blank", "route": route,
               "answer_key": answers.essay_key(job["company"], label)}
        if route == "ask_user" and not saved:
            out["note"] = "Automa wasn't sure what this asks, so it left it for you."
        return out
    if re.fullmatch(r"(start|end) date\*?", label.strip(), re.I) and opts:
        # month/year dropdowns in an education block: school dates, not the internship start date
        part = "year" if any(re.fullmatch(r"(19|20)\d\d", o) for o in opts) else "month"
        label = (f"graduation {part}" if label.lower().startswith("end") else f"education start {part}")
    res = answers.resolve(label, opts, job["company"], precise, two_majors,
                          answers.grad_fit(job.get("description", "")), job.get("locations"))
    source = res["source"] if res["answer"] else "blank"
    if res["answer"] and not certain:
        source = "fuzzy"  # the review screen lists these under "Check these"
    return {"value": res["answer"] or "", "source": source, "route": route, "answer_key": res["key"],
            "confidence": res["confidence"], **({"note": res["note"]} if res.get("note") else {})}


def doubtful(f: dict, company: str, locations=None) -> bool:
    """A saved draft holds an answer that today's stricter reading of the question wouldn't give."""
    if not f.get("value") or f["kind"] == "file" or f.get("source") not in ("memory", "profile", "fuzzy") \
            or not answers.is_checked(f["label"]):
        return False
    return answers.resolve(f["label"], f.get("options") or [], company, locations=locations)["answer"] != f["value"]


def refill(f: dict, company: str, locations=None) -> bool:
    """Fill a blank draft field from answers saved since it was drafted. False: still nothing."""
    if f.get("repeated"):
        return False
    route, certain = questions.of_field(f)
    if route in questions.YOURS:
        val = answers.essay_answer(company, f["label"])
        res = {"answer": val, "source": "essay", "key": answers.essay_key(company, f["label"]), "confidence": 1}
    else:
        res = answers.resolve(f["label"], f.get("options") or [], company, locations=locations)
    if not res["answer"]:
        return False
    f.update(value=res["answer"], source=res["source"] if certain or route in questions.YOURS else "fuzzy",
             route=route, answer_key=res["key"], confidence=res["confidence"])
    f.pop("note", None)
    f.pop("essay", None)
    return True


def refresh_open_drafts() -> int:
    """Fill blanks in drafts awaiting review from answers given since they were drafted (no browser).
    Approval re-fills the form from these values, so nothing needs to be re-drafted."""
    updated = 0
    with db.conn() as c:
        rows = c.execute("SELECT a.job_id, j.company, j.locations FROM applications a JOIN jobs j ON j.id=a.job_id "
                         "WHERE a.status='needs_review'").fetchall()
    for r in rows:
        changed = False

        def fill(draft: dict) -> None:
            nonlocal changed
            repeated = answers.repeated_labels(draft.get("fields", []))
            for f in draft.get("fields", []):
                if answers.label_key(f["label"]) in repeated:
                    continue
                if f.get("value") or f.get("error") or f["kind"] == "file" or f["label"] == "(unlabeled)" \
                        or essay_flow.is_drafting(f):
                    continue
                changed = refill(f, r["company"], db.row(r)["locations"]) or changed
            if changed:
                draft["missing"] = essay_flow.count_missing(draft)
        db.update_draft(r["job_id"], fill, ("needs_review",))
        updated += changed
    return updated


def page_blocker(page) -> str:
    """Only inspect visible prompts on pages without a usable application form."""
    if _captcha(page):
        return "captcha"
    text = page.inner_text("body")[:4000]
    if re.search(r"session (?:has )?expired|sign in again", text, re.I):
        return "session"
    if VERIFY_CODE.search(text) or re.search(r"verify your (email|phone|identity)|one.time passcode", text, re.I):
        return "verification"
    if re.search(r"(sign in|log in|create an account) (to|before)|enter your password", text, re.I):
        return "login"
    return "manual"


def draft_reason(fields, captcha: bool, blocked: list) -> str:
    if captcha:
        return "captcha"
    missing = False
    for field in fields:
        if not field["required"]:
            continue
        if re.search(r"\bsignature\b|\bi certify\b|\bi attest\b", field["label"], re.I):
            return "consent"
        if not field["value"] or field.get("error"):
            if field["kind"] == "file" or re.search(r"\b(transcript|portfolio|video|attachment)\b", field["label"], re.I):
                return "documents"
            missing = True
    return "form" if blocked else "missing" if missing else "review"


def prepare_draft(job: dict, resume: dict) -> str:
    """Fill the form in a throwaway browser, never submit, and send the full draft to the phone."""
    ats = ats_of(job["url"])
    if ats not in ("greenhouse", "lever", "ashby"):
        task = _inbox("manual_step", job, f'Apply on the site: {job["company"]}',
               f'Complete this {ats.title()} application on the site. Your tailored resume is ready.',
               payload={"url": job["url"]})
        _set_status(job["id"], "manual")
        notify.send("Manual apply ready", f'{job["company"]} - {job["title"]}', {"tab": "inbox", "job_id": job["id"], "item_id": str(task)})
        return "manual"

    shot = str(config.SCREENSHOTS / f'{job["id"].replace(":", "_")}.png')
    resume_path = resume.get("pdf") or resume["docx"]
    with sync_playwright() as pw:
        browser, page, fields = _open_form(pw, job)
        if not any(f["kind"] != "file" for f in fields):  # never send you an empty draft
            reason = page_blocker(page)
            page.screenshot(path=shot, full_page=True)
            browser.close()
            task = _inbox("manual_step", job, f'Apply on the site: {job["company"]}',
                   "Open the application on the site to continue.",
                   payload={"url": job["url"], "finish_reason": reason})
            _set_status(job["id"], "manual", screenshot=shot)
            notify.send("Action needed", f'{job["company"]} - {job["title"]}', {"tab": "inbox", "job_id": job["id"], "item_id": str(task)})
            return "manual"
        keys = {answers.canonical_key(f["label"])[0] for f in fields}
        precise = "street" in keys
        two_majors = "major2" in keys  # a second-major field: one major in each
        draft, blocked = [], []
        repeated = answers.repeated_labels(fields)
        for f in sorted(fields, key=lambda x: x["kind"] == "file"):  # uploads last: some forms re-render
            if f["value"]:
                continue  # pre-filled by the site
            item = {"fkey": f["fkey"], "label": f["label"] or "(unlabeled)", "kind": f["kind"],
                    "options": f.get("options") or [], "required": bool(f["required"]), "help": f.get("help", ""),
                    **(dict(repeated=True, value="", source="blank", route="ask_user", confidence=0,
                            answer_key=None, note="Repeated question. Answer each occurrence separately.")
                       if f["kind"] != "file" and answers.label_key(f["label"]) in repeated else
                       _propose(f, job, precise, two_majors, allow_ai=True))}
            if item.get("route") == "essay" or item["kind"] == "textarea":
                item["limits"] = essay_flow.limits(item["label"], item["help"], f.get("maxlen", 0))
            if item["value"]:
                try:
                    picked = _fill(page, f, item["value"], resume_path, item.get("answer_key"))
                    if picked and picked != item["value"]:
                        item["note"] = f"'{item['value']}' isn't in their list, so '{picked}' was picked"
                        item["value"] = picked
                except NotInList as e:
                    page.keyboard.press("Escape")
                    if item["required"]:
                        item["error"] = str(e)[:200]
                        blocked.append(f'{item["label"][:60]}: {e}')
                    else:  # optional: leave it empty instead of blocking the application
                        item.update(value="", note=f"Left empty: {e}")
                except Exception as e:
                    page.keyboard.press("Escape")  # close any menu so it can't cover the next field
                    item["error"] = str(e)[:200]
            school = (profile.load().get("education", {}).get("school") or "\x00").lower()
            if OTHER_SCHOOL_ONLY.search(item["label"]) and school not in item["label"].lower():
                blocked.append(f'{item["label"][:60]}: only for students of that school')
            draft.append(item)
        page.screenshot(path=shot, full_page=True)
        captcha = _captcha(page)
        form_text = page.inner_text("body")[:60000]
        browser.close()

    ban = essay_flow.ai_ban([t for d in draft for t in (d["label"], d["help"], *d["options"])],
                            f'{form_text}\n{job.get("description", "")}')
    # Things that need you first: required + empty/failed, then essays, then guesses, then the sure ones.
    order = {"blank": 0, "essay": 1, "fuzzy": 2, "file": 3, "memory": 4, "resume": 5}
    draft.sort(key=lambda d: (bool(d["value"]) and not d.get("error") or not d["required"], order.get(d["source"], 6)))
    missing = essay_flow.count_missing({"fields": draft})
    payload = {"fields": draft, "resume": resume, "captcha": captcha, "missing": missing, "blocked": blocked, "ai_ban": ban}
    _set_status(job["id"], "needs_review", screenshot=shot, draft=json.dumps(payload), notes="")
    with db.conn() as c:
        c.execute("UPDATE inbox SET resolved=1 WHERE job_id=? AND kind='review_draft' AND resolved=0", (job["id"],))
    _inbox("review_draft", job, f'Review draft: {job["company"]}', job["title"],
           payload={"finish_reason": draft_reason(draft, captcha, blocked), "destination": "review"})
    return "needs_review"  # pipeline writes the essays, then calls announce()


def announce(job: dict) -> None:
    """The "Draft ready" alert, once the essays are written too."""
    with db.conn() as c:
        r = c.execute("SELECT a.draft, i.id FROM applications a LEFT JOIN inbox i ON i.job_id=a.job_id AND i.kind='review_draft' AND i.resolved=0 "
                      "WHERE a.job_id=? AND a.status='needs_review' "
                      "ORDER BY i.id DESC LIMIT 1", (job["id"],)).fetchone()
    if not r:
        return  # you already handled it
    task = r["id"] or _inbox("review_draft", job, f'Review draft: {job["company"]}', job["title"])
    d = json.loads(r["draft"] or "{}")
    from .assistance import draft_checklist
    with db.conn() as c:
        c.execute("UPDATE inbox SET payload=json_set(payload, '$.steps', json(?)) WHERE id=? AND resolved=0 "
                  "AND json_extract(payload, '$.steps') IS NULL", (json.dumps(draft_checklist(d)), task))
    blocked, missing = d.get("blocked", []), d.get("missing", 0)
    essays = [f["essay"]["status"] for f in d.get("fields", []) if f.get("essay")]
    ready, ask = essays.count("ready"), essays.count("needs_details")
    todo = [t for t in (f"{missing} field(s) need you" if missing else "", f"{ready} essay(s) to check" if ready else "",
                        f"{ask} essay(s) need a detail from you" if ask else "",
                        "the form says not to use AI" if d.get("ai_ban") else "") if t]
    msg = ("Review the application requirements" if blocked else
           ", ".join(todo) or "everything filled, check and approve")
    notify.send(f'Draft ready: {job["company"]}', f'{job["title"]}: {msg}.', {"tab": "inbox", "job_id": job["id"], "item_id": str(task)})


def _selection(page, field):
    """Snapshot selected options locally so dependent fields cannot silently change them."""
    ref = field["ref"]
    if field["kind"] == "choice":
        return page.locator(f'[data-automa-opt="{ref}"]').evaluate_all("""els => els.flatMap((e,i) =>
            e.checked || e.matches('[aria-pressed=true],[aria-checked=true],[aria-selected=true]')
                ? [[i, e.value, e.innerText]] : [])""")
    if field.get("tag") == "select":
        return page.locator(f'[data-automa="{ref}"]').evaluate_all("""els => els.flatMap(e =>
            [...e.selectedOptions].map(o => [o.value, o.text]))""")
    return None


def submit_final(job: dict, values: dict, resume_path: str) -> str:
    """Re-open the form, fill exactly the values you approved, and submit. Runs only after your approval."""
    shot = str(config.SCREENSHOTS / f'{job["id"].replace(":", "_")}.png')
    problems = []
    unresolved = {}

    def flag(field, kind="failed"):
        unresolved[field["fkey"]] = {"kind": "documents" if field["kind"] == "file" else kind,
                                      "label": field["label"][:140] or "Unlabelled field"}

    with sync_playwright() as pw:
        browser, page, fields = _open_form(pw, job)
        if not values or not any(f["kind"] != "file" for f in fields):
            problems.append("the form didn't load or the draft was empty, nothing was sent")
        protected = [(f, _selection(page, f)) for f in fields if f.get("value")
                     and (f["kind"] == "choice" or f.get("tag") == "select")]
        for f in sorted(fields, key=lambda x: x["kind"] == "file"):
            v = values.get(f["fkey"], "")
            if not v:
                if f["required"] and not f["value"]:
                    flag(f, "selection" if f.get("options") else "missing")
                    problems.append(f'{f["label"]}: empty')
                continue
            try:
                _fill(page, f, v, resume_path)
                if f["kind"] == "choice" or f.get("tag") == "select":
                    selection = _selection(page, f)
                    expected = (len(selection) == 1 and
                                (selection[0][0] == f["options"].index(v) if f["kind"] == "choice"
                                 else selection[0][1].strip() == v))
                    if not expected:
                        raise ValueError("The site did not retain the approved selection.")
                    protected.append((f, selection))
            except Exception as e:
                page.keyboard.press("Escape")
                flag(f)
                problems.append(f'{f["label"]}: {e}'[:200])
        if page.locator('input[type=file]:required:not(:disabled), input[type=file][aria-required=true]:not(:disabled)').evaluate_all(
                "els => els.some(el => !el.files.length)") is True:
            if not any(i["kind"] == "documents" for i in unresolved.values()):
                unresolved[None] = {"kind": "documents", "label": "Required upload"}
            problems.append("Required upload is empty. Attach it on the live form.")
        current_keys = {f["fkey"] for f in fields}
        if any(v and key not in current_keys for key, v in values.items()):
            problems.append("An approved field is no longer on this form. Review the application again.")
        # Trigger the last field's blur/change handlers before checking, not during the submit click.
        # Give debounced input handlers a chance to finish, then check every approved text field.
        if page.evaluate("""() => {
            const el = document.activeElement;
            if (!el || !el.matches('input, textarea, [contenteditable=true]')) return false;
            el.blur();
            return true;
        }"""):
            page.wait_for_timeout(350)
        for f, before in protected:
            if not before or _selection(page, f) != before:
                flag(f, "selection")
                problems.append(f'{f["label"]}: selection changed. Review it on the site.')
        for f in fields:
            v = values.get(f["fkey"])
            if not v or f["kind"] not in ("textarea", "text") or f.get("role") == "combobox":
                continue
            element = page.locator(f'[data-automa="{f["ref"]}"]')
            if element.count() != 1 or element.input_value() != _field_text(f, v):
                flag(f)
                problems.append(f'{f["label"]}: answer changed or is no longer present')
        if _captcha(page):
            problems.append("CAPTCHA on the page - open the link and finish this one on the site")
        if problems:
            page.screenshot(path=shot, full_page=True)
            browser.close()
            _set_status(job["id"], "needs_review", notes="; ".join(problems)[:1000], screenshot=shot)
            captcha = any("CAPTCHA" in x for x in problems)
            issues = list(unresolved.values())
            if captcha:
                issues.append({"kind": "captcha", "label": "Check site verification"})
            if not issues:
                issues.append({"kind": "manual", "label": "Review the changed application form"})
            task = _inbox("review_draft", job, f'Fix before submit: {job["company"]}', "; ".join(problems)[:500],
                   payload={"finish_reason": "captcha" if captcha else "form",
                            "steps": {"draft": {"total": 0, "complete": 0, "issues": issues}}})
            notify.send("Couldn't submit yet", f'{job["company"]}: {len(issues)} items to review', {"tab": "inbox", "job_id": job["id"], "item_id": str(task)}, urgent=True)
            return "needs_review"
        submit = page.locator(SUBMIT_BUTTON).first
        prior_success = SUCCESS.search(page.inner_text("body"))
        clicked_at = time.time()
        submit.click()
        text = ""
        for _ in range(10):  # confirmation pages can take a while
            page.wait_for_timeout(2000)
            text = page.inner_text("body")
            if SUCCESS.search(text) or VERIFY_CODE.search(text) or _captcha(page):
                break
        if VERIFY_CODE.search(text) and not SUCCESS.search(text):
            code = enter_email_code(page, job["company"], clicked_at)
            log.info("%s: emailed code %s", job["company"], "entered" if code else "not found")
            for _ in range(10 if code else 0):
                page.wait_for_timeout(2000)
                text = page.inner_text("body")
                if SUCCESS.search(text) or _captcha(page):
                    break
        challenged = _captcha(page)  # invisible reCAPTCHA can pop up only on Submit
        form_still_there = submit.count() > 0 and submit.is_visible()
        site_errors = [e.strip() for e in page.locator(FORM_ERRORS).all_inner_texts() if e.strip()][:3]
        page.screenshot(path=shot, full_page=True)
        browser.close()
    if SUCCESS.search(text) and not (prior_success or challenged or site_errors or VERIFY_CODE.search(text)):
        _set_status(job["id"], "submitted", screenshot=shot, notes="")
        notify.send("Submitted", f'{job["company"]} - {job["title"]}', {"tab": "tracker"})
        return "submitted"
    if challenged or VERIFY_CODE.search(text) or form_still_there:
        note = ("The site showed a CAPTCHA on Submit, so it was NOT sent." if challenged else
                ("The site emailed you a verification code and it didn't arrive in Gmail within 3 minutes "
                 "(or wasn't accepted), so it was NOT sent." if mail.enabled() else
                 "The site emailed you a verification code (Gmail sync is off), so it was NOT sent.")
                if VERIFY_CODE.search(text) else
                ("The site rejected it, NOT sent: " + " | ".join(site_errors)[:300] + "." if site_errors else
                 "The form was still on the page after Submit (most likely a CAPTCHA that couldn't be seen), "
                 "so it was NOT sent."))
        note += " Open the form, then tap Fill. Review the form before submitting."
        _set_status(job["id"], "needs_review", notes=note, screenshot=shot)
        reason = "captcha" if challenged else "verification" if VERIFY_CODE.search(text) else "form"
        label = {"captcha": "CAPTCHA", "verification": "Verification code", "form": "Form needs attention"}[reason]
        task = _inbox("review_draft", job, f'Fix before submit: {job["company"]}', note, payload={"finish_reason": reason})
        notify.send(f"{label} - not sent", f'{job["company"]} - {job["title"]}\nAction Center',
                    {"tab": "inbox", "job_id": job["id"], "item_id": str(task)}, urgent=True)
        return "needs_review"
    # No receipt. Keep this out of both the retry queue and submitted totals.
    note = "Submission unconfirmed. Check your email or the employer portal before trying again."
    _set_status(job["id"], "unconfirmed", screenshot=shot, notes=note)
    task = _inbox("followup", job, "Check submission", "Check your email or the employer portal before trying again. Do not resubmit.",
           payload={"finish_reason": "confirmation"})
    notify.send("Check submission", f'{job["company"]} - {job["title"]}', {"tab": "inbox", "job_id": job["id"], "item_id": str(task)}, urgent=True)
    return "unconfirmed"
