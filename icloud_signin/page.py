"""The sign-in page and its JSON API. No login: it's meant to be reachable
from the LAN and the tailnet only, and finishing a sign-in needs the code
from the user's iPhone. No answer carries a password, cookie or token."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files

from icloud_signin import records
from icloud_signin.signin import SignInError, SignIns

SERVICES = ["photos"]


class Handler(BaseHTTPRequestHandler):
    server_version = "icloud-signin"

    def do_GET(self):
        if self.path == "/":
            self.reply(200, files("icloud_signin").joinpath("page.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/status":
            self.json(200, self.status())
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
