"""Sign-ins started from the page or the API. Starting one makes Apple push a
code to the user's devices; the code completes it."""

import re
import threading
import time
from urllib.error import URLError

from icloud_signin import records
from icloud_signin.icloudpd import Icloudpd


class SignInError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class SignIns:
    """At most one sign-in waits for a code at a time, because icloudpd's
    WebUI always takes port 8080."""

    def __init__(self, config, start_timeout=60, code_timeout=180, code_lifetime=600, poll=0.5):
        self.config = config
        self.start_timeout = start_timeout
        # After the code, Advanced Data Protection's first consent waits up to
        # two minutes for the iPhone's approval.
        self.code_timeout = code_timeout
        # Apple's codes last a few minutes; the waiting icloudpd stops after this.
        self.code_lifetime = code_lifetime
        self.poll = poll
        self.lock = threading.Lock()
        self.pending = None
        self.started = 0.0
        self.expired_for = None

    @property
    def waiting_for(self):
        pending = self.pending
        if pending and pending.exit_code() is None and time.monotonic() - self.started < self.code_lifetime:
            return pending.user
        return None

    def start(self, user):
        with self.lock:
            self._expire()
            if self.pending and self.pending.user != user:
                raise SignInError(409, f"{self.pending.user}'s sign-in is waiting for a code. Try again in a few minutes.")
            # Two icloudpds would both write the user's session.
            if records.photos_status(self.config, user)["state"] == "syncing":
                raise SignInError(409, f"{user}'s nightly copy is running. Try again once it's done.")
            # Starting again asks Apple for a new code.
            self.cancel()
            run = Icloudpd(self.config, user, "--auth-only")
            if self._wait(run, self.start_timeout, lambda status: status["status"] == "need_mfa"):
                self.pending, self.started, self.expired_for = run, time.monotonic(), None
                return
            self._finish(run, code_entered=False)

    def code(self, user, code):
        with self.lock:
            self._expire()
            if not self.pending or self.pending.user != user:
                if self.expired_for == user:
                    raise SignInError(409, "The code expired. Start again with /api/signin for a new one.")
                raise SignInError(409, f"No sign-in is waiting for {user}'s code. Start one with /api/signin, then send the code within a few minutes.")
            if not re.fullmatch(r"\d{6}", code):
                raise SignInError(400, "The code is the six digits shown on the iPhone.")
            run = self.pending
            try:
                run.send_code(code)
            except URLError:
                # It stopped, or no longer waits for a code.
                self.cancel()
                raise SignInError(409, "icloudpd no longer waits for a code. Start again with /api/signin.")
            if self._wait(run, self.code_timeout, lambda status: status["status"] == "need_mfa" and status["error"]):
                raise SignInError(400, "Wrong code. Check it and send it again, or start again for a new one.")
            self.pending = None
            self._finish(run, code_entered=True)

    def cancel(self):
        if self.pending:
            self.pending.stop()
            self.pending = None

    def _expire(self):
        if self.pending and self.waiting_for is None:
            self.expired_for = self.pending.user
            self.cancel()

    def _wait(self, run, timeout, condition):
        """True once icloudpd's status meets the condition, False once it exits."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if run.exit_code() is not None:
                return False
            status = run.webui()
            if status and condition(status):
                return True
            time.sleep(self.poll)
        run.stop()
        raise SignInError(504, "icloudpd didn't finish signing in. If the iPhone asks to approve the sign-in, approve it, then start again.")

    def _finish(self, run, code_entered):
        if run.wait() != 0:
            raise SignInError(502, f"The sign-in failed: {run.last_error or 'icloudpd stopped without saying why.'}")
        record = records.read(self.config, run.user, "signin")
        if code_entered or "signed_in_at" not in record:
            record["signed_in_at"] = records.now()
        record["confirmed_at"] = records.now()
        records.write(self.config, run.user, "signin", record)
