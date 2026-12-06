"""The nightly copy of one user's iCloud Photos. It never waits for a code: an
expired login stops it, and its last line says how to renew the login."""

import signal
import sys
import time

from icloud_signin import records
from icloud_signin.icloudpd import Icloudpd

EXPIRED = 75


def run(config, user, poll=1.0):
    # systemd stops the job with SIGTERM, which podman passes on. As the
    # container's first process, Python would ignore it without a handler.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    record = records.read(config, user, "sync")
    records.write(config, user, "sync", {**record, "state": "syncing"})
    try:
        return _sync(config, user, record, poll)
    except BaseException:
        records.write(config, user, "sync", {**record, "state": "failed", "finished_at": records.now()})
        raise


def _sync(config, user, record, poll):

    run = Icloudpd(
        config,
        user,
        "--directory", str(config.photos),
        "--folder-structure", "{:%Y/%m}",
        # Originals, and Live Photos' videos, which icloudpd downloads by
        # default. Copy mode: nothing here deletes, in iCloud or in the copy.
        "--size", "original",
        "--live-photo-size", "original",
        # iCloud may keep reporting a library as indexing while it lists
        # fine. Copy mode makes that safe: what a night misses, the next
        # night's listing picks up.
        "--ignore-indexing-state",
    )
    try:
        return _watch(config, user, record, run, poll)
    finally:
        run.stop()


def _watch(config, user, record, run, poll):
    while run.exit_code() is None:
        status = run.webui()
        if status and status["status"] in ("need_mfa", "need_password"):
            run.stop()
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
