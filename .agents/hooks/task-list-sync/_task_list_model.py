"""The task list file of task_list_sync.py: its items, how it is read and how it is written.

The file holds two sections, each line in the same shape:

    ### Plan

    - [done] `step-1`: Read the ticket
    - [in progress] `step-2`: Fix the parser

    ### Tasks

    - [open] `1`: Implement user authentication

Statuses are open, in progress, done, and blocked. The identifier is written
inside backticks so that an id carrying a colon still reads back as one field,
a bare id with no colon still parses, and an id holding a backtick is refused
rather than written. A task line before any heading counts as a task, and
anything that is not a task line is dropped on the next write.
"""

import re
from typing import Any, Callable, List, Mapping, NamedTuple, Optional, Tuple

OPEN = "open"
IN_PROGRESS = "in progress"
DONE = "done"
BLOCKED = "blocked"

STATUSES = (OPEN, IN_PROGRESS, DONE, BLOCKED)

UNFINISHED = (OPEN, IN_PROGRESS)

ID_DELIMITER = "`"

PLAN_HEADING = "### Plan"

TASKS_HEADING = "### Tasks"

# The id is read out of backticks first, which is how this hook writes it, and
# out of a bare run with no colon in it second, which is how an older or a
# hand-written line spells it.
TASK_LINE_RE = re.compile(
    r"^- \[(?P<status>"
    + "|".join(STATUSES)
    + r")\] (?:`(?P<quoted>[^`]+)`|(?P<bare>[^:`]+)): ?(?P<subject>.*)$"
)


class Item(NamedTuple):
    """One line of the list."""

    status: str
    item_id: str
    subject: str


class TaskList(NamedTuple):
    """The whole file: the plan, then the Task-tool items."""

    plan: Tuple[Item, ...]
    tasks: Tuple[Item, ...]


EMPTY = TaskList((), ())

# One event's effect on a chat's list: the new list, or None for no change.
Change = Callable[[TaskList], Optional[TaskList]]


def field(payload: Mapping[str, Any], key: str) -> str:
    """The string at key with its whitespace collapsed, or "" for anything that is not a string."""
    value = payload.get(key)

    if not isinstance(value, str):
        return ""

    return " ".join(value.split())


def parse_line(line: str) -> Optional[Item]:
    match = TASK_LINE_RE.match(line)

    if not match:
        return None

    item_id = match.group("quoted") or match.group("bare")

    return Item(match.group("status"), item_id.strip(), match.group("subject").strip())


def parse_list(text: str) -> TaskList:
    """Read both sections."""
    plan: List[Item] = []
    tasks: List[Item] = []
    section = tasks

    for line in text.splitlines():
        heading = line.strip()

        if heading == PLAN_HEADING:
            section = plan
            continue

        if heading == TASKS_HEADING:
            section = tasks
            continue

        item = parse_line(line)

        if item is not None:
            section.append(item)

    return TaskList(tuple(plan), tuple(tasks))


def entry(item: Item) -> str:
    return "- [" + item.status + "] " + ID_DELIMITER + item.item_id + ID_DELIMITER + ": " + item.subject


def render(task_list: TaskList) -> str:
    blocks = []

    for heading, items in ((PLAN_HEADING, task_list.plan), (TASKS_HEADING, task_list.tasks)):
        if items:
            blocks.append(heading + "\n\n" + "\n".join(entry(item) for item in items) + "\n")

    return "\n".join(blocks)
