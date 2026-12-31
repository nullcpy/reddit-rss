"""Generate FEEDS.md and index.html listing the published feed URLs."""

import argparse
from html import escape
from pathlib import Path

try:
    from scripts.subreddits import feed_url, load_subreddits, load_states, status_label
except ModuleNotFoundError:
    from subreddits import feed_url, load_subreddits, load_states, status_label


DISCORD_URL = "https://discord.gg/8ek9e9yMfb"

STATUS_CLASSES = {
    "active": "badge-active",
    "inactive": "badge-inactive",
    "banned": "badge-banned",
    "private": "badge-private",
    "quarantined": "badge-quarantined",
    "not_found": "badge-not-found",
    "error": "badge-error",
}

HTML_HEAD = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="#faf8f5">
  <title>Reddit RSS Feeds</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,600;12..96,800&family=Inter:wght@400;500;600;700&family=Geist+Mono:wght@400;500&display=swap" rel="stylesheet">
  <style>
    :root {
      --bg-primary: #faf8f5;
      --bg-secondary: #ffffff;
      --bg-tertiary: #f2ede6;
      --text-primary: #1c1a17;
      --text-secondary: #3d3730;
      --text-muted: #7a6e64;
      --btn-on-accent: #ffffff;
      --accent: #0969da;
      --accent-stable: #1a7f37;
      --accent-beta: #bc4c00;
      --border: #e8e0d5;
      --shadow: 0 2px 16px -2px rgba(28, 26, 23, 0.08), 0 0 0 1px var(--border);
      --shadow-hover: 0 10px 24px -4px rgba(28, 26, 23, 0.14), 0 0 0 1px rgba(9, 105, 218, 0.3);
      --radius-sm: 8px;
      --radius-md: 12px;
      --font-sans: "Bricolage Grotesque", "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      --font-mono: "Geist Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      color-scheme: light;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg-primary: #1a1814;
        --bg-secondary: #201e1a;
        --bg-tertiary: #2a2723;
        --text-primary: #f0ede8;
        --text-secondary: #a89f94;
        --text-muted: #6b6358;
        --btn-on-accent: #0d1117;
        --accent: #58a6ff;
        --accent-stable: #3fb950;
        --accent-beta: #e8832a;
        --border: rgba(240, 237, 232, 0.08);
        --shadow: 0 4px 24px -4px rgba(0, 0, 0, 0.45), 0 0 0 1px var(--border);
        --shadow-hover: 0 16px 32px -6px rgba(0, 0, 0, 0.55), 0 0 0 1px rgba(88, 166, 255, 0.25);
        color-scheme: dark;
      }
    }
    * { margin: 0; padding: 0; box-sizing: border-box; }
    body {
      background: var(--bg-primary); color: var(--text-primary);
      font-family: var(--font-sans); line-height: 1.6; min-height: 100vh;
    }
    header { text-align: center; padding: 40px 20px 24px; }
    header h1 {
      font-size: clamp(2rem, 5vw, 3rem); font-weight: 800; letter-spacing: -0.03em;
      background: linear-gradient(135deg, var(--accent) 0%, var(--accent-stable) 50%, var(--accent-beta) 100%);
      -webkit-background-clip: text; background-clip: text; color: transparent;
    }
    header p { color: var(--text-secondary); margin-top: 8px; }
    code { font-family: var(--font-mono); }
    .container { max-width: 920px; margin: 0 auto; padding: 0 20px 40px; }
    .feed-list { list-style: none; display: flex; flex-direction: column; gap: 12px; }
    .feed-card {
      display: flex; align-items: center; justify-content: space-between; gap: 16px;
      padding: 16px 20px; background: var(--bg-secondary); border: 1px solid var(--border);
      border-radius: var(--radius-md); box-shadow: var(--shadow);
      transition: transform 0.2s ease, box-shadow 0.2s ease;
    }
    .feed-card:hover { transform: translateY(-1px); box-shadow: var(--shadow-hover); }
    .asset-left { min-width: 0; flex: 1; }
    .asset-title { font-weight: 700; font-size: 1.05rem; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .asset-subtitle { display: block; font-size: 0.82rem; color: var(--text-muted); overflow-wrap: anywhere; }
    .asset-right { display: flex; gap: 10px; flex-shrink: 0; }
    .status-badge {
      display: inline-block; padding: 2px 10px; border-radius: 999px;
      font-size: 0.68rem; font-weight: 700; letter-spacing: 0.02em;
      border: 1px solid transparent; vertical-align: middle;
    }
    .badge-active { background: rgba(26, 127, 55, 0.12); color: var(--accent-stable); border-color: rgba(26, 127, 55, 0.3); }
    .badge-inactive { background: rgba(122, 110, 100, 0.12); color: var(--text-muted); border-color: rgba(122, 110, 100, 0.3); }
    .badge-banned { background: rgba(188, 76, 0, 0.12); color: var(--accent-beta); border-color: rgba(188, 76, 0, 0.3); }
    .badge-private { background: rgba(9, 105, 218, 0.12); color: var(--accent); border-color: rgba(9, 105, 218, 0.3); }
    .badge-quarantined { background: rgba(188, 76, 0, 0.12); color: var(--accent-beta); border-color: rgba(188, 76, 0, 0.3); }
    .badge-not-found { background: rgba(188, 76, 0, 0.12); color: var(--accent-beta); border-color: rgba(188, 76, 0, 0.3); }
    .badge-error { background: rgba(188, 76, 0, 0.12); color: var(--accent-beta); border-color: rgba(188, 76, 0, 0.3); }
    .copy-btn, .add-btn {
      padding: 8px 16px; border-radius: var(--radius-sm); font-size: 0.82rem;
      font-weight: 700; text-decoration: none; white-space: nowrap; cursor: pointer;
      transition: opacity 0.2s ease, transform 0.2s ease;
    }
    .copy-btn { background: var(--bg-tertiary); color: var(--text-secondary); border: 1px solid var(--border); }
    .copy-btn.copied { color: var(--accent-stable); border-color: var(--accent-stable); }
    .add-btn { background: var(--accent); color: var(--btn-on-accent); border: 1px solid var(--accent); }
    .copy-btn:hover, .add-btn:hover { opacity: 0.92; transform: translateY(-2px); }
    .empty {
      padding: 24px; text-align: center; color: var(--text-secondary);
      background: var(--bg-secondary); border: 1px solid var(--border); border-radius: var(--radius-md);
    }
    a { color: var(--accent); }
    @media (max-width: 600px) {
      .feed-card { flex-direction: column; align-items: stretch; }
      .asset-right { justify-content: flex-end; }
    }
  </style>
</head>
<body>
  <header>
    <h1>Reddit RSS Feeds</h1>
    <p>Want another subreddit? Ask in <a href="https://discord.gg/8ek9e9yMfb">Discord</a>.</p>
  </header>
  <main class="container">
    <ul class="feed-list">
"""

HTML_FOOT = """    </ul>
  </main>
  <script>
    const themeColor = document.querySelector('meta[name="theme-color"]');
    const darkMode = window.matchMedia('(prefers-color-scheme: dark)');
    const syncThemeColor = () => themeColor.setAttribute('content', darkMode.matches ? '#1a1814' : '#faf8f5');
    syncThemeColor();
    darkMode.addEventListener('change', syncThemeColor);

    document.querySelectorAll('.copy-btn').forEach(button => {
      button.addEventListener('click', async () => {
        const url = button.dataset.url;
        try {
          await navigator.clipboard.writeText(url);
        } catch (error) {
          const input = document.createElement('textarea');
          input.value = url;
          document.body.append(input);
          input.select();
          document.execCommand('copy');
          input.remove();
        }
        const original = button.textContent;
        button.textContent = 'Copied!';
        button.classList.add('copied');
        setTimeout(() => {
          button.textContent = original;
          button.classList.remove('copied');
        }, 1500);
      });
    });
  </script>
</body>
</html>
"""


def render_markdown(subreddits, base_url, states=None):
    lines = [
        "# Subreddit Feeds",
        "",
        "Auto-generated from `subreddits.json`. Copy a URL into your RSS reader:",
        "",
    ]
    if subreddits:
        lines += ["| Subreddit | Feed URL | Status |", "| --- | --- | --- |"]
        for name in subreddits:
            entry = (states or {}).get(name, {})
            status = entry.get("status", "active")
            label = status_label(states or {}, name)
            lines.append(f"| r/{name} | {feed_url(name, base_url)} | {label} ({status}) |")
    else:
        lines.append("_No subreddits configured yet._")
    return "\n".join(lines) + "\n"


def render_html(subreddits, base_url, states=None):
    states = states or {}
    if subreddits:
        rows = "\n".join(
            """      <li class="feed-card">
        <div class="asset-left">
          <div class="asset-title">r/{name} <span class="status-badge {badge_class}">{status_label}</span></div>
          <code class="asset-subtitle">{url}</code>
        </div>
        <div class="asset-right">
          <button type="button" class="copy-btn" data-url="{url}">Copy</button>
          <a class="add-btn" href="{url}" rel="alternate" type="application/atom+xml" title="Add r/{name} to your RSS reader">Add</a>
        </div>
      </li>""".format(
                name=escape(name),
                url=escape(feed_url(name, base_url), quote=True),
                badge_class=STATUS_CLASSES.get(states.get(name, {}).get("status", "active"), "badge-active"),
                status_label=escape(status_label(states, name)),
            )
            for name in subreddits
        )
    else:
        rows = f'      <li class="empty">No subreddits configured yet. Request one in <a href="{DISCORD_URL}">Discord</a>.</li>'
    return HTML_HEAD + rows + "\n" + HTML_FOOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True, help="GitHub Pages base URL")
    parser.add_argument("--output-dir", default=".", help="Directory for FEEDS.md and index.html")
    parser.add_argument("--kind", choices=("all", "markdown", "html"), default="all")
    parser.add_argument("--subreddits", default=None, help="Path to subreddits.json")
    args = parser.parse_args()

    subreddits = load_subreddits(args.subreddits)
    states = load_states(args.subreddits)
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    if args.kind in ("all", "markdown"):
        (output / "FEEDS.md").write_text(render_markdown(subreddits, args.base_url, dict(states)), encoding="utf-8")
    if args.kind in ("all", "html"):
        (output / "index.html").write_text(render_html(subreddits, args.base_url, dict(states)), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
