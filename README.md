# Bookmark Notes

Turns my X bookmarks into a small weekly paper at `bookmark.ruari.dev`.

Every Sunday it fetches the week's new bookmarks with Bird, has an agent research
and write an issue (with live web search for deep dives), renders a static site
with RSS, and emails me a link. If the run fails, it emails me the error instead.

```text
X bookmarks -> Bird (bookmarks, author threads, linked posts)
            -> SQLite checkpoint + my ratings/notes
            -> writer engine: T3 Code thread (Claude / Codex / Antigravity) or Codex CLI
            -> Markdown issue -> static HTML + RSS + cached media
            -> Resend email (new issue, or failure alert)
```

## Requirements

- Python 3.11+
- Node/npm for `npx @steipete/bird`
- X cookies in `config/cookies.json` (`auth_token`, `ct0`)
- For the default `t3` engine: T3 Code installed and running on this machine, signed in to the
  provider named in `ai.t3.provider`. For the `codex` engine: `codex login` with access to `ai.codex.model`
- `RESEND_API_KEY` in `.env`

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp config/cookies.example.json config/cookies.json   # add auth_token and ct0
cp .env.example .env                                 # add RESEND_API_KEY
```

`config/cookies.json` and `.env` are gitignored.

## Usage

```bash
.venv/bin/python run.py                     # weekly run: fetch, write, render, email
.venv/bin/python run.py --dry-run           # list what would go into the next issue
.venv/bin/python run.py --mode rebuild-site # re-render every issue from content/posts
.venv/bin/python run.py --mode serve        # local preview with private rating controls
.venv/bin/python run.py --mode test-email
```

Cron (Sunday 09:00):

```cron
0 9 * * 0 cd /path/to/bookmark-digest && .venv/bin/python run.py >> data/cron.log 2>&1
```

## The writer

`ai.engine` in `config/config.yaml` picks which subscription writes the issue.

**`t3` (default).** Starts one T3 Code thread with `t3 thread start ... --wait --json`.
T3 drives the official harness (Claude Code, Codex or Antigravity) with this
machine's own sign-in, so changing subscription means changing `ai.t3.provider`
and `ai.t3.model`. Each issue appears as a "Bookmark Notes issue <date>" thread
in T3 Code, so you can open it and see what the writer searched and read.

`ai.t3.fallbacks` lists further provider/model pairs, tried in order when the
writer before them fails or returns something that is not an issue (out of
usage, sign-in expired, model retired). The checked-in config writes with Gemini
4 Neon and falls back to Claude Opus 5.5. If every writer fails, the run fails
and the alert email lists each error. The log line `Written by ...` says which
one wrote the issue.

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
agent starts. The prompt tells the writer not to run commands or touch files,
which is a request, not a control. `codex exec --sandbox read-only` was stricter.
To contain it properly, run T3 for the writer as a separate Unix user with no
access to anything else.

A writer that times out is not stopped in T3: the pipeline moves on to the next
writer while that thread may still be running and using its subscription.

**`codex`.** Runs `codex exec` with `-c web_search="live"` and a read-only sandbox,
using `codex login`. (`codex --search` only affects the interactive TUI; `codex
exec` defaults to cached search.) When a model is retired the run fails with
`model_not_found`; `codex debug models` lists what the account can use.

## Private feedback

`--mode serve` shows rating buttons and note fields on each bookmark. Ratings
and notes are stored in `data/blog.sqlite3` and fed into the next issue's prompt
so it leans toward what I found interesting. They are never written into the
static HTML; the local page loads them from `/api/feedback`.

## Generated files

`site/`, `content/posts/*.md` and `data/` are runtime state on the server and
are gitignored.

## Tests

```bash
.venv/bin/python -m unittest discover -v
```
