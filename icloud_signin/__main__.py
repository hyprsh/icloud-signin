"""icloud-signin serve: the page and its API on port 8000.
icloud-signin sync <user>: the nightly copy of one user's iCloud Photos."""

import sys

from icloud_signin import sync
from icloud_signin.config import Config
from icloud_signin.page import make_server


def main():
    config = Config.from_env()
    match sys.argv[1:]:
        case ["serve"]:
            server = make_server(config, "0.0.0.0", 8000)
            server.push.watch()
            server.serve_forever()
        case ["sync", user] if user in config.users:
            sys.exit(sync.run(config, user))
        case _:
            sys.exit(f"usage: icloud-signin serve | sync <{'|'.join(config.users)}>")


main()
