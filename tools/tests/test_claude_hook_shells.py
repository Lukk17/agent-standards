"""Tests that every Claude Code hook command of the marketplace runs its hook in each shell it can meet.

Claude Code runs a shell-form hook with no `shell` field in Git Bash on
Windows and in `sh` on macOS and Linux, and in PowerShell on Windows when Git
Bash isn't installed: "Defaults to `"bash"`, or to `"powershell"` on Windows
when Git Bash isn't installed" (https://code.claude.com/docs/en/hooks, the
`shell` field). It "auto-detects `pwsh.exe` ... and falls back to
`powershell.exe` for Windows PowerShell 5.1", and for a PowerShell shell-form
command rewrites `${CLAUDE_PROJECT_DIR}`, `${CLAUDE_PLUGIN_ROOT}` and
`${CLAUDE_PLUGIN_DATA}` to PowerShell's `${env:NAME}` form (same page,
"Windows PowerShell tool" and "Reference scripts by path in PowerShell
hooks"). These tests run each rendered command the same way, with a copy of
the command's own plugin folder in a plugin cache as the plugin root, as
Claude Code installs it, and in PowerShell both with that rewrite and without
it.

Every command is one string that is valid both as POSIX sh and as PowerShell,
rendered by hook_command of tools/plugin_model.py. In each shell it has to exit
0 and print no verdict that stops the call on a real payload of its event, and
in PowerShell the Python the pick chose has to start the hook's own script.
Each hook plugin also has one payload in EFFECTS on which its hook visibly
acts, a deny, a block or context handed back, in every shell, so a command
whose pick finds no Python fails. The gate also has to deny with spaces, a
quote, a `$` and brackets in the project and plugin paths, and under a
PowerShell profile that turns on strict mode and stops on every error. The
PowerShell runs use `pwsh` and Windows PowerShell 5.1 on Windows, with every
folder that holds `sh.exe` taken off the path so no Git Bash is reachable, and
`pwsh` on Linux and macOS when it is installed. Each POSIX case runs in
`zsh -c` and `zsh -lc` as well, where zsh is installed, with startup files
that set the options tests/zsh_support.py names, because the same pick starts
the Codex and Copilot hooks, which can run in zsh, and it has to find its
Python in every shell.

The hooks start on the first interpreter the command's own pick accepts, with
the folder of HOOK_PYTHON first on the path, so CI runs them on the oldest
Python they support. RECORDING_PYTHONS start HOOK_PYTHON and record the third
argument of each start, which is the script for a hook and "-c" for the pick's
version probe.
"""

import base64
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.claude_wiring_support import POWERSHELLS, powershell_argv, powershell_form
from tests.conftest import HOOK_PYTHON, REPO_ROOT, copy_gate
from tests.process_tree import run_bounded
from tests.zsh_support import ZSH, ZSH_FORMS, needs_zsh, zsh_argv, zsh_startup

MARKETPLACE = REPO_ROOT / ".claude-plugin" / "marketplace.json"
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
NO_POSIX_SHELL = "no Git Bash on this Windows machine" if ON_WINDOWS else "no sh on this machine"
POSIX_FORMS = [
    pytest.param("posix", marks=pytest.mark.skipif(POSIX_SHELL is None, reason=NO_POSIX_SHELL)),
    *(pytest.param(form, marks=needs_zsh) for form in ZSH_FORMS),
]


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


PLUGIN_DATA = "plugin data"


def environment(home: Path, project: Path, folder: Path, path: str) -> dict[str, str]:
    """The variables Claude Code hands a plugin's hook, with the plugin's data folder beside home and the project."""
    return {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "CLAUDE_PROJECT_DIR": str(project),
        "CLAUDE_PLUGIN_ROOT": str(folder),
        "CLAUDE_PLUGIN_DATA": str(home.parent / PLUGIN_DATA),
        "PATH": path,
    }


def hook_python_first(path: str) -> str:
    return os.pathsep.join([str(Path(HOOK_PYTHON).parent), path])


def without_git_bash(path: str) -> str:
    return os.pathsep.join(folder for folder in path.split(os.pathsep) if folder and not (Path(folder) / "sh.exe").exists())


