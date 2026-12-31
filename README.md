# Reddit RSS/ATOM Proxy

![Logo](logo.png)

This helps Feedly or FreshRSS grab the latest Atom feeds for various subreddits from Reddit by acting as an Atom proxy.

## Request a subreddit

To add a new subreddit to this repo, ask in Discord: https://discord.gg/8ek9e9yMfb

You can copy the available feed URLs from [here](https://nullcpy.github.io/reddit-rss).

## Host your own copy

- Fork the repo
- Update `subreddits.json` to add or remove subreddits (JSON object with subreddit names as keys and state objects as values)
- Give GitHub Actions Read/Write permissions on your repo in: https://github.com/yourusername/reddit-rss/settings/actions
- In **Settings → Pages → Build and deployment**, choose **Deploy from a branch** with branch `feeds` and folder `/(root)`. The workflow creates and updates that branch automatically.
- GitHub Actions schedules a refresh at minute 17 of every hour (UTC). Scheduled jobs wait a random 0–120 seconds before starting work. Manual runs skip this delay.

### Use a personal Reddit login

For a local refresh, install the Python requirements and sign in once using a
dedicated Brave profile. Run these commands from the repository root:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
mkdir -p playwright/.auth/brave-test
```

If Brave is not on your `PATH`, set `REDDIT_BROWSER_EXECUTABLE` to the full path
to `brave.exe` and use that path in the launch command (on Windows:
`$env:REDDIT_BROWSER_EXECUTABLE = "C:\path\to\brave.exe"`).

```sh
"${REDDIT_BROWSER_EXECUTABLE:-brave}" --user-data-dir="$PWD/playwright/.auth/brave-test" https://www.reddit.com/login/
```

Close that Brave instance after signing in. With a graphical desktop available,
run the updater using the same profile:

```sh
REDDIT_BRAVE_PROFILE=playwright/.auth/brave-test python scripts/update_feeds.py
```

The scraper opens each modern Reddit `/r/<subreddit>/new/` listing in a
visible browser and scrolls for up to 25 unique posts. It preserves discussion
permalinks as Atom entry IDs and writes the batch to `feeds/`. Feed state
(status, last refresh time, and unavailability reasons) is recorded in
`subreddits.json`. Banned or quarantined subreddits are skipped on subsequent
refreshes until their state changes. To pause a feed without removing it, set
its `status` to `"inactive"`; the feed stays paused across refreshes and is not
reset to `active` automatically.

### GitHub Actions session

After signing in with the dedicated Brave profile above, close its window and
use the authenticated GitHub CLI to set the repository secret. Substitute your
own repository name when using a fork.

```sh
python scripts/save_reddit_login.py nullcpy/reddit-rss
```

The helper sends the Reddit cookies directly to the repository's encrypted
`REDDIT_STORAGE_STATE` secret. Repeat this step after renewing an expired
session. The hosted workflow runs Brave on a virtual display and waits 65
seconds between communities. A failed scrape preserves the previous batch.
List only communities you intend to publish.

Use **Actions → Update Subreddit Feeds → Run workflow** for an immediate refresh
after deploying. The local updater writes XML to `feeds/`; the workflow commits
the generated feeds, `index.html`, and `.nojekyll` to the `feeds` branch and
updates `FEEDS.md` on the default branch.

Run regression tests with `python -m unittest discover -s tests -v` after
installing the requirements.

### Discord notifications

Create a repository secret named `DISCORD_WEBHOOK_URL` with a Discord channel webhook to receive:

- An alert with the Actions run link whenever the refresh workflow fails (for example, when the Reddit session expires)
- A message containing the feed URL whenever a subreddit is added to or removed from `subreddits.json`

Notifications are skipped if the secret is not set.

### RSS Feeds

`FEEDS.md` is regenerated automatically whenever a subreddit is added or removed. The published feed URLs use `https://<owner>.github.io/<repo>/<subreddit>.xml` by default; set a repository variable `PAGES_BASE_URL` to override the base URL. Both the published `index.html` page and `FEEDS.md` show each subreddit's status (Active, Paused, Banned, etc.) as a badge.

## Credits

Originally created by [Conor O'Neill](https://github.com/conoro) — [conoro/reddit-rss-proxy](https://github.com/conoro/reddit-rss-proxy), conor@conoroneill.com. Thanks for the original Reddit Atom proxy.
