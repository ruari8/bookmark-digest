"""Writer engine that runs one T3 Code thread and returns the agent's reply.

T3 Code drives the official harnesses (Claude Code, Codex, Antigravity) signed
in with this machine's own subscriptions, so switching subscription means
changing `provider` and `model` in config, not code.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

UNREGISTERED_PROJECT = "No T3 Code project matches"
# Where T3's installers put the launcher: macOS desktop app, then `t3 install` on Linux.
KNOWN_BINARIES = ("~/.t3/bin/t3", "~/.local/bin/t3")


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
    options: dict[str, str] = field(default_factory=dict)
    # An empty folder of its own, so the agent never starts inside this repo
    # (which holds the X cookies and the Resend key).
    workspace: Path = Path("~/.local/share/bookmark-digest/t3-workspace")
    binary: str = "t3"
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

    def run(self, prompt: str) -> str:
        workspace = Path(self.workspace).expanduser()
        workspace.mkdir(parents=True, exist_ok=True)
        title = f"Bookmark Notes issue {datetime.now():%Y-%m-%d}"
        result = self._start(title, prompt)
        if result.returncode != 0 and UNREGISTERED_PROJECT in _output(result):
            self._register(workspace)
            result = self._start(title, prompt)
        return _reply(result)

    def _start(self, title: str, prompt: str) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                self.command(title),
                input=prompt,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
            )
        except FileNotFoundError as error:
            raise RuntimeError(f"{self.binary} not found; install T3 Code on this machine") from error
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(f"T3 thread gave no result within {self.timeout_seconds}s") from error

    def _register(self, workspace: Path) -> None:
        added = subprocess.run(
            [resolve_binary(self.binary), "project", "add", str(workspace), "--title", "bookmark-digest writer"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if added.returncode != 0:
            raise RuntimeError(f"t3 project add failed: {_output(added)[-2000:]}")


def _output(result: subprocess.CompletedProcess) -> str:
    return f"{result.stdout or ''}\n{result.stderr or ''}".strip()


def _reply(result: subprocess.CompletedProcess) -> str:
    try:
        data = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError):
        raise RuntimeError(f"t3 thread start failed (exit {result.returncode}): {_output(result)[-4000:]}") from None
    thread = data.get("threadId", "?")
    if result.returncode == 2:
        raise RuntimeError(f"T3 thread {thread} stopped to ask a question or wait for approval; answer it in T3 Code")
    if data.get("status") != "completed" or result.returncode != 0:
        detail = data.get("error") or data.get("reply") or _output(result)
        raise RuntimeError(f"T3 thread {thread} ended {data.get('status')!r}: {str(detail)[-4000:]}")
    reply = (data.get("reply") or "").strip()
    if not reply:
        raise RuntimeError(f"T3 thread {thread} produced no reply")
    return reply
