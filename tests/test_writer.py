import unittest

from src.blog import BlogWriter, BookmarkContext, TweetContext


class FakeEngine:
    search = True

    def __init__(self, label: str, result):
        self.label = label
        self.result = result
        self.calls = 0

    def run(self, prompt: str) -> str:
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def bookmarks() -> list[BookmarkContext]:
    tweet = TweetContext(id="1", text="t", author_username="a", author_name="A", created_at="", tweet_url="https://x.com/a/status/1")
    return [BookmarkContext(bookmark=tweet)]


class BlogWriterFallbackTests(unittest.TestCase):
    def test_first_engine_writes_and_the_fallback_is_not_called(self):
        neon = FakeEngine("neon", "# Title\n\nBody")
        opus = FakeEngine("opus", "# Other\n\nBody")
        writer = BlogWriter([neon, opus])
        self.assertEqual(writer.write_post("brief", bookmarks()).title, "Title")
        self.assertEqual((writer.written_by, opus.calls), ("neon", 0))

    def test_failed_engine_falls_back_to_the_next(self):
        neon = FakeEngine("neon", RuntimeError("quota exhausted"))
        opus = FakeEngine("opus", "# From Opus\n\nBody")
        writer = BlogWriter([neon, opus])
        self.assertEqual(writer.write_post("brief", bookmarks()).title, "From Opus")
        self.assertEqual(writer.written_by, "opus")

    def test_reply_that_is_not_an_issue_falls_back(self):
        neon = FakeEngine("neon", "You have reached your weekly limit.")
        opus = FakeEngine("opus", "# From Opus\n\nBody")
        self.assertEqual(BlogWriter([neon, opus]).write_post("brief", bookmarks()).title, "From Opus")

    def test_all_engines_failing_raises_with_every_error(self):
        neon = FakeEngine("neon", RuntimeError("quota exhausted"))
        opus = FakeEngine("opus", "Usage limit reached.")
        with self.assertRaises(RuntimeError) as raised:
            BlogWriter([neon, opus]).write_post("brief", bookmarks())
        message = str(raised.exception)
        self.assertIn("neon: quota exhausted", message)
        self.assertIn("opus: output has no H1 title", message)


if __name__ == "__main__":
    unittest.main()
