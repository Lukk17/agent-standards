"""The Plan section of .agents/hooks/task-list-sync/: the Claude desktop app's plan tool and Codex's update_plan.

Every delta case below mirrors what the desktop app answered for the same
call, read from its own result text, such as "Plan updated: steps 1, 4 of 7
are in progress".
"""

import pytest

from tests.task_list_sync_support import (
    CODEX_PLAN_TOOL,
    SESSION,
    codex_steps,
    data,
    lines,
    plan,
    project,
    run,
    sections,
    statuses,
    steps,
    stop,
    task,
)


def test_a_full_plan_is_written_in_order_with_its_statuses_mapped(project, data):
    code, out, err = run(project, data, "posttooluse", plan(steps(("Read the ticket", "completed"), ("Fix the parser", "in_progress"), ("Run the tests", "pending"))))

    assert (code, out, err) == (0, "", "")
    assert sections(data) == {
        "Plan": [
            "- [done] `step-1`: Read the ticket",
            "- [in progress] `step-2`: Fix the parser",
            "- [open] `step-3`: Run the tests",
        ]
    }


def test_a_full_plan_replaces_the_stored_plan_and_leaves_the_tasks_alone(project, data):
    run(project, data, "posttooluse", plan(steps(("Old one", "completed"), ("Old two", "in_progress"), ("Old three", "pending"))))
    run(project, data, "taskcreated", task("1", "Tracked work"))

    run(project, data, "posttooluse", plan({**steps(("New one", "in_progress")), "scope": "turn", "intro": "Starting over."}))

    assert sections(data) == {"Plan": ["- [in progress] `step-1`: New one"], "Tasks": ["- [open] `1`: Tracked work"]}


START_PLAN = steps(("One", "in_progress"), ("Two", "pending"), ("Three", "pending"), ("Four", "pending"))


@pytest.mark.parametrize(
    "delta,expected",
    [
        ({"advance": True}, ["done", "in progress", "open", "open"]),
        ({"done": [1]}, ["done", "open", "open", "open"]),
        ({"done": [1, 2]}, ["done", "done", "open", "open"]),
        ({"start": 3}, ["in progress", "open", "in progress", "open"]),
        ({"done": [1, 2], "start": 3}, ["done", "done", "in progress", "open"]),
        ({"done": [2], "start": 3}, ["in progress", "done", "in progress", "open"]),
        ({"done": [1, 2, 4], "start": 3}, ["done", "done", "in progress", "done"]),
        ({"advance": True, "done": [2], "start": 4}, ["done", "done", "open", "in progress"]),
        ({"advance": False, "done": [1], "start": 2}, ["done", "in progress", "open", "open"]),
        ({"advance": False, "start": 3}, ["in progress", "open", "in progress", "open"]),
    ],
    ids=[
        "advance",
        "done-one",
        "done-two",
        "start-keeps-the-running-step",
        "done-then-start",
        "done-and-start-keep-the-running-step",
        "done-out-of-order-then-start",
        "advance-then-done-then-start",
        "advance-false-keeps-done-and-start",
        "advance-false-keeps-start",
    ],
)
def test_a_plan_delta_is_applied_to_the_stored_plan_as_the_app_applies_it(project, data, delta, expected):
    run(project, data, "posttooluse", plan(START_PLAN))

    code, out, err = run(project, data, "posttooluse", plan(delta))

    assert (code, out, err) == (0, "", "")
    assert statuses(data) == expected
    assert [line.split(": ", 1)[1] for line in lines(data)] == ["One", "Two", "Three", "Four"]


@pytest.mark.parametrize(
    "stored,expected",
    [
        (("in_progress", "pending", "pending", "pending"), ["done", "in progress", "open", "open"]),
        (("completed", "pending", "in_progress", "pending"), ["done", "open", "done", "in progress"]),
        (("in_progress", "in_progress", "pending", "pending"), ["done", "in progress", "in progress", "open"]),
        (("completed", "in_progress", "in_progress", "pending"), ["done", "done", "in progress", "in progress"]),
        (("completed", "completed", "pending", "pending"), ["done", "done", "in progress", "open"]),
        (("completed", "in_progress"), ["done", "done"]),
        (("completed", "completed"), ["done", "done"]),
    ],
    ids=[
        "one-running",
        "starts-the-first-pending-step-after-the-one-it-closes",
        "two-running-closes-the-first",
        "two-running-starts-the-pending-step-after-the-first",
        "none-running-starts-the-first-pending-step",
        "last-step-running-closes-the-plan",
        "every-step-done-changes-nothing",
    ],
)
def test_advance_closes_the_first_running_step_and_starts_the_next_pending_one(project, data, stored, expected):
    run(project, data, "posttooluse", plan(steps(*((str(number), status) for number, status in enumerate(stored, start=1)))))

    run(project, data, "posttooluse", plan({"advance": True}))

    assert statuses(data) == expected


def test_a_delta_with_no_stored_plan_writes_nothing(project, data):
    code, out, err = run(project, data, "posttooluse", plan({"advance": True}))

    assert (code, out, err) == (0, "", "")
    assert not data.exists()


