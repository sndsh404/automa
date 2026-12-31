import json
from email.message import EmailMessage
from unittest.mock import MagicMock

import pytest

from app import applier, db, mail, notify


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "actions.db")
    db.init()
    monkeypatch.setattr(notify, "_post", MagicMock())
    monkeypatch.setattr(notify.config, "NTFY_TOPIC", "test")
    notify.register_device("fake")


def test_alert_identifies_task_on_both_channels(isolated):
    job = {"id": "ats:42/a&b", "company": "Example", "title": "Intern", "url": "https://example.org/jobs/1"}
    assert applier.prepare_draft(job, {}) == "manual"
    with db.conn() as c:
        item = c.execute("SELECT id FROM inbox WHERE job_id=?", (job["id"],)).fetchone()["id"]
    expo, ntfy = notify._post.call_args_list
    assert expo.kwargs["json"][0]["data"] == {"tab": "inbox", "job_id": job["id"], "item_id": str(item)}
    assert ntfy.kwargs["headers"]["Click"] == f"automa://inbox?job=ats%3A42%2Fa%26b&item={item}"


@pytest.mark.parametrize("text,expected", [
    ("Session has expired", "session"), ("Sign in to continue", "login"),
    ("Verify your phone", "verification"), ("Try again", "manual"),
])
def test_page_blocker(text, expected):
    page = MagicMock()
    page.locator.return_value.count.return_value = 0
    page.inner_text.return_value = text
    assert applier.page_blocker(page) == expected


@pytest.mark.parametrize("label,expected", [
    ("University transcript", "documents"), ("Electronic signature", "consent"),
    ("Current city", "missing"),
])
def test_required_fields(label, expected):
    fields = [{"label": label, "kind": "text", "required": True, "value": ""}]
    assert applier.draft_reason(fields, False, []) == expected


def test_assessment_opens_separate_task(isolated, monkeypatch):
    app = {"job_id": "example:1", "company": "Example", "status": "submitted"}
    with db.conn() as c:
        c.execute("INSERT INTO applications(job_id,status,created_at,updated_at) VALUES(?,?,1,1)",
                  (app["job_id"], "submitted"))
    app["title"] = "Backend Intern"
    monkeypatch.setattr(mail.matching, "learn", MagicMock())
    msg = EmailMessage()
    msg["Subject"] = "Complete your online assessment"
    msg["From"] = "jobs@example.org"
    msg.set_content("Your coding assessment is available.")
    assert mail._handle(msg, [app]) == 1
    assert mail._handle(msg, [app]) == 0
    with db.conn() as c:
        task, = c.execute("SELECT * FROM inbox WHERE resolved=0").fetchall()
    assert task["kind"] == "followup"
    assert json.loads(task["payload"])["finish_reason"] == "assessment"
    assert notify._post.call_args_list[0].kwargs["json"][0]["data"]["item_id"] == str(task["id"])

def test_ambiguous_employer_email_does_not_pick_first_job():
    jobs = [{"company": "Example", "title": role, "job_id": str(n)}
            for n, role in enumerate(["Backend Intern", "Frontend Intern"])]
    for ordered in (jobs, jobs[::-1]):
        assert mail.match_application("jobs@example.org", "Online assessment", "", ordered) is None
        assert mail.match_application("jobs@example.org", "Frontend assessment", "", ordered) == jobs[1]


@pytest.mark.parametrize("initial", ["submitted", "unconfirmed"])
def test_confirmation_clears_check_without_resubmission(isolated, initial, monkeypatch):
    monkeypatch.setattr(mail.matching, "learn", MagicMock())
    app = {"job_id": "example:2", "company": "Example", "title": "Intern", "status": initial}
    with db.conn() as c:
        c.execute("INSERT INTO applications(job_id,status,created_at,updated_at) VALUES(?,?,1,1)",
                  (app["job_id"], initial))
    applier._inbox("followup", {"id": app["job_id"]}, "Check submission")
    msg = EmailMessage()
    msg["Subject"] = "We received your application"
    msg["From"] = "jobs@example.org"
    msg.set_content("Thank you for applying.")
    mail._handle(msg, [app])
    with db.conn() as c:
        assert c.execute("SELECT resolved FROM inbox").fetchone()["resolved"] == 1
        assert c.execute("SELECT status FROM applications").fetchone()["status"] == "submitted"


def test_manual_confirmation_only_advances_unconfirmed(isolated):
    from app import main
    with db.conn() as c:
        c.execute("INSERT INTO applications(job_id,status,created_at,updated_at) VALUES('test','unconfirmed',1,1)")
    task = applier._inbox("followup", {"id": "test"}, "Check submission", payload={"finish_reason": "confirmation"})
    main.resolve_inbox(task, main.Answer(action="confirm"))
    with db.conn() as c:
        assert c.execute("SELECT status FROM applications").fetchone()["status"] == "submitted"


def report(isolated):
    from app.assistance import Report
    with db.conn() as c:
        c.execute("INSERT INTO jobs(id,source,company,title,url,first_seen) VALUES('x','t','Example','Intern','https://example.org',0)")
        c.execute("INSERT INTO applications(job_id,status,created_at,updated_at) VALUES('x','manual',1,1)")
    return Report(job_id="x", step="first", total=2, complete=1,
                  issues=[dict(kind="documents", label="Transcript")])


def test_assistance_reuses_existing_task(isolated):
    from app import assistance
    r = report(isolated)
    item = applier._inbox("manual_step", {"id": "x"}, "Apply", payload={"finish_reason": "login"})
    assert assistance.update(r)["item"] == assistance.update(r)["item"] == item
    assert assistance.update(r.model_copy(update=dict(complete=2, issues=[])))["count"] == 0
    with db.conn() as c:
        rows = c.execute("SELECT * FROM inbox WHERE resolved=0").fetchall()
        assert len(rows) == 1 and db.row(rows[0])["payload"]["finish_reason"] == "login"
        c.execute("UPDATE applications SET status='submitted'")
    assert assistance.update(r) is None


def test_assistance_rejects_answer_data(isolated):
    from app.assistance import Report
    data = report(isolated).model_dump()
    data["issues"][0]["value"] = "private"
    with pytest.raises(ValueError):
        Report(**data)


def test_one_private_alert_per_open_checklist(isolated, monkeypatch):
    from app import main
    send = MagicMock()
    monkeypatch.setattr(notify, "send", send)
    r = report(isolated)
    first = main.report_assistance(r)
    assert main.report_assistance(r) == first
    send.assert_called_once()
    assert send.call_args.args[2] == {"tab": "inbox", "job_id": "x", "item_id": str(first["item"])}
    assert "Transcript" not in str(send.call_args)


def test_multi_step_recheck_preserves_other_pages(isolated):
    from app import assistance
    first = report(isolated)
    second = first.model_copy(update=dict(step="second"))
    task = assistance.update(first)
    result = assistance.update(second)
    assert result["item"] == task["item"] and result["count"] == 2 and not result["alert"]
    assert assistance.update(first.model_copy(update=dict(issues=[], total=0, complete=0))) is None
    assert assistance.update(first.model_copy(update=dict(issues=[], complete=2)))["count"] == 1
    assert assistance.update(second.model_copy(update=dict(issues=[], complete=2)))["count"] == 0
    with db.conn() as c:
        assert c.execute("SELECT resolved FROM inbox").fetchone()["resolved"] == 1
        assert c.execute("SELECT status FROM applications").fetchone()["status"] == "manual"
