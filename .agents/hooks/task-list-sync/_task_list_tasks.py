"""The Tasks section of task_list_sync.py: the Task-tool items and the runner's tool todos.

Claude Code sends three things the section is built from. TaskCreated writes
the task open. TaskCompleted writes it done. A TaskUpdate call on
PostToolUse, whose `tool_input` carries `taskId` and `status`, writes the
status it names into a task already listed, pending as open, in_progress as
in progress and completed as done, and `deleted` takes the task off the list
(measured on Claude Code 2.1.351; "Claude deletes a todo it no longer needs by
setting `status: "deleted"` in a `TaskUpdate` call", and "Claude Code repairs
some close-but-incorrect key names before execution, mapping `id` or `task_id`
to `taskId`", https://code.claude.com/docs/en/agent-sdk/todo-tracking).

A subagent shares the main thread's task list and its events carry
`agent_id` (measured on Claude Code 2.1.351: a subagent's TaskCreate took the
next id of the main thread's list, and the main thread's TaskList showed it).
So a task a subagent creates is not written, because it is the subagent's own
work and must never hold the main thread's turn open, while a subagent's
update or completion of a task already listed is written, because that task
is the main thread's.

On the plain runner format, a tool call whose name holds "todo" and whose
input carries a `todos` list updates the same section, matched by id or
subject.
"""

import re
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

import _task_list_model as model
from _task_list_model import Change, Item, TaskList

TASK_UPDATE_TOOL = "TaskUpdate"

TASK_ID_KEYS = ("taskId", "task_id", "id")

UPDATE_STATUS = {"pending": model.OPEN, "in_progress": model.IN_PROGRESS, "completed": model.DONE}

DELETED = "deleted"

RECORDED_STATUS = {"taskcreated": model.OPEN, "taskcompleted": model.DONE}

SUBAGENT_KEYS = ("agent_id", "agentId")


def _from_subagent(payload: Mapping[str, Any]) -> bool:
    return any(payload.get(key) for key in SUBAGENT_KEYS)


def _usable_id(task_id: str) -> bool:
    return bool(task_id) and model.ID_DELIMITER not in task_id


def _upsert(items: Sequence[Item], item: Item, create: bool) -> Optional[Tuple[Item, ...]]:
    """Replace the item with the same id in place, keeping its subject when none is sent, or append it when create
    is set. None when the id is not listed and create is not set."""
    result = list(items)

    for index, known in enumerate(result):
        if known.item_id == item.item_id:
            result[index] = item._replace(subject=item.subject or known.subject)
            return tuple(result)

    return tuple(result) + (item,) if create else None


def _changed_tasks(stored: TaskList, tasks: Optional[Tuple[Item, ...]]) -> Optional[TaskList]:
    """The list with its new tasks, or None when nothing changed, so an event that repeats another writes nothing."""
    return None if tasks is None or tasks == stored.tasks else stored._replace(tasks=tasks)


def task_event_change(event: str, payload: Mapping[str, Any]) -> Optional[Tuple[Change, bool]]:
    """The change a TaskCreated or TaskCompleted event makes and whether it may start a list, or None for one it
    ignores."""
    task_id = model.field(payload, "task_id")
    status = RECORDED_STATUS.get(event)
    subagent = _from_subagent(payload)

    if status is None or not _usable_id(task_id) or (subagent and status == model.OPEN):
        return None

    item = Item(status, task_id, model.field(payload, "task_subject"))

    return (lambda stored: _changed_tasks(stored, _upsert(stored.tasks, item, create=not subagent))), not subagent


def _removed(items: Sequence[Item], task_id: str) -> Optional[Tuple[Item, ...]]:
    kept = tuple(item for item in items if item.item_id != task_id)

    return None if len(kept) == len(items) else kept


def task_update_change(payload: Mapping[str, Any]) -> Optional[Tuple[Change, bool]]:
    """The change a TaskUpdate call makes to a task already listed, which never starts a list, or None for a call it
    ignores."""
    tool_input = payload.get("tool_input")

    if payload.get("tool_name") != TASK_UPDATE_TOOL or not isinstance(tool_input, dict):
        return None

    task_id = next((model.field(tool_input, key) for key in TASK_ID_KEYS if model.field(tool_input, key)), "")
    status = tool_input.get("status")

    if not _usable_id(task_id) or not isinstance(status, str):
        return None

    if status == DELETED:
        return (lambda stored: _changed_tasks(stored, _removed(stored.tasks, task_id))), False

    if status not in UPDATE_STATUS:
        return None

    item = Item(UPDATE_STATUS[status], task_id, "")

    return (lambda stored: _changed_tasks(stored, _upsert(stored.tasks, item, create=False))), False


def _slug(text: str) -> str:
    """Stable id from a subject when the tool list carries no ids."""
    out = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")

    return out[:48] or "task"


def _tool_status(status: str) -> str:
    name = " ".join(status.split()).lower().replace("_", " ").replace("-", " ")

    if name in ("in progress", "inprogress"):
        return model.IN_PROGRESS

    if name in ("completed", "complete", "done"):
        return model.DONE

    if name in ("blocked", "cancelled", "canceled"):
        return model.BLOCKED

    return model.OPEN


def _apply_todos(tasks: Sequence[Item], todos: Sequence[Any]) -> Tuple[Item, ...]:
    """Bridge live tool todos into the Tasks section, matched by id or by subject."""
    result = list(tasks)
    known: Dict[str, int] = {}

    for index, item in enumerate(result):
        known[item.item_id] = index
        known[item.subject] = index

    for todo in todos:
        if not isinstance(todo, dict):
            continue

        subject = model.field(todo, "content") or model.field(todo, "subject")
        raw_id = model.field(todo, "id") or model.field(todo, "task_id")

        if not subject and not raw_id:
            continue

        task_id = raw_id or _slug(subject)

        if model.ID_DELIMITER in task_id:
            continue

        item = Item(_tool_status(str(todo.get("status", ""))), task_id, subject or task_id)
        at = known.get(task_id, known.get(subject, -1))

        if at < 0:
            result.append(item)
            known[task_id] = len(result) - 1
        else:
            result[at] = item

    return tuple(result)


def todos_change(todos: Sequence[Any]) -> Change:
    return lambda stored: stored._replace(tasks=_apply_todos(stored.tasks, todos))
