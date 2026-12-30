import copy
import json

import pytest
from fastapi import BackgroundTasks

import check_saved_answers
from app import answers, applier, db, llm, main, profile, questions

ESSAYS = [
    "Describe a project in your field of study",
    "What is your proudest accomplishment in school?",
    "Tell us about a time you had to relocate a system under pressure",
    "Tell us about your availability and why this team",
    "Describe your experience with GitHub Actions",
    "How would you improve our website?",
    "Why Acme?",
    "What would you build in your first month at our company?",
]
FACTS = [
    "Email", "LinkedIn Profile", "School", "City", "Phone number", "Expected graduation date",
    "Earliest start date", "How did you hear about this position?", "What is your current visa status?",
    "Please share your LinkedIn profile URL",
]
UNSURE = [
    "Which university course shaped you the most?",
    "What did you learn at university that applies here?",
    "What draws you to this location?",
    "What is your expected hourly rate for this internship?",
    "When are you available to start your internship?",
    "What university do you currently attend?",
]
JOB = {"company": "Acme", "description": ""}


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init()
    prof = copy.deepcopy(profile.DEFAULT_PROFILE)
    prof["education"].update(school="Example State University", major="Computer Science", graduation="2028-05")
    monkeypatch.setattr(profile, "load", lambda: prof)
    monkeypatch.setattr(llm, "enabled", lambda: False)


def field(label, kind="textarea", options=()):
    return {"label": label, "kind": kind, "options": list(options), "id": "", "name": ""}


def fake_ai(monkeypatch, reply):
    calls = []

    def complete(*a, **k):
        calls.append(a)
        if isinstance(reply, Exception):
            raise reply
        return reply
    monkeypatch.setattr(llm, "enabled", lambda: True)
    monkeypatch.setattr(llm, "complete", complete)
    return calls


@pytest.mark.parametrize("label", ESSAYS)
def test_essays(label):
    assert questions.by_rules(label, "textarea") == "essay"


@pytest.mark.parametrize("label", FACTS)
def test_facts(label):
    assert questions.by_rules(label, "text") == "fact"


@pytest.mark.parametrize("label", UNSURE)
def test_unclear_without_ai_is_left_to_the_user(label):
    assert questions.by_rules(label, "textarea") == "unsure"
    p = applier._propose(field(label), JOB, False)
    assert p["value"] == "" and p["route"] == "ask_user"


def test_sensitive_question_never_reaches_the_ai(monkeypatch):
    calls = fake_ai(monkeypatch, {"route": "fact"})
    label = "Please explain your work authorization status"
    assert questions.decide(label, "textarea", allow_ai=True) == ("ask_user", True)
    assert not calls


def test_options_are_always_facts():
    assert questions.by_rules("Why are you applying?", "select", ["Internship", "Full time"]) == "fact"


def test_single_line_essay():
    assert questions.by_rules("Why Acme?", "text") == "essay"


def test_ai_label_is_cached(monkeypatch):
    calls = fake_ai(monkeypatch, {"route": "essay"})
    for _ in range(2):
        assert questions.decide(UNSURE[0], "textarea", allow_ai=True) == ("essay", False)
    assert len(calls) == 1


@pytest.mark.parametrize("reply", [{"route": "nonsense"}, {}, "essay", RuntimeError("down")])
def test_bad_ai_reply_goes_to_the_user(monkeypatch, reply):
    fake_ai(monkeypatch, reply)
    assert questions.decide(UNSURE[0], "textarea", allow_ai=True) == ("ask_user", False)


def test_ai_fact_is_shown_for_checking(monkeypatch):
    fake_ai(monkeypatch, {"route": "fact"})
    p = applier._propose(field("What university do you currently attend?", "text"), JOB, False, allow_ai=True)
    assert p["value"] == "Example State University" and p["source"] == "fuzzy"


def test_essay_does_not_spread_to_another_company():
    answers.remember("start_date", "When can you start?", "May 24, 2027")
    label = "Tell us about your availability and why this team"
    p = applier._propose(field(label), JOB, False)
    assert p["value"] == "" and p["answer_key"].startswith("essay:acme:")
    answers.remember(p["answer_key"], label, "I love this team because...")
    other = {"company": "Other", "description": ""}
    assert applier._propose(field("Earliest start date", "text"), other, False)["value"] == "May 24, 2027"
    assert applier._propose(field(label), other, False)["value"] == ""
    assert applier._propose(field(label), JOB, False)["value"] == "I love this team because..."


