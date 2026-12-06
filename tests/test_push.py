import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import http_ece
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from icloud_signin import records
from tests.helpers import PageTest


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Device:
    """A browser's push subscription, with the keys to read what it gets."""

    def __init__(self, endpoint):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.auth = b"0123456789abcdef"
        public = self.key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        self.subscription = {"endpoint": endpoint, "keys": {"p256dh": b64(public), "auth": b64(self.auth)}}

    def read(self, body):
        return json.loads(http_ece.decrypt(body, private_key=self.key, auth_secret=self.auth, version="aes128gcm"))


class PushService:
    """A stand-in for Apple's or Google's push service: it keeps what it's
    sent, and answers each request with the next status."""

    def __init__(self):
        self.received = []
        self.answers = []
        service = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                service.received.append((self.path, dict(self.headers), body))
                self.send_response(service.answers.pop(0) if service.answers else 201)
                self.end_headers()

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class PushTest(PageTest):
    def setUp(self):
        super().setUp()
        self.service = PushService()
        self.addCleanup(self.service.close)
        self.device = Device(self.service.url + "/device-1")

    def subscribe(self, user="alice", device=None):
        return self.post("/api/push", {"user": user, "subscription": (device or self.device).subscription})

    def expire(self, user="alice", finished_at="2026-12-06T01:31:00+00:00"):
        records.write(self.config, user, "sync", {"state": "expired", "finished_at": finished_at})

    def test_an_expired_login_notifies_that_users_devices_once(self):
        self.assertEqual(self.subscribe()[0], 200)
        self.expire()
        self.server.push.check()
        self.server.push.check()
        self.assertEqual(len(self.service.received), 1)
        path, headers, body = self.service.received[0]
        self.assertEqual(path, "/device-1")
        self.assertEqual(headers["Content-Encoding"], "aes128gcm")
        message = self.device.read(body)
        self.assertIn("Alice", message["title"])
        self.assertEqual(message["url"], "https://icloud.example.com/?user=alice")

    def test_the_next_expiry_notifies_again(self):
        self.subscribe()
        self.expire(finished_at="2026-10-01T01:31:00+00:00")
        self.server.push.check()
        self.expire(finished_at="2026-12-06T01:31:00+00:00")
        self.server.push.check()
        self.assertEqual(len(self.service.received), 2)

    def test_no_one_else_is_notified(self):
        self.subscribe("bob")
        self.expire("alice")
        self.server.push.check()
        self.assertEqual(self.service.received, [])

    def test_a_login_renewed_before_the_check_isnt_notified(self):
        self.subscribe()
        self.expire()
        records.write(self.config, "alice", "signin", {"signed_in_at": "2026-12-06T08:00:00+00:00", "confirmed_at": "2026-12-06T08:00:00+00:00"})
        self.server.push.check()
        self.assertEqual(self.service.received, [])

    def test_the_push_is_signed_for_the_push_services_origin(self):
        self.subscribe()
        self.post("/api/push/test", {"user": "alice"})
        _, headers, _ = self.service.received[0]
        scheme, token, key = headers["Authorization"].replace(",", "").split()
        self.assertEqual(scheme, "vapid")
        jwt, public = token.removeprefix("t="), unb64(key.removeprefix("k="))
        head, claims, signature = jwt.split(".")
        signature = unb64(signature)
        public_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), public)
        public_key.verify(
            encode_dss_signature(int.from_bytes(signature[:32]), int.from_bytes(signature[32:])),
            f"{head}.{claims}".encode(),
            ec.ECDSA(hashes.SHA256()),
        )
        claims = json.loads(unb64(claims))
        self.assertEqual(claims["aud"], self.service.url)
        self.assertEqual(claims["sub"], "https://icloud.example.com")
        self.assertGreater(claims["exp"], time.time())
        # The page subscribes with the same key.
        _, page = self.get("/")
        self.assertIn(key.removeprefix("k="), page)

    def test_a_test_push_reaches_the_device(self):
        self.subscribe()
        status, body = self.post("/api/push/test", {"user": "alice"})
        self.assertEqual((status, body["sent"]), (200, 1))
        self.assertIn("title", self.device.read(self.service.received[0][2]))

    def test_a_test_push_without_a_device_says_so(self):
        status, body = self.post("/api/push/test", {"user": "alice"})
        self.assertEqual(status, 409)
        self.assertIn("alice", body["error"])

    def test_a_device_the_push_service_has_forgotten_is_dropped(self):
        self.subscribe()
        self.service.answers = [410]
        self.post("/api/push/test", {"user": "alice"})
        self.assertEqual(self.post("/api/push/test", {"user": "alice"})[0], 409)

    def test_a_device_can_turn_notifications_off(self):
        self.subscribe()
        self.post("/api/push/remove", {"user": "alice", "endpoint": self.device.subscription["endpoint"]})
        self.assertEqual(self.post("/api/push/test", {"user": "alice"})[0], 409)

    def test_subscribing_again_doesnt_notify_twice(self):
        self.subscribe()
        self.subscribe()
        self.post("/api/push/test", {"user": "alice"})
        self.assertEqual(len(self.service.received), 1)

    def test_a_broken_subscription_is_refused(self):
        status, _ = self.post("/api/push", {"user": "alice", "subscription": {"endpoint": "x"}})
        self.assertEqual(status, 400)

    def test_the_service_worker_is_served(self):
        status, body = self.get("/sw.js")
        self.assertEqual(status, 200)
        self.assertIn("showNotification", body)
