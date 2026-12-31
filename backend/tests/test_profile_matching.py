"""A keyword is not enough: work authorization, and facts that belong to someone or something else."""
import json

import pytest
from fastapi import BackgroundTasks

import check_saved_answers
from app import answers, applier, db, llm, main, profile, work_auth

YN = ["Yes", "No"]
TEXAS, REMOTE, TORONTO = ["Austin, TX"], ["Remote"], ["Toronto, ON"]
AUTH_Q = "Are you legally authorized to work in the United States?"
SPONSOR_Q = "Will you now or in the future require visa sponsorship (e.g. H-1B)?"


@pytest.fixture(autouse=True)
def student(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(llm, "enabled", lambda: False)
    db.init()
    p = json.loads(json.dumps(profile.DEFAULT_PROFILE))
    p.update(name={"first": "Sam", "last": "Lee", "preferred": "Sam"}, email="sam@example.com", phone="555-0100")
    p["addresses"]["default"].update(city="Austin", state="TX", zip="78701", country="United States")
    p["education"].update(school="Example State University", major="Computer Science", degree="Bachelor of Science",
                          gpa="3.7", start="2024-08", graduation="2028-05")
    monkeypatch.setattr(profile, "load", lambda: p)
    for key, q, a in [("relocate", "Are you willing to relocate for the internship?", "Yes"),
                      ("onsite", "Are you able to work on-site / hybrid?", "Yes"),
                      ("age_18", "Are you at least 18 years old?", "Yes"), ("citizenship", "Are you a U.S. citizen?", "No")]:
        answers.remember(key, q, a)


def facts(authorized: str, sponsorship: str) -> None:
    answers.remember("authorized_us", AUTH_Q, authorized, sensitive=True)
    answers.remember("sponsorship_future", SPONSOR_Q, sponsorship, sensitive=True)


def ask(q, options=YN, where=TEXAS):
    return answers.resolve(q, options, "Acme", locations=where)["answer"]


# ---------- work authorization ----------
@pytest.mark.parametrize("q,f1,citizen", [
    (AUTH_Q, "Yes", "Yes"),
    ("Are you currently eligible to work in the USA?", "Yes", "Yes"),
    ("Do you have the legal right to work in the United States?", "Yes", "Yes"),
    ("Are you authorized to work in New Mexico?", "Yes", "Yes"),
    ("Are you authorized to work in the country where this job is located?", "Yes", "Yes"),
    (SPONSOR_Q, "Yes", "No"),
    ("Will you require sponsorship to work in the United States?", "Yes", "No"),
    ("Will you now or in the future require sponsorship for employment visa status (e.g., H-1B visa status)?", "Yes", "No"),
    # authorized now, sponsorship later: true only when the question names its time
    ("Are you authorized to work in the US without sponsorship?", None, "Yes"),
    ("Can you work in the U.S. without requiring sponsorship?", None, "Yes"),
    ("Do you have unrestricted work authorization in the US?", None, "Yes"),
    ("Can you work for any employer in the US without sponsorship?", None, "Yes"),
    ("Do you currently require sponsorship?", None, "No"),
    ("Are you legally authorized to work in the United States without visa sponsorship, now or in the future?", "No", "Yes"),
    ("I am authorized to work in the US and will not require sponsorship now or in the future", "No", "Yes"),
    # neither saved fact answers these
    ("Are you legally authorized to work in Canada?", None, None),
    ("Are you eligible to work in the United Kingdom?", None, None),
    ("Are you authorized to work in the UK?", None, None),
    ("Are you authorized to work in India?", None, None),
    ("Are you authorized to work in Canada or the US?", None, None),
    ("Will you require sponsorship to work in Germany?", None, None),
    ("Is it true that you are not authorized to work in the US?", None, None),
    ("Do you not require sponsorship now or in the future?", None, None),
    ("Are you authorized to work in the United States on a permanent basis?", None, None),
    ("Are you authorized to work in the United States? If so, will you require sponsorship?", None, None),
    ("Work authorization status", None, None),
    ("Do you have a valid work permit?", None, None),
])
def test_work_authorization(q, f1, citizen):
    facts("Yes", "Yes")
    assert ask(q) == f1
    facts("Yes", "No")
    assert ask(q) == citizen


def test_not_authorized_is_never_yes():
    facts("No", "Yes")
    for q in (AUTH_Q, "Are you authorized to work in the US without sponsorship?", "Do you have unrestricted work authorization?"):
        assert ask(q) == "No"


def test_no_saved_facts_means_blank():
    assert ask(AUTH_Q) is None and ask(SPONSOR_Q) is None


def test_the_job_country_decides_when_the_question_names_none():
    facts("Yes", "Yes")
    for q in ("Are you legally authorized to work?", "Do you require sponsorship?"):
        assert ask(q, where=TORONTO) is None
        assert answers.resolve(q, YN, "Acme", locations=TEXAS)["source"] == "memory"
        assert answers.resolve(q, YN, "Acme", locations=REMOTE)["source"] == "fuzzy"  # "Check these"
    here = "Are you authorized to work in the country where this job is located?"
    assert ask(here, where=REMOTE) is None
    assert answers.resolve(here, YN, "Acme", locations=TEXAS)["key"] is None  # never reused for another job


@pytest.mark.parametrize("places,country", [
    (["Austin, TX"], "us"), (["New York, New York"], "us"), (["Remote, United States"], "us"), (["Toronto, ON"], "foreign"),
    (["London, UK"], "foreign"), (["Austin, TX", "Berlin, Germany"], "foreign"), (["Remote"], ""), ([], ""), (None, "")])
def test_country_of(places, country):
    assert work_auth.country_of(places, answers.US_STATES.values()) == country


def test_options_that_say_more_than_yes_are_left_to_you():
    facts("Yes", "Yes")
    assert ask(AUTH_Q, ["Yes, without sponsorship", "Yes, with sponsorship", "No"]) is None
    assert ask(SPONSOR_Q, ["Yes, I will require sponsorship", "No, I will not require sponsorship"]) == "Yes, I will require sponsorship"


def test_your_own_answer_to_the_exact_question_is_reused_and_nothing_else_changes():
    facts("Yes", "Yes")
    q = "Are you authorized to work in the US without sponsorship?"
    answers.remember(answers.resolve(q, YN, "Acme", locations=TEXAS)["key"], q, "No", sensitive=True)
    assert ask(q) == "No"
    assert ask(SPONSOR_Q) == "Yes" and ask(AUTH_Q) == "Yes"
    assert ask("Are you authorized to work in Canada?") is None


# ---------- facts that belong to someone or something else ----------
@pytest.mark.parametrize("q", [
    "Reference email", "Reference phone number", "Reference 1 - Email", "Reference first name", "Reference 1 - Name",
    "Emergency contact phone", "Emergency contact last name", "Parent email", "Supervisor phone", "Hiring manager's email",
    "LinkedIn URL of your reference", "High school name", "High school", "High school GPA", "High school graduation year",
    "High School Graduation Date", "Previous college", "Graduate school GPA", "School email", "Major GPA", "GPA scale",
    "Degree start date", "Country of birth", "City of birth", "Preferred work location", "Desired location", "Employer city",
    "Mobile development experience", "Current company website"])
def test_not_your_fact(q):
    assert ask(q, []) is None


@pytest.mark.parametrize("q", [
    "Are you unable to relocate?", "Are you unwilling to relocate?", "Do you need relocation assistance?",
    "Do you have any issues working onsite?", "Are you under 18 years of age? Over 18 required",
    "Do you have a relative who is a U.S. citizen working here?",
    "Do you hold a security clearance or are you a US citizen able to get one?"])
def test_reversed_or_different_yes_no(q):
    assert ask(q) is None


@pytest.mark.parametrize("q,value", [
    ("Email Address *", "sam@example.com"), ("Confirm your email", "sam@example.com"), ("Phone", "555-0100"),
    ("Mobile", "555-0100"), ("Mobile Phone Number", "555-0100"), ("Cell", "555-0100"), ("First name", "Sam"),
    ("City", "Austin"), ("State", "TX"), ("State/Province", "TX"), ("What state do you live in?", "TX"),
    ("Country of residence", "United States"), ("Current location", "Austin, TX"), ("Where are you located?", "Austin, TX"),
    ("School", "Example State University"), ("College or University", "Example State University"),
    ("What is your major?", "Computer Science"), ("Degree", "Bachelor of Science"), ("GPA", "3.7"),
    ("Please state your GPA", "3.7"), ("University GPA", "3.7"), ("Expected graduation date", "May 2028")])
def test_your_own_facts_still_fill(q, value):
    assert ask(q, []) == value


def test_yes_no_facts_still_fill():
    assert ask("Are you willing to relocate?") == "Yes"
    assert ask("We do not cover moving costs. Are you willing to relocate?") == "Yes"
    assert ask("Are you at least 18 years old?") == "Yes"
    assert ask("Are you a U.S. citizen?") == "No"


def test_years_of_one_skill_are_not_another():
    answers.remember("q:py", "How many years of Python experience do you have?", "3")
    assert ask("How many years of Java experience do you have?", []) is None
    assert ask("How many years of experience do you have?", []) is None
    assert ask("How many years of Python experience do you have?", []) == "3"


def test_reference_email_is_reused_only_for_itself():
    answers.remember(answers.resolve("Reference email", [], "Acme")["key"], "Reference email", "prof@example.edu")
    assert ask("Reference email", []) == "prof@example.edu"
    assert ask("Email", []) == "sam@example.com"
    assert ask("Reference phone number", []) is None


# ---------- facts and drafts saved by older versions ----------
def test_a_polluted_fact_is_ignored_listed_and_kept():
    facts("Yes", "Yes")
    q = "Are you authorized to work in the US without sponsorship?"
    answers.remember("sponsorship_future", q, "No")  # what older versions did with a corrected answer
    assert ask(SPONSOR_Q) is None
    with db.conn() as c:
        assert [r["key"] for r in check_saved_answers.misread(c)] == ["sponsorship_future"]
        assert c.execute("SELECT answer FROM answers WHERE key='sponsorship_future'").fetchone()["answer"] == "No"


def test_seed_questions_are_never_called_misread():
    assert not [k for k, q, _ in answers.seed_questions() if answers.misread(k, q)]


def _old_draft():
    f = {"fkey": "a", "label": "Are you authorized to work in the US without sponsorship?", "kind": "select", "options": YN,
         "required": True, "value": "Yes", "source": "memory", "answer_key": "sponsorship_future"}
    g = {"fkey": "b", "label": "Reference email", "kind": "text", "options": [], "required": False,
         "value": "sam@example.com", "source": "memory", "answer_key": "email"}
    h = {**g, "fkey": "c", "label": "Email address"}
    with db.conn() as c:
        c.execute("INSERT INTO jobs(id,source,company,title,url,locations,first_seen) VALUES('j','t','Acme','Intern','u',?,0)",
                  (json.dumps(TEXAS),))
        c.execute("INSERT INTO applications(job_id,status,draft,created_at,updated_at) VALUES('j','needs_review',?,0,0)",
                  (json.dumps({"fields": [f, g, h]}),))


def test_an_old_draft_is_flagged_and_kept_off_the_live_form():
    facts("Yes", "Yes")
    _old_draft()
    got = {f["fkey"]: f["source"] for f in main.get_draft("j")["fields"]}
    assert got == {"a": "fuzzy", "b": "fuzzy", "c": "memory"}
    assert list(main._drafted_values("j").values()) == ["sam@example.com"]


def test_autosave_does_not_make_an_old_wrong_answer_yours():
    facts("Yes", "Yes")
    _old_draft()
    draft = main._app("j")["draft"]
    same = {f["fkey"]: f["value"] for f in draft["fields"]}  # the phone autosaves every field, touched or not
    with db.conn() as c:
        c.execute("UPDATE applications SET draft=?", (json.dumps({**draft, "edits": {"values": same}}),))
    assert list(main._drafted_values("j").values()) == ["sam@example.com"]
    with db.conn() as c:
        c.execute("UPDATE applications SET draft=?", (json.dumps({**draft, "edits": {"values": {**same, "a": "No"}}}),))
    assert sorted(main._drafted_values("j").values()) == ["No", "sam@example.com"]


def test_correcting_an_old_draft_does_not_change_your_saved_facts(monkeypatch):
    facts("Yes", "Yes")
    _old_draft()
    monkeypatch.setattr(applier, "submit_final", lambda *a, **k: pytest.fail("nothing may be submitted"))
    main.approve("j", main.Approval(values={"a": "No", "b": "prof@example.edu", "c": "sam@example.com"}), BackgroundTasks())
    assert ask(SPONSOR_Q) == "Yes" and ask(AUTH_Q) == "Yes"
    assert ask("Are you authorized to work in the US without sponsorship?") == "No"
    assert ask("Email", []) == "sam@example.com" and ask("Reference email", []) == "prof@example.edu"


def test_sponsorship_wording_never_flags_or_removes_a_job(monkeypatch):
    _old_draft()
    monkeypatch.setattr(main.pipeline, "flag", lambda *_: pytest.fail("autofill must not flag jobs"))
    result = main.autofill_resolve(main.PageFields(job_id="j", fields=[
        main.PageField(ref="1", label="Are you a US citizen?", options=YN),
        main.PageField(ref="2", label="We do not sponsor visas. Can you work here?", options=YN),
    ]))
    assert "Review" in result["warning"]
    assert main._app("j")["status"] == "needs_review"