# ---------- rules beyond the samples above ----------
@pytest.mark.parametrize("label", [
    "At your university, how were you affected by a disability?",  # canonical_key() stops at `school`
    "What did you do at college as an undocumented student?",
    "Does your location depend on your immigration situation at all?",
])
def test_sensitive_topic_behind_another_keyword_never_reaches_the_ai(monkeypatch, label):
    calls = fake_ai(monkeypatch, {"route": "fact"})
    assert questions.decide(label, "textarea", allow_ai=True)[0] == "ask_user"
    assert not calls


@pytest.mark.parametrize("label,route", [
    ("How did you learn to program?", "essay"),
    ("How did you find this job?", "fact"),
    ("Share a link to your GitHub", "fact"),
    ("Describe a project you are proud of and add a GitHub link", "essay"),
])
def test_keyword_exceptions(label, route):
    assert questions.by_rules(label, "text") == route


# ---------- every other path that fills or saves a field ----------
BUG = {  # the four reported questions, with the wrong value and key they used to get
    "Describe a project in your field of study": ("Computer Science", "major"),
    "What is your proudest accomplishment in school?": ("Example State University", "school"),
    "Tell us about a time you had to relocate a system under pressure": ("Yes", "relocate"),
    "Tell us about your availability and why this team": ("May 24, 2027", "start_date"),
}
ESSAY_TEXT = "I love this team because of the work it does."


@pytest.fixture
def facts():
    answers.remember("relocate", "Are you willing to relocate?", "Yes")
    answers.remember("start_date", "Earliest start date", "May 24, 2027")


def add_draft(fields, job_id="t:1", company="Acme"):
    with db.conn() as c:
        c.execute("INSERT INTO jobs(id,source,company,title,url,first_seen) VALUES(?,?,?,?,?,0)",
                  (job_id, "t", company, "Intern", "https://example.com"))
        c.execute("INSERT INTO applications(job_id,status,draft,created_at,updated_at) VALUES(?,?,?,0,0)",
                  (job_id, "needs_review", json.dumps({"fields": fields})))


def drafted(label, value="", source="blank", key=None, kind="textarea", **extra):
    return {"fkey": label, "label": label, "kind": kind, "options": [], "required": False, "value": value,
            "source": source, "answer_key": key, **extra}


def stored_draft(job_id="t:1"):
    with db.conn() as c:
        return json.loads(c.execute("SELECT draft FROM applications WHERE job_id=?", (job_id,)).fetchone()["draft"])["fields"]


def saved_keys():
    with db.conn() as c:
        return {r["key"]: r["answer"] for r in c.execute("SELECT key, answer FROM answers")}


def page(label, value="", tag="textarea", **kw):
    return main.PageFields(company=kw.pop("company", "Acme"), job_id=kw.pop("job_id", ""),
                           fields=[main.PageField(ref="1", label=label, tag=tag, value=value, **kw)])


@pytest.mark.parametrize("label", BUG)
@pytest.mark.parametrize("routed", [True, False])
def test_blank_essays_are_not_refilled_with_a_fact(facts, label, routed):
    extra = {"route": "essay"} if routed else {}
    add_draft([drafted(label, key=BUG[label][1], **extra), drafted("Earliest start date", key="start_date", kind="text")])
    assert main.get_draft("t:1")["fields"][0]["value"] == ""
    assert main.get_draft("t:1")["fields"][1]["value"] == "May 24, 2027"  # normal blanks still fill
    applier.refresh_open_drafts()
    assert [f["value"] for f in stored_draft()] == ["", "May 24, 2027"]


def test_refill_uses_this_companys_saved_essay(facts):
    label = next(iter(BUG))
    answers.remember(answers.essay_key("Acme", label), label, ESSAY_TEXT)
    add_draft([drafted(label, key="major")])
    applier.refresh_open_drafts()
    f = stored_draft()[0]
    assert (f["value"], f["source"], f["route"]) == (ESSAY_TEXT, "essay", "essay")


