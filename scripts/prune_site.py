"""Remove published feed XMLs for subreddits no longer in subreddits.json."""

import argparse
from pathlib import Path

try:
    from scripts.subreddits import load_subreddits
except ModuleNotFoundError:
    from subreddits import load_subreddits


def prune_site(site_dir, subreddits):
    """Delete *.xml files in site_dir whose subreddit is not configured."""
    keep = {name.lower() for name in subreddits}
    removed = []
    for path in sorted(Path(site_dir).glob("*.xml")):
        if path.stem.lower() not in keep:
            path.unlink()
            removed.append(path.name)
    return removed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-dir", default="site", help="Checkout of the feeds branch")
    parser.add_argument("--subreddits", default=None, help="Path to subreddits.json")
    args = parser.parse_args()

    for name in prune_site(args.site_dir, load_subreddits(args.subreddits)):
        print(f"Removed orphaned {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
