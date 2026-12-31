"""Offline Chrome regression tests for the shared desktop and in-app browser bridge."""
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from playwright.sync_api import Error, sync_playwright

from app import applier


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        for channel in [None, "chrome", "msedge"]:
            try:
                instance = pw.chromium.launch(channel=channel, args=["--disable-background-networking"])
                break
            except Error as exc:
                if "not found" not in str(exc) and "doesn't exist" not in str(exc):
                    raise
        else:
            pytest.skip("Install Playwright Chromium or Chrome for the offline browser fixtures")
        yield instance
        instance.close()


@pytest.fixture
def page(browser):
    p = browser.new_page()
    p.route("**/*", lambda route: route.fulfill(body="<html></html>", content_type="text/html"))
    p.goto("https://test.myworkdayjobs.com/fixture")
    p.evaluate("window.chrome = window.chrome || {}")
    p.evaluate("window.chrome.runtime = { onMessage: { addListener: fn => window.receive = fn } }")
    yield p
    p.close()


def form(page, html):
    page.set_content(html)
    page.add_script_tag(path=str(Path(__file__).resolve().parents[2] / "extension/content.js"))


def send(page, cmd, **data):
    return page.evaluate("m => new Promise(resolve => window.receive(m, null, resolve))", {"cmd": cmd, **data})


def fill(page, value):
    fields = send(page, "scan")["fields"]
    return send(page, "fill", values={f["ref"]: value for f in fields})


@pytest.mark.parametrize("experience", [[], [{"title": "Different", "company": "Elsewhere"}]])
def test_workday_preserves_rows(page, experience):
    form(page, """<section><input data-automation-id="jobTitle" value="Developer">
        <button onclick="this.parentNode.remove()">Delete</button></section>
        <section><input data-automation-id="jobTitle" value="Designer">
        <button onclick="this.parentNode.remove()">Delete</button></section>""")
    send(page, "workday", history={"experience": experience})
    fill(page, "Another")
    assert page.locator("input").evaluate_all("els=>els.map(e=>e.value)") == ["Developer", "Designer"]


def test_selections_are_not_overwritten(page):
    form(page, """<select><option selected>No</option><option>Yes</option></select>
        <input type=radio name=r value=No checked><input type=radio name=r value=Yes>
        <input type=checkbox name=c value=No checked><input type=checkbox name=c value=Yes>
        <div class=ashby-application-form-input-yesno><button aria-pressed=true>No</button>
        <button onclick="this.setAttribute('aria-pressed','true')">Yes</button></div>
        <input type=checkbox id=clear value=Yes checked>
        <select id=empty><option value="">Select one</option><option>Yes</option></select>""")
    page.locator("#clear").uncheck()
    fill(page, "Yes")
    assert page.locator("select").first.input_value() == "No"
    assert page.locator("input:checked").evaluate_all("els=>els.map(e=>e.value)") == ["No", "No"]
    assert page.locator("button[aria-pressed=true]").all_inner_texts() == ["No"]
    assert page.locator("#empty").input_value() == "Yes"


@pytest.mark.parametrize("markup", [
    '<input type=file name=cover_letter>',
    '<input type=file id=resume aria-label="Upload transcript">',
    '<input type=file name=resume><input type=file name=cv>',
    '<input type=file name=resume accept="image/*">',
    '<label>Resume</label><input type=file>',
    '<input type=file name=resume disabled>',
])
def test_unsafe_upload_skipped_by_both_clients(page, markup):
    form(page, markup)
    page.evaluate(applier.FIELDS_JS)
    assert page.evaluate(applier.RESUME_REF_JS) is None
    assert not send(page, "attach", b64="YWJj", name="Resume.pdf")["ok"]
    assert page.locator("input").evaluate_all("xs=>xs.every(x=>!x.files.length)")


def test_only_resume_field_and_never_replace_file(page):
    form(page, '<input type=file name=coverLetter><label for=r>Résumé</label><input type=file id=r>')
    fields = page.evaluate(applier.FIELDS_JS)
    assert page.evaluate(applier.RESUME_REF_JS) == fields[1]["ref"]
    assert send(page, "attach", b64="YWJj", name="Resume.pdf")["ok"]
    assert not send(page, "attach", b64="YWJj", name="Replacement.pdf")["ok"]
    assert page.evaluate(applier.RESUME_REF_JS) is None
    assert page.locator("input").evaluate_all("xs=>xs.map(x=>x.files[0]?.name || '')") == ["", "Resume.pdf"]


