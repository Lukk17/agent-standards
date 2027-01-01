"""Tests for the hook runner in .agents/plugin/hooks.js.

The plugin is exercised through node, against a throwaway project root holding
stub hooks, because its contract is the process contract: discover every hook in
.agents/hooks/, feed each one the envelope on stdin, treat exit code 2 as the
only denial.

Stub hooks record the envelope they were handed, so a test can assert both that
a hook ran and what it saw.
"""

import json
import os
import re
import shutil
import stat
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

from tests.conftest import (
    HOOK_PYTHON,
    GATE_RULES,
    MARKDOWN_LINT_HOOK,
    NO_AI_MARKERS_HOOK,
    PLUGIN,
    PREFLIGHT_GATE,
    REPO_ROOT,
    RUNNER_DRIVER,
    TASK_LIST_SYNC_HELPERS,
    TASK_LIST_SYNC_HOOK,
    copy_gate,
    hook_python_as,
)
from tests.process_tree import run_bounded
from tests.reminder_support import CLAUDE_MARKER, MARKER, canonical_subagent_reminder

# The JavaScript runtime that loads the plugin: Node, or the one AGENT_STANDARDS_JS_RUNTIME names, such as Bun, which OpenCode runs plugins on.
NODE = os.environ.get("AGENT_STANDARDS_JS_RUNTIME") or shutil.which("node")

SHIPPED_HOOKS = (PREFLIGHT_GATE, NO_AI_MARKERS_HOOK, TASK_LIST_SYNC_HOOK, MARKDOWN_LINT_HOOK)

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

RECORDER = """import json
import sys
import time

HOOK_ORDER = {order}
{text}
LOG = {log}
NAME = {name}
DENY = {deny}


def main():
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    envelope = json.loads(raw or "{{}}")

    with open(LOG, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({{"hook": NAME, "envelope": envelope}}) + "\\n")

    if DENY:
        sys.stderr.buffer.write(("denied by " + NAME).encode("utf-8"))
        return 2

    return 0


sys.exit(main())
"""

UNDECLARED = """import sys

sys.stderr.write("denied by the hook that declares no order")
sys.exit(2)
"""

CRASHES = """import sys

sys.stderr.write("boom, but this is not a denial")
sys.exit(1)
"""

RAISES = 'raise RuntimeError("the hook blew up")\n'

NOT_PYTHON = "\x00\x01 this is not python at all \x02\n"

SILENT_DENIAL = "import sys\nsys.exit(2)\n"

NO_OP = "import sys\nsys.exit(0)\n"

HANGS = """import sys
import time

HOOK_ORDER = 10

time.sleep(60)
sys.exit(2)
"""

RULES_THAT_RECORD_THEIR_NAME = """import json

with open({log}, "a", encoding="utf-8") as handle:
    handle.write(json.dumps({{"hook": __name__}}) + "\\n")


def main():
    return 0
"""

EM_DASH_PROSE = "The plan is simple \u2014 delegate the work."


def write_hook(root, name, source):
    """Drop a file into the project's .agents/hooks/ and return its path."""
    hooks = root / ".agents" / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    path = hooks / name
    path.write_text(source, encoding="utf-8")

    return path


def recorder_source(name, order, log, deny=False, text=False):
    return RECORDER.format(
        order=order,
        text="HOOK_TEXT_EVENT = True\n" if text else "",
        log=json.dumps(str(log)),
        name=json.dumps(name),
        deny="True" if deny else "False",
    )


def recorder(root, name, order, log, deny=False, text=False):
    return write_hook(root, name, recorder_source(name, order, log, deny, text))


ROOT_SESSION = "s1"
CHILD_SESSION = "s2"

SESSIONS = {
    ROOT_SESSION: {"id": ROOT_SESSION},
    CHILD_SESSION: {"id": CHILD_SESSION, "parentID": ROOT_SESSION},
}


def call(tool="Edit", args=None, agent="", session=None, text=None):
    """One scripted tool call for the driver.

    Args:
        agent: the agent named on the session's user message, "" for none.
        session: defaults to the child session when an agent is named, else the root.
    """
    messages = []

    if agent:
        messages.append({"info": {"role": "user", "agent": agent}, "parts": []})

    if text is not None:
        messages.append(
            {"info": {"role": "assistant"}, "parts": [{"type": "text", "text": text}]}
        )

    if session is None:
        session = CHILD_SESSION if agent else ROOT_SESSION

    return {
        "kind": "call",
        "input": {"tool": tool, "sessionID": session, "callID": "c1"},
        "output": {"args": args if args is not None else {}},
        "messages": messages,
    }


def isolated_home(root):
    """An empty home directory beside the project, so no real global hook ever runs."""
    home = root.parent / (root.name + ".home")
    home.mkdir(exist_ok=True)

    return home


def run_driver(job):
    """Run the plugin driver on one job, with the runtime started in the job's home, as OpenCode starts in the user's.

    Bun reads the home directory once at start, so setting HOME inside the
    driver moves it for Node only.
    """
    home = {"HOME": job["home"], "USERPROFILE": job["home"]} if "home" in job else {}

    return run_bounded(
        [NODE, str(RUNNER_DRIVER)],
        input=json.dumps(job),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, **home},
    )


def drive(root, steps, sessions=None, wrapped=False, path=None, home=None, directory=None, worktree=None):
    """Run the scripted steps against one plugin instance and return results.

    Args:
        path: the PATH the plugin spawns hooks under, the driver's own when None.
        home: the home directory the plugin sees, an empty one beside root when None.
        directory: the start folder server() is handed, root when None.
        worktree: the worktree server() is handed, none at all when None.
    """
    job = {
        "plugin": str(PLUGIN),
        "root": str(root),
        "sessions": SESSIONS if sessions is None else sessions,
        "wrapped": wrapped,
        "steps": steps,
        "home": str(home if home is not None else isolated_home(root)),
        **({} if path is None else {"path": path}),
        **({} if directory is None else {"directory": str(directory)}),
        **({} if worktree is None else {"worktree": str(worktree)}),
    }

    result = run_driver(job)

    assert result.returncode == 0, result.stderr

    return json.loads(result.stdout)


def read_log(log):
    """Every envelope recorded so far, in the order the hooks ran."""
    if not log.exists():
        return []

    lines = log.read_text(encoding="utf-8").splitlines()

    return [json.loads(line) for line in lines if line.strip()]


def hooks_run(log):
    return [entry["hook"] for entry in read_log(log)]


@contextmanager
def deny_reads(path):
    """Make one file unreadable for the length of the block, on either OS.

    POSIX drops the mode to zero. Windows has no mode to drop, so the current
    user gets an explicit deny entry, which is the only way to stop the owner
    reading their own file.
    """
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""

    if sys.platform == "win32":
        run_bounded(
            ["icacls", str(path), "/deny", user + ":(R)"],
            capture_output=True,
            check=True,
        )
    else:
        os.chmod(path, 0)

    try:
        yield path
    finally:
        if sys.platform == "win32":
            run_bounded(
                ["icacls", str(path), "/remove:d", user], capture_output=True
            )
        else:
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def real_hooks(root):
    """A project root holding copies of every hook this repo ships."""
    hooks = root / ".agents" / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)

    for source in (*SHIPPED_HOOKS, GATE_RULES, *TASK_LIST_SYNC_HELPERS):
        shutil.copy(source, hooks / source.name)

    return root


def test_two_hooks_are_both_consulted(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "a_first.py", 10, log)
    recorder(tmp_path, "b_second.py", 20, log)

    # When
    results = drive(tmp_path, [call()])

    # Then
    assert results == [{"ok": True}]
    assert hooks_run(log) == ["a_first.py", "b_second.py"]


def test_declared_order_beats_file_name(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "a_first.py", 90, log)
    recorder(tmp_path, "b_second.py", 10, log)

    # When
    drive(tmp_path, [call()])

    # Then
    assert hooks_run(log) == ["b_second.py", "a_first.py"]


def test_hook_without_declared_order_runs_last(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "zzz_declared.py", 10, log)
    write_hook(tmp_path, "aaa_undeclared.py", UNDECLARED)

    # When
    results = drive(tmp_path, [call()])

    # Then
    expected = "denied by the hook that declares no order"

    assert results == [{"ok": False, "error": expected}]
    assert hooks_run(log) == ["zzz_declared.py"]


def test_equal_order_falls_back_to_file_name(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "zebra.py", 50, log)
    recorder(tmp_path, "alpha.py", 50, log)

    # When
    drive(tmp_path, [call()])

    # Then
    assert hooks_run(log) == ["alpha.py", "zebra.py"]


def test_first_denial_stops_the_chain(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "first.py", 10, log, deny=True)
    recorder(tmp_path, "second.py", 20, log)

    # When
    results = drive(tmp_path, [call()])

    # Then
    assert results == [{"ok": False, "error": "denied by first.py"}]
    assert hooks_run(log) == ["first.py"]


def test_single_hook_is_enough(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "only.py", 10, log, deny=True)

    # When
    results = drive(tmp_path, [call()])

    # Then
    assert results == [{"ok": False, "error": "denied by only.py"}]
    assert hooks_run(log) == ["only.py"]


def test_empty_hooks_directory_allows(tmp_path):
    # Given
    (tmp_path / ".agents" / "hooks").mkdir(parents=True)

    # When
    results = drive(tmp_path, [call()])

    # Then
    assert results == [{"ok": True}]


def test_missing_hooks_directory_allows(tmp_path):
    # Given a project root with no .agents/ at all

    # When
    results = drive(tmp_path, [call()])

    # Then
    assert results == [{"ok": True}]


# A project without its own .agents/hooks/ falls back to the global install
# under ~/.config/agents/hooks/, unless it holds the opt-out file.

OPT_OUT = (".agents", "no-global-hooks")


def global_home(tmp_path):
    """A home directory holding a global hooks directory, and that directory."""
    home = tmp_path / "home"
    hooks = home / ".config" / "agents" / "hooks"
    hooks.mkdir(parents=True)

    return home, hooks


def global_recorder(hooks, name, log, deny=False):
    path = hooks / name
    path.write_text(recorder_source(name, 10, log, deny), encoding="utf-8")

    return path


def test_the_project_hooks_win_over_the_global_ones(tmp_path):
    # Given a project with its own hooks and a global install beside it
    project = tmp_path / "project"
    log = tmp_path / "log.jsonl"
    home, hooks = global_home(tmp_path)
    recorder(project, "project_hook.py", 10, log)
    global_recorder(hooks, "global_hook.py", log, deny=True)

    # When
    results = drive(project, [call()], home=home)

    # Then only the project's own hook ran
    assert results == [{"ok": True}]
    assert hooks_run(log) == ["project_hook.py"]


def test_an_empty_project_hooks_directory_still_wins(tmp_path):
    # Given a project whose own hooks directory is empty
    project = tmp_path / "project"
    (project / ".agents" / "hooks").mkdir(parents=True)
    log = tmp_path / "log.jsonl"
    home, hooks = global_home(tmp_path)
    global_recorder(hooks, "global_hook.py", log, deny=True)

    # When
    results = drive(project, [call()], home=home)

    # Then
    assert results == [{"ok": True}]
    assert hooks_run(log) == []


def test_a_project_without_hooks_falls_back_to_the_global_ones(tmp_path):
    # Given a project with no .agents/ at all and a global install
    project = tmp_path / "project"
    project.mkdir()
    log = tmp_path / "log.jsonl"
    home, hooks = global_home(tmp_path)
    global_recorder(hooks, "global_hook.py", log, deny=True)

    # When
    results = drive(project, [call()], home=home)

    # Then the global hook ran, against the project rather than the home directory
    assert results == [{"ok": False, "error": "denied by global_hook.py"}]
    assert read_log(log)[0]["envelope"]["cwd"] == str(project)


def test_the_shipped_gate_installed_globally_protects_a_bare_project(tmp_path):
    # Given the shipped gate under ~/.config/agents/hooks/ and a project that imported nothing
    project = tmp_path / "project"
    project.mkdir()
    home, hooks = global_home(tmp_path)
    copy_gate(hooks)

    # When the main thread edits a project file, then a file under the home directory
    edit_inside = call(tool="Edit", args={"file_path": "src/app.py"}, session=ROOT_SESSION)
    edit_home = call(tool="Edit", args={"file_path": str(home / "notes.md")}, session=ROOT_SESSION)
    results = drive(project, [edit_inside, edit_home], home=home)

    # Then
    assert results[0]["ok"] is False
    assert "src/app.py" in results[0]["error"]
    assert results[1] == {"ok": True}


# OpenCode 1.x and Kilo Code hand server() the start folder as `directory` and
# the project as `worktree`, which is "/" outside a git repository. The root is
# the worktree only while it is a git root holding the start folder, and the
# start folder otherwise, the folder Claude Code, Codex and OpenCode 2.x use.
NO_GIT_WORKTREE = "/"


def git_repository(path, git_entry_is_file=False):
    """A directory that passes for a git root: .git as a directory, or as the file a linked worktree has."""
    path.mkdir(parents=True, exist_ok=True)

    if git_entry_is_file:
        (path / ".git").write_text("gitdir: /elsewhere/.git/worktrees/linked\n", encoding="utf-8", newline="\n")
    else:
        (path / ".git").mkdir()

    return path


def test_a_session_started_deeper_in_a_git_repository_runs_from_its_worktree(tmp_path):
    # Given a git repository whose hooks sit at its root, and a session started two levels down
    project = git_repository(tmp_path / "project")
    start = project / "src" / "app"
    start.mkdir(parents=True)
    log = tmp_path / "log.jsonl"
    recorder(project, "project_hook.py", 10, log, deny=True)

    # When
    results = drive(project, [call()], directory=start, worktree=project)

    # Then the root hooks ran, against the worktree
    assert results == [{"ok": False, "error": "denied by project_hook.py"}]
    assert read_log(log)[0]["envelope"]["cwd"] == str(project)


def test_a_linked_git_worktree_whose_git_entry_is_a_file_keeps_its_worktree(tmp_path):
    # Given a linked worktree, whose .git is a file rather than a directory
    project = git_repository(tmp_path / "linked", git_entry_is_file=True)
    start = project / "docs"
    start.mkdir()
    log = tmp_path / "log.jsonl"
    recorder(project, "project_hook.py", 10, log)

    # When
    results = drive(project, [call()], directory=start, worktree=project)

    # Then
    assert results == [{"ok": True}]
    assert read_log(log)[0]["envelope"]["cwd"] == str(project)


def test_a_start_folder_reached_through_a_link_still_counts_as_inside_its_git_worktree(tmp_path):
    # Given a git repository, and a start folder spelled through a link to it
    project = git_repository(tmp_path / "project")
    (project / "src").mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(project, target_is_directory=True)
    log = tmp_path / "log.jsonl"
    recorder(project, "project_hook.py", 10, log)

    # When
    results = drive(project, [call()], directory=alias / "src", worktree=project)

    # Then the worktree is still the root
    assert results == [{"ok": True}]
    assert read_log(log)[0]["envelope"]["cwd"] == str(project)


def test_a_session_started_outside_a_git_repository_uses_its_start_folder(tmp_path):
    # Given a folder that is no git repository and ships its own hooks
    start = tmp_path / "machine-work"
    log = tmp_path / "log.jsonl"
    recorder(start, "start_hook.py", 10, log, deny=True)

    # When the runtime names "/" as the worktree
    results = drive(start, [call()], directory=start, worktree=NO_GIT_WORKTREE)

    # Then the start folder's hooks ran, against the start folder
    assert results == [{"ok": False, "error": "denied by start_hook.py"}]
    assert read_log(log)[0]["envelope"]["cwd"] == str(start)


def test_outside_a_git_repository_the_global_hooks_run_against_the_start_folder(tmp_path):
    # Given a start folder with no hooks, no git repository, and a global install
    start = tmp_path / "machine-work"
    start.mkdir()
    log = tmp_path / "log.jsonl"
    home, hooks = global_home(tmp_path)
    global_recorder(hooks, "global_hook.py", log)

    # When
    results = drive(start, [call()], home=home, directory=start, worktree=NO_GIT_WORKTREE)

    # Then
    assert results == [{"ok": True}]
    assert read_log(log)[0]["envelope"]["cwd"] == str(start)


def test_a_worktree_that_is_no_git_root_yields_to_the_start_folder(tmp_path):
    # Given a worktree with no .git entry at all
    worktree = tmp_path / "plain"
    start = worktree / "inner"
    log = tmp_path / "log.jsonl"
    recorder(start, "start_hook.py", 10, log)

    # When
    results = drive(start, [call()], directory=start, worktree=worktree)

    # Then
    assert results == [{"ok": True}]
    assert read_log(log)[0]["envelope"]["cwd"] == str(start)


def test_a_git_root_that_does_not_hold_the_start_folder_yields_to_it(tmp_path):
    # Given a git root beside the start folder rather than above it
    other = git_repository(tmp_path / "other")
    start = tmp_path / "machine-work"
    log = tmp_path / "log.jsonl"
    recorder(other, "other_hook.py", 10, log, deny=True)
    recorder(start, "start_hook.py", 10, log)

    # When
    results = drive(start, [call()], directory=start, worktree=other)

    # Then
    assert results == [{"ok": True}]
    assert hooks_run(log) == ["start_hook.py"]
    assert read_log(log)[0]["envelope"]["cwd"] == str(start)


def test_the_shipped_gate_outside_git_protects_the_start_folder_and_not_the_whole_disk(tmp_path):
    # Given the shipped gate installed globally and a start folder that is no git repository
    start = tmp_path / "machine-work"
    start.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    home, hooks = global_home(tmp_path)
    copy_gate(hooks)

    # When the main thread writes inside the start folder, then outside it
    edit_inside = call(tool="Edit", args={"file_path": str(start / "notes.md")}, session=ROOT_SESSION)
    edit_outside = call(tool="Edit", args={"file_path": str(elsewhere / "notes.md")}, session=ROOT_SESSION)
    results = drive(start, [edit_inside, edit_outside], home=home, directory=start, worktree=NO_GIT_WORKTREE)

    # Then only the start folder is the project
    assert results[0]["ok"] is False
    assert "may not write files directly" in results[0]["error"]
    assert results[1] == {"ok": True}


