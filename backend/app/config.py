import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

DATA = ROOT / "data"
RESUMES = DATA / "resumes"
SCREENSHOTS = DATA / "screenshots"
for d in (DATA, RESUMES, SCREENSHOTS):
    d.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA / "automa.db"
PROFILE_PATH = DATA / "profile.json"
# Defaults only: data/profile.json (resume.master_docx, resume.variants) names your real files.
MASTER_RESUME = ROOT / "resume" / "resume.docx"
NEURO_RESUME = ROOT / "resume" / "resume_neuro.docx"  # one of the track versions (profile resume.variants)

API_TOKEN = os.getenv("AUTOMA_API_TOKEN", "")
DAILY_TARGET = int(os.getenv("AUTOMA_DAILY_TARGET", "8"))  # fewer, better: focus beats volume
AUTOPILOT_MIN_SCORE = float(os.getenv("AUTOMA_AUTOPILOT_MIN_SCORE", "70"))
# focus lanes 1-4 (matching.PREF_LABEL): drafted from this score up
AUTOPILOT_LANE_MIN_SCORE = float(os.getenv("AUTOMA_AUTOPILOT_LANE_MIN_SCORE", "35"))
# Postings this new go first in the deck and in autopilot, with a phone alert: the first applicants get read,
# the ones 40 days later mostly don't (your median was 41 days after posting, Nov-Dec 2026)
FRESH_HOURS = float(os.getenv("AUTOMA_FRESH_HOURS", "168"))  # a week: posted this week is priority #1
AUTOPILOT_MAX_TIER = int(os.getenv("AUTOMA_AUTOPILOT_MAX_TIER", "2"))  # 1 focus, 2 smaller cos, 3 big names (star only)
# Companies with no per-company cap: apply to every role there that fits (your dream company)
UNCAPPED = {c.strip().lower() for c in os.getenv("AUTOMA_UNCAPPED", "neuralink").split(",") if c.strip()}
MAX_PER_COMPANY = int(os.getenv("AUTOMA_MAX_PER_COMPANY", "2"))  # TikTok = ByteDance, Amazon Science = Amazon
MAX_BACKLOG = int(os.getenv("AUTOMA_MAX_BACKLOG", "25"))  # autopilot pauses while this many drafts wait on you

NTFY_TOPIC = os.getenv("NTFY_TOPIC", "")