def installed(handler: Handler, tmp_path: Path) -> Path:
    """A copy of the handler's plugin folder in a plugin cache under tmp_path, the root Claude Code runs it from, so a
    hook that keeps state in the session's project never takes the repository for its project."""
    copy = tmp_path / "plugin cache" / handler.plugin
    if not copy.is_dir():
        shutil.copytree(handler.folder, copy, ignore=shutil.ignore_patterns("__pycache__"))

    return copy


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


@pytest.mark.parametrize("shell", POSIX_FORMS)
@pytest.mark.parametrize("handler", HANDLERS, ids=lambda handler: handler.id)
def test_the_command_exits_0_and_allows_in_every_posix_shell(tmp_path, places, handler, shell):
    # Given the command, its own plugin folder and a harmless payload of its event
    home, project, transcript = places
    data = json.dumps(payload(handler.event, project, transcript))

    # When the POSIX shell runs it, as Claude Code does with no shell set, or zsh does
    result = run_bounded(
        shell_argv(shell, handler.handler["command"]),
        input=data,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**environment(home, project, installed(handler, tmp_path), hook_python_first(os.environ["PATH"])), **startup(shell, tmp_path)},
        cwd=project,
    )

    # Then it exits 0 and stops nothing
    assert result.returncode == 0, result.stderr
    assert not stops_the_call(result.stdout), result.stdout


GATE = [handler for handler in HANDLERS if handler.plugin == "hook-preflight-gate" and handler.event == "PreToolUse"]
MAIN_THREAD_EDIT = {"tool_name": "Edit", "tool_input": {"file_path": "src/app.py", "old_string": "a", "new_string": "b"}}


@pytest.mark.parametrize("shell", POSIX_FORMS)
@pytest.mark.parametrize("handler", GATE, ids=lambda handler: handler.id)
def test_the_gate_command_denies_a_main_thread_source_edit_in_every_posix_shell(tmp_path, places, handler, shell):
    # Given the gate's command, its own plugin folder and a main-thread Edit of a source file
    home, project, transcript = places
    data = json.dumps({**payload("PreToolUse", project, transcript), **MAIN_THREAD_EDIT})

    # When the POSIX shell runs it with the same environment as every other handler
    result = run_bounded(
        shell_argv(shell, handler.handler["command"]),
        input=data,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**environment(home, project, installed(handler, tmp_path), hook_python_first(os.environ["PATH"])), **startup(shell, tmp_path)},
        cwd=project,
    )

    # Then the picked Python ran the gate, which denied the edit
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny", result.stdout


@needs_zsh
@pytest.mark.parametrize("options", ["typical", "strict"])
@pytest.mark.parametrize("form", ZSH_FORMS)
@pytest.mark.parametrize("handler", GATE, ids=lambda handler: handler.id)
def test_the_gate_command_denies_a_main_thread_source_edit_in_zsh_whatever_options_its_startup_files_set(tmp_path, places, handler, form, options):
    # Given startup files that set the options, the gate's command, its own plugin folder and a main-thread Edit
    home, project, transcript = places
    data = json.dumps({**payload("PreToolUse", project, transcript), **MAIN_THREAD_EDIT})

    # When zsh runs the command after reading the startup files
    result = run_bounded(
        zsh_argv(form, handler.handler["command"]),
        input=data,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**environment(home, project, installed(handler, tmp_path), hook_python_first(os.environ["PATH"])), **zsh_startup(tmp_path / "zdotdir", options)},
        cwd=project,
    )

    # Then the picked Python ran the gate, which denied the edit
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny", result.stdout


@pytest.mark.parametrize("shell", POSIX_FORMS)
@pytest.mark.parametrize("handler", GATE, ids=lambda handler: handler.id)
def test_the_gate_command_exits_0_and_prints_nothing_on_an_empty_payload_in_every_posix_shell(tmp_path, places, handler, shell):
    # Given the gate's command, its own plugin folder and nothing on standard input
    home, project, _transcript = places

    # When the POSIX shell runs it
    result = run_bounded(
        shell_argv(shell, handler.handler["command"]),
        input="",
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**environment(home, project, installed(handler, tmp_path), hook_python_first(os.environ["PATH"])), **startup(shell, tmp_path)},
        cwd=project,
    )

    # Then the gate fails open in silence
    assert (result.returncode, result.stdout) == (0, ""), result.stderr


