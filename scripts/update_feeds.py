# /// script
# requires-python = ">=3.12.2"
# dependencies = [
#   "feedgen",
#   "playwright",
# ]
# ///
#!/usr/bin/env python3
"""Scrape signed-in Reddit listings and publish Atom feeds for subreddits.txt."""

import json
import os
import re
import shutil
import sys
import time
from contextlib import ExitStack
from datetime import datetime
from html import escape
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urljoin, urlparse

from feedgen.feed import FeedGenerator
from playwright.sync_api import Error as BrowserError, TimeoutError as BrowserTimeout, sync_playwright

try:
    from scripts.subreddits import SUBREDDITS_FILE, load_subreddits
except ModuleNotFoundError:
    from subreddits import SUBREDDITS_FILE, load_subreddits

ROOT = Path(__file__).resolve().parent.parent
FEEDS_DIR = ROOT / "feeds"
FEED_BASE_URL = "https://www.reddit.com"
POST_LIMIT = 25
SUBREDDIT_DELAY = 65
SELECTOR_TIMEOUT = 15000
PERMALINK = re.compile(r"/r/([^/]+)/comments/([a-z0-9]+)(?:/[^/?#]*)?/?")


def render_feed(feed_data, subreddit):
    """Convert a validated listing into the proxy's Atom format."""
    fg = FeedGenerator()
    feed = feed_data.feed
    feed_link = getattr(feed, "link", "") or f"{FEED_BASE_URL}/r/{subreddit}/"
    feed_id = getattr(feed, "id", "") or f"{FEED_BASE_URL}/r/{subreddit}/.rss"
    feed_desc = getattr(feed, "subtitle", "") or f"Atom feed for r/{subreddit}"

    fg.title(getattr(feed, "title", "") or f"r/{subreddit}")
    fg.link({"href": feed_link, "rel": "alternate"})
    fg.id(feed_id)
    fg.description(feed_desc)

    if getattr(feed, "icon", None):
        fg.icon(feed.icon)
    if getattr(feed, "updated", None):
        fg.updated(feed.updated)

    for entry in feed_data.entries:
        fe = fg.add_entry(order="append")

        if getattr(entry, "author", None):
            fe.author({"name": entry.author})
        for tag in getattr(entry, "tags", []):
            term = getattr(tag, "term", None)
            if term:
                fe.category(term=term, label=getattr(tag, "label", term))

        fe.title(entry.title)
        fe.link({"href": entry.link})
        fe.id(entry.id)
        if entry.updated:
            fe.updated(entry.updated)
        if entry.published:
            fe.published(entry.published)

        content = getattr(entry, "content", "")
        if content:
            fe.content(content, type="html")
        else:
            fe.summary(getattr(entry, "summary", ""))

    return fg.atom_str(pretty=True)


def scrape_listing(page, subreddit):
    """Collect unique posts as the modern new-post listing loads on scroll."""
    url = f"{FEED_BASE_URL}/r/{subreddit}/new/"
    response = page.goto(url, wait_until="domcontentloaded", timeout=45000)
    if not response or not response.ok:
        raise ValueError(f"Listing request failed (HTTP {response.status if response else 'unknown'})")
    current, expected = urlparse(page.url), urlparse(url)
    if (current.netloc.lower() != expected.netloc.lower()
            or current.path.rstrip("/").lower() != expected.path.rstrip("/").lower()):
        raise ValueError("Reddit redirected the listing. Check the saved login.")
    try:
        page.wait_for_selector('shreddit-app[user-logged-in="true"]', state="attached", timeout=SELECTOR_TIMEOUT)
    except BrowserTimeout:
        raise ValueError("Reddit session is signed out. Renew the saved login.") from None
    try:
        page.wait_for_selector("shreddit-post[permalink]", state="attached", timeout=SELECTOR_TIMEOUT)
    except BrowserTimeout:
        raise ValueError("No posts found in the signed-in subreddit listing") from None

    entries = []
    seen = set()
    listing = page.locator("shreddit-post[permalink]")
    for _ in range(POST_LIMIT):
        posts = listing.evaluate_all("""posts => posts.map(post => ({
            path: post.getAttribute('permalink'),
            title: post.getAttribute('post-title'),
            timestamp: post.getAttribute('created-timestamp'),
            author: post.getAttribute('author'),
            target: post.getAttribute('content-href'),
            text: post.querySelector('[slot="text-body"]')?.innerText || '',
            promoted: post.hasAttribute('promoted') || !!post.closest('shreddit-ad-post')
        }))""")
        for post in posts:
            match = PERMALINK.fullmatch(post["path"] or "")
            if post["promoted"] or not match or match[1].lower() != subreddit.lower() or match[2] in seen:
                continue
            seen.add(match[2])
            title = (post["title"] or "").strip()
            try:
                published = datetime.fromisoformat(post["timestamp"] or "")
            except ValueError:
                raise ValueError("Post has an invalid timestamp") from None
            if not title or published.tzinfo is None:
                raise ValueError("Post has an invalid title or timestamp")
            link = urljoin(FEED_BASE_URL, post["path"])
            target = urljoin(FEED_BASE_URL, post["target"] or post["path"])
            content = escape(post["text"].strip()).replace("\n", "<br>")
            if urlparse(target).scheme in {"http", "https"} and target.rstrip("/") != link.rstrip("/"):
                content += f' <a href="{escape(target, quote=True)}">[link]</a>'
            entries.append(SimpleNamespace(
                title=title, id=link, link=link, author=f"/u/{post['author'] or '[deleted]'}",
                published=published.isoformat(), updated=published.isoformat(),
                content=content.strip(), tags=[],
            ))
            if len(entries) == POST_LIMIT:
                break
        if len(entries) == POST_LIMIT:
            break
        try:
            listing.last.scroll_into_view_if_needed()
        except BrowserError:
            break
        page.mouse.wheel(0, 850)
        try:
            page.wait_for_function(
                """last => Array.from(document.querySelectorAll('shreddit-post[permalink]'))
                    .at(-1)?.getAttribute('permalink') !== last""",
                arg=posts[-1]["path"], timeout=10000,
            )
        except BrowserTimeout:
            break
    if not entries:
        raise ValueError("No matching posts in the signed-in subreddit listing")
    metadata = SimpleNamespace(
        id=f"{FEED_BASE_URL}/r/{subreddit}/.rss", title=f"r/{subreddit}",
        link=f"{FEED_BASE_URL}/r/{subreddit}/",
        updated=max((entry.updated for entry in entries), key=datetime.fromisoformat),
    )
    return SimpleNamespace(feed=metadata, entries=entries)


