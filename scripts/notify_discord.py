"""Post a message read from stdin to DISCORD_WEBHOOK_URL (no-op if unset)."""

import json
import os
import sys
import urllib.request


def main():
    webhook = os.environ.get("DISCORD_WEBHOOK_URL")
    message = sys.stdin.read().strip()
    if not message:
        return 0
    if not webhook:
        print("DISCORD_WEBHOOK_URL is not set; skipping notification", file=sys.stderr)
        return 0
    payload = json.dumps({"content": message[:1900]}).encode("utf-8")
    request = urllib.request.Request(
        webhook, data=payload, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        response.read()
    return 0


if __name__ == "__main__":
    sys.exit(main())
