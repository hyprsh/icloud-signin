import io
from contextlib import redirect_stdout

from icloud_signin import sync
from tests.helpers import PageTest


class SyncTest(PageTest):
    def run_sync(self, user="alice"):
        out = io.StringIO()
        with redirect_stdout(out):
            code = sync.run(self.config, user)
        return code, out.getvalue()

    def test_a_signed_in_user_gets_originals_and_live_photo_videos_by_month(self):
        self.apple("signed_in")
        code, _ = self.run_sync()
        self.assertEqual(code, 0)
        month = self.config.photos / "2026" / "11"
        self.assertEqual(sorted(p.name for p in month.iterdir()), ["IMG_0001.HEIC", "IMG_0001_HEVC.MOV"])
        args = self.icloudpd_args()
        self.assertEqual(args[args.index("--folder-structure") + 1], "{:%Y/%m}")
        self.assertEqual(args[args.index("--size") + 1], "original")
        self.assertIn("--adp-web-access", args)
        self.assertNotIn("--auth-only", args)
        status = self.status("alice")
        self.assertEqual(status["state"], "ok")
        self.assertIsNotNone(status["last_sync"])

    def test_deletions_in_icloud_never_reach_the_copy(self):
        self.apple("signed_in")
        self.run_sync()
        args = self.icloudpd_args()
        for deleting in ("--auto-delete", "--keep-icloud-recent-days", "--prune-orphans"):
            self.assertNotIn(deleting, args)

    def test_an_expired_login_fails_without_waiting_and_points_to_the_page(self):
        self.apple("needs_code")
        code, out = self.run_sync()
        self.assertNotEqual(code, 0)
        message = out.strip().splitlines()[-1]
        for named in ("alice", "Photos", "https://icloud.example.com", "/api/signin", "/api/code"):
            self.assertIn(named, message)
        self.assertEqual(self.status("alice")["state"], "expired")

    def test_a_signin_after_an_expired_sync_makes_the_login_good_again(self):
        self.apple("needs_code")
        self.run_sync()
        self.post("/api/signin", {"user": "alice", "service": "photos"})
        self.post("/api/code", {"user": "alice", "service": "photos", "code": "123456"})
        self.assertEqual(self.status("alice")["state"], "ok")

    def test_any_other_failure_fails_the_sync_and_keeps_the_last_good_one(self):
        self.apple("signed_in")
        self.run_sync()
        last_sync = self.status("alice")["last_sync"]
        self.apple("bad_password")
        code, _ = self.run_sync()
        self.assertNotEqual(code, 0)
        self.assertEqual(self.status("alice"), {**self.status("alice"), "state": "failed", "last_sync": last_sync})
