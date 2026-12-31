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
    from scripts.subreddits import (
        SUBREDDITS_FILE, load_subreddits, load_state, save_state,
        record_refresh, record_failure, should_refresh,
    )
except ModuleNotFoundError:
    from subreddits import (
        SUBREDDITS_FILE, load_subreddits, load_state, save_state,
        record_refresh, record_failure, should_refresh,
    )

ROOT = Path(__file__).resolve().parent.parent
FEEDS_DIR = ROOT / "feeds"
FEED_BASE_URL = "https://www.reddit.com"
POST_LIMIT = 25
SUBREDDIT_DELAY = 65
SELECTOR_TIMEOUT = 15000
PERMALINK = re.compile(r"/r/([^/]+)/comments/([a-z0-9]+)(?:/[^/?#]*)?/?")
IMAGE_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
}


def image_type(url):
    """Guess an enclosure MIME type from an image URL's file extension."""
    return IMAGE_TYPES.get(Path(urlparse(url).path).suffix.lower(), "image/jpeg")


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
        fe.link({"href": entry.link, "rel": "alternate"})
        fe.id(entry.id)
        if entry.updated:
            fe.updated(entry.updated)
        if entry.published:
            fe.published(entry.published)

        for url in getattr(entry, "enclosures", []):
            fe.link({"href": url, "rel": "enclosure", "type": image_type(url)})

        content = getattr(entry, "content", "")
        if content:
            fe.content(content, type="html")
        else:
            fe.summary(getattr(entry, "summary", ""))

    # Work around feedgen 1.0.0 bug: atom_entry() shadows the link dict with
    # the XML element, so rel/type attributes are never serialized. We patch
    # the serialized XML to add them back.
    xml = fg.atom_str(pretty=True)
    xml_str = xml.decode("utf-8")
    # Re-inject rel and type for enclosure links that feedgen dropped.
    for entry in feed_data.entries:
        for url in getattr(entry, "enclosures", []):
            mime = image_type(url)
            # Find the bare <link href="URL"/> and add rel/type.
            old = f'<link href="{url}"/>'
            new = f'<link href="{url}" rel="enclosure" type="{mime}"/>'
            xml_str = xml_str.replace(old, new)
    return xml_str.encode("utf-8")


DETAIL_BODY_JS = """() => {
    const post = document.querySelector('shreddit-post[permalink]');
    return post?.querySelector('[slot="text-body"]')?.innerText || '';
}"""


def detail_body(page, link):
    """Fetch a post's detail page to recover text-body the listing omits for link posts."""
    try:
        page.goto(link, wait_until="domcontentloaded", timeout=45000)
        page.locator("shreddit-post[permalink]").first.wait_for(timeout=SELECTOR_TIMEOUT)
        return page.evaluate(DETAIL_BODY_JS).strip()
    except (BrowserError, BrowserTimeout):
        return ""


def listing_post_text(page, link, text):
    """Listing cards omit text-body for link posts; fetch the post page to recover it."""
    if text.strip():
        return text
    return detail_body(page, link)


