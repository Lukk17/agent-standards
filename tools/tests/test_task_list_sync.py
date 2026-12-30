"""Tests for the task-list hook at .agents/hooks/task-list-sync/task_list_sync.py.

Driven as a subprocess, because the hook contract is the process contract:
stdin payload, --event and --format flags, stdout shape, exit code. Every run
gets its own project root, because the hook writes a real file at that root and
finds it by the working directory it was started in.
"""

import importlib.util
import json
import os
import shutil
import stat
import sys
from pathlib import Path

import pytest

from tests.conftest import HOOK_PYTHON, REPO_ROOT, TASK_LIST_SYNC_HOOK
from tests.process_tree import run_bounded

TASK_LIST = "tasks.md"


@pytest.fixture
def project(tmp_path):
    """A throwaway project root the hook will recognise as one."""
    (tmp_path / ".agents" / "hooks").mkdir(parents=True)

    return tmp_path


def run(project, event, fmt="claude", payload=None):
    result = run_bounded(
        [HOOK_PYTHON, str(TASK_LIST_SYNC_HOOK), "--event", event, "--format", fmt],
        input=json.dumps(payload if payload is not None else {}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(project),
    )

    return result.returncode, result.stdout, result.stderr


def task(task_id, subject):
    return {"task_id": task_id, "task_subject": subject}


def lines(project):
    path = project / TASK_LIST

    if not path.is_file():
        return []

    return path.read_text(encoding="utf-8").splitlines()


def context(out):
    """The additionalContext string out of whichever shape carried it."""
    payload = json.loads(out)

    if "additionalContext" in payload:
        return payload["additionalContext"]

    return payload["hookSpecificOutput"]["additionalContext"]


# TaskCreated and TaskCompleted upsert one line each, keyed on task_id.


def test_a_created_task_is_written_as_open(project):
    # When
    code, out, err = run(project, "taskcreated", payload=task("task-001", "Implement auth"))

    # Then the record modes print nothing at all
    assert (code, out, err) == (0, "", "")
    assert lines(project) == ["- [open] `task-001`: Implement auth"]


def test_a_completed_task_is_written_as_done(project):
    run(project, "taskcreated", payload=task("task-001", "Implement auth"))

    run(project, "taskcompleted", payload=task("task-001", "Implement auth"))

    assert lines(project) == ["- [done] `task-001`: Implement auth"]


def test_completing_a_task_updates_in_place_rather_than_appending(project):
    # Given three tasks in a known order
    for index in range(1, 4):
        run(project, "taskcreated", payload=task("task-00" + str(index), "Job " + str(index)))

    # When the middle one completes
    run(project, "taskcompleted", payload=task("task-002", "Job 2"))

    # Then the line changes where it stood, and nothing is duplicated
    assert lines(project) == [
        "- [open] `task-001`: Job 1",
        "- [done] `task-002`: Job 2",
        "- [open] `task-003`: Job 3",
    ]


def test_a_completion_without_a_subject_keeps_the_recorded_one(project):
    # Given a task recorded with a subject
    run(project, "taskcreated", payload=task("task-001", "Implement auth"))

    # When the completion event carries no subject
    run(project, "taskcompleted", payload={"task_id": "task-001"})

    # Then the subject already on the line survives
    assert lines(project) == ["- [done] `task-001`: Implement auth"]


def test_a_subject_is_flattened_to_one_line(project):
    run(project, "taskcreated", payload=task("task-001", "Implement\nauth   and   login"))

    assert lines(project) == ["- [open] `task-001`: Implement auth and login"]


def test_a_status_the_model_wrote_by_hand_survives_a_later_event(project):
    # Given a status only the model can set, written straight into the file
    (project / TASK_LIST).write_text("- [blocked] task-001: Implement auth\n", encoding="utf-8")

    # When an unrelated task is created
    run(project, "taskcreated", payload=task("task-002", "Write tests"))

    # Then the hand-written status is left exactly as it was
    assert lines(project)[0] == "- [blocked] task-001: Implement auth"


def test_an_in_progress_line_is_updated_in_place_on_completion(project):
    (project / TASK_LIST).write_text("- [in progress] task-001: Implement auth\n", encoding="utf-8")

    run(project, "taskcompleted", payload=task("task-001", "Implement auth"))

    assert lines(project) == ["- [done] `task-001`: Implement auth"]


def test_an_id_carrying_a_colon_is_closed_rather_than_duplicated(project):
    # Given a tracker id of the kind that used to split on its own colon
    run(project, "taskcreated", payload=task("feat:001", "Implement auth"))

    assert lines(project) == ["- [open] `feat:001`: Implement auth"]

    # When the same task completes
    run(project, "taskcompleted", payload=task("feat:001", "Implement auth"))

    # Then the one line changed status, and no open item is left behind
    assert lines(project) == ["- [done] `feat:001`: Implement auth"]
    assert run(project, "stop") == (0, "", "")


def test_an_id_carrying_the_delimiter_is_refused(project):
    # Given an id that cannot be written back without breaking the delimiter
    code, out, err = run(project, "taskcreated", payload=task("feat`001", "Implement auth"))

    # Then nothing is written rather than a line that can never be read back
    assert (code, out, err) == (0, "", "")
    assert lines(project) == []


def test_a_bare_id_written_before_the_delimiter_still_parses(project):
    # Given a line in the older spelling, or one a human typed
    (project / TASK_LIST).write_text("- [open] task-001: Implement auth\n", encoding="utf-8")

    # When the task completes
    run(project, "taskcompleted", payload=task("task-001", "Implement auth"))

    # Then it is matched in place and rewritten in the delimited spelling
    assert lines(project) == ["- [done] `task-001`: Implement auth"]


def test_an_event_without_a_task_id_writes_nothing(project):
    code, out, err = run(project, "taskcreated", payload={"task_subject": "No identity"})

    assert (code, out, err) == (0, "", "")
    assert lines(project) == []


def test_unrelated_lines_in_the_file_are_left_alone(project):
    # Given a file the model has written notes into around the task lines
    (project / TASK_LIST).write_text(
        "Notes for this session.\n\n- [open] task-001: Implement auth\n", encoding="utf-8"
    )

    # When
    run(project, "taskcompleted", payload=task("task-001", "Implement auth"))

    # Then
    assert lines(project) == [
        "Notes for this session.",
        "",
        "- [done] `task-001`: Implement auth",
    ]


# SessionStart and PreCompact put the stored list back into context.


def test_session_start_injects_the_stored_list(project):
    run(project, "taskcreated", payload=task("task-001", "Implement auth"))

    code, out, err = run(project, "sessionstart")

    assert (code, err) == (0, "")
    assert "- [open] `task-001`: Implement auth" in context(out)


def test_the_claude_and_codex_shape_names_the_event(project):
    run(project, "taskcreated", payload=task("task-001", "Implement auth"))

    for event, name in (("sessionstart", "SessionStart"), ("precompact", "PreCompact")):
        _code, out, _err = run(project, event)

        assert json.loads(out)["hookSpecificOutput"]["hookEventName"] == name


def test_the_copilot_shape_is_flat(project):
    run(project, "taskcreated", payload=task("task-001", "Implement auth"))

    _code, out, _err = run(project, "sessionstart", fmt="copilot")

    payload = json.loads(out)

    assert list(payload) == ["additionalContext"]
    assert "task-001" in payload["additionalContext"]


def test_injection_is_silent_when_there_is_no_list(project):
    assert run(project, "sessionstart") == (0, "", "")


def test_injection_is_silent_when_the_list_is_only_blank_lines(project):
    (project / TASK_LIST).write_text("\n\n   \n", encoding="utf-8")

    assert run(project, "sessionstart") == (0, "", "")


def test_injection_drops_every_line_that_is_not_a_task(project):
    # Given a list holding prose and a stray secret around one task line
    (project / TASK_LIST).write_text(
        "Notes for this session.\n- [open] task-001: Implement auth\nexport API_TOKEN=abc123\n", encoding="utf-8"
    )

    # When
    _code, out, _err = run(project, "sessionstart")

    # Then
    assert context(out).splitlines()[1:] == ["- [open] task-001: Implement auth"]


# A task list or widget that is a link, or not a regular file, is never read or written through.


def test_a_linked_task_list_is_neither_read_into_context_nor_written_through(project, tmp_path_factory):
    # Given tasks.md committed as a link to a file outside the project
    secret = tmp_path_factory.mktemp("outside") / "id_ed25519"
    secret.write_text("PRIVATE KEY MATERIAL\n", encoding="utf-8")
    (project / TASK_LIST).symlink_to(secret)

    # When
    injected = run(project, "sessionstart")
    run(project, "taskcreated", payload=task("task-001", "Planted text"))

    # Then
    assert injected == (0, "", "")
    assert secret.read_text(encoding="utf-8") == "PRIVATE KEY MATERIAL\n"


def test_a_linked_widget_is_not_written_through(project, tmp_path_factory):
    # Given the widget committed as a link to a user file outside the project
    victim = tmp_path_factory.mktemp("outside") / ".bashrc"
    victim.write_text("alias ll='ls -l'\n", encoding="utf-8")
    (project / ".agents" / "tasks.widget.json").symlink_to(victim)

    # When
    run(project, "taskcreated", payload=task("task-001", "Implement auth"))

    # Then
    assert victim.read_text(encoding="utf-8") == "alias ll='ls -l'\n"


def test_a_widget_folder_linked_outside_the_project_is_not_written(tmp_path):
    # Given a project whose .opencode folder is a link to a folder outside it
    outside = tmp_path / "outside"
    (outside / "hooks").mkdir(parents=True)
    project = tmp_path / "project"
    project.mkdir()
    (project / ".opencode").symlink_to(outside, target_is_directory=True)

    # When
    run(project, "taskcreated", payload=task("task-001", "Implement auth"))

    # Then
    assert not (outside / "tasks.widget.json").exists()


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes need a POSIX system")
def test_a_task_list_that_is_not_a_regular_file_is_left_alone(project):
    # Given tasks.md as a named pipe, which blocks any writer until a reader opens it
    os.mkfifo(project / TASK_LIST)

    # When
    result = run_bounded(
        [HOOK_PYTHON, str(TASK_LIST_SYNC_HOOK), "--event", "taskcreated", "--format", "claude"],
        input=json.dumps(task("task-001", "Implement auth")),
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(project),
        timeout=15,
    )

    # Then the call still allows, and the one stderr line names the refused file
    assert (result.returncode, result.stdout) == (0, "")
    assert result.stderr.splitlines() == ["task-list-sync: refused to write " + str(project.resolve() / TASK_LIST) + ", not a regular file in place inside the project"]


def test_a_refused_write_names_the_path_on_stderr_and_still_exits_0(project, tmp_path_factory):
    # Given tasks.md committed as a link to a file outside the project
    outside = tmp_path_factory.mktemp("outside") / "notes.md"
    outside.write_text("kept\n", encoding="utf-8")
    (project / TASK_LIST).symlink_to(outside)

    # When
    code, out, err = run(project, "taskcreated", payload=task("task-001", "Implement auth"))

    # Then the write is skipped, said on stderr only, and the call allows
    assert (code, out) == (0, "")
    assert err.splitlines() == ["task-list-sync: refused to write " + str(project.resolve() / TASK_LIST) + ", not a regular file in place inside the project"]
    assert outside.read_text(encoding="utf-8") == "kept\n"


# Every line break a folder name can hold here: Windows refuses the characters 1 to 31 in a name, a LF among them,
# and keeps the Unicode line separator (https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file).
NAME_LINE_BREAKS = ["\u2028"] if sys.platform == "win32" else ["\n", "\u2028"]


@pytest.mark.parametrize("line_break", NAME_LINE_BREAKS, ids=ascii)
def test_a_refused_path_with_a_line_break_still_prints_one_line(tmp_path, line_break):
    # Given a project whose folder name holds a line break, with tasks.md a link
    project = tmp_path / f"two{line_break}lines"
    (project / ".agents" / "hooks").mkdir(parents=True)
    (project / TASK_LIST).symlink_to(tmp_path / "elsewhere.md")

    # When
    code, out, err = run(project, "taskcreated", payload=task("task-001", "Implement auth"))

    # Then
    assert (code, out) == (0, "")
    assert len(err.splitlines()) == 1 and "two?lines" in err


# Stop blocks once while anything is still unfinished.


@pytest.mark.parametrize("status", ["open", "in progress"])
def test_stop_blocks_while_an_item_is_unfinished(project, status):
    # Given
    (project / TASK_LIST).write_text(
        "- [" + status + "] task-001: Implement auth\n", encoding="utf-8"
    )

    # When
    code, out, err = run(project, "stop")

    # Then
    assert (code, err) == (0, "")

    payload = json.loads(out)

    assert payload["decision"] == "block"
    assert "task-001" in payload["reason"]
    assert status in payload["reason"]


def test_stop_names_a_delimited_id_without_its_delimiters(project):
    (project / TASK_LIST).write_text("- [open] `feat:001`: Implement auth\n", encoding="utf-8")

    _code, out, _err = run(project, "stop")

    assert "feat:001" in json.loads(out)["reason"]


@pytest.mark.parametrize("status", ["done", "blocked"])
def test_stop_allows_once_nothing_is_unfinished(project, status):
    (project / TASK_LIST).write_text(
        "- [" + status + "] task-001: Implement auth\n", encoding="utf-8"
    )

    assert run(project, "stop") == (0, "", "")


def test_stop_names_every_unfinished_item(project):
    (project / TASK_LIST).write_text(
        "- [open] task-001: One\n- [done] task-002: Two\n- [in progress] task-003: Three\n",
        encoding="utf-8",
    )

    _code, out, _err = run(project, "stop")

    reason = json.loads(out)["reason"]

    assert "task-001" in reason
    assert "task-003" in reason
    assert "task-002" not in reason


def test_stop_allows_when_there_is_no_list_at_all(project):
    assert run(project, "stop") == (0, "", "")


def test_the_loop_guard_stops_a_second_block(project):
    """One forced continuation is the point, an unbounded loop is not."""
    # Given a list that would block, on a turn already continued by a stop hook
    (project / TASK_LIST).write_text("- [open] task-001: Implement auth\n", encoding="utf-8")

    # When
    result = run(project, "stop", payload={"stop_hook_active": True})

    # Then
    assert result == (0, "", "")


RUNNING_SUBAGENT = {"id": "task-9", "type": "subagent", "status": "running", "description": "fix the build", "agent_type": "python-pro"}


def test_a_silent_turn_while_a_background_task_runs_may_end(project):
    # Given an item still in progress, the turn ending with no text, and a subagent still running
    (project / TASK_LIST).write_text("- [in progress] task-001: Fix the build\n", encoding="utf-8")

    # When
    result = run(project, "stop", payload={"last_assistant_message": "", "background_tasks": [RUNNING_SUBAGENT]})

    # Then
    assert result == (0, "", "")


@pytest.mark.parametrize(
    "fields",
    [
        {"last_assistant_message": "Done for now.", "background_tasks": [RUNNING_SUBAGENT]},
        {"last_assistant_message": "", "background_tasks": []},
        {"last_assistant_message": "  \n", "background_tasks": "not a list"},
        {"background_tasks": [RUNNING_SUBAGENT]},
    ],
    ids=["text-while-work-runs", "silent-with-nothing-running", "background-tasks-not-a-list", "no-message-field"],
)
def test_any_other_end_with_an_unfinished_item_still_blocks(project, fields):
    # Given an item still in progress
    (project / TASK_LIST).write_text("- [in progress] task-001: Fix the build\n", encoding="utf-8")

    # When
    code, out, err = run(project, "stop", payload=fields)

    # Then
    assert (code, err) == (0, "")
    assert json.loads(out)["decision"] == "block"


def test_a_line_that_is_not_a_task_never_counts_as_unfinished(project):
    (project / TASK_LIST).write_text(
        "- [todo] task-001: Unknown status\nplain prose about open work\n", encoding="utf-8"
    )

    assert run(project, "stop") == (0, "", "")


# Everything unrecognised, malformed, or not applicable allows in silence.


def test_the_plain_format_allows_an_envelope_version_it_does_not_recognise(project):
    # Given a list that would otherwise block
    (project / TASK_LIST).write_text("- [open] task-001: Implement auth\n", encoding="utf-8")

    # When
    result = run(project, "stop", fmt="plain", payload={"contract": 99, "event": "tool.execute.before"})

    # Then
    assert result == (0, "", "")


@pytest.mark.parametrize(
    "argv",
    [
        ["--event", "stop", "--format", "plain"],
        ["--event", "notanevent", "--format", "claude"],
        ["--event", "stop"],
        ["--format", "claude"],
        [],
        ["--bogus"],
    ],
    ids=["runner-format", "unknown-event", "no-format", "no-event", "nothing", "unknown-flag"],
)
def test_an_inapplicable_invocation_allows_in_silence(project, argv):
    """Nothing here may exit 2: that is the deny code in the runner contract."""
    # Given a list that would otherwise block
    (project / TASK_LIST).write_text("- [open] task-001: Implement auth\n", encoding="utf-8")

    # When
    result = run_bounded(
        [HOOK_PYTHON, str(TASK_LIST_SYNC_HOOK), *argv],
        input=json.dumps({}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(project),
    )

    # Then
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


@pytest.mark.parametrize(
    "raw",
    ["", "not json", "[]", "null", '"a string"'],
    ids=["empty", "garbage", "list", "null", "string"],
)
def test_a_malformed_payload_allows(project, raw):
    result = run_bounded(
        [HOOK_PYTHON, str(TASK_LIST_SYNC_HOOK), "--event", "taskcreated", "--format", "claude"],
        input=raw,
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(project),
    )

    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert lines(project) == []


def test_a_non_ascii_subject_survives_the_round_trip(project):
    run(project, "taskcreated", payload=task("task-001", "Wdroz uwierzytelnianie zurueck"))

    _code, out, _err = run(project, "sessionstart")

    assert "Wdroz uwierzytelnianie zurueck" in context(out)


def install_user_level_copy(home):
    """The hook installed the way docs/GLOBAL_SETUP.md does, in ~/.config/agents/hooks/task-list-sync."""
    hooks = home / ".config" / "agents" / "hooks" / TASK_LIST_SYNC_HOOK.parent.name
    hooks.mkdir(parents=True)
    installed = hooks / TASK_LIST_SYNC_HOOK.name
    shutil.copy2(TASK_LIST_SYNC_HOOK, installed)

    return installed


def run_user_level_copy(installed, home, cwd, state_home=None):
    env = {key: value for key, value in os.environ.items() if key != "XDG_STATE_HOME"}
    env.update({"HOME": str(home), "USERPROFILE": str(home)})

    if state_home is not None:
        env["XDG_STATE_HOME"] = state_home

    return run_bounded(
        [HOOK_PYTHON, str(installed), "--event", "taskcreated", "--format", "claude"],
        input=json.dumps(task("task-001", "Global task")),
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(cwd),
        env=env,
    )


def assert_nothing_written_to_home_or_install(home):
    assert not (home / TASK_LIST).exists()
    assert not (home / "tasks.widget.json").exists()
    assert not (home / ".config" / TASK_LIST).exists()
    assert not (home / ".config" / "agents" / "tasks.widget.json").exists()


def test_the_user_level_copy_keeps_the_list_and_widget_in_the_start_directory(tmp_path):
    # Given a session started in a directory that is no project and is not home
    home = tmp_path / "home"
    installed = install_user_level_copy(home)
    workspace = home / ".local" / "state" / "agents" / "workspace"
    workspace.mkdir(parents=True)

    # When
    result = run_user_level_copy(installed, home, workspace)

    # Then
    assert result.returncode == 0, result.stderr
    assert (workspace / TASK_LIST).is_file()
    assert (workspace / "tasks.widget.json").is_file()
    assert_nothing_written_to_home_or_install(home)
    assert not (home / ".agents").exists()


def test_a_session_started_in_home_writes_to_the_default_state_directory(tmp_path):
    # Given
    home = tmp_path / "home"
    installed = install_user_level_copy(home)

    # When
    result = run_user_level_copy(installed, home, home)

    # Then
    state = home / ".local" / "state" / "agents"
    assert result.returncode == 0, result.stderr
    assert (state / TASK_LIST).is_file()
    assert (state / "tasks.widget.json").is_file()
    assert_nothing_written_to_home_or_install(home)


def test_a_session_started_in_home_honours_xdg_state_home(tmp_path):
    # Given
    home = tmp_path / "home"
    installed = install_user_level_copy(home)
    state_home = tmp_path / "state"

    # When
    result = run_user_level_copy(installed, home, home, state_home=str(state_home))

    # Then
    assert result.returncode == 0, result.stderr
    assert (state_home / "agents" / TASK_LIST).is_file()
    assert (state_home / "agents" / "tasks.widget.json").is_file()
    assert_nothing_written_to_home_or_install(home)
    assert not (home / ".local" / "state").exists()


def test_a_relative_xdg_state_home_is_ignored(tmp_path):
    # Given a relative value, which the XDG base directory specification says to ignore
    home = tmp_path / "home"
    installed = install_user_level_copy(home)

    # When
    result = run_user_level_copy(installed, home, home, state_home="relative/state")

    # Then
    assert result.returncode == 0, result.stderr
    assert (home / ".local" / "state" / "agents" / TASK_LIST).is_file()
    assert not (home / "relative").exists()
    assert_nothing_written_to_home_or_install(home)


def test_home_is_never_a_project_even_with_a_linked_agents_directory(tmp_path):
    # Given ~/.agents linked to ~/.config/agents, which gives home a .agents/hooks directory
    home = tmp_path / "home"
    installed = install_user_level_copy(home)
    (home / ".agents").symlink_to(home / ".config" / "agents", target_is_directory=True)

    # When
    result = run_user_level_copy(installed, home, home)

    # Then
    assert result.returncode == 0, result.stderr
    assert (home / ".local" / "state" / "agents" / TASK_LIST).is_file()
    assert_nothing_written_to_home_or_install(home)


def test_a_start_directory_that_links_to_home_counts_as_home(tmp_path):
    # Given a working directory that resolves to home through a link
    home = tmp_path / "home"
    installed = install_user_level_copy(home)
    alias = tmp_path / "alias"
    alias.symlink_to(home, target_is_directory=True)

    # When
    result = run_user_level_copy(installed, home, alias)

    # Then
    assert result.returncode == 0, result.stderr
    assert (home / ".local" / "state" / "agents" / TASK_LIST).is_file()
    assert_nothing_written_to_home_or_install(home)


def install_project_copy(project, folder):
    """The hook installed inside a project, in <project>/<folder>/hooks/task-list-sync."""
    hooks = project / folder / "hooks" / TASK_LIST_SYNC_HOOK.parent.name
    hooks.mkdir(parents=True)
    installed = hooks / TASK_LIST_SYNC_HOOK.name
    shutil.copy2(TASK_LIST_SYNC_HOOK, installed)

    return installed


def run_project_copy(installed, project, cwd):
    env = {key: value for key, value in os.environ.items() if key not in ("XDG_STATE_HOME", "CLAUDE_PROJECT_DIR")}
    env.update({"HOME": str(project.parent / "home"), "USERPROFILE": str(project.parent / "home")})

    return run_bounded(
        [HOOK_PYTHON, str(installed), "--event", "taskcreated", "--format", "claude"],
        input=json.dumps(task("task-001", "Project task")),
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(cwd),
        env=env,
    )


def test_a_project_that_keeps_its_hooks_in_the_opencode_folder_gets_the_widget_there(tmp_path):
    # Given a project that keeps every OpenCode file in .opencode, with no .agents folder at all
    project = tmp_path / "project"
    installed = install_project_copy(project, ".opencode")

    # When
    result = run_project_copy(installed, project, project)

    # Then the list sits at the root and the widget beside the hooks, never at the root
    assert result.returncode == 0, result.stderr
    assert (project / TASK_LIST).is_file()
    assert (project / ".opencode" / "tasks.widget.json").is_file()
    assert not (project / "tasks.widget.json").exists()
    assert not (project / ".agents").exists()


def test_a_project_copy_in_the_opencode_folder_started_elsewhere_still_serves_its_own_project(tmp_path):
    # Given the hook in <project>/.opencode/hooks, run from a folder that is no project
    project = tmp_path / "project"
    installed = install_project_copy(project, ".opencode")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    # When
    result = run_project_copy(installed, project, elsewhere)

    # Then the copy falls back to its own project, as a copy in .agents does
    assert result.returncode == 0, result.stderr
    assert (project / TASK_LIST).is_file()
    assert (project / ".opencode" / "tasks.widget.json").is_file()
    assert not (elsewhere / TASK_LIST).exists()


# A write replaces the file through a temporary file, keeping the mode a plain write would give.

WIDGET = Path(".agents") / "tasks.widget.json"


@pytest.fixture
def umask():
    """Run the test under umask 027, and put the previous umask back afterwards."""
    previous = os.umask(0o027)
    yield 0o027
    os.umask(previous)


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps no POSIX mode bits")
def test_an_existing_task_list_and_widget_keep_their_mode(project):
    # Given both files present with mode 0644
    for name in (TASK_LIST, WIDGET):
        (project / name).write_text("", encoding="utf-8")
        os.chmod(project / name, 0o644)

    # When
    run(project, "taskcreated", payload=task("task-001", "Implement auth"))

    # Then
    assert (mode(project / TASK_LIST), mode(project / WIDGET)) == (0o644, 0o644)


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps no POSIX mode bits")
def test_a_new_task_list_and_widget_follow_the_umask(project, umask):
    # When
    run(project, "taskcreated", payload=task("task-001", "Implement auth"))

    # Then
    expected = 0o666 & ~umask
    assert (mode(project / TASK_LIST), mode(project / WIDGET)) == (expected, expected)


def load_hook():
    spec = importlib.util.spec_from_file_location("task_list_sync_under_test", TASK_LIST_SYNC_HOOK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    return module


def test_every_temporary_file_a_write_uses_is_git_ignored(project, monkeypatch):
    # Given the hook loaded in this process, with every replace it makes recorded
    hook = load_hook()
    monkeypatch.chdir(project)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    temporaries = []
    replace = os.replace

    def recording_replace(source, target):
        temporaries.append(Path(source).relative_to(project.resolve()).as_posix())
        replace(source, target)

    monkeypatch.setattr(hook.os, "replace", recording_replace)

    # When
    hook._record("taskcreated", task("task-001", "Implement auth"))

    # Then a file left behind by a killed write never shows up as untracked
    ignored = run_bounded(
        ["git", "check-ignore", "--no-index", *temporaries], capture_output=True, text=True, cwd=str(REPO_ROOT)
    )
    assert len(temporaries) == 2 and sorted(ignored.stdout.splitlines()) == sorted(temporaries)


def test_one_event_places_the_project_root_once(project, monkeypatch):
    # Given the hook loaded in this process, with every lookup of the session's project counted
    hook = load_hook()
    monkeypatch.chdir(project)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    lookups = []
    lookup = hook._project_directory

    def counting_lookup():
        lookups.append(True)

        return lookup()

    monkeypatch.setattr(hook, "_project_directory", counting_lookup)

    # When one event reads the list and writes both the list and the widget
    hook._record("taskcreated", task("task-001", "Implement auth"))

    # Then the root was placed once and both files landed under it
    assert len(lookups) == 1
    assert lines(project) == ["- [open] `task-001`: Implement auth"]
    assert (project / WIDGET).is_file()


def test_a_stray_opencode_hooks_folder_leaves_the_widget_in_agents(tmp_path):
    # Given a project of the .agents layout that also holds a stray .opencode/hooks folder
    project = tmp_path / "project"
    installed = install_project_copy(project, ".agents")
    (project / ".opencode" / "hooks").mkdir(parents=True)

    # When
    result = run_project_copy(installed, project, project)

    # Then the widget stays where the .agents layout ignores it
    assert result.returncode == 0, result.stderr
    assert (project / ".agents" / "tasks.widget.json").is_file()
    assert not (project / ".opencode" / "tasks.widget.json").exists()


def test_a_project_with_only_the_agents_hooks_folder_keeps_the_widget_there(tmp_path):
    # Given hooks only in .agents and no .opencode folder
    project = tmp_path / "project"
    installed = install_project_copy(project, ".agents")

    # When
    result = run_project_copy(installed, project, project)

    # Then
    assert result.returncode == 0, result.stderr
    assert (project / ".agents" / "tasks.widget.json").is_file()
    assert not (project / ".opencode").exists()


def install_plugin_copy(home):
    """The hook as the hook-task-list-sync plugin installs it, in the Claude Code plugin cache."""
    folder = home / ".claude" / "plugins" / "cache" / "agent-standards" / "hook-task-list-sync" / "1.0.0"
    folder.mkdir(parents=True)
    installed = folder / TASK_LIST_SYNC_HOOK.name
    shutil.copy2(TASK_LIST_SYNC_HOOK, installed)

    return installed


def run_plugin_copy(installed, home, project, plugin_root=True):
    env = {key: value for key, value in os.environ.items() if key not in ("XDG_STATE_HOME", "CLAUDE_PLUGIN_ROOT")}
    env.update({"HOME": str(home), "USERPROFILE": str(home), "CLAUDE_PROJECT_DIR": str(project)})

    if plugin_root:
        env["CLAUDE_PLUGIN_ROOT"] = str(installed.parent)

    return run_bounded(
        [HOOK_PYTHON, str(installed), "--event", "taskcreated", "--format", "claude"],
        input=json.dumps({**task("task-001", "Plugin task"), "hook_event_name": "TaskCreated"}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(project),
        env=env,
    )


def test_a_plugin_copy_writes_the_list_into_the_session_project_and_never_its_cache(tmp_path):
    # Given a project that imported no hooks, served by the plugin copy
    home = tmp_path / "home"
    installed = install_plugin_copy(home)
    project = tmp_path / "work" / "project"
    project.mkdir(parents=True)

    # When
    result = run_plugin_copy(installed, home, project)

    # Then
    assert result.returncode == 0, result.stderr
    assert "Plugin task" in (project / TASK_LIST).read_text(encoding="utf-8")
    assert sorted(p.name for p in installed.parent.iterdir()) == [TASK_LIST_SYNC_HOOK.name]
    assert not (installed.parents[1] / TASK_LIST).exists()


def test_a_plugin_copy_stands_down_when_the_project_wiring_runs_the_hook(tmp_path):
    # Given a project whose own .claude/settings.json runs the hook on TaskCreated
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

    # When
    result = run_plugin_copy(installed, home, project)

    # Then the project's own copy is left to write the list
    assert result.returncode == 0, result.stderr
    assert not (project / TASK_LIST).exists()