@pytest.mark.parametrize("label", BUG)
def test_older_draft_with_a_wrong_fact(facts, label):
    """Shown for checking, not rewritten, and not passed on to the in-app browser."""
    value, key = BUG[label]
    add_draft([drafted(label, value, "memory", key)])
    before = stored_draft()
    f = main.get_draft("t:1")["fields"][0]
    assert (f["value"], f["source"], f["route"]) == (value, "fuzzy", "essay")
    assert main.autofill_resolve(page(label, job_id="t:1"))["values"] == {}
    assert stored_draft() == before


@pytest.mark.parametrize("label", BUG)
@pytest.mark.parametrize("old", [True, False])
def test_approve_saves_an_essay_for_this_company_only(facts, label, old):
    value, key = BUG[label]
    add_draft([drafted(label, value, "memory", key) if old else
               drafted(label, source="essay", key=answers.essay_key("Acme", label), route="essay")])
    before = saved_keys()
    main.approve("t:1", main.Approval(values={label: ESSAY_TEXT}, confirmed={label: ESSAY_TEXT}, remember=True), BackgroundTasks())
    assert saved_keys() == {**before, answers.essay_key("Acme", label): ESSAY_TEXT}


def test_approve_long_text_over_a_misread_fact_stays_with_the_company(facts):
    label = "When are you available to start your internship?"
    add_draft([drafted(label, "May 24, 2027", "fuzzy", "start_date", route="fact")])
    main.approve("t:1", main.Approval(values={label: "word " * 40}, remember=True), BackgroundTasks())
    assert saved_keys()["start_date"] == "May 24, 2027"


def test_approve_still_remembers_facts():
    add_draft([drafted("Earliest start date", key="start_date", kind="text", route="fact")])
    main.approve("t:1", main.Approval(values={"Earliest start date": "June 1, 2027"}, remember=True), BackgroundTasks())
    assert saved_keys() == {"start_date": "June 1, 2027"}


@pytest.mark.parametrize("label", [*BUG, UNSURE[0]])
def test_autofill_remember_essay(facts, label):
    before = saved_keys()
    assert main.autofill_remember(page(label, ESSAY_TEXT, company="")) == {"saved": 0}
    assert saved_keys() == before
    assert main.autofill_remember(page(label, ESSAY_TEXT)) == {"saved": 1}
    assert saved_keys() == {**before, answers.essay_key("Acme", label): ESSAY_TEXT}


def test_autofill_remember_keeps_facts_shared():
    long_option = "I identify as one or more of the classifications of protected veteran listed above " * 2
    main.autofill_remember(page("Veteran status", long_option.strip(), tag="select", options=[long_option.strip(), "No"]))
    main.autofill_remember(page("Earliest start date", "June 1, 2027", tag="input", company=""))
    assert saved_keys() == {"veteran_status": long_option.strip(), "start_date": "June 1, 2027"}


@pytest.mark.parametrize("label", [*BUG, *UNSURE])
def test_autofill_resolve_never_calls_the_ai(monkeypatch, facts, label):
    calls = fake_ai(monkeypatch, {"route": "fact"})
    assert main.autofill_resolve(page(label))["values"] == {}
    assert not calls


def test_autofill_resolve_uses_a_cached_label(monkeypatch):
    label = "What university do you currently attend?"
    calls = fake_ai(monkeypatch, {"route": "fact"})
    questions.decide(label, "text", allow_ai=True)
    assert main.autofill_resolve(page(label, tag="input"))["values"] == {"1": "Example State University"}
    assert len(calls) == 1


def test_data_check_lists_without_changing(facts):
    label = next(iter(BUG))
    answers.remember("start_date", "Earliest start date", "x" * 200)
    answers.remember(answers.essay_key("Acme", label), label, "y" * 200)
    add_draft([drafted(label, "Computer Science", "memory", "major"), drafted("School", "Example", "memory", "school", "text")])
    before = (saved_keys(), stored_draft())
    c = check_saved_answers._open(db.DB_PATH)
    assert [r["key"] for r in check_saved_answers.long_facts(c)] == ["start_date"]
    assert [f["label"] for f in check_saved_answers.misfilled(c)] == [label]
    with pytest.raises(Exception, match="readonly"):
        c.execute("DELETE FROM answers")
    c.close()
    assert (saved_keys(), stored_draft()) == before
