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
interpreters.
"""

import json
import re
import tomllib

import pytest

import plugin_model
from tests.conftest import REPO_ROOT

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