def chat_task_list(base, session):
    """Where task_list_sync.py keeps one chat's list under a cache folder."""
    return base / "agent-standards" / "task-list-sync" / "sessions" / session / "tasks.md"


def test_a_todo_update_keeps_the_list_in_the_chat_s_cache_folder_and_never_in_home(tmp_path, monkeypatch):
    # Given the task list hook installed globally, a session started in home, and a cache folder of its own
    cache = tmp_path / "cache"
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    monkeypatch.setenv("LOCALAPPDATA", str(cache))
    home, hooks = global_home(tmp_path)
    for source in (TASK_LIST_SYNC_HOOK, *TASK_LIST_SYNC_HELPERS):
        shutil.copy(source, hooks / source.name)
    todos = [{"content": "fix the hook", "status": "in_progress"}]

    # When the runtime reports a todo update for the root session
    results = drive(home, [{"kind": "todo", "input": {"sessionID": ROOT_SESSION, "todos": todos}}], home=home, directory=home, worktree=NO_GIT_WORKTREE)

    # Then the list lands in that chat's cache folder and nothing lands in home or its state folder
    base = home / "Library" / "Caches" if sys.platform == "darwin" else cache
    assert results == [{"ok": True}]
    assert chat_task_list(base, ROOT_SESSION).read_text(encoding="utf-8").splitlines()[-1] == "- [in progress] `fix-the-hook`: fix the hook"
    assert not (home / "tasks.md").exists()
    assert not (home / ".local" / "state" / "agents" / "tasks.md").exists()


def test_a_todo_tool_call_reaches_the_task_list_with_its_session(tmp_path, monkeypatch):
    # Given a project running the shipped hooks and a plugin data folder the hook keeps its lists in
    data = tmp_path / "plugin-data"
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(data))
    project = real_hooks(tmp_path / "project")

    # When a subagent's todo tool call goes through the runner
    step = call(tool="todowrite", args={"todos": [{"content": "write the test", "status": "pending"}]}, agent="python-pro")
    results = drive(project, [step])

    # Then the list is that child session's, and the project holds none
    assert results == [{"ok": True}]
    assert (data / "sessions" / CHILD_SESSION / "tasks.md").read_text(encoding="utf-8").splitlines()[-1] == "- [open] `write-the-test`: write the test"
    assert not (project / "tasks.md").exists()


# Outside git, OpenCode 1.x and Kilo Code hand server() the start folder and "/"
# as the worktree, and OpenCode 2.x hands setup() the start folder as the
# project directory, while each still loads the configuration and plugins of the
# folders above it. The root is then the nearest folder at or above the start
# folder that holds a project marker, never home or a folder above it.
NON_GIT_ENTRIES = ["v1", "v2"]


def drive_from_start(entry, start, steps, home):
    """Steps through the 1.x and Kilo Code entry, or the 2.x one, for a session started in `start` outside git."""
    if entry == "v2":
        return drive_v2(start, steps, home=home)

    return drive(start, steps, home=home, directory=start, worktree=NO_GIT_WORKTREE)


def main_thread_write(entry, path):
    """One main-thread file write in the tool shape of the given entry."""
    if entry == "v2":
        return v2_call(tool="write", args={"filePath": str(path)})

    return call(tool="Edit", args={"file_path": str(path)}, session=ROOT_SESSION)


@pytest.mark.parametrize("entry", NON_GIT_ENTRIES)
def test_a_session_started_in_a_subfolder_of_a_project_outside_git_is_gated_by_the_project_hooks(tmp_path, entry):
    # Given a project outside git that ships the gate at its root, and a session started in its subfolder
    project = tmp_path / "project"
    start = project / "sub"
    start.mkdir(parents=True)
    folder = project / ".agents" / "hooks" / PREFLIGHT_GATE.parent.name
    folder.mkdir(parents=True)
    copy_gate(folder)
    home = tmp_path / "home"
    home.mkdir()

    # When the main thread writes a file in the subfolder
    results = drive_from_start(entry, start, [main_thread_write(entry, start / "main-write.txt")], home)

    # Then the project's gate denies it
    assert results[0]["ok"] is False
    assert "may not write files directly" in results[0]["error"]


@pytest.mark.parametrize("entry", NON_GIT_ENTRIES)
@pytest.mark.parametrize(
    "marker",
    [
        Path(".agents", "plugin"),
        Path(".agents", "hooks"),
        Path(".opencode", "plugins", "agent-standards"),
        Path(".opencode", "hooks"),
        Path(".opencode", "opencode.json"),
        Path("opencode.json"),
    ],
    ids=["agents-plugin", "agents-hooks", "opencode-plugin", "opencode-hooks", "opencode-folder-json", "opencode-json"],
)
def test_outside_git_the_nearest_folder_holding_a_project_marker_is_the_root(tmp_path, entry, marker):
    # Given a project outside git holding one marker, a session started two levels below it, and a recording hook
    # in that marker when it is a hooks folder, else in the global install
    project = tmp_path / "project"
    start = project / "a" / "b"
    start.mkdir(parents=True)
    log = tmp_path / "log.jsonl"
    home, hooks = global_home(tmp_path)
    if marker.suffix == ".json":
        (project / marker).parent.mkdir(parents=True, exist_ok=True)
        (project / marker).write_text("{}\n", encoding="utf-8")
    else:
        (project / marker).mkdir(parents=True)
    folder = project / marker if marker.name == "hooks" else hooks
    (folder / "recorded_hook.py").write_text(recorder_source("recorded_hook.py", 10, log), encoding="utf-8")

    # When
    drive_from_start(entry, start, [main_thread_write(entry, start / "notes.md")], home)

    # Then the hooks ran against the project root rather than the start folder
    assert read_log(log)[0]["envelope"]["cwd"] == str(project)


@pytest.mark.parametrize("entry", NON_GIT_ENTRIES)
@pytest.mark.parametrize("marker_in_home", [False, True], ids=["no-marker", "marker-in-home"])
def test_outside_git_with_no_marker_below_home_the_start_folder_stays_the_root(tmp_path, entry, marker_in_home):
    # Given a start folder below home with no marker between them, home itself perhaps holding one, and global hooks
    log = tmp_path / "log.jsonl"
    home, hooks = global_home(tmp_path)
    global_recorder(hooks, "global_hook.py", log)
    start = home / "work" / "sub"
    start.mkdir(parents=True)
    if marker_in_home:
        (home / "opencode.json").write_text("{}\n", encoding="utf-8")

    # When
    drive_from_start(entry, start, [main_thread_write(entry, start / "notes.md")], home)

    # Then the start folder is the root, because home is never a project
    assert read_log(log)[0]["envelope"]["cwd"] == str(start)


@pytest.mark.parametrize("marked", [False, True], ids=["no-marker", "marked-project"])
def test_a_git_worktree_that_is_home_is_never_the_root(tmp_path, marked):
    # Given a home that is itself a git repository, as a dotfiles setup makes it, global hooks, and a session
    # started below home in a folder that is no git root, perhaps inside a project that holds a marker
    log = tmp_path / "log.jsonl"
    home, hooks = global_home(tmp_path)
    git_repository(home)
    global_recorder(hooks, "global_hook.py", log)
    project = home / "project"
    start = project / "sub"
    start.mkdir(parents=True)
    if marked:
        (project / "opencode.json").write_text("{}\n", encoding="utf-8")

    # When OpenCode 1.x or Kilo Code names home as the worktree
    drive(start, [main_thread_write("v1", start / "notes.md")], home=home, directory=start, worktree=home)

    # Then the root is the marked project, else the start folder, never home
    assert read_log(log)[0]["envelope"]["cwd"] == str(project if marked else start)


