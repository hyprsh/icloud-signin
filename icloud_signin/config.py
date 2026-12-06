import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Config:
    users: list[str]
    # The users with Advanced Data Protection, whose sign-in needs icloud.com's
    # web access consent.
    adp_users: list[str]
    # <user>/apple-id and <user>/apple-password.
    secrets: Path
    # The icloudpd session, shared by the page and the nightly sync, and each
    # user's sync and sign-in records. It gives full access to the accounts.
    state: Path
    # Where the nightly sync downloads one user's photos.
    photos: Path
    # <user>.json: the nightly copy of each user's mail, contacts and
    # calendars, which another job writes, for the dashboard. Optional.
    mirror: Path
    # Where the page leaves <user>-<job>, a copy asked for by hand, for the
    # host to start. Optional: without it, no copy starts from the page.
    runs: Path
    # The page, for the expired-login message.
    page_url: str
    icloudpd: list[str]
    # icloudpd's WebUI, always on port 8080.
    webui: str

    @classmethod
    def from_env(cls):
        return cls(
            users=os.environ["ICLOUD_USERS"].split(),
            adp_users=os.environ.get("ICLOUD_ADP_USERS", "").split(),
            secrets=Path("/secrets"),
            state=Path("/state"),
            photos=Path("/photos"),
            mirror=Path("/mirror"),
            runs=Path("/runs"),
            page_url=os.environ["PAGE_URL"],
            icloudpd=["icloudpd"],
            webui="http://127.0.0.1:8080",
        )

    def apple_id(self, user):
        return (self.secrets / user / "apple-id").read_text().strip()

    def apple_password(self, user):
        return (self.secrets / user / "apple-password").read_text().strip()