RECORDING_PYTHONS = {
    "posix": '#!/bin/sh\nprintf \'%s\\n\' "$3" >> "$PYTHON_RAN"\ncase "$3" in -c) echo {own}; exit 0 ;; esac\nexec "{python}" "$@"\n',
    "windows": '@echo %3>>"%PYTHON_RAN%"\r\n@if "%~3"=="-c" goto probe\r\n@"{python}" %*\r\n@exit /b\r\n:probe\r\n@echo {own}\r\n',
}


def recording_python(folder: Path) -> Path:
    """A python3 in folder that records the third argument of each start in the file PYTHON_RAN names, answers the
    pick's probe with its own path as the interpreter to run, and starts HOOK_PYTHON on anything else."""
    folder.mkdir(parents=True, exist_ok=True)
    stub = folder / ("python3.cmd" if ON_WINDOWS else "python3")
    own = base64.b64encode(str(stub).encode("utf-8")).decode()
    text = RECORDING_PYTHONS["windows" if ON_WINDOWS else "posix"].replace("{own}", own).replace("{python}", HOOK_PYTHON)
    stub.write_bytes(text.encode("utf-8"))
    stub.chmod(0o755)

    return folder


def script_of(handler: Handler) -> str:
    """The file name of the script the handler's command runs."""
    return handler.handler["command"].split(" ; exit 0 #>")[0].split('"/')[-1].split(" ")[0]


@pytest.mark.skipif(not POWERSHELLS, reason="no PowerShell on this machine")
@pytest.mark.parametrize("powershell", POWERSHELLS, ids=lambda path: Path(path).stem)
@pytest.mark.parametrize("handler", HANDLERS, ids=lambda handler: handler.id)
def test_without_git_bash_powershell_starts_the_hook_s_script_and_stops_nothing_on_a_harmless_payload(tmp_path, places, handler, powershell):
    # Given the command, its own plugin folder, a path that reaches no Git Bash and starts a recording python3 first,
    # and a harmless payload of its event
    home, project, transcript = places
    data = json.dumps(payload(handler.event, project, transcript))
    path = os.pathsep.join([str(recording_python(tmp_path / "recording")), without_git_bash(hook_python_first(os.environ["PATH"]))])
    ran = tmp_path / "python-ran"

    # When PowerShell runs it, as Claude Code does on Windows without Git Bash
    result = run_bounded(
        powershell_argv(powershell, handler.handler["command"]),
        input=data,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**environment(home, project, installed(handler, tmp_path), path), "PYTHON_RAN": str(ran)},
        cwd=project,
    )

    # Then it exits 0 and prints no verdict, with no parse error, and the picked python3 started the hook's script
    assert result.returncode == 0, result.stderr
    assert "ParserError" not in result.stderr, result.stderr
    assert not stops_the_call(result.stdout), result.stdout
    assert any(line.strip().strip('"').replace("\\", "/").endswith("/" + script_of(handler)) for line in ran.read_text(encoding="utf-8").splitlines()), ran.read_text(encoding="utf-8")


@pytest.mark.skipif(not POWERSHELLS, reason="no PowerShell on this machine")
@pytest.mark.parametrize("powershell", POWERSHELLS, ids=lambda path: Path(path).stem)
@pytest.mark.parametrize("rewrite", [True, False], ids=["placeholders-rewritten", "command-as-written"])
@pytest.mark.parametrize("handler", GATE, ids=lambda handler: handler.id)
def test_without_git_bash_powershell_runs_the_gate_which_denies_a_main_thread_source_edit(tmp_path, places, handler, powershell, rewrite):
    # Given the gate's command, with or without Claude Code's placeholder rewrite, its own plugin folder, a path that
    # reaches no Git Bash and a main-thread Edit
    home, project, transcript = places
    data = json.dumps({**payload("PreToolUse", project, transcript), **MAIN_THREAD_EDIT})

    # When PowerShell runs it
    result = run_bounded(
        powershell_argv(powershell, handler.handler["command"], rewrite=rewrite),
        input=data,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment(home, project, installed(handler, tmp_path), without_git_bash(hook_python_first(os.environ["PATH"]))),
        cwd=project,
    )

    # Then the picked Python ran the gate on the payload PowerShell passed on, and the gate denied the edit
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny", result.stdout


SHELLS = [*(["posix"] if POSIX_SHELL else []), *(ZSH_FORMS if ZSH else []), *POWERSHELLS]


