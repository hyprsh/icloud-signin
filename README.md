# icloud-signin

A small page and JSON API to renew [icloudpd](https://github.com/icloud-photos-downloader/icloud_photos_downloader)'s iCloud logins with only the code from the iPhone, and the nightly sync that uses them. It's built for a home server, where it's reachable from the LAN and the tailnet only.

The image bundles a pinned icloudpd and has two commands:

- `serve` (the default): the page and the API on port 8000.
- `sync <user>`: one user's nightly copy of iCloud Photos into `/photos`, in copy mode (nothing is ever deleted), as originals with Live Photo videos, in `YYYY/MM/` folders, with `--ignore-indexing-state`, because iCloud may keep reporting a library as indexing while it lists fine. It never waits for a code, though Apple may push one to the iPhone on the night the login expires, because icloudpd asks for it before it knows nobody's there. When the login has expired it exits with 75, and its last line names the user and says how to renew the login. Any other failure exits with icloudpd's code.

The page opens on a choice of user, which the browser remembers; **Switch** changes it, and `/?user=<user>` opens one directly. Each user's page shows first whether everything was copied, or the one thing to do: sign in, or enter the code. **Details** shows the rest: their login, the size of their copy, the last night's copy with any files it couldn't download and why, the last 14 nights, a history, and the last copies' logs. It installs to the home screen as an app.

A device can turn on notifications for a user on their dashboard: when a sync finds the user's login expired, the page sends one Web Push to each of their devices, which opens their dashboard. On an iPhone, push works once the page is on the Home Screen (iOS 16.4 or later). The page makes its VAPID key on first start, in `/state/vapid-key.pem`, and keeps each user's devices in `/state/<user>/push.json`. Pushes go out to the devices' push services, so the container needs to reach the internet.

Both drive icloudpd through its WebUI on the container's own `127.0.0.1:8080`, which is never published. That port is fixed, so the page lets only one sign-in wait for a code at a time.

## Running it

| Mount or variable | What it is |
|---|---|
| `ICLOUD_USERS` | The users, space-separated, e.g. `alice bob` |
| `ICLOUD_ADP_USERS` | The users with Advanced Data Protection, space-separated. Their sign-ins and syncs run icloudpd with `--adp-web-access`, and the others' without it, because their consent never comes and the sign-in would time out |
| `PAGE_URL` | The page's address, for the expired-login message |
| `/secrets/<user>/apple-id`, `/secrets/<user>/apple-password` | Each user's Apple ID and its password |
| `/state` | The icloudpd session (`/state/session`) and each user's sync and sign-in records. It gives full access to the accounts: keep it root-only, and shared between `serve` and `sync` |
| `/mirror` | Optional, read-only: `<user>.json`, the nightly copy of the user's mail, contacts and calendars, which another job writes (below) |
| `/runs` | Optional, writable: where **Run now** leaves `<user>-<job>`, `job` being `photos` or `mirror`, for the host to start that copy and remove the file (below) |
| `/photos` | `sync` only: where the user's photos go |

Each user turns on *Settings > [name] > iCloud > Access iCloud Data on the Web* on their iPhone. With Advanced Data Protection, they also approve the first sign-in there.

## API

There's no login: anyone who reaches the page can read the status and start a sign-in, but finishing one needs the code from the user's iPhone. No answer contains a password, cookie or token. POSTs take JSON with `Content-Type: application/json`.

- `GET /api/status`: `{"<user>": {"photos": {"state", "last_sync", "login_expiry"}}}`. `state` is `ok`, `expired`, `awaiting_code`, `syncing` or `failed` (the last sync failed for another reason than the login). `login_expiry` is an estimate: two months after the last sign-in with a code.
- `GET /api/stats`: `{"<user>": {"photos": {"library", "runs", "current"}, "mirror": {"runs"}}}`. `library` is `{"photos", "videos", "bytes"}` as of the last good sync, or `null`. `runs` are the last 30 nights, oldest first, each `{"started_at", "finished_at", "state", "new", "failed", "errors"}`: `state` is `ok`, `expired` or `failed`, `new` the files downloaded, `failed` the files that weren't, and `errors` the first five reasons. `current` is the sync running now, or `null`: its counts so far, `checked` and `total` (the items icloudpd has checked, of the library's total), `last_file`, and `log`, icloudpd's last five lines. A finished night keeps `bytes`, `checked` and `total`. `mirror` is the mail, contacts and calendars record (below), with no runs when there's none, and `jobs` the host's `jobs.json` for the user (below), with its `updated_at`.
- `GET /api/logs?user=<user>`: `{"photos", "mirror"}`, the last lines of the user's last Photos copy and of the host's `/mirror/<user>.log`, the last mail, contacts and calendars copy's log, if it writes one. The page loads them behind its Logs button.
- `GET /api/events`: the status and the stats as server-sent events, `{"status", "stats"}` each time either changes. The page listens to it.
- `POST /api/push` with `{"user", "subscription"}`, the browser's push subscription: that device gets the user's notification when their login expires. `POST /api/push/remove` with `{"user", "endpoint"}` turns it off, and `POST /api/push/test` with `{"user"}` sends a test to each of the user's devices.
- `POST /api/run` with `{"user", "job"}`, `job` being `photos` or `mirror`: asks the host to start that copy now, and answers `202` with `{"requested": true}`. It answers `409` while `jobs.json` shows the job running, and `404` without `/runs`. `GET /api/stats` has `can_run` in each user's `jobs`.
- `POST /api/signin` with `{"user", "service": "photos"}`: Apple pushes a code to the user's devices, and the answer's `state` is `awaiting_code`. A login that's still good answers `ok` without a code.
- `POST /api/code` with `{"user", "service": "photos", "code"}`: completes the sign-in within a few minutes of `signin`, and answers `ok`. With Advanced Data Protection, the first sign-in also waits up to two minutes for the iPhone to allow access.

An error answers with `error`, a sentence to show the person, next to the current state: `400` for a wrong code (send it again) or a bad request, `409` when another user's sign-in is waiting, the user's nightly copy is running, or no sign-in is waiting for this code (start again), `502` when Apple refused the sign-in, `504` when icloudpd didn't finish.

## The mail, contacts and calendars record

`/mirror/<user>.json` is `{"runs": [...]}`, the last nights, oldest first, each `{"started_at", "finished_at", "mail": {"state", "messages", "bytes"}, "contacts": {"state", "contacts"}, "calendars": {"state", "calendars", "events"}}`, where each `state` is `ok` or `failed`. While the copy runs, `current` is `{"started_at", "part"}`, with the part it's on, such as `mail` or `dav`. `GET /api/stats` passes it on as each user's `mirror`, and the dashboard shows it.

`/mirror/jobs.json`, also optional, is the host's view of each user's jobs, written every minute or so: `{"updated_at", "users": {"<user>": {"photos", "mirror"}}}`, each job `{"state", "status", "last_start", "last_end", "next"}`, with systemd's state, the last exit status, and the times. The dashboard shows each job's line, and says when the file is over five minutes old. No user can be called `jobs`.

With `/runs` mounted, each job's line has **Run now**. It leaves an empty file `/runs/<user>-<job>`, and the host starts that job and removes the file, for example with a systemd path unit on `PathExists=`. The button says Starting… until `jobs.json` shows the job running, for at most two minutes.

## Development

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m unittest
docker build -t icloud-signin .
```

The tests run against `tests/fake_icloudpd.py`, a stand-in for icloudpd's WebUI and exit codes. Every push to `main` publishes `ghcr.io/hyprsh/icloud-signin:latest`.
