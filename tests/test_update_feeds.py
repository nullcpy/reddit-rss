import io
import json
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


def sample_state(subreddits):
    """Create a sample state dict for testing."""
    return {name: {"status": "active"} for name in subreddits}


class ConfigTests(unittest.TestCase):
    def test_load_subreddits_from_json(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "subreddits.json"
            source.write_text(json.dumps({
                "LocalLLaMA": {"status": "active"},
                "ollama": {"status": "active"},
                "mcp": {"status": "active"},
            }), encoding="utf-8")
            self.assertEqual(updater.load_subreddits(source), ["LocalLLaMA", "ollama", "mcp"])

    def test_load_state_preserves_all_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "subreddits.json"
            source.write_text(json.dumps({
                "LocalLLaMA": {"status": "active"},
                "LOCALLLAMA": {"status": "active"},
                "mcp": {"status": "active"},
            }), encoding="utf-8")
            state = updater.load_state(source)
            # JSON keys are case-sensitive; all three are preserved
            self.assertEqual(len(state), 3)
            self.assertIn("LocalLLaMA", state)
            self.assertIn("LOCALLLAMA", state)
            self.assertIn("mcp", state)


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
        self.source = root / "subreddits.json"
        self.source.write_text(json.dumps(sample_state(["test", "other"])), encoding="utf-8")
        self.feeds = root / "feeds"
        self.feeds.mkdir()
        self.output = root / "github_output"
        self.patcher_source = patch.object(updater, "SUBREDDITS_FILE", self.source)
        self.patcher_feeds = patch.object(updater, "FEEDS_DIR", self.feeds)
        self.patcher_output = patch.dict(os.environ, {"GITHUB_OUTPUT": str(self.output)})
        self.patcher_source.start()
        self.patcher_feeds.start()
        self.patcher_output.start()
        self.addCleanup(self.patcher_source.stop)
        self.addCleanup(self.patcher_feeds.stop)
        self.addCleanup(self.patcher_output.stop)

    @patch.object(updater.time, "sleep")
    @patch.object(updater, "scrape_listing")
    def test_unreachable_feed_warns_and_publishes_the_rest(self, scrape, sleep):
        previous = self.feeds / "other.xml"
        previous.write_bytes(b"previous feed")
        scrape.side_effect = [sample_feed(), ValueError("signed out")]
        with patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(updater.refresh_feeds(None), 0)
        self.assertIn("::warning::Skipping r/other: signed out", err.getvalue())
        self.assertEqual(self.output.read_text(encoding="utf-8").strip(),
                         'failed=[{"name": "other", "reason": "signed out"}]')
        self.assertEqual(len(feedparser.parse((self.feeds / "test.xml").read_bytes()).entries), 2)
        self.assertEqual(previous.read_bytes(), b"previous feed")
        sleep.assert_called_with(65)

    @patch.object(updater.time, "sleep")
    @patch.object(updater, "scrape_listing")
    def test_total_failure_keeps_existing_feeds_and_fails(self, scrape, sleep):
        previous = self.feeds / "test.xml"
        previous.write_bytes(b"previous feed")
        scrape.side_effect = ValueError("No posts found")
        with patch("sys.stderr", io.StringIO()):
            self.assertEqual(updater.refresh_feeds(None), 1)
        self.assertEqual(previous.read_bytes(), b"previous feed")
        self.assertFalse((self.feeds / "other.xml").exists())

    @patch.object(updater.time, "sleep")
    @patch.object(updater, "scrape_listing")
    def test_banned_subreddit_is_skipped(self, scrape, sleep):
        state = sample_state(["test", "banned_sub"])
        state["banned_sub"] = {"status": "banned", "reason": "Copyright violation"}
        self.source.write_text(json.dumps(state), encoding="utf-8")
        scrape.return_value = sample_feed()
        with patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(updater.refresh_feeds(None), 0)
        self.assertIn("Skipping r/banned_sub (status: banned)", out.getvalue())
        scrape.assert_called_once()  # Only called for "test", not "banned_sub"
        self.assertTrue((self.feeds / "test.xml").exists())

    @patch.object(updater.time, "sleep")
    @patch.object(updater, "scrape_listing")
    def test_inactive_subreddit_is_skipped_and_preserved(self, scrape, sleep):
        state = sample_state(["test", "paused_sub"])
        state["paused_sub"] = {"status": "inactive", "last_refreshed": "2026-12-30T00:00:00+00:00"}
        self.source.write_text(json.dumps(state), encoding="utf-8")
        scrape.return_value = sample_feed()
        with patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(updater.refresh_feeds(None), 0)
        self.assertIn("Skipping r/paused_sub (status: inactive)", out.getvalue())
        # Only "test" gets scraped; "paused_sub" is skipped.
        scrape.assert_called_once_with(None, "test")
        saved = json.loads(self.source.read_text(encoding="utf-8"))
        # The manual "inactive" marker must survive, not be reset to "active".
        self.assertEqual(saved["paused_sub"]["status"], "inactive")
        self.assertTrue((self.feeds / "test.xml").exists())
        self.assertFalse((self.feeds / "paused_sub.xml").exists())

    @patch.object(updater.time, "sleep")
    @patch.object(updater, "scrape_listing")
    def test_refresh_updates_state_with_timestamp(self, scrape, sleep):
        scrape.return_value = sample_feed()
        with patch("sys.stderr", io.StringIO()):
            self.assertEqual(updater.refresh_feeds(None), 0)
        state = json.loads(self.source.read_text(encoding="utf-8"))
        self.assertIn("last_refreshed", state["test"])
        self.assertEqual(state["test"]["status"], "active")

    @patch.object(updater, "sync_playwright")
    def test_main_noop_with_empty_subreddits(self, playwright):
        self.source.write_text("{}", encoding="utf-8")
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
