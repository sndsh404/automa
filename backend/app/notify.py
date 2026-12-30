"""Push to your phone: Expo push (the app's own notifications, needs a development build) and ntfy.sh."""
import logging
from urllib.parse import quote

import httpx

from . import config, db

log = logging.getLogger("automa.notify")


def register_device(token: str) -> None:
    with db.conn() as c:
        c.execute("INSERT OR IGNORE INTO devices(token,created_at) VALUES(?,?)", (token, db.now()))


def send(title: str, body: str, data: dict | None = None, urgent: bool = False) -> None:
    data = data or {}
    with db.conn() as c:
        tokens = [r["token"] for r in c.execute("SELECT token FROM devices")]
    if tokens:
        msgs = [{"to": t, "title": title, "body": body, "data": data, "sound": "default",
                 "priority": "high" if urgent else "default"} for t in tokens]
        _post("https://exp.host/--/api/v2/push/send", json=msgs)
    if config.NTFY_TOPIC:
        headers = {"Title": title.encode("ascii", "ignore").decode(), "Priority": "high" if urgent else "default",
                   "Tags": "briefcase"}
        # Tapping the ntfy notification opens the automa app (deep link scheme from app.json).
        tab = data.get("tab")
        if tab:
            headers["Click"] = f"automa://{tab}" + (f'?job={quote(data["job_id"], safe="")}' if data.get("job_id") else "")
            if data.get("job_id") and data.get("item_id"):
                headers["Click"] += "&item=" + quote(data["item_id"], safe="")
        _post(f"https://ntfy.sh/{config.NTFY_TOPIC}", content=body.encode(), headers=headers)


def _post(url: str, **kw) -> None:
    try:
        httpx.post(url, timeout=15, **kw).raise_for_status()
    except httpx.HTTPError as e:
        log.warning("notify failed %s: %s", url, e)
