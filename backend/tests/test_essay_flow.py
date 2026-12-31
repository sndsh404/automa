import copy
import json
import threading

import pytest
from fastapi import BackgroundTasks, HTTPException

from app import answers, apify_sources, applier, db, essay_flow, essays, llm, main, pipeline, profile, questions

TEXT = "Last spring I built a robot with PyTorch at Example State University. It cut errors by 30% in 2 weeks. I learned a lot."
Q = "Tell us about a project you built"
JOB = {"id": "t:1", "company": "Acme", "title": "Intern", "description": ""}


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init()
    prof = copy.deepcopy(profile.DEFAULT_PROFILE)
    prof["education"].update(school="Example State University")
    prof["resume"]["master_docx"] = str(tmp_path / "none.docx")
    monkeypatch.setattr(profile, "load", lambda: prof)
    for k in ("HUMANIZER_ACTOR", "HUMANIZER_APIFY_TOKEN", "APIFY_TOKEN", "HUMANIZER_INPUT", "HUMANIZER_INPUT_FIELD",
              "HUMANIZER_OUTPUT_FIELD"):
        monkeypatch.delenv(k, raising=False)
    essays.save_stories([{"title": "Robot", "text": "I built a robot."}])


@pytest.fixture
def ai(monkeypatch):
    """A fake writing model: .enough / .questions / .text, and every call it got."""
    class Fake:
        enough, questions, text, calls = True, [], TEXT, []

    fake = Fake()
    fake.calls = []

    def complete(system, context, prompt, schema=None, max_tokens=0):
        fake.calls.append((system, context, prompt))
        if isinstance(fake.text, Exception):
            raise fake.text
        return {"enough": fake.enough, "questions": fake.questions} if schema else fake.text
    monkeypatch.setattr(llm, "enabled", lambda: True)
    monkeypatch.setattr(llm, "complete", complete)
    return fake


@pytest.fixture
def actor(monkeypatch):
    """A fake Apify actor: .items is what it returns, .calls what it was sent."""
    class Fake:
        items, calls = [], []
    fake = Fake()
    fake.calls = []

    def run(name, payload, max_wait=0, token=""):
        fake.calls.append((name, payload, token))
        if isinstance(fake.items, Exception):
            raise fake.items
        return fake.items
    monkeypatch.setenv("HUMANIZER_ACTOR", "dev/some-actor")
    monkeypatch.setenv("HUMANIZER_APIFY_TOKEN", "tok")
    monkeypatch.setattr(apify_sources, "run_actor", run)
    return fake


GOOD = "I built a robot last spring with PyTorch at Example State University. In 2 weeks it cut errors by 30%. It taught me a lot."


def field(label=Q, **kw):
    return {"fkey": label, "label": label, "kind": "textarea", "options": [], "required": True, "value": "", "help": "",
            "source": "essay", "route": "essay", "answer_key": answers.essay_key("Acme", label), **kw}


def add(*fields, status="needs_review", **draft):
    with db.conn() as c:
        c.execute("INSERT INTO jobs(id,source,company,title,url,first_seen) VALUES('t:1','t','Acme','Intern','https://x.co',0)")
        c.execute("INSERT INTO applications(job_id,status,draft,created_at,updated_at) VALUES('t:1',?,?,0,0)",
                  (status, json.dumps({"fields": list(fields), **draft})))


def stored():
    with db.conn() as c:
        return json.loads(c.execute("SELECT draft FROM applications").fetchone()["draft"])


# ---------- limits ----------
@pytest.mark.parametrize("label,help_text,maxlen,want", [
    ("Why us? (150-200 words)", "", 0, (200, 0)),
    ("Why us?", "Max 1,000 characters", 0, (0, 1000)),
    ("Why us? In 250 words or fewer", "", 900, (250, 900)),
    ("Write at least 100 words", "", 0, (0, 0)),
    ("Between 100 and 300 words, please", "", 0, (300, 0)),
    ("Why us? 500-character limit", "", 2000, (0, 500)),
    ("Why us?", "", 0, (0, 0)),
])
def test_limits(label, help_text, maxlen, want):
    assert tuple(essay_flow.limits(label, help_text, maxlen).values()) == want


def test_word_target_and_trim():
    assert essay_flow.word_target({"words": 0, "chars": 0}) == 150
    assert essay_flow.word_target({"words": 500, "chars": 650}) == 100
    assert essay_flow.trim("One two. Three four. Five six.", {"words": 4}) == "One two. Three four."
    assert essay_flow.trim("Too long already.", {"words": 2}) == ""


# ---------- AI rules ----------
@pytest.mark.parametrize("text", [
    "Please do not use AI tools to answer.", "Answer without using ChatGPT.", "AI-generated responses will not be considered.",
    "The use of artificial intelligence is prohibited.", "I certify that I did not use AI to write my answers.",
    "No AI-generated text.", "Please refrain from using generative AI."])