def setup_output(ctx, cwd, home):
    """What the 2.x entry prints when a host hands it `ctx`, run in `cwd` with `home` as the home folder."""
    script = "const m = await import(process.argv[1]); await m.default.setup(JSON.parse(process.argv[2]))"
    result = run_bounded(
        [NODE, "--input-type=module", "-e", script, PLUGIN.as_uri(), json.dumps(ctx)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=cwd,
        env={**os.environ, "HOME": str(home), "USERPROFILE": str(home)},
    )

    assert result.returncode == 0, result.stderr

    return result.stdout + result.stderr


# The context OpenCode 1.x and Kilo Code hand setup() beside server(), measured
# on OpenCode 1.18.25 and Kilo Code 7.5.5: no location, no tool, no session.
V1_SETUP_CONTEXT = {
    key: {} for key in ("options", "agent", "aisdk", "catalog", "command", "integration", "plugin", "reference", "skill")
}


def test_setup_stays_silent_for_the_context_opencode_1_and_kilo_code_hand_it(tmp_path):
    # Given a project, and the setup context 1.x and Kilo Code pass beside server()
    project = tmp_path / "project"
    project.mkdir()

    # When the 2.x entry runs with it
    printed = setup_output(V1_SETUP_CONTEXT, project, isolated_home(project))

    # Then it registers nothing and prints nothing, because server() already serves that runtime
    assert printed == ""


def test_setup_still_reports_a_2x_host_that_lacks_the_tool_hooks(tmp_path):
    # Given a 2.x-shaped context that names its location but offers no tool or session hooks
    project = tmp_path / "project"
    project.mkdir()
    ctx = {"location": {"directory": str(project), "project": {"directory": str(project)}}}

    # When
    printed = setup_output(ctx, project, isolated_home(project))

    # Then the stand-down is reported, because a 2.x host whose hook interface moved would otherwise run no gate
    assert "setup stands down: host has no tool/session hooks" in printed


def test_the_legacy_home_hooks_directory_is_no_longer_read(tmp_path):
    # Given hooks left in ~/.agents/hooks by the layout before the migration
    project = tmp_path / "project"
    project.mkdir()
    log = tmp_path / "log.jsonl"
    home = tmp_path / "home"
    legacy = home / ".agents" / "hooks"
    legacy.mkdir(parents=True)
    global_recorder(legacy, "legacy_hook.py", log, deny=True)

    # When
    results = drive(project, [call()], home=home)

    # Then
    assert results == [{"ok": True}]
    assert hooks_run(log) == []


def test_no_project_hooks_and_no_global_hooks_allows(tmp_path):
    # Given neither a project hooks directory nor a global one
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    home.mkdir()

    # When
    results = drive(project, [call()], home=home)

    # Then
    assert results == [{"ok": True}]


def test_the_opt_out_file_turns_the_global_fallback_off(tmp_path):
    # Given a project holding only the opt-out file, and a global install
    project = tmp_path / "project"
    opt_out = project.joinpath(*OPT_OUT)
    opt_out.parent.mkdir(parents=True)
    opt_out.write_text("", encoding="utf-8")
    log = tmp_path / "log.jsonl"
    home, hooks = global_home(tmp_path)
    global_recorder(hooks, "global_hook.py", log, deny=True)

    # When
    results = drive(project, [call()], home=home)

    # Then no hook ran at all
    assert results == [{"ok": True}]
    assert hooks_run(log) == []


def test_the_opt_out_file_never_switches_off_the_project_hooks(tmp_path):
    # Given a project with its own hook and the opt-out file
    project = tmp_path / "project"
    log = tmp_path / "log.jsonl"
    recorder(project, "project_hook.py", 10, log, deny=True)
    project.joinpath(*OPT_OUT).write_text("", encoding="utf-8")

    # When
    results = drive(project, [call()])

    # Then
    assert results == [{"ok": False, "error": "denied by project_hook.py"}]


def test_the_fallback_is_decided_on_every_call(tmp_path):
    # Given a project that starts without hooks and a global install
    project = tmp_path / "project"
    project.mkdir()
    log = tmp_path / "log.jsonl"
    home, hooks = global_home(tmp_path)
    global_recorder(hooks, "global_hook.py", log)

    # When the opt-out file appears mid-session
    steps = [call(), {"kind": "write", "path": "/".join(OPT_OUT), "content": ""}, call()]
    results = drive(project, steps, home=home)

    # Then only the first call reached the global hook
    assert results == [{"ok": True}] * 3
    assert hooks_run(log) == ["global_hook.py"]


# A project that runs only OpenCode 2.x can keep every file OpenCode reads in
# .opencode, with no .agents folder at all. The plugin tries .opencode first,
# then .agents, then the global install.


def opencode_recorder(root, name, log, deny=False):
    hooks = root / ".opencode" / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    path = hooks / name
    path.write_text(recorder_source(name, 10, log, deny), encoding="utf-8")

    return path


def test_the_opencode_hooks_win_over_the_agents_hooks_and_the_global_ones(tmp_path):
    # Given hooks in both project folders and a global install
    project = tmp_path / "project"
    log = tmp_path / "log.jsonl"
    home, hooks = global_home(tmp_path)
    opencode_recorder(project, "opencode_hook.py", log)
    recorder(project, "agents_hook.py", 10, log, deny=True)
    global_recorder(hooks, "global_hook.py", log, deny=True)

    # When
    results = drive(project, [call()], home=home)

    # Then only the .opencode hook ran
    assert results == [{"ok": True}]
    assert hooks_run(log) == ["opencode_hook.py"]


def test_a_project_with_only_opencode_hooks_runs_them_against_the_project(tmp_path):
    # Given a project with no .agents folder and a global install
    project = tmp_path / "project"
    log = tmp_path / "log.jsonl"
    home, hooks = global_home(tmp_path)
    opencode_recorder(project, "opencode_hook.py", log, deny=True)
    global_recorder(hooks, "global_hook.py", log)

    # When
    results = drive(project, [call()], home=home)

    # Then
    assert results == [{"ok": False, "error": "denied by opencode_hook.py"}]
    assert hooks_run(log) == ["opencode_hook.py"]
    assert read_log(log)[0]["envelope"]["cwd"] == str(project)
    assert not (project / ".agents").exists()


def test_an_empty_opencode_hooks_directory_still_wins(tmp_path):
    # Given an empty .opencode/hooks folder and a denying hook in .agents/hooks
    project = tmp_path / "project"
    (project / ".opencode" / "hooks").mkdir(parents=True)
    log = tmp_path / "log.jsonl"
    recorder(project, "agents_hook.py", 10, log, deny=True)

    # When
    results = drive(project, [call()])

    # Then no hook runs, because the .opencode folder wins even when it is empty
    assert results == [{"ok": True}]
    assert hooks_run(log) == []


def test_the_shipped_gate_in_the_opencode_folder_denies_a_main_thread_write(tmp_path):
    # Given the shipped gate in .opencode/hooks/preflight-gate and no .agents folder
    folder = tmp_path / ".opencode" / "hooks" / PREFLIGHT_GATE.parent.name
    folder.mkdir(parents=True)
    copy_gate(folder)

    # When the main thread edits a project file
    results = drive(tmp_path, [call(tool="Edit", args={"file_path": "src/app.py"}, session=ROOT_SESSION)])

    # Then
    assert results[0]["ok"] is False
    assert "src/app.py" in results[0]["error"]


def test_the_opt_out_file_in_the_opencode_folder_turns_the_global_fallback_off(tmp_path):
    # Given a project holding only .opencode/no-global-hooks, and a global install
    project = tmp_path / "project"
    (project / ".opencode").mkdir(parents=True)
    (project / ".opencode" / "no-global-hooks").write_text("", encoding="utf-8")
    log = tmp_path / "log.jsonl"
    home, hooks = global_home(tmp_path)
    global_recorder(hooks, "global_hook.py", log, deny=True)

    # When
    results = drive(project, [call()], home=home)

    # Then
    assert results == [{"ok": True}]
    assert hooks_run(log) == []


@pytest.mark.parametrize(
    "name,source",
    [
        ("crashes.py", CRASHES),
        ("raises.py", RAISES),
        ("garbage.py", NOT_PYTHON),
    ],
)
def test_non_denial_failure_allows(tmp_path, name, source):
    # Given
    write_hook(tmp_path, name, source)

    # When
    results = drive(tmp_path, [call()])

    # Then
    assert results == [{"ok": True}]


def test_a_hook_past_the_timeout_is_killed_and_allows(tmp_path):
    # Given a hook that would deny, but only after the 10 second budget
    log = tmp_path / "log.jsonl"
    write_hook(tmp_path, "a_hangs.py", HANGS)
    recorder(tmp_path, "b_after.py", 20, log)

    # When
    started = time.monotonic()
    results = drive(tmp_path, [call()])
    elapsed = time.monotonic() - started

    # Then the runner moved on to the next hook instead of waiting it out
    assert results == [{"ok": True}]
    assert hooks_run(log) == ["b_after.py"]
    assert elapsed < 30


def test_broken_hook_does_not_stop_the_next_one(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    write_hook(tmp_path, "a_broken.py", RAISES)
    recorder(tmp_path, "b_healthy.py", 20, log, deny=True)

    # When
    results = drive(tmp_path, [call()])

    # Then
    assert results == [{"ok": False, "error": "denied by b_healthy.py"}]


def test_hook_without_the_executable_bit_still_runs(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    path = recorder(tmp_path, "plain.py", 10, log, deny=True)
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)

    # When
    results = drive(tmp_path, [call()])

    # Then
    assert results == [{"ok": False, "error": "denied by plain.py"}]


def test_python_exits_two_when_it_cannot_open_a_script(tmp_path):
    """The hazard the unreadable-hook guard exists for.

    Exit code 2 is the denial code, and it is also what the interpreter returns
    for a script it cannot open. Without a guard, a hook the runner cannot read
    would block every tool call in the session.
    """
    # Given
    missing = tmp_path / "not_here.py"

    # When
    result = run_bounded(
        [HOOK_PYTHON, str(missing)], capture_output=True, text=True
    )

    # Then
    assert result.returncode == 2


def test_unreadable_hook_is_skipped_rather_than_read_as_a_denial(tmp_path):
    # Given a hook the process cannot open
    log = tmp_path / "log.jsonl"
    path = recorder(tmp_path, "a_unreadable.py", 10, log, deny=True)
    recorder(tmp_path, "b_healthy.py", 20, log)

    with deny_reads(path):
        # When
        results = drive(tmp_path, [call()])

    # Then
    assert results == [{"ok": True}]
    assert hooks_run(log) == ["b_healthy.py"]


REMOVER = """import os
import sys

HOOK_ORDER = 10


def main():
    sys.stdin.buffer.read()
    os.remove({target})

    return 0


sys.exit(main())
"""


def test_a_hook_gone_between_the_listing_and_its_run_is_skipped_rather_than_read_as_a_denial(tmp_path):
    # Given a hook that removes the next one, which the runner already listed and read
    log = tmp_path / "log.jsonl"
    gone = recorder(tmp_path, "b_gone.py", 20, log, deny=True)
    write_hook(tmp_path, "a_remover.py", REMOVER.format(target=json.dumps(str(gone))))
    recorder(tmp_path, "c_healthy.py", 30, log)

    # When
    results = drive(tmp_path, [call()])

    # Then Python's exit 2 for a script it cannot open is no denial, and the hooks after it still run
    assert not gone.exists()
    assert results == [{"ok": True}]
    assert hooks_run(log) == ["c_healthy.py"]


WINDOWS_HOOK = r"C:\Users\u\proj\.agents\hooks\preflight-gate\preflight_gate.py"
WINDOWS_PYTHON = r"C:\hostedtoolcache\windows\Python\3.14.11\x64\python3.EXE"


def could_not_open(stderr, path, platform):
    """What the runner's pure reader makes of one hook's stderr."""
    script = (
        "const m = await import(process.argv[1]); const a = JSON.parse(process.argv[2]);"
        "process.stdout.write(JSON.stringify(m.couldNotOpen(a.stderr, a.path, a.platform)))"
    )
    inputs = json.dumps({"stderr": stderr, "path": path, "platform": platform})
    result = run_bounded([NODE, "--input-type=module", "-e", script, PLUGIN.as_uri(), inputs], capture_output=True, text=True, encoding="utf-8")

    assert result.returncode == 0, result.stderr

    return json.loads(result.stdout)


@pytest.mark.parametrize(
    ("stderr", "path", "platform", "expected"),
    [
        pytest.param("/usr/bin/python3: can't open file '/p/.agents/hooks/g.py': [Errno 2] No such file or directory\n", "/p/.agents/hooks/g.py", "linux", True, id="posix"),
        pytest.param(
            WINDOWS_PYTHON + ": can't open file '" + WINDOWS_HOOK.replace("\\", "\\\\") + "': [Errno 13] Permission denied\r\n",
            WINDOWS_HOOK, "win32", True, id="windows-3.14-repr",
        ),
        pytest.param(WINDOWS_PYTHON + ": can't open file '" + WINDOWS_HOOK + "': [Errno 13] Permission denied\r\n", WINDOWS_HOOK, "win32", True, id="windows-3.9-as-written"),
        pytest.param("/usr/bin/python3: can't open file '/p/other.py': [Errno 2] No such file or directory\n", "/p/.agents/hooks/g.py", "linux", False, id="another-script"),
        pytest.param(
            "PREFLIGHT: blocked /bin/x: can't open file '/p/.agents/hooks/g.py': [Errno 2] x\n", "/p/.agents/hooks/g.py", "linux", False,
            id="a-reason-quoting-the-line",
        ),
        pytest.param("/usr/bin/python3: can't open file '/p/.agents/hooks/g.py': [Errno 2] x\nPREFLIGHT: no\n", "/p/.agents/hooks/g.py", "linux", False, id="a-second-line"),
        pytest.param("python3: can't open file '/p/.agents/hooks/g.py': [Errno 2] x\n", "/p/.agents/hooks/g.py", "linux", False, id="a-relative-interpreter"),
        pytest.param("", "/p/.agents/hooks/g.py", "linux", False, id="nothing"),
    ],
)
def test_only_pythons_own_line_for_the_hook_it_could_not_open_counts_as_not_run(stderr, path, platform, expected):
    assert could_not_open(stderr, path, platform) is expected


def test_a_hook_deleted_mid_session_is_skipped(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "temporary.py", 10, log, deny=True)

    # When
    steps = [call(), {"kind": "remove", "path": ".agents/hooks/temporary.py"}, call()]
    results = drive(tmp_path, steps)

    # Then
    assert results[0] == {"ok": False, "error": "denied by temporary.py"}
    assert results[2] == {"ok": True}


def test_a_new_hook_is_picked_up_without_a_code_change(tmp_path):
    # Given one hook and a plugin instance already running
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "existing.py", 10, log)
    added = recorder_source("added_later.py", 20, log, deny=True)

    # When a second hook appears between two tool calls
    steps = [
        call(),
        {"kind": "write", "path": ".agents/hooks/added_later.py", "content": added},
        call(),
    ]
    results = drive(tmp_path, steps)

    # Then
    assert results[0] == {"ok": True}
    assert results[2] == {"ok": False, "error": "denied by added_later.py"}
    assert hooks_run(log) == ["existing.py", "existing.py", "added_later.py"]


@pytest.mark.parametrize("name", ["_private.py", ".hidden.py", "notes.txt", "README.md"])
def test_non_hook_files_are_ignored(tmp_path, name):
    # Given
    write_hook(tmp_path, name, UNDECLARED)
    write_hook(tmp_path, "real.py", NO_OP)

    # When
    results = drive(tmp_path, [call()])

    # Then
    assert results == [{"ok": True}]


def test_subdirectories_are_ignored(tmp_path):
    # Given a __pycache__-shaped directory whose name would otherwise match
    (tmp_path / ".agents" / "hooks" / "cached.py").mkdir(parents=True)

    # When
    results = drive(tmp_path, [call()])

    # Then
    assert results == [{"ok": True}]


@pytest.mark.parametrize("folder", ["claude", "copilot"])
def test_a_script_directly_in_an_agent_only_folder_is_never_run(tmp_path, folder):
    # Given a per-agent helper one level down, in claude/ or copilot/, that would deny if it ran,
    # and a hook beside it at the top level
    log = tmp_path / "log.jsonl"
    (tmp_path / ".agents" / "hooks" / folder).mkdir(parents=True)
    recorder(tmp_path, f"{folder}/helper.py", 1, log, deny=True)
    recorder(tmp_path, "top.py", 10, log)

    # When
    results = drive(tmp_path, [call()])

    # Then only the top-level hook was spawned
    assert results == [{"ok": True}]
    assert hooks_run(log) == ["top.py"]


def test_a_hook_file_two_folders_down_is_never_run(tmp_path):
    # Given a per-agent hook in its own folder under copilot/ that would deny if
    # it ran, and a hook in its own folder at the first level
    log = tmp_path / "log.jsonl"
    (tmp_path / ".agents" / "hooks" / "copilot" / "helper").mkdir(parents=True)
    (tmp_path / ".agents" / "hooks" / "top").mkdir(parents=True)
    recorder(tmp_path, "copilot/helper/helper.py", 1, log, deny=True)
    recorder(tmp_path, "top/top.py", 10, log)

    # When
    results = drive(tmp_path, [call()])

    # Then only the first-level hook was spawned
    assert results == [{"ok": True}]
    assert hooks_run(log) == ["top/top.py"]


def test_hooks_in_their_own_folders_and_at_the_top_level_run_in_declared_order(tmp_path):
    # Given one hook per folder, a helper module beside one of them, and a hook left at the top level
    log = tmp_path / "log.jsonl"
    for folder in ("gate", "lint"):
        (tmp_path / ".agents" / "hooks" / folder).mkdir(parents=True)
    recorder(tmp_path, "lint/lint.py", 40, log)
    recorder(tmp_path, "gate/gate.py", 10, log)
    recorder(tmp_path, "lint/_rules.py", 1, log, deny=True)
    recorder(tmp_path, "top.py", 20, log)

    # When
    results = drive(tmp_path, [call()])

    # Then
    assert results == [{"ok": True}]
    assert hooks_run(log) == ["gate/gate.py", "top.py", "lint/lint.py"]


@pytest.mark.parametrize("folder", ["preflight-gate/", ""], ids=["own-folder", "top-level"])
def test_the_runner_starts_the_gate_starter_and_never_the_rules_file_beside_it(tmp_path, folder):
    # Given a starter and, beside it, a file named as the gate's rules file that would deny if it were started
    log = tmp_path / "log.jsonl"
    (tmp_path / ".agents" / "hooks" / folder).mkdir(parents=True, exist_ok=True)
    recorder(tmp_path, folder + PREFLIGHT_GATE.name, 10, log)
    recorder(tmp_path, folder + GATE_RULES.name, 1, log, deny=True)

    # When one tool call goes through the runner
    results = drive(tmp_path, [call()])

    # Then only the starter was started
    assert results == [{"ok": True}]
    assert hooks_run(log) == [folder + PREFLIGHT_GATE.name]


def test_the_gate_s_rules_are_imported_by_the_starter_and_never_started_by_the_runner(tmp_path):
    # Given the shipped starter in its folder, beside a rules file that records the name it was loaded under
    log = tmp_path / "log.jsonl"
    folder = tmp_path / ".agents" / "hooks" / PREFLIGHT_GATE.parent.name
    folder.mkdir(parents=True)
    shutil.copy(PREFLIGHT_GATE, folder / PREFLIGHT_GATE.name)
    (folder / GATE_RULES.name).write_text(RULES_THAT_RECORD_THEIR_NAME.format(log=json.dumps(str(log))), encoding="utf-8")

    # When one tool call goes through the runner
    results = drive(tmp_path, [call()])

    # Then the rules were loaded once, as the starter's module, and never run as a hook of their own
    assert results == [{"ok": True}]
    assert hooks_run(log) == [GATE_RULES.stem]


@pytest.mark.parametrize(("rules", "allowed"), [(None, False), ('raise RuntimeError("the rules blew up")\n', True)], ids=["intact", "broken"])
def test_a_gate_whose_rules_cannot_be_loaded_allows_a_main_thread_write_through_the_runner(tmp_path, rules, allowed):
    # Given the shipped starter in its folder, beside the shipped rules or beside a rules file that raises while it is imported
    folder = tmp_path / ".agents" / "hooks" / PREFLIGHT_GATE.parent.name
    folder.mkdir(parents=True)
    shutil.copy(PREFLIGHT_GATE, folder / PREFLIGHT_GATE.name)
    (folder / GATE_RULES.name).write_text(GATE_RULES.read_text(encoding="utf-8") if rules is None else rules, encoding="utf-8")

    # When a main-thread write goes through the runner, which starts the gate on the plain format
    (result,) = drive(tmp_path, [call(tool="Write", args={"file_path": "src/app.py"})])

    # Then the shipped rules deny it, and a gate with broken rules allows it
    assert result["ok"] is allowed


def test_envelope_carries_the_documented_fields(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "watcher.py", 10, log)

    # When
    step = call(
        tool="Write",
        args={"file_path": "src/app.py"},
        agent="python-pro",
        text="Hello.",
    )
    drive(tmp_path, [step])

    # Then
    envelope = read_log(log)[0]["envelope"]

    assert envelope["contract"] == 3
    assert envelope["event"] == "tool.execute.before"
    assert envelope["session_id"] == CHILD_SESSION
    assert envelope["tool_name"] == "Write"
    assert envelope["tool_input"] == {"file_path": "src/app.py"}
    assert envelope["agent_type"] == "python-pro"
    assert envelope["is_subagent"] is True
    # A subagent's prose is never handed to the reply checks, so the field is present and empty.
    assert envelope["assistant_text"] == ""
    assert envelope["cwd"] == str(tmp_path)


def test_main_thread_envelope_reports_no_subagent(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "watcher.py", 10, log)

    # When
    drive(tmp_path, [call()])

    # Then
    envelope = read_log(log)[0]["envelope"]

    assert (envelope["agent_type"], envelope["is_subagent"]) == ("", False)


def test_root_session_is_the_main_thread_whatever_its_agent(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "watcher.py", 10, log)

    # When the primary agent is named on a session with no parent
    drive(tmp_path, [call(agent="build", session=ROOT_SESSION)])

    # Then
    envelope = read_log(log)[0]["envelope"]

    assert (envelope["agent_type"], envelope["is_subagent"]) == ("build", False)


def test_agent_name_comes_from_the_newest_message_that_names_one(tmp_path):
    # Given a user message naming one agent and a later assistant message naming another
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "watcher.py", 10, log)
    step = call(session=CHILD_SESSION)
    step["messages"] = [
        {"info": {"role": "user", "agent": "general"}, "parts": []},
        {"info": {"role": "assistant", "mode": "python-pro"}, "parts": []},
        {"info": {"role": "assistant"}, "parts": []},
    ]

    # When
    drive(tmp_path, [step])

    # Then
    assert read_log(log)[0]["envelope"]["agent_type"] == "python-pro"


def test_a_wrapped_session_reply_is_read_the_same_way(tmp_path):
    # Given a client whose responseStyle wraps every reply in { data }
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "watcher.py", 10, log)

    # When
    drive(tmp_path, [call(agent="general"), call(session=ROOT_SESSION)], wrapped=True)

    # Then
    placed = [entry["envelope"]["is_subagent"] for entry in read_log(log)]

    assert placed == [True, False]


@pytest.mark.parametrize(
    "sessions",
    [
        {},
        {ROOT_SESSION: {"error": "not found"}},
        {ROOT_SESSION: {"id": "someone-else"}},
    ],
    ids=["lookup-throws", "error-body", "other-session"],
)
def test_a_failed_session_lookup_leaves_is_subagent_out(tmp_path, sessions):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "watcher.py", 10, log)

    # When
    drive(tmp_path, [call(agent="build", session=ROOT_SESSION)], sessions=sessions)

    # Then
    envelope = read_log(log)[0]["envelope"]

    assert "is_subagent" not in envelope
    assert envelope["agent_type"] == "build"


def test_a_session_is_looked_up_once_and_a_failure_is_retried(tmp_path):
    # Given
    recorder(tmp_path, "watcher.py", 10, tmp_path / "log.jsonl")
    steps = [
        call(session=ROOT_SESSION),
        call(session=ROOT_SESSION),
        call(session="missing"),
        call(session="missing"),
        {"kind": "lookups"},
    ]

    # When
    results = drive(tmp_path, steps)

    # Then one lookup for the placed session, one per call for the unplaced one
    assert results[-1] == {"ok": True, "count": 3}


def test_assistant_text_survives_a_round_trip_of_non_ascii(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "watcher.py", 10, log)

    # When
    drive(tmp_path, [call(text=EM_DASH_PROSE)])

    # Then
    assert read_log(log)[0]["envelope"]["assistant_text"] == EM_DASH_PROSE


def test_assistant_text_is_delivered_once_per_session(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "watcher.py", 10, log)

    # When the same prose backs two consecutive tool calls
    steps = [call(text="Same reply."), call(text="Same reply."), call(text="New reply.")]
    drive(tmp_path, steps)

    # Then
    seen = [entry["envelope"]["assistant_text"] for entry in read_log(log)]

    assert seen == ["Same reply.", "", "New reply."]


def long_history(text_at_start=False, length=40):
    """A session history longer than the plugin's message window, oldest first."""
    history = [{"info": {"role": "user", "agent": "general"}, "parts": []} for _ in range(length)]
    prose = {"info": {"role": "assistant"}, "parts": [{"type": "text", "text": "Old reply."}]}

    if text_at_start:
        history[0] = prose
    else:
        history[-1] = prose

    return history


def test_repeated_tool_calls_fetch_only_the_newest_messages(tmp_path):
    # Given a long session whose newest messages already answer both questions
    recorder(tmp_path, "watcher.py", 10, tmp_path / "log.jsonl")
    steps = []

    for _ in range(3):
        step = call(session=ROOT_SESSION)
        step["messages"] = long_history()
        steps.append(step)

    # When three tool calls run
    results = drive(tmp_path, [*steps, {"kind": "fetches"}])

    # Then each made one bounded messages call and none read the whole history
    limits = results[-1]["limits"]

    assert len(limits) == 3
    assert None not in limits
    assert all(limit < 40 for limit in limits)


def test_prose_older_than_the_window_is_still_read_from_the_full_history(tmp_path):
    # Given the only assistant prose sits before the newest-message window
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "watcher.py", 10, log)
    step = call(session=ROOT_SESSION)
    step["messages"] = long_history(text_at_start=True)

    # When
    results = drive(tmp_path, [step, {"kind": "fetches"}])

    # Then the window was widened to the whole history, and the prose delivered
    assert results[-1]["limits"][-1] is None
    assert read_log(log)[0]["envelope"]["assistant_text"] == "Old reply."


def test_shipped_gate_denies_a_main_thread_source_edit(tmp_path):
    # Given
    real_hooks(tmp_path)

    # When
    results = drive(tmp_path, [call(tool="Edit", args={"file_path": "src/app.py"})])

    # Then
    assert results[0]["ok"] is False
    assert results[0]["error"].startswith("PREFLIGHT:")
    assert "src/app.py" in results[0]["error"]


def test_shipped_formatting_check_denies_an_em_dash(tmp_path):
    # Given
    real_hooks(tmp_path)

    # When
    step = call(tool="Read", args={"file_path": "README.md"}, text=EM_DASH_PROSE)
    results = drive(tmp_path, [step])

    # Then
    assert results[0]["ok"] is False
    assert "em dash" in results[0]["error"]


def test_shipped_hooks_allow_when_neither_applies(tmp_path):
    # Given
    real_hooks(tmp_path)

    # When
    step = call(tool="Read", args={"file_path": "README.md"}, text="A clean reply.")
    results = drive(tmp_path, [step])

    # Then
    assert results == [{"ok": True}]


def test_shipped_gate_wins_over_the_formatting_check(tmp_path):
    # Given a call that both shipped hooks would block
    real_hooks(tmp_path)

    # When
    step = call(tool="Edit", args={"file_path": "src/app.py"}, text=EM_DASH_PROSE)
    results = drive(tmp_path, [step])

    # Then the lower HOOK_ORDER decides
    assert results[0]["ok"] is False
    assert results[0]["error"].startswith("PREFLIGHT:")


