import re
import tempfile
import threading
import time
import unittest
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen

from src.blog import BlogState, BookmarkContext, TweetContext
from src.feedback import LINK_LIFETIME_DAYS, RatingRequestHandler, rating_url, sign, verified

SECRET = "test-secret"


FUTURE = int(time.time()) + 3600


def signed(bookmark_id: str, rating: int, expires: int = FUTURE) -> dict:
    return {"b": bookmark_id, "r": str(rating), "e": str(expires), "s": sign(SECRET, bookmark_id, rating, expires)}


class RatingLinkTests(unittest.TestCase):
    def test_link_is_signed_for_one_bookmark_rating_and_expiry(self):
        url = rating_url("https://b.dev/", SECRET, "123", 2)
        fields = {key: values[0] for key, values in parse_qs(urlparse(url).query).items()}
        self.assertTrue(url.startswith("https://b.dev/rate?"))
        self.assertEqual(verified(SECRET, fields), ("123", 2))
        self.assertIsNone(verified(SECRET, {**fields, "r": "3"}))       # a link cannot set another rating
        self.assertIsNone(verified(SECRET, {**fields, "b": "124"}))     # or rate another bookmark
        self.assertIsNone(verified(SECRET, {**fields, "e": str(int(fields["e"]) + 1)}))  # or live longer
        self.assertIsNone(verified("other-secret", fields))
        self.assertIsNone(verified(SECRET, signed("123", 9)))            # not a rating
        self.assertIsNone(verified(SECRET, {"b": "123"}))

    def test_link_expires(self):
        url = rating_url("https://b.dev", SECRET, "123", 2, now=1_000_000)
        fields = {key: values[0] for key, values in parse_qs(urlparse(url).query).items()}
        last_valid = 1_000_000 + LINK_LIFETIME_DAYS * 86400
        self.assertEqual(verified(SECRET, fields, now=last_valid), ("123", 2))
        self.assertIsNone(verified(SECRET, fields, now=last_valid + 1))

    def test_garbage_signatures_are_refused_without_raising(self):
        for bad in ("é", "\x00", "", "a" * 500):
            self.assertIsNone(verified(SECRET, {**signed("123", 2), "s": bad}))


class RatingServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = BlogState(Path(self.tmp.name) / "blog.sqlite3")
        tweet = TweetContext(id="123", text="A <b>demo</b>", author_username="demo", author_name="Demo", created_at="", tweet_url="https://x.com/demo/status/123")
        self.state.save_bookmark_contexts("2026-11-29-issue", [BookmarkContext(bookmark=tweet)])
        handler = partial(RatingRequestHandler, state_path=self.state.path, secret=SECRET, base_url="https://b.dev")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.server.RequestHandlerClass.log_message = lambda *args: None
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def get(self, url: str) -> tuple[int, str]:
        try:
            with urlopen(url, timeout=5) as response:
                return response.status, response.read().decode()
        except HTTPError as error:
            return error.code, error.read().decode()

    def post(self, fields: dict) -> tuple[int, str]:
        request = Request(f"{self.base}/rate", data=urlencode(fields).encode(), method="POST")
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, response.read().decode()
        except HTTPError as error:
            return error.code, error.read().decode()

    def fields(self, rating: int) -> dict:
        return signed("123", rating)

    def test_opening_a_link_saves_nothing_and_its_form_saves_the_rating(self):
        status, page = self.get(rating_url(self.base, SECRET, "123", 2))
        self.assertEqual(status, 200)
        self.assertIn("Saving: Strong", page)
        self.assertIn("A &lt;b&gt;demo&lt;/b&gt;", page)  # tweet text is escaped
        self.assertEqual(self.state.bookmark("123")["rating"], 0)

        self.assertIn('<form method="post" action="/rate"', page)
        form = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)">', page))
        self.assertEqual(set(form), {"b", "r", "e", "s"})
        self.assertEqual(self.post(form)[0], 200)  # what the page submits is accepted as is
        self.assertEqual(self.state.bookmark("123")["rating"], 2)

    def test_posting_saves_the_rating_and_a_later_note_without_losing_either(self):
        status, page = self.post(self.fields(2))
        self.assertEqual(status, 200)
        self.assertIn("Saved: Strong", page)
        self.assertIn("https://b.dev/posts/2026-11-29-issue/", page)
        self.assertEqual(self.state.bookmark("123")["rating"], 2)

        self.post({**self.fields(2), "note": "More 3D demos"})
        self.assertEqual(self.state.bookmark("123")["note"], "More 3D demos")

        self.post(self.fields(3))  # a second rating link carries no note field
        saved = self.state.bookmark("123")
        self.assertEqual((saved["rating"], saved["note"]), (3, "More 3D demos"))
        self.assertIn("More 3D demos", self.state.preference_brief())

    def test_bad_signature_unknown_bookmark_and_other_paths_are_refused(self):
        self.assertEqual(self.post({**self.fields(2), "s": "0" * 32})[0], 403)
        self.assertEqual(self.get(f"{self.base}/rate?b=123&r=2&e={FUTURE}&s=nope")[0], 403)
        self.assertEqual(self.get(f"{self.base}/rate?b=123&r=2&e={FUTURE}&s=%C3%A9")[0], 403)
        self.assertEqual(self.post(signed("123", 2, expires=int(time.time()) - 1))[0], 403)  # expired
        unknown = signed("999", 2)
        self.assertEqual(self.post(unknown)[0], 404)
        self.assertEqual(self.get(f"{self.base}/api/feedback?slug=x")[0], 404)
        self.assertEqual(self.get(f"{self.base}/")[0], 404)
        self.assertEqual(self.state.bookmark("123")["rating"], 0)

    def test_oversized_note_is_rejected(self):
        status, _ = self.post({**self.fields(2), "note": "x" * 9000})
        self.assertEqual(status, 413)


if __name__ == "__main__":
    unittest.main()