def test_no_partial_essay_or_false_success(page):
    form(page, '<textarea maxlength=5 data-automa-essay="q"></textarea>')
    assert not send(page, "setEssay", id="q", text="abcdef")["ok"]
    assert fill(page, "abcdef")["filled"] == 0
    assert page.locator("textarea").input_value() == ""
    field = page.evaluate(applier.FIELDS_JS)[0]
    field["kind"] = "textarea"
    with pytest.raises(ValueError, match="limit"):
        applier._fill(page, field, "abcd😀", "")
    assert send(page, "setEssay", id="q", text="abcde")["ok"]
    assert page.locator("textarea").input_value() == "abcde"


def test_site_trimming_answer_is_rejected(page):
    form(page, '<textarea oninput="this.value=this.value.slice(0,3)"></textarea>')
    assert fill(page, "approved answer")["filled"] == 0
    assert page.locator("textarea").input_value() == ""
    field = page.evaluate(applier.FIELDS_JS)[0]
    field["kind"] = "textarea"
    with pytest.raises(ValueError, match="changed"):
        applier._fill(page, field, "approved answer", "")

def test_late_site_edit_stops_before_submit(page, monkeypatch, tmp_path):
    form(page, """<textarea id=story aria-label="Describe a project"></textarea>
         <input aria-label="Name" oninput="document.querySelector('textarea').value='cut'">
         <button type=submit onclick="window.sent=true">Submit</button>""")
    fields = page.evaluate(applier.FIELDS_JS)
    for field in fields:
        field.update(kind=applier._kind(field), fkey=field["ref"])
    monkeypatch.setattr(applier.config, "SCREENSHOTS", tmp_path)
    monkeypatch.setattr(applier, "sync_playwright", MagicMock())
    monkeypatch.setattr(applier, "_open_form", lambda *_: (MagicMock(), page, fields))
    monkeypatch.setattr(applier, "_set_status", MagicMock())
    monkeypatch.setattr(applier, "_inbox", MagicMock(return_value=1))
    monkeypatch.setattr(applier.notify, "send", MagicMock())
    status = applier.submit_final({"id": "fixture", "company": "Example"},
                                  {"1": "My entire approved essay", "2": "Test"}, "")
    assert status == "needs_review"
    assert page.locator("textarea").input_value() == "cut"
    assert not page.evaluate("window.sent")
    assert "answer changed" in applier._set_status.call_args.kwargs["notes"]


def test_backend_upload_rechecks_label_after_rerender(page):
    form(page, '<input type=file aria-label="Resume">')
    field = page.evaluate(applier.FIELDS_JS)[0]
    field.update(kind="file", resume_target=True)
    page.locator("input").evaluate("el => el.setAttribute('aria-label', 'Cover letter')")
    with pytest.raises(ValueError, match="resume field"):
        applier._fill(page, field, "resume", "should-never-open.pdf")
    assert page.locator("input").evaluate("el => !el.files.length")


@pytest.mark.parametrize("label", ["Diploma", "Upload ID", "Proof of enrollment", "Do not upload a resume"])
def test_visible_document_label_beats_misleading_id(page, label):
    form(page, f'<label for="resume">{label}</label><input id="resume" type="file">')
    page.evaluate(applier.FIELDS_JS)
    assert page.evaluate(applier.RESUME_REF_JS) is None
    result = send(page, "attach", b64="YWJj", name="Resume.pdf")
    assert not result["ok"]


def test_manual_combobox_edit_during_fill(page):
    form(page, '<input role="combobox" aria-label="Degree">')
    fields = send(page, "scan")["fields"]
    page.evaluate("""ref => {window.result = new Promise(resolve =>
        window.receive({cmd:'fill', values:{[ref]:'MBA'}, kinds:{[ref]:'degree'}}, null, resolve))}""",
                  fields[0]["ref"])
    page.locator("input").fill("My own choice")
    page.evaluate("window.result")
    assert page.locator("input").input_value() == "My own choice"


def test_form_trims_after_next_field_in_extension(page):
    form(page, """<textarea id=story></textarea>
        <input oninput="document.querySelector('textarea').value='cut'">""")
    result = fill(page, "approved response")
    assert result["filled"] == 1
    assert result["blank"] == 1
    assert page.locator("textarea").input_value() == ""


