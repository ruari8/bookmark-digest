import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.t3 import T3Thread, resolve_binary


def done(payload: dict, code: int = 0, stderr: str = "", prefix: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], code, stdout=prefix + json.dumps(payload), stderr=stderr)


ADDED = subprocess.CompletedProcess([], 0, stdout="Added project 1 (x) at /w.", stderr="")
ALREADY = subprocess.CompletedProcess([], 1, stdout="", stderr="ProjectAlreadyExistsError: An active project already exists for '/w'.")


def t3(thread_result, project_result=ALREADY):
    """A fake `subprocess.run` for the `t3` CLI that records which subcommands ran."""
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command[1:3], kwargs.get("input")))
        result = project_result if command[1:3] == ["project", "add"] else thread_result
        if isinstance(result, Exception):
            raise result
        return result

    return patch("src.t3.subprocess.run", side_effect=fake_run), calls


class T3ThreadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name) / "claudeAgent"
        self.engine = T3Thread(
            provider="claudeAgent", model="claude-opus-5-5", options={"effort": "high"},
            workspace=self.workspace, binary="/opt/t3",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def run_with(self, thread_result, project_result=ALREADY):
        patcher, calls = t3(thread_result, project_result)
        with patcher:
            return self.engine.run("PROMPT"), calls

    def test_command_starts_a_waiting_json_thread_in_the_workspace(self):
        command = self.engine.command("Bookmark Notes issue 2026-11-29")
        self.assertEqual(command[:5], ["/opt/t3", "thread", "start", str(self.workspace), "-"])
        self.assertEqual(command[command.index("--provider") + 1], "claudeAgent")
        self.assertEqual(command[command.index("--model") + 1], "claude-opus-5-5")
        self.assertEqual(command[command.index("--option") + 1], "effort=high")
        self.assertEqual(command[-2:], ["--wait", "--json"])

    def test_run_registers_the_workspace_then_sends_the_prompt_on_stdin(self):
        reply, calls = self.run_with(done({"threadId": "t1", "status": "completed", "reply": "# Title\n\nBody\n", "error": None}), ADDED)
        self.assertEqual(reply, "# Title\n\nBody")
        self.assertEqual(calls, [(["project", "add"], None), (["thread", "start"], "PROMPT")])
        self.assertTrue(self.workspace.is_dir())

    def test_an_already_registered_workspace_is_fine(self):
        reply, _ = self.run_with(done({"threadId": "t1", "status": "completed", "reply": "# Hi", "error": None}), ALREADY)
        self.assertEqual(reply, "# Hi")

    def test_registration_failure_raises_before_any_thread_starts(self):
        broken = subprocess.CompletedProcess([], 1, stdout="", stderr="server not running")
        patcher, calls = t3(done({"status": "completed", "reply": "# Hi"}), broken)
        with patcher, self.assertRaisesRegex(RuntimeError, "project add failed.*server not running"):
            self.engine.run("PROMPT")
        self.assertEqual([call[0] for call in calls], [["project", "add"]])

    def test_result_is_found_among_log_lines_and_when_pretty_printed(self):
        result = {"threadId": "t1", "status": "completed", "reply": "# Hi", "error": None}
        noisy = subprocess.CompletedProcess([], 0, stdout=f'warn: slow start\n{json.dumps(result)}\n{{"level": "info"}}\n', stderr="")
        pretty = subprocess.CompletedProcess([], 0, stdout=json.dumps(result, indent=2), stderr="")
        for output in (noisy, pretty):
            reply, _ = self.run_with(output)
            self.assertEqual(reply, "# Hi")

    def test_other_registration_errors_are_not_mistaken_for_already_registered(self):
        clash = subprocess.CompletedProcess([], 1, stdout="", stderr="TitleError: a project with that title already exists")
        patcher, _ = t3(done({"status": "completed", "reply": "# Hi"}), clash)
        with patcher, self.assertRaisesRegex(RuntimeError, "project add failed"):
            self.engine.run("PROMPT")

    def test_failed_run_raises_with_the_error(self):
        with self.assertRaisesRegex(RuntimeError, "model_not_found"):
            self.run_with(done({"threadId": "t1", "status": "failed", "reply": "", "error": "model_not_found"}, code=1))

    def test_failed_status_with_exit_zero_still_raises(self):
        with self.assertRaisesRegex(RuntimeError, "ended 'failed'.*no session"):
            self.run_with(done({"threadId": "t1", "status": "failed", "reply": None, "error": "no session"}, code=0))

    def test_thread_waiting_for_approval_raises(self):
        with self.assertRaisesRegex(RuntimeError, "t1 stopped to wait for an approval"):
            self.run_with(done({"threadId": "t1", "status": "waiting", "reply": None, "error": None}, code=2))

    def test_non_json_and_non_object_output_raise_with_detail(self):
        with self.assertRaisesRegex(RuntimeError, "server not running"):
            self.run_with(subprocess.CompletedProcess([], 1, stdout="", stderr="server not running"))
        with self.assertRaisesRegex(RuntimeError, "thread start failed"):
            self.run_with(subprocess.CompletedProcess([], 0, stdout="[1, 2]", stderr=""))

    def test_timeout_raises_a_runtime_error(self):
        with self.assertRaisesRegex(RuntimeError, "no result within 1800s"):
            self.run_with(subprocess.TimeoutExpired(cmd="t3", timeout=1800))

    def test_empty_reply_raises(self):
        with self.assertRaisesRegex(RuntimeError, "no reply"):
            self.run_with(done({"threadId": "t1", "status": "completed", "reply": "  ", "error": None}))

    def test_bare_binary_falls_back_to_install_locations(self):
        home = Path(self.tmp.name)
        (home / ".local/bin").mkdir(parents=True)
        (home / ".local/bin/t3").write_text("")
        with patch("src.t3.shutil.which", return_value=None), patch.dict("os.environ", {"HOME": str(home)}):
            self.assertEqual(resolve_binary("t3"), str(home / ".local/bin/t3"))
        self.assertEqual(resolve_binary("/opt/t3"), "/opt/t3")


if __name__ == "__main__":
    unittest.main()
