"""Load the list of subreddit names from subreddits.txt."""

import re
from pathlib import Path

SUBREDDITS_FILE = Path(__file__).resolve().parent.parent / "subreddits.txt"
NAME_PATTERN = re.compile(r"[A-Za-z0-9_]+")


def load_subreddits(path=None):
    """Return unique subreddit names; ignore blank lines and # comments."""
    source = Path(path or SUBREDDITS_FILE)
    names, seen = [], set()
    for line_no, raw in enumerate(source.read_text(encoding="utf-8").splitlines(), start=1):
        name = raw.split("#", 1)[0].strip()
        if not name:
            continue
        if not NAME_PATTERN.fullmatch(name):
            raise ValueError(f"Invalid subreddit name on line {line_no} of {source.name}: {name!r}")
        if name.lower() not in seen:
            seen.add(name.lower())
            names.append(name)
    return names


def feed_url(subreddit, base_url):
    """Return the published Pages URL for a subreddit's feed."""
    return f"{base_url.rstrip('/')}/{subreddit}.xml"
