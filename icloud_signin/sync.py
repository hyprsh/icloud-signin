"""The nightly copy of one user's iCloud Photos. It never waits for a code: an
expired login stops it, and its last line says how to renew the login.

Each night goes into the record's runs, with what it downloaded and what
failed, and a finished copy counts the whole library, for the page's
dashboard. While it runs, the record's current run shows its progress."""

import os
import signal
import sys
import time

from icloud_signin import records
from icloud_signin.icloudpd import Icloudpd

EXPIRED = 75
# The nights the dashboard shows, and the errors kept for each.
RUNS = 30
ERRORS = 5
VIDEOS = (".mov", ".mp4", ".m4v")


def run(config, user, poll=1.0):
    # systemd stops the job with SIGTERM, which podman passes on. As the
    # container's first process, Python would ignore it without a handler.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    record = records.read(config, user, "sync")
    night = {"started_at": records.now(), "new": 0, "failed": 0, "errors": []}
    records.write(config, user, "sync", {**record, "state": "syncing", "current": night})
    try:
        return _sync(config, user, record, night, poll)
    except BaseException:
        finish(config, user, record, night, "failed")
        raise


def finish(config, user, record, night, state):
    night.update(state=state, finished_at=records.now())
    record.update(state=state, finished_at=night["finished_at"], current=None)
    record["runs"] = (record.get("runs", []) + [night])[-RUNS:]
    records.write(config, user, "sync", record)


def _sync(config, user, record, night, poll):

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
        return _watch(config, user, record, night, run, poll)
    finally:
        run.stop()


def _watch(config, user, record, night, run, poll):
    while run.exit_code() is None:
        status = run.webui()
        if status and status["status"] in ("need_mfa", "need_password"):
            run.stop()
            finish(config, user, record, night, "expired")
            print(
                f"{user}'s iCloud Photos login has expired. Renew it at {config.page_url}/?user={user}, "
                f'or with POST {config.page_url}/api/signin {{"user": "{user}", "service": "photos"}}, '
                f"then POST /api/code with the code from {user}'s iPhone.",
                flush=True,
            )
            return EXPIRED
        if count(night, run):
            records.write(config, user, "sync", {**record, "state": "syncing", "current": night})
        time.sleep(poll)

    code = run.wait()
    count(night, run)
    if code == 0:
        record.update(last_sync=records.now(), library=library(config.photos))
    finish(config, user, record, night, "ok" if code == 0 else "failed")
    return code


def count(night, run):
    """Brings the night's counts up to icloudpd's log, and says whether they
    changed."""
    new, errors = run.downloaded, run.errors[:ERRORS]
    changed = (new, len(run.errors)) != (night["new"], night["failed"])
    night.update(new=new, failed=len(run.errors), errors=errors)
    return changed


def library(folder):
    photos = videos = size = 0
    for root, _, names in os.walk(folder):
        for name in names:
            size += os.path.getsize(os.path.join(root, name))
            if name.lower().endswith(VIDEOS):
                videos += 1
            else:
                photos += 1
    return {"photos": photos, "videos": videos, "bytes": size}
