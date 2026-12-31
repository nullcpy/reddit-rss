"""Report added/removed subreddits as GitHub Actions output lines."""

import argparse
import json
from pathlib import Path

try:
    from scripts.subreddits import feed_url, load_subreddits, load_state, should_refresh
except ModuleNotFoundError:
    from subreddits import feed_url, load_subreddits, load_state, should_refresh


def detect_changes(subreddits, published_files, base_url, states=None):
    desired_all = {name.lower(): name for name in subreddits}
    if states is None:
        desired = desired_all
    else:
        # Fields that can't be refreshed (banned, paused, ...) will never be published;
        # don't report them as "added" on every run.
        desired = {
            key: name for key, name in desired_all.items()
            if should_refresh(states, name)
        }
    published = {path.stem.lower(): path.stem for path in published_files}
    added = [
        {"name": desired[key], "url": feed_url(desired[key], base_url)}
        for key in sorted(set(desired) - set(published))
    ]
    removed = [
        {"name": published[key], "url": feed_url(published[key], base_url)}
        for key in sorted(set(published) - set(desired_all))
    ]
    return added, removed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-dir", default="site", help="Checkout of the feeds branch")
    parser.add_argument("--base-url", required=True, help="GitHub Pages base URL")
    parser.add_argument("--subreddits", default=None, help="Path to subreddits.json")
    args = parser.parse_args()

    subreddits = load_subreddits(args.subreddits)
    states = load_state(args.subreddits)
    published = sorted(Path(args.site_dir).glob("*.xml"))
    added, removed = detect_changes(subreddits, published, args.base_url, states)
    print(f"added={json.dumps(added)}")
    print(f"removed={json.dumps(removed)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
