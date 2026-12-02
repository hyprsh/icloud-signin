"""The nightly copy of one user's iCloud Photos. It never waits for a code: an
expired login stops it, and its last line says how to renew the login."""

import time

from icloud_signin import records
from icloud_signin.icloudpd import Icloudpd

EXPIRED = 75


def run(config, user, poll=1.0):
    record = records.read(config, user, "sync")
    records.write(config, user, "sync", {**record, "state": "syncing"})

    run = Icloudpd(
        config,
        user,
        "--directory", str(config.photos),
        "--folder-structure", "{:%Y/%m}",
        # Originals, and Live Photos' videos, which icloudpd downloads by
        # default. Copy mode: nothing here deletes, in iCloud or in the copy.
        "--size", "original",
        "--live-photo-size", "original",
    )
    while run.exit_code() is None:
        status = run.webui()
        if status and status["status"] in ("need_mfa", "need_password"):
            run.stop()
            run.wait()
            records.write(config, user, "sync", {**record, "state": "expired", "finished_at": records.now()})
            print(
                f"{user}'s iCloud Photos login has expired. Renew it at {config.page_url}, "
                f'or with POST {config.page_url}/api/signin {{"user": "{user}", "service": "photos"}}, '
                f"then POST /api/code with the code from {user}'s iPhone.",
                flush=True,
            )
            return EXPIRED
        time.sleep(poll)

    code = run.wait()
    if code == 0:
        record.update(state="ok", last_sync=records.now())
    else:
        record.update(state="failed")
    records.write(config, user, "sync", {**record, "finished_at": records.now()})
    return code
