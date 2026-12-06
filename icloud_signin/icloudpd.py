"""One icloudpd process for one user, driven through its WebUI on 127.0.0.1.
Nothing outside the container reaches that port: it's never published."""

import json
import os
import subprocess
from collections import deque
import threading
from http.client import HTTPException
from urllib.parse import urlencode
from urllib.request import urlopen


class Icloudpd:
    def __init__(self, config, user, *args):
        self.config, self.user = config, user
        self.last_error = None
        # What the log says it downloaded, and the errors that left a file
        # behind. A retry, or a new sign-in, isn't one.
        self.downloaded = 0
        self.errors = []
        # For the dashboard: the bytes downloaded and the last file while it
        # runs, and the log's last lines, which the page's Logs button shows.
        self.bytes = 0
        self.last_file = None
        self.log = deque(maxlen=200)
        self.process = subprocess.Popen(
            [
                *config.icloudpd,
                "--username", config.apple_id(user),
                "--password", config.apple_password(user),
                "--password-provider", "parameter",
                # The WebUI is how the page sends the code, and how the
                # nightly sync notices that one is needed.
                "--mfa-provider", "webui",
                "--webui-api",
                "--webui-host", "127.0.0.1",
                "--cookie-directory", str(config.state / "session"),
                "--no-progress-bar",
                "--log-level", "info",
                # Advanced Data Protection: replays icloud.com's consent, which
                # the user approves once on their iPhone. Without it, the
                # consent never comes and the sign-in times out.
                *(["--adp-web-access"] if user in config.adp_users else []),
                *args,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        self.logger = threading.Thread(target=self._log, daemon=True)
        self.logger.start()

    def _log(self):
        # icloudpd's log, into the container's, and its last error for the
        # API. Its log lines carry no passwords or tokens.
        with self.process.stdout:
            for line in self.process.stdout:
                line = line.rstrip()
                print(f"[{self.user}] {line}", flush=True)
                self.log.append(line)
                if "Downloaded " in line:
                    self.downloaded += 1
                    # A path over 96 characters comes shortened, and is
                    # left out of the bytes.
                    self.last_file = line.split("Downloaded ", 1)[1]
                    try:
                        self.bytes += os.path.getsize(self.last_file)
                    except OSError:
                        pass
                if "ERROR" in line:
                    self.last_error = line.split("ERROR", 1)[1].strip()
                    if "download" in self.last_error and "retrying after" not in self.last_error:
                        self.errors.append(self.last_error)

    def webui(self):
        """icloudpd's /api/status, or None while its WebUI isn't up: not yet,
        or no longer, as icloudpd exits."""
        try:
            with urlopen(self.config.webui + "/api/status", timeout=5) as response:
                return json.load(response)
        except (OSError, HTTPException, ValueError):
            return None

    def send_code(self, code):
        data = urlencode({"code": code}).encode()
        with urlopen(self.config.webui + "/code", data=data, timeout=10):
            pass

    def wait(self):
        """The exit code, once icloudpd and its log are done."""
        self.process.wait()
        self.logger.join()
        return self.process.returncode

    def exit_code(self):
        return self.process.poll()

    def stop(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
