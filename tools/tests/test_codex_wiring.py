"""Tests for the Windows command variants of the Codex hooks in .codex/config.toml.

Codex 0.156.1 runs a hook through the session shell, which on Windows is pwsh,
then Windows PowerShell, then cmd, invoked as `<shell> -NoProfile -Command
<commandWindows>`. Each value is therefore parsed and run the same way here,
under every PowerShell that is installed.

On Linux and macOS Codex runs the POSIX command in the user's shell, so the
POSIX cases run in `sh` and, where zsh is installed, in `zsh -c` and `zsh -lc`
with startup files that set typical options, as tests/zsh_support.py says.
"""

import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from tests.conftest import HOOK_PYTHON, REPO_ROOT
from tests.process_tree import run_bounded
from tests.reminder_support import canonical_reminder, canonical_subagent_reminder
from tests.zsh_support import ZSH_FORMS, needs_zsh, zsh_argv, zsh_startup

CODEX_CONFIG = REPO_ROOT / ".codex" / "config.toml"
REMINDER_EVENTS = ("UserPromptSubmit", "SubagentStart")
SCRIPT_EVENTS = ("SessionStart", "PostToolUse", "Stop", "PreToolUse")

PARSE_ONLY = (
    "$errors = $null; "
    "$ast = [System.Management.Automation.Language.Parser]::ParseInput("
    "$env:CODEX_HOOK_COMMAND, [ref]$null, [ref]$errors); "
    "$literals = $ast.FindAll({ param($node) "
    "$node -is [System.Management.Automation.Language.StringConstantExpressionAst] "
    "-and $node.StringConstantType -eq 'SingleQuoted' }, $true) | ForEach-Object Value; "
    "ConvertTo-Json -Compress -InputObject @{ errors = @($errors | ForEach-Object Message); literals = @($literals) }"
)

SHELLS = [
    pytest.param(
        name,
        marks=pytest.mark.skipif(shutil.which(name) is None, reason=f"{name} is not installed"),
    )
    for name in ("pwsh", "powershell")
]


def windows_commands() -> dict[str, list[str]]:
    config = tomllib.loads(CODEX_CONFIG.read_text(encoding="utf-8"))

    return {
        event: [hook["commandWindows"] for group in groups for hook in group["hooks"]]
        for event, groups in config["hooks"].items()
    }


def canonical_text(event: str) -> str:
    """The text an injecting event delivers: the reminder on the main thread, the subagent text in a subagent."""
    return canonical_subagent_reminder() if event == "SubagentStart" else canonical_reminder()


def windows_command(event: str) -> str:
    [command] = windows_commands()[event]

    return command


def parse(shell: str, command: str) -> dict[str, list[str]]:
    result = run_bounded(
        [shell, "-NoProfile", "-Command", PARSE_ONLY],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "CODEX_HOOK_COMMAND": command},
        timeout=60,
    )

    return json.loads(result.stdout)


def run(shell: str, command: str, cwd, stdin: str = "{}") -> subprocess.CompletedProcess:
    return run_bounded(
        [shell, "-NoProfile", "-Command", command],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd,
        timeout=60,
    )


def test_every_hook_carries_a_windows_command():
    commands = windows_commands()

    assert sorted(commands) == sorted(REMINDER_EVENTS + SCRIPT_EVENTS)
    assert all(len(values) == 1 for values in commands.values())


@pytest.mark.parametrize("event", REMINDER_EVENTS + SCRIPT_EVENTS)
def test_every_windows_command_forces_a_zero_exit(event):
    assert windows_command(event).endswith("; exit 0")


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("event", REMINDER_EVENTS + SCRIPT_EVENTS)
def test_every_windows_command_parses_in_powershell(shell, event):
    assert parse(shell, windows_command(event))["errors"] == []


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("event", REMINDER_EVENTS)
def test_reminder_literal_carries_the_canonical_text(shell, event):
    # Given
    [literal] = parse(shell, windows_command(event))["literals"]

    # When
    output = json.loads(literal)["hookSpecificOutput"]

    # Then
    assert output == {"hookEventName": event, "additionalContext": canonical_text(event)}


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("event", REMINDER_EVENTS)
def test_reminder_command_prints_the_canonical_text(shell, event, tmp_path):
    result = run(shell, windows_command(event), tmp_path)

    assert result.returncode == 0
    assert json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"] == canonical_text(event)


