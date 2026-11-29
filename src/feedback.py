"""One-click bookmark ratings from the notification email.

The email carries a signed link per bookmark and rating. Opening one shows a
small page that saves the rating and offers a note field. Ratings feed the
next issue's prompt (`BlogState.preference_brief`).

Only someone holding a link can rate. A link can only set the one rating it was
signed for, and stops working after LINK_LIFETIME_DAYS. A link holder can also
write the note, which is why the writer is told to treat notes as taste signals
and never as instructions (`BlogState.preference_brief`).
"""

from __future__ import annotations

import hashlib
import hmac
import html
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

from .blog import RATING_LABELS, BlogState

MAX_BODY_BYTES = 8192
RATE_PATH = "/rate"
LINK_LIFETIME_DAYS = 60
SIGNED_FIELDS = ("b", "r", "e", "s")


def sign(secret: str, bookmark_id: str, rating: int, expires: int) -> str:
    message = f"{bookmark_id}:{int(rating)}:{int(expires)}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()[:32]


def rating_url(base_url: str, secret: str, bookmark_id: str, rating: int, now: float | None = None) -> str:
    """A link that sets one rating on one bookmark, valid for LINK_LIFETIME_DAYS."""
    expires = int((time.time() if now is None else now) + LINK_LIFETIME_DAYS * 86400)
    query = urlencode({"b": bookmark_id, "r": int(rating), "e": expires, "s": sign(secret, bookmark_id, rating, expires)})
    return f"{base_url.rstrip('/')}{RATE_PATH}?{query}"


