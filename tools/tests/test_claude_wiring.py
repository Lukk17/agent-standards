"""Tests for the Claude Code wiring of this repository.

.claude/settings.json, which tools/gen_plugins.py renders from the
repository_plugins key of tools/plugins.yaml, wires no hook itself: it names
the repository's own marketplace by its GitHub repository, the source every
consumer install records, because Claude Code keeps one record per marketplace
name for the whole machine, and switches on every hook plugin of it, the
context7 server plugin, because Claude Code takes every server from a plugin,
and the skills of the owners AGENTS.md names, so no skill comes from the
working copy and none is listed twice. No subagent plugin is switched on,
because Claude Code loads the repository's own .claude/agents tree as project
agents. A contributor installs each plugin at project scope, and loads an
edited hook or skill of the working tree for one session with --plugin-dir,
as CONTRIBUTING.md shows. It wires
no hook itself because for a handler wired in a settings file and carried by a
plugin as well both handlers start (https://code.claude.com/docs/en/hooks, "A
plugin's or skill's copy of the same handler stays separate"), every plugin
copy but the gate stands down, and only the gate runs twice. Each plugin entry carries
the wiring its entry in tools/plugins.yaml defines, each run field rendered
into one command that is valid in sh and in PowerShell, and every command
starts in the session's project and runs a script of the plugin's own folder
on the first Python its shell's pick accepts. The POSIX pick cases run here
with stub interpreters: a Windows Store alias, a Python older than the floor,
none at all, one a relative PATH entry reaches, and a real one in a folder
whose name holds spaces. Each runs in the POSIX shell and in `zsh -c` with
startup files that set typical options, where zsh is installed, because zsh
splits no unquoted `$PATH` into folders. The PowerShell pick cases are in
tools/tests/test_claude_wiring_powershell.py.

Claude Code tests a matcher with JavaScript's RegExp.prototype.test, which
re.search reproduces for this anchored pattern. The hook plugin is the one
place that carries the matcher: the global install in docs/GLOBAL_SETUP.md and
the sandbox's global install give Claude Code the plugins with the user scope
and wire no hook into ~/.claude/settings.json.
"""

import json
import os
import pathlib
import re
import stat
import sys

import pytest
import yaml

import gen_plugins

from tests import claude_wiring_support as wiring
from tests.conftest import HOOK_PYTHON, REPO_ROOT, SUBPROCESS_TIMEOUT_SECONDS, hook_python_as
from tests.document_support import fenced_block
from tests.process_tree import run_bounded
from tests.reminder_support import posix_shell
from tests.zsh_support import needs_zsh, zsh_argv, zsh_startup

GLOBAL_INSTALLS = ("docs/GLOBAL_SETUP.md", "sandbox-agent/setup-global.sh")
CLAUDE_ONLY_EVENTS = ("MessageDisplay", "PreCompact", "TaskCreated", "TaskCompleted")
PLUGIN_MAP = REPO_ROOT / "tools" / "plugins.yaml"
GATE_SCRIPT = "preflight_gate.py"
SERVER_PLUGINS = ("mcp-context7",)
OWNER_SKILLS = ("markdown-writer", "python-patterns", "bash", "powershell", "code-reviewer", "coding-standards")
HANDLERS = wiring.handlers()
SHELLS = ["posix", pytest.param("zsh", marks=needs_zsh)]
# Git Bash keeps $PWD as /c/Users/..., which Windows Python reads on the current drive, so the probe records the
# Windows spelling cygpath gives there (https://www.msys2.org/docs/filesystem-paths/).
PROBE = '#!/bin/sh\nhere=$PWD\ncommand -v cygpath >/dev/null 2>&1 && here=$(cygpath -m "$PWD")\nprintf \'%s\\n\' "$here" "$@" > "$PROBE_OUT"\n'


