"""Web Push to a user's devices when their Photos login has expired, so they
can renew it from the notification. A device subscribes on the page, which
on an iPhone works once the page is on the Home Screen.

The page's server is the only writer of <user>/push.json, its subscriptions
and the expiry it last told them about. It watches the sync records and
sends one push per expiry. The VAPID key, which signs each push, is made on
first start and kept in the state folder. Messages are encrypted as RFC 8291
says: the push service can't read them."""

import base64
import json
import os
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from icloud_signin import records


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def raw(public_key):
    return public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def hkdf(salt, ikm, info, length):
    return HKDF(hashes.SHA256(), length, salt, info).derive(ikm)


def encrypt(payload, p256dh, auth):
    """The payload as one aes128gcm record for the device's keys (RFC 8291)."""
    device = unb64(p256dh)
    key = ec.generate_private_key(ec.SECP256R1())
    sender = raw(key.public_key())
    shared = key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), device))
    ikm = hkdf(unb64(auth), shared, b"WebPush: info\0" + device + sender, 32)
    salt = os.urandom(16)
    cek = hkdf(salt, ikm, b"Content-Encoding: aes128gcm\0", 16)
    nonce = hkdf(salt, ikm, b"Content-Encoding: nonce\0", 12)
    # 0x02 ends the last, and only, record.
    body = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    return salt + (4096).to_bytes(4, "big") + bytes([len(sender)]) + sender + body


class Vapid:
    """The key that signs each push (RFC 8292). A new key would orphan every
    subscription, so it lives with them in the state folder."""

    def __init__(self, path):
        if not path.exists():
            pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch(mode=0o600)
            path.write_bytes(pem)
        self.key = serialization.load_pem_private_key(path.read_bytes(), None)
        self.public_key = b64(raw(self.key.public_key()))

    def authorization(self, endpoint, subject):
        url = urlsplit(endpoint)
        claims = {"aud": f"{url.scheme}://{url.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": subject}
        signed = b64(json.dumps({"typ": "JWT", "alg": "ES256"}).encode()) + "." + b64(json.dumps(claims).encode())
        r, s = decode_dss_signature(self.key.sign(signed.encode(), ec.ECDSA(hashes.SHA256())))
        token = signed + "." + b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
        return f"vapid t={token}, k={self.public_key}"


class Push:
    def __init__(self, config):
        self.config = config
        self.vapid = Vapid(config.state / "vapid-key.pem")
        self.lock = threading.Lock()

    def subscribe(self, user, subscription):
        with self.lock:
            record = records.read(self.config, user, "push")
            others = [s for s in record.get("subscriptions", []) if s["endpoint"] != subscription["endpoint"]]
            records.write(self.config, user, "push", {**record, "subscriptions": others + [subscription]})

    def unsubscribe(self, user, endpoint):
        with self.lock:
            record = records.read(self.config, user, "push")
            kept = [s for s in record.get("subscriptions", []) if s["endpoint"] != endpoint]
            records.write(self.config, user, "push", {**record, "subscriptions": kept})

    def send(self, user, title, body):
        """Sends to each of the user's devices, drops those their push
        service has forgotten, and answers how many it reached."""
        name = user.capitalize()
        message = json.dumps({
            "title": title.format(name=name),
            "body": body.format(name=name),
            "url": f"{self.config.page_url}/?user={user}",
        }).encode()
        sent = 0
        for subscription in records.read(self.config, user, "push").get("subscriptions", []):
            request = Request(
                subscription["endpoint"],
                data=encrypt(message, subscription["keys"]["p256dh"], subscription["keys"]["auth"]),
                headers={
                    "Authorization": self.vapid.authorization(subscription["endpoint"], self.config.page_url),
                    "Content-Encoding": "aes128gcm",
                    "Content-Type": "application/octet-stream",
                    "TTL": str(7 * 24 * 3600),
                    "Urgency": "high",
                },
            )
            try:
                urlopen(request, timeout=10).close()
                sent += 1
            except HTTPError as error:
                if error.code in (404, 410):
                    self.unsubscribe(user, subscription["endpoint"])
                else:
                    print(f"[{user}] push to {urlsplit(subscription['endpoint']).netloc} failed: {error.code}", flush=True)
            except (URLError, OSError) as error:
                print(f"[{user}] push to {urlsplit(subscription['endpoint']).netloc} failed: {error}", flush=True)
        return sent

    def check(self):
        """Tells each user whose login a sync found expired, once per
        expiry, unless they've signed in since."""
        for user in self.config.users:
            sync = records.read(self.config, user, "sync")
            if sync.get("state") != "expired" or records.photos_status(self.config, user)["state"] != "expired":
                continue
            expired_at = sync["finished_at"]
            with self.lock:
                record = records.read(self.config, user, "push")
                if record.get("notified") == expired_at:
                    continue
                records.write(self.config, user, "push", {**record, "notified": expired_at})
            self.send(
                user,
                "{name}'s iCloud Photos login has expired",
                "Tap to renew it with the code from {name}'s iPhone. Until then, no photos are copied.",
            )

    def watch(self, interval=60):
        def loop():
            while True:
                try:
                    self.check()
                except Exception as error:
                    print(f"push check failed: {error!r}", flush=True)
                time.sleep(interval)

        threading.Thread(target=loop, daemon=True).start()
