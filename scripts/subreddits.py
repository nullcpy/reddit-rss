"""Load and update subreddit state from subreddits.json."""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

SUBREDDITS_FILE = Path(__file__).resolve().parent.parent / "subreddits.json"
NAME_PATTERN = re.compile(r"[A-Za-z0-9_]+")

VALID_STATUSES = {"active", "inactive", "banned", "private", "quarantined", "not_found", "error"}


def load_subreddits(path=None):
    """Return unique subreddit names from the JSON file, preserving order."""
    source = Path(path or SUBREDDITS_FILE)
    data = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{source.name} must contain a JSON object, got {type(data).__name__}")
    names = []
    for name in data:
        if not NAME_PATTERN.fullmatch(name):
            raise ValueError(f"Invalid subreddit name in {source.name}: {name!r}")
        if name.lower() not in {n.lower() for n in names}:
            names.append(name)
    return names


def load_state(path=None):
    """Return the full state dict from subreddits.json."""
    source = Path(path or SUBREDDITS_FILE)
    data = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{source.name} must contain a JSON object")
    return data


def save_state(state, path=None):
    """Write the state dict back to subreddits.json."""
    source = Path(path or SUBREDDITS_FILE)
    source.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def record_refresh(state, subreddit, now=None):
    """Mark a subreddit as successfully refreshed, preserving a manual 'inactive' marker."""
    now = now or datetime.now(timezone.utc).isoformat()
    existing = state.get(subreddit, {})
    if existing.get("status") == "inactive":
        state[subreddit] = {**existing, "last_refreshed": now}
    else:
        state[subreddit] = {
            "status": "active",
            "last_refreshed": now,
        }
    return state


def record_failure(state, subreddit, reason):
    """Record a failed/unavailable subreddit with a reason."""
    status = "error"
    if "banned" in reason.lower():
        status = "banned"
    elif "private" in reason.lower():
        status = "private"
    elif "quarantin" in reason.lower():
        status = "quarantined"
    elif "doesn't exist" in reason.lower() or "not found" in reason.lower():
        status = "not_found"
    existing = state.get(subreddit, {})
    if existing.get("status") == "inactive":
        state[subreddit] = {**existing, "reason": reason, "last_refreshed": existing.get("last_refreshed")}
    else:
        state[subreddit] = {
            "status": status,
            "reason": reason,
            "last_refreshed": existing.get("last_refreshed"),
        }
    return state


def should_refresh(state, subreddit):
    """Return True if the subreddit should be refreshed (not banned/quarantined/etc)."""
    entry = state.get(subreddit, {})
    status = entry.get("status", "active")
    return status in ("active", "error")


def feed_url(subreddit, base_url):
    """Return the published Pages URL for a subreddit's feed."""
    return f"{base_url.rstrip('/')}/{subreddit}.xml"


def status_label(state, subreddit):
    """Return a short human-readable label for a subreddit's current status."""
    entry = state.get(subreddit, {})
    status = entry.get("status", "active")
    return {
        "active": "Active",
        "inactive": "Paused",
        "banned": "Banned",
        "private": "Private",
        "quarantined": "Quarantined",
        "not_found": "Not found",
        "error": "Error",
    }.get(status, "Active")


def load_states(path=None):
    """Return ordered (name, state-entry) pairs, de-duplicated case-insensitively."""
    state = load_state(path)
    names, seen = [], set()
    for name, entry in state.items():
        if name.lower() not in seen:
            seen.add(name.lower())
            names.append(name)
    return [(name, state.get(name, {})) for name in names]