def shell_run(shell: str, command: str, tmp_path: pathlib.Path) -> tuple[list[str], dict[str, str]]:
    """The arguments that run command in the POSIX shell or in `zsh -c`, and the startup folder zsh then reads.

    Skips the test when no POSIX shell is installed.
    """
    if shell == "zsh":
        return zsh_argv("zsh-c", command), zsh_startup(tmp_path / "zdotdir")
    posix = posix_shell()
    if posix is None:
        pytest.skip("no POSIX shell is installed")

    return [posix, "-c", command], {}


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


def test_the_settings_are_what_the_generator_renders_from_the_plugin_map():
    # Given the plugin map and the items' own files
    sources = gen_plugins.load_sources(REPO_ROOT)

    # When & Then the committed settings are the generator's render, never a hand list
    assert wiring.CLAUDE_SETTINGS.read_text(encoding="utf-8") == gen_plugins.render_text(gen_plugins.project_settings(sources))


def test_the_settings_switch_on_every_hook_plugin_and_the_context7_server_plugin():
    plugins = wiring.hook_plugins()
    servers = {f"{name}@{wiring.marketplace()['name']}" for name in SERVER_PLUGINS}

    assert len(plugins) == len(yaml.safe_load(PLUGIN_MAP.read_text(encoding="utf-8"))["hooks"])
    assert servers <= set(wiring.marketplace_plugin_ids())
    assert set(plugins) | servers <= wiring.enabled_plugins()


def test_the_settings_switch_on_the_skills_of_every_owner_agents_md_names():
    # Given the owners AGENTS.md names for the work in this repository, and the skills agent-engineer preloads
    market = wiring.marketplace()["name"]
    preloaded = gen_plugins.load_sources(REPO_ROOT).agents["agent-engineer"].skills

    # When & Then each of their skills comes from a plugin of the marketplace
    assert {f"{skill}@{market}" for skill in (*OWNER_SKILLS, *preloaded)} <= wiring.enabled_plugins()


def test_the_settings_switch_on_no_bundle_and_no_subagent_plugin():
    # Given every plugin the settings switch on, with its marketplace entry
    entries = {f"{entry['name']}@{wiring.marketplace()['name']}": entry for entry in wiring.marketplace()["plugins"]}

    # When & Then each one ships files of its own, and no subagent comes twice beside the project's .claude/agents tree
    assert {entries[plugin]["category"] for plugin in wiring.enabled_plugins()} <= {"skill", "hook", "mcp"}
    assert set(wiring.settings()["enabledPlugins"].values()) == {True}


def test_no_claude_code_skills_folder_ships_in_the_repository():
    # Given the repository root
    skills = REPO_ROOT / ".claude" / "skills"

    # When & Then no skills folder or link sits beside the plugins, so no skill of the working copy is listed a second time
    assert not skills.exists() and not skills.is_symlink()


def test_the_settings_reject_no_project_mcp_json_server_because_the_repository_ships_none():
    # Given the repository's own Claude Code settings
    settings = wiring.settings()

    # When & Then no root .mcp.json ships, so the settings reject none of its servers
    assert not (REPO_ROOT / ".mcp.json").exists()
    assert "disabledMcpjsonServers" not in settings


def test_every_hook_plugin_carries_the_wiring_the_plugin_map_defines():
    canonical = {hook.plugin: hook.claude_wiring for hook in gen_plugins.load_sources(REPO_ROOT).plugin_map.hooks}
    carried = {entry["name"]: entry["hooks"] for entry in wiring.hook_plugins().values()}

    assert carried == canonical
    assert all(carried.values())