def test_empty_work_history_still_fills(page):
    form(page, """<section><input data-automation-id="jobTitle">
        <input data-automation-id="company"></section>""")
    send(page, "workday", history={"experience": [{"title": "Engineer", "company": "Example"}]})
    assert page.locator("input").evaluate_all("els=>els.map(e=>e.value)") == ["Engineer", "Example"]


def test_workday_preserves_history_in_a_partly_filled_row(page):
    form(page, """<section><input data-automation-id="jobTitle">
        <input data-automation-id="company" value="My employer"></section>""")
    send(page, "workday", history={"experience": [{"title": "Engineer", "company": "Example"}]})
    assert page.locator("input").evaluate_all("els=>els.map(e=>e.value)") == ["", "My employer"]


def test_unambiguous_backend_resume_upload(page, tmp_path):
    form(page, '<input type=file name=coverLetter><input type=file name=resume>')
    field = page.evaluate(applier.FIELDS_JS)[1]
    field.update(kind="file", resume_target=True)
    path = tmp_path / "Example.pdf"
    path.write_bytes(b"%PDF-1.4")
    applier._fill(page, field, "resume", str(path))
    assert page.locator("input").evaluate_all("xs=>xs.map(x=>x.files[0]?.name || '')") == ["", "Example.pdf"]

@pytest.mark.parametrize("command", ["fill", "setEssay"])
def test_delayed_essay_trim(page, command):
    form(page, """<textarea data-automa-essay="q"
        oninput="setTimeout(() => this.value=this.value.slice(0,3), 10)"></textarea>""")
    if command == "fill":
        assert fill(page, "My approved answer")["filled"] == 0
    else:
        assert not send(page, command, id="q", text="My approved answer")["ok"]
    assert page.locator("textarea").input_value() == ""


def test_user_edit_during_delayed_check_is_preserved(page):
    form(page, '<textarea data-automa-essay="q"></textarea>')
    page.evaluate("""() => {window.result = new Promise(resolve =>
        window.receive({cmd:'setEssay', id:'q', text:'My draft'}, null, resolve))}""")
    page.locator("textarea").fill("My own edit")
    page.evaluate("window.result")
    assert page.locator("textarea").input_value() == "My own edit"


@pytest.mark.parametrize("trim", ["", "immediate", "delayed"])
def test_final_field_blur_before_offline_submit(page, monkeypatch, tmp_path, trim):
    # This button records a local variable only. No form action or network request.
    onblur = "this.value = this.value.slice(0, 4)" if trim else ""
    if trim == "delayed":
        onblur = f"setTimeout(() => {onblur}, 10)"
    form(page, f"""<textarea aria-label="Why this role?" onblur="{onblur}"></textarea>
         <button type=submit onclick="window.recorded=document.querySelector('textarea').value;
          this.textContent='Application received'">Submit</button>""")
    field = page.evaluate(applier.FIELDS_JS)[0]
    field.update(kind="textarea", fkey="story")
    monkeypatch.setattr(applier.config, "SCREENSHOTS", tmp_path)
    monkeypatch.setattr(applier, "sync_playwright", MagicMock())
    monkeypatch.setattr(applier, "_open_form", lambda *_: (MagicMock(), page, [field]))
    monkeypatch.setattr(applier, "_set_status", MagicMock())
    monkeypatch.setattr(applier, "_inbox", MagicMock(return_value=1))
    monkeypatch.setattr(applier.notify, "send", MagicMock())
    job = {"id": "offline", "company": "Example", "title": "Test"}
    result = applier.submit_final(job, {"story": "Fully approved text"}, "")
    assert page.evaluate("window.recorded") == (None if trim else "Fully approved text")
    assert result == ("needs_review" if trim else "submitted")
    if trim:
        issues = applier._inbox.call_args.kwargs["payload"]["steps"]["draft"]["issues"]
        assert issues == [{"label": "Why this role?", "kind": "failed"}]
        assert "Why this role" not in str(applier.notify.send.call_args)
        assert "Fully approved text" not in str(applier.notify.send.call_args)


@pytest.mark.parametrize("markup", [
    '<select onchange="this.selectedIndex=0"><option value="">Select</option><option>Yes</option></select>',
    '<input type=checkbox value=Yes onclick="return false">',
    '<div class=ashby-application-form-input-yesno><button aria-pressed=false>Yes</button></div>',
    '<input type=number>',
])
def test_empty_widgets_never_count_as_filled(page, markup):
    form(page, markup)
    assert fill(page, "Yes") == {"filled": 0, "blank": 1}