def test_ai_ban(text):
    assert essay_flow.ai_ban([f"Why Acme? {text}"]) == text


@pytest.mark.parametrize("text", [
    "We do not use AI to review applications.", "Describe your experience with AI.", "No AI experience needed.",
    "Do you use AI tools at work?", "Our models are built without using AI frameworks."])
def test_not_an_ai_ban_in_a_posting(text):
    assert essay_flow.ai_ban([], text) == ""


@pytest.mark.parametrize("label,options", [
    ("I certify that I did not use AI", ["Yes"]), ("Declaration", ["I certify that no AI was used"]),
    ("Did you use AI to write any of your answers?", ["Yes", "No"])])
def test_questions_about_your_ai_use_are_never_answered_for_you(label, options):
    assert questions.by_rules(label, "choice", options) == "ask_user"
    f = {"label": label, "kind": "choice", "options": options, "id": "", "name": ""}
    assert applier._propose(f, JOB, False)["value"] == ""


def test_plain_certification_is_unchanged():
    assert questions.by_rules("I certify that the information is true", "choice", ["Yes"]) == "fact"


# ---------- fact check ----------
def test_check_accepts_a_faithful_rewrite():
    assert essay_flow.problem(TEXT, GOOD, "Acme") == ""


@pytest.mark.parametrize("new,why", [
    ("", "empty"), (GOOD.replace("30%", "35%"), "number"), (GOOD.replace("in 2 weeks", "").replace("In 2 weeks", "Soon"), "number"),
    (GOOD.replace("PyTorch", "a library"), "pytorch"), (GOOD.replace("Example State University", "my school"), "Example State"),
    (GOOD.replace("a robot", "a robot for NASA"), "nasa"), (GOOD + " " + "It was good work. " * 6, "length"),
    (GOOD.replace("It taught me a lot.", "I worked at Acme."), "acme"),
])
def test_check_rejects(new, why):
    assert why.lower() in essay_flow.problem(TEXT, new, "Acme").lower()


def test_check_respects_the_limit_and_number_words():
    assert "limit" in essay_flow.problem(TEXT, GOOD, "Acme", {"words": 0, "chars": 50})
    assert essay_flow.problem("I led two teams.", "I led 2 teams.") == ""


# ---------- humanizer ----------
def test_humanizer_is_opt_in(monkeypatch, ai):
    monkeypatch.setenv("APIFY_TOKEN", "jobs")
    monkeypatch.setattr(apify_sources, "run_actor", lambda *a, **k: pytest.fail("called"))
    assert essay_flow.write("Acme", "Intern", Q)["picked"] == "draft"


def test_humanized_version_is_picked_and_the_draft_kept(ai, actor, monkeypatch):
    monkeypatch.setenv("HUMANIZER_INPUT", '{"tone": "casual"}')
    actor.items = [{"humanizedText": GOOD}]
    e = essay_flow.write("Acme", "Intern", Q)
    assert (e["status"], e["draft"], e["humanized"], e["picked"], e["note"]) == ("ready", TEXT, GOOD, "humanized", "")
    assert actor.calls == [("dev~some-actor", {"tone": "casual", "text": TEXT}, "tok")]


@pytest.mark.parametrize("items", [RuntimeError("no credit"), [], [{"error": "quota"}], [{"humanizedText": "Hi 99."}]])
def test_a_bad_humanizer_keeps_the_draft(ai, actor, items):
    actor.items = items
    e = essay_flow.write("Acme", "Intern", Q)
    assert (e["status"], e["picked"], e["humanized"]) == ("ready", "draft", "") and e["note"]


def test_custom_output_field(ai, actor, monkeypatch):
    monkeypatch.setenv("HUMANIZER_OUTPUT_FIELD", "body")
    actor.items = [{"body": GOOD, "output": "other"}]
    assert essay_flow.write("Acme", "Intern", Q)["humanized"] == GOOD


# ---------- asking, voice ----------
def test_asks_when_nothing_relevant(ai, actor):
    ai.enough, ai.questions = False, ["What did you build?", "How did it go?", "third"]
    e = essay_flow.write("Acme", "Intern", Q)
    assert (e["status"], e["questions"], e["draft"]) == ("needs_details", ["What did you build?", "How did it go?"], "")
    e = essay_flow.write("Acme", "Intern", Q, details="I built a kite.")
    assert e["status"] == "ready" and "I built a kite." in ai.calls[-1][2]


def test_empty_story_bank_asks_without_the_model(ai):
    essays.save_stories([])
    assert essay_flow.write("Acme", "Intern", Q)["questions"] == essay_flow.FIRST_QUESTIONS and not ai.calls


