import io
from urllib.error import HTTPError
import json
import signal
import subprocess
import sys
import threading
import time
from contextlib import redirect_stdout

from icloud_signin import records, sync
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
        self.assertIn("--ignore-indexing-state", args)
        status = self.status("alice")
        self.assertEqual(status["state"], "ok")
        self.assertIsNotNone(status["last_sync"])

    def test_a_user_without_advanced_data_protection_skips_web_access(self):
        self.apple("signed_in")
        code, _ = self.run_sync("bob")
        self.assertEqual(code, 0)
        self.assertNotIn("--adp-web-access", self.icloudpd_args())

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

    def test_a_stopped_sync_doesnt_stay_syncing(self):
        # systemd stops the job with SIGTERM, which podman passes on.
        self.apple("needs_code")
        config = {k: str(v) if not isinstance(v, list) else v for k, v in vars(self.config).items()}
        job = subprocess.Popen([sys.executable, "-c", (
            "import json, sys; from pathlib import Path; from icloud_signin import sync; "
            "from icloud_signin.config import Config; c = json.loads(sys.argv[1]); "
            "c.update({k: Path(c[k]) for k in ('secrets', 'state', 'photos')}); "
            "sys.exit(sync.run(Config(**c), 'alice', poll=60))"), json.dumps(config)])
        while self.status("alice")["state"] != "syncing":
            time.sleep(0.1)
        job.send_signal(signal.SIGTERM)
        self.assertNotEqual(job.wait(10), 0)
        self.assertEqual(self.status("alice")["state"], "failed")


class StatsTest(SyncTest):
    def stats(self, user="alice"):
        _, body = self.get("/api/stats")
        return json.loads(body)[user]["photos"]

    def test_a_copy_counts_what_it_downloaded_and_the_whole_library(self):
        self.apple("signed_in")
        self.run_sync()
        stats = self.stats()
        self.assertEqual(stats["library"], {"photos": 1, "videos": 1, "bytes": len("photo") + len("live photo video")})
        run = stats["runs"][-1]
        self.assertEqual((run["state"], run["new"], run["failed"], run["errors"]), ("ok", 2, 0, []))
        self.assertLessEqual(run["started_at"], run["finished_at"])
        self.assertIsNone(stats["current"])

    def test_a_file_that_failed_counts_as_not_copied_with_the_reason(self):
        self.apple("one_fails")
        self.run_sync()
        run = self.stats()["runs"][-1]
        self.assertEqual((run["new"], run["failed"]), (1, 1))
        self.assertIn("Connection lost while downloading", run["errors"][0])

    def test_an_expired_login_is_a_night_without_a_copy(self):
        self.apple("needs_code")
        self.run_sync()
        run = self.stats()["runs"][-1]
        self.assertEqual((run["state"], run["new"]), ("expired", 0))

    def test_the_history_keeps_the_last_thirty_nights(self):
        self.apple("signed_in")
        records.write(self.config, "alice", "sync", {"runs": [{"state": "ok"}] * 30})
        self.run_sync()
        runs = self.stats()["runs"]
        self.assertEqual(len(runs), 30)
        self.assertEqual(runs[-1]["new"], 2)

    def test_a_user_who_never_copied_has_no_stats(self):
        self.assertEqual(self.stats("bob"), {"library": None, "runs": [], "current": None})

    def test_a_running_copy_shows_its_progress_and_its_log(self):
        self.apple("slow")
        seen = []
        done = threading.Event()

        def watch():
            while not done.is_set():
                current = self.stats()["current"]
                if current and current["new"]:
                    seen.append(current)
                time.sleep(0.05)

        watcher = threading.Thread(target=watch)
        watcher.start()
        out = io.StringIO()
        with redirect_stdout(out):
            sync.run(self.config, "alice", poll=0.1)
        done.set()
        watcher.join()

        current = seen[0]
        self.assertEqual((current["checked"], current["total"], current["bytes"]), (1, 2, len("photo")))
        self.assertTrue(current["last_file"].endswith("IMG_0001.HEIC"))
        self.assertIn("Downloaded", current["log"][-1])
        run = self.stats()["runs"][-1]
        self.assertEqual((run["total"], run["bytes"]), (2, len("photo") + len("live photo video")))
        self.assertNotIn("log", run)

    def test_the_last_copys_log_is_kept_for_the_logs_button(self):
        self.apple("signed_in")
        self.run_sync()
        self.config.mirror.mkdir()
        (self.config.mirror / "alice.log").write_text("Syncing contacts/card\nerror: Unknown error occurred for contacts/card:\n")
        _, body = self.get("/api/logs?user=alice")
        logs = json.loads(body)
        self.assertTrue(any("Downloaded" in line for line in logs["photos"]))
        self.assertEqual(logs["mirror"], ["Syncing contacts/card", "error: Unknown error occurred for contacts/card:"])
        self.assertNotIn("log", self.stats()["runs"][-1])

    def test_logs_are_only_for_known_users(self):
        with self.assertRaises(HTTPError) as error:
            self.get("/api/logs?user=eve")
        self.assertEqual(error.exception.code, 400)