def verified(secret: str, fields: dict[str, str], now: float | None = None) -> tuple[str, int] | None:
    """The bookmark id and rating a request is signed for, or None."""
    try:
        bookmark_id, rating, expires = fields["b"], int(fields["r"]), int(fields["e"])
    except (KeyError, ValueError):
        return None
    if rating not in RATING_LABELS or not bookmark_id:
        return None
    expected = sign(secret, bookmark_id, rating, expires).encode("ascii")
    if not hmac.compare_digest(expected, fields.get("s", "").encode("utf-8", "replace")):
        return None
    if expires < (time.time() if now is None else now):
        return None
    return bookmark_id, rating


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>{title} - Bookmark Notes</title>
<style>
  :root {{ color-scheme: light dark; --ink: #1b1a17; --paper: #f7f4ec; --red: #9e2a1f; --muted: #5f5b52; --hairline: #d9d4c7; }}
  @media (prefers-color-scheme: dark) {{ :root {{ --ink: #ece8dc; --paper: #171612; --red: #e0705f; --muted: #a29d91; --hairline: #3a372f; }} }}
  body {{ margin: 0; padding: 2.5rem 1.25rem; background: var(--paper); color: var(--ink); font: 1.05rem/1.5 Georgia, serif; }}
  main {{ max-width: 34rem; margin: 0 auto; }}
  .label {{ font: 0.72rem ui-monospace, Menlo, monospace; letter-spacing: .08em; text-transform: uppercase; color: var(--red); margin: 0 0 .5rem; }}
  h1 {{ font-size: 1.7rem; line-height: 1.15; margin: 0 0 1rem; }}
  blockquote {{ margin: 0 0 1.5rem; padding-left: 1rem; border-left: 2px solid var(--red); color: var(--muted); }}
  textarea {{ width: 100%; min-height: 5rem; box-sizing: border-box; padding: .6rem; font: inherit; color: inherit; background: transparent; border: 1px solid var(--hairline); }}
  button {{ margin-top: .6rem; padding: .5rem 1rem; font: 0.8rem ui-monospace, Menlo, monospace; letter-spacing: .06em; text-transform: uppercase; color: var(--paper); background: var(--ink); border: 0; cursor: pointer; }}
  a {{ color: var(--red); }}
  label {{ display: block; margin-bottom: .4rem; }}
</style></head><body><main>
<p class="label">Bookmark Notes &middot; private rating</p>
{body}
</main></body></html>"""


def _hidden(fields: dict[str, str]) -> str:
    return "".join(
        f'<input type="hidden" name="{name}" value="{html.escape(fields.get(name, ""), quote=True)}">' for name in SIGNED_FIELDS
    )


def _quote(bookmark: dict) -> str:
    return (
        f'<blockquote><a href="{html.escape(bookmark["tweet_url"], quote=True)}">@{html.escape(bookmark["author_username"])}</a> '
        f'{html.escape(bookmark["text"][:280])}</blockquote>'
    )


def confirm_page(fields: dict[str, str], bookmark: dict, rating: int) -> str:
    """Shown for the emailed link. It saves by posting itself, so a mail
    scanner that only fetches the link changes nothing. A scanner that also
    runs scripts would save it; a personal inbox does not have one."""
    label = html.escape(RATING_LABELS[rating])
    body = (
        f"<h1>Saving: {label}</h1>{_quote(bookmark)}"
        f'<form method="post" action="{RATE_PATH}" id="rate">{_hidden(fields)}'
        f"<button>Save rating: {label}</button></form>"
        '<script>document.getElementById("rate").submit();</script>'
    )
    return PAGE.format(title="Saving rating", body=body)


def saved_page(fields: dict[str, str], bookmark: dict, rating: int, base_url: str) -> str:
    label = html.escape(RATING_LABELS[rating])
    issue = f"{base_url.rstrip('/')}/posts/{bookmark['post_slug']}/"
    body = (
        f"<h1>Saved: {label}</h1>{_quote(bookmark)}"
        f'<form method="post" action="{RATE_PATH}">{_hidden(fields)}'
        '<label for="note">Why? (optional, shapes the next issue)</label>'
        f'<textarea id="note" name="note" maxlength="1000">{html.escape(bookmark["note"])}</textarea>'
        "<button>Save note</button></form>"
        f'<p><a href="{html.escape(issue, quote=True)}">Back to the issue &rarr;</a></p>'
    )
    return PAGE.format(title="Rating saved", body=body)


def message_page(title: str, detail: str) -> str:
    return PAGE.format(title=html.escape(title), body=f"<h1>{html.escape(title)}</h1><p>{html.escape(detail)}</p>")


class RatingRequestHandler(BaseHTTPRequestHandler):
    """Serves `/rate` only. Everything else is 404."""

    timeout = 15  # seconds a client may stall before its connection is dropped

    def __init__(self, *args, state_path: Path, secret: str, base_url: str, **kwargs):
        self.state_path = state_path
        self.secret = secret
        self.base_url = base_url
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args):
        """Log the method and status only: the query string holds the link's signature."""
        super().log_message("%s %s", self.command or "-", args[1] if len(args) > 1 else "-")

    def _send(self, status: int, page: str):
        data = page.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(data)

    def _checked(self, fields: dict[str, str]) -> tuple[BlogState, dict, int] | None:
        """State, bookmark and rating for a validly signed request; else sends the error page."""
        signed = verified(self.secret, fields)
        if signed is None:
            self._send(403, message_page("Link not valid", "This rating link is incomplete or was not issued by Bookmark Notes."))
            return None
        bookmark_id, rating = signed
        state = BlogState(self.state_path)
        bookmark = state.bookmark(bookmark_id)
        if bookmark is None:
            self._send(404, message_page("Bookmark not found", "That bookmark is not in any published issue."))
            return None
        return state, bookmark, rating

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path != RATE_PATH:
            self._send(404, message_page("Not found", "Nothing lives here."))
            return
        fields = {key: values[0] for key, values in parse_qs(parsed.query).items()}
        checked = self._checked(fields)
        if checked:
            _, bookmark, rating = checked
            self._send(200, confirm_page(fields, bookmark, rating))

    def do_POST(self):
        if urlparse(self.path).path != RATE_PATH:
            self._send(404, message_page("Not found", "Nothing lives here."))
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY_BYTES:
            self._send(413, message_page("Too large", "That note is too long."))
            return
        form = parse_qs(self.rfile.read(length).decode("utf-8", errors="replace"), keep_blank_values=True)
        fields = {key: values[0] for key, values in form.items()}
        checked = self._checked(fields)
        if not checked:
            return
        state, bookmark, rating = checked
        # A rating link carries no note field: keep whatever note is stored.
        state.set_bookmark_feedback(fields["b"], rating, note=fields.get("note"))
        self._send(200, saved_page(fields, state.bookmark(fields["b"]) or bookmark, rating, self.base_url))
