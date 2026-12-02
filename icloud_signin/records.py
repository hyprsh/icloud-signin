"""What the page and the nightly sync leave for each other in the state folder:
<user>/sync.json, written by the sync, and <user>/signin.json, by the page.
Each file has one writer."""

import json
import os
from datetime import datetime, timedelta, timezone

# Apple asks for a new code about every two months.
LOGIN_LIFETIME = timedelta(days=60)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read(config, user, name):
    try:
        return json.loads((config.state / user / f"{name}.json").read_text())
    except FileNotFoundError:
        return {}


def write(config, user, name, record):
    folder = config.state / user
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".{name}.json"
    tmp.write_text(json.dumps(record))
    os.replace(tmp, folder / f"{name}.json")


def photos_status(config, user):
    """ok, expired, failed or syncing, with the last good sync and the login's
    expected expiry. A sign-in after a sync that found the login expired
    makes the login good again."""
    sync = read(config, user, "sync")
    signin = read(config, user, "signin")
    signed_in_at = signin.get("signed_in_at")
    confirmed_at = signin.get("confirmed_at")

    if sync.get("state") == "syncing":
        state = "syncing"
    elif sync.get("state") == "expired" and (
        not confirmed_at or confirmed_at < sync["finished_at"]
    ):
        state = "expired"
    elif sync.get("state") == "failed":
        state = "failed"
    elif signed_in_at or sync.get("last_sync"):
        state = "ok"
    else:
        state = "expired"

    expiry = None
    if signed_in_at:
        expiry = (datetime.fromisoformat(signed_in_at) + LOGIN_LIFETIME).isoformat()
    return {"state": state, "last_sync": sync.get("last_sync"), "login_expiry": expiry}
