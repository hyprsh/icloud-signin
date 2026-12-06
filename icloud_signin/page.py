"""The sign-in page and its JSON API. No login: it's meant to be reachable
from the LAN and the tailnet only, and finishing a sign-in needs the code
from the user's iPhone. No answer carries a password, cookie or token."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import urlsplit

from icloud_signin import records
from icloud_signin.signin import SignInError, SignIns

SERVICES = ["photos"]

# The page's app manifest and icons, which make it installable.
STATIC = {
    "/manifest.webmanifest": "application/manifest+json",
    "/icon-180.png": "image/png",
    "/icon-512.png": "image/png",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "icloud-signin"

    def do_GET(self):
        # /?user=<user> opens that user's dashboard.
        path = urlsplit(self.path).path
        if path == "/":
            # The status and stats come inline, so the page shows them
            # without waiting for more requests.
            page = files("icloud_signin").joinpath("page.html").read_text()
            for name, data in (("{{STATUS}}", self.status()), ("{{STATS}}", self.stats())):
                page = page.replace(name, json.dumps(data).replace("</", "<\\/"))
            self.reply(200, page.encode(), "text/html; charset=utf-8")
        elif path in STATIC:
            self.reply(200, files("icloud_signin").joinpath(path[1:]).read_bytes(), STATIC[path])
        elif path == "/api/status":
            self.json(200, self.status())
        elif path == "/api/stats":
            self.json(200, self.stats())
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
        nights' copies, oldest first, with the one running now."""
        result = {}
        for user in self.server.config.users:
            sync = records.read(self.server.config, user, "sync")
            current = sync.get("current") if sync.get("state") == "syncing" else None
            result[user] = {"photos": {"library": sync.get("library"), "runs": sync.get("runs", []), "current": current}}
        return result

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
    return server
