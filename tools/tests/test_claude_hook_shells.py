"""Tests that every Claude Code hook command of the marketplace lets a harmless call go ahead in each shell it can meet.

Claude Code runs a shell-form hook with no `shell` field in Git Bash on
Windows and in `sh` on macOS and Linux, and in PowerShell on Windows when Git
Bash isn't installed: "Defaults to `"bash"`, or to `"powershell"` on Windows
when Git Bash isn't installed" (https://code.claude.com/docs/en/hooks, the
`shell` field). It "auto-detects `pwsh.exe` ... and falls back to
`powershell.exe`", and rewrites `${CLAUDE_PROJECT_DIR}` and
`${CLAUDE_PLUGIN_ROOT}` to PowerShell's `${env:NAME}` form (same page, "Windows
PowerShell tool"). These tests run each rendered command the same way, with the
command's own plugin folder as the plugin root and a real payload of its event.

In the POSIX shell the command has to exit 0 and print no verdict that stops
the call, and the gate's command has to deny a main-thread source edit, so the
hook really ran. PowerShell cannot parse a POSIX command, so there it fails
before it runs anything: exit 1 with a `ParserError`, no exit 2 and no
verdict. Claude Code then lets the call go ahead because every handler sets
`onFailure: continue`, the fix the same page gives under "Failed hooks on
Windows without Git Bash", which tests/test_claude_wiring.py checks. The
PowerShell runs take every folder that holds `sh.exe` off the path, so no Git
Bash is reachable.

The hooks start on the first `python3` or `python` the command's own pick
accepts, with the folder of HOOK_PYTHON first on the path, so CI runs them on
the oldest Python they support.
"""

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.conftest import HOOK_PYTHON, REPO_ROOT
from tests.process_tree import run_bounded

MARKETPLACE = REPO_ROOT / ".claude-plugin" / "marketplace.json"
PLACEHOLDERS = ("CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_ROOT")
ON_WINDOWS = sys.platform == "win32"


@dataclass(frozen=True, slots=True)
class Handler:
    """One command handler of one hook plugin, on one event."""

    plugin: str
    folder: Path
    event: str
    handler: dict

    @property
    def id(self) -> str:
        return f"{self.plugin}-{self.event}"


def handlers() -> Iterator[Handler]:
    for entry in json.loads(MARKETPLACE.read_text(encoding="utf-8"))["plugins"]:
        for event, groups in (entry.get("hooks") or {}).items():
            for group in groups:
                for handler in group["hooks"]:
                    yield Handler(entry["name"], REPO_ROOT / entry["source"], event, handler)


HANDLERS = list(handlers())


def git_bash() -> str | None:
    """Git Bash on Windows, found from git itself, because `bash` on the path can be WSL's."""
    git = shutil.which("git")
    if git is None:
        return None
    exec_path = subprocess.run([git, "--exec-path"], capture_output=True, text=True, check=False).stdout.strip()
    bash = Path(exec_path).parents[2] / "bin" / "bash.exe" if exec_path else None
    return str(bash) if bash and bash.is_file() else None


POSIX_SHELL = git_bash() if ON_WINDOWS else shutil.which("sh")
POWERSHELLS = [path for path in (shutil.which("pwsh"), shutil.which("powershell")) if path] if ON_WINDOWS else []


def payload(event: str, project: Path, transcript: Path) -> dict:
    """A payload of the shape Claude Code sends on the event, for a call no hook has reason to stop."""
    common = {
        "session_id": "shell-check",
        "transcript_path": str(transcript),
        "cwd": str(project),
        "permission_mode": "default",
        "hook_event_name": event,
    }
    specific = {
        "PreToolUse": {"tool_name": "Bash", "tool_input": {"command": "git status", "description": "Show status"}, "tool_use_id": "toolu_1"},
        "PostToolUse": {
            "tool_name": "Edit",
            "tool_input": {"file_path": str(project / "notes.txt"), "old_string": "a", "new_string": "b"},
            "tool_response": {"filePath": str(project / "notes.txt"), "success": True},
            "tool_use_id": "toolu_2",
        },
        "SessionStart": {"source": "startup"},
        "PreCompact": {"trigger": "manual", "custom_instructions": ""},
        "TaskCreated": {"task_id": "1", "task_subject": "Check the shells"},
        "TaskCompleted": {"task_id": "1", "task_subject": "Check the shells"},
        "Stop": {"stop_hook_active": False, "last_assistant_message": "Done."},
        "MessageDisplay": {"message": "Done."},
        "SubagentStart": {"agent_id": "agent-1", "agent_type": "general-purpose"},
    }
    return {**common, **specific.get(event, {})}