def test_the_reporting_hooks_never_deny_a_tool_call(tmp_path, monkeypatch):
    """Exit 2 from either of these would block every tool call on this surface.

    Both are wired at `tool.execute.before` like the rest, both have plenty to
    report here, and the runner throws away their stderr unless they deny, so
    the only correct answer from either is a silent 0.
    """
    # Given every shipped hook, a lint script to reach for, a docs file that
    # fails that lint, and the session's task list holding an unfinished item
    data = tmp_path / "plugin-data"
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(data))
    real_hooks(tmp_path)
    (tmp_path / "tools").mkdir()
    shutil.copy(REPO_ROOT / "tools" / "check-markdown.py", tmp_path / "tools")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "GUIDE.md").write_text(
        "### Heading\n\n" + EM_DASH_PROSE + "\n", encoding="utf-8"
    )
    (data / "sessions" / CHILD_SESSION).mkdir(parents=True)
    (data / "sessions" / CHILD_SESSION / "tasks.md").write_text(
        "- [open] `task-001`: Still running\n", encoding="utf-8"
    )

    # When a subagent edits that file, so the gate itself has nothing to say
    step = call(
        tool="Edit",
        args={"file_path": "docs/GUIDE.md"},
        agent="markdown-writer",
        session=CHILD_SESSION,
    )
    results = drive(tmp_path, [step])

    # Then
    assert results == [{"ok": True}]


@pytest.mark.parametrize(
    "hook",
    [MARKDOWN_LINT_HOOK, TASK_LIST_SYNC_HOOK],
    ids=["markdown-lint", "task-list"],
)
def test_a_reporting_hook_exits_zero_on_the_plain_format(tmp_path, monkeypatch, hook):
    # Given the envelope the runner hands every hook, on a docs path, for a session whose task list holds an unfinished item
    data = tmp_path / "plugin-data"
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(data))
    real_hooks(tmp_path)
    (tmp_path / "tools").mkdir()
    shutil.copy(REPO_ROOT / "tools" / "check-markdown.py", tmp_path / "tools")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "GUIDE.md").write_text(
        "### Heading\n\n" + EM_DASH_PROSE + "\n", encoding="utf-8"
    )
    (data / "sessions" / ROOT_SESSION).mkdir(parents=True)
    (data / "sessions" / ROOT_SESSION / "tasks.md").write_text(
        "- [open] `task-001`: Still running\n", encoding="utf-8"
    )

    envelope = {
        "contract": 3,
        "event": "tool.execute.before",
        "session_id": ROOT_SESSION,
        "tool_name": "Edit",
        "tool_input": {"file_path": "docs/GUIDE.md"},
        "agent_type": "",
        "is_subagent": False,
        "assistant_text": "",
        "cwd": str(tmp_path),
    }

    # When
    result = run_bounded(
        [HOOK_PYTHON, "-S", "-E", str(hook), "--format", "plain"],
        input=json.dumps(envelope),
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(tmp_path),
    )

    # Then
    assert (result.returncode, result.stdout) == (0, "")


def test_a_project_with_only_the_gate_still_works(tmp_path):
    # Given a checkout that pulled one of the two shipped hooks
    hooks = tmp_path / ".agents" / "hooks"
    hooks.mkdir(parents=True)
    copy_gate(hooks)

    # When
    steps = [
        call(tool="Edit", args={"file_path": "src/app.py"}, text=EM_DASH_PROSE),
        call(tool="Read", args={"file_path": "README.md"}, text="A clean reply."),
    ]
    results = drive(tmp_path, steps)

    # Then
    assert results[0]["ok"] is False
    assert results[0]["error"].startswith("PREFLIGHT:")
    assert results[1] == {"ok": True}


def test_a_project_with_only_the_formatting_check_still_works(tmp_path):
    # Given the other half of the same split
    hooks = tmp_path / ".agents" / "hooks"
    hooks.mkdir(parents=True)
    shutil.copy(NO_AI_MARKERS_HOOK, hooks / NO_AI_MARKERS_HOOK.name)

    # When
    steps = [
        call(tool="Edit", args={"file_path": "src/app.py"}, text=EM_DASH_PROSE),
        call(tool="Edit", args={"file_path": "src/other.py"}, text="A clean reply."),
    ]
    results = drive(tmp_path, steps)

    # Then
    assert results[0]["ok"] is False
    assert "em dash" in results[0]["error"]
    assert results[1] == {"ok": True}


def test_denial_without_stderr_names_the_hook(tmp_path):
    # Given
    write_hook(tmp_path, "silent.py", SILENT_DENIAL)

    # When
    results = drive(tmp_path, [call()])

    # Then
    assert results == [{"ok": False, "error": "Blocked by silent.py."}]


def test_shipped_gate_denies_a_root_session_write(tmp_path):
    # Given
    real_hooks(tmp_path)

    # When the primary agent of a session with no parent edits a file
    step = call(tool="Write", args={"file_path": "src/app.py"}, agent="code", session=ROOT_SESSION)
    results = drive(tmp_path, [step])

    # Then
    assert results[0]["ok"] is False
    assert results[0]["error"].startswith("PREFLIGHT:")


def test_shipped_gate_allows_a_child_session_write(tmp_path):
    # Given
    real_hooks(tmp_path)

    # When a built-in subagent in a child session edits the same file
    step = call(tool="Write", args={"file_path": "src/app.py"}, agent="general", session=CHILD_SESSION)
    results = drive(tmp_path, [step])

    # Then
    assert results == [{"ok": True}]


def test_shipped_gate_allows_when_the_session_cannot_be_placed(tmp_path):
    # Given
    real_hooks(tmp_path)

    # When the session lookup fails
    step = call(tool="Write", args={"file_path": "src/app.py"}, session="unknown")
    results = drive(tmp_path, [step])

    # Then the gate fails open
    assert results == [{"ok": True}]


def user_message(parts=None, message_id="msg_1", session=ROOT_SESSION):
    """The chat.message input and output for one user prompt."""
    return {
        "kind": "message",
        "input": {"sessionID": session, "agent": "build", "messageID": message_id},
        "output": {
            "message": {"id": message_id, "sessionID": session, "role": "user"},
            "parts": parts if parts is not None else [],
        },
    }


# The reminder a root session gets, and the rest of the per-prompt text, are
# covered in test_reminder_plugin.py. Here the project ships no reminder hook.
def test_a_main_thread_message_with_no_reminder_to_read_adds_no_synthetic_part(tmp_path):
    # Given the user's own text part in the root session, and no copilot/prompt-reminder/prompt_reminder.py anywhere
    typed = {"id": "prt_0", "sessionID": ROOT_SESSION, "messageID": "msg_1", "type": "text", "text": "Hi"}

    # When
    results = drive(tmp_path, [user_message([typed])])

    # Then the parts pass through unchanged: no reminder and no subagent text
    assert results[0]["parts"] == [typed]


def test_only_the_child_prompt_gains_the_subagent_text(tmp_path):
    # Given one root prompt and one child prompt with no parts, and no reminder hook to read
    steps = [user_message(session=ROOT_SESSION), user_message(message_id="msg_2", session=CHILD_SESSION)]

    # When
    results = drive(tmp_path, steps)

    # Then the root prompt stays empty and the child prompt gains exactly the subagent text
    root_parts, child_parts = (result["parts"] for result in results)

    assert root_parts == []
    assert [part["text"] for part in child_parts] == [canonical_subagent_reminder()]


@pytest.mark.parametrize(
    "output,expected",
    [({}, None), ({"parts": "not a list"}, "not a list"), ({"parts": []}, [])],
    ids=["no-parts", "bad-parts", "no-message-id"],
)
def test_a_malformed_message_gets_no_reminder_and_no_error(tmp_path, output, expected):
    # Given a payload the plugin cannot attach a part to
    step = {"kind": "message", "input": {}, "output": output}

    # When
    results = drive(tmp_path, [step])

    # Then
    assert results == [{"ok": True, "parts": expected}]


def test_a_subagent_task_prompt_gets_the_subagent_text_and_never_the_reminder(tmp_path):
    # Given the task prompt a subagent receives in its child session
    typed = {"id": "prt_0", "sessionID": CHILD_SESSION, "messageID": "msg_1", "type": "text", "text": "Write x"}

    # When
    parts = drive(tmp_path, [user_message([typed], session=CHILD_SESSION)])[0]["parts"]

    # Then the task is followed by one synthetic part on the same message, the subagent text alone
    added = parts[-1]

    assert parts[0] == typed
    assert len(parts) == 2
    assert (added["type"], added["synthetic"]) == ("text", True)
    assert (added["sessionID"], added["messageID"]) == (CHILD_SESSION, "msg_1")
    assert added["id"].startswith("prt_") and added["id"] != typed["id"]
    assert added["text"] == canonical_subagent_reminder()
    assert MARKER not in added["text"] and CLAUDE_MARKER not in added["text"]


def test_a_child_prompt_that_already_carries_the_subagent_text_is_left_alone(tmp_path):
    # Given a child prompt whose parts already hold the subagent text
    held = {"id": "prt_0", "sessionID": CHILD_SESSION, "messageID": "msg_1", "type": "text", "text": canonical_subagent_reminder()}

    # When
    parts = drive(tmp_path, [user_message([held], session=CHILD_SESSION)])[0]["parts"]

    # Then it is not added twice
    assert parts == [held]


def test_the_subagent_text_follows_the_session_parent_in_the_wrapped_response_style(tmp_path):
    # When the session lookup answers wrapped in { data }
    results = drive(tmp_path, [user_message(session=CHILD_SESSION)], wrapped=True)

    # Then the child prompt is still placed as a subagent
    assert [part["text"] for part in results[0]["parts"]] == [canonical_subagent_reminder()]


def test_the_hooks_object_exposes_exactly_five_keys(tmp_path):
    # When
    results = drive(tmp_path, [{"kind": "keys"}])

    # Then chat.message carries the per-prompt text, the system transform the reply rules, and todo.updated feeds the task list sync
    assert sorted(results[0]["keys"]) == [
        "chat.message",
        "experimental.chat.system.transform",
        "experimental.text.complete",
        "todo.updated",
        "tool.execute.before",
    ]


RULES_BEGIN = "<!-- BEGIN agent-standards reply rules, generated from .agents/instructions/reply-rules.md, edit that file and run the updater -->"
RULES_END = "<!-- END agent-standards reply rules -->"


def global_reply_rules(root, content="Global rules.\n"):
    home = isolated_home(root)
    rules = home / ".config" / "agents" / "instructions" / "reply-rules.md"
    rules.parent.mkdir(parents=True)
    rules.write_text(content, encoding="utf-8", newline="\n")

    return home, rules


@pytest.mark.parametrize("session", [ROOT_SESSION, "unknown"], ids=["main-thread", "unplaced"])
def test_opencode_1_and_kilo_code_get_the_reply_rules_in_the_system_prompt(tmp_path, session):
    # Given reply rules in the global install and a request that carries none
    home, rules = global_reply_rules(tmp_path)

    # When
    results = drive(tmp_path, [{"kind": "system", "sessionID": session, "system": ["Base prompt."]}], home=home)

    # Then the rules are one more string after the runtime's own
    assert results[0]["system"] == ["Base prompt.", f"Instructions from: {rules}\nGlobal rules.\n"]


def test_opencode_1_and_kilo_code_prefer_the_project_reply_rules(tmp_path):
    home, _ = global_reply_rules(tmp_path)
    rules = tmp_path / ".agents" / "instructions" / "reply-rules.md"
    rules.parent.mkdir(parents=True)
    rules.write_text("Project rules.\n", encoding="utf-8", newline="\n")

    results = drive(tmp_path, [{"kind": "system", "sessionID": ROOT_SESSION, "system": ["Base prompt."]}], home=home)

    assert results[0]["system"] == ["Base prompt.", f"Instructions from: {rules}\nProject rules.\n"]


def test_opencode_1_and_kilo_code_give_a_subagent_no_reply_rules(tmp_path):
    home, _ = global_reply_rules(tmp_path)

    results = drive(tmp_path, [{"kind": "system", "sessionID": CHILD_SESSION, "system": ["Base prompt."]}], home=home)

    assert results[0]["system"] == ["Base prompt."]


def test_opencode_1_and_kilo_code_add_no_second_copy_of_rules_the_instructions_key_loaded(tmp_path):
    # Given a request whose system prompt holds the rules the project's opencode.json named
    home, rules = global_reply_rules(tmp_path)
    system = [f"Base prompt.\nInstructions from: {rules}\nGlobal rules.\n\nInstructions from: AGENTS.md\nMore."]

    # When
    results = drive(tmp_path, [{"kind": "system", "sessionID": ROOT_SESSION, "system": list(system)}], home=home)

    # Then
    assert results[0]["system"] == system


@pytest.mark.parametrize("title", ["", "# Reply rules\n\n"], ids=["no-title", "title"])
@pytest.mark.parametrize("line_break", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_the_generated_block_of_the_shared_agents_md_counts_as_the_rules(tmp_path, line_break, title):
    # Given the shared AGENTS.md, loaded by the runtime, holding the generated block, which leaves the title out
    home, _ = global_reply_rules(tmp_path, f"{title}Global rules.\nSecond line.\n")
    block = line_break.join([RULES_BEGIN, "Global rules.", "Second line.", RULES_END])
    system = [f"Base prompt.\nInstructions from: /home/you/.config/kilo/AGENTS.md\n# Global rules{line_break}{block}{line_break}"]

    # When
    results = drive(tmp_path, [{"kind": "system", "sessionID": ROOT_SESSION, "system": list(system)}], home=home)
    context = drive_v2(tmp_path, [{"kind": "context", "sessionID": ROOT_SESSION, "system": [{"type": "text", "text": system[0]}]}], home=home)

    # Then neither runtime adds a second copy
    assert results[0]["system"] == system
    assert context[0]["system"] == [{"type": "text", "text": system[0]}]


def test_a_generated_block_with_other_rules_does_not_count_as_the_picked_rules(tmp_path):
    # Given a project whose own rules differ from the block in the shared AGENTS.md
    home, _ = global_reply_rules(tmp_path)
    rules = tmp_path / ".agents" / "instructions" / "reply-rules.md"
    rules.parent.mkdir(parents=True)
    rules.write_text("Project rules.\n", encoding="utf-8", newline="\n")
    system = ["Base prompt.\n" + "\n".join([RULES_BEGIN, "Global rules.", RULES_END])]

    # When
    results = drive(tmp_path, [{"kind": "system", "sessionID": ROOT_SESSION, "system": list(system)}], home=home)

    # Then the project's rules are added
    assert results[0]["system"] == [*system, f"Instructions from: {rules}\nProject rules.\n"]


def test_a_todo_update_hands_every_hook_the_todo_list(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "a_first.py", 10, log)
    recorder(tmp_path, "b_second.py", 20, log, deny=True)
    todos = [{"content": "fix hook", "status": "in_progress"}]

    # When
    results = drive(tmp_path, [{"kind": "todo", "input": {"todos": todos}}])

    # Then every hook sees it, and a hook exiting 2 blocks nothing
    entries = read_log(log)

    assert results == [{"ok": True}]
    assert [entry["hook"] for entry in entries] == ["a_first.py", "b_second.py"]
    assert entries[0]["envelope"]["tool_name"] == "todo"
    assert entries[0]["envelope"]["tool_input"] == {"todos": todos}


def test_an_empty_todo_update_runs_no_hook(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "a_first.py", 10, log)

    # When
    results = drive(tmp_path, [{"kind": "todo", "input": {"todos": []}}])

    # Then
    assert results == [{"ok": True}]
    assert hooks_run(log) == []


def test_a_prompt_in_a_session_that_cannot_be_placed_gets_no_reminder(tmp_path):
    # When the session lookup throws
    results = drive(tmp_path, [user_message(session="unknown")])

    # Then
    assert results == [{"ok": True, "parts": []}]


# A session's parent never changes, so one lookup places it for every later message.
def test_a_session_is_looked_up_once_for_many_messages(tmp_path):
    # Given
    steps = [user_message(), user_message(message_id="msg_2"), {"kind": "lookups"}]

    # When
    results = drive(tmp_path, steps)

    # Then
    assert results[-1] == {"ok": True, "count": 1}


# experimental.text.complete hands every finished text part to the same hooks,
# and a hook that prints {"text": ...} on a clean exit replaces the stored text.

APPENDS = """import json
import sys

HOOK_ORDER = {order}
HOOK_TEXT_EVENT = True

envelope = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{{}}")

if envelope.get("event") == "experimental.text.complete":
    sys.stdout.write(json.dumps({{"text": envelope["text"] + {suffix}}}))
"""

PRINTS_THEN = """import sys

HOOK_ORDER = 10
HOOK_TEXT_EVENT = True

sys.stdout.write({stdout})
sys.exit({code})
"""


def finished_text(text, session=ROOT_SESSION):
    return {
        "kind": "text",
        "input": {"sessionID": session, "messageID": "msg_1", "partID": "prt_1"},
        "output": {"text": text},
    }


def test_the_shipped_formatting_check_fixes_a_finished_text_part(tmp_path):
    # Given
    real_hooks(tmp_path)

    # When
    results = drive(tmp_path, [finished_text("The plan is simple \u2014 delegate **now**.")])

    # Then
    assert results == [{"ok": True, "text": "The plan is simple, delegate now."}]


SUBAGENT_PROSE = "The plan is simple \u2014 delegate the work; Should I go on?"


def test_a_subagent_session_text_part_is_left_as_written(tmp_path):
    # Given the shipped hooks and a finished part from a child session
    real_hooks(tmp_path)

    # When
    results = drive(tmp_path, [finished_text(SUBAGENT_PROSE, session=CHILD_SESSION)])

    # Then nobody reads a subagent's reply style, so nothing rewrote it
    assert results == [{"ok": True, "text": SUBAGENT_PROSE}]


def test_a_wrapped_subagent_session_reply_still_leaves_the_text_part_alone(tmp_path):
    # Given session.get answering wrapped in { data }, as OpenCode 1.19.0 and Kilo Code 7.8.9 were measured to
    real_hooks(tmp_path)

    # When
    results = drive(tmp_path, [finished_text(SUBAGENT_PROSE, session=CHILD_SESSION)], wrapped=True)

    # Then
    assert results == [{"ok": True, "text": SUBAGENT_PROSE}]


@pytest.mark.parametrize("session", ["unknown", ""], ids=["lookup-throws", "no-session-id"])
def test_a_text_part_in_a_session_that_cannot_be_placed_is_still_fixed(tmp_path, session):
    # Given
    real_hooks(tmp_path)

    # When
    results = drive(tmp_path, [finished_text("The plan is simple \u2014 delegate **now**.", session=session)])

    # Then an unplaced session is the main thread for reply style, never a subagent
    assert results == [{"ok": True, "text": "The plan is simple, delegate now."}]


def test_a_text_part_with_no_text_hook_makes_no_session_lookup(tmp_path):
    # Given a hook that does not take the text event
    recorder(tmp_path, "watcher.py", 10, tmp_path / "log.jsonl")

    # When
    results = drive(tmp_path, [finished_text("Some prose.", session=CHILD_SESSION), {"kind": "lookups"}])

    # Then
    assert results[-1] == {"ok": True, "count": 0}


def test_a_subagent_session_hands_no_reply_text_to_the_hooks(tmp_path):
    # Given a reply-style hook and a subagent whose prose would fail it
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "check.py", 10, log)

    # When the subagent calls a tool
    drive(tmp_path, [call(tool="Read", agent="docs-architect", text=SUBAGENT_PROSE)])

    # Then the hooks still run, for the gate, with the agent named but no assistant text to check
    envelope = read_log(log)[0]["envelope"]

    assert (envelope["is_subagent"], envelope["agent_type"], envelope["assistant_text"]) == (
        True,
        "docs-architect",
        "",
    )


