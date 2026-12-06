"""A stand-in for icloudpd 1.35 with its WebUI: the same /api/status, the same
POST /code and the same exit codes, without Apple.

FAKE_ICLOUDPD picks how the Apple account behaves:
  signed_in     the session is still good: it signs in, downloads, exits 0
  needs_code    the session expired: it waits for a code, 123456 is right
  bad_password  Apple refuses the password: it exits 1
  one_fails     signed in, but one of the files fails to download: it exits 0
  slow          signed in, and it waits two seconds after the first file
FAKE_PORT is the WebUI's port, and FAKE_ARGS a file it writes its arguments to.
"""

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

mode = os.environ["FAKE_ICLOUDPD"]
args = sys.argv[1:]
Path(os.environ["FAKE_ARGS"]).write_text(json.dumps(args))

status = {"state": "syncing", "status": "no_input_needed", "error": None,
          "progress": {"photos_count": 0, "photos_counter": 0, "photos_percent": 0}}
signed_in = threading.Event()


class WebUI(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/api/status":
            self.send_error(404)
            return
        body = json.dumps(status).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        form = parse_qs(self.rfile.read(length).decode())
        if self.path != "/code" or status["status"] != "need_mfa":
            self.send_error(400)
            return
        if form.get("code") == ["123456"]:
            status.update(state="syncing", status="no_input_needed", error=None)
            signed_in.set()
        else:
            status.update(error="Failed to verify two-factor authentication code")
        self.send_response(200)
        self.end_headers()

    def log_message(self, *_):
        pass


server = ThreadingHTTPServer(("127.0.0.1", int(os.environ["FAKE_PORT"])), WebUI)
threading.Thread(target=server.serve_forever, daemon=True).start()
time.sleep(0.2)

if mode == "bad_password":
    print("ERROR    Invalid email/password combination. Apple says: \"Check the account information you entered and try again.\" (-20101)", flush=True)
    sys.exit(1)

if mode == "needs_code":
    status.update(state="need_mfa", status="need_mfa")
    signed_in.wait()

if "--directory" in args:
    month = Path(args[args.index("--directory") + 1]) / "2026" / "11"
    month.mkdir(parents=True, exist_ok=True)
    status["progress"].update(photos_count=2, photos_counter=1, photos_percent=50)
    (month / "IMG_0001.HEIC").write_text("photo")
    print(f"INFO     Downloaded {month / 'IMG_0001.HEIC'}", flush=True)
    if mode == "slow":
        time.sleep(2)
    if mode == "one_fails":
        print(f"ERROR    Connection lost while downloading {month / 'IMG_0001_HEVC.MOV'}: reset", flush=True)
    else:
        (month / "IMG_0001_HEVC.MOV").write_text("live photo video")
        print(f"INFO     Downloaded {month / 'IMG_0001_HEVC.MOV'}", flush=True)
    status["progress"].update(photos_counter=2, photos_percent=100)
time.sleep(0.2)
sys.exit(0)