def test_writing_samples_reach_the_prompt(ai):
    main.put_samples(["My own voice.", "  ", "b", "c", "d"])
    assert main.get_samples() == ["My own voice.", "b", "c"]
    essay_flow.write("Acme", "Intern", Q)
    assert "WRITING SAMPLES" in ai.calls[-1][1] and "WRITING SAMPLES" not in ai.calls[0][1]


# ---------- background drafting ----------
def test_prepare_writes_only_what_it_should(ai):
    add(field(), field("Anything else", required=False), field("Cover letter", required=False),
        field("How has your medical history shaped you", required=True), field("Filled", value="mine"),
        field("School", route="fact", source="blank", kind="text"))
    assert essay_flow.prepare(JOB) == {"ready": 2}
    d = stored()
    assert [f["label"] for f in d["fields"] if f.get("essay")] == [Q, "Cover letter"]
    assert d["fields"][0]["value"] == TEXT and d["missing"] == 2


def test_prepare_writes_nothing_when_the_form_bans_ai(ai):
    add(field(), ai_ban="Do not use AI.")
    assert essay_flow.prepare(JOB) == {} and not ai.calls


def test_manual_draft_on_a_ban_is_never_humanized(ai, actor):
    add(field(), ai_ban="Do not use AI.")
    essay_flow.begin_redo("t:1", Q, "")
    essay_flow.redo(JOB, Q)
    assert stored()["fields"][0]["essay"]["status"] == "ready" and not actor.calls


def test_prepare_stops_when_the_model_is_down(ai):
    ai.text = llm.Unavailable("Ollama is not running")
    add(field(), field("Why Acme?"))
    essays_done = essay_flow.prepare(JOB)
    assert essays_done == {"failed": 1} and "Ollama" in stored()["fields"][0]["essay"]["note"]


def test_your_own_text_wins_over_a_background_draft(ai, monkeypatch):
    add(field())
    real = essays.draft

    def slow(*a, **k):  # you type while the model is writing
        main.save_edits("t:1", main.Edits(values={Q: "My words"}))
        return real(*a, **k)
    monkeypatch.setattr(essays, "draft", slow)
    essay_flow.prepare(JOB)
    d = stored()
    assert d["edits"]["values"] == {Q: "My words"} and "essay" not in d["fields"][0] and d["fields"][0]["value"] == ""


def test_pipeline_writes_essays_before_the_alert_and_outside_the_lock(ai, monkeypatch):
    add(field(), status="queued")
    sent = []
    monkeypatch.setattr(pipeline.sources, "posting_closed", lambda u: False)
    monkeypatch.setattr(pipeline.sources, "ensure_description", lambda j: j)
    monkeypatch.setattr(pipeline.tailor, "tailor", lambda j: {})
    monkeypatch.setattr(pipeline.time, "sleep", lambda s: None)
    monkeypatch.setattr(applier, "prepare_draft", lambda j, r: applier._set_status(j["id"], "needs_review") or "needs_review")
    real = essay_flow.prepare
    monkeypatch.setattr(essay_flow, "prepare", lambda j: (sent.append(pipeline._browser_lock.locked()), real(j)))
    monkeypatch.setattr(applier.notify, "send", lambda t, m, *a, **k: sent.append(m))
    pipeline.process_queue()
    assert sent == [False, "Intern: 1 essay(s) to check."]


# ---------- redo ----------
def run_redo(**kw):
    bg = BackgroundTasks()
    main.essay_redo("t:1", main.RedoReq(fkey=Q, **kw), bg)
    state = main.essay_state("t:1", Q)["essay"]["status"]
    for t in bg.tasks:
        t.func(*t.args, **t.kwargs)
    return state, len(bg.tasks)


def test_redo_replaces_the_text_and_needs_a_new_tap(ai):
    add(field(value="old", essay={"status": "ready", "draft": "old", "details": "I built a kite.", "at": 0}),
        edits={"values": {Q: "edited"}, "confirmed": {Q: "edited"}})
    assert run_redo() == ("drafting", 1)
    assert "I built a kite." in ai.calls[-1][2]
    d = stored()
    assert d["fields"][0]["value"] == TEXT and d["edits"] == {"values": {}, "confirmed": {}}


def test_failed_redo_keeps_the_old_version(ai):
    add(field(value="old", essay={"status": "ready", "draft": "old", "picked": "draft", "at": 0}))
    ai.text = RuntimeError("down")
    run_redo()
    f = stored()["fields"][0]
    assert (f["value"], f["essay"]["status"], f["essay"]["draft"]) == ("old", "ready", "old")
    assert f["essay"]["note"] and f["essay"]["kept"]  # the phone keeps your edits too


