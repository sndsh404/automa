"""Windowless server launcher (used by the auto-start task). Logs go to data/server.log."""
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parent
log = open(ROOT.parent / "data" / "server.log", "a", buffering=1, encoding="utf-8")
sys.stdout = sys.stderr = log  # pythonw has no console

if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    uvicorn.run("app.main:app", host="0.0.0.0", port=8787, log_config=None)
