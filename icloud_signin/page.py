"""The sign-in page and its JSON API. No login: it's meant to be reachable
from the LAN and the tailnet only, and finishing a sign-in needs the code
from the user's iPhone. No answer carries a password, cookie or token."""

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import parse_qs, urlsplit

from icloud_signin import records
from icloud_signin.push import Push
from icloud_signin.signin import SignInError, SignIns

SERVICES = ["photos"]
# The copy jobs the host runs for each user, which the page can ask for.
JOBS = ["photos", "mirror"]

# The page's app manifest and icons, which make it installable, and the
# service worker that shows its push notifications.
STATIC = {
    "/sw.js": "text/javascript",
    "/manifest.webmanifest": "application/manifest+json",
    "/icon-180.png": "image/png",
    "/icon-512.png": "image/png",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "icloud-signin"

    def do_GET(self):
        # /?user=<user> opens that user's dashboard.
        url = urlsplit(self.path)
        path = url.path
        if path == "/":
            # The status and stats come inline, so the page shows them
            # without waiting for more requests.
            page = files("icloud_signin").joinpath("page.html").read_text()
            inline = (("{{STATUS}}", self.status()), ("{{STATS}}", self.stats()), ("{{VAPID}}", self.server.push.vapid.public_key))
            for name, data in inline:
                page = page.replace(name, json.dumps(data).replace("</", "<\\/"))
            self.reply(200, page.encode(), "text/html; charset=utf-8")
        elif path in STATIC:
            self.reply(200, files("icloud_signin").joinpath(path[1:]).read_bytes(), STATIC[path])
        elif path == "/api/status":
            self.json(200, self.status())
        elif path == "/api/stats":
            self.json(200, self.stats())
        elif path == "/api/events":
            self.events()
        elif path == "/api/logs":
            user = parse_qs(url.query).get("user", [None])[0]
            if user not in self.server.config.users:
                self.json(400, {"error": f"unknown user, one of: {', '.join(self.server.config.users)}"})
            else:
                self.json(200, self.logs(user))
        else:
            self.json(404, {"error": "not found"})

    def do_POST(self):
        # A JSON body needs a CORS preflight, so another site open in a
        # browser on the LAN can't start a sign-in.
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            self.json(415, {"error": "send JSON, with Content-Type: application/json"})
            return
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        except ValueError:
            self.json(400, {"error": "the body isn't JSON"})
            return

        config, signins = self.server.config, self.server.signins
        user, service = body.get("user"), body.get("service")
        if user not in config.users:
            self.json(400, {"error": f"unknown user, one of: {', '.join(config.users)}"})
            return
        if self.path.startswith("/api/push"):
            self.push(user, body)
            return
        if self.path == "/api/run":
            self.run(user, body.get("job"))
            return
        if service not in SERVICES:
            self.json(400, {"error": f"unknown service, one of: {', '.join(SERVICES)}"})
            return

        try:
            if self.path == "/api/signin":
                signins.start(user)
            elif self.path == "/api/code":
                signins.code(user, str(body.get("code", "")))
            else:
                self.json(404, {"error": "not found"})
                return
        except SignInError as error:
            self.json(error.status, {"error": str(error), **self.status()[user][service]})
            return
        self.json(200, self.status()[user][service])

    def push(self, user, body):
        """A device turns the user's notifications on or off, or asks for a
        test."""
        push = self.server.push
        if self.path == "/api/push":
            subscription = body.get("subscription")
            try:
                subscription = {
                    "endpoint": str(subscription["endpoint"]),
                    "keys": {"p256dh": str(subscription["keys"]["p256dh"]), "auth": str(subscription["keys"]["auth"])},
                }
            except (KeyError, TypeError):
                self.json(400, {"error": "send the browser's push subscription, with its endpoint and keys"})
                return
            push.subscribe(user, subscription)
            self.json(200, {"subscribed": True})
        elif self.path == "/api/push/remove":
            push.unsubscribe(user, body.get("endpoint"))
            self.json(200, {"subscribed": False})
        elif self.path == "/api/push/test":
            sent = push.send(user, "Notifications are on", "This device will hear when {name}'s iCloud Photos login expires.")
            if sent:
                self.json(200, {"sent": sent})
            else:
                self.json(409, {"error": f"none of {user}'s devices gets notifications. Turn them on first."})
        else:
            self.json(404, {"error": "not found"})

    def run(self, user, job):
        """Asks the host for one of the user's copies now: the page leaves a
        request in the runs folder, and the host starts the job and takes
        the request away."""
        config = self.server.config
        if job not in JOBS:
            self.json(400, {"error": f"unknown job, one of: {', '.join(JOBS)}"})
            return
        if not config.runs.is_dir():
            self.json(404, {"error": "this server doesn't start copies from the page."})
            return
        state = host_record(config, "jobs").get("users", {}).get(user, {}).get(job, {}).get("state")
        if state in ("active", "activating"):
            self.json(409, {"error": "that copy is running now."})
            return
        (config.runs / f"{user}-{job}").touch()
        self.json(202, {"requested": True})

    def status(self):
        config, signins = self.server.config, self.server.signins
        result = {}
        for user in config.users:
            photos = records.photos_status(config, user)
            if signins.waiting_for == user:
                photos["state"] = "awaiting_code"
            result[user] = {"photos": photos}
        return result

    def stats(self):
        """Each user's library, as of the last good copy, and their last
        nights' copies, oldest first, with the one running now. Then what
        the host writes to the mirror folder, if it does: the nights of
        their mail, contacts and calendars copy, and their jobs' health."""
        config = self.server.config
        jobs = host_record(config, "jobs")
        result = {}
        for user in config.users:
            sync = records.read(config, user, "sync")
            current = sync.get("current") if sync.get("state") == "syncing" else None
            mirror = host_record(config, user)
            result[user] = {
                "photos": {"library": sync.get("library"), "runs": sync.get("runs", []), "current": current},
                "mirror": {"runs": mirror.get("runs", []), "current": mirror.get("current")},
                "jobs": {"updated_at": jobs.get("updated_at"), "can_run": config.runs.is_dir(), **jobs.get("users", {}).get(user, {})},
            }
        return result

    def logs(self, user):
        """The last copies' logs: the Photos copy's, and the one the host
        writes for the mail, contacts and calendars copy, if it does."""
        try:
            mirror = (self.server.config.mirror / f"{user}.log").read_text(errors="replace").splitlines()[-200:]
        except FileNotFoundError:
            mirror = []
        return {"photos": records.read(self.server.config, user, "sync").get("log", []), "mirror": mirror}

    def events(self):
        """The status and stats each time they change, as server-sent
        events, with a comment every 15 seconds to keep the line open."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        last, quiet = None, 0.0
        try:
            while True:
                data = json.dumps({"status": self.status(), "stats": self.stats()})
                if data != last:
                    self.wfile.write(f"data: {data}\n\n".encode())
                    last, quiet = data, 0.0
                elif quiet >= 15:
                    self.wfile.write(b": still here\n\n")
                    quiet = 0.0
                self.wfile.flush()
                time.sleep(self.server.event_interval)
                quiet += self.server.event_interval
        except (BrokenPipeError, ConnectionResetError):
            pass

    def json(self, status, body):
        self.reply(status, json.dumps(body).encode(), "application/json")

    def reply(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def make_server(config, host, port):
    server = ThreadingHTTPServer((host, port), Handler)
    server.config = config
    server.signins = SignIns(config)
    server.push = Push(config)
    server.event_interval = 1.0
    return server


def host_record(config, name):
    try:
        return json.loads((config.mirror / f"{name}.json").read_text())
    except (FileNotFoundError, ValueError):
        return {}
