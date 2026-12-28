"""Post a message read from stdin to DISCORD_WEBHOOK_URL (no-op if unset).

Delivery failures emit ::warning:: annotations and exit 0 so a flaky webhook
never reddens the workflow that tried to report it.
"""

import json
import os
import shutil
import subprocess
import sys
import time

# flags: 4 = SUPPRESS_EMBEDS, so feed URLs and Discord invites do not unfurl.
EXTRA_FIELDS = {"allowed_mentions": {"parse": []}, "flags": 4}


def main():
    webhook = os.environ.get("DISCORD_WEBHOOK_URL")
    message = sys.stdin.read().strip()
    if not message:
        return 0
    if not webhook:
        print("DISCORD_WEBHOOK_URL is not set; skipping notification", file=sys.stderr)
        return 0
    curl = shutil.which("curl")
    if not curl:
        print("::warning::Discord notification failed: curl is not installed", file=sys.stderr)
        return 0

    payload = json.dumps({"content": message[:1900], **EXTRA_FIELDS})
    for attempt in range(2):
        result = subprocess.run(
            [curl, "-sS", "-o", "-", "-w", "\n%{http_code}", "-X", "POST",
             "-H", "Content-Type: application/json", "--data-binary", "@-", webhook],
            input=payload, text=True, capture_output=True, timeout=20,
        )
        if result.returncode != 0:
            print(f"::warning::Discord webhook request failed: {result.stderr.strip()[:200]}", file=sys.stderr)
            return 0
        body, _, code = result.stdout.rpartition("\n")
        if code.startswith("2"):
            return 0
        if code == "429" and attempt == 0:
            time.sleep(2)
            continue
        print(f"::warning::Discord notification failed (HTTP {code}): {body.strip()[:200]}", file=sys.stderr)
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
