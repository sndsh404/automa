from unittest.mock import MagicMock

import pytest

from app import applier


@pytest.mark.parametrize("challenge", [True, False])
def test_submit_without_confirmation(monkeypatch, challenge):
    job = {"id": "example:42", "company": "Example", "title": "Backend Intern"}
    browser, page = MagicMock(), MagicMock()
    page.locator.return_value.count.return_value = 1
    page.locator.return_value.input_value.return_value = "Test"
    page.inner_text.return_value = "Check the form"
    page.locator.return_value.first.count.return_value = int(challenge)
    monkeypatch.setattr(applier, "sync_playwright", MagicMock())
    monkeypatch.setattr(applier, "_open_form", lambda *_: (browser, page, [{"kind": "text", "fkey": "name", "ref": "1", "label": "Name"}]))
    monkeypatch.setattr(applier, "_fill", MagicMock())
    monkeypatch.setattr(applier, "_captcha", MagicMock(side_effect=[False, True, True] if challenge else None, return_value=False))
    inbox, status, send = MagicMock(), MagicMock(), MagicMock()
    inbox.return_value = 71
    monkeypatch.setattr(applier, "_inbox", inbox)
    monkeypatch.setattr(applier, "_set_status", status)
    monkeypatch.setattr(applier.notify, "send", send)

    if not challenge:
        assert applier.submit_final(job, {"name": "Test"}, "") == "unconfirmed"
        assert status.call_args.args == (job["id"], "unconfirmed")
        assert inbox.call_args.kwargs["payload"] == {"finish_reason": "confirmation"}
        page.locator.return_value.first.click.assert_called_once()
        return
    assert applier.submit_final(job, {"name": "Test"}, "") == "needs_review"
    page.locator.return_value.first.click.assert_called_once()
    assert status.call_args.args == (job["id"], "needs_review")
    assert inbox.call_args.kwargs["payload"] == {"finish_reason": "captcha"}
    send.assert_called_once_with("CAPTCHA - not sent", "Example - Backend Intern\nAction Center",
                                 {"tab": "inbox", "job_id": job["id"], "item_id": "71"}, urgent=True)