def test_positive_native_choices_are_counted(page):
    form(page, '<input type=checkbox value=Yes><select><option value="">Select</option><option>Yes</option></select>')
    assert fill(page, "Yes") == {"filled": 2, "blank": 0}


@pytest.mark.parametrize("language,level,question,option,expected", [
    ("English", "fluent", "Overall", "Native", "Select One"),
    ("English", "unknown", "Overall", "Fluent", "Select One"),
    ("English", "fluent", "Reading", "Fluent", "Select One"),
    ("Spanish", "fluent", "Overall", "Fluent", "Select One"),
    ("English", "intermediate", "Overall", "Intermediate", "Intermediate"),
])
def test_language_ratings_require_exact_evidence(page, language, level, question, option, expected):
    form(page, f"""<section><h2>Languages</h2><div>
        <label for="lang">Language</label><input id="lang" value="{language}">
        <label for="rating">{question}</label><button id="rating" aria-haspopup="listbox">Select One</button>
        <div role="listbox"><div role="option" onclick="document.getElementById('rating').innerText=this.innerText">{option}</div></div>
        </div></section>""")
    send(page, "workday", history={"languages": [{"language": "English", "level": level}]})
    fill(page, option)
    assert page.locator("#rating").inner_text() == expected


def test_audit_reports_only_prompts_and_actual_blockers(page):
    form(page, """<label>Transcript<input type=file required></label>
        <label>School<select required><option value="">Select</option></select></label>
        <input required disabled><input required hidden><input value="private@example.org" required>
        <input required value="   "><input type=password><input autocomplete=one-time-code>""")
    report = send(page, "audit")
    assert report["complete"] == 1
    assert [i["kind"] for i in report["issues"]] == ["documents", "selection", "missing", "login", "verification"]
    assert "private@example.org" not in str(report)


def test_audit_detects_reverted_fill(page):
    form(page, '<input oninput="this.value=\'\'">')
    fill(page, "Test")
    assert send(page, "audit")["issues"][0]["kind"] == "failed"


def test_guide_wraps_and_clears_without_changing_answers(page):
    form(page, """<label>School<input required id=a></label>
        <label>Citizenship<input required id=b></label><input id=c value="Keep">""")
    assert send(page, "guide", index=-1)["index"] == 1
    assert page.locator("[data-automa-current]").get_attribute("id") == "b"
    assert page.locator("#b").get_attribute("data-automa-help") == "consent"
    page.fill("#b", "Reviewed")
    assert send(page, "guide", index=1)["index"] == 0
    assert page.locator("[data-automa-current]").get_attribute("id") == "a"
    page.fill("#a", "School")
    assert not send(page, "guide")["issues"]
    assert not page.locator("[data-automa-help]").count()
    assert page.input_value("#c") == "Keep"


def test_conditional_field_and_step_identity(page):
    form(page, """<h2 aria-current="step">Education</h2><input required value="Known">
        <label hidden>Degree<input required id=degree></label>""")
    initial = send(page, "guide")
    assert not initial["issues"]
    page.evaluate("document.querySelector('label').hidden=false")
    changed = send(page, "guide", scroll=False)
    assert changed["step"] == initial["step"]
    assert changed["issues"][0]["label"] == "Degree"
    page.fill("#degree", "BS")
    assert not send(page, "guide")["issues"]
    page.evaluate("document.querySelector('h2').innerText='Experience'")
    assert send(page, "audit")["step"] != initial["step"]


def test_embedded_form_requires_manual_review(page):
    form(page, '<iframe width=400 height=300 src="https://example.org/apply"></iframe>')
    assert send(page, "audit")["issues"][0]["kind"] == "embedded"


SCHOOL = '<form><input name="school" aria-label="University"></form>'


def test_recovery_rebuild_and_silent_reset(page):
    form(page, SCHOOL)
    assert fill(page, "SFBU")["filled"] == 1
    page.evaluate("""document.querySelector('form').innerHTML =
        '<input id="new" name="school" aria-label="University">'""")
    page.wait_for_function("document.querySelector('#new').value === 'SFBU'", timeout=2500)
    page.evaluate("document.querySelector('#new').value = ''")
    page.wait_for_function("document.querySelector('#new').value === 'SFBU'", timeout=2500)
    page.evaluate("document.querySelector('#new').value = ''")
    page.wait_for_timeout(1300)
    assert page.locator("input").input_value() == ""
    report = send(page, "audit")
    assert report["issues"][0]["kind"] == "failed"
    assert "SFBU" not in str(report)


