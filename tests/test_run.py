import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import click
from click.testing import CliRunner

import run
from src.blog import BookmarkContext, TweetContext
from src.emailer import EmailConfig


def enabled_email():
    return EmailConfig(enabled=True, from_address="a@x.dev", to_addresses=["b@x.dev"], resend_api_key="re_test")


class RunCliTests(unittest.TestCase):
    def test_default_mode_is_blog_and_failures_send_an_alert(self):
        with patch.object(run, "load_config", return_value={}), \
             patch.object(run, "load_email_config", return_value=enabled_email()), \
             patch.object(run, "run_blog_pipeline", side_effect=RuntimeError("model_not_found")), \
             patch.object(run, "send_failure_alert") as alert:
            result = CliRunner().invoke(run.main, [])

        self.assertEqual(result.exit_code, 1)
        alert.assert_called_once()
        self.assertIn("model_not_found", str(alert.call_args.args[1]))

    def test_dry_run_failures_do_not_email(self):
        with patch.object(run, "load_config", return_value={}), \
             patch.object(run, "load_email_config", return_value=enabled_email()), \
             patch.object(run, "run_blog_pipeline", side_effect=RuntimeError("boom")), \
             patch.object(run, "send_failure_alert") as alert:
            result = CliRunner().invoke(run.main, ["--dry-run"])
        self.assertEqual(result.exit_code, 1)
        alert.assert_not_called()

    def test_test_email_mode_sends_notification(self):
        with patch.object(run, "load_config", return_value={"blog": {"base_url": "http://localhost:8000"}}), \
             patch.object(run, "load_email_config", return_value=enabled_email()), \
             patch.object(run, "send_blog_notification") as send_mock:
            result = CliRunner().invoke(run.main, ["--mode", "test-email"])
        self.assertEqual(result.exit_code, 0, result.output)
        send_mock.assert_called_once()

    def test_codex_engine_reads_its_own_section(self):
        [engine] = run.engines_from_config({"ai": {
            "engine": "codex", "web_search": False,
            "codex": {"model": "gpt-6.1-sol", "reasoning_effort": "high"},
        }})
        self.assertIsInstance(engine, run.CodexCLI)
        self.assertEqual((engine.model, engine.reasoning_effort, engine.search), ("gpt-6.1-sol", "high", False))

    def test_t3_is_the_default_engine(self):
        [engine] = run.engines_from_config({"ai": {"t3": {
            "provider": "antigravity", "model": "gemini-4-neon", "options": {"thought_level": "high"},
        }}})
        self.assertIsInstance(engine, run.T3Thread)
        self.assertEqual((engine.provider, engine.model, engine.options), ("antigravity", "gemini-4-neon", {"thought_level": "high"}))
        self.assertTrue(engine.search)

    def test_t3_fallbacks_follow_the_first_writer_each_in_its_own_workspace(self):
        engines = run.engines_from_config({"ai": {"t3": {
            "provider": "antigravity", "model": "gemini-4-neon", "workspace_root": "/tmp/w",
            "fallbacks": [{"provider": "claudeAgent", "model": "claude-opus-5-5", "options": {"effort": "high"}}],
        }}})
        self.assertEqual([(e.provider, e.model) for e in engines],
                         [("antigravity", "gemini-4-neon"), ("claudeAgent", "claude-opus-5-5")])
        self.assertEqual(engines[1].options, {"effort": "high"})
        self.assertEqual([str(e.workspace) for e in engines], ["/tmp/w/antigravity", "/tmp/w/claudeAgent"])

    def test_t3_option_values_are_spelled_for_the_cli(self):
        [engine] = run.engines_from_config({"ai": {"t3": {
            "provider": "claudeAgent", "model": "m", "options": {"fastMode": True, "effort": "high", "n": 2},
        }}})
        self.assertEqual(engine.options, {"fastMode": "true", "effort": "high", "n": "2"})
        with self.assertRaisesRegex(click.ClickException, "plain value"):
            run.engines_from_config({"ai": {"t3": {"provider": "p", "model": "m", "options": {"effort": None}}}})

    def test_checked_in_config_has_a_t3_writer_and_a_fallback(self):
        engines = run.engines_from_config(run.load_config())
        self.assertGreaterEqual(len(engines), 2)
        self.assertTrue(all(isinstance(engine, run.T3Thread) for engine in engines))

    def test_malformed_ai_config_gives_a_clear_error(self):
        bad = {
            "ai.t3.model": {"ai": {"t3": {"provider": "claudeAgent"}}},
            "provider and a model": {"ai": {"t3": {"provider": "a", "model": "b", "fallbacks": [{"provider": "c"}]}}},
            "fallbacks.*must be a list": {"ai": {"t3": {"provider": "a", "model": "b", "fallbacks": {"provider": "c", "model": "d"}}}},
            "ai.t3 .*must be a mapping": {"ai": {"t3": "antigravity"}},
            "Unknown ai.engine": {"ai": {"engine": "gemini", "gemini": {"model": "x"}}},
        }
        for message, config in bad.items():
            with self.subTest(message), self.assertRaisesRegex(click.ClickException, message):
                run.engines_from_config(config)

    def test_when_every_writer_fails_the_run_alerts_with_each_error(self):
        class Failing:
            search = True

            def __init__(self, label):
                self.label = label

            def run(self, prompt):
                raise RuntimeError(f"{self.label} is out of usage")

        tweet = TweetContext(id="1", text="t", author_username="a", author_name="A", created_at="", tweet_url="https://x.com/a/status/1")
        with tempfile.TemporaryDirectory() as tmp:
            config = {"blog": {"state_path": f"{tmp}/blog.sqlite3", "content_dir": f"{tmp}/posts", "site_dir": f"{tmp}/site"}}
            with patch.object(run, "load_config", return_value=config), \
                 patch.object(run, "load_email_config", return_value=enabled_email()), \
                 patch.object(run, "engines_from_config", return_value=[Failing("neon"), Failing("opus")]), \
                 patch.object(run.BirdContextFetcher, "fetch_bookmarks", return_value=[BookmarkContext(bookmark=tweet)]), \
                 patch.object(run.BirdContextFetcher, "attach_linked_tweets", return_value=0), \
                 patch.object(run, "send_failure_alert") as alert:
                result = CliRunner().invoke(run.main, [])
            self.assertEqual(list((Path(tmp) / "posts").glob("*.md")), [])

        self.assertEqual(result.exit_code, 1)
        alert.assert_called_once()
        message = str(alert.call_args.args[1])
        self.assertIn("neon is out of usage", message)
        self.assertIn("opus is out of usage", message)


if __name__ == "__main__":
    unittest.main()
