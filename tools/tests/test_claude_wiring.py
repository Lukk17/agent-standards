"""Tests for the Claude Code wiring of this repository.

.claude/settings.json wires no hook itself: it names the repository's own
marketplace by its GitHub repository, the source every consumer install
records, because Claude Code keeps one record per marketplace name for the
whole machine, and switches on every hook plugin of it and the context7 server
plugin, because Claude Code takes every server from a plugin. A contributor
installs each of them at project scope, and loads the hooks of the working
tree for one session with --plugin-dir, as CONTRIBUTING.md shows. It wires
no hook itself because for a handler wired in a settings file and carried by a
plugin as well both handlers start (https://code.claude.com/docs/en/hooks, "A
plugin's or skill's copy of the same handler stays separate"), every plugin
copy but the gate stands down, and only the gate runs twice. Each plugin entry carries
the wiring its entry in tools/plugins.yaml defines, and every command starts in
the session's project and runs a script of the plugin's own folder.

Claude Code tests a matcher with JavaScript's RegExp.prototype.test, which
re.search reproduces for this anchored pattern. The hook plugin is the one
place that carries the matcher: the global install in docs/GLOBAL_SETUP.md and
the sandbox's global install give Claude Code the plugins with the user scope
and wire no hook into ~/.claude/settings.json.
"""

import json
import os
import re
import stat

import pytest
import yaml

from tests import claude_wiring_support as wiring
from tests.conftest import REPO_ROOT, SUBPROCESS_TIMEOUT_SECONDS
from tests.document_support import fenced_block
from tests.process_tree import run_bounded
from tests.reminder_support import posix_shell

GLOBAL_INSTALLS = ("docs/GLOBAL_SETUP.md", "sandbox-agent/setup-global.sh")
CLAUDE_ONLY_EVENTS = ("MessageDisplay", "PreCompact", "TaskCreated", "TaskCompleted")
PLUGIN_MAP = REPO_ROOT / "tools" / "plugins.yaml"
GATE_SCRIPT = "preflight_gate.py"
SERVER_PLUGINS = ("mcp-context7",)
HANDLERS = wiring.handlers()
PROBE = '#!/bin/sh\nprintf \'%s\\n\' "$PWD" "$@" > "$PROBE_OUT"\n'


def gate_matchers():
    return [handler.matcher for handler in wiring.wired("PreToolUse", GATE_SCRIPT)]


def test_the_settings_wire_no_hook_themselves():
    assert "hooks" not in wiring.settings()


def test_the_settings_name_the_repository_s_own_marketplace_by_its_github_repository():
    # Given the repository the plugin map publishes the marketplace from
    market = yaml.safe_load(PLUGIN_MAP.read_text(encoding="utf-8"))["marketplace"]
    repository = market["repository"].removeprefix("https://github.com/").rstrip("/")

    # When & Then the settings record the same GitHub source a consumer install records, under the same name
    assert wiring.settings()["extraKnownMarketplaces"] == {wiring.marketplace()["name"]: {"source": {"source": "github", "repo": repository}}}


def test_the_settings_switch_on_every_hook_plugin_and_the_context7_server_plugin_and_nothing_else():
    plugins = wiring.hook_plugins()
    servers = [f"{name}@{wiring.marketplace()['name']}" for name in SERVER_PLUGINS]

    assert len(plugins) == len(yaml.safe_load(PLUGIN_MAP.read_text(encoding="utf-8"))["hooks"])
    assert set(servers) <= set(wiring.marketplace_plugin_ids())
    assert wiring.settings()["enabledPlugins"] == {plugin: True for plugin in [*plugins, *servers]}


def test_the_settings_reject_no_project_mcp_json_server_because_the_repository_ships_none():
    # Given the repository's own Claude Code settings
    settings = wiring.settings()

    # When & Then no root .mcp.json ships, so the settings reject none of its servers
    assert not (REPO_ROOT / ".mcp.json").exists()
    assert "disabledMcpjsonServers" not in settings


def test_every_hook_plugin_carries_the_wiring_the_plugin_map_defines():
    canonical = {f"hook-{hook['name']}": hook["wiring"] for hook in yaml.safe_load(PLUGIN_MAP.read_text(encoding="utf-8"))["hooks"]}
    carried = {entry["name"]: entry["hooks"] for entry in wiring.hook_plugins().values()}

    assert carried == canonical
    assert all(carried.values())


def test_no_handler_is_carried_by_two_plugins():
    seen = [(handler.event, handler.matcher, handler.command) for handler in HANDLERS]

    assert HANDLERS
    assert len(seen) == len(set(seen))


