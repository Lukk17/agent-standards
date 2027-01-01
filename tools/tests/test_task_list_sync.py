"""The entry script of .agents/hooks/task-list-sync/: its flags, its helper modules, the runner format and its plugin copy.

The rules each helper module holds are tested in the test_task_list_sync_*.py
files beside this one.
"""

import json
import os
import shutil

import pytest

from tests.conftest import HOOK_PYTHON, TASK_LIST_SYNC_HOOK
from tests.process_tree import run_bounded
from tests.task_list_sync_support import (
    HOOK_FILES,
    OTHER_SESSION,
    SESSION,
    WIDGET,
    data,
    environment,
    lines,
    project,
    run,
    session_folder,
    task,
    write_list,
)


@pytest.mark.parametrize(
    "argv",
    [
        ["--event", "notanevent", "--format", "claude"],
        ["--event", "taskupdated", "--format", "claude"],
        ["--event", "stop"],
        ["--format", "claude"],
        [],
        ["--bogus"],
    ],
    ids=["unknown-event", "task-updated-is-no-event", "no-format", "no-event", "nothing", "unknown-flag"],
)
def test_an_inapplicable_invocation_allows_in_silence_and_never_exits_with_the_deny_code(project, data, argv):
    write_list(data, "- [open] task-001: Implement auth\n")

    result = run_bounded(
        [HOOK_PYTHON, str(TASK_LIST_SYNC_HOOK), *argv],
        input=json.dumps({"session_id": SESSION}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(project),
        env=environment(data),
    )

    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


@pytest.mark.parametrize("raw", ["", "not json", "[]", "null", '"a string"'], ids=["empty", "garbage", "list", "null", "string"])
def test_a_malformed_payload_allows(project, data, raw):
    assert run(project, data, "taskcreated", raw) == (0, "", "")
    assert not data.exists()


def copy_hook(folder, files=HOOK_FILES):
    folder.mkdir(parents=True)

    for source in files:
        shutil.copy2(source, folder / source.name)

    return folder / TASK_LIST_SYNC_HOOK.name


def test_the_hook_with_a_helper_module_missing_allows_every_event_in_silence(project, data, tmp_path):
    script = copy_hook(tmp_path / "copy", [path for path in HOOK_FILES if path.name != "_task_list_store.py"])

    for event, payload in (("taskcreated", task("1", "One")), ("sessionstart", {"session_id": SESSION}), ("stop", {"session_id": SESSION})):
        assert run(project, data, event, payload, script=script) == (0, "", "")

    assert not data.exists()


def test_the_helper_modules_are_loaded_from_beside_the_hook_and_leave_no_compiled_copy(project, data, tmp_path):
    script = copy_hook(tmp_path / "copy")

    run(project, data, "taskcreated", task("1", "One"), script=script)

    assert lines(data) == ["- [open] `1`: One"]
    assert sorted(path.name for path in script.parent.iterdir()) == [path.name for path in HOOK_FILES]


def envelope(tool_name, tool_input, session=SESSION, **extra):
    fields = {"contract": 3, "event": "tool.execute.before", "tool_name": tool_name, "tool_input": tool_input, "agent_type": "", "assistant_text": "", "cwd": "."}

    if session is not None:
        fields["session_id"] = session

    return {**fields, **extra}


TODOS = [{"content": "Fix the hook", "status": "in_progress"}, {"id": "t-2", "content": "Write the test", "status": "completed"}]


def test_live_todos_fill_the_tasks_section_of_the_chat_the_envelope_names(project, data):
    code, out, err = run(project, data, "", envelope("todowrite", {"todos": TODOS}), fmt="plain")

    assert (code, out, err) == (0, "", "")
    assert lines(data) == ["- [in progress] `fix-the-hook`: Fix the hook", "- [done] `t-2`: Write the test"]


def test_live_todos_update_the_line_they_match(project, data):
    run(project, data, "", envelope("todowrite", {"todos": TODOS}), fmt="plain")

    run(project, data, "", envelope("todowrite", {"todos": [{"content": "Fix the hook", "status": "done"}]}), fmt="plain")

    assert lines(data)[0] == "- [done] `fix-the-hook`: Fix the hook"


def test_live_todos_without_a_session_id_write_nothing(project, data):
    assert run(project, data, "", envelope("todowrite", {"todos": TODOS}, session=None), fmt="plain") == (0, "", "")
    assert not data.exists()


def test_another_runner_call_refreshes_the_widget_only_of_a_chat_that_has_a_list(project, data):
    write_list(data, "- [open] `1`: Listed\n")

    run(project, data, "", envelope("read", {"file_path": "x"}), fmt="plain")
    run(project, data, "", envelope("read", {"file_path": "x"}, session=OTHER_SESSION), fmt="plain")

    assert json.loads((session_folder(data) / WIDGET).read_text(encoding="utf-8"))["total"] == 1
    assert not session_folder(data, OTHER_SESSION).exists()


def test_the_plain_format_allows_an_envelope_version_it_does_not_recognise(project, data):
    assert run(project, data, "stop", {"contract": 99, "event": "tool.execute.before", "session_id": SESSION}, fmt="plain") == (0, "", "")


def install_plugin_copy(home):
    """The hook folder as the hook-task-list-sync plugin installs it, in the Claude Code plugin cache."""
    return copy_hook(home / ".claude" / "plugins" / "cache" / "agent-standards" / "hook-task-list-sync" / "2.0.0")


def run_plugin_copy(installed, home, project, data):
    env = {key: value for key, value in os.environ.items() if key not in ("XDG_STATE_HOME", "CLAUDE_PLUGIN_ROOT")}
    env.update({"HOME": str(home), "USERPROFILE": str(home), "CLAUDE_PROJECT_DIR": str(project), "CLAUDE_PLUGIN_ROOT": str(installed.parent), "CLAUDE_PLUGIN_DATA": str(data)})

    return run_bounded(
        [HOOK_PYTHON, "-S", "-E", str(installed), "--event", "taskcreated", "--format", "claude"],
        input=json.dumps({**task("task-001", "Plugin task"), "hook_event_name": "TaskCreated"}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(project),
        env=env,
    )


def test_a_plugin_copy_writes_the_list_into_its_data_folder_and_never_the_project_or_its_cache(tmp_path, data):
    home = tmp_path / "home"
    installed = install_plugin_copy(home)
    project = tmp_path / "work" / "project"
    project.mkdir(parents=True)

    result = run_plugin_copy(installed, home, project, data)

    assert result.returncode == 0, result.stderr
    assert lines(data) == ["- [open] `task-001`: Plugin task"]
    assert list(project.iterdir()) == []
    assert sorted(path.name for path in installed.parent.iterdir()) == [path.name for path in HOOK_FILES]


def test_a_plugin_copy_stands_down_when_the_project_wiring_runs_the_hook(tmp_path, data):
    home = tmp_path / "home"
    installed = install_plugin_copy(home)
    project = tmp_path / "work" / "project"
    (project / ".claude").mkdir(parents=True)
    command = 'cd "${CLAUDE_PROJECT_DIR}" && python3 -S -E .agents/hooks/task-list-sync/task_list_sync.py --event taskcreated --format claude ; exit 0'
    (project / ".claude" / "settings.json").write_text(
        json.dumps({"hooks": {"TaskCreated": [{"hooks": [{"type": "command", "command": command}]}]}}), encoding="utf-8"
    )
    (project / ".agents" / "hooks" / "task-list-sync").mkdir(parents=True)
    (project / ".agents" / "hooks" / "task-list-sync" / "task_list_sync.py").write_text("# own\n", encoding="utf-8")

    result = run_plugin_copy(installed, home, project, data)

    assert result.returncode == 0, result.stderr
    assert not data.exists()