def shell_argv(shell: str, command: str) -> list[str]:
    if shell == "posix":
        return [POSIX_SHELL, "-c", command]

    return zsh_argv(shell, command) if shell in ZSH_FORMS else powershell_argv(shell, command)


def shell_id(shell: str) -> str:
    return shell if shell == "posix" or shell in ZSH_FORMS else Path(shell).stem


def is_powershell(shell: str) -> bool:
    return shell != "posix" and shell not in ZSH_FORMS


def startup(shell: str, tmp_path: Path) -> dict[str, str]:
    """The startup folder zsh reads, written under tmp_path, for a zsh shell, and nothing for any other."""
    return zsh_startup(tmp_path / "zdotdir") if shell in ZSH_FORMS else {}


@pytest.mark.skipif(not SHELLS, reason="no shell to run a hook in on this machine")
@pytest.mark.parametrize("shell", SHELLS, ids=shell_id)
@pytest.mark.parametrize("name", ["my folder", "it's", "cost $HOME", "a[1]"], ids=["space", "quote", "dollar", "brackets"])
@pytest.mark.parametrize("handler", GATE, ids=lambda handler: handler.id)
def test_the_gate_command_denies_a_main_thread_source_edit_whatever_the_project_and_plugin_folders_are_named(tmp_path, handler, shell, name):
    # Given a project and a plugin root in folders of the given name, the gate copied into that root, and a
    # main-thread Edit
    home, project, plugin = tmp_path / "home", tmp_path / "project" / name, tmp_path / "plugin cache" / name
    for folder in (home, project, plugin):
        folder.mkdir(parents=True)
    copy_gate(plugin)
    data = json.dumps({**payload("PreToolUse", project, project / "transcript.jsonl"), **MAIN_THREAD_EDIT})

    # When the shell runs the gate's command
    result = run_bounded(
        shell_argv(shell, handler.handler["command"]),
        input=data,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**environment(home, project, plugin, without_git_bash(hook_python_first(os.environ["PATH"])) if is_powershell(shell) else hook_python_first(os.environ["PATH"])), **startup(shell, tmp_path)},
        cwd=tmp_path,
    )

    # Then the gate in the plugin root started in the project and denied the edit
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny", result.stdout


STRICT_PROFILE = 'Set-StrictMode -Version Latest\n$ErrorActionPreference = "Stop"\n[Console]::Error.WriteLine("profile loaded")\n'


@pytest.mark.skipif(ON_WINDOWS or not POWERSHELLS, reason="pwsh reads its profile from the home folder on Linux and macOS only")
@pytest.mark.parametrize("powershell", POWERSHELLS, ids=lambda path: Path(path).stem)
@pytest.mark.parametrize("handler", GATE, ids=lambda handler: handler.id)
def test_the_gate_command_denies_with_a_powershell_profile_that_turns_on_strict_mode(tmp_path, places, handler, powershell):
    # Given a PowerShell profile that turns on strict mode, stops on every error and writes to standard error
    home, project, transcript = places
    profile = home / ".config" / "powershell" / "Microsoft.PowerShell_profile.ps1"
    profile.parent.mkdir(parents=True)
    profile.write_text(STRICT_PROFILE, encoding="utf-8")
    data = json.dumps({**payload("PreToolUse", project, transcript), **MAIN_THREAD_EDIT})

    # When PowerShell runs the gate's command with its profile loaded
    result = run_bounded(
        powershell_argv(powershell, handler.handler["command"], profile=True),
        input=data,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment(home, project, installed(handler, tmp_path), hook_python_first(os.environ["PATH"])),
        cwd=project,
    )

    # Then the profile ran, the gate denied the edit, and its JSON is the whole of standard output
    assert "profile loaded" in result.stderr
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny", result.stdout


NOISY_PYTHONS = {
    "posix": f'#!/bin/sh\necho "a line on standard error" >&2\nexec "{HOOK_PYTHON}" "$@"\n',
    "windows": f'@echo a line on standard error 1>&2\r\n@"{HOOK_PYTHON}" %*\r\n',
}
SHADOWING_FUNCTIONS = (
    "function Get-Command { } ; function Split-Path { 'nowhere' } ; function Test-Path { $false } ; "
    "function Set-Location { throw 'shadowed' } ; "
)


