# Bookmark Notes

Turns my X bookmarks into a small weekly paper at `bookmark.ruari.dev`.

Every Sunday it fetches the week's new bookmarks with Bird, has an agent research
them and write an issue, renders a static site with RSS, and emails me a link
with one-click rating links. If the run fails, it emails me the error instead.

```text
X bookmarks -> Bird (bookmarks, author threads, linked posts)
            -> images and videos downloaded for the writer
            -> brief: bookmarks + my ratings/notes + past issues
            -> T3 Code thread, turn 1: research every bookmark and theme
                              turn 2: write the issue, media placed inline
            -> Markdown issue -> static HTML + RSS
            -> Resend email (new issue + rating links, or failure alert)
```

## Requirements

- Python 3.11+
- Node/npm for `npx @steipete/bird`
- X cookies in `config/cookies.json` (`auth_token`, `ct0`)
- T3 Code installed and running on this machine, signed in to the providers named under `ai.t3`
- `ffmpeg` and `yt-dlp` on PATH, so the writer can study videos
- `RESEND_API_KEY` in `.env`, and `FEEDBACK_SECRET` for the rating links

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp config/cookies.example.json config/cookies.json   # add auth_token and ct0
cp .env.example .env                                 # add RESEND_API_KEY and FEEDBACK_SECRET
```

`config/cookies.json` and `.env` are gitignored.

## Usage

```bash
.venv/bin/python run.py                     # weekly run: fetch, write, render, email
.venv/bin/python run.py --dry-run           # list what would go into the next issue
.venv/bin/python run.py --mode rebuild-site # re-render every issue from content/posts
.venv/bin/python run.py --mode serve        # local preview with private rating controls
.venv/bin/python run.py --mode ratings      # serve the email's rating links (see Private feedback)
.venv/bin/python run.py --mode test-email
```

Cron (Sunday 09:00):

```cron
0 9 * * 0 cd /path/to/bookmark-digest && .venv/bin/python run.py >> data/cron.log 2>&1
```

## The writer

One T3 Code thread per issue, started with `t3 thread start ... --wait --json`.
T3 drives the official harness (Claude Code, Codex or Antigravity) with this
machine's own sign-in, so changing subscription means changing `ai.t3.provider`
and `ai.t3.model`. Each issue appears as a "Bookmark Notes issue <date>" thread
in T3 Code, so you can open it and see what the writer searched, read and watched.
The last prompt asks the agent to settle its own thread (`SETTLE_NOTE` in
`src/t3.py`), so a finished issue leaves the T3 inbox and sits under settled
threads. A failed or stopped thread stays in the inbox.

The thread takes two turns (`src/blog.py`, `build_research_prompt` and
`build_writing_prompt`):

1. **Research.** The writer opens what every bookmark links to, looks at the
   images, watches the videos that matter, researches an area when several
   bookmarks share it, and checks the past issues for follow-ups. Its notes are
   saved to `data/research/<issue>.md`.
2. **Write.** It writes the issue from those notes, leads with the strongest
   theme, links back to past issues it continues, and places images and videos
   next to the text that discusses them.

What the writer is given:

- **The brief**: each bookmark with its text, links, quoted and linked posts and
  author replies; my ratings and notes; and the last 12 issues (title, summary,
  section headings, link).
- **A `media/` folder** in its working directory with the bookmarks' images and
  videos (`StaticSiteBuilder.stage_media`). These are the site's own cached
  copies, so anything it embeds with `![caption](media/<file>)` is already
  published. A video becomes a player, and media on its own line gets a caption.
  Files over `blog.max_cached_media_mb` are left as links.
- **Web search and a shell.** How it studies a video is up to it.

`ai.t3.fallbacks` lists further provider/model pairs, tried in order when the
writer before them fails or returns something that is not an issue (out of
usage, sign-in expired, model retired). The checked-in config writes with Gemini
4 Neon and falls back to Claude Opus 5.5. If every writer fails, the run fails
and the alert email lists each error. The log line `Written by ...` and the
email say which one wrote the issue.

Each provider runs in its own folder, `<ai.t3.workspace_root>/<provider>`, which
the pipeline registers as its own T3 project. That lets each have its own
runtime mode, set in the T3 app (Settings, pick the project) or under
`projectSettingsOverrides` in T3's `settings.json`:

| Provider | Runtime mode | Why |
|---|---|---|
| `antigravity` | `full-access` | Any stricter mode stops for approval, even on a web search |
| `claudeAgent` | `auto` | Web search and tools run without asking. Its checks on risky actions are best-effort, not a sandbox |

A new folder (first run on a machine, or a changed `workspace_root`) is a new T3
project and starts in T3's default, `full-access`, until you set its mode.

A thread that stops for approval counts as a failed writer: the next one is
tried, and the stopped thread stays waiting in T3 until you dismiss it.

**There is no sandbox on this path.** The agent runs as the user that runs T3
and reads untrusted tweets and web pages. It can run any command that user can,
so a page that tricks it could read this repo's X cookies and Resend key. If
that user has passwordless sudo, as `deploy` does on the VPS, that is root on
the machine. The separate folder only sets where the
agent starts. The prompt tells the writer to stay inside its folder, which is a
request, not a control.
To contain it properly, run T3 for the writer as a separate Unix user with no
access to anything else.

A writer that times out is not stopped in T3: the pipeline moves on to the next
writer while that thread may still be running and using its subscription.

## Private feedback

Ratings and notes are stored in `data/blog.sqlite3` and fed into the next
issue's prompt so it leans toward what I found interesting. They are never
written into the static HTML.

**From the email.** Each bookmark in the notification email has four links: Low,
Useful, Strong, Top. Opening one saves that rating and offers a note field. The
links are signed with `FEEDBACK_SECRET`; each can only set the one rating on the
one bookmark it was made for, and stops working after 60 days. Without the
secret, the email has no rating links.

The page saves by submitting itself, so a mail scanner that only fetches links
changes nothing. One that also runs scripts (some corporate mail filters) would
save a rating; a personal inbox does not have one.

Anyone holding a link can also write that bookmark's note, and notes go into the
writer's prompt. So the brief presents notes as quoted taste signals, and the
prompt tells the writer never to treat them as instructions.

`run.py --mode ratings` serves the links on `127.0.0.1:<feedback.port>`. Set the
server up before putting `FEEDBACK_SECRET` in `.env`, or the emailed links 404:

```ini
# /etc/systemd/system/bookmark-digest-ratings.service
[Unit]
Description=Bookmark Notes rating links
After=network.target

[Service]
User=deploy
WorkingDirectory=/home/deploy/apps/bookmark-digest
ExecStart=/home/deploy/apps/bookmark-digest/.venv/bin/python run.py --mode ratings
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```nginx
# inside the bookmark.ruari.dev server block
location = /rate {
    proxy_pass http://127.0.0.1:8023;
    proxy_set_header Host $host;
}
```

**Locally.** `--mode serve` shows rating buttons and note fields on each
bookmark, plus a notes box for the whole issue. The page loads them from
`/api/feedback`, which only that local server has.

## Generated files

`site/`, `content/posts/*.md` and `data/` (state, research notes, logs) are runtime state on the server and
are gitignored.

## Tests

```bash
.venv/bin/python -m unittest discover -v
```
