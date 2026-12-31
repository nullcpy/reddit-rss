"""Generate preview/ with sample subreddits, feed XML, FEEDS.md and index.html."""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

try:
    from scripts import feeds_index
    from scripts.update_feeds import render_feed
except ModuleNotFoundError:
    import feeds_index
    from update_feeds import render_feed

ROOT = Path(__file__).resolve().parent.parent
PREVIEW = ROOT / "preview"
DEFAULT_BASE_URL = "https://nullcpy.github.io/reddit-rss"
SAMPLE_SUBREDDITS = ["LocalLLaMA", "ollama", "mcp", "openclaw"]


def sample_feed(subreddit):
    link = f"https://www.reddit.com/r/{subreddit}/comments/abc/sample_post/"
    timestamp = datetime.now(timezone.utc).isoformat()
    return SimpleNamespace(
        feed=SimpleNamespace(
            id=f"https://www.reddit.com/r/{subreddit}/.rss",
            title=f"r/{subreddit}",
            link=f"https://www.reddit.com/r/{subreddit}/",
            updated=timestamp,
        ),
        entries=[SimpleNamespace(
            title=f"Sample post in r/{subreddit}",
            id=link, link=link, author="/u/example",
            published=timestamp, updated=timestamp,
            content="<p>Preview post body text.</p>", tags=[],
        )],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    args = parser.parse_args()

    PREVIEW.mkdir(exist_ok=True)
    sample_states = {name: {"status": "active"} for name in SAMPLE_SUBREDDITS}
    (PREVIEW / "subreddits.json").write_text(
        json.dumps(sample_states, indent=2) + "\n",
        encoding="utf-8",
    )
    (PREVIEW / "FEEDS.md").write_text(
        feeds_index.render_markdown(SAMPLE_SUBREDDITS, args.base_url, sample_states), encoding="utf-8")
    (PREVIEW / "index.html").write_text(
        feeds_index.render_html(SAMPLE_SUBREDDITS, args.base_url, sample_states), encoding="utf-8")
    (PREVIEW / ".nojekyll").touch()
    for name in SAMPLE_SUBREDDITS:
        (PREVIEW / f"{name}.xml").write_bytes(render_feed(sample_feed(name), name))
    print(f"Preview generated in {PREVIEW}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
