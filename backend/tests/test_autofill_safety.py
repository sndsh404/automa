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