def test_no_handler_is_carried_by_two_plugins():
    seen = [(handler.event, handler.matcher, handler.command) for handler in HANDLERS]

    assert HANDLERS
    assert len(seen) == len(set(seen))


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("handler", HANDLERS, ids=[handler.label for handler in HANDLERS])
def test_every_handler_starts_in_the_project_and_runs_a_script_of_its_plugin_folder(tmp_path, handler, shell):
    argv, startup = shell_run(shell, handler.command, tmp_path)
    # Given a python3 and a python that only record where they were started and with what
    tools, project, record = tmp_path / "bin", tmp_path / "project", tmp_path / "record"
    tools.mkdir()
    project.mkdir()
    for name in ("python3", "python"):
        probe = tools / name
        probe.write_text(PROBE, encoding="utf-8")
        probe.chmod(probe.stat().st_mode | stat.S_IXUSR)
    environment = wiring.hook_environment(handler, project, {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "PROBE_OUT": str(record), **startup})

    # When the shell runs the handler from another directory, as Claude Code does for an installed plugin
    result = run_bounded(argv, capture_output=True, text=True, env=environment, cwd=tmp_path, timeout=SUBPROCESS_TIMEOUT_SECONDS)

    # Then the interpreter starts in the project, on -S -E, with a script that exists in the plugin's own folder
    assert result.returncode == 0, result.stderr
    directory, *arguments = record.read_text(encoding="utf-8").splitlines()
    assert os.path.realpath(directory) == os.path.realpath(project)
    assert arguments[:2] == ["-S", "-E"]
    script = REPO_ROOT / arguments[2]
    assert script.is_file() and script.parent == handler.folder, arguments


def test_every_handler_lets_the_action_go_ahead_when_its_hook_fails():
    # Given every handler of every hook plugin, as the committed marketplace carries it
    raw = [handler for entry in wiring.hook_plugins().values() for groups in entry["hooks"].values() for group in groups for handler in group["hooks"]]

    # When & Then each one sets onFailure to continue, so a failed hook never blocks a call on Windows without Git Bash
    assert raw
    assert [handler.get("onFailure") for handler in raw] == ["continue"] * len(raw)