def test_double_tap_writes_once_and_interrupted_drafting_recovers(ai):
    add(field(essay={"status": "drafting", "at": db.now()}))
    assert run_redo()[1] == 0
    db.update_draft("t:1", lambda d: d["fields"][0]["essay"].update(at=db.now() - essay_flow.STALE - 1))
    assert main.essay_state("t:1", Q)["essay"]["status"] == "failed"
    assert run_redo()[1] == 1


# ---------- review ----------
def approve(values, confirmed):
    return main.approve("t:1", main.Approval(values=values, confirmed=confirmed), BackgroundTasks())


def test_submit_needs_a_tap_on_the_exact_text():
    add(field(value=TEXT, essay={"status": "ready", "draft": TEXT}))
    for confirmed in ({}, {Q: "an earlier version"}):
        with pytest.raises(HTTPException) as e:
            approve({Q: TEXT}, confirmed)
        assert e.value.status_code == 422 and "Looks good" in e.value.detail
    approve({Q: TEXT}, {Q: TEXT})
    assert answers.essay_answer("Acme", Q) == TEXT
    assert stored()["approved"]["values"] == {Q: TEXT}


def test_edits_survive_leaving_and_stop_once_approved():
    add(field(value=TEXT, essay={"status": "ready", "draft": TEXT}))
    assert main.save_edits("t:1", main.Edits(values={Q: "Mine"}, confirmed={Q: "Mine"})) == {"ok": True}
    assert main.get_draft("t:1")["edits"] == {"values": {Q: "Mine"}, "confirmed": {Q: "Mine"}}
    approve({Q: "Mine"}, {Q: "Mine"})
    assert main.save_edits("t:1", main.Edits()) == {"ok": False}
    assert stored()["edits"]["values"] == {Q: "Mine"}


@pytest.mark.parametrize("answer", ["abcdef", "abcd😀"])
def test_over_limit_approval_keeps_the_full_draft(answer):
    add(field(value=answer, limits={"chars": 5, "words": 0}, essay={"status": "ready", "draft": answer}))
    with pytest.raises(HTTPException) as error:
        approve({Q: answer}, {Q: answer})
    assert error.value.status_code == 422
    assert stored()["fields"][0]["value"] == answer
    assert "approved" not in stored()


def test_unapproved_essay_stays_off_the_live_form():
    add(field(value=TEXT, essay={"status": "ready", "draft": TEXT}))
    page = main.PageFields(job_id="t:1", fields=[main.PageField(ref="1", label=Q, tag="textarea")])
    assert main.autofill_resolve(page)["values"] == {}
    main.save_edits("t:1", main.Edits(values={Q: "Mine"}, confirmed={Q: "Mine"}))
    assert main.autofill_resolve(page)["values"] == {"1": "Mine"}


def test_concurrent_writes_do_not_lose_each_other():
    add(field())
    db.update_draft("t:1", lambda d: d.update(n=0))
    ts = [threading.Thread(target=lambda: [db.update_draft("t:1", lambda d: d.update(n=d["n"] + 1)) for _ in range(20)])
          for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert stored()["n"] == 80


def test_optional_essay_with_site_error_is_never_silently_removed():
    add(field(required=False, value=TEXT, error="site changed answer", essay={"status": "ready", "draft": TEXT}))
    with pytest.raises(HTTPException) as error:
        approve({Q: TEXT}, {Q: TEXT})
    assert error.value.status_code == 422
    assert "approved" not in stored()


@pytest.mark.parametrize("value", ["", "resume", "filename.pdf"])
def test_required_transcript_cannot_be_approved_with_a_placeholder(value):
    upload = field(kind="file", source="file", route="fact", value="")
    add(upload)
    assert main.get_draft("t:1")["missing"] == 1
    with pytest.raises(HTTPException) as exc:
        approve({Q: value}, {})
    assert exc.value.status_code == 422
    assert "approved" not in stored()


def test_optional_files_and_verified_resume_are_complete():
    fields = [field(kind="file", source="resume", value="resume"), field(kind="file", source="file", required=False)]
    assert essay_flow.count_missing({"fields": fields}) == 0
    fields[0]["error"] = "Upload failed"
    assert essay_flow.count_missing({"fields": fields}) == 1


def test_repeated_questions_never_share_values():
    add(field(value="first"), field(fkey="second", value="second"))
    page = main.PageFields(job_id="t:1", fields=[main.PageField(ref="1", label=Q, tag="textarea")])
    assert main.autofill_resolve(page)["values"] == {}
    assert main._drafted_values("t:1") == {}
    page.fields = [main.PageField(ref=str(i), label="First name" + suffix, value="Sam")
                   for i, suffix in enumerate(["", " *"])]
    assert main.autofill_resolve(page)["values"] == {}
    assert main.autofill_remember(page)["saved"] == 0
