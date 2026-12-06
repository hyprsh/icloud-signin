import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from icloud_signin.config import Config

FAKE = Path(__file__).with_name("fake_icloudpd.py")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class AppTest(unittest.TestCase):
    """A Config for alice, who uses Advanced Data Protection, and bob, who
    doesn't, with icloudpd swapped for the fake."""

    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        for user in ("alice", "bob"):
            (tmp / "secrets" / user).mkdir(parents=True)
            (tmp / "secrets" / user / "apple-id").write_text(f"{user}@example.com\n")
            (tmp / "secrets" / user / "apple-password").write_text(f"{user}-secret-pw\n")
        port = free_port()
        self.args_file = tmp / "args.json"
        os.environ.update(FAKE_PORT=str(port), FAKE_ARGS=str(self.args_file))
        self.config = Config(
            users=["alice", "bob"],
            adp_users=["alice"],
            secrets=tmp / "secrets",
            state=tmp / "state",
            photos=tmp / "photos",
            mirror=tmp / "mirror",
            runs=tmp / "runs",
            page_url="https://icloud.example.com",
            icloudpd=[sys.executable, str(FAKE)],
            webui=f"http://127.0.0.1:{port}",
        )

    def apple(self, mode):
        """How the fake Apple account behaves for the next icloudpd."""
        os.environ["FAKE_ICLOUDPD"] = mode

    def icloudpd_args(self):
        return json.loads(self.args_file.read_text())


class PageTest(AppTest):
    """The page's server, running on a free port."""

    def setUp(self):
        super().setUp()
        from icloud_signin.page import make_server

        self.server = make_server(self.config, "127.0.0.1", 0)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.signins.cancel)

    def get(self, path):
        with urlopen(self.url + path) as response:
            return response.status, response.read().decode()

    def post(self, path, body):
        request = Request(
            self.url + path,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request) as response:
                return response.status, json.loads(response.read())
        except HTTPError as error:
            return error.code, json.loads(error.read())

    def status(self, user="alice"):
        _, body = self.get("/api/status")
        return json.loads(body)[user]["photos"]