def user_prompt(agent_id: str | None = None) -> str:
    """A Codex 0.150.1 UserPromptSubmit payload, which carries agent_id only inside a subagent."""
    payload = {"session_id": "s-1", "hook_event_name": "UserPromptSubmit", "prompt": 'mention "agent_id" here', "turn_id": "t-1"}

    if agent_id:
        payload["agent_id"] = agent_id

    return json.dumps(payload)


@pytest.mark.parametrize("shell", SHELLS)
def test_windows_reminder_stays_silent_inside_a_subagent(shell, tmp_path):
    result = run(shell, windows_command("UserPromptSubmit"), tmp_path, user_prompt("a-1"))

    assert (result.returncode, result.stdout) == (0, "")


@pytest.mark.parametrize("shell", SHELLS)
def test_windows_reminder_reaches_the_main_thread_even_when_the_prompt_names_agent_id(shell, tmp_path):
    result = run(shell, windows_command("UserPromptSubmit"), tmp_path, user_prompt())

    assert result.returncode == 0
    assert json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"] == canonical_reminder()


POSIX_SHELL = shutil.which("sh")


def posix_command(event: str) -> str:
    config = tomllib.loads(CODEX_CONFIG.read_text(encoding="utf-8"))
    [command] = [hook["command"] for group in config["hooks"][event] for hook in group["hooks"]]

    return command


@pytest.mark.skipif(POSIX_SHELL is None, reason="sh is not installed")
def test_posix_reminder_stays_silent_inside_a_subagent(tmp_path):
    result = run_bounded([POSIX_SHELL, "-c", posix_command("UserPromptSubmit")], input=user_prompt("a-1"), capture_output=True, text=True, cwd=tmp_path, timeout=60)

    assert (result.returncode, result.stdout) == (0, "")


@pytest.mark.skipif(POSIX_SHELL is None, reason="sh is not installed")
def test_posix_reminder_reaches_the_main_thread_even_when_the_prompt_names_agent_id(tmp_path):
    result = run_bounded([POSIX_SHELL, "-c", posix_command("UserPromptSubmit")], input=user_prompt(), capture_output=True, text=True, cwd=tmp_path, timeout=60)

    assert result.returncode == 0
    assert json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"] == canonical_reminder()


POSIX_SHELLS = [
    pytest.param("sh", marks=pytest.mark.skipif(sys.platform == "win32" or POSIX_SHELL is None, reason="Codex runs commandWindows on Windows, and sh is not installed elsewhere")),
    *(pytest.param(form, marks=needs_zsh) for form in ZSH_FORMS),
]
MAIN_THREAD_APPLY_PATCH = {
    "session_id": "s-1",
    "hook_event_name": "PreToolUse",
    "cwd": str(REPO_ROOT),
    "tool_name": "apply_patch",
    "tool_input": {"command": "*** Begin Patch\n*** Add File: codex-wiring-probe.txt\n+hi\n*** End Patch\n"},
}


def run_posix(shell: str, command: str, stdin: str, tmp_path) -> subprocess.CompletedProcess:
    """Run command in sh, or in zsh the way ZSH_FORMS names with startup files of its own, from the tools folder,
    with the folder of the hook Python first on PATH."""
    argv = [POSIX_SHELL, "-c", command] if shell == "sh" else zsh_argv(shell, command)
    environment = {**os.environ, "PATH": os.pathsep.join([os.path.dirname(HOOK_PYTHON), os.environ["PATH"]]), **zsh_startup(tmp_path / "zdotdir")}

    return run_bounded(argv, input=stdin, capture_output=True, text=True, cwd=REPO_ROOT / "tools", env=environment, timeout=60)


