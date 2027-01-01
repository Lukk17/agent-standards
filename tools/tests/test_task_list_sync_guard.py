"""SessionStart and PreCompact put this chat's list back, and Stop blocks once while a Task-tool item is unfinished."""

import json

import pytest

from tests.task_list_sync_support import (
    OTHER_SESSION,
    SESSION,
    context,
    data,
    plan,
    project,
    run,
    steps,
    stop,
    task,
    write_list,
)


def test_session_start_after_a_compaction_injects_the_plan_and_the_tasks(project, data):
    run(project, data, "posttooluse", plan(steps(("Read", "completed"), ("Fix", "in_progress"))))
    run(project, data, "taskcreated", task("1", "Implement auth"))

    code, out, err = run(project, data, "sessionstart", {"session_id": SESSION, "source": "compact"})

    assert (code, err) == (0, "")
    assert context(out).splitlines() == [
        "This chat's task list holds:",
        "Plan:",
        "- [done] `step-1`: Read",
        "- [in progress] `step-2`: Fix",
        "Tasks:",
        "- [open] `1`: Implement auth",
    ]


@pytest.mark.parametrize("fmt", ["claude", "codex"])
@pytest.mark.parametrize("event,name", [("sessionstart", "SessionStart"), ("precompact", "PreCompact")])
def test_the_injection_names_the_event_under_hook_specific_output(project, data, fmt, event, name):
    run(project, data, "taskcreated", task("task-001", "Implement auth"))

    _code, out, _err = run(project, data, event, {"session_id": SESSION}, fmt=fmt)

    assert json.loads(out)["hookSpecificOutput"]["hookEventName"] == name


def test_the_copilot_format_is_no_longer_served(project, data):
    run(project, data, "taskcreated", task("task-001", "Implement auth"))

    assert run(project, data, "sessionstart", {"session_id": SESSION}, fmt="copilot") == (0, "", "")


def test_session_start_injects_nothing_of_another_chat_s_list(project, data):
    run(project, data, "taskcreated", task("1", "Another chat's work", session=OTHER_SESSION))

    assert run(project, data, "sessionstart", {"session_id": SESSION, "source": "startup"}) == (0, "", "")


def test_injection_is_silent_when_the_list_holds_no_task_line(project, data):
    write_list(data, "\n\n   \n### Plan\n\n")

    assert run(project, data, "sessionstart", {"session_id": SESSION}) == (0, "", "")


def test_injection_is_rebuilt_from_task_lines_and_drops_prose_and_a_stray_secret(project, data):
    write_list(data, "Notes for this chat.\n- [open] task-001: Implement auth\nexport API_TOKEN=abc123\n")

    _code, out, _err = run(project, data, "sessionstart", {"session_id": SESSION})

    assert context(out).splitlines()[1:] == ["Tasks:", "- [open] `task-001`: Implement auth"]


def test_a_non_ascii_subject_survives_the_round_trip(project, data):
    run(project, data, "taskcreated", task("task-001", "Wdrożyć uwierzytelnianie zurück"))

    _code, out, _err = run(project, data, "sessionstart", {"session_id": SESSION})

    assert "Wdrożyć uwierzytelnianie zurück" in context(out)


def test_stop_is_never_blocked_over_another_chat_s_open_task(project, data):
    run(project, data, "taskcreated", task("1", "Another chat's work", session=OTHER_SESSION))

    assert run(project, data, "stop", stop()) == (0, "", "")


@pytest.mark.parametrize("status", ["open", "in progress"])
def test_stop_blocks_while_a_task_is_unfinished_and_names_it_with_its_status(project, data, status):
    write_list(data, "### Tasks\n\n- [" + status + "] `task-001`: Implement auth\n")

    code, out, err = run(project, data, "stop", stop())

    assert (code, err) == (0, "")
    assert json.loads(out)["decision"] == "block"
    assert "task-001 (" + status + ")" in json.loads(out)["reason"]


def test_stop_blocks_on_a_task_and_never_names_a_plan_step(project, data):
    run(project, data, "posttooluse", plan(steps(("Plan step", "in_progress"), ("Later", "pending"))))
    run(project, data, "taskcreated", task("7", "Tracked work"))

    _code, out, _err = run(project, data, "stop", stop())

    reason = json.loads(out)["reason"]
    assert "7 (open)" in reason
    assert "step-" not in reason


def test_stop_names_a_delimited_id_without_its_delimiters(project, data):
    write_list(data, "- [open] `feat:001`: Implement auth\n")

    _code, out, _err = run(project, data, "stop", {"session_id": SESSION})

    assert "feat:001 (open)" in json.loads(out)["reason"]


@pytest.mark.parametrize("status", ["done", "blocked"])
def test_stop_allows_once_nothing_is_unfinished(project, data, status):
    write_list(data, "- [" + status + "] task-001: Implement auth\n")

    assert run(project, data, "stop", {"session_id": SESSION}) == (0, "", "")


def test_stop_names_every_unfinished_task_and_no_finished_one(project, data):
    write_list(data, "- [open] task-001: One\n- [done] task-002: Two\n- [in progress] task-003: Three\n")

    _code, out, _err = run(project, data, "stop", {"session_id": SESSION})

    reason = json.loads(out)["reason"]
    assert "task-001" in reason
    assert "task-003" in reason
    assert "task-002" not in reason


def test_stop_allows_and_creates_nothing_when_this_chat_has_no_list(project, data):
    assert run(project, data, "stop", {"session_id": SESSION}) == (0, "", "")
    assert not data.exists()


def test_a_turn_a_stop_hook_already_continued_is_never_blocked_again(project, data):
    write_list(data, "- [open] task-001: Implement auth\n")

    assert run(project, data, "stop", {"session_id": SESSION, "stop_hook_active": True}) == (0, "", "")


RUNNING_SUBAGENT = {"id": "task-9", "type": "subagent", "status": "running", "description": "fix the build", "agent_type": "python-pro"}


def test_a_silent_turn_while_a_background_task_runs_may_end(project, data):
    write_list(data, "- [in progress] task-001: Fix the build\n")

    assert run(project, data, "stop", stop(last_assistant_message="", background_tasks=[RUNNING_SUBAGENT])) == (0, "", "")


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
def test_any_other_end_with_an_unfinished_task_still_blocks(project, data, fields):
    write_list(data, "- [in progress] task-001: Fix the build\n")

    code, out, err = run(project, data, "stop", {"session_id": SESSION, **fields})

    assert (code, err) == (0, "")
    assert json.loads(out)["decision"] == "block"


def test_a_line_that_is_not_a_task_never_counts_as_unfinished(project, data):
    write_list(data, "- [todo] task-001: Unknown status\nplain prose about open work\n")

    assert run(project, data, "stop", {"session_id": SESSION}) == (0, "", "")
