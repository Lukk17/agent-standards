"""The Plan section of task_list_sync.py: the plan an agent's own plan tool shows, mirrored step by step.

Two tools feed it on PostToolUse, each step mapped pending to open,
in_progress to in progress and completed to done, with ids step-1, step-2 in
order:

- The Claude desktop app's mcp__ccd_turn__update_plan. An `items` list of
  `content` and `status` replaces the plan. A call without `items` is a delta
  applied to the plan already in the file, in this order: `advance: true`
  makes the first in-progress step done and starts the first pending step
  after it, or the first pending step when none was in progress; `done:
  [n, ...]` makes those 1-based steps done; `start: n` makes that step in
  progress. `advance: false` advances nothing and keeps `done` and `start`.
  Nothing is demoted: after `{"done": [3], "start": 4}` with step 1 running,
  the app itself answers "Plan updated: steps 1, 4 of 7 are in progress".
- Codex's update_plan, whose `plan` list of `step` and `status` always
  replaces the plan (UpdatePlanArgs in codex-rs/protocol/src/plan_tool.rs,
  https://github.com/openai/codex; PostToolUse matches it by name,
  https://developers.openai.com/codex/hooks, "Tool coverage").

A call the app refused reaches PostToolUseFailure, not PostToolUse ("an MCP
tool returned an error result", https://code.claude.com/docs/en/hooks), so
every call seen here was applied. Malformed input, a delta with no plan to
apply to, and a call from inside a subagent, whose payload carries
`agent_id`, change nothing.

At Stop, when the plan's one in-progress step is its last step, that step is
written as done, because the desktop app's plan tool tells the model to
"leave the last step in_progress: the app checks it off when your turn ends
normally" (the tool's own description, which no public page carries).
"""

from typing import Any, List, Mapping, Optional, Sequence, Tuple

import _task_list_model as model
from _task_list_model import Change, Item, TaskList

DESKTOP_PLAN_TOOL = "mcp__ccd_turn__update_plan"

CODEX_PLAN_TOOL = "update_plan"

PLAN_STATUS = {"pending": model.OPEN, "in_progress": model.IN_PROGRESS, "completed": model.DONE}

PLAN_ID_PREFIX = "step-"

SUBAGENT_KEYS = ("agent_id", "agentId")

# The list key and the step text key of each plan tool's full list.
FULL_LIST_KEYS = {DESKTOP_PLAN_TOOL: ("items", "content"), CODEX_PLAN_TOOL: ("plan", "step")}


def _step_id(position: int) -> str:
    return PLAN_ID_PREFIX + str(position)


def running(plan: Sequence[Item]) -> List[int]:
    """The indexes of the steps in progress, in order."""
    return [index for index, step in enumerate(plan) if step.status == model.IN_PROGRESS]


def _full_plan(steps: Any, text_key: str) -> Optional[Tuple[Item, ...]]:
    """The plan a full list names, or None when any step is malformed."""
    if not isinstance(steps, list):
        return None

    plan = []

    for position, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            return None

        content = model.field(step, text_key)
        status = PLAN_STATUS.get(step.get("status")) if isinstance(step.get("status"), str) else None

        if not content or status is None:
            return None

        plan.append(Item(status, _step_id(position), content))

    return tuple(plan)


def _is_step_number(value: Any, count: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= count


def _first_open(plan: Sequence[Item], after: int) -> int:
    """The index of the first pending step after the index given, or -1."""
    for index in range(after + 1, len(plan)):
        if plan[index].status == model.OPEN:
            return index

    return -1


def _advanced(plan: List[Item]) -> None:
    """Close the first in-progress step and start the first pending step after it, as the app does."""
    current = running(plan)
    closed = current[0] if current else -1

    if closed >= 0:
        plan[closed] = plan[closed]._replace(status=model.DONE)

    following = _first_open(plan, closed)

    if following >= 0:
        plan[following] = plan[following]._replace(status=model.IN_PROGRESS)


def _plan_delta(stored: Tuple[Item, ...], tool_input: Mapping[str, Any]) -> Optional[Tuple[Item, ...]]:
    """The stored plan with the delta applied, or None when the delta is malformed, empty, or there is no plan."""
    advance, done, start = tool_input.get("advance"), tool_input.get("done"), tool_input.get("start")
    count = len(stored)

    if not count or (advance is not None and not isinstance(advance, bool)):
        return None

    if start is not None and not _is_step_number(start, count):
        return None

    if done is not None and not (isinstance(done, list) and all(_is_step_number(number, count) for number in done)):
        return None

    if advance is not True and not done and start is None:
        return None

    plan = list(stored)

    if advance is True:
        _advanced(plan)

    for number in done or ():
        plan[number - 1] = plan[number - 1]._replace(status=model.DONE)

    if start is not None:
        plan[start - 1] = plan[start - 1]._replace(status=model.IN_PROGRESS)

    return tuple(plan)


def plan_change(payload: Mapping[str, Any]) -> Optional[Tuple[Change, bool]]:
    """The change one plan tool call makes and whether it may start a list, or None for a call it ignores.

    A full list may start one. A delta only applies to a plan already stored.
    """
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input")

    if tool not in FULL_LIST_KEYS or not isinstance(tool_input, dict) or any(payload.get(key) for key in SUBAGENT_KEYS):
        return None

    list_key, text_key = FULL_LIST_KEYS[tool]

    if list_key in tool_input or tool == CODEX_PLAN_TOOL:
        plan = _full_plan(tool_input.get(list_key), text_key)

        return None if plan is None else ((lambda stored: stored._replace(plan=plan)), True)

    def delta(stored: TaskList) -> Optional[TaskList]:
        changed = _plan_delta(stored.plan, tool_input)

        return None if changed is None else stored._replace(plan=changed)

    return delta, False


def close_last_step(stored: TaskList) -> Optional[TaskList]:
    """The list with its plan's last step done when that step is the only one in progress, else None."""
    plan = stored.plan

    if not plan or running(plan) != [len(plan) - 1]:
        return None

    return stored._replace(plan=plan[:-1] + (plan[-1]._replace(status=model.DONE),))
