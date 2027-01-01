"""What each event does to a chat's list in task_list_sync.py.

Three modes, chosen with --event, and the format, chosen with --format as
claude, codex or plain. GitHub Copilot is wired to none of them, because no
Copilot hook hands over a task list or a plan in a documented shape: its
hooks reference lists the todo tool only by name, `update_todo`, with no
argument schema (https://docs.github.com/en/copilot/reference/hooks-reference,
"Tool names for hook matching").

Record (--event taskcreated, taskcompleted, posttooluse). Updates the file
from Claude Code's task events, its TaskUpdate and plan tool calls, and
Codex's update_plan calls. Prints nothing.

Inject (--event sessionstart, --event precompact). Prints this chat's list as
`additionalContext`, rebuilt from its task lines and never copied from the
file's raw text. Claude Code and Codex take it nested under
`hookSpecificOutput`. Only SessionStart delivers it, and the working path
after a compaction is SessionStart firing again with source "compact" in the
same session.

Guard (--event stop). First the plan's last step is closed as
_task_list_plan.py says. Then the guard blocks once when the Tasks section
still holds an open or an in-progress item, naming them. Plan steps never
block: the plan is the app's picture of the current turn, the app closes it
itself, and a pending step often waits for the user's answer, which the turn
must end to get. A Task-tool item is work the model chose to track and closes
with the task tool, so an unfinished one blocks. `stop_hook_active`
short-circuits the check so the block cannot loop. A turn that ends with no
text while background work runs is allowed too: the reply rules tell the
model to stay silent until every subagent and background task has finished,
so its items are rightly still in progress. Claude Code's Stop payload says
both, an empty `last_assistant_message` and a non-empty `background_tasks`
list (https://code.claude.com/docs/en/hooks, "Stop input"), and a payload that
carries neither field is checked as before. Claude Code and Codex take the
same flat `decision` and `reason` pair, so the guard has one shape and no
per-format branch.

--format plain is the runner contract. A todo call updates the list of the
envelope's `session_id`, and any other tool call refreshes the widget of a
chat that already has a list.
"""

import json
import sys
from typing import Any, List, Mapping

import _task_list_model as model
import _task_list_place as place_rules
import _task_list_plan as plans
import _task_list_store as store
import _task_list_tasks as tasks

FORMATS = ("claude", "codex")

EVENT_NAMES = {
    "taskcreated": "TaskCreated",
    "taskcompleted": "TaskCompleted",
    "posttooluse": "PostToolUse",
    "sessionstart": "SessionStart",
    "precompact": "PreCompact",
    "stop": "Stop",
}

INJECTED_EVENTS = ("sessionstart", "precompact")

INJECTION_HEAD = "This chat's task list holds:"

PLAN_LABEL = "Plan:"

TASKS_LABEL = "Tasks:"

GUARD_HEAD = "This chat's task list still holds unfinished tasks: "

GUARD_TAIL = (
    ". Mark each one completed with the task tool, or say which of them is still running "
    "or waits for the user, before finishing the turn."
)


def _unchanged(stored: Any) -> None:
    return None


def _emit_context(event: str, text: str) -> None:
    sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": EVENT_NAMES[event], "additionalContext": text}}))


def _injection(task_list: Any) -> str:
    """The text put back into context, rebuilt from the task lines alone."""
    parts = [INJECTION_HEAD]

    for label, items in ((PLAN_LABEL, task_list.plan), (TASKS_LABEL, task_list.tasks)):
        if items:
            parts.append(label)
            parts.extend(model.entry(item) for item in items)

    return "\n".join(parts)


def inject(event: str, payload: Mapping[str, Any]) -> int:
    """Put this chat's stored list back into context, or stay silent when it has none."""
    task_list = store.transact(place_rules.place_of(payload), _unchanged, create=False)

    if task_list != model.EMPTY:
        _emit_context(event, _injection(task_list))

    return 0


def _unfinished(items: Any) -> List[str]:
    return [item.item_id + " (" + item.status + ")" for item in items if item.status in model.UNFINISHED]


def _silent_while_work_runs(payload: Mapping[str, Any]) -> bool:
    """True for a turn that ended with no text while background tasks still run."""
    message = payload.get("last_assistant_message")
    background = payload.get("background_tasks")

    return isinstance(message, str) and not message.strip() and isinstance(background, list) and len(background) > 0


def guard(payload: Mapping[str, Any]) -> int:
    """Close the plan's last step when it is the one in progress, then block a turn that left tasks unfinished.

    The output takes no format argument because Claude Code and Codex take the
    same flat pair on `Stop`.
    """
    task_list = store.transact(place_rules.place_of(payload), plans.close_last_step, create=False)

    if payload.get("stop_hook_active") is True or _silent_while_work_runs(payload):
        return 0

    items = _unfinished(task_list.tasks)

    if items:
        sys.stdout.write(json.dumps({"decision": "block", "reason": GUARD_HEAD + ", ".join(items) + GUARD_TAIL}))

    return 0


def record(event: str, payload: Mapping[str, Any]) -> int:
    """Apply one task event or tool call to this chat's list, starting a list only where the change may."""
    if event == "posttooluse":
        found = plans.plan_change(payload) or tasks.task_update_change(payload)
    else:
        found = tasks.task_event_change(event, payload)

    if found is not None:
        store.transact(place_rules.place_of(payload), found[0], create=found[1])

    return 0


def runner_mode(payload: Mapping[str, Any]) -> int:
    """Plain runner: live todos update the list and the widget, any other call refreshes an existing widget."""
    tool = str(payload.get("tool_name", ""))
    tool_input = payload.get("tool_input")
    todos = tool_input.get("todos") if isinstance(tool_input, dict) else None
    place = place_rules.place_of(payload)

    if "todo" in tool.lower() and isinstance(todos, list) and todos:
        store.transact(place, tasks.todos_change(todos), create=True)
    else:
        store.transact(place, _unchanged, create=False)

    return 0
