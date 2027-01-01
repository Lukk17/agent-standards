"""Every hook command picks its Python the same way in its shell.

The Claude Code plugins in tools/plugins.yaml, the Codex and Copilot wirings
of this repository, the global wirings docs/GLOBAL_SETUP.md writes and the
sandbox's global install all start a hook in a POSIX shell through PYTHON_PICK
of tools/plugin_model.py: the first of python3 and python that starts and is
at least PYTHON_FLOOR. In PowerShell they start it through POWERSHELL_PICK of
the same file, which tries python3, python and then py, the launcher the
python.org Windows installer puts on the path, with the same floor. A pick of
the first name found would take a Windows Store alias that only prints "Python
was not found", or a Python too old for the hooks. tests/test_claude_wiring.py
and tests/test_claude_wiring_powershell.py run the two picks against such
interpreters inside the rendered commands.

The POSIX pick also runs here on its own, in every POSIX shell installed: sh,
bash, dash, BusyBox sh and `zsh -c` with startup files that set typical
options. It walks PATH one folder at a time by parameter expansion, because
zsh splits no unquoted `$PATH` into folders, so a walk by word splitting finds
no Python there and the hook allows every call. `zsh -lc` runs in the wiring
suites, because a login shell also reads the system's own startup files, which
may change PATH.
"""

import json
import re
import shutil
import sys
import tomllib
from pathlib import Path

import pytest

import plugin_model
from tests.claude_wiring_support import PLANTED, STORE_ALIAS, TOO_OLD
from tests.conftest import REPO_ROOT, SUBPROCESS_TIMEOUT_SECONDS, hook_python_as
from tests.process_tree import run_bounded
from tests.zsh_support import needs_zsh, zsh_argv, zsh_startup

OLD_PICK = "command -v python3 || command -v python"
ESCAPED_PICK = plugin_model.PYTHON_PICK.replace('"', '\\"')
ESCAPED_POWERSHELL_PICK = json.dumps(plugin_model.POWERSHELL_PICK)[1:-1]
OLD_POWERSHELL_START = "python -S -E "
TEXT_WIRINGS = ("docs/GLOBAL_SETUP.md", "sandbox-agent/setup-global.sh", ".codex/config.toml", ".github/hooks/preflight.json")


def codex_commands() -> list[str]:
    config = tomllib.loads((REPO_ROOT / ".codex" / "config.toml").read_text(encoding="utf-8"))

    return [handler["command"] for groups in config["hooks"].values() for group in groups for handler in group["hooks"]]


def copilot_commands() -> list[str]:
    hooks = json.loads((REPO_ROOT / ".github" / "hooks" / "preflight.json").read_text(encoding="utf-8"))["hooks"]

    return [handler["bash"] for handlers in hooks.values() for handler in handlers]


def codex_windows_commands() -> list[str]:
    config = tomllib.loads((REPO_ROOT / ".codex" / "config.toml").read_text(encoding="utf-8"))

    return [handler["commandWindows"] for groups in config["hooks"].values() for group in groups for handler in group["hooks"]]


def copilot_powershell_commands() -> list[str]:
    hooks = json.loads((REPO_ROOT / ".github" / "hooks" / "preflight.json").read_text(encoding="utf-8"))["hooks"]

    return [handler["powershell"] for handlers in hooks.values() for handler in handlers]


def test_the_floor_in_the_pick_is_the_documented_floor():
    assert plugin_model.PYTHON_FLOOR == (3, 9)
    assert f"sys.version_info < {plugin_model.PYTHON_FLOOR}" in plugin_model.PYTHON_PICK


def test_the_powershell_pick_carries_the_same_floor_and_tries_py_last():
    assert f"sys.version_info < {plugin_model.PYTHON_FLOOR}" in plugin_model.POWERSHELL_PICK
    assert "foreach ($n in 'python3', 'python', 'py')" in plugin_model.POWERSHELL_PICK


@pytest.mark.parametrize("commands", [codex_windows_commands, copilot_powershell_commands], ids=["codex", "copilot"])
def test_every_powershell_command_that_starts_a_hook_picks_its_python_with_the_shared_powershell_pick(commands):
    # Given every Windows command of the wiring that runs a hook script
    starts_a_hook = [command for command in commands() if re.search(r"\.agents/hooks/\S+\.py", command)]

    # When & Then each one picks its interpreter with the shared PowerShell pick, closes its block and exits 0
    assert starts_a_hook
    for command in starts_a_hook:
        assert plugin_model.POWERSHELL_PICK + ".agents/hooks/" in command, command
        assert command.endswith(" 2>$null }; exit 0"), command
        assert OLD_POWERSHELL_START not in command, command