def stops_the_call(stdout: str) -> bool:
    """Whether a hook's standard output holds a verdict that stops the call or the turn."""
    try:
        verdict = json.loads(stdout) if stdout.strip() else {}
    except ValueError:
        return False
    if not isinstance(verdict, dict):
        return False
    specific = verdict.get("hookSpecificOutput") or {}
    return verdict.get("decision") == "block" or verdict.get("continue") is False or specific.get("permissionDecision") == "deny"


def environment(home: Path, project: Path, folder: Path, path: str) -> dict[str, str]:
    return {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "CLAUDE_PROJECT_DIR": str(project),
        "CLAUDE_PLUGIN_ROOT": str(folder),
        "PATH": path,
    }


def hook_python_first(path: str) -> str:
    return os.pathsep.join([str(Path(HOOK_PYTHON).parent), path])


def without_git_bash(path: str) -> str:
    return os.pathsep.join(folder for folder in path.split(os.pathsep) if folder and not (Path(folder) / "sh.exe").exists())


@pytest.fixture
def places(tmp_path) -> tuple[Path, Path, Path]:
    home, project = tmp_path / "home", tmp_path / "project"
    home.mkdir()
    project.mkdir()
    transcript = project / "transcript.jsonl"
    transcript.write_text("", encoding="utf-8")
    return home, project, transcript


def test_every_hook_plugin_has_a_handler_to_check():
    assert {handler.plugin for handler in HANDLERS} >= {"hook-preflight-gate", "hook-task-list-sync", "hook-no-ai-markers-check"}


@pytest.mark.skipif(POSIX_SHELL is None, reason="no Git Bash on this Windows machine" if ON_WINDOWS else "no sh on this machine")
@pytest.mark.parametrize("handler", HANDLERS, ids=lambda handler: handler.id)
def test_the_command_exits_0_and_allows_in_the_shell_claude_code_picks(places, handler):
    # Given the command, its own plugin folder and a harmless payload of its event
    home, project, transcript = places
    data = json.dumps(payload(handler.event, project, transcript))

    # When the POSIX shell runs it, as Claude Code does with no shell set
    result = run_bounded(
        [POSIX_SHELL, "-c", handler.handler["command"]],
        input=data,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment(home, project, handler.folder, hook_python_first(os.environ["PATH"])),
        cwd=project,
    )

    # Then it exits 0 and stops nothing
    assert result.returncode == 0, result.stderr
    assert not stops_the_call(result.stdout), result.stdout


GATE = [handler for handler in HANDLERS if handler.plugin == "hook-preflight-gate" and handler.event == "PreToolUse"]


@pytest.mark.skipif(POSIX_SHELL is None, reason="no Git Bash on this Windows machine" if ON_WINDOWS else "no sh on this machine")
@pytest.mark.parametrize("handler", GATE, ids=lambda handler: handler.id)
def test_the_gate_command_denies_a_main_thread_source_edit_in_the_shell_claude_code_picks(places, handler):
    # Given the gate's command, its own plugin folder and a main-thread Edit of a source file
    home, project, transcript = places
    data = json.dumps({**payload("PreToolUse", project, transcript), "tool_name": "Edit", "tool_input": {"file_path": "src/app.py", "old_string": "a", "new_string": "b"}})

    # When the POSIX shell runs it with the same environment as every other handler
    result = run_bounded(
        [POSIX_SHELL, "-c", handler.handler["command"]],
        input=data,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment(home, project, handler.folder, hook_python_first(os.environ["PATH"])),
        cwd=project,
    )

    # Then the picked Python ran the gate, which denied the edit
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny", result.stdout


@pytest.mark.skipif(not POWERSHELLS, reason="PowerShell runs a hook only on Windows")
@pytest.mark.parametrize("powershell", POWERSHELLS, ids=lambda path: Path(path).stem)
@pytest.mark.parametrize("handler", HANDLERS, ids=lambda handler: handler.id)
def test_without_git_bash_powershell_fails_to_parse_the_command_and_stops_nothing(places, handler, powershell):
    """PowerShell rejects the POSIX command before running any of it, so it exits 1 with a parse error, never exit 2
    and never a verdict, which is the failure `onFailure: continue` lets the call go ahead past."""
    # Given the command with its placeholders in PowerShell's form, and a path that reaches no Git Bash
    home, project, transcript = places
    command = handler.handler["command"]
    for name in PLACEHOLDERS:
        command = command.replace("${" + name + "}", "${env:" + name + "}")
    data = json.dumps(payload(handler.event, project, transcript))

    # When PowerShell runs it
    result = run_bounded(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", command],
        input=data,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment(home, project, handler.folder, without_git_bash(hook_python_first(os.environ["PATH"]))),
        cwd=project,
    )

    # Then it fails with a parse error and exit 1, and prints no verdict
    assert result.returncode == 1, result.stderr
    assert "ParserError" in result.stderr, result.stderr
    assert not stops_the_call(result.stdout), result.stdout
