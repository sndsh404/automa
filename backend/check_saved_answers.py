"""Read-only check for essays and profile facts that were mixed up before question routing existed.

Run from backend/:  python check_saved_answers.py
Lists saved profile answers that look like essays or came from a misread question, and open drafts with a profile fact in an essay question.
It opens the database read-only and changes nothing; you decide what to fix. The output is personal: don't commit it.
"""
import json
import sqlite3
import sys
from pathlib import Path

from app import answers, config, questions

KEYS = {key for key, _, _ in answers.CANONICAL}


def _open(path: Path) -> sqlite3.Connection:
    c = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def long_facts(c: sqlite3.Connection) -> list[dict]:
    """Saved answers shared by every company that are too long to be a profile fact."""
    rows = c.execute("SELECT key, question, answer FROM answers WHERE length(answer) > ? ORDER BY key",
                     (questions.LONG_ANSWER,)).fetchall()
    return [dict(r) for r in rows if r["key"].split(":")[0] in KEYS]


def misread(c: sqlite3.Connection) -> list[dict]:
    """Shared facts last saved from a question that asked something else ("authorized without sponsorship?")."""
    return [dict(r) for r in c.execute("SELECT key, question, answer FROM answers WHERE answer <> '' ORDER BY key")
            if answers.misread(r["key"], r["question"] or "")]


def misfilled(c: sqlite3.Connection) -> list[dict]:
    """Fields of drafts awaiting review that hold a non-essay value but now ask for your own words."""
    rows = c.execute("SELECT a.job_id, a.draft, j.company FROM applications a JOIN jobs j ON j.id=a.job_id "
                     "WHERE a.status='needs_review' ORDER BY j.company").fetchall()
    out = []
    for r in rows:
        for f in json.loads(r["draft"] or "{}").get("fields", []):
            if f.get("value") and f.get("source") != "essay" and f["kind"] != "file":
                # rules only, so nothing here opens the database for writing: unsure with a keyword = yours
                route = f.get("route") or questions.by_rules(f["label"], f["kind"], f.get("options"))
                if route in questions.YOURS or (route == "unsure" and answers.canonical_key(f["label"])[0]):
                    out.append({"job_id": r["job_id"], "company": r["company"], "label": f["label"],
                                "value": f["value"], "route": "ask_user" if route == "unsure" else route})
    return out


def main() -> None:
    if not config.DB_PATH.exists():
        sys.exit(f"No database at {config.DB_PATH}")
    c = _open(config.DB_PATH)
    try:
        facts, wrong, fields = long_facts(c), misread(c), misfilled(c)
    finally:
        c.close()
    print(f"Saved profile answers longer than {questions.LONG_ANSWER} characters: {len(facts)}")
    for r in facts:
        print(f"  [{r['key']}] {r['question']}\n      {r['answer'][:200]!r}")
    print(f"\nSaved facts that came from a different question (now ignored; the Inbox asks again where it can): {len(wrong)}")
    for r in wrong:
        print(f"  [{r['key']}] {r['question']}\n      {r['answer'][:200]!r}")
    print(f"\nOpen drafts with a profile fact where your own words belong: {len(fields)}")
    for f in fields:
        print(f"  {f['company']} ({f['job_id']}) -> {f['route']}\n      Q: {f['label']}\n      A: {f['value'][:200]!r}")
    print("\nNothing was changed.")


if __name__ == "__main__":
    main()
