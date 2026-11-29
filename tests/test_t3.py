import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.t3 import T3Thread, resolve_binary


def done(payload: dict, code: int = 0, stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], code, stdout=json.dumps(payload), stderr=stderr)


class T3ThreadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name) / "writer"
        self.engine = T3Thread(
            provider="claudeAgent", model="claude-opus-5-5", options={"effort": "high"},
            workspace=self.workspace, binary="/opt/t3",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_command_starts_a_waiting_json_thread_in_the_workspace(self):
        command = self.engine.command("Bookmark Notes issue 2026-11-29")
        self.assertEqual(command[:5], ["/opt/t3", "thread", "start", str(self.workspace), "-"])
        self.assertEqual(command[command.index("--provider") + 1], "claudeAgent")
        self.assertEqual(command[command.index("--model") + 1], "claude-opus-5-5")
        self.assertEqual(command[command.index("--option") + 1], "effort=high")
        self.assertEqual(command[-2:], ["--wait", "--json"])

    def test_run_sends_prompt_on_stdin_and_returns_reply(self):
        def fake_run(command, **kwargs):
            self.assertEqual(kwargs["input"], "PROMPT")
            return done({"threadId": "t1", "status": "completed", "reply": "# Title\n\nBody\n", "error": None})

        with patch("src.t3.subprocess.run", side_effect=fake_run):
            self.assertEqual(self.engine.run("PROMPT"), "# Title\n\nBody")
        self.assertTrue(self.workspace.is_dir())

    def test_unregistered_workspace_is_added_as_a_project_then_retried(self):
        calls = []

        def fake_run(command, **kwargs):
            calls.append(command[1:3])
            if command[1:3] == ["project", "add"]:
                return subprocess.CompletedProcess(command, 0, stdout="added", stderr="")
            if len(calls) == 1:
                return subprocess.CompletedProcess(command, 1, stdout="", stderr="No T3 Code project matches '/x'.")
            return done({"threadId": "t1", "status": "completed", "reply": "# Hi", "error": None})

        with patch("src.t3.subprocess.run", side_effect=fake_run):
            self.assertEqual(self.engine.run("PROMPT"), "# Hi")
        self.assertEqual(calls, [["thread", "start"], ["project", "add"], ["thread", "start"]])

    def test_failed_run_raises_with_the_error(self):
        failed = done({"threadId": "t1", "status": "failed", "reply": "", "error": "model_not_found"}, code=1)
        with patch("src.t3.subprocess.run", return_value=failed):
            with self.assertRaisesRegex(RuntimeError, "model_not_found"):
                self.engine.run("PROMPT")

    def test_thread_waiting_for_an_answer_raises(self):
        waiting = done({"threadId": "t1", "status": "waiting", "reply": "May I run this?", "error": None}, code=2)
        with patch("src.t3.subprocess.run", return_value=waiting):
            with self.assertRaisesRegex(RuntimeError, "approval"):
                self.engine.run("PROMPT")

    def test_non_json_output_raises_with_detail(self):
        broken = subprocess.CompletedProcess([], 1, stdout="", stderr="server not running")
        with patch("src.t3.subprocess.run", return_value=broken):
            with self.assertRaisesRegex(RuntimeError, "server not running"):
                self.engine.run("PROMPT")

    def test_bare_binary_falls_back_to_install_locations(self):
        home = Path(self.tmp.name)
        (home / ".local/bin").mkdir(parents=True)
        (home / ".local/bin/t3").write_text("")
        with patch("src.t3.shutil.which", return_value=None), patch.dict("os.environ", {"HOME": str(home)}):
            self.assertEqual(resolve_binary("t3"), str(home / ".local/bin/t3"))
        self.assertEqual(resolve_binary("/opt/t3"), "/opt/t3")

    def test_empty_reply_raises(self):
        empty = done({"threadId": "t1", "status": "completed", "reply": "  ", "error": None})
        with patch("src.t3.subprocess.run", return_value=empty):
            with self.assertRaisesRegex(RuntimeError, "no reply"):
                self.engine.run("PROMPT")


if __name__ == "__main__":
    unittest.main()