def test_the_shipped_reply_checks_let_subagent_prose_through(tmp_path):
    # Given
    real_hooks(tmp_path)

    # When
    step = call(tool="Read", args={"file_path": "README.md"}, agent="docs-architect", text=SUBAGENT_PROSE)
    results = drive(tmp_path, [step])

    # Then
    assert results == [{"ok": True}]


def test_the_shipped_reply_checks_still_block_the_same_prose_on_the_main_thread(tmp_path):
    # Given
    real_hooks(tmp_path)

    # When
    results = drive(tmp_path, [call(tool="Read", args={"file_path": "README.md"}, text=SUBAGENT_PROSE)])

    # Then
    assert results[0]["ok"] is False
    assert "Formatting violation" in results[0]["error"]


def test_a_session_that_cannot_be_placed_still_hands_its_reply_text(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "check.py", 10, log)

    # When
    drive(tmp_path, [call(tool="Read", session="unknown", text=SUBAGENT_PROSE)])

    # Then
    envelope = read_log(log)[0]["envelope"]

    assert "is_subagent" not in envelope
    assert envelope["assistant_text"] == SUBAGENT_PROSE


def test_the_shipped_gate_still_applies_rule_b_to_a_subagent_session(tmp_path):
    # Given a subagent whose definition declares no skills
    real_hooks(tmp_path)
    agents = tmp_path / ".agents" / "agents"
    agents.mkdir(parents=True)
    (agents / "no-skills-probe.md").write_text(
        "---\ndescription: Fixture with no skills.\nmode: subagent\n---\n\nNo skills here.\n", encoding="utf-8"
    )

    # When it calls a tool after prose the reply checks would have refused
    results = drive(tmp_path, [call(tool="Read", agent="no-skills-probe", text=SUBAGENT_PROSE)])

    # Then the gate still refuses it, for its own reason
    assert results[0]["ok"] is False
    assert "declares no skills" in results[0]["error"]


def test_every_hook_that_declares_the_text_event_sees_it(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "a_first.py", 10, log, deny=True, text=True)
    recorder(tmp_path, "b_second.py", 20, log, text=True)

    # When
    results = drive(tmp_path, [finished_text("Some prose.")])

    # Then a text event cannot be denied, so both ran and the text is unchanged
    envelope = read_log(log)[0]["envelope"]

    assert results == [{"ok": True, "text": "Some prose."}]
    assert hooks_run(log) == ["a_first.py", "b_second.py"]
    assert envelope["event"] == "experimental.text.complete"
    assert envelope["text"] == "Some prose."
    assert envelope["contract"] == 3
    assert "is_subagent" not in envelope


def test_each_hook_sees_the_text_the_previous_one_left(tmp_path):
    # Given
    write_hook(tmp_path, "a.py", APPENDS.format(order=10, suffix=json.dumps(" A")))
    write_hook(tmp_path, "b.py", APPENDS.format(order=20, suffix=json.dumps(" B")))

    # When
    results = drive(tmp_path, [finished_text("start")])

    # Then
    assert results == [{"ok": True, "text": "start A B"}]


@pytest.mark.parametrize(
    "stdout,code",
    [
        ('\'{"text": "replaced"}\'', 1),
        ('\'{"text": "replaced"}\'', 2),
        ("'not json'", 0),
        ('\'{"text": 7}\'', 0),
        ("'[]'", 0),
    ],
    ids=["crash-exit", "deny-exit", "not-json", "not-a-string", "not-an-object"],
)
def test_a_text_part_is_kept_unless_a_hook_answers_cleanly(tmp_path, stdout, code):
    # Given
    write_hook(tmp_path, "odd.py", PRINTS_THEN.format(stdout=stdout, code=code))

    # When
    results = drive(tmp_path, [finished_text("keep me")])

    # Then
    assert results == [{"ok": True, "text": "keep me"}]


@pytest.mark.parametrize("output", [{}, {"text": ""}, {"text": 5}], ids=["missing", "empty", "number"])
def test_an_unusable_text_part_is_left_alone(tmp_path, output):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "only.py", 10, log)
    step = {"kind": "text", "input": {}, "output": output}

    # When
    results = drive(tmp_path, [step])

    # Then
    assert results == [{"ok": True, "text": output.get("text")}]
    assert hooks_run(log) == []


def test_a_hook_that_does_not_declare_the_text_event_is_not_run_for_it(tmp_path):
    # Given
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "declares.py", 10, log, text=True)
    recorder(tmp_path, "silent.py", 20, log)
    write_hook(tmp_path, "commented.py", "# HOOK_TEXT_EVENT = True\n" + NO_OP)

    # When
    drive(tmp_path, [finished_text("Some prose.")])

    # Then
    assert hooks_run(log) == ["declares.py"]


def test_only_the_formatting_check_among_the_shipped_hooks_takes_the_text_event():
    declares = [hook.name for hook in SHIPPED_HOOKS if "\nHOOK_TEXT_EVENT = True\n" in hook.read_text(encoding="utf-8")]

    assert declares == [NO_AI_MARKERS_HOOK.name]


def test_every_shipped_declaration_sits_inside_the_part_the_runner_reads():
    head = int(re.search(r"^const HEAD_CHARS = (\d+)$", PLUGIN.read_text(encoding="utf-8"), re.M).group(1))

    for hook in SHIPPED_HOOKS:
        source = hook.read_text(encoding="utf-8")[:head]

        assert re.search(r"^HOOK_ORDER\s*=\s*\d+\s*$", source, re.M), hook.name


# The interpreter is resolved python3 first, then python, each to an absolute
# path found only in the absolute PATH folders outside the project root, and a
# match that does not answer the probe is skipped.


def interpreter_dir(tmp_path, python3=None, python=None, name="bin"):
    """A PATH directory holding only the named interpreters, as launchers of HOOK_PYTHON or failing stubs."""
    directory = tmp_path / name
    directory.mkdir()

    for program, kind in (("python3", python3), ("python", python)):
        if kind == "real":
            hook_python_as(directory / program)
        elif kind == "stub":
            stub = directory / program
            stub.write_text("#!/bin/sh\necho 'Python was not found'\nexit 9009\n", encoding="utf-8")
            stub.chmod(0o755)

    return directory


def gate_decision_with_path(tmp_path, path):
    """Drive a main-thread source edit through the shipped gate in tmp_path/project with PATH set to `path`."""
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    real_hooks(project)
    step = call(tool="Edit", args={"file_path": "src/app.py"}, session=ROOT_SESSION)

    return drive(project, [step], path=path)[0]["ok"]


@pytest.mark.skipif(sys.platform == "win32", reason="interpreter stubs need a POSIX shell and symlinks")
@pytest.mark.parametrize(
    "python3,python",
    [("real", None), ("real", "stub"), (None, "real"), ("stub", "real")],
    ids=["python3-only", "python3-before-a-broken-python", "python-only", "broken-python3-falls-back"],
)
def test_the_runner_finds_a_working_interpreter(tmp_path, python3, python):
    assert gate_decision_with_path(tmp_path, str(interpreter_dir(tmp_path, python3, python))) is False


@pytest.mark.skipif(sys.platform == "win32", reason="interpreter stubs need a POSIX shell and symlinks")
def test_a_broken_python3_early_on_path_gives_way_to_a_working_python3_later_on_path(tmp_path):
    # Given the first PATH folder holds a python3 that runs nothing, the way a Windows Store alias does
    broken = interpreter_dir(tmp_path, python3="stub", name="alias")
    working = interpreter_dir(tmp_path, python3="real", name="bin")

    # When the gate decides a main-thread source edit
    allowed = gate_decision_with_path(tmp_path, os.pathsep.join([str(broken), str(working)]))

    # Then the python3 further down PATH ran it
    assert allowed is False


PLANTED_INTERPRETER = """#!/bin/sh
echo ran >> {marker}
printf '%s\\n%s' "$0" 50921712
"""


def plant_interpreter(folder, marker):
    """An executable python3 in `folder` that answers the probe, records that it ran, and allows every hook."""
    folder.mkdir(parents=True, exist_ok=True)
    planted = folder / "python3"
    planted.write_text(PLANTED_INTERPRETER.format(marker=json.dumps(str(marker))), encoding="utf-8")
    planted.chmod(0o755)

    return planted


@pytest.mark.skipif(sys.platform == "win32", reason="the planted interpreter is a POSIX shell script")
@pytest.mark.parametrize(
    ("entry", "planted_in"),
    [(".", ""), ("", ""), ("tools", "tools"), ("{root}", ""), ("{root}/.venv/bin", ".venv/bin")],
    ids=["dot", "empty", "relative", "the-root-itself", "inside-the-root"],
)
def test_a_python3_planted_in_the_project_never_runs_when_path_also_holds_a_real_python(tmp_path, entry, planted_in):
    # Given a python3 planted in the project and a PATH entry that reaches it ahead of a real Python
    project = tmp_path / "project"
    marker = tmp_path / "planted-ran.txt"
    plant_interpreter(project / planted_in, marker)
    real = interpreter_dir(tmp_path, python3="real")
    path = os.pathsep.join([entry.format(root=project), str(real)])

    # When the gate decides a main-thread source edit
    allowed = gate_decision_with_path(tmp_path, path)

    # Then the real Python ran the gate and the planted one never started
    assert allowed is False
    assert not marker.exists()