@pytest.mark.parametrize(
    "tool_input",
    [
        {"advance": False},
        {"advance": 1},
        {"advance": "true"},
        {"done": []},
        {"done": 1},
        {"done": [0]},
        {"done": [5]},
        {"done": [True]},
        {"done": ["1"]},
        {"start": 9},
        {"start": True},
        {"start": "2"},
        {"advance": True, "start": 9},
        {"scope": "turn"},
        {"items": "not a list"},
        {"items": [{"content": "No status"}]},
        {"items": [{"content": "Odd status", "status": "blocked"}]},
        {"items": [{"status": "pending"}]},
        {"items": [{"content": "   ", "status": "pending"}]},
        {"items": ["a string"]},
        {"items": [{"content": "Fine", "status": "pending"}, {"content": "Bad", "status": ["pending"]}]},
        "not an object",
    ],
    ids=ascii,
)
def test_malformed_or_empty_plan_input_changes_nothing(project, data, tool_input):
    run(project, data, "posttooluse", plan(steps(("One", "completed"), ("Two", "in_progress"), ("Three", "pending"), ("Four", "pending"))))
    before = lines(data)

    code, out, err = run(project, data, "posttooluse", plan(tool_input))

    assert (code, out, err) == (0, "", "")
    assert lines(data) == before


@pytest.mark.parametrize(
    "payload",
    [
        plan(steps(("Subagent step", "in_progress")), agent_id="agent-1", agent_type="python-pro"),
        plan(steps(("Other tool", "in_progress")), tool="mcp__other__update_plan"),
        plan(steps(("Todo tool", "in_progress")), tool="TodoWrite"),
        plan(codex_steps(("Codex subagent step", "in_progress")), tool=CODEX_PLAN_TOOL, agent_id="agent-2"),
        plan(steps(("Desktop shape on Codex", "in_progress")), tool=CODEX_PLAN_TOOL),
    ],
    ids=["desktop-plan-from-a-subagent", "another-mcp-tool", "another-tool", "codex-plan-from-a-subagent", "codex-tool-with-the-desktop-shape"],
)
def test_a_plan_call_that_is_not_a_main_thread_plan_of_a_known_shape_is_ignored(project, data, payload):
    run(project, data, "posttooluse", payload)

    assert not data.exists()


def test_codex_s_update_plan_replaces_the_plan_in_order_with_its_statuses_mapped(project, data):
    run(project, data, "posttooluse", plan(codex_steps(("Old", "in_progress")), tool=CODEX_PLAN_TOOL), fmt="codex")

    code, out, err = run(project, data, "posttooluse", plan(codex_steps(("Read", "completed"), ("Fix", "in_progress"), ("Test", "pending")), tool=CODEX_PLAN_TOOL), fmt="codex")

    assert (code, out, err) == (0, "", "")
    assert sections(data) == {"Plan": ["- [done] `step-1`: Read", "- [in progress] `step-2`: Fix", "- [open] `step-3`: Test"]}


def test_stop_marks_the_plan_s_last_step_done_when_it_is_the_one_in_progress(project, data):
    run(project, data, "posttooluse", plan(steps(("One", "completed"), ("Two", "completed"), ("Three", "in_progress"))))

    result = run(project, data, "stop", stop())

    assert result == (0, "", "")
    assert statuses(data) == ["done", "done", "done"]


def test_stop_closes_the_last_step_after_an_advance_left_it_the_only_one_running(project, data):
    run(project, data, "posttooluse", plan(steps(("One", "completed"), ("Two", "in_progress"), ("Three", "pending"))))
    run(project, data, "posttooluse", plan({"advance": True}))

    run(project, data, "stop", stop())

    assert statuses(data) == ["done", "done", "done"]


@pytest.mark.parametrize(
    "stored",
    [
        (("One", "in_progress"), ("Two", "pending")),
        (("One", "completed"), ("Two", "in_progress"), ("Three", "in_progress")),
        (("One", "completed"), ("Two", "pending")),
    ],
    ids=["running-step-is-not-last", "two-running", "none-running"],
)
def test_stop_leaves_every_other_plan_as_it_is(project, data, stored):
    run(project, data, "posttooluse", plan(steps(*stored)))
    before = lines(data)

    run(project, data, "stop", stop())

    assert lines(data) == before


def test_stop_closes_the_last_step_even_on_a_turn_a_stop_hook_continued(project, data):
    run(project, data, "posttooluse", plan(steps(("One", "completed"), ("Two", "in_progress"))))

    run(project, data, "stop", {"session_id": SESSION, "stop_hook_active": True})

    assert statuses(data) == ["done", "done"]


def test_unfinished_plan_steps_waiting_for_the_user_never_block_a_stop(project, data):
    run(project, data, "posttooluse", plan(steps(("Ask the user", "in_progress"), ("Apply the answer", "pending"), ("Verify", "pending"))))

    assert run(project, data, "stop", stop(last_assistant_message="Which option?")) == (0, "", "")