def without_a_python(path: str) -> str:
    """The PATH with every folder that holds python3, python or py, under any name Windows runs, left out."""
    names = [f"{name}{extension}" for name in ("python3", "python", "py") for extension in ("", ".exe", ".cmd", ".bat")]

    return os.pathsep.join(folder for folder in path.split(os.pathsep) if folder and not any(os.path.lexists(Path(folder) / name) for name in names))


def noisy_python(folder: Path) -> Path:
    """A python3 in folder that writes a line to standard error, then starts HOOK_PYTHON."""
    folder.mkdir(parents=True, exist_ok=True)
    if ON_WINDOWS:
        (folder / "python3.cmd").write_bytes(NOISY_PYTHONS["windows"].encode("utf-8"))
    else:
        (folder / "python3").write_text(NOISY_PYTHONS["posix"], encoding="utf-8")
        (folder / "python3").chmod(0o755)

    return folder


@pytest.mark.skipif(not POWERSHELLS, reason="no PowerShell on this machine")
@pytest.mark.parametrize("powershell", POWERSHELLS, ids=lambda path: Path(path).stem)
@pytest.mark.parametrize("handler", GATE, ids=lambda handler: handler.id)
def test_the_gate_command_denies_when_errors_stop_powershell_and_the_python_writes_to_standard_error(tmp_path, places, handler, powershell):
    """Windows PowerShell 5.1 turns a line a native command writes to a redirected standard error into an error, which
    $ErrorActionPreference = "Stop", as a profile may set it, makes terminating."""
    # Given errors that stop PowerShell, as a profile may set them, and as the only Python on PATH a python3 that
    # writes to standard error first
    home, project, transcript = places
    data = json.dumps({**payload("PreToolUse", project, transcript), **MAIN_THREAD_EDIT})
    path = os.pathsep.join([str(noisy_python(tmp_path / "noisy")), without_a_python(without_git_bash(os.environ["PATH"]))])
    command = "$ErrorActionPreference = 'Stop' ; " + powershell_form(handler.handler["command"])

    # When PowerShell runs the gate's command
    result = run_bounded(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", command],
        input=data,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment(home, project, installed(handler, tmp_path), path),
        cwd=project,
    )

    # Then the probe's standard error did not stop the pick, and the gate denied the edit
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny", result.stdout


@pytest.mark.skipif(not POWERSHELLS, reason="no PowerShell on this machine")
@pytest.mark.parametrize("powershell", POWERSHELLS, ids=lambda path: Path(path).stem)
@pytest.mark.parametrize("handler", GATE, ids=lambda handler: handler.id)
def test_the_gate_command_denies_when_functions_shadow_the_cmdlets_it_calls(tmp_path, places, handler, powershell):
    # Given functions named after every cmdlet the PowerShell part calls, as a profile may define them
    home, project, transcript = places
    data = json.dumps({**payload("PreToolUse", project, transcript), **MAIN_THREAD_EDIT})

    # When PowerShell runs the gate's command after them
    result = run_bounded(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", SHADOWING_FUNCTIONS + powershell_form(handler.handler["command"])],
        input=data,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment(home, project, installed(handler, tmp_path), without_git_bash(hook_python_first(os.environ["PATH"]))),
        cwd=project,
    )

    # Then the module-qualified cmdlets ran, and the gate denied the edit
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny", result.stdout


@pytest.mark.skipif(not POWERSHELLS, reason="no PowerShell on this machine")
@pytest.mark.parametrize("powershell", POWERSHELLS, ids=lambda path: Path(path).stem)
@pytest.mark.parametrize("root", ["", "plugin cache/hook-preflight-gate"], ids=["unset", "relative"])
@pytest.mark.parametrize("handler", GATE, ids=lambda handler: handler.id)
def test_powershell_starts_no_python_when_the_plugin_root_is_not_an_absolute_path(tmp_path, places, handler, powershell, root):
    # Given a plugin root that is empty or relative, and a recording python3 first on PATH
    home, project, transcript = places
    data = json.dumps({**payload("PreToolUse", project, transcript), **MAIN_THREAD_EDIT})
    installed(handler, project)
    path = os.pathsep.join([str(recording_python(tmp_path / "recording")), without_git_bash(hook_python_first(os.environ["PATH"]))])
    ran = tmp_path / "python-ran"

    # When PowerShell runs the gate's command
    result = run_bounded(
        powershell_argv(powershell, handler.handler["command"]),
        input=data,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**environment(home, project, Path(root), path), "CLAUDE_PLUGIN_ROOT": root, "PYTHON_RAN": str(ran)},
        cwd=project,
    )

    # Then it exits 0 with no decision and started no Python at all, not even to probe
    assert (result.returncode, result.stdout) == (0, ""), result.stderr
    assert not ran.exists()


