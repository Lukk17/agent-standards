"""The Tasks section of .agents/hooks/task-list-sync/: TaskCreated, TaskCompleted and every TaskUpdate call.

The payloads match what Claude Code 2.1.351 sent a hook: TaskCreated and
TaskCompleted with `task_id` and `task_subject`, and PostToolUse on TaskUpdate
with `tool_input` holding `taskId` and `status`, each with `agent_id` when a
subagent made the call.
"""

import pytest

from tests.task_list_sync_support import (
    SESSION,
    data,
    lines,
    project,
    run,
    stop,
    task,
    task_update,
    write_list,
)


def test_a_completed_task_is_written_as_done(project, data):
    run(project, data, "taskcreated", task("task-001", "Implement auth"))

    run(project, data, "taskcompleted", task("task-001", "Implement auth"))

    assert lines(data) == ["- [done] `task-001`: Implement auth"]


def test_completing_the_middle_task_changes_its_line_in_place_and_duplicates_nothing(project, data):
    for index in range(1, 4):
        run(project, data, "taskcreated", task("task-00" + str(index), "Job " + str(index)))

    run(project, data, "taskcompleted", task("task-002", "Job 2"))

    assert lines(data) == [
        "- [open] `task-001`: Job 1",
        "- [done] `task-002`: Job 2",
        "- [open] `task-003`: Job 3",
    ]


def test_a_completion_without_a_subject_keeps_the_recorded_one(project, data):
    run(project, data, "taskcreated", task("task-001", "Implement auth"))

    run(project, data, "taskcompleted", {"session_id": SESSION, "task_id": "task-001"})

    assert lines(data) == ["- [done] `task-001`: Implement auth"]


def test_a_subject_is_flattened_to_one_line(project, data):
    run(project, data, "taskcreated", task("task-001", "Implement\nauth   and   login"))

    assert lines(data) == ["- [open] `task-001`: Implement auth and login"]


@pytest.mark.parametrize("status,written", [("in_progress", "in progress"), ("completed", "done"), ("pending", "open")])
def test_a_task_update_writes_the_status_it_names_to_the_listed_task(project, data, status, written):
    run(project, data, "taskcreated", task("1", "Implement auth"))
    run(project, data, "posttooluse", task_update("1", "in_progress"))

    code, out, err = run(project, data, "posttooluse", task_update("1", status))

    assert (code, out, err) == (0, "", "")
    assert lines(data) == ["- [" + written + "] `1`: Implement auth"]


@pytest.mark.parametrize("key", ["taskId", "task_id", "id"])
def test_a_task_update_finds_the_task_under_each_id_key_claude_code_accepts(project, data, key):
    run(project, data, "taskcreated", task("1", "Implement auth"))

    run(project, data, "posttooluse", task_update("1", "in_progress", key=key))

    assert lines(data) == ["- [in progress] `1`: Implement auth"]


def test_a_deleted_task_leaves_the_list_and_the_next_stop_allows(project, data):
    run(project, data, "taskcreated", task("1", "Dropped work"))
    run(project, data, "taskcreated", task("2", "Kept work"))
    run(project, data, "taskcompleted", task("2", "Kept work"))

    run(project, data, "posttooluse", task_update("1", "deleted"))

    assert lines(data) == ["- [done] `2`: Kept work"]
    assert run(project, data, "stop", stop()) == (0, "", "")


@pytest.mark.parametrize(
    "payload",
    [
        task_update("9", "in_progress"),
        task_update("9", "deleted"),
        task_update("1", "archived"),
        task_update("1", None),
        task_update("", "completed"),
        task_update("1`x", "completed"),
        {**task_update("1", "completed"), "tool_input": "not an object"},
        {**task_update("1", "completed"), "tool_name": "TaskList"},
    ],
    ids=["unknown-id", "unknown-id-deleted", "unknown-status", "no-status", "no-id", "id-with-the-delimiter", "input-not-an-object", "another-task-tool"],
)
def test_a_task_update_that_names_no_listed_task_or_no_known_status_changes_nothing(project, data, payload):
    run(project, data, "taskcreated", task("1", "Implement auth"))

    assert run(project, data, "posttooluse", payload) == (0, "", "")
    assert lines(data) == ["- [open] `1`: Implement auth"]


def test_a_task_update_in_a_chat_with_no_list_creates_nothing(project, data):
    assert run(project, data, "posttooluse", task_update("1", "in_progress")) == (0, "", "")
    assert not data.exists()


def test_a_task_a_subagent_creates_is_never_written_and_never_blocks_the_main_thread(project, data):
    run(project, data, "taskcreated", task("1", "Subagent's own work", agent_id="a-1", agent_type="python-pro"))

    assert not data.exists()
    assert run(project, data, "stop", stop()) == (0, "", "")


def test_a_subagent_completing_a_listed_task_closes_it_because_the_list_is_shared(project, data):
    run(project, data, "taskcreated", task("1", "Main thread's work"))

    run(project, data, "taskcompleted", task("1", "Main thread's work", agent_id="a-1"))

    assert lines(data) == ["- [done] `1`: Main thread's work"]


def test_a_subagent_updating_a_listed_task_writes_the_status(project, data):
    run(project, data, "taskcreated", task("1", "Main thread's work"))

    run(project, data, "posttooluse", task_update("1", "in_progress", agent_id="a-1"))

    assert lines(data) == ["- [in progress] `1`: Main thread's work"]


def test_a_subagent_completing_its_own_unlisted_task_writes_nothing(project, data):
    run(project, data, "taskcreated", task("1", "Main thread's work"))

    run(project, data, "taskcompleted", task("2", "Subagent's own work", agent_id="a-1"))

    assert lines(data) == ["- [open] `1`: Main thread's work"]


def test_an_id_carrying_a_colon_is_closed_rather_than_duplicated(project, data):
    run(project, data, "taskcreated", task("feat:001", "Implement auth"))
    run(project, data, "taskcompleted", task("feat:001", "Implement auth"))

    assert lines(data) == ["- [done] `feat:001`: Implement auth"]
    assert run(project, data, "stop", {"session_id": SESSION}) == (0, "", "")


def test_an_id_carrying_the_delimiter_is_refused(project, data):
    assert run(project, data, "taskcreated", task("feat`001", "Implement auth")) == (0, "", "")
    assert not data.exists()


def test_a_bare_id_written_without_backticks_is_matched_and_rewritten_delimited(project, data):
    write_list(data, "- [open] task-001: Implement auth\n")

    run(project, data, "taskcompleted", task("task-001", "Implement auth"))

    assert lines(data) == ["- [done] `task-001`: Implement auth"]


def test_an_event_without_a_task_id_writes_nothing(project, data):
    assert run(project, data, "taskcreated", {"session_id": SESSION, "task_subject": "No identity"}) == (0, "", "")
    assert not data.exists()