def main():
    try:
        if not load_subreddits(SUBREDDITS_FILE):
            print("No subreddits configured; nothing to refresh.")
            return 0
        if not os.environ.get("REDDIT_BRAVE_PROFILE") and not os.environ.get("REDDIT_STORAGE_STATE"):
            raise ValueError("No Reddit session configured: set REDDIT_BRAVE_PROFILE or REDDIT_STORAGE_STATE.")
        with ExitStack() as stack:
            page = None
            profile = os.environ.get("REDDIT_BRAVE_PROFILE")
            if profile:
                directory = Path(profile).resolve()
                brave = (os.environ.get("REDDIT_BROWSER_EXECUTABLE")
                         or shutil.which("brave") or shutil.which("brave-browser"))
                if not brave or not (directory / "Default").is_dir():
                    raise ValueError("Expected an installed Brave browser and a signed-in dedicated profile.")
                playwright = stack.enter_context(sync_playwright())
                context = playwright.chromium.launch_persistent_context(
                    directory, executable_path=brave, headless=False,
                    ignore_default_args=["--password-store=basic", "--use-mock-keychain"],
                )
                stack.callback(context.close)
                page = context.new_page()
            elif os.environ.get("REDDIT_STORAGE_STATE"):
                try:
                    session = json.loads(os.environ["REDDIT_STORAGE_STATE"])
                    if not isinstance(session, dict) or not isinstance(session.get("cookies"), list):
                        raise ValueError()
                except ValueError:
                    raise ValueError("Invalid REDDIT_STORAGE_STATE. Renew the saved login.") from None
                playwright = stack.enter_context(sync_playwright())
                browser = playwright.chromium.launch(
                    executable_path=os.environ.get("REDDIT_BROWSER_EXECUTABLE"), headless=False,
                )
                stack.callback(browser.close)
                try:
                    context = browser.new_context(storage_state=session)
                except BrowserError:
                    raise ValueError("Could not load REDDIT_STORAGE_STATE. Renew the saved login.") from None
                page = context.new_page()
            return refresh_feeds(page)
    except (BrowserError, ValueError, OSError) as error:
        print(f"Feed refresh failed: {error}", file=sys.stderr)
        return 1


def refresh_feeds(page, subreddits_file=None, feeds_dir=None):
    """Refresh feeds only after every source has been fetched and validated."""
    subreddits = load_subreddits(subreddits_file or SUBREDDITS_FILE)
    if not subreddits:
        return 0
    destination_dir = Path(feeds_dir or FEEDS_DIR)

    pending = {}
    failures = []
    for index, subreddit in enumerate(subreddits):
        if index:
            time.sleep(SUBREDDIT_DELAY)
        print(f"Processing r/{subreddit}", flush=True)
        try:
            feed_data = scrape_listing(page, subreddit)
            pending[subreddit] = render_feed(feed_data, subreddit)
            print(f"Validated {len(feed_data.entries)} entries for r/{subreddit}", flush=True)
        except (BrowserError, ValueError) as error:
            print(f"Error updating r/{subreddit}: {error}", file=sys.stderr)
            failures.append(subreddit)

    if failures:
        print("Keeping existing feeds; failed: " + ", ".join(failures), file=sys.stderr)
        return 1

    destination_dir.mkdir(parents=True, exist_ok=True)
    for subreddit, content in pending.items():
        destination = destination_dir / f"{subreddit}.xml"
        temporary = destination.with_suffix(".xml.tmp")
        temporary.write_bytes(content)
        os.replace(temporary, destination)
    return 0


if __name__ == "__main__":
    sys.exit(main())
