import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import feedparser
from scripts import update_feeds as updater


def sample_feed(count=2):
    entries = []
    for index in range(1, count + 1):
        link = f"https://www.reddit.com/r/test/comments/post{index}/title/"
        entries.append(SimpleNamespace(
            title=f"Post {index}", id=link, link=link, author="/u/writer",
            published=f"2026-11-19T0{index}:00:00+00:00",
            updated=f"2026-11-19T0{index}:00:00+00:00",
            content="<p>Hello</p>" if index == 1 else "", tags=[],
        ))
    return SimpleNamespace(feed=SimpleNamespace(
        id="https://www.reddit.com/r/test/.rss", title="r/test",
        link="https://www.reddit.com/r/test/", updated="2026-11-19T02:00:00+00:00",
    ), entries=entries)


class ConfigTests(unittest.TestCase):
    def test_load_subreddits_comments_dedupe_and_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "subreddits.txt"
            source.write_text("# comment\n\n  LocalLLaMA  \nollama # inline\nmcp\nLOCALLLAMA\n", encoding="utf-8")
            self.assertEqual(updater.load_subreddits(source), ["LocalLLaMA", "ollama", "mcp"])
            source.write_text("ok\n../bad\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "line 2"):
                updater.load_subreddits(source)
            source.write_text("# only comments\n", encoding="utf-8")
            self.assertEqual(updater.load_subreddits(source), [])


class RenderTests(unittest.TestCase):
    def test_render_preserves_identity_content_and_order(self):
        output = feedparser.parse(updater.render_feed(sample_feed(), "test"))
        self.assertFalse(output.bozo)
        self.assertEqual(output.feed.id, "https://www.reddit.com/r/test/.rss")
        self.assertEqual(output.feed.link, "https://www.reddit.com/r/test/")
        self.assertEqual([entry.title for entry in output.entries], ["Post 1", "Post 2"])
        self.assertEqual(output.entries[0].id, "https://www.reddit.com/r/test/comments/post1/title/")
        self.assertEqual(output.entries[0].content[0].value, "<p>Hello</p>")
        self.assertEqual(output.entries[0].author, "/u/writer")


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.source = root / "subreddits.txt"
        self.source.write_text("test\nother\n", encoding="utf-8")
        self.feeds = root / "feeds"
        self.feeds.mkdir()
        self.patcher_source = patch.object(updater, "SUBREDDITS_FILE", self.source)
        self.patcher_feeds = patch.object(updater, "FEEDS_DIR", self.feeds)
        self.patcher_source.start()
        self.patcher_feeds.start()
        self.addCleanup(self.patcher_source.stop)
        self.addCleanup(self.patcher_feeds.stop)

    @patch.object(updater.time, "sleep")
    @patch.object(updater, "scrape_listing")
    def test_failed_batch_preserves_files_then_success_refreshes(self, scrape, sleep):
        previous = self.feeds / "test.xml"
        previous.write_bytes(b"previous feed")
        scrape.side_effect = [sample_feed(), ValueError("signed out")]
        self.assertEqual(updater.refresh_feeds(None), 1)
        self.assertEqual(previous.read_bytes(), b"previous feed")
        self.assertFalse((self.feeds / "other.xml").exists())

        scrape.side_effect = None
        scrape.return_value = sample_feed()
        self.assertEqual(updater.refresh_feeds(None), 0)
        self.assertEqual(len(feedparser.parse(previous.read_bytes()).entries), 2)
        self.assertTrue((self.feeds / "other.xml").exists())
        sleep.assert_called_with(65)

    @patch.object(updater, "sync_playwright")
    def test_main_noop_with_empty_subreddits(self, playwright):
        self.source.write_text("# nothing yet\n", encoding="utf-8")
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(updater.main(), 0)
        playwright.assert_not_called()

    @patch.object(updater, "scrape_listing")
    def test_main_fails_fast_without_session(self, scrape):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(updater.main(), 1)
        scrape.assert_not_called()

    @patch.object(updater, "scrape_listing")
    def test_main_rejects_invalid_storage_state(self, scrape):
        with patch.dict(os.environ, {"REDDIT_STORAGE_STATE": "invalid"}, clear=True):
            self.assertEqual(updater.main(), 1)
        scrape.assert_not_called()


if __name__ == "__main__":
    unittest.main()