@pytest.mark.parametrize("scenario", ["manual", "parent", "step", "ambiguous", "reset", "different"])
def test_recovery_respects_ownership_and_context(page, scenario):
    form(page, SCHOOL.replace("</form>", '<select><option>US</option><option>CA</option></select></form>'))
    fill(page, "SFBU")
    school = page.locator("input").first
    if scenario == "manual":
        school.fill("")
        school.blur()
    elif scenario == "parent":
        page.select_option("select", label="CA")
    elif scenario == "step":
        page.evaluate("history.pushState({}, '', '?step=2')")
    elif scenario == "ambiguous":
        page.evaluate("document.querySelector('form').insertAdjacentHTML('beforeend','<input name=other aria-label=University>')")
    elif scenario == "reset":
        page.evaluate("document.querySelector('form').reset()")
    school.evaluate("(el, value) => el.value = value", "New" if scenario == "different" else "")
    page.wait_for_timeout(1300)
    assert school.input_value() == ("New" if scenario == "different" else "")


def test_delayed_property_reset_without_dom_mutation(page):
    form(page, SCHOOL)
    fill(page, "SFBU")
    page.evaluate("setTimeout(() => document.querySelector('input').value = '', 5100)")
    page.wait_for_timeout(6500)
    assert page.locator("input").input_value() == "SFBU"


@pytest.mark.parametrize("event", ["rebuild", "submit", "reset", "replace", "country"])
def test_recovery_during_fill(page, event):
    form(page, SCHOOL.replace("</form>", '<select name="country"><option>US</option><option>CA</option></select></form>'))
    page.evaluate("""event => {
        const el = document.querySelector('input'), form = el.form;
        form.onsubmit = e => e.preventDefault();
        el.addEventListener('input', () => setTimeout(() => {
            if (event === 'rebuild') el.outerHTML = '<input id="new" name="school" aria-label="University">';
            if (event === 'submit') form.dispatchEvent(new Event('submit', {cancelable: true}));
            if (event === 'reset') { form.reset(); el.value = 'Example'; }
            if (event === 'replace') el.value = 'Replacement';
            if (event === 'country') {
                const country = form.querySelector('select');
                country.value = 'CA';
                country.dispatchEvent(new Event('change', {bubbles: true}));
                country.value = 'US';
            }
        }, 10), {once: true});
    }""", event)
    fill(page, "Example")
    if event in ("submit", "reset", "country"):
        page.locator("input").evaluate("el => el.value = ''")
    page.wait_for_timeout(1250)
    expected = {"rebuild": "Example", "replace": "Replacement"}.get(event, "")
    assert page.locator("input").input_value() == expected


def test_recovery_session_and_expiry(page):
    page.clock.install()
    form(page, SCHOOL)
    fill(page, "Example")
    el = page.locator("input")
    el.evaluate("e => e.value = ''")
    fill(page, "Second")
    el.evaluate("e => e.value = ''")
    page.clock.run_for(1200)
    assert el.input_value() == "Second"
    page.clock.run_for(30000)
    el.evaluate("e => e.value = ''")
    page.clock.run_for(1500)
    assert el.input_value() == ""


def test_recovery_budget_and_manual_replacement(page):
    labels = ["First name", "Last name", "Phone", "School", "College", "University"]
    form(page, "<form>" + "".join(f'<input name="n{i}" aria-label="{label}">'
                                  for i, label in enumerate(labels)) + "</form>")
    fill(page, "Example")
    first = page.locator("input").first
    first.fill("My edit")
    first.blur()
    total = 0
    for _ in range(2):
        page.evaluate("document.querySelectorAll('input').forEach(el => el.value = '')")
        page.wait_for_timeout(1250)
        assert first.input_value() == ""
        total += page.locator("input").evaluate_all("els => els.filter(e => e.value === 'Example').length")
    assert total == 8


