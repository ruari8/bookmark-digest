import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.t3 import SETTLE_NOTE, T3Thread, resolve_binary


def done(payload: dict, code: int = 0, stderr: str = "", prefix: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], code, stdout=prefix + json.dumps(payload), stderr=stderr)


def completed(reply: str) -> subprocess.CompletedProcess:
    return done({"threadId": "t1", "status": "completed", "reply": reply, "error": None})


ADDED = subprocess.CompletedProcess([], 0, stdout="Added project 1 (x) at /w.", stderr="")
ALREADY = subprocess.CompletedProcess([], 1, stdout="", stderr="ProjectAlreadyExistsError: An active project already exists for '/w'.")


def t3(turns, project_result=ALREADY):
    """A fake `subprocess.run` for the `t3` CLI. `turns` are the results of
    `thread start` and each `thread send`, in order. Records every call."""
    calls = []
    remaining = list(turns)

    def fake_run(command, **kwargs):
        calls.append((command[1:3], command[3], kwargs.get("input")))
        result = project_result if command[1:3] == ["project", "add"] else remaining.pop(0)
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

    def run_one(self, result, project_result=ALREADY):
        patcher, calls = t3([result], project_result)
        with patcher:
            return self.engine.run(["PROMPT"])[0], calls

    def test_command_starts_a_waiting_json_thread_in_the_workspace(self):
        command = self.engine.command("Bookmark Notes issue 2026-11-29")
        self.assertEqual(command[:5], ["/opt/t3", "thread", "start", str(self.workspace), "-"])
        self.assertEqual(command[command.index("--provider") + 1], "claudeAgent")
        self.assertEqual(command[command.index("--model") + 1], "claude-opus-5-5")
        self.assertEqual(command[command.index("--option") + 1], "effort=high")
        self.assertEqual(command[-2:], ["--wait", "--json"])

    def test_run_registers_the_workspace_then_sends_the_prompt_on_stdin(self):
        reply, calls = self.run_one(completed("# Title\n\nBody\n"), ADDED)
        self.assertEqual(reply, "# Title\n\nBody")
        self.assertEqual([(call[0], call[2]) for call in calls], [(["project", "add"], None), (["thread", "start"], "PROMPT" + SETTLE_NOTE)])
        self.assertTrue(self.workspace.is_dir())

    def test_each_further_prompt_is_a_turn_in_the_same_thread(self):
        patcher, calls = t3([completed("notes"), completed("# Issue")])
        with patcher:
            replies = self.engine.run(["RESEARCH", "WRITE"])
        self.assertEqual(replies, ["notes", "# Issue"])
        self.assertEqual(calls[1], (["thread", "start"], str(self.workspace), "RESEARCH"))
        self.assertEqual(calls[2], (["thread", "send"], "t1", "WRITE" + SETTLE_NOTE))
        self.assertIn('t3_thread_organize once with action "settle"', SETTLE_NOTE)

    def test_a_failed_first_turn_stops_before_the_second(self):
        failed = done({"threadId": "t1", "status": "failed", "reply": "", "error": "out of usage"}, code=1)
        patcher, calls = t3([failed, completed("# Issue")])
        with patcher, self.assertRaisesRegex(RuntimeError, "out of usage"):
            self.engine.run(["RESEARCH", "WRITE"])
        self.assertEqual(len(calls), 2)

    def test_media_is_put_in_the_workspace_replacing_the_last_run(self):
        source = Path(self.tmp.name) / "site-media"
        source.mkdir()
        (source / "a.jpg").write_bytes(b"image")
        stale = self.workspace / "media"
        stale.mkdir(parents=True)
        (stale / "old.mp4").write_bytes(b"old")
        patcher, _ = t3([completed("# Hi")])
        with patcher:
            self.engine.run(["PROMPT"], media=[source / "a.jpg"])
        self.assertEqual([path.name for path in (self.workspace / "media").iterdir()], ["a.jpg"])
        self.assertEqual((self.workspace / "media" / "a.jpg").read_bytes(), b"image")

    def test_an_already_registered_workspace_is_fine(self):
        reply, _ = self.run_one(completed("# Hi"), ALREADY)
        self.assertEqual(reply, "# Hi")

    def test_registration_failure_raises_before_any_thread_starts(self):
        broken = subprocess.CompletedProcess([], 1, stdout="", stderr="server not running")
        patcher, calls = t3([completed("# Hi")], broken)
        with patcher, self.assertRaisesRegex(RuntimeError, "project add failed.*server not running"):
            self.engine.run(["PROMPT"])
        self.assertEqual([call[0] for call in calls], [["project", "add"]])

    def test_other_registration_errors_are_not_mistaken_for_already_registered(self):
        clash = subprocess.CompletedProcess([], 1, stdout="", stderr="TitleError: a project with that title already exists")
        patcher, _ = t3([completed("# Hi")], clash)
        with patcher, self.assertRaisesRegex(RuntimeError, "project add failed"):
            self.engine.run(["PROMPT"])

    def test_result_is_found_among_log_lines_and_when_pretty_printed(self):
        result = {"threadId": "t1", "status": "completed", "reply": "# Hi", "error": None}
        noisy = subprocess.CompletedProcess([], 0, stdout=f'warn: slow start\n{json.dumps(result)}\n{{"level": "info"}}\n', stderr="")
        pretty = subprocess.CompletedProcess([], 0, stdout=json.dumps(result, indent=2), stderr="")
        for output in (noisy, pretty):
            reply, _ = self.run_one(output)
            self.assertEqual(reply, "# Hi")

    def test_failed_run_raises_with_the_error(self):
        with self.assertRaisesRegex(RuntimeError, "model_not_found"):
            self.run_one(done({"threadId": "t1", "status": "failed", "reply": "", "error": "model_not_found"}, code=1))

    def test_failed_status_with_exit_zero_still_raises(self):
        with self.assertRaisesRegex(RuntimeError, "ended 'failed'.*no session"):
            self.run_one(done({"threadId": "t1", "status": "failed", "reply": None, "error": "no session"}, code=0))

    def test_thread_waiting_for_approval_raises(self):
        with self.assertRaisesRegex(RuntimeError, "t1 stopped to wait for an approval"):
            self.run_one(done({"threadId": "t1", "status": "waiting", "reply": None, "error": None}, code=2))

    def test_non_json_and_non_object_output_raise_with_detail(self):
        with self.assertRaisesRegex(RuntimeError, "server not running"):
            self.run_one(subprocess.CompletedProcess([], 1, stdout="", stderr="server not running"))
        with self.assertRaisesRegex(RuntimeError, "turn failed"):
            self.run_one(subprocess.CompletedProcess([], 0, stdout="[1, 2]", stderr=""))

    def test_timeout_raises_a_runtime_error(self):
        with self.assertRaisesRegex(RuntimeError, "no result within 1800s"):
            self.run_one(subprocess.TimeoutExpired(cmd="t3", timeout=1800))

    def test_empty_reply_raises(self):
        with self.assertRaisesRegex(RuntimeError, "no reply"):
            self.run_one(completed("  "))

    def test_bare_binary_falls_back_to_install_locations(self):
        home = Path(self.tmp.name)
        (home / ".local/bin").mkdir(parents=True)
        (home / ".local/bin/t3").write_text("")
        with patch("src.t3.shutil.which", return_value=None), patch.dict("os.environ", {"HOME": str(home)}):
            self.assertEqual(resolve_binary("t3"), str(home / ".local/bin/t3"))
        self.assertEqual(resolve_binary("/opt/t3"), "/opt/t3")


if __name__ == "__main__":
    unittest.main()