def interpreter_folder(folder: pathlib.Path, python3: str | None, python: str | None) -> pathlib.Path:
    """A PATH folder holding python3 and python as "real" (HOOK_PYTHON, the floor in CI), "alias", "old" or None for absent."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, kind in (("python3", python3), ("python", python)):
        if kind == "real":
            hook_python_as(folder / name)
        elif kind in ("alias", "old"):
            stub = folder / name
            stub.write_text(wiring.STORE_ALIAS if kind == "alias" else wiring.TOO_OLD, encoding="utf-8")
            stub.chmod(0o755)

    return folder


def gate_with_interpreters(
    tmp_path, python3: str | None, python: str | None, *, before: tuple[str, ...] = (), behind: str | None = None, shell: str = "posix", folder_name: str = "bin"
) -> tuple[object, object]:
    """Run the rendered gate handler in shell on a main-thread source edit, with PATH holding only the given interpreters first.

    Each of python3 and python is "real", "alias", "old" or None for absent, in the folder folder_name names. `before`
    lists PATH entries put ahead of them, and `behind` is a python3 of the same kinds in a second folder right after
    them. Every other PATH folder that holds a Python of its own is left out, so only these interpreters can be
    picked. shell is "posix" or "zsh", as shell_run reads it.
    """
    handler = wiring.wired("PreToolUse", GATE_SCRIPT)[0]
    argv, startup = shell_run(shell, handler.command, tmp_path)
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    folders = [str(interpreter_folder(tmp_path / folder_name, python3, python))]
    if behind is not None:
        folders.append(str(interpreter_folder(tmp_path / "behind", behind, None)))
    system = os.pathsep.join(folder for folder in os.environ["PATH"].split(os.pathsep) if not any((pathlib.Path(folder) / name).exists() for name in ("python3", "python")))
    path = os.pathsep.join([*before, *folders, system])
    environment = wiring.hook_environment(handler, project, {**os.environ, "PATH": path, "OLD_OUT": str(tmp_path / "old-ran"), **startup})
    payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Edit", "tool_input": {"file_path": "src/app.py"}, "cwd": str(project)})

    result = run_bounded(argv, input=payload, capture_output=True, text=True, env=environment, cwd=tmp_path, timeout=SUBPROCESS_TIMEOUT_SECONDS)

    return result, tmp_path / "old-ran"


@pytest.mark.skipif(sys.platform == "win32", reason="the interpreter stubs are POSIX shell scripts and symlinks")
@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize(
    ("python3", "python"),
    [("alias", "real"), ("old", "real"), (None, "real"), ("real", "alias")],
    ids=["store-alias-python3", "too-old-python3", "no-python3", "python3-before-an-alias"],
)
def test_the_gate_handler_runs_on_the_first_python_that_starts_and_is_new_enough(tmp_path, python3, python, shell):
    # When the rendered gate handler decides a main-thread source edit
    result, old_ran = gate_with_interpreters(tmp_path, python3, python, shell=shell)

    # Then a working Python ran the gate, which denied the edit, and an older one never ran the script
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert not old_ran.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the interpreter stubs are POSIX shell scripts and symlinks")
@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("first", ["alias", "old"])
def test_the_gate_handler_tries_every_python3_on_path_before_python(tmp_path, first, shell):
    # Given a python3 and a python first on PATH that do not answer the version probe, and a real python3 right behind
    # When the rendered gate handler decides a main-thread source edit
    result, old_ran = gate_with_interpreters(tmp_path, first, first, behind="real", shell=shell)

    # Then the python3 further down PATH ran the gate, which denied the edit
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert not old_ran.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the planted interpreter is a POSIX shell script")
@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("entry", [".", "", "tools"], ids=["dot", "empty", "relative"])
def test_the_gate_handler_never_runs_a_python3_a_relative_path_entry_finds_in_the_project(tmp_path, entry, shell):
    # Given a python3 planted in the project, which the handler starts in, and a relative PATH entry that reaches it
    planted = tmp_path / "project" / (entry if entry not in (".", "") else "") / "python3"
    planted.parent.mkdir(parents=True, exist_ok=True)
    planted.write_text(wiring.PLANTED, encoding="utf-8")
    planted.chmod(0o755)

    # When the rendered gate handler decides a main-thread source edit with the relative entry first on PATH
    result, planted_ran = gate_with_interpreters(tmp_path, "real", None, before=(entry,), shell=shell)

    # Then the real python3 ran the gate and the planted one never started
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert not planted_ran.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the interpreter stubs are POSIX shell scripts")
@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize(("python3", "python"), [("alias", "alias"), ("old", None), (None, None)], ids=["only-aliases", "only-too-old", "none"])
def test_the_gate_handler_allows_quietly_when_no_python_is_usable(tmp_path, python3, python, shell):
    # When the rendered gate handler runs with no usable Python on PATH
    result, old_ran = gate_with_interpreters(tmp_path, python3, python, shell=shell)

    # Then it exits 0 with no decision, so the call goes ahead
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert not old_ran.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the interpreter stubs are POSIX shell scripts")
@pytest.mark.parametrize("shell", SHELLS)
def test_the_gate_handler_runs_a_python3_in_a_path_folder_whose_name_holds_spaces(tmp_path, shell):
    # When the rendered gate handler decides a main-thread source edit, with the only Python in a folder named with spaces
    result, old_ran = gate_with_interpreters(tmp_path, "real", None, shell=shell, folder_name="my python folder")

    # Then that Python ran the gate, which denied the edit
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert not old_ran.exists()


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
    result = run_bounded([shell, "-c", command], capture_output=True, text=True, env={**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}, cwd=REPO_ROOT, timeout=SUBPROCESS_TIMEOUT_SECONDS)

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
    assert fenced_block(CONTRIBUTING, "bash", "--plugin-dir ~") == f"claude --plugin-dir ~/{folder}"
    assert fenced_block(CONTRIBUTING, "powershell", "--plugin-dir $HOME") == f"claude --plugin-dir $HOME/{folder}"


def test_the_skill_session_option_names_a_skill_folder_of_the_working_copy():
    # Given each shell's command that loads an edited skill for one session
    commands = [fenced_block(CONTRIBUTING, language, "--plugin-dir .agents/skills/") for language in ("bash", "powershell")]

    # When & Then both name the same skill folder, which holds its SKILL.md at its root and so loads as that skill's plugin
    assert len(set(commands)) == 1
    folder = REPO_ROOT / commands[0].removeprefix("claude --plugin-dir ")
    assert folder.parent == REPO_ROOT / ".agents" / "skills"
    assert (folder / "SKILL.md").is_file()