@pytest.mark.parametrize("commands", [codex_commands, copilot_commands], ids=["codex", "copilot"])
def test_every_posix_command_that_starts_a_hook_picks_its_python_with_the_shared_pick(commands):
    # Given every POSIX command of the wiring that runs a hook script
    starts_a_hook = [command for command in commands() if re.search(r"\.agents/hooks/\S+\.py", command)]

    # When & Then each one picks its interpreter with the shared pick and with nothing else
    assert starts_a_hook
    for command in starts_a_hook:
        assert plugin_model.PYTHON_PICK in command, command
        assert OLD_PICK not in command, command


@pytest.mark.parametrize("relative", TEXT_WIRINGS)
def test_no_wiring_text_keeps_the_pick_of_the_first_python_found(relative):
    text = (REPO_ROOT / relative).read_text(encoding="utf-8")

    assert OLD_PICK not in text
    assert ESCAPED_PICK in text
    assert ESCAPED_POWERSHELL_PICK in text
    assert OLD_POWERSHELL_START not in text


PICKED = "picked"
POSIX_SHELLS = {"sh": ("sh",), "bash": ("bash",), "dash": ("dash",), "busybox-sh": ("busybox", "sh")}


def installed_shell(argv: tuple[str, ...]) -> list[str] | None:
    program = None if sys.platform == "win32" else shutil.which(argv[0])

    return [program, *argv[1:]] if program else None


PICK_SHELLS = [
    *(pytest.param(name, marks=pytest.mark.skipif(installed_shell(argv) is None, reason=f"{argv[0]} is not installed")) for name, argv in POSIX_SHELLS.items()),
    pytest.param("zsh-c", marks=needs_zsh),
]


def stub(folder: Path, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "python3").write_text(text, encoding="utf-8")
    (folder / "python3").chmod(0o755)

    return folder


def run_pick(shell: str, path: list[str], project: Path, tmp_path: Path):
    """Run the POSIX pick in shell from project, with PATH holding only path, on a script that prints PICKED."""
    command = plugin_model.PYTHON_PICK + f"-c 'print(\"{PICKED}\")'"
    argv = zsh_argv(shell, command) if shell == "zsh-c" else [*installed_shell(POSIX_SHELLS[shell]), "-c", command]
    environment = {"HOME": str(tmp_path), "PATH": ":".join(path), "OLD_OUT": str(tmp_path / "old-ran"), **(zsh_startup(tmp_path / "zdotdir") if shell == "zsh-c" else {})}

    return run_bounded(argv, capture_output=True, text=True, env=environment, cwd=project, timeout=SUBPROCESS_TIMEOUT_SECONDS)


def planted_project(tmp_path: Path) -> Path:
    """A project folder, the working directory of every hook, with a python3 planted in it and in its folder rel."""
    project = tmp_path / "project"
    stub(project, PLANTED)
    stub(project / "rel", PLANTED)

    return project


@pytest.mark.skipif(sys.platform == "win32", reason="the interpreter stubs are POSIX shell scripts")
@pytest.mark.parametrize("shell", PICK_SHELLS)
def test_the_posix_pick_runs_the_first_python3_that_starts_and_is_new_enough_in_every_posix_shell(tmp_path, shell):
    # Given, in PATH order, a dot, an empty and a relative entry that reach a python3 planted in the project, a Store
    # alias, a Python older than the floor, an entry whose glob would match a folder with a planted python3, and a
    # real python3 in a folder whose name holds spaces
    project = planted_project(tmp_path)
    stub(tmp_path / "bx", PLANTED)
    (tmp_path / "b*").mkdir()
    real = tmp_path / "my python folder"
    real.mkdir()
    hook_python_as(real / "python3")
    path = [".", "", "rel", str(stub(tmp_path / "alias", STORE_ALIAS)), str(stub(tmp_path / "old", TOO_OLD)), str(tmp_path / "b*"), str(real)]

    # When the shell runs the pick
    result = run_pick(shell, path, project, tmp_path)

    # Then the real python3 ran the script, and neither the planted nor the old one ever did
    assert (result.returncode, result.stdout) == (0, PICKED + "\n"), result.stderr
    assert not (tmp_path / "old-ran").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the interpreter stubs are POSIX shell scripts")
@pytest.mark.parametrize("shell", PICK_SHELLS)
def test_the_posix_pick_fails_in_silence_in_every_posix_shell_when_no_python_is_usable(tmp_path, shell):
    # Given only relative entries, a Store alias and a Python older than the floor on PATH
    project = planted_project(tmp_path)
    path = [".", "", "rel", str(stub(tmp_path / "alias", STORE_ALIAS)), str(stub(tmp_path / "old", TOO_OLD))]

    # When the shell runs the pick
    result = run_pick(shell, path, project, tmp_path)

    # Then the pick fails, so the command behind it never starts, and nothing ran a script or printed a line
    assert (result.returncode, result.stdout, result.stderr) == (1, "", "")
    assert not (tmp_path / "old-ran").exists()
