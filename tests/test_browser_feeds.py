import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import feedparser
from playwright.sync_api import sync_playwright

from scripts import update_feeds as updater


USER = '<shreddit-app user-logged-in="true"></shreddit-app>'
POST = """<shreddit-post post-type="text" permalink="/r/test/comments/abc/hello/" author="writer"
post-title="Hello" created-timestamp="2026-11-19T08:00:00.000+0000"
content-href="https://example.org/"><div slot="text-body">Test body</div></shreddit-post>"""
IMAGE_POST = """<shreddit-post post-type="multi_media" permalink="/r/test/comments/img1/photo-only/" author="photog"
 post-title="Photo only" created-timestamp="2026-11-19T09:00:00.000+0000"
 content-href="https://i.redd.it/one.jpg">
 <img src="https://i.redd.it/one.jpg" alt="Photo only">
 <img src="https://i.redd.it/two.webp" alt="Second image">
</shreddit-post>"""
LINK_POST = """<shreddit-post post-type="link" permalink="/r/test/comments/link1/example/" author="writer"
post-title="Link post title" created-timestamp="2026-11-19T10:00:00.000+0000"
content-href="https://example.com/target"><div slot="post-media-container">Media</div></shreddit-post>"""


class BrowserFeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        executable = os.environ.get("REDDIT_BROWSER_EXECUTABLE") or pw.chromium.executable_path
        if not Path(executable).exists():
            executable = (shutil.which("brave-browser") or shutil.which("chromium")
                          or shutil.which("google-chrome"))
        if not executable:
            raise unittest.SkipTest("Chromium is required for listing tests")
        cls.browser = pw.chromium.launch(executable_path=executable)
        cls.addClassCleanup(cls.browser.close)

    def scrape(self, user, posts):
        page = self.browser.new_page()
        self.addCleanup(page.close)
        html = user + '<div id="siteTable">' + posts + '</div>'
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
        return updater.scrape_listing(page, "test")

    def test_signed_in_listing_renders_canonical_posts_only(self):
        posts = POST + POST + POST.replace("/r/test/", "/r/other/") + POST.replace(
            '<shreddit-post ', '<shreddit-post promoted ').replace("abc", "def")
        data = self.scrape(USER, posts)
        parsed = feedparser.parse(updater.render_feed(data, "test"))
        self.assertFalse(parsed.bozo)
        self.assertEqual(parsed.feed.id, "https://www.reddit.com/r/test/.rss")
        self.assertEqual(len(parsed.entries), 1)
        entry = parsed.entries[0]
        self.assertEqual(entry.id, "https://www.reddit.com/r/test/comments/abc/hello/")
        self.assertEqual(entry.title, "Hello")
        self.assertEqual(entry.author, "/u/writer")
        self.assertIn("https://example.org/", entry.content[0].value)
        self.assertEqual(entry.published, parsed.feed.updated)

    def test_self_post_does_not_append_redundant_link(self):
        self_post = POST.replace('content-href="https://example.org/"',
                                 'content-href="/r/test/comments/abc/hello/"')
        parsed = feedparser.parse(updater.render_feed(self.scrape(USER, self_post), "test"))
        self.assertNotIn("[link]", parsed.entries[0].content[0].value)
        self.assertIn("Test body", parsed.entries[0].content[0].value)

    def test_image_only_post_embeds_image_and_enclosures(self):
        data = self.scrape(USER, IMAGE_POST)
        parsed = feedparser.parse(updater.render_feed(data, "test"))
        self.assertFalse(parsed.bozo)
        entry = parsed.entries[0]
        content = entry.content[0].value
        self.assertIn("<img", content)
        self.assertIn('src="https://i.redd.it/one.jpg"', content)
        self.assertIn('alt="Photo only"', content)
        enclosure_urls = {link.href for link in entry.links if link.get("rel") == "enclosure"}
        self.assertEqual(enclosure_urls, {"https://i.redd.it/one.jpg", "https://i.redd.it/two.webp"})
        enclosure_types = {link.type for link in entry.links if link.get("rel") == "enclosure"}
        self.assertEqual(enclosure_types, {"image/jpeg", "image/webp"})

    def test_bad_timestamp_post_is_skipped_without_failing_batch(self):
        bad = POST.replace('created-timestamp="2026-11-19T08:00:00.000+0000"',
                           'created-timestamp="not-a-date"').replace("abc", "bad1")
        good = POST.replace("abc", "good1")
        data = self.scrape(USER, bad + good)
        self.assertEqual(len(data.entries), 1)
        self.assertEqual(data.entries[0].link, "https://www.reddit.com/r/test/comments/good1/hello/")

    def test_post_without_text_or_images_falls_back_to_title_link(self):
        bare = POST.replace('<div slot="text-body">Test body</div>', "")
        data = self.scrape(USER, bare)
        self.assertIn(data.entries[0].title, data.entries[0].content)
        self.assertIn(data.entries[0].link, data.entries[0].content)

    @patch.object(updater, "POST_LIMIT", 2)
    def test_collects_later_posts_on_scroll(self):
        lazy = """<script>window.addEventListener('wheel', () => {
            const post = document.querySelector('shreddit-post').cloneNode(true);
            post.setAttribute('permalink', '/r/test/comments/def/world/');
            document.body.append(post);
        }, {once: true});</script>"""
        data = self.scrape(USER, POST + lazy)
        self.assertEqual([entry.link.split("/")[-3] for entry in data.entries], ["abc", "def"])

    @patch.object(updater, "detail_body", return_value="Recovered link body text")
    def test_link_post_fetches_detail_body_for_text(self, detail):
        data = self.scrape(USER, LINK_POST)
        detail.assert_called_once()
        self.assertIn("Recovered link body text", data.entries[0].content)

    @patch.object(updater, "detail_body")
    def test_text_post_uses_listing_body_without_extra_fetch(self, detail):
        data = self.scrape(USER, POST)
        detail.assert_not_called()
        self.assertIn("Test body", data.entries[0].content)

    @patch.object(updater, "SELECTOR_TIMEOUT", 250)
    def test_signed_out_or_empty_listing_fails(self):
        for user, posts in [("", POST), (USER, "")]:
            with self.subTest(user=user), self.assertRaises(ValueError):
                self.scrape(user, posts)

    def test_malformed_session_fails_before_public_fetch(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "subreddits.json"
            source.write_text(json.dumps({"test": {"status": "active"}}), encoding="utf-8")
            with (patch.dict(os.environ, REDDIT_STORAGE_STATE="invalid"),
                  patch.object(updater, "SUBREDDITS_FILE", source),
                  patch.object(updater, "scrape_listing") as scrape):
                self.assertEqual(updater.main(), 1)
            scrape.assert_not_called()


if __name__ == "__main__":
    unittest.main()
