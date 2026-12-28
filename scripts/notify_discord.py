"""Post a message read from stdin to DISCORD_WEBHOOK_URL (no-op if unset)."""

import json
import os
import sys
import urllib.error
import urllib.request

HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "User-Agent": "Mozilla/5.0 (compatible; reddit-rss-proxy/1.0; +https://github.com/nullcpy/reddit-rss)",
}


def main():
    webhook = os.environ.get("DISCORD_WEBHOOK_URL")
    message = sys.stdin.read().strip()
    if not message:
        return 0
    if not webhook:
        print("DISCORD_WEBHOOK_URL is not set; skipping notification", file=sys.stderr)
        return 0
    payload = json.dumps({"content": message[:1900]}).encode("utf-8")
    request = urllib.request.Request(webhook, data=payload, headers=HEADERS, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            response.read()
    except urllib.error.HTTPError as error:
        print(f"Discord notification failed (HTTP {error.code}): {error.read().decode(errors='replace')}",
              file=sys.stderr)
    except urllib.error.URLError as error:
        print(f"Discord notification failed: {error.reason}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