def context_of(stdout: str) -> str:
    """The text a hook hands back to the model: its additionalContext, or its plain standard output."""
    try:
        verdict = json.loads(stdout)
    except ValueError:
        return stdout
    return str((verdict.get("hookSpecificOutput") or {}).get("additionalContext", "")) + str(verdict.get("reason", ""))


def write_payload(project: Path, name: str, content: str) -> dict:
    target = project / name
    target.write_text(content, encoding="utf-8")
    return {"tool_name": "Write", "tool_input": {"file_path": str(target), "content": content}, "tool_response": {"filePath": str(target), "success": True}, "tool_use_id": "toolu_3"}


def open_task(project: Path) -> dict:
    """Put one open item in the chat's task list in the plugin's data folder, which the hook hands back on SessionStart."""
    folder = project.parent / PLUGIN_DATA / "sessions" / "shell-check"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "tasks.md").write_text("- [open] `task-1`: Check the shells\n", encoding="utf-8")
    return {}


EFFECTS = {
    "hook-preflight-gate": ("PreToolUse", lambda project: MAIN_THREAD_EDIT, lambda out: json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"),
    "hook-task-list-sync": (
        "SessionStart",
        lambda project: open_task(project),
        lambda out: "Check the shells" in context_of(out),
    ),
    "hook-no-ai-markers-check": ("Stop", lambda project: {"last_assistant_message": "Done \u2014 really."}, lambda out: json.loads(out)["decision"] == "block"),
    "hook-markdown-lint-check": ("PostToolUse", lambda project: write_payload(project, "README.md", "# Title\n\nText \u2014 dash\n"), lambda out: "em-dash" in context_of(out)),
    "hook-standards-advisory-check": (
        "PostToolUse",
        lambda project: write_payload(project, "compose.yaml", "services:\n  web:\n    image: nginx:latest\n"),
        lambda out: ":latest" in context_of(out),
    ),
    "hook-preflight-reminder": ("SessionStart", lambda project: {}, lambda out: "PREFLIGHT" in context_of(out)),
    "hook-background-subagent-reminder": ("SessionStart", lambda project: {}, lambda out: "background subagent" in context_of(out)),
    "hook-subagent-reminder": ("SubagentStart", lambda project: {}, lambda out: "PREFLIGHT for a subagent" in context_of(out)),
}


def test_every_hook_plugin_has_a_payload_it_visibly_acts_on():
    assert {handler.plugin for handler in HANDLERS} == set(EFFECTS)


def acting_handler(plugin: str) -> Handler:
    event = EFFECTS[plugin][0]
    return next(handler for handler in HANDLERS if handler.plugin == plugin and handler.event == event)


@pytest.mark.skipif(not SHELLS, reason="no shell to run a hook in on this machine")
@pytest.mark.parametrize("shell", SHELLS, ids=shell_id)
@pytest.mark.parametrize("plugin", sorted(EFFECTS))
def test_every_hook_plugin_acts_on_its_payload_in_every_shell(tmp_path, places, plugin, shell):
    # Given one handler of the plugin, its own plugin folder and a payload its hook acts on
    home, project, transcript = places
    event, specific, acted = EFFECTS[plugin]
    handler = acting_handler(plugin)
    data = json.dumps({**payload(event, project, transcript), **specific(project)})

    # When the shell runs the command, PowerShell with no Git Bash reachable
    result = run_bounded(
        shell_argv(shell, handler.handler["command"]),
        input=data,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**environment(home, project, installed(handler, tmp_path), without_git_bash(hook_python_first(os.environ["PATH"])) if is_powershell(shell) else hook_python_first(os.environ["PATH"])), **startup(shell, tmp_path)},
        cwd=project,
    )

    # Then the hook ran on a picked Python and acted on the payload
    assert result.returncode == 0, result.stderr
    assert acted(result.stdout), result.stdout
