"""One checklist per application, kept inside its existing Action Center task."""
import json
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from . import db


class Issue(BaseModel, extra="forbid"):
    kind: Literal["missing", "selection", "documents", "failed", "consent", "login",
                  "verification", "captcha", "embedded", "manual"]
    label: str = Field(min_length=1, max_length=140)


class Report(BaseModel, extra="forbid"):
    job_id: str = Field(min_length=1, max_length=512)
    step: str = Field(pattern=r"^[a-z0-9_-]{1,64}$")
    total: int = Field(ge=0, le=2000)
    complete: int = Field(ge=0, le=2000)
    issues: list[Issue] = Field(max_length=250)

    @model_validator(mode="after")
    def consistent(self):
        if self.complete > self.total or self.total - self.complete > len(self.issues):
            raise ValueError("Invalid field counts")
        return self


def draft_checklist(draft):
    from .essay_flow import complete
    fields = [f for f in draft.get("fields", []) if f.get("required")]
    issues = []
    for f in fields:
        if not complete(f, f.get("value") or ""):
            kind = ("documents" if f["kind"] == "file" else "failed" if f.get("error")
                    else "selection" if f.get("options") else "missing")
            issues.append({"kind": kind, "label": f["label"][:140]})
    done = len(fields) - len(issues)
    if draft.get("captcha"):
        issues.append({"kind": "captcha", "label": "Check site verification"})
    return {"draft": {"total": len(fields), "complete": done, "issues": issues}} if issues else {}


def update(report: Report):
    with db.conn() as c:
        c.execute("BEGIN IMMEDIATE")
        job = c.execute("SELECT j.company,j.title,a.status FROM jobs j JOIN applications a ON a.job_id=j.id "
                        "WHERE j.id=?", (report.job_id,)).fetchone()
        if not job or job["status"] not in ("manual", "needs_review", "failed", "needs_input"):
            return None
        task = c.execute("SELECT * FROM inbox WHERE job_id=? AND resolved=0 AND kind IN "
                         "('manual_step','review_draft') ORDER BY id DESC LIMIT 1", (report.job_id,)).fetchone()
        if not task and not report.issues:
            return None
        payload = json.loads(task["payload"] or "{}") if task else {"finish_reason": "form", "standalone": True}
        steps = payload.setdefault("steps", {})
        had_issues = any(s["issues"] for s in steps.values())
        if report.total and not any(i.kind in ("login", "embedded") for i in report.issues):
            steps.pop("draft", None)  # Only a rendered form supersedes the draft snapshot.
        if report.issues:
            if report.step not in steps and len(steps) >= 50:
                raise ValueError("Too many steps")
            steps[report.step] = report.model_dump(exclude={"job_id", "step"})
        elif report.total:
            steps.pop(report.step, None)
        else:
            return None  # A loading screen cannot verify completion.
        if task:
            item = task["id"]
            c.execute("UPDATE inbox SET payload=?,resolved=? WHERE id=?",
                      (json.dumps(payload), int(not steps and payload.get("standalone", False)), item))
        else:
            item = c.execute("INSERT INTO inbox(kind,job_id,title,body,payload,created_at) "
                             "VALUES('manual_step',?,?,?,?,?)", (report.job_id, "Finish application",
                             "Review the remaining fields on the site.", json.dumps(payload), db.now())).lastrowid
        return dict(item=item, company=job["company"], title=job["title"], alert=not had_issues and bool(report.issues),
                    count=sum(len(s["issues"]) for s in steps.values()))
