"""Programs that open on a yearly cycle (research programs, fellowships, underclassman internships).

Month estimates come from past cycles and MUST be verified - `verify` stays True until you
confirm in the app. The daily check fetches each page and alerts you when it changes, which is
usually the moment an application opens. Add your own entries from the phone (Upcoming tab).
"""
import hashlib
import re
from datetime import date

import httpx

from . import db, notify

PROGRAMS = [
    # name, url, typical open month, typical deadline month, international eligibility note
    ("Kempner Institute (Harvard) undergraduate summer research", "https://kempnerinstitute.harvard.edu/", 12, 2,
     "Check eligibility for international students on the program page"),
    ("Allen Institute summer internships", "https://alleninstitute.org/careers/", 11, 2, "Usually open to F-1 (verify)"),
    ("HHMI Janelia Undergraduate Scholars", "https://www.janelia.org/you-janelia/students-postdocs/undergraduate-scholars-program", 10, 1, "Verify eligibility"),
    ("Cold Spring Harbor Undergraduate Research Program", "https://www.cshl.edu/education/undergraduate-research-program/", 10, 1, "Historically accepts international students (verify)"),
    ("Caltech SURF", "https://sfp.caltech.edu/undergraduate-research/programs/surf", 11, 2, "Verify eligibility for non-Caltech students"),
    ("Neuromatch Academy (comp neuro / deep learning)", "https://neuromatch.io/", 2, 3, "Global, online"),
    ("Neuralink internships", "https://neuralink.com/careers/", 9, 4, "Rolling; check posting"),
    ("Microsoft Explore", "https://careers.microsoft.com/students/us/en/usexploremicrosoftprogram", 8, 11, "Underclassmen"),
    ("Google ASDI (formerly STEP)", "https://buildyourfuture.withgoogle.com/programs/step/", 9, 10, "Underclassmen"),
    ("LinkedIn First Play", "https://careers.linkedin.com/pathways-programs/internships/Technical/first-play", 9, 11, "Underclassmen"),
    ("Palantir Path", "https://www.palantir.com/careers/students-and-early-talent", 8, 10, "Sophomores / juniors"),
    # NSF-funded REUs are almost always restricted to US citizens / permanent residents.
    # They are intentionally excluded; add specific non-NSF programs instead.
]


def _months_until(m: int, today: date) -> int:
    return (m - today.month) % 12


def list_upcoming(today: date | None = None) -> list[dict]:
    today = today or date.today()
    hashes = db.kv_get("upcoming_hashes", {})
    custom = db.kv_get("upcoming_custom", [])
    out = []
    for name, url, open_m, deadline_m, note in PROGRAMS + [tuple(c) for c in custom]:
        to_open, to_deadline = _months_until(open_m, today), _months_until(deadline_m, today)
        window_open = to_deadline < to_open or to_open == 0
        out.append({
            "name": name, "url": url, "note": note, "verify": True,
            "expected_open_month": open_m, "expected_deadline_month": deadline_m,
            "status": "likely open now" if window_open else f"expected to open in ~{to_open} mo",
            "months_to_deadline": to_deadline, "page_changed_at": hashes.get(url, {}).get("changed_at"),
        })
    return sorted(out, key=lambda x: (x["status"] != "likely open now", x["months_to_deadline"]))


def check_pages() -> int:
    """Fetch each program page; alert when its text changes (often = applications opened)."""
    hashes = db.kv_get("upcoming_hashes", {})
    changed = 0
    with httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": "automa-ai/0.1"}) as client:
        for p in list_upcoming():
            try:
                html = client.get(p["url"]).text
            except httpx.HTTPError:
                continue
            text = re.sub(r"\s+", " ", re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", html, flags=re.S))
            h = hashlib.sha1(text.encode()).hexdigest()
            prev = hashes.get(p["url"], {})
            if prev and prev.get("hash") != h:
                changed += 1
                hashes[p["url"]] = {"hash": h, "changed_at": db.now()}
                notify.send("Program page changed", f'{p["name"]} updated - applications may be open.',
                            {"url": p["url"]})
            elif not prev:
                hashes[p["url"]] = {"hash": h, "changed_at": None}
    db.kv_set("upcoming_hashes", hashes)
    return changed
