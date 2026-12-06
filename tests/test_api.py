import json
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen


from icloud_signin import records
from tests.helpers import PageTest


class StatusTest(PageTest):
    def test_a_user_who_never_signed_in_is_expired(self):
        self.assertEqual(
            self.status("alice"),
            {"state": "expired", "last_sync": None, "login_expiry": None},
        )


class SignInTest(PageTest):
    def test_signin_waits_for_the_code_apple_pushed(self):
        self.apple("needs_code")
        status, body = self.post("/api/signin", {"user": "alice", "service": "photos"})
        self.assertEqual((status, body["state"]), (200, "awaiting_code"))
        self.assertEqual(self.status("alice")["state"], "awaiting_code")
        self.assertEqual(self.status("bob")["state"], "expired")
        args = self.icloudpd_args()
        self.assertIn("--auth-only", args)
        self.assertIn("--adp-web-access", args)
        self.assertEqual(args[args.index("--username") + 1], "alice@example.com")

    def test_only_advanced_data_protection_users_ask_for_web_access(self):
        self.apple("needs_code")
        self.post("/api/signin", {"user": "bob", "service": "photos"})
        self.assertNotIn("--adp-web-access", self.icloudpd_args())

    def test_the_code_from_the_iphone_completes_the_signin(self):
        self.apple("needs_code")
        self.post("/api/signin", {"user": "alice", "service": "photos"})
        status, body = self.post("/api/code", {"user": "alice", "service": "photos", "code": "123456"})
        self.assertEqual((status, body["state"]), (200, "ok"))
        self.assertEqual(self.status("alice")["state"], "ok")
        # Apple asks again about two months later.
        self.assertGreater(body["login_expiry"], "2026-")

    def test_a_wrong_code_can_be_sent_again(self):
        self.apple("needs_code")
        self.post("/api/signin", {"user": "alice", "service": "photos"})
        status, body = self.post("/api/code", {"user": "alice", "service": "photos", "code": "654321"})
        self.assertEqual(status, 400)
        self.assertIn("Wrong code", body["error"])
        self.assertEqual(body["state"], "awaiting_code")
        status, body = self.post("/api/code", {"user": "alice", "service": "photos", "code": "123456"})
        self.assertEqual((status, body["state"]), (200, "ok"))

    def test_a_code_needs_a_signin_first(self):
        status, body = self.post("/api/code", {"user": "alice", "service": "photos", "code": "123456"})
        self.assertEqual(status, 409)
        self.assertIn("/api/signin", body["error"])

    def test_a_code_sent_too_late_asks_to_start_again(self):
        self.apple("needs_code")
        self.server.signins.code_lifetime = 1
        self.post("/api/signin", {"user": "alice", "service": "photos"})
        time.sleep(1.2)
        self.assertEqual(self.status("alice")["state"], "expired")
        status, body = self.post("/api/code", {"user": "alice", "service": "photos", "code": "123456"})
        self.assertEqual(status, 409)
        self.assertIn("expired", body["error"])

    def test_a_valid_session_signs_in_without_a_code(self):
        self.apple("signed_in")
        status, body = self.post("/api/signin", {"user": "alice", "service": "photos"})
        self.assertEqual((status, body["state"]), (200, "ok"))

    def test_a_refused_password_says_what_apple_said_and_nothing_secret(self):
        self.apple("bad_password")
        status, body = self.post("/api/signin", {"user": "alice", "service": "photos"})
        self.assertEqual(status, 502)
        self.assertIn("Invalid email/password combination", body["error"])
        self.assertEqual(body["state"], "expired")
        _, page = self.get("/api/status")
        for answer in (json.dumps(body), page):
            self.assertNotIn("secret-pw", answer)

    def test_one_signin_waits_for_a_code_at_a_time(self):
        self.apple("needs_code")
        self.post("/api/signin", {"user": "alice", "service": "photos"})
        status, body = self.post("/api/signin", {"user": "bob", "service": "photos"})
        self.assertEqual(status, 409)
        self.assertIn("alice", body["error"])


    def test_a_code_icloudpd_no_longer_waits_for_asks_to_start_again(self):
        self.apple("needs_code")
        self.post("/api/signin", {"user": "alice", "service": "photos"})
        urlopen(Request(self.config.webui + "/code", data=b"code=123456")).close()
        status, body = self.post("/api/code", {"user": "alice", "service": "photos", "code": "123456"})
        self.assertEqual(status, 409)
        self.assertIn("Start again", body["error"])

    def test_no_signin_while_that_users_copy_runs(self):
        records.write(self.config, "alice", "sync", {"state": "syncing"})
        status, body = self.post("/api/signin", {"user": "alice", "service": "photos"})
        self.assertEqual((status, body["state"]), (409, "syncing"))


class RequestTest(PageTest):
    def test_unknown_users_and_services_are_refused(self):
        self.assertEqual(self.post("/api/signin", {"user": "eve", "service": "photos"})[0], 400)
        self.assertEqual(self.post("/api/signin", {"user": "alice", "service": "drive"})[0], 400)

    def test_only_json_starts_a_signin(self):
        request = Request(self.url + "/api/signin", data=b"user=alice&service=photos")
        with self.assertRaises(HTTPError) as error:
            urlopen(request)
        self.assertEqual(error.exception.code, 415)

    def test_the_page_is_served(self):
        status, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("/api/signin", body)

    def test_the_page_comes_with_the_status_so_it_shows_at_once(self):
        _, body = self.get("/?user=bob")
        for data in ("/api/status", "/api/stats"):
            self.assertIn(self.get(data)[1], body)

    def test_the_page_installs_as_an_app(self):
        _, manifest = self.get("/manifest.webmanifest")
        icons = json.loads(manifest)["icons"]
        for icon in icons:
            with urlopen(self.url + icon["src"]) as response:
                self.assertEqual(response.headers["Content-Type"], "image/png")
                self.assertTrue(response.read().startswith(b"\x89PNG"))


