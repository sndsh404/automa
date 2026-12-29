"""Your profile: identity, links, addresses, work authorization, interests.

Your real values live in data/profile.json (git-ignored) and are edited from the phone (Profile tab).
The defaults below are a blank template so no personal details are committed.
"""
import json

from .config import MASTER_RESUME, NEURO_RESUME, PROFILE_PATH

DEFAULT_PROFILE = {
    "name": {"first": "", "last": "", "preferred": ""},
    "email": "",
    "phone": "",
    "links": {
        "linkedin": "",
        "github": "",
        "website": "",
        "project": "",  # your main project's page, for "portfolio / other link" fields
        "other": [],
    },
    # Mailing/display location is used by default. The precise address is only
    # used when a form explicitly asks for a street address.
    "addresses": {
        "default": {"city": "", "state": "", "country": "United States", "zip": ""},
        "precise": {"street": "", "city": "", "state": "", "zip": "", "country": "United States"},
    },
    "education": {
        "school": "",
        "school_short": "",  # e.g. "MIT": spots alumni and goes into outreach notes
        "degree": "",
        "major": "",
        "gpa": "",
        "start": "",
        "graduation": "2028-05",  # YYYY-MM, the default on forms
        # Other dates you could graduate on (heavier or lighter course loads). A posting whose graduation
        # window only fits one of them gets that one on its application.
        "graduation_options": [],
        "year": "",
    },
    # A few sentences about you for the idea generator and outreach drafts: year, major, focus, what you build.
    "about": "",
    # One line for outreach notes, e.g. "I built X, a Y that does Z".
    "pitch": "",
    "focus": "ML",  # "I'm a ... focused on <focus>"
    # Extra rules for the idea lists, e.g. funded competitors to route around and your main project's plan.
    "ideas_context": "",
    "languages": [{"language": "English", "fluent": True, "level": "fluent"}],
    "work_auth": {
        "status": "",
        "authorized_for_internship": True,
        "cpt_note": "",
    },
    "interests": {
        # weight 0-3: how much to boost postings matching these terms
        "brain-computer interface": 3, "bci": 3, "neurotech": 3, "computational neuroscience": 3,
        "neuroscience": 3, "neural": 2, "eeg": 3, "neuroimaging": 2, "cognitive": 2,
        "machine learning": 2, "deep learning": 2, "ai": 1, "ml": 1, "research": 2,
        "computer vision": 1, "accessibility": 2, "assistive": 2, "health": 1, "medical": 1,
        "llm": 1, "agents": 1, "mlops": 1, "backend": 1, "infrastructure": 1,
    },
    "preferences": {
        "terms": ["Summer 2027", "Winter 2027", "Spring 2027", "Fall 2027"],
        "remote_ok": True,
        "locations_preferred": ["San Francisco", "Bay Area", "San Jose", "Berkeley", "Palo Alto",
                                "Mountain View", "Remote", "Boston", "Cambridge", "New York", "Seattle"],
        "exclude_keywords": ["senior", "staff", "principal", "phd intern", "mba"],
        "include_research_programs": True,
        "include_fellowships": True,
        # Companies with a direct line from your school (partners, alumni). Ranked well above the rest,
        # and searched for by name on LinkedIn so their postings are found at all.
        # e.g. {"company": "Acme Robotics", "why": "alumni from your school work there"}
        "connections": [],
        # Cities a short commute from you: small local companies there get a small nudge.
        "near_school": [],
    },
    "resume": {
        "master_docx": str(MASTER_RESUME),
        "max_pages": 2,
        # Same resume, different emphasis. A job uses the variant whose ranks hold its place on your role list
        # (matching.PREF_LABEL); a job off the list uses the first variant whose keywords it mentions; otherwise
        # master_docx. data/profile.json adds the health, physics, math and ml versions.
        "variants": {
            "neuro": {
                "docx": str(NEURO_RESUME),
                "ranks": [1, 2, 5, 5.5],  # biosignal, audio / DSP, BCI, ML on signals
                "keywords": ["neuro", "brain", "bci", "emg", "eeg", "biosignal", "electrophysiolog", "speech",
                             "assistive", "accessibility", "prosthe", "wearable", "biomedical", "cognitive",
                             "human-computer", "hci", "signal processing"],
            },
        },
    },
}


def load() -> dict:
    if PROFILE_PATH.exists():
        saved = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
        return _merge(DEFAULT_PROFILE, saved)
    save(DEFAULT_PROFILE)
    return json.loads(json.dumps(DEFAULT_PROFILE))


def resume_paragraphs(path: str | None = None) -> list[str]:
    """The resume's non-empty paragraphs, or [] while none is set up yet (a new install runs without one)."""
    import docx
    from pathlib import Path
    f = Path(path or load()["resume"]["master_docx"])
    if not f.is_file():
        return []
    return [x.text for x in docx.Document(str(f)).paragraphs if x.text.strip()]


def save(profile: dict) -> None:
    PROFILE_PATH.write_text(json.dumps(profile, indent=2), encoding="utf-8")


def update(patch: dict) -> dict:
    p = _merge(load(), patch)
    save(p)
    return p


def _merge(base: dict, patch: dict) -> dict:
    out = json.loads(json.dumps(base))
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out
