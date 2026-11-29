import unittest
from pathlib import Path

from src.blog import BlogWriter, BookmarkContext, TweetContext


class FakeEngine:
    search = True

    def __init__(self, label: str, issue, notes: str = "research notes"):
        self.label = label
        self.issue = issue
        self.notes = notes
        self.calls = []

    def run(self, prompts, media=()):
        self.calls.append((list(prompts), list(media)))
        if isinstance(self.issue, Exception):
            raise self.issue
        return [self.notes, self.issue]


def bookmarks() -> list[BookmarkContext]:
    tweet = TweetContext(id="1", text="t", author_username="a", author_name="A", created_at="", tweet_url="https://x.com/a/status/1")
    return [BookmarkContext(bookmark=tweet)]


class BlogWriterTests(unittest.TestCase):
    def test_researches_then_writes_in_two_turns_with_the_media(self):
        engine = FakeEngine("neon", "# Title\n\nBody", notes="what I learned")
        writer = BlogWriter([engine])
        post = writer.write_post("THE BRIEF", bookmarks(), media=[Path("/site/media/a.jpg")])
        [(prompts, media)] = engine.calls
        self.assertEqual(len(prompts), 2)
        self.assertIn("research only", prompts[0])
        self.assertIn("THE BRIEF", prompts[0])
        self.assertIn("Now write this week's issue", prompts[1])
        self.assertNotIn("THE BRIEF", prompts[1])
        self.assertEqual(media, [Path("/site/media/a.jpg")])
        self.assertEqual((post.title, writer.research_notes), ("Title", "what I learned"))

    def test_first_engine_writes_and_the_fallback_is_not_called(self):
        neon = FakeEngine("neon", "# Title\n\nBody")
        opus = FakeEngine("opus", "# Other\n\nBody")
        writer = BlogWriter([neon, opus])
        self.assertEqual(writer.write_post("brief", bookmarks()).title, "Title")
        self.assertEqual((writer.written_by, opus.calls), ("neon", []))

    def test_failed_engine_falls_back_to_the_next(self):
        neon = FakeEngine("neon", RuntimeError("quota exhausted"))
        opus = FakeEngine("opus", "# From Opus\n\nBody", notes="opus notes")
        writer = BlogWriter([neon, opus])
        self.assertEqual(writer.write_post("brief", bookmarks()).title, "From Opus")
        self.assertEqual((writer.written_by, writer.research_notes), ("opus", "opus notes"))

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
