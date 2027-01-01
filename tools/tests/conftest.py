"""Shared filesystem paths for the hook and tooling test suite.

The hook scripts live in .agents/hooks/<hook>/ at the repository root, two levels
above this package, and resolving that root once here keeps the location in a
single place. PREFLIGHT_GATE is the starter every wiring runs and GATE_RULES the
rules it imports, and copy_gate puts both into a folder, because the starter
alone decides nothing. SUBPROCESS_TIMEOUT_SECONDS bounds every child a test starts, so
a hung hook fails its test instead of stalling the run. isolated_temp_directory
gives every test its own temp directory, so no hook state is read from or left
in the real one. isolated_home_directory does the same for the home
directory: HOME and USERPROFILE name a fresh folder, LOCALAPPDATA names the
AppData/Local folder inside it, and every variable that moves an agent's home,
a plugin's data folder, an XDG base directory, zsh's startup folder or
Python's compiled copies elsewhere is removed, so a path the code builds from the environment always
lands under that folder and never in the user's real ~/.config/codex, ~/.claude,
~/.local/state, ~/.cache or %LOCALAPPDATA%.
HOOK_PYTHON is the interpreter the suites start a hook with: this one, or the
one AGENT_STANDARDS_HOOK_PYTHON names, so the hooks can be run on the oldest
Python they support while the suite itself runs on a newer one, and
hook_python_as puts it on a PATH under any name.
"""

import os
import shlex
import shutil
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOKS_DIR = REPO_ROOT / ".agents" / "hooks"
PREFLIGHT_GATE = HOOKS_DIR / "preflight-gate" / "preflight_gate.py"
GATE_RULES = HOOKS_DIR / "preflight-gate" / "gate_rules.py"
GATE_FILES = (PREFLIGHT_GATE, GATE_RULES)
NO_AI_MARKERS_HOOK = HOOKS_DIR / "no-ai-markers-check" / "no_ai_markers_check.py"
TASK_LIST_SYNC_HOOK = HOOKS_DIR / "task-list-sync" / "task_list_sync.py"
TASK_LIST_SYNC_HELPERS = tuple(sorted(TASK_LIST_SYNC_HOOK.parent.glob("_task_list_*.py")))
MARKDOWN_LINT_HOOK = HOOKS_DIR / "markdown-lint-check" / "markdown_lint_check.py"
MARKDOWN_LINT_RULES = HOOKS_DIR / "markdown-lint-check" / "_check_markdown.py"
PROMPT_REMINDER_HOOK = HOOKS_DIR / "copilot" / "prompt-reminder" / "prompt_reminder.py"
SYNC_SKILL_LINKS_HOOK = HOOKS_DIR / "claude" / "sync-skill-links" / "sync_skill_links.py"
STANDARDS_ADVISORY_HOOK = HOOKS_DIR / "claude" / "standards-advisory-check" / "standards_advisory_check.py"
PREFLIGHT_REMINDER_HOOK = HOOKS_DIR / "claude" / "preflight-reminder" / "preflight_reminder.py"
BACKGROUND_SUBAGENT_REMINDER_HOOK = HOOKS_DIR / "claude" / "background-subagent-reminder" / "background_subagent_reminder.py"
SUBAGENT_REMINDER_HOOK = HOOKS_DIR / "claude" / "subagent-reminder" / "subagent_reminder.py"
PLUGIN = REPO_ROOT / ".agents" / "plugin" / "hooks.js"
RUNNER_DRIVER = Path(__file__).resolve().parent / "hook_runner_driver.mjs"
SUBPROCESS_TIMEOUT_SECONDS = 60
HOOK_PYTHON = os.environ.get("AGENT_STANDARDS_HOOK_PYTHON") or sys.executable

TEMP_DIRECTORY_VARIABLES = ("TMPDIR", "TEMP", "TMP")
HOME_VARIABLES = ("HOME", "USERPROFILE")
# Variables that name a folder inside the home folder, each set to that folder under the fresh one.
HOME_FOLDER_VARIABLES = {"LOCALAPPDATA": ("AppData", "Local")}
RELOCATING_VARIABLES = (
    "CODEX_HOME",
    "CLAUDE_CONFIG_DIR",
    "CLAUDE_PLUGIN_DATA",
    "COPILOT_HOME",
    "XDG_CONFIG_HOME",
    "XDG_STATE_HOME",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
    "AGENTS_BACKUP_DIR",
    "PYTHONPYCACHEPREFIX",
    "ZDOTDIR",
)


def copy_gate(folder: Path) -> Path:
    """Copy the gate's starter and its rules file into folder.

    Returns:
        The path of the starter's copy, the file a wiring would run.
    """
    for source in GATE_FILES:
        shutil.copy2(source, folder / source.name)

    return folder / PREFLIGHT_GATE.name


def hook_python_as(path: Path) -> Path:
    """Write a POSIX launcher at path that starts HOOK_PYTHON, whatever name path has.

    A link would not do: macOS's /usr/bin/python3 is a shim that starts the developer tool its own name names, so a
    link to it named `python` starts no Python at all.

    Returns:
        The launcher's path.
    """
    path.write_text(f'#!/bin/sh\nexec {shlex.quote(HOOK_PYTHON)} "$@"\n', encoding="utf-8")
    path.chmod(0o755)

    return path


@pytest.fixture(autouse=True)
def isolated_temp_directory(tmp_path_factory, monkeypatch):
    directory = tmp_path_factory.mktemp("temp")

    for name in TEMP_DIRECTORY_VARIABLES:
        monkeypatch.setenv(name, str(directory))

    return directory


@pytest.fixture(autouse=True)
def isolated_home_directory(tmp_path_factory, monkeypatch):
    home = tmp_path_factory.mktemp("home")

    for name in HOME_VARIABLES:
        monkeypatch.setenv(name, str(home))

    for name, parts in HOME_FOLDER_VARIABLES.items():
        monkeypatch.setenv(name, str(home.joinpath(*parts)))

    for name in RELOCATING_VARIABLES:
        monkeypatch.delenv(name, raising=False)

    return home