def listing_notice(page, subreddit):
    """Return the notice Reddit shows instead of posts (for example a ban)."""
    try:
        text = page.locator("body").inner_text(timeout=2000)
    except BrowserError:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for index, line in enumerate(lines):
        lowered = line.lower()
        if lowered.startswith(f"r/{subreddit.lower()} ") and any(
                state in lowered for state in ("banned", "private", "quarantined", "doesn't exist")):
            notice = line
            if index + 1 < len(lines):
                notice = f"{notice} {lines[index + 1]}"
            return notice
    return ""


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
        notice = listing_notice(page, subreddit)
        if notice:
            raise ValueError(f"Listing unavailable: {notice}") from None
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
            postType: post.getAttribute('post-type') || '',
            text: post.querySelector('[slot="text-body"]')?.innerText || '',
            images: Array.from(post.querySelectorAll('img, source, faceplate-image, shreddit-image'))
                .filter(el => {
                    // Skip avatars, decorative images, and link preview thumbnails.
                    const alt = (el.getAttribute('alt') || '').toLowerCase();
                    const src = (el.getAttribute('src') || '').toLowerCase();
                    const slot = el.closest('[slot]')?.getAttribute('slot') || '';
                    // Skip if in thumbnail slot (link preview) or avatar-related
                    return slot !== 'thumbnail'
                        && !alt.includes('avatar') && !src.includes('avatar')
                        && !src.startsWith('data:')
                        && !src.includes('external-preview.redd.it');
                })
                .map(el => {
                    // Prefer explicit src/data-src, then srcset last candidate.
                    let url = el.getAttribute('src') || el.getAttribute('data-src') || '';
                    if (!url && el.getAttribute('srcset')) {
                        const candidates = el.getAttribute('srcset').split(',').map(s => s.trim().split(' ')[0]).filter(Boolean);
                        url = candidates[candidates.length - 1] || '';
                    }
                    return url;
                }).filter(Boolean),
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
                print(f"Skipping r/{subreddit} post {match[2]}: invalid timestamp", file=sys.stderr)
                continue
            if not title or published.tzinfo is None:
                print(f"Skipping r/{subreddit} post {match[2]}: invalid title or timestamp", file=sys.stderr)
                continue
            link = urljoin(FEED_BASE_URL, post["path"])
            target = urljoin(FEED_BASE_URL, post["target"] or post["path"])
            # Prefer full-size i.redd.it URLs over preview.redd.it variants.
            def image_rank(url):
                if "i.redd.it" in url:
                    return 0
                if "preview.redd.it" in url:
                    return 1
                return 2
            def image_key(url):
                """Extract a dedup key from the URL (base filename or image ID)."""
                parsed = urlparse(url)
                # For i.redd.it/ID.ext, use ID (without extension)
                if "i.redd.it" in url:
                    return parsed.path.rsplit("/", 1)[-1].split("?")[0].split(".")[0]
                # For preview.redd.it/slug-v0-ID.ext?params, extract ID
                if "preview.redd.it" in url:
                    filename = parsed.path.rsplit("/", 1)[-1]
                    # Match patterns like ...-v0-iiwhyr9roaai1.png
                    if "-v0-" in filename:
                        return filename.split("-v0-")[-1].split(".")[0]
                    return filename.split("?")[0].split(".")[0]
                return parsed.path.rsplit("/", 1)[-1].split("?")[0].split(".")[0]
            
            raw_images = [urljoin(FEED_BASE_URL, src) for src in post["images"]
                          if src.startswith(("http://", "https://")) or not src.startswith("data:")]
            # Sort by preference, then deduplicate by image key.
            seen_keys = set()
            images = []
            for url in sorted(raw_images, key=image_rank):
                key = image_key(url)
                if key not in seen_keys:
                    seen_keys.add(key)
                    images.append(url)
            post_type = (post["postType"] or "").lower()
            if post_type == "link" and not (post["text"] or "").strip():
                body = detail_body(page, link)
            else:
                body = post["text"] or ""
            content = escape(body.strip()).replace("\n", "<br>")
            if images:
                first = images[0]
                content += f' <img src="{escape(first, quote=True)}" alt="{escape(title, quote=True)}" loading="lazy">'
            if urlparse(target).scheme in {"http", "https"} and target.rstrip("/") != link.rstrip("/"):
                content += f' <a href="{escape(target, quote=True)}">[link]</a>'
            if not body and not images:
                content = f'<a href="{escape(link, quote=True)}">{escape(title)}</a>'
            entries.append(SimpleNamespace(
                title=title, id=link, link=link, author=f"/u/{post['author'] or '[deleted]'}",
                published=published.isoformat(), updated=published.isoformat(),
                content=content.strip(), tags=[], enclosures=images,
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
            state = load_state(SUBREDDITS_FILE)
            return refresh_feeds(page, subreddits_file=SUBREDDITS_FILE)
    except (BrowserError, ValueError, OSError) as error:
        print(f"Feed refresh failed: {error}", file=sys.stderr)
        return 1


def report_failures(failures):
    """Expose skipped feeds to the workflow so it can report them to Discord."""
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as output:
        output.write(f"failed={json.dumps(failures)}\n")


def refresh_feeds(page, subreddits_file=None, feeds_dir=None):
    """Refresh each feed independently; unreachable ones keep their previous XML."""
    state = load_state(subreddits_file or SUBREDDITS_FILE)
    subreddits = list(state.keys())
    if not subreddits:
        return 0
    destination_dir = Path(feeds_dir or FEEDS_DIR)

    pending = {}
    failures = []
    for index, subreddit in enumerate(subreddits):
        if not should_refresh(state, subreddit):
            print(f"Skipping r/{subreddit} (status: {state[subreddit].get('status', 'unknown')})")
            continue
        if index:
            time.sleep(SUBREDDIT_DELAY)
        print(f"Processing r/{subreddit}", flush=True)
        try:
            feed_data = scrape_listing(page, subreddit)
            pending[subreddit] = render_feed(feed_data, subreddit)
            record_refresh(state, subreddit)
            print(f"Validated {len(feed_data.entries)} entries for r/{subreddit}", flush=True)
        except (BrowserError, ValueError) as error:
            print(f"::warning::Skipping r/{subreddit}: {error}", file=sys.stderr)
            record_failure(state, subreddit, str(error))
            failures.append({"name": subreddit, "reason": str(error)})

    save_state(state, subreddits_file or SUBREDDITS_FILE)
    report_failures(failures)

    if pending:
        destination_dir.mkdir(parents=True, exist_ok=True)
        for subreddit, content in pending.items():
            destination = destination_dir / f"{subreddit}.xml"
            temporary = destination.with_suffix(".xml.tmp")
            temporary.write_bytes(content)
            os.replace(temporary, destination)

    if failures:
        print("Skipped unreachable feeds (previous XML kept): "
              + ", ".join(failure["name"] for failure in failures), file=sys.stderr)
    if not pending:
        print("No feeds could be refreshed.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
