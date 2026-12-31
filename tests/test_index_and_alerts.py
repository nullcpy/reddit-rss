import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import detect_changes as changes
from scripts import feeds_index, notify_discord, prune_site
from scripts.subreddits import feed_url


BASE = "https://example.github.io/reddit-rss"


class IndexTests(unittest.TestCase):
    def test_feed_url_and_markdown_index(self):
        self.assertEqual(feed_url("mcp", BASE + "/"), f"{BASE}/mcp.xml")
        states = {"mcp": {"status": "active"}, "ollama": {"status": "banned", "reason": "copyright"}}
        markdown = feeds_index.render_markdown(["mcp", "ollama"], BASE, states)
        self.assertIn("| r/mcp | https://example.github.io/reddit-rss/mcp.xml | Active |", markdown)
        self.assertIn("| r/ollama | https://example.github.io/reddit-rss/ollama.xml | Banned |", markdown)

    def test_markdown_shows_status_for_all_states(self):
        states = {
            "test": {"status": "inactive"},
            "other": {},
        }
        markdown = feeds_index.render_markdown(["test", "other"], BASE, states)
        self.assertIn("Paused", markdown)
        self.assertIn("Active", markdown)  # missing status defaults to active

    def test_empty_index(self):
        self.assertIn("No subreddits configured yet", feeds_index.render_markdown([], BASE))
        self.assertIn("No subreddits configured yet", feeds_index.render_html([], BASE))

    def test_html_index_has_auto_theme_copy_and_add_buttons(self):
        html = feeds_index.render_html(["mcp"], "https://example.org/a?b=1&c=2")
        self.assertIn("https://example.org/a?b=1&amp;c=2/mcp.xml", html)
        self.assertIn("--bg-primary: #faf8f5", html)
        self.assertIn("@media (prefers-color-scheme: dark)", html)
        self.assertIn("--bg-primary: #1a1814", html)
        self.assertIn("matchMedia('(prefers-color-scheme: dark)')", html)
        self.assertIn('class="copy-btn"', html)
        self.assertIn('class="add-btn"', html)
        self.assertIn('type="application/atom+xml"', html)
        self.assertIn("navigator.clipboard.writeText", html)
        self.assertIn("Want another subreddit? Ask in", html)
        self.assertNotIn("<footer>", html)
        self.assertNotIn("Generated from <code>subreddits.txt</code>", html)

    def test_html_index_shows_status_badge(self):
        states = {"mcp": {"status": "banned", "reason": "copyright"}}
        html = feeds_index.render_html(["mcp"], BASE, states)
        self.assertIn("status-badge badge-banned", html)
        self.assertIn("Banned", html)
        states = {"mcp": {"status": "inactive"}}
        html = feeds_index.render_html(["mcp"], BASE, states)
        self.assertIn("status-badge badge-inactive", html)
        self.assertIn("Paused", html)

    def test_cli_writes_requested_kind(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "subreddits.json"
            source.write_text(json.dumps({"mcp": {"status": "active"}}), encoding="utf-8")
            out = Path(directory) / "site"
            with patch("sys.argv", ["feeds_index.py", "--base-url", BASE,
                                    "--output-dir", str(out), "--subreddits", str(source)]):
                self.assertEqual(feeds_index.main(), 0)
            self.assertTrue((out / "FEEDS.md").exists())
            self.assertTrue((out / "index.html").exists())


class ChangeDetectionTests(unittest.TestCase):
    def test_detects_added_and_removed_feeds(self):
        published = [Path("mcp.xml"), Path("old.xml")]
        added, removed = changes.detect_changes(["mcp", "new"], published, BASE)
        self.assertEqual(added, [{"name": "new", "url": f"{BASE}/new.xml"}])
        self.assertEqual(removed, [{"name": "old", "url": f"{BASE}/old.xml"}])
        added, removed = changes.detect_changes([], [Path("mcp.xml")], BASE)
        self.assertEqual(added, [])
        self.assertEqual(removed, [{"name": "mcp", "url": f"{BASE}/mcp.xml"}])

    def test_non_refreshable_feeds_are_not_reported_added(self):
        published = []
        states = {
            "PiratingWebsites": {"status": "banned", "reason": "copyright"},
            "mcp": {"status": "active"},
        }
        added, removed = changes.detect_changes(
            ["PiratingWebsites", "mcp"], published, BASE, states)
        self.assertEqual(added, [{"name": "mcp", "url": f"{BASE}/mcp.xml"}])
        self.assertEqual(removed, [])

    def test_removed_wins_over_skipped_status(self):
        published = [Path("gone.xml")]
        states = {"gone": {"status": "banned"}}
        added, removed = changes.detect_changes([], published, BASE, states)
        self.assertEqual(added, [])
        self.assertEqual(removed, [{"name": "gone", "url": f"{BASE}/gone.xml"}])


class PruneSiteTests(unittest.TestCase):
    def test_prunes_orphaned_xml_only(self):
        with tempfile.TemporaryDirectory() as directory:
            site = Path(directory)
            (site / "kept.xml").write_text("feed")
            (site / "orphan.xml").write_text("feed")
            removed = prune_site.prune_site(site, ["kept"])
            self.assertEqual(removed, ["orphan.xml"])
            self.assertTrue((site / "kept.xml").exists())
            self.assertFalse((site / "orphan.xml").exists())

    def test_case_insensitive_names(self):
        with tempfile.TemporaryDirectory() as directory:
            site = Path(directory)
            (site / "Kept.xml").write_text("feed")
            removed = prune_site.prune_site(site, ["KEPT"])
            self.assertEqual(removed, [])
            self.assertTrue((site / "Kept.xml").exists())


class DiscordTests(unittest.TestCase):
    def test_noop_without_webhook(self):
        with (patch.dict(os.environ, {}, clear=True),
              patch.object(notify_discord.subprocess, "run") as run):
            with patch("sys.stdin", io.StringIO("hello")):
                self.assertEqual(notify_discord.main(), 0)
        run.assert_not_called()

    def test_posts_message_with_embeds_suppressed(self):
        result = subprocess.CompletedProcess([], 0, stdout="\n204", stderr="")
        with (patch.dict(os.environ, {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/test"}),
              patch.object(notify_discord.subprocess, "run", return_value=result) as run):
            with patch("sys.stdin", io.StringIO("Added r/mcp: https://example.org/mcp.xml\n")):
                self.assertEqual(notify_discord.main(), 0)
            args = run.call_args.args[0]
            self.assertEqual(args[-1], "https://discord.com/api/webhooks/test")
            payload = json.loads(run.call_args.kwargs["input"])
            self.assertEqual(payload["content"], "Added r/mcp: https://example.org/mcp.xml")
            self.assertEqual(payload["flags"], 4)
            self.assertEqual(payload["allowed_mentions"], {"parse": []})

    @patch.object(notify_discord.time, "sleep")
    def test_retries_on_rate_limit_and_warns_without_failing(self, sleep):
        limited = subprocess.CompletedProcess([], 0, stdout='{"message":"rate limited"}\n429', stderr="")
        rejected = subprocess.CompletedProcess([], 0, stdout='{"message":"forbidden"}\n403', stderr="")
        with (patch.dict(os.environ, {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/test"}),
              patch.object(notify_discord.subprocess, "run", side_effect=[limited, rejected]) as run,
              patch("sys.stderr", io.StringIO()) as err):
            with patch("sys.stdin", io.StringIO("hello")):
                self.assertEqual(notify_discord.main(), 0)
            self.assertEqual(run.call_count, 2)
            sleep.assert_called_once_with(2)
            self.assertIn("::warning::", err.getvalue())

    def test_empty_message_posts_nothing(self):
        with (patch.dict(os.environ, {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/test"}),
              patch.object(notify_discord.subprocess, "run") as run):
            with patch("sys.stdin", io.StringIO("   \n ")):
                self.assertEqual(notify_discord.main(), 0)
        run.assert_not_called()

    def test_missing_curl_warns_without_failing(self):
        with (patch.dict(os.environ, {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/test"}),
              patch.object(notify_discord.shutil, "which", return_value=None),
              patch("sys.stderr", io.StringIO()) as err):
            with patch("sys.stdin", io.StringIO("hello")):
                self.assertEqual(notify_discord.main(), 0)
            self.assertIn("::warning::", err.getvalue())

    def test_transport_error_warns_without_failing(self):
        broken = subprocess.CompletedProcess([], 1, stdout="", stderr="curl: (6) Could not resolve host")
        with (patch.dict(os.environ, {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/test"}),
              patch.object(notify_discord.subprocess, "run", return_value=broken),
              patch("sys.stderr", io.StringIO()) as err):
            with patch("sys.stdin", io.StringIO("hello")):
                self.assertEqual(notify_discord.main(), 0)
            self.assertIn("::warning::", err.getvalue())


if __name__ == "__main__":
    unittest.main()