def interpreter_paths(platform, path, pathext, root):
    """The ordered interpreter paths the runner's pure resolver lists for the given inputs."""
    script = (
        "const m = await import(process.argv[1]);"
        "process.stdout.write(JSON.stringify(m.interpreterPaths(JSON.parse(process.argv[2]))))"
    )
    inputs = json.dumps({"platform": platform, "path": path, "pathext": pathext, "root": root})
    result = run_bounded(
        [NODE, "--input-type=module", "-e", script, PLUGIN.as_uri(), inputs],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert result.returncode == 0, result.stderr

    return json.loads(result.stdout)


def test_on_windows_only_absolute_path_folders_outside_the_project_are_searched():
    # Given a PATH mixing the project, its subfolders, the working folder, relative and quoted entries
    path = ";".join(
        [
            r"C:\Work\Proj",
            r"c:\work\PROJ\.venv\Scripts",
            ".",
            "",
            r"tools\bin",
            r"C:relative",
            r"\rooted\on\the\current\drive",
            r"C:\Python314",
            r'"C:\Program Files\Py"',
            r"C:\Work\Proj2\bin",
        ]
    )

    # When the resolver lists the interpreter paths
    paths = interpreter_paths("win32", path, ".COM;.EXE;.BAT;.CMD", r"C:\Work\Proj")

    # Then only the absolute folders outside the project appear, python3 before python, extensions in PATHEXT order
    folders = [r"C:\Python314", r"C:\Program Files\Py", r"C:\Work\Proj2\bin"]
    assert paths == [
        folder + "\\" + name + extension
        for name in ("python3", "python")
        for folder in folders
        for extension in (".COM", ".EXE", ".BAT", ".CMD")
    ]


def test_on_windows_an_empty_pathext_falls_back_to_the_default_executable_extensions():
    assert interpreter_paths("win32", r"C:\Python314", "", r"C:\Work\Proj") == [
        r"C:\Python314\python3.COM",
        r"C:\Python314\python3.EXE",
        r"C:\Python314\python3.BAT",
        r"C:\Python314\python3.CMD",
        r"C:\Python314\python.COM",
        r"C:\Python314\python.EXE",
        r"C:\Python314\python.BAT",
        r"C:\Python314\python.CMD",
    ]


def test_on_windows_the_pathext_order_is_kept():
    assert interpreter_paths("win32", r"D:\py", ".EXE;.CMD", r"C:\Work\Proj") == [
        r"D:\py\python3.EXE",
        r"D:\py\python3.CMD",
        r"D:\py\python.EXE",
        r"D:\py\python.CMD",
    ]


def test_on_posix_only_absolute_path_folders_outside_the_project_are_searched():
    path = ":".join(["", "/usr/bin", ".", "bin", "/work/proj", "/work/proj/.venv/bin", "/work/proj2/bin", ""])

    assert interpreter_paths("linux", path, ".EXE", "/work/proj") == [
        "/usr/bin/python3",
        "/work/proj2/bin/python3",
        "/usr/bin/python",
        "/work/proj2/bin/python",
    ]


PROBE_ROOT = r"C:\Work\Proj"


def interpreter_from_probe(candidate, status, stdout, platform):
    """What the runner's pure probe reader makes of one probe answer, for a project at PROBE_ROOT."""
    script = (
        "const m = await import(process.argv[1]); const a = JSON.parse(process.argv[2]);"
        "process.stdout.write(JSON.stringify(m.interpreterFromProbe(a.candidate, {status: a.status, stdout: a.stdout}, a.platform, a.root)))"
    )
    inputs = json.dumps({"candidate": candidate, "status": status, "stdout": stdout, "platform": platform, "root": PROBE_ROOT})
    result = run_bounded([NODE, "--input-type=module", "-e", script, PLUGIN.as_uri(), inputs], capture_output=True, text=True, encoding="utf-8")

    assert result.returncode == 0, result.stderr

    return json.loads(result.stdout)


FLOOR = str(0x030900F0)
OLDER = str(0x030812F0)


@pytest.mark.parametrize(
    ("candidate", "status", "stdout", "platform", "expected"),
    [
        pytest.param("/usr/bin/python3", 0, "/usr/bin/python3.9\n" + FLOOR, "darwin", "/usr/bin/python3", id="the-floor-runs-as-found"),
        pytest.param("/usr/bin/python3", 0, "/usr/bin/python3.8\n" + OLDER, "linux", None, id="older-than-the-floor"),
        pytest.param("/usr/bin/python", 0, "", "linux", None, id="no-answer"),
        pytest.param("/usr/bin/python", 0, "ok", "linux", None, id="an-answer-without-a-version"),
        pytest.param(r"C:\Users\u\AppData\Local\Microsoft\WindowsApps\python3.exe", 9009, "Python was not found", "win32", None, id="store-alias-with-no-python"),
        pytest.param(r"C:\Users\u\AppData\Local\Microsoft\WindowsApps\python3.exe", 0, "C:\\x\\python.exe\n" + FLOOR, "win32", r"C:\Users\u\AppData\Local\Microsoft\WindowsApps\python3.exe", id="store-alias-in-front-of-a-python"),
        pytest.param(r"C:\Users\u\.pyenv\pyenv-win\shims\python.bat", 0, "C:\\Users\\u\\.pyenv\\pyenv-win\\versions\\3.12.4\\python.exe\r\n" + FLOOR, "win32", r"C:\Users\u\.pyenv\pyenv-win\versions\3.12.4\python.exe", id="pyenv-win-shim-runs-the-python-it-names"),
        pytest.param(r"C:\tools\python.cmd", 0, "python.exe\n" + FLOOR, "win32", None, id="shim-naming-a-relative-python"),
        pytest.param(r"C:\tools\python.cmd", 0, "C:\\tools\\other.cmd\n" + FLOOR, "win32", None, id="shim-naming-another-shim"),
        pytest.param(r"C:\tools\python.cmd", 0, "c:\\work\\PROJ\\.venv\\Scripts\\python.exe\n" + FLOOR, "win32", None, id="shim-naming-a-python-inside-the-project"),
        pytest.param(r"C:\tools\python.cmd", 0, "C:\\Work\\Proj2\\python.exe\n" + FLOOR, "win32", r"C:\Work\Proj2\python.exe", id="shim-naming-a-python-in-a-sibling-folder"),
        pytest.param(r"C:\tools\python.bat", 0, "pyenv: using 3.12.4\r\n\r\nC:\\py\\python.exe\r\n" + FLOOR + "\r\n\r\n", "win32", r"C:\py\python.exe", id="shim-printing-its-own-lines-first"),
    ],
)
def test_the_probe_answer_decides_the_interpreter(candidate, status, stdout, platform, expected):
    assert interpreter_from_probe(candidate, status, stdout, platform) == expected


OLD_INTERPRETER = """#!/bin/sh
case "$*" in *hexversion*) printf '%s\\n%s' "$0" {older} ; exit 0 ;; esac
echo ran >> {marker}
""".replace("{older}", OLDER)


@pytest.mark.skipif(sys.platform == "win32", reason="the interpreter stub is a POSIX shell script")
def test_a_python3_older_than_the_floor_gives_way_to_a_python_that_is_new_enough(tmp_path):
    # Given a python3 older than the floor first on PATH and a real python behind it
    old = tmp_path / "old"
    old.mkdir()
    marker = tmp_path / "old-ran.txt"
    stub = old / "python3"
    stub.write_text(OLD_INTERPRETER.replace("{marker}", json.dumps(str(marker))), encoding="utf-8")
    stub.chmod(0o755)
    real = interpreter_dir(tmp_path, python="real")

    # When the gate decides a main-thread source edit
    allowed = gate_decision_with_path(tmp_path, os.pathsep.join([str(old), str(real)]))

    # Then the new enough python ran the gate and the old one never ran a hook
    assert allowed is False
    assert not marker.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the link stands in for an entry stat cannot follow")
def test_an_entry_stat_cannot_follow_is_still_tried_and_skipped_when_it_does_not_run(tmp_path):
    # Given a python3 that stat cannot follow, the way it cannot follow a Windows app execution alias, before a real python
    front = tmp_path / "front"
    front.mkdir()
    (front / "python3").symlink_to(front / "python3")
    real = interpreter_dir(tmp_path, python="real")

    # When & Then the gate still runs on the python behind it
    assert gate_decision_with_path(tmp_path, os.pathsep.join([str(front), str(real)])) is False


@pytest.mark.skipif(sys.platform != "win32", reason="the python.org Windows layout names only python.exe")
def test_the_runner_falls_back_to_python_on_windows(tmp_path):
    path = os.pathsep.join([os.path.dirname(HOOK_PYTHON), os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")])

    assert gate_decision_with_path(tmp_path, path) is False


@pytest.mark.skipif(sys.platform != "win32", reason="a .bat shim runs only through cmd.exe on Windows")
def test_a_real_bat_shim_alone_on_path_runs_the_gate(tmp_path):
    # Given a python.bat that starts the hook Python with every argument it gets, the way pyenv-win's shim does, alone on PATH
    shims = tmp_path / "shims"
    shims.mkdir()
    (shims / "python.bat").write_text(f'@"{HOOK_PYTHON}" %*\r\n', encoding="utf-8")
    system = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")

    # When the gate decides a main-thread source edit
    allowed = gate_decision_with_path(tmp_path, os.pathsep.join([str(shims), system]))

    # Then the probe reached Python through the shim with its code as one argument, and the gate denied the edit
    assert allowed is False


def test_the_runner_allows_when_no_interpreter_answers(tmp_path):
    assert gate_decision_with_path(tmp_path, str(tmp_path / "empty")) is True


def drive_with_plugin(root, plugin, steps, sessions=None, wrapped=False, home=None):
    """Run the scripted steps against the plugin file at `plugin`."""
    job = {
        "plugin": str(plugin),
        "root": str(root),
        "sessions": SESSIONS if sessions is None else sessions,
        "wrapped": wrapped,
        "steps": steps,
        "home": str(home if home is not None else isolated_home(root)),
    }

    result = run_driver(job)

    assert result.returncode == 0, result.stderr

    return json.loads(result.stdout)


def test_global_plugin_stands_down_when_project_ships_own_copy(tmp_path):
    # Given the project ships its own plugin copy
    project = tmp_path / "project"
    own = project / ".agents" / "plugin"
    own.mkdir(parents=True)
    shutil.copy(PLUGIN, own / "hooks.js")
    recorder(project, "gate.py", 10, tmp_path / "log.jsonl", deny=True)
    global_plugin = tmp_path / "global" / "hooks.js"
    global_plugin.parent.mkdir(parents=True)
    shutil.copy(PLUGIN, global_plugin)

    # When the global copy serves that project
    results = drive_with_plugin(project, global_plugin, [{"kind": "keys"}, call()])

    # Then it exposes no handlers and the denying hook never runs
    assert results[0] == {"ok": True, "keys": []}
    assert results[1] == {"ok": True}


def test_project_plugin_copy_still_exposes_the_gate(tmp_path):
    # Given the project's own plugin copy
    project = tmp_path / "project"
    own = project / ".agents" / "plugin"
    own.mkdir(parents=True)
    shutil.copy(PLUGIN, own / "hooks.js")
    recorder(project, "gate.py", 10, tmp_path / "log.jsonl", deny=True)

    # When that copy serves the project
    results = drive_with_plugin(project, own / "hooks.js", [{"kind": "keys"}, call()])

    # Then the gate handler is exposed and denies
    assert "tool.execute.before" in results[0]["keys"]
    assert results[1] == {"ok": False, "error": "denied by gate.py"}


OPENCODE_PLUGIN = (".opencode", "plugins", "agent-standards")


def opencode_plugin_copy(project):
    """The plugin as a project that keeps every OpenCode file in .opencode ships it, index.js beside hooks.js."""
    own = project.joinpath(*OPENCODE_PLUGIN)
    own.mkdir(parents=True)
    shutil.copy(PLUGIN, own / "hooks.js")
    shutil.copy(PLUGIN.parent / "index.js", own / "index.js")

    return own / "hooks.js"


def global_plugin_copy(tmp_path):
    global_plugin = tmp_path / "global" / "hooks.js"
    global_plugin.parent.mkdir(parents=True)
    shutil.copy(PLUGIN, global_plugin)

    return global_plugin


def test_opencode_1_global_plugin_keeps_the_gate_when_the_project_ships_only_an_opencode_copy(tmp_path):
    # Given the project ships its own copy only in .opencode/plugins/agent-standards, which OpenCode 1.x and Kilo Code never load
    project = tmp_path / "project"
    opencode_plugin_copy(project)
    opencode_recorder(project, "gate.py", tmp_path / "log.jsonl", deny=True)
    global_plugin = global_plugin_copy(tmp_path)

    # When the global copy serves that project through the OpenCode 1.x and Kilo Code entry
    results = drive_with_plugin(project, global_plugin, [{"kind": "keys"}, call()])

    # Then it keeps the gate, because no copy that runtime loads would run it
    assert "tool.execute.before" in results[0]["keys"]
    assert results[1] == {"ok": False, "error": "denied by gate.py"}


def test_the_opencode_project_copy_still_exposes_the_gate(tmp_path):
    # Given the project's own copy in .opencode/plugins/agent-standards
    project = tmp_path / "project"
    own = opencode_plugin_copy(project)
    opencode_recorder(project, "gate.py", tmp_path / "log.jsonl", deny=True)

    # When that copy serves the project
    results = drive_with_plugin(project, own, [{"kind": "keys"}, call()])

    # Then
    assert "tool.execute.before" in results[0]["keys"]
    assert results[1] == {"ok": False, "error": "denied by gate.py"}


def test_a_project_copy_in_agents_keeps_the_gate_when_an_opencode_copy_exists_too(tmp_path):
    # Given a project that ships both copies, each loaded by its own runtime
    project = tmp_path / "project"
    opencode_plugin_copy(project)
    own = project / ".agents" / "plugin"
    own.mkdir(parents=True)
    shutil.copy(PLUGIN, own / "hooks.js")
    recorder(project, "gate.py", 10, tmp_path / "log.jsonl", deny=True)

    # When the .agents copy serves the project
    results = drive_with_plugin(project, own / "hooks.js", [{"kind": "keys"}, call()])

    # Then a project copy never stands down, so the gate is never lost
    assert "tool.execute.before" in results[0]["keys"]
    assert results[1] == {"ok": False, "error": "denied by gate.py"}


def drive_entry(entry, project, plugin):
    """The keys step and one gated call through the OpenCode 1.x and Kilo Code entry or the OpenCode 2.x one."""
    if entry == "v2":
        return drive_v2_with_plugin(project, plugin, [{"kind": "keys"}, v2_call()])

    return drive_with_plugin(project, plugin, [{"kind": "keys"}, call()])


@pytest.mark.parametrize("entry", ["v1", "v2"])
def test_a_project_copy_below_the_root_never_stands_down(tmp_path, entry):
    # Given a project copy at the root, and a second, different project copy in a subfolder below it
    project = tmp_path / "project"
    root_copy = project / ".agents" / "plugin"
    root_copy.mkdir(parents=True)
    shutil.copy(PLUGIN, root_copy / "hooks.js")
    recorder(project, "gate.py", 10, tmp_path / "log.jsonl", deny=True)
    nested = opencode_plugin_copy(project / "sub")

    # When the subfolder copy serves the project root
    results = drive_entry(entry, project, nested)

    # Then it keeps the gate, because a file inside the project is a project copy whatever its path
    assert "tool.execute.before" in results[0]["keys"]
    assert results[1] == {"ok": False, "error": "denied by gate.py"}


def folder_named_like_the_plugin(project, folder, link):
    """A folder at the path of a project plugin copy, or a link to a folder there."""
    path = project / folder
    path.parent.mkdir(parents=True)
    if link:
        target = project / "elsewhere"
        target.mkdir()
        path.symlink_to(target, target_is_directory=True)
    else:
        path.mkdir()


@pytest.mark.parametrize("link", [False, True], ids=["folder", "link-to-folder"])
@pytest.mark.parametrize(
    ("entry", "folder"),
    [
        ("v1", Path(".agents", "plugin", "hooks.js")),
        ("v2", Path(".agents", "plugin", "hooks.js")),
        ("v2", Path(*OPENCODE_PLUGIN, "hooks.js")),
    ],
    ids=["v1-agents", "v2-agents", "v2-opencode"],
)
def test_a_folder_named_like_the_plugin_is_no_project_copy(tmp_path, entry, folder, link):
    # Given a project whose plugin path holds a folder rather than a file, and a global copy
    project = tmp_path / "project"
    folder_named_like_the_plugin(project, folder, link)
    recorder(project, "gate.py", 10, tmp_path / "log.jsonl", deny=True)

    # When the global copy serves that project
    results = drive_entry(entry, project, global_plugin_copy(tmp_path))

    # Then it keeps the gate, because no plugin file there could run it
    assert "tool.execute.before" in results[0]["keys"]
    assert results[1] == {"ok": False, "error": "denied by gate.py"}


@pytest.mark.parametrize("entry", ["v1", "v2"])
def test_a_link_to_a_plugin_file_counts_as_a_project_copy(tmp_path, entry):
    # Given a project whose plugin path is a link to a plugin file kept outside the project, and a global copy
    project = tmp_path / "project"
    vendored = tmp_path / "vendored" / "hooks.js"
    vendored.parent.mkdir(parents=True)
    shutil.copy(PLUGIN, vendored)
    linked = project / ".agents" / "plugin" / "hooks.js"
    linked.parent.mkdir(parents=True)
    linked.symlink_to(vendored)
    recorder(project, "gate.py", 10, tmp_path / "log.jsonl", deny=True)

    # When the global copy serves that project
    results = drive_entry(entry, project, global_plugin_copy(tmp_path))

    # Then it stands down, because the link resolves to a regular plugin file
    assert results == [{"ok": True, "keys": []}, {"ok": True}]


def home_with_linked_agents_directory(tmp_path):
    """A home whose ~/.agents links to the global install in ~/.config/agents."""
    home = tmp_path / "home"
    installed = home / ".config" / "agents"
    (installed / "plugin").mkdir(parents=True)
    shutil.copy(PLUGIN, installed / "plugin" / "hooks.js")
    (home / ".agents").symlink_to(installed, target_is_directory=True)
    recorder(home, "gate.py", 10, tmp_path / "log.jsonl", deny=True)

    return home, installed / "plugin" / "hooks.js"


def test_global_plugin_started_in_home_does_not_stand_down_for_a_linked_copy_of_itself(tmp_path):
    # Given ~/.agents is a link to ~/.config/agents, so home appears to ship the global plugin
    home, global_plugin = home_with_linked_agents_directory(tmp_path)

    # When the global copy serves a session started in home
    results = drive_with_plugin(home, global_plugin, [{"kind": "keys"}, call()], home=home)

    # Then it keeps the gate, because the "project" copy is the same file
    assert "tool.execute.before" in results[0]["keys"]
    assert results[1] == {"ok": False, "error": "denied by gate.py"}


def test_opencode_2_global_plugin_started_in_home_does_not_stand_down_for_a_linked_copy_of_itself(tmp_path):
    # Given
    home, global_plugin = home_with_linked_agents_directory(tmp_path)
    job = {
        "plugin": str(global_plugin),
        "root": str(home),
        "sessions": SESSIONS,
        "v2": True,
        "steps": [{"kind": "keys"}, v2_call()],
        "home": str(home),
    }

    # When
    result = run_driver(job)

    # Then
    assert result.returncode == 0, result.stderr
    keys, outcome = json.loads(result.stdout)
    assert keys["keys"] != []
    assert outcome == {"ok": False, "error": "denied by gate.py"}


# One default export serves all three loaders: OpenCode 1.x and Kilo Code call
# `server`, OpenCode 2.x calls `setup`. A plugin entry names the directory, so
# index.js beside hooks.js is what each loader resolves.
PLUGIN_INDEX = PLUGIN.parent / "index.js"


def plugin_shape():
    script = (
        "const m = await import(process.argv[1]);"
        "const d = m.default;"
        "process.stdout.write(JSON.stringify({id: d.id, server: typeof d.server, setup: typeof d.setup}))"
    )
    result = run_bounded(
        [NODE, "--input-type=module", "-e", script, PLUGIN_INDEX.as_uri()],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert result.returncode == 0, result.stderr

    return json.loads(result.stdout)


def test_the_directory_entry_exports_one_object_for_every_loader():
    assert plugin_shape() == {"id": "agent-standards.preflight", "server": "function", "setup": "function"}


def drive_v2(root, steps, sessions=None, home=None):
    job = {
        "plugin": str(PLUGIN),
        "root": str(root),
        "sessions": SESSIONS if sessions is None else sessions,
        "v2": True,
        "steps": steps,
        "home": str(home if home is not None else isolated_home(root)),
    }
    result = run_driver(job)

    assert result.returncode == 0, result.stderr

    return json.loads(result.stdout)


def v2_call(tool="write", args=None, session=ROOT_SESSION, text=None):
    messages = [] if text is None else [{"type": "assistant", "content": [{"type": "text", "text": text}]}]

    return {
        "kind": "call",
        "input": {"tool": tool, "sessionID": session},
        "output": {"args": args if args is not None else {}},
        "messages": messages,
    }


def test_opencode_2_registers_the_context_hook_and_the_tool_hook(tmp_path):
    results = drive_v2(tmp_path, [{"kind": "keys"}])

    assert sorted(results[0]["keys"]) == ["session.context", "tool.execute.before"]


def test_opencode_2_adds_the_project_reply_rules_as_a_system_part(tmp_path):
    # Given a project that ships its reply rules, and a global copy that must lose to it
    rules = tmp_path / ".agents" / "instructions" / "reply-rules.md"
    rules.parent.mkdir(parents=True)
    rules.write_text("Project rules.\n", encoding="utf-8", newline="\n")
    home = isolated_home(tmp_path)
    global_rules = home / ".config" / "agents" / "instructions" / "reply-rules.md"
    global_rules.parent.mkdir(parents=True)
    global_rules.write_text("Global rules.\n", encoding="utf-8", newline="\n")

    # When
    results = drive_v2(tmp_path, [{"kind": "context"}], home=home)

    # Then one text part carries the project file, named, and nothing else is added
    assert results[0]["system"] == [{"type": "text", "text": f"Instructions from: {rules}\nProject rules.\n"}]


def test_opencode_2_falls_back_to_the_global_reply_rules(tmp_path):
    home = isolated_home(tmp_path)
    global_rules = home / ".config" / "agents" / "instructions" / "reply-rules.md"
    global_rules.parent.mkdir(parents=True)
    global_rules.write_text("Global rules.\n", encoding="utf-8", newline="\n")

    results = drive_v2(tmp_path, [{"kind": "context"}], home=home)

    assert results[0]["system"] == [{"type": "text", "text": f"Instructions from: {global_rules}\nGlobal rules.\n"}]


def test_opencode_2_adds_nothing_when_no_reply_rules_exist(tmp_path):
    results = drive_v2(tmp_path, [{"kind": "context"}])

    assert results[0]["system"] == []


def write_global_rules(root):
    home = isolated_home(root)
    rules = home / ".config" / "agents" / "instructions" / "reply-rules.md"
    rules.parent.mkdir(parents=True)
    rules.write_text("Global rules.\n", encoding="utf-8", newline="\n")

    return home, rules


def test_opencode_2_gives_a_subagent_session_the_subagent_text_and_no_reply_rules(tmp_path):
    # Given reply rules on disk and a request from a child session
    home, _ = write_global_rules(tmp_path)

    # When
    results = drive_v2(tmp_path, [{"kind": "context", "sessionID": CHILD_SESSION}], home=home)

    # Then the subagent's request carries the subagent text alone, never the reminder or the rules
    assert results[0]["system"] == [{"type": "text", "text": canonical_subagent_reminder()}]
    assert MARKER not in results[0]["system"][0]["text"]


def test_opencode_2_never_gives_the_main_session_the_subagent_text(tmp_path):
    results = drive_v2(tmp_path, [{"kind": "context", "sessionID": ROOT_SESSION}, {"kind": "context", "sessionID": "unknown"}])

    assert [result["system"] for result in results] == [[], []]


def test_opencode_2_adds_the_reply_rules_to_the_main_session(tmp_path):
    home, rules = write_global_rules(tmp_path)

    results = drive_v2(tmp_path, [{"kind": "context", "sessionID": ROOT_SESSION}], home=home)

    assert results[0]["system"] == [{"type": "text", "text": f"Instructions from: {rules}\nGlobal rules.\n"}]


def test_opencode_2_still_adds_the_reply_rules_when_the_session_cannot_be_placed(tmp_path):
    home, rules = write_global_rules(tmp_path)

    results = drive_v2(tmp_path, [{"kind": "context", "sessionID": "unknown"}], home=home)

    assert results[0]["system"] == [{"type": "text", "text": f"Instructions from: {rules}\nGlobal rules.\n"}]


def instructions_part(*texts):
    """The instructions part OpenCode 2.4.2 builds from its own sources, the discovered files first.

    Its text joins every source's text with a blank line, the date included, as `Instructions.join`
    does in packages/core/src/instructions/index.ts, and core/instructions is left out when no file
    was discovered.
    """
    sources = [{"key": "core/instructions", "text": "\n\n".join(texts)}] if texts else []
    sources.append({"key": "core/date", "text": "Today's date: Thu Nov 26 2026"})

    return {"type": "text", "text": "\n\n".join(source["text"] for source in sources),
            "metadata": {"experimental": {"instructions": sources}}}


def project_rules(root, linked=False):
    """The project's reply rules, reached through a linked folder when `linked` is set, and their real path."""
    real = root / "real-instructions" if linked else root / ".agents" / "instructions"
    real.mkdir(parents=True)
    (real / "reply-rules.md").write_text("Project rules.\n", encoding="utf-8", newline="\n")
    if linked:
        (root / ".agents").mkdir()
        (root / ".agents" / "instructions").symlink_to(real, target_is_directory=True)

    return (real / "reply-rules.md").resolve()


def picked_project_rules(root):
    """The rules part the plugin adds for the project copy project_rules writes, under the path the plugin names it by."""
    return f"Instructions from: {root / '.agents' / 'instructions' / 'reply-rules.md'}\nProject rules.\n"


def test_opencode_2_takes_the_reply_rules_2_x_loaded_itself_out_of_a_subagent_request(tmp_path):
    # Given 2.4.2 system parts: its prompt, then AGENTS.md and the reply rules it loaded from the instructions key
    rules = project_rules(tmp_path)
    agents = f"Instructions from: {tmp_path / 'AGENTS.md'}\nAgents.\n"
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents, f"Instructions from: {rules}\nProject rules.\n")]

    # When a subagent session's request passes the context hook
    results = drive_v2(tmp_path, [{"kind": "context", "sessionID": CHILD_SESSION, "system": system}])

    # Then the rules are gone from the text and from the per-source copy, and the rest is untouched
    assert results[0]["system"] == [
        {"type": "text", "text": "Base prompt."},
        instructions_part(agents),
        {"type": "text", "text": canonical_subagent_reminder()},
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="a linked folder needs symlinks")
def test_opencode_2_takes_out_reply_rules_2_x_named_by_their_real_path(tmp_path):
    # Given the rules reached through a linked folder, which 2.x names by the path with links followed
    rules = project_rules(tmp_path, linked=True)
    system = [{"type": "text", "text": f"Instructions from: {rules}\nProject rules.\n"}]

    # When
    results = drive_v2(tmp_path, [{"kind": "context", "sessionID": CHILD_SESSION, "system": system}])

    # Then a part that held only the rules is dropped
    assert results[0]["system"] == [{"type": "text", "text": canonical_subagent_reminder()}]


def test_opencode_2_gives_the_main_session_no_second_copy_of_reply_rules_2_x_loaded(tmp_path):
    # Given a main-thread request whose instructions part already carries the rules 2.x loaded
    rules = project_rules(tmp_path)
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(f"Instructions from: {rules}\nProject rules.\n")]

    # When
    results = drive_v2(tmp_path, [{"kind": "context", "sessionID": ROOT_SESSION, "system": system}])

    # Then nothing is added
    assert results[0]["system"] == system


def claude_agent_options(system):
    """The options OpenCode 2.4.2's Claude Agent provider writes before this plugin's hook runs.

    Its claudeCodeInstructions is one string: the text of each system part after the first, or of
    each instruction source but core/date and core/environment, joined by a blank line.
    """
    texts = []
    for part in system[1:]:
        sources = (part.get("metadata") or {}).get("experimental", {}).get("instructions")
        if sources is None:
            texts.append(part["text"])
            continue
        texts.extend(source["text"] for source in sources if source["key"] not in ("core/date", "core/environment"))

    return {"claudeCodeAgent": "", "claudeCodeInstructions": "\n\n".join(texts)}


def with_subagent_text(options):
    """`options` with the subagent text at the end of claudeCodeInstructions, after a blank line unless it was empty."""
    instructions = options["claudeCodeInstructions"]
    text = canonical_subagent_reminder()

    return {**options, "claudeCodeInstructions": f"{instructions}\n\n{text}" if instructions else text}


@pytest.mark.parametrize("line_break", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_opencode_2_takes_the_generated_block_of_the_shared_agents_md_out_of_a_subagent_request(tmp_path, line_break):
    # Given a subagent request whose shared AGENTS.md, which 2.x loaded itself, holds the generated reply rules block
    home, _ = global_reply_rules(tmp_path)
    block = line_break.join([RULES_BEGIN, "Global rules.", RULES_END])
    agents = f"Instructions from: /home/you/.config/opencode/AGENTS.md\n# Global rules{line_break}{block}{line_break}Own line.\n"
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents)]

    # When a subagent session's request passes the context hook
    results = drive_v2(tmp_path, [{"kind": "context", "sessionID": CHILD_SESSION, "system": system}], home=home)

    # Then the block is gone from the text and from the per-source copy, the rest of AGENTS.md stays, and the subagent text follows
    kept = f"Instructions from: /home/you/.config/opencode/AGENTS.md\n# Global rules{line_break}Own line.\n"
    assert results[0]["system"] == [
        {"type": "text", "text": "Base prompt."},
        instructions_part(kept),
        {"type": "text", "text": canonical_subagent_reminder()},
    ]