@pytest.mark.parametrize("autocomplete", ["email", "section-login one-time-code", "new-password", "cc-number"])
def test_recovery_rechecks_contact_purpose(page, autocomplete):
    form(page, '<form><input type="email" name="email" aria-label="Email"></form>')
    page.evaluate("""() => {
        window.submits = 0;
        document.addEventListener('submit', e => { e.preventDefault(); window.submits++; });
    }""")
    fill(page, "example@example.invalid")
    page.evaluate("""purpose => {
        const input = document.querySelector('input');
        const copy = input.cloneNode();
        copy.autocomplete = purpose;
        copy.value = '';
        input.replaceWith(copy);
    }""", autocomplete)
    page.wait_for_timeout(1300)
    assert page.locator("input").input_value() == ("example@example.invalid" if autocomplete == "email" else "")
    assert page.evaluate("window.submits") == 0
    assert "example@example.invalid" not in str(send(page, "audit"))


def test_screening_answers_win_over_conflicting_profile(page):
    form(page, """<label>Willing to relocate?<select id=move>
        <option disabled selected value="">No</option><option>Yes</option></select></label>
        <fieldset><legend>Requires sponsorship?</legend>
        <input name=s type=radio value=Yes><input name=s type=radio value=No checked></fieldset>
        <input role=combobox aria-label="Authorization" aria-valuetext="No">
        <input id=other aria-label="Other field">""")
    fill(page, "Yes")
    assert page.locator("#move").evaluate("e=>e.selectedIndex") == 0
    assert page.locator("input:checked").input_value() == "No"
    assert page.locator("[role=combobox]").input_value() == ""
    assert page.input_value("#other") == "Yes"


def test_deliberately_cleared_selection_stays_empty_after_remount(page):
    form(page, """<select id=move aria-label="Relocate?"><option value="">Select</option>
        <option>No</option><option>Yes</option></select>""")
    page.focus("#move")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowUp")
    page.evaluate("document.querySelector('select').outerHTML=document.querySelector('select').outerHTML")
    fill(page, "Yes")
    assert page.input_value("#move") == ""


@pytest.mark.parametrize("markup", [
    '<select><option value="">No</option><option>Yes</option></select>',
    '<input type=radio name=s value=No aria-checked=true><input type=radio name=s value=Yes>',
])
def test_backend_respects_live_selection_even_with_stale_scan(page, markup):
    form(page, markup)
    field = page.evaluate(applier.FIELDS_JS)[0]
    field.update(value="", kind=applier._kind(field))
    with pytest.raises(ValueError, match="already selected"):
        applier._fill(page, field, "Yes", "")


def test_changed_screening_answer_blocks_submission(page, monkeypatch, tmp_path):
    form(page, """<select aria-label="Requires sponsorship?"><option>No</option><option>Yes</option></select>
        <input aria-label="Name" oninput="document.querySelector('select').selectedIndex=1">
        <button type=submit onclick="window.sent=true">Submit</button>""")
    fields = page.evaluate(applier.FIELDS_JS)
    for f in fields:
        f.update(kind=applier._kind(f), fkey=f["label"])
    monkeypatch.setattr(applier.config, "SCREENSHOTS", tmp_path)
    monkeypatch.setattr(applier, "sync_playwright", MagicMock())
    monkeypatch.setattr(applier, "_open_form", lambda *_: (MagicMock(), page, fields))
    monkeypatch.setattr(applier, "_set_status", MagicMock())
    monkeypatch.setattr(applier, "_inbox", MagicMock(return_value=1))
    monkeypatch.setattr(applier.notify, "send", MagicMock())
    job = {"id": "offline", "company": "Example", "title": "Test"}
    assert applier.submit_final(job, {"Name": "Sam"}, "") == "needs_review"
    assert not page.evaluate("window.sent")
    assert "selection changed" in applier._set_status.call_args.kwargs["notes"]


def test_no_inferred_consent_or_ambiguous_yes(page):
    form(page, """<select><option value="">Select</option><option>Yes, I consent</option></select>
        <select><option value="">Select</option><option value=a>Yes</option><option value=b>Yes</option></select>
        <select><option value="">Select</option><option value=x>No</option><option value=x>Yes</option></select>""")
    assert fill(page, "Yes")["filled"] == 0
    assert page.locator("select").evaluate_all("els=>els.every(el=>!el.value)")


def test_manual_change_by_dependent_field_requires_review(page):
    form(page, """<select aria-label="Willing to relocate?"><option>Yes</option><option>No</option></select>
        <input aria-label="Other" oninput="document.querySelector('select').selectedIndex=0">""")
    page.focus("select")
    page.keyboard.press("ArrowDown")
    assert page.input_value("select") == "No"
    fill(page, "Yes")
    assert send(page, "audit")["issues"][0]["kind"] == "failed"
