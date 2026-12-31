"""No employer traffic. The route serves only in-memory documents."""
import pytest
from playwright.sync_api import sync_playwright

from acceptance.run import check, launch

TARGET = {"platform": "Greenhouse", "url": "https://job-boards.greenhouse.io/fixture"}
FORM = """<form action="/never" method="post">
<label>First name<input name="first" required></label>
<label>Requires sponsorship?<select name="visa"><option value="">Select</option>
<option>No</option><option>Yes</option></select></label>
<fieldset><legend>Willing to relocate?</legend>
<input type="radio" name="move" value="No"><input type="radio" name="move" value="Yes"></fieldset>
<label>Transcript<input type="file" required></label></form>"""


@pytest.fixture(scope="module")
def chromium():
    with sync_playwright() as pw:
        browser = launch(pw)
        yield browser
        browser.close()


def test_runner_pass(chromium, tmp_path):
    image = tmp_path / "proof.png"
    result = check(chromium, TARGET, image, FORM)
    assert result["status"] == "PASS", result
    assert result["protected"] == 2 and result["uploads"] == 1
    assert image.is_file()


@pytest.mark.parametrize("action, reason", [
    ("this.form.submit()", "submit attempted"),
    ("this.form.requestSubmit()", "submit attempted"),
    ("this.form.visa.value='Yes'", "screening answer changed"),
])
def test_runner_failure(chromium, action, reason):
    result = check(chromium, TARGET, fixture=FORM.replace('name="first"', f'name="first" oninput="{action}"'))
    assert result["status"] == "FAIL" and reason in result["reason"], result


def test_runner_blocked(chromium):
    assert check(chromium, TARGET, fixture='<input type="password">')["status"] == "BLOCKED"


def test_scope(chromium):
    with pytest.raises(ValueError):
        check(chromium, dict(TARGET, url="https://example.invalid"), fixture=FORM)