@pytest.mark.parametrize("handler", HANDLERS, ids=[handler.label for handler in HANDLERS])
def test_every_handler_starts_in_the_project_and_runs_a_script_of_its_plugin_folder(tmp_path, handler):
    shell = posix_shell()
    if shell is None:
        pytest.skip("no POSIX shell is installed")
    # Given a python3 and a python that only record where they were started and with what
    tools, project, record = tmp_path / "bin", tmp_path / "project", tmp_path / "record"
    tools.mkdir()
    project.mkdir()
    for name in ("python3", "python"):
        probe = tools / name
        probe.write_text(PROBE, encoding="utf-8")
        probe.chmod(probe.stat().st_mode | stat.S_IXUSR)
    environment = wiring.hook_environment(handler, project, {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "PROBE_OUT": str(record)})

    # When the shell runs the handler from another directory, as Claude Code does for an installed plugin
    result = run_bounded([shell, "-c", handler.command], capture_output=True, text=True, env=environment, cwd=tmp_path, timeout=SUBPROCESS_TIMEOUT_SECONDS)

    # Then the interpreter starts in the project, on -S -E, with a script that exists in the plugin's own folder
    assert result.returncode == 0, result.stderr
    directory, *arguments = record.read_text(encoding="utf-8").splitlines()
    assert os.path.realpath(directory) == os.path.realpath(project)
    assert arguments[:2] == ["-S", "-E"]
    script = REPO_ROOT / arguments[2]
    assert script.is_file() and script.parent == handler.folder, arguments


@pytest.mark.parametrize(
    "tool",
    ["Edit", "Write", "MultiEdit", "NotebookEdit", "Bash", "PowerShell", "WebFetch", "WebSearch"],
)
def test_the_gate_sees_every_tool_that_writes_or_researches(tool):
    assert [re.search(matcher, tool) is not None for matcher in gate_matchers()] == [True]


@pytest.mark.parametrize("tool", ["Read", "Grep", "NotebookEditor", "bash", "powershell", "edit"])
def test_the_gate_matcher_is_anchored_and_case_sensitive(tool):
    matchers = gate_matchers()

    assert matchers
    assert all(re.search(matcher, tool) is None for matcher in matchers)


@pytest.mark.parametrize("relative", GLOBAL_INSTALLS)
def test_no_global_install_wires_a_claude_code_hook_beside_the_plugins(relative):
    text = (REPO_ROOT / relative).read_text(encoding="utf-8")

    assert '"matcher": ' + json.dumps(gate_matchers()[0]) not in text
    assert "--format claude" not in text
    assert [event for event in CLAUDE_ONLY_EVENTS if f'"{event}"' in text] == []


CONTRIBUTING = REPO_ROOT / "CONTRIBUTING.md"
HOOK_COPY_FOLDER = ".cache/agent-standards-hook-plugins"


def test_the_hook_copy_for_one_session_makes_each_hook_folder_a_plugin_that_carries_its_marketplace_wiring(tmp_path):
    shell = posix_shell()
    if shell is None:
        pytest.skip("no POSIX shell is installed")
    # Given the copy command CONTRIBUTING.md gives a contributor, and a home of its own
    command = fenced_block(CONTRIBUTING, "bash", "shutil.copytree")

    # When it runs from the repository root
    result = run_bounded([shell, "-c", command], capture_output=True, text=True, env={**os.environ, "HOME": str(tmp_path)}, cwd=REPO_ROOT, timeout=SUBPROCESS_TIMEOUT_SECONDS)

    # Then every hook plugin is a folder holding its scripts and a manifest with its name, version and wiring
    assert result.returncode == 0, result.stderr
    copies = tmp_path / HOOK_COPY_FOLDER
    plugins = {entry["name"]: entry for entry in wiring.hook_plugins().values()}
    assert sorted(path.name for path in copies.iterdir()) == sorted(plugins)
    for name, entry in plugins.items():
        manifest = json.loads((copies / name / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        assert manifest == {key: entry[key] for key in ("name", "version", "description", "hooks")}
        scripts = sorted(path.name for path in (REPO_ROOT / entry["source"]).glob("*.py"))
        assert scripts and sorted(path.name for path in (copies / name).glob("*.py")) == scripts
        assert not (copies / name / "__pycache__").exists()


def test_the_powershell_copy_is_the_unix_copy_run_by_python():
    # Given the Unix copy command CONTRIBUTING.md gives a contributor
    unix = fenced_block(CONTRIBUTING, "bash", "shutil.copytree")

    # When
    powershell = fenced_block(CONTRIBUTING, "powershell", "shutil.copytree")

    # Then the PowerShell command is the same one-liner run by python
    assert powershell == "python " + unix.removeprefix("python3 ")


def test_the_session_option_names_the_folder_the_copy_writes():
    # Given the folder the copy command writes the hook plugins into
    folder = HOOK_COPY_FOLDER

    # When & Then each shell's session command loads that folder from the home directory
    assert fenced_block(CONTRIBUTING, "bash", "--plugin-dir") == f"claude --plugin-dir ~/{folder}"
    assert fenced_block(CONTRIBUTING, "powershell", "--plugin-dir") == f"claude --plugin-dir $HOME/{folder}"