class MirrorTest(PageTest):
    def test_the_mail_contacts_and_calendars_copy_shows_with_the_photos(self):
        night = {
            "started_at": "2026-12-06T01:00:00+01:00", "finished_at": "2026-12-06T01:04:00+01:00",
            "mail": {"state": "ok", "messages": 1200, "bytes": 90000000},
            "contacts": {"state": "ok", "contacts": 310},
            "calendars": {"state": "failed", "calendars": 4, "events": 2100},
        }
        self.config.mirror.mkdir()
        (self.config.mirror / "alice.json").write_text(json.dumps({"runs": [night]}))
        _, body = self.get("/api/stats")
        stats = json.loads(body)
        self.assertEqual(stats["alice"]["mirror"], {"runs": [night], "current": None})
        self.assertEqual(stats["bob"]["mirror"], {"runs": [], "current": None})

    def test_a_running_mail_copy_says_which_part_it_is_on(self):
        self.config.mirror.mkdir()
        current = {"started_at": "2026-12-06T01:00:00+01:00", "part": "mail"}
        (self.config.mirror / "alice.json").write_text(json.dumps({"runs": [], "current": current}))
        _, body = self.get("/api/stats")
        self.assertEqual(json.loads(body)["alice"]["mirror"]["current"], current)

    def test_the_jobs_health_comes_from_the_host(self):
        self.config.mirror.mkdir()
        photos = {"state": "inactive", "status": 0, "last_start": "2026-12-06T01:30:00+01:00",
                  "last_end": "2026-12-06T01:52:00+01:00", "next": "2026-12-07T01:30:00+01:00"}
        (self.config.mirror / "jobs.json").write_text(json.dumps({
            "updated_at": "2026-12-06T14:00:00+01:00", "users": {"alice": {"photos": photos}}}))
        _, body = self.get("/api/stats")
        stats = json.loads(body)
        self.assertEqual(stats["alice"]["jobs"], {"updated_at": "2026-12-06T14:00:00+01:00", "can_run": False, "photos": photos})
        self.assertEqual(stats["bob"]["jobs"], {"updated_at": "2026-12-06T14:00:00+01:00", "can_run": False})


class RunTest(PageTest):
    """A copy started by hand: the page leaves a request where the host
    starts the job from."""

    def jobs(self, **users):
        self.config.mirror.mkdir(exist_ok=True)
        (self.config.mirror / "jobs.json").write_text(json.dumps({"updated_at": "2026-12-06T14:00:00+01:00", "users": users}))

    def test_a_copy_is_asked_for_by_leaving_a_request_for_the_host(self):
        self.config.runs.mkdir()
        status, body = self.post("/api/run", {"user": "alice", "job": "photos"})
        self.assertEqual((status, body), (202, {"requested": True}))
        self.assertTrue((self.config.runs / "alice-photos").exists())
        status, _ = self.post("/api/run", {"user": "bob", "job": "mirror"})
        self.assertEqual(status, 202)
        self.assertTrue((self.config.runs / "bob-mirror").exists())

    def test_a_running_copy_is_not_asked_for_again(self):
        self.config.runs.mkdir()
        self.jobs(alice={"photos": {"state": "active"}})
        status, body = self.post("/api/run", {"user": "alice", "job": "photos"})
        self.assertEqual(status, 409)
        self.assertIn("running", body["error"])
        self.assertFalse((self.config.runs / "alice-photos").exists())

    def test_without_the_hosts_runs_folder_nothing_can_be_started(self):
        status, body = self.post("/api/run", {"user": "alice", "job": "photos"})
        self.assertEqual(status, 404)
        self.assertIn("server", body["error"])

    def test_unknown_jobs_are_refused(self):
        self.config.runs.mkdir()
        status, body = self.post("/api/run", {"user": "alice", "job": "everything"})
        self.assertEqual(status, 400)
        self.assertIn("photos, mirror", body["error"])

    def test_the_stats_say_whether_copies_can_be_started(self):
        _, body = self.get("/api/stats")
        self.assertFalse(json.loads(body)["alice"]["jobs"]["can_run"])
        self.config.runs.mkdir()
        _, body = self.get("/api/stats")
        self.assertTrue(json.loads(body)["alice"]["jobs"]["can_run"])


class EventsTest(PageTest):
    def event(self, response):
        while True:
            line = response.readline().decode()
            if line.startswith("data: "):
                return json.loads(line[len("data: "):])

    def test_the_event_stream_sends_each_change(self):
        self.server.event_interval = 0.1
        with urlopen(self.url + "/api/events", timeout=5) as response:
            self.assertEqual(response.headers["Content-Type"], "text/event-stream")
            first = self.event(response)
            self.assertEqual(first["status"]["alice"]["photos"]["state"], "expired")
            self.assertIn("alice", first["stats"])
            records.write(self.config, "alice", "sync", {"state": "syncing"})
            self.assertEqual(self.event(response)["status"]["alice"]["photos"]["state"], "syncing")
