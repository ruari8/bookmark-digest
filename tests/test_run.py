import unittest
from unittest.mock import patch

import click
from click.testing import CliRunner

import run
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

    def test_t3_fallbacks_follow_the_first_writer_in_order(self):
        engines = run.engines_from_config({"ai": {"t3": {
            "provider": "antigravity", "model": "gemini-4-neon", "workspace": "/tmp/w",
            "fallbacks": [{"provider": "claudeAgent", "model": "claude-opus-5-5", "options": {"effort": "high"}}],
        }}})
        self.assertEqual([(e.provider, e.model) for e in engines],
                         [("antigravity", "gemini-4-neon"), ("claudeAgent", "claude-opus-5-5")])
        self.assertEqual(engines[1].options, {"effort": "high"})
        self.assertEqual({str(e.workspace) for e in engines}, {"/tmp/w"})

    def test_checked_in_config_writes_with_neon_then_opus(self):
        engines = run.engines_from_config(run.load_config())
        self.assertEqual([e.model for e in engines], ["gemini-4-neon", "claude-opus-5-5"])

    def test_missing_model_and_unknown_engine_are_config_errors(self):
        with self.assertRaisesRegex(click.ClickException, "ai.t3.model"):
            run.engines_from_config({"ai": {"t3": {"provider": "claudeAgent"}}})
        with self.assertRaisesRegex(click.ClickException, "provider and a model"):
            run.engines_from_config({"ai": {"t3": {"provider": "a", "model": "b", "fallbacks": [{"provider": "c"}]}}})
        with self.assertRaisesRegex(click.ClickException, "Unknown ai.engine"):
            run.engines_from_config({"ai": {"engine": "gemini", "gemini": {"model": "x"}}})


if __name__ == "__main__":
    unittest.main()