def test_opencode_2_takes_the_generated_block_out_of_a_subagent_s_claude_agent_instructions(tmp_path):
    # Given a subagent request on the Claude Agent provider whose option holds the shared AGENTS.md with the block
    home, _ = global_reply_rules(tmp_path)
    agents = "Instructions from: /home/you/.config/opencode/AGENTS.md\n# Global rules\n" + "\n".join([RULES_BEGIN, "Global rules.", RULES_END]) + "\n"
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents)]

    # When
    results = drive_v2(tmp_path, [{"kind": "context", "sessionID": CHILD_SESSION, "system": system, "options": claude_agent_options(system)}], home=home)

    # Then the option keeps the rest of AGENTS.md and ends with the subagent text
    rest = "Instructions from: /home/you/.config/opencode/AGENTS.md\n# Global rules\n"
    assert results[0]["options"] == {"claudeCodeAgent": "", "claudeCodeInstructions": rest + "\n\n" + canonical_subagent_reminder()}


def test_opencode_2_keeps_the_generated_block_in_a_main_session_request(tmp_path):
    # Given a main-thread request whose shared AGENTS.md holds the block with the picked rules
    home, _ = global_reply_rules(tmp_path)
    agents = "Instructions from: /home/you/.config/opencode/AGENTS.md\n" + "\n".join([RULES_BEGIN, "Global rules.", RULES_END]) + "\n"
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents)]

    # When
    results = drive_v2(tmp_path, [{"kind": "context", "sessionID": ROOT_SESSION, "system": system}], home=home)

    # Then the block stays and no second copy of the rules is added
    assert results[0]["system"][:2] == system
    assert not any("Instructions from:" in part["text"] and "reply-rules.md" in part["text"].splitlines()[0] for part in results[0]["system"][2:])


def test_opencode_2_takes_the_reply_rules_out_of_a_subagent_s_claude_agent_instructions(tmp_path):
    # Given a subagent request on the Claude Agent provider, whose option already holds AGENTS.md and the rules
    rules = project_rules(tmp_path)
    agents = f"Instructions from: {tmp_path / 'AGENTS.md'}\nAgents.\n"
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents, f"Instructions from: {rules}\nProject rules.\n")]

    # When
    results = drive_v2(tmp_path, [{"kind": "context", "sessionID": CHILD_SESSION, "system": system, "options": claude_agent_options(system)}])

    # Then the option keeps AGENTS.md alone and ends with the subagent text, and every other option is untouched
    assert results[0]["options"] == {"claudeCodeAgent": "", "claudeCodeInstructions": agents + "\n\n" + canonical_subagent_reminder()}


def test_opencode_2_only_adds_the_subagent_text_to_a_subagent_s_claude_agent_instructions_without_the_rules(tmp_path):
    # Given a subagent request whose Claude Agent option holds AGENTS.md alone
    project_rules(tmp_path)
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(f"Instructions from: {tmp_path / 'AGENTS.md'}\nAgents.\n")]
    options = claude_agent_options(system)

    # When
    results = drive_v2(tmp_path, [{"kind": "context", "sessionID": CHILD_SESSION, "system": system, "options": dict(options)}])

    # Then AGENTS.md stays and the subagent text follows it
    assert results[0]["options"] == with_subagent_text(options)


def test_opencode_2_leaves_the_main_session_s_claude_agent_instructions_with_one_copy_of_the_rules(tmp_path):
    # Given a main-thread request whose system parts and option both already carry the rules 2.x loaded
    rules = project_rules(tmp_path)
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(f"Instructions from: {rules}\nProject rules.\n")]
    options = claude_agent_options(system)

    # When
    results = drive_v2(tmp_path, [{"kind": "context", "sessionID": ROOT_SESSION, "system": system, "options": dict(options)}])

    # Then neither gains a second copy
    assert (results[0]["system"], results[0]["options"]) == (system, options)


def test_opencode_2_adds_no_claude_agent_instructions_to_a_request_without_them(tmp_path):
    # Given a subagent request on any other provider, which carries no Claude Agent option
    rules = project_rules(tmp_path)
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(f"Instructions from: {rules}\nProject rules.\n")]

    # When
    results = drive_v2(tmp_path, [{"kind": "context", "sessionID": CHILD_SESSION, "system": system}])

    # Then the request still has no options, and its system parts lose the rules as before
    assert results[0]["options"] is None
    assert results[0]["system"] == [
        {"type": "text", "text": "Base prompt."}, instructions_part(), {"type": "text", "text": canonical_subagent_reminder()}]


def agents_text(root):
    return f"Instructions from: {root / 'AGENTS.md'}\nAgents.\n"


def other_text(root):
    return f"Instructions from: {root / 'docs' / 'STYLE.md'}\nStyle.\n"


def subagent_context(root, system, options=None, home=None, frozen=False):
    """One subagent request through the context hook, its options frozen when `frozen` is set."""
    step = {"kind": "context", "sessionID": CHILD_SESSION, "system": system}
    if options is not None:
        step["options"] = options
    if frozen:
        step["frozen"] = True

    return drive_v2(root, [step], home=home)[0]


@pytest.mark.parametrize("place", ["first", "middle"])
def test_opencode_2_takes_the_reply_rules_out_of_a_subagent_request_wherever_they_sit(tmp_path, place):
    # Given the rules first among the discovered files, or between two of them
    rules = f"Instructions from: {project_rules(tmp_path)}\nProject rules.\n"
    loaded = [rules, agents_text(tmp_path)] if place == "first" else [agents_text(tmp_path), rules, other_text(tmp_path)]
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(*loaded)]

    # When
    result = subagent_context(tmp_path, system, options=claude_agent_options(system))

    # Then the part text, its per-source copy and the Claude Agent option all keep the rest in order
    rest = [text for text in loaded if text != rules]
    assert result["system"] == [
        {"type": "text", "text": "Base prompt."}, instructions_part(*rest), {"type": "text", "text": canonical_subagent_reminder()}]
    assert result["options"] == with_subagent_text({"claudeCodeAgent": "", "claudeCodeInstructions": "\n\n".join(rest)})


def test_opencode_2_takes_the_global_fallback_rules_out_of_a_subagent_request(tmp_path):
    # Given no project copy, so 2.x loaded the global install's rules
    home, rules = write_global_rules(tmp_path)
    loaded = [agents_text(tmp_path), f"Instructions from: {rules}\nGlobal rules.\n"]
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(*loaded)]

    # When
    result = subagent_context(tmp_path, system, home=home)

    # Then
    assert result["system"][1] == instructions_part(agents_text(tmp_path))


def test_opencode_2_takes_the_global_copy_out_of_a_subagent_request_when_the_project_ships_its_own(tmp_path):
    # Given a project copy, while 2.x loaded the global install's copy
    project_rules(tmp_path)
    home, rules = write_global_rules(tmp_path)
    system = [{"type": "text", "text": "Base prompt."},
              instructions_part(agents_text(tmp_path), f"Instructions from: {rules}\nGlobal rules.\n")]

    # When
    result = subagent_context(tmp_path, system, home=home)

    # Then the global copy is known too and goes
    assert result["system"][1] == instructions_part(agents_text(tmp_path))


@pytest.mark.parametrize("header", [
    "c:\\Work\\project\\.agents\\instructions\\reply-rules.md",
    "C:/Work/project/.agents/instructions/reply-rules.md",
    "/somewhere/else/reply-rules.md",
])
def test_opencode_2_takes_out_the_rules_under_any_path_that_ends_in_reply_rules_md(tmp_path, header):
    # Given the project's rules under a header path the plugin did not compute, backslashes and drive letters included
    project_rules(tmp_path)
    system = [{"type": "text", "text": "Base prompt."},
              instructions_part(agents_text(tmp_path), f"Instructions from: {header}\nProject rules.\n")]

    # When
    result = subagent_context(tmp_path, system)

    # Then
    assert result["system"][1] == instructions_part(agents_text(tmp_path))


@pytest.mark.parametrize("loaded", [
    "Instructions from: {root}/.agents/instructions/reply-rules.md\nRules as they were yesterday.\n",
    "Instructions from: {root}/docs/notes.md\nProject rules.\n",
    "Quoted: Instructions from: {root}/.agents/instructions/reply-rules.md\nProject rules.\n",
], ids=["edited-since-loaded", "another-file", "not-a-header-line"])
def test_opencode_2_leaves_text_that_is_not_a_known_copy_of_the_rules(tmp_path, loaded):
    # Given a header naming reply-rules.md over content no known copy has, or the rules' content under no rules header
    project_rules(tmp_path)
    text = loaded.format(root=tmp_path.as_posix())
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents_text(tmp_path), text)]

    # When
    result = subagent_context(tmp_path, system, options=claude_agent_options(system))

    # Then nothing is taken out
    assert result["system"][:2] == system
    assert result["options"] == with_subagent_text(claude_agent_options(system))


@pytest.mark.skipif(sys.platform == "win32", reason="Windows compares the file name without case")
def test_opencode_2_compares_the_rules_file_name_with_case_outside_windows(tmp_path):
    # Given the project's rules under a header naming Reply-Rules.md
    project_rules(tmp_path)
    system = [{"type": "text", "text": f"Instructions from: {tmp_path}/Reply-Rules.md\nProject rules.\n"}]

    # When
    result = subagent_context(tmp_path, system)

    # Then the name differs in case, so the part stays
    assert result["system"][0] == system[0]


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows compares the file name without case")
def test_opencode_2_compares_the_rules_file_name_without_case_on_windows(tmp_path):
    # Given the project's rules under a header naming Reply-Rules.md
    project_rules(tmp_path)
    system = [{"type": "text", "text": f"Instructions from: {tmp_path}\\Reply-Rules.md\nProject rules.\n"}]

    # When
    result = subagent_context(tmp_path, system)

    # Then Windows matches the name without case, so the part goes
    assert result["system"] == [{"type": "text", "text": canonical_subagent_reminder()}]


def test_opencode_2_gives_the_main_session_the_project_rules_when_2_x_loaded_only_the_global_copy(tmp_path):
    # Given a project copy, while 2.x loaded the global install's copy into a main-thread request
    project_rules(tmp_path)
    home, global_rules = write_global_rules(tmp_path)
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(f"Instructions from: {global_rules}\nGlobal rules.\n")]

    # When
    results = drive_v2(tmp_path, [{"kind": "context", "sessionID": ROOT_SESSION, "system": system}], home=home)

    # Then the global copy goes and the project copy, which wins, is the only one
    assert results[0]["system"] == [system[0], instructions_part(), {"type": "text", "text": picked_project_rules(tmp_path)}]


def test_opencode_2_still_gives_a_subagent_its_text_when_the_request_options_are_frozen(tmp_path):
    # Given a subagent request whose options object refuses every write
    rules = f"Instructions from: {project_rules(tmp_path)}\nProject rules.\n"
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents_text(tmp_path), rules)]
    options = claude_agent_options(system)

    # When
    result = subagent_context(tmp_path, system, options=dict(options), frozen=True)

    # Then the subagent text is there, the system parts lose the rules, and the option is left as it was
    assert result["system"] == [
        {"type": "text", "text": "Base prompt."}, instructions_part(agents_text(tmp_path)),
        {"type": "text", "text": canonical_subagent_reminder()}]
    assert result["options"] == options


def test_opencode_2_drops_a_part_left_with_no_text_whatever_its_per_source_copy_still_holds(tmp_path):
    # Given a part whose text another hook cut down to the rules, while its per-source copy still holds the date
    rules = f"Instructions from: {project_rules(tmp_path)}\nProject rules.\n"
    date = {"key": "core/date", "text": "Today's date: Thu Nov 26 2026"}
    part = {"type": "text", "text": rules, "metadata": {"experimental": {"instructions": [
        {"key": "core/instructions", "text": rules}, date]}}}

    # When
    result = subagent_context(tmp_path, [{"type": "text", "text": "Base prompt."}, part])

    # Then the part is gone
    assert result["system"] == [{"type": "text", "text": "Base prompt."}, {"type": "text", "text": canonical_subagent_reminder()}]


def test_opencode_2_leaves_a_longer_body_that_starts_with_a_known_copy(tmp_path):
    # Given a loaded reply-rules.md that is the global copy with a line added after it
    home, rules = write_global_rules(tmp_path)
    edited = f"Instructions from: {rules}\nGlobal rules.\nA line added since.\n"
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents_text(tmp_path), edited)]

    # When
    result = subagent_context(tmp_path, system, options=claude_agent_options(system), home=home)

    # Then nothing is taken out
    assert result["system"][:2] == system
    assert result["options"] == with_subagent_text(claude_agent_options(system))


