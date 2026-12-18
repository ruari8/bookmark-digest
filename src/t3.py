"""Writer engine that runs one T3 Code thread and returns the agent's replies.

T3 Code drives the official harnesses (Claude Code, Codex, Antigravity) signed
in with this machine's own subscriptions, so switching subscription means
changing `provider` and `model` in config, not code.

There is no sandbox here. The agent runs as the user that runs T3, with the
tools its T3 project's runtime mode allows (see README, "The writer").
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Sequence

# The error `t3 project add` gives for a folder that is already a project.
ALREADY_REGISTERED = "ProjectAlreadyExistsError"
# Each provider gets its own folder under this root, so each is its own T3
# project and can have its own runtime mode.
DEFAULT_WORKSPACE_ROOT = "~/.local/share/bookmark-digest/t3"
# Where T3's installers put the launcher: macOS desktop app, then `t3 install` on Linux.
KNOWN_BINARIES = ("~/.t3/bin/t3", "~/.local/bin/t3")
# Ends the last prompt, so the finished thread leaves the T3 inbox. `t3 thread`
# can't settle a thread, but its agent can settle its own; T3 applies it when
# the turn ends, and keeps a failed turn's thread in the inbox.
SETTLE_NOTE = (
    "\n\nOne housekeeping step: before you reply, call the T3 Code tool t3_thread_organize once with "
    'action "settle" and no threadId. Don\'t mention it in your reply, and if the call fails, reply anyway.'
)


def resolve_binary(binary: str) -> str:
    """Use an explicit path as given; for a bare name, try PATH, then the install locations."""
    if "/" in binary:
        return str(Path(binary).expanduser())
    found = shutil.which(binary)
    if found:
        return found
    for candidate in KNOWN_BINARIES:
        path = Path(candidate).expanduser()
        if path.exists():
            return str(path)
    return binary


@dataclass
class T3Thread:
    provider: str
    model: str
    # A folder of its own, registered as its own T3 project.
    workspace: Path
    options: dict[str, str] = field(default_factory=dict)
    binary: str = "t3"
    # Only changes the prompt. T3 has no switch for the agent's web tools.
    search: bool = True
    timeout_seconds: int = 1800

    @property
    def label(self) -> str:
        return f"{self.model} via T3 ({self.provider})"

    def command(self, title: str) -> list[str]:
        command = [
            resolve_binary(self.binary),
            "thread", "start",
            str(Path(self.workspace).expanduser()),
            # Prompt goes over stdin to keep bookmark content out of argv.
            "-",
            "--title", title,
            "--provider", self.provider,
            "--model", self.model,
        ]
        for key, value in self.options.items():
            command += ["--option", f"{key}={value}"]
        command += ["--wait", "--json"]
        return command

    def send_command(self, thread_id: str) -> list[str]:
        return [resolve_binary(self.binary), "thread", "send", thread_id, "-", "--wait", "--json"]

    def run(self, prompts: Sequence[str], media: Sequence[Path] = ()) -> list[str]:
        """Run one thread, one turn per prompt, and return each turn's reply.

        `media` files are put in `media/` inside the workspace, where the
        agent starts, replacing whatever an earlier run left there.
        """
        workspace = Path(self.workspace).expanduser()
        workspace.mkdir(parents=True, exist_ok=True)
        self._register(workspace)
        self._stage_media(workspace / "media", media)
        title = f"Bookmark Notes issue {datetime.now():%Y-%m-%d}"
        # Only the last turn: a later message would unsettle the thread again.
        prompts = [*prompts[:-1], prompts[-1] + SETTLE_NOTE]
        thread_id, reply = _result(self._run(self.command(title), prompts[0], self.timeout_seconds))
        replies = [reply]
        for prompt in prompts[1:]:
            _, reply = _result(self._run(self.send_command(thread_id), prompt, self.timeout_seconds))
            replies.append(reply)
        return replies

    @staticmethod
    def _stage_media(folder: Path, media: Sequence[Path]) -> None:
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        for source in media:
            # A copy, not a link: these are the files the site serves, and the
            # agent's tools may rewrite what is in its folder.
            shutil.copy2(source, folder / source.name)

    def _register(self, workspace: Path) -> None:
        """Make the workspace its own T3 project.

        `t3 thread start` takes "a path inside a project", so without this a
        project registered higher up (the home folder, say) would claim the
        thread and run it there, with that project's runtime mode.
        """
        command = [resolve_binary(self.binary), "project", "add", str(workspace), "--title", f"bookmark-digest writer ({self.provider})"]
        added = self._run(command, None, 60)
        if added.returncode != 0 and ALREADY_REGISTERED not in _output(added):
            raise RuntimeError(f"t3 project add failed: {_output(added)[-2000:]}")

    def _run(self, command: list[str], prompt: str | None, timeout: int) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(command, input=prompt, capture_output=True, text=True, timeout=timeout)
        except FileNotFoundError as error:
            raise RuntimeError(f"{self.binary} not found; install T3 Code on this machine") from error
        except subprocess.TimeoutExpired as error:
            # Only the `t3` client is stopped. The thread itself keeps running in T3.
            raise RuntimeError(f"`t3 {command[1]} {command[2]}` gave no result within {timeout}s") from error


def _output(result: subprocess.CompletedProcess) -> str:
    return f"{result.stdout or ''}\n{result.stderr or ''}".strip()


def _result_json(stdout: str | None) -> dict | None:
    """The result object `--json` prints, even if log lines surround it."""
    text = (stdout or "").strip()
    for candidate in [text, *reversed(text.splitlines())]:
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and ("status" in data or "threadId" in data):
            return data
    return None


def _result(result: subprocess.CompletedProcess) -> tuple[str, str]:
    """The thread id and reply of a finished turn. Raises if the turn did not complete."""
    data = _result_json(result.stdout)
    if data is None:
        raise RuntimeError(f"t3 thread turn failed (exit {result.returncode}): {_output(result)[-4000:]}")
    thread = str(data.get("threadId") or "?")
    if result.returncode == 2 or data.get("status") == "waiting":
        raise RuntimeError(
            f"T3 thread {thread} stopped to wait for an approval or an answer, and is still waiting in T3 Code. "
            "Its project's runtime mode is too strict for this provider (see README)"
        )
    if data.get("status") != "completed" or result.returncode != 0:
        detail = data.get("error") or data.get("reply") or _output(result)
        raise RuntimeError(f"T3 thread {thread} ended {data.get('status')!r}: {str(detail)[-4000:]}")
    reply = (data.get("reply") or "").strip()
    if not reply:
        raise RuntimeError(f"T3 thread {thread} produced no reply")
    return thread, reply