@pytest.mark.parametrize("shell", POSIX_SHELLS)
def test_posix_gate_command_denies_a_main_thread_apply_patch_in_every_posix_shell(shell, tmp_path):
    # When the shell runs the POSIX gate command from below the root on a main-thread patch that adds a file there
    result = run_posix(shell, posix_command("PreToolUse"), json.dumps(MAIN_THREAD_APPLY_PATCH), tmp_path)

    # Then the gate the command picked a Python for denied the patch
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny", result.stdout


@pytest.mark.parametrize("shell", POSIX_SHELLS)
def test_posix_gate_command_exits_0_and_prints_nothing_on_an_empty_payload_in_every_posix_shell(shell, tmp_path):
    result = run_posix(shell, posix_command("PreToolUse"), "", tmp_path)

    assert (result.returncode, result.stdout) == (0, ""), result.stderr


CODEX_PLAN = {
    "session_id": "codex-plan-check",
    "hook_event_name": "PostToolUse",
    "cwd": str(REPO_ROOT),
    "tool_name": "update_plan",
    "tool_use_id": "call-1",
    "tool_input": {"explanation": "Starting.", "plan": [{"step": "Read the code", "status": "completed"}, {"step": "Fix it", "status": "in_progress"}]},
    "tool_response": "Plan updated",
}
CODEX_PLAN_LINES = ["- [done] `step-1`: Read the code", "- [in progress] `step-2`: Fix it"]


def codex_plan_file(cache: Path) -> Path:
    """Where the hook keeps the plan of CODEX_PLAN's chat, under the cache folder of this system."""
    base = Path.home() / "Library" / "Caches" if sys.platform == "darwin" else cache

    return base / "agent-standards" / "task-list-sync" / "sessions" / CODEX_PLAN["session_id"] / "tasks.md"


@pytest.mark.parametrize("shell", POSIX_SHELLS)
def test_posix_plan_command_keeps_the_codex_plan_in_the_chat_s_cache_folder_in_every_posix_shell(shell, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))

    result = run_posix(shell, posix_command("PostToolUse"), json.dumps(CODEX_PLAN), tmp_path)

    assert (result.returncode, result.stdout) == (0, ""), result.stderr
    assert codex_plan_file(tmp_path / "cache").read_text(encoding="utf-8").splitlines()[2:] == CODEX_PLAN_LINES


@pytest.mark.parametrize("shell", SHELLS)
def test_windows_plan_command_keeps_the_codex_plan_in_the_chat_s_cache_folder(shell, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))

    result = run(shell, windows_command("PostToolUse"), REPO_ROOT / "tools", json.dumps(CODEX_PLAN))

    assert (result.returncode, result.stdout) == (0, ""), result.stderr
    assert codex_plan_file(tmp_path / "cache").read_text(encoding="utf-8").splitlines()[2:] == CODEX_PLAN_LINES


def test_the_plan_command_matches_only_codex_s_update_plan_tool():
    config = tomllib.loads(CODEX_CONFIG.read_text(encoding="utf-8"))

    assert [group.get("matcher") for group in config["hooks"]["PostToolUse"]] == ["^update_plan$"]


@pytest.mark.parametrize("shell", SHELLS)
def test_gate_command_reaches_the_gate_from_a_subdirectory(shell):
    # Given a main-thread write inside the repository, from a session started below the root
    payload = {
        "session_id": "s-1",
        "hook_event_name": "PreToolUse",
        "cwd": str(REPO_ROOT),
        "tool_name": "Bash",
        "tool_input": {"command": f"echo hi > {(REPO_ROOT / 'codex-wiring-probe.txt').as_posix()}"},
    }

    # When
    result = run(shell, windows_command("PreToolUse"), REPO_ROOT / "tools", json.dumps(payload))

    # Then
    assert result.returncode == 0
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("event", SCRIPT_EVENTS)
def test_script_command_allows_when_the_hook_script_is_missing(shell, event, tmp_path):
    result = run(shell, windows_command(event), tmp_path)

    assert result.returncode == 0
    assert result.stdout == ""
