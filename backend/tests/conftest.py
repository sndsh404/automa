"""Point the app at throwaway files before any module opens them: recruiter.py writes to the database on import,
so patching db.DB_PATH inside a test is too late to protect your real data."""
import tempfile
from pathlib import Path

from app import config

_tmp = tempfile.TemporaryDirectory(prefix="automa-tests-")
config.DB_PATH = Path(_tmp.name) / "automa.db"
config.PROFILE_PATH = Path(_tmp.name) / "profile.json"