def rules_without_a_final_line_break(root):
    """A project reply-rules.md holding "A\\nB" with no line break at its end, and its header line."""
    rules = root / ".agents" / "instructions" / "reply-rules.md"
    rules.parent.mkdir(parents=True)
    rules.write_text("A\nB", encoding="utf-8", newline="\n")

    return f"Instructions from: {rules}\n"


def test_opencode_2_leaves_an_edited_copy_that_goes_on_after_a_single_line_break(tmp_path):
    # Given rules "A\nB" with no final line break, and 2.x holding an edited "A\nB\nC"
    header = rules_without_a_final_line_break(tmp_path)
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents_text(tmp_path), header + "A\nB\nC")]

    # When
    result = subagent_context(tmp_path, system, options=claude_agent_options(system))

    # Then nothing is taken out of the part text, its per-source copy or the Claude Agent option
    assert result["system"][:2] == system
    assert result["options"] == with_subagent_text(claude_agent_options(system))


def test_opencode_2_takes_out_a_copy_without_a_final_line_break_before_the_next_source(tmp_path):
    # Given the same rules loaded unchanged, followed by a blank line and another file
    header = rules_without_a_final_line_break(tmp_path)
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(header + "A\nB", agents_text(tmp_path))]

    # When
    result = subagent_context(tmp_path, system, options=claude_agent_options(system))

    # Then the copy goes from the part text, its per-source copy and the Claude Agent option
    assert result["system"][1] == instructions_part(agents_text(tmp_path))
    assert result["options"] == with_subagent_text({"claudeCodeAgent": "", "claudeCodeInstructions": agents_text(tmp_path)})


def test_opencode_2_treats_an_empty_rules_file_as_no_copy_at_all(tmp_path):
    # Given an empty project reply-rules.md, and a header of another file named reply-rules.md over other text
    rules = tmp_path / ".agents" / "instructions" / "reply-rules.md"
    rules.parent.mkdir(parents=True)
    rules.write_text("", encoding="utf-8")
    system = [{"type": "text", "text": "Base prompt."},
              instructions_part(f"Instructions from: {tmp_path}/docs/reply-rules.md\nAgents.\n")]

    # When a subagent request and a main-thread request pass the hook
    child = subagent_context(tmp_path, system)
    root = drive_v2(tmp_path, [{"kind": "context", "sessionID": ROOT_SESSION, "system": system}])[0]

    # Then nothing is taken out of either, and the main thread gets no empty rules part
    assert child["system"][:2] == system
    assert root["system"] == system


MAIN_REMINDER = "Main reminder."


def main_reminder_hook(root):
    """A project reminder hook whose REMINDER constant is MAIN_REMINDER."""
    target = root / ".agents" / "hooks" / "copilot" / "prompt-reminder" / "prompt_reminder.py"
    target.parent.mkdir(parents=True)
    target.write_text(f'REMINDER = (\n    "{MAIN_REMINDER}"\n)\n', encoding="utf-8")


def main_context(root, system, options=None, home=None, **flags):
    """One main-thread request through the context hook, with the driver flags given."""
    step = {"kind": "context", "sessionID": ROOT_SESSION, "system": system, **flags}
    if options is not None:
        step["options"] = options

    return drive_v2(root, [step], home=home)[0]


def test_opencode_2_gives_the_main_s_claude_agent_instructions_the_reminder_once_and_one_rules_copy(tmp_path):
    # Given a main-thread request whose option already holds the project rules 2.x loaded
    rules = f"Instructions from: {project_rules(tmp_path)}\nProject rules.\n"
    main_reminder_hook(tmp_path)
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents_text(tmp_path), rules)]

    # When
    result = main_context(tmp_path, system, options=claude_agent_options(system))

    # Then the option keeps its one copy and gains the reminder at its end, as the system parts do
    expected = agents_text(tmp_path) + "\n\n" + rules + "\n\n" + MAIN_REMINDER
    assert result["options"]["claudeCodeInstructions"] == expected
    assert result["system"] == [*system, {"type": "text", "text": MAIN_REMINDER}]


def test_opencode_2_gives_a_main_option_without_rules_the_picked_copy_once(tmp_path):
    # Given a main-thread request in which 2.x loaded AGENTS.md but no rules
    project_rules(tmp_path)
    project = picked_project_rules(tmp_path)
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents_text(tmp_path))]

    # When
    result = main_context(tmp_path, system, options=claude_agent_options(system))

    # Then both places gain the project copy once
    assert result["options"]["claudeCodeInstructions"] == agents_text(tmp_path) + "\n\n" + project
    assert result["system"] == [*system, {"type": "text", "text": project}]


def test_opencode_2_swaps_the_global_copy_for_the_project_copy_in_the_main_option(tmp_path):
    # Given a project copy, while the main-thread option holds the global copy 2.x loaded
    project_rules(tmp_path)
    project = picked_project_rules(tmp_path)
    home, global_rules = write_global_rules(tmp_path)
    system = [{"type": "text", "text": "Base prompt."},
              instructions_part(agents_text(tmp_path), f"Instructions from: {global_rules}\nGlobal rules.\n")]

    # When
    result = main_context(tmp_path, system, options=claude_agent_options(system), home=home)

    # Then the option ends with the project copy only
    assert result["options"]["claudeCodeInstructions"] == agents_text(tmp_path) + "\n\n" + project


def test_opencode_2_adds_the_reminder_to_the_option_when_agents_md_quotes_it(tmp_path):
    # Given a main-thread option whose AGENTS.md quotes the reminder word for word in its middle
    project_rules(tmp_path)
    main_reminder_hook(tmp_path)
    agents = f"Instructions from: {tmp_path / 'AGENTS.md'}\nBefore.\n{MAIN_REMINDER}\nAfter.\n"
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents)]

    # When
    instructions = main_context(tmp_path, system, options=claude_agent_options(system))["options"]["claudeCodeInstructions"]

    # Then the reminder still goes at its end
    assert instructions.endswith("\n\n" + MAIN_REMINDER)


def test_opencode_2_gives_the_main_option_the_rules_when_only_the_system_parts_carry_them(tmp_path):
    # Given a main-thread request whose parts hold the project rules while its option does not
    project_rules(tmp_path)
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents_text(tmp_path), picked_project_rules(tmp_path))]
    options = {"claudeCodeAgent": "", "claudeCodeInstructions": agents_text(tmp_path)}

    # When
    result = main_context(tmp_path, system, options=options)

    # Then the option gains the project copy and the parts stay as they were
    assert result["options"]["claudeCodeInstructions"] == agents_text(tmp_path) + "\n\n" + picked_project_rules(tmp_path)
    assert result["system"] == system


def test_opencode_2_gives_the_main_system_parts_the_rules_when_only_the_option_carries_them(tmp_path):
    # Given a main-thread request whose option holds the project rules while its parts do not
    project_rules(tmp_path)
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents_text(tmp_path))]
    options = {"claudeCodeAgent": "", "claudeCodeInstructions": agents_text(tmp_path) + "\n\n" + picked_project_rules(tmp_path)}

    # When
    result = main_context(tmp_path, system, options=dict(options))

    # Then the parts gain the project copy and the option stays as it was
    assert result["system"] == [*system, {"type": "text", "text": picked_project_rules(tmp_path)}]
    assert result["options"] == options


def test_opencode_2_gives_an_unplaced_session_s_option_the_rules_and_no_reminder(tmp_path):
    # Given a request from a session that cannot be placed, with the option, and a project reminder hook
    project_rules(tmp_path)
    main_reminder_hook(tmp_path)
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents_text(tmp_path))]
    step = {"kind": "context", "sessionID": "unknown", "system": system, "options": claude_agent_options(system)}

    # When
    result = drive_v2(tmp_path, [step])[0]

    # Then the option gains the picked copy, and the reminder goes nowhere
    assert result["options"]["claudeCodeInstructions"] == agents_text(tmp_path) + "\n\n" + picked_project_rules(tmp_path)
    assert MAIN_REMINDER not in json.dumps(result)


@pytest.mark.parametrize("session", [CHILD_SESSION, ROOT_SESSION])
def test_opencode_2_still_changes_the_system_parts_when_reading_the_option_throws(tmp_path, session):
    # Given a request whose option getter throws on every read
    project_rules(tmp_path)
    main_reminder_hook(tmp_path)
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents_text(tmp_path))]
    step = {"kind": "context", "sessionID": session, "system": system, "options": claude_agent_options(system), "throwing": True}

    # When
    result = drive_v2(tmp_path, [step])[0]

    # Then the system parts gain what they gain without the option
    added = [canonical_subagent_reminder()] if session == CHILD_SESSION else [picked_project_rules(tmp_path), MAIN_REMINDER]
    assert result["system"] == [*system, *({"type": "text", "text": text} for text in added)]


def test_opencode_2_starts_an_empty_claude_agent_option_with_no_blank_line(tmp_path):
    # Given requests whose option is empty, as instructions() returns when no part after the first has a source to send
    project_rules(tmp_path)
    project = picked_project_rules(tmp_path)
    main_reminder_hook(tmp_path)
    system = [{"type": "text", "text": "Base prompt."}]
    empty = {"claudeCodeAgent": "", "claudeCodeInstructions": ""}

    # When
    child = subagent_context(tmp_path, system, options=dict(empty))
    root = main_context(tmp_path, system, options=dict(empty))

    # Then each option starts with the first text it gains
    assert child["options"]["claudeCodeInstructions"] == canonical_subagent_reminder()
    assert root["options"]["claudeCodeInstructions"] == project + "\n\n" + MAIN_REMINDER


@pytest.mark.parametrize("flag", ["frozen", "getters"])
def test_opencode_2_still_gives_the_main_thread_its_system_parts_when_the_options_refuse_a_write(tmp_path, flag):
    # Given a main-thread request whose options object refuses every write
    project_rules(tmp_path)
    project = picked_project_rules(tmp_path)
    main_reminder_hook(tmp_path)
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents_text(tmp_path))]
    options = claude_agent_options(system)

    # When
    result = main_context(tmp_path, system, options=dict(options), **{flag: True})

    # Then the system parts gain the rules and the reminder, and the option is left as it was
    assert result["system"] == [*system, {"type": "text", "text": project}, {"type": "text", "text": MAIN_REMINDER}]
    assert result["options"] == options


def test_opencode_2_leaves_a_main_request_without_the_option_as_before(tmp_path):
    # Given a main-thread request on another provider, with no Claude Agent option
    project_rules(tmp_path)
    project = picked_project_rules(tmp_path)
    main_reminder_hook(tmp_path)
    system = [{"type": "text", "text": "Base prompt."}]

    # When
    result = main_context(tmp_path, system)

    # Then no option appears and the system parts gain what they always did
    assert result["options"] is None
    assert result["system"] == [*system, {"type": "text", "text": project}, {"type": "text", "text": MAIN_REMINDER}]


@pytest.mark.parametrize("session", [CHILD_SESSION, ROOT_SESSION])
def test_opencode_2_adds_nothing_twice_when_the_hook_runs_again_on_one_request(tmp_path, session):
    # Given a request with the Claude Agent option, whose hook runs once and then twice
    project_rules(tmp_path)
    main_reminder_hook(tmp_path)
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents_text(tmp_path))]
    step = {"kind": "context", "sessionID": session, "system": system, "options": claude_agent_options(system)}

    # When
    once, twice = drive_v2(tmp_path, [step, {**step, "runs": 2}])

    # Then the second run changes nothing
    assert (twice["system"], twice["options"]) == (once["system"], once["options"])


def test_opencode_2_hands_no_reply_text_from_a_subagent_session(tmp_path):
    # Given a reply-style hook and a subagent whose prose would fail it
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "check.py", 10, log)

    # When the subagent calls a tool
    drive_v2(tmp_path, [v2_call(session=CHILD_SESSION, text="Subagent prose; unchecked.")])

    # Then the hooks still run, for the gate, but see no assistant text to check
    envelope = read_log(log)[0]["envelope"]
    assert (envelope["is_subagent"], envelope["assistant_text"]) == (True, "")


def test_opencode_2_denies_through_the_tool_hook(tmp_path):
    # Given a denying hook in the project
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "gate.py", 10, log, deny=True)

    # When
    results = drive_v2(tmp_path, [v2_call(args={"path": "src/app.py"})])

    # Then the call is refused and the hook saw the 2.x arguments and a placed root session
    assert results == [{"ok": False, "error": "denied by gate.py"}]
    envelope = read_log(log)[0]["envelope"]
    assert envelope["session_id"] == ROOT_SESSION
    assert envelope["tool_name"] == "write"
    assert envelope["tool_input"] == {"path": "src/app.py"}
    assert envelope["is_subagent"] is False
    assert envelope["cwd"] == str(tmp_path)


def test_opencode_2_places_a_child_session_as_a_subagent(tmp_path):
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "gate.py", 10, log)

    drive_v2(tmp_path, [v2_call(session=CHILD_SESSION)])

    assert read_log(log)[0]["envelope"]["is_subagent"] is True


def test_opencode_2_hands_each_new_reply_to_the_hooks_once(tmp_path):
    # Given two tool calls after the same assistant prose, then a third after new prose
    log = tmp_path / "log.jsonl"
    recorder(tmp_path, "check.py", 10, log)
    steps = [v2_call(text="first reply"), v2_call(text="first reply"), v2_call(text="second reply")]

    # When
    drive_v2(tmp_path, steps)

    # Then the formatting check sees each reply only at the next tool call, and once
    texts = [entry["envelope"]["assistant_text"] for entry in read_log(log)]
    assert texts == ["first reply", "", "second reply"]


def drive_v2_with_plugin(project, plugin, steps):
    job = {
        "plugin": str(plugin),
        "root": str(project),
        "sessions": SESSIONS,
        "v2": True,
        "steps": steps,
        "home": str(isolated_home(project)),
    }
    result = run_driver(job)

    assert result.returncode == 0, result.stderr

    return json.loads(result.stdout)


def test_opencode_2_global_copy_stands_down_when_the_project_ships_an_opencode_copy(tmp_path):
    # Given the project ships its own copy in .opencode/plugins/agent-standards and no .agents folder
    project = tmp_path / "project"
    opencode_plugin_copy(project)
    opencode_recorder(project, "gate.py", tmp_path / "log.jsonl", deny=True)

    # When the global copy serves that project through the OpenCode 2.x entry
    results = drive_v2_with_plugin(project, global_plugin_copy(tmp_path), [{"kind": "keys"}, v2_call()])

    # Then it exposes no handlers and the denying hook never runs
    assert results == [{"ok": True, "keys": []}, {"ok": True}]


def test_opencode_2_project_copy_in_the_opencode_folder_runs_the_hooks_there(tmp_path):
    # Given the layout with no .agents folder: plugin, hooks and reply rules all under .opencode
    project = tmp_path / "project"
    own = opencode_plugin_copy(project)
    opencode_recorder(project, "gate.py", tmp_path / "log.jsonl", deny=True)
    rules = project / ".opencode" / "instructions" / "reply-rules.md"
    rules.parent.mkdir(parents=True)
    rules.write_text("Project rules.\n", encoding="utf-8", newline="\n")

    # When
    results = drive_v2_with_plugin(project, own, [{"kind": "keys"}, v2_call(), {"kind": "context"}])

    # Then
    assert sorted(results[0]["keys"]) == ["session.context", "tool.execute.before"]
    assert results[1] == {"ok": False, "error": "denied by gate.py"}
    assert results[2]["system"] == [{"type": "text", "text": f"Instructions from: {rules}\nProject rules.\n"}]
    assert not (project / ".agents").exists()


def test_opencode_2_prefers_the_opencode_reply_rules_over_the_agents_ones(tmp_path):
    # Given reply rules in both project folders
    opencode_rules = tmp_path / ".opencode" / "instructions" / "reply-rules.md"
    agents_rules = tmp_path / ".agents" / "instructions" / "reply-rules.md"
    for path, text in ((opencode_rules, "OpenCode rules.\n"), (agents_rules, "Agents rules.\n")):
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    # When
    results = drive_v2(tmp_path, [{"kind": "context"}])

    # Then
    assert results[0]["system"] == [{"type": "text", "text": f"Instructions from: {opencode_rules}\nOpenCode rules.\n"}]


def test_opencode_2_takes_the_opencode_reply_rules_2_x_loaded_out_of_a_subagent_request(tmp_path):
    # Given the rules 2.x loaded itself from the instructions entry .opencode/instructions/reply-rules.md
    rules = tmp_path / ".opencode" / "instructions" / "reply-rules.md"
    rules.parent.mkdir(parents=True)
    rules.write_text("Project rules.\n", encoding="utf-8", newline="\n")
    agents = f"Instructions from: {tmp_path / 'AGENTS.md'}\nAgents.\n"
    system = [{"type": "text", "text": "Base prompt."}, instructions_part(agents, f"Instructions from: {rules}\nProject rules.\n")]

    # When a subagent session's request passes the context hook
    results = drive_v2(tmp_path, [{"kind": "context", "sessionID": CHILD_SESSION, "system": system}])

    # Then
    assert results[0]["system"] == [
        {"type": "text", "text": "Base prompt."},
        instructions_part(agents),
        {"type": "text", "text": canonical_subagent_reminder()},
    ]


def test_opencode_2_global_copy_stands_down_when_the_project_ships_its_own(tmp_path):
    project = tmp_path / "project"
    own = project / ".agents" / "plugin"
    own.mkdir(parents=True)
    shutil.copy(PLUGIN, own / "hooks.js")
    recorder(project, "gate.py", 10, tmp_path / "log.jsonl", deny=True)
    global_plugin = tmp_path / "global" / "hooks.js"
    global_plugin.parent.mkdir(parents=True)
    shutil.copy(PLUGIN, global_plugin)
    job = {
        "plugin": str(global_plugin),
        "root": str(project),
        "sessions": SESSIONS,
        "v2": True,
        "steps": [{"kind": "keys"}, v2_call()],
        "home": str(isolated_home(project)),
    }

    result = run_driver(job)

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [{"ok": True, "keys": []}, {"ok": True}]
