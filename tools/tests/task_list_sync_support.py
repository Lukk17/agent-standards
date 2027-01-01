"""Shared fixtures and helpers of the tests for .agents/hooks/task-list-sync/.

The hook is driven as a subprocess, because its contract is the process
contract: stdin payload, --event and --format flags, stdout shape, exit code.
Every run gets its own project folder and its own CLAUDE_PLUGIN_DATA folder,
because the hook keeps one list per chat under that folder and must never
write into the project. HOOK is the hook loaded in process, for the rules
that are pure functions or need a fault put in their way.
"""

import importlib.util
import json
import os
import time

import pytest

from tests.conftest import HOOK_PYTHON, TASK_LIST_SYNC_HOOK
from tests.process_tree import run_bounded

TASK_LIST = "tasks.md"
WIDGET = "tasks.widget.json"
LOCK = ".lock"
SESSION = "8f14e45f-ceea-467a-9575-6e0c0c0a1a01"
OTHER_SESSION = "c9f0f895-fb98-4b91-9d5e-1d9a1d9a1d02"
PLAN_TOOL = "mcp__ccd_turn__update_plan"
CODEX_PLAN_TOOL = "update_plan"
OLD_DAYS = 31
HOOK_FOLDER = TASK_LIST_SYNC_HOOK.parent
HOOK_FILES = sorted(path for path in HOOK_FOLDER.glob("*.py"))


@pytest.fixture
def project(tmp_path):
    """A throwaway project folder of the .agents layout, the working directory of every run."""
    folder = tmp_path / "project"
    (folder / ".agents" / "hooks").mkdir(parents=True)

    return folder


@pytest.fixture
def data(tmp_path):
    """The folder Claude Code would name in CLAUDE_PLUGIN_DATA."""
    return tmp_path / "plugin-data"


def environment(data, **extra):
    env = {key: value for key, value in os.environ.items() if key not in ("CLAUDE_PLUGIN_DATA", "CLAUDE_PROJECT_DIR")}

    if data is not None:
        env["CLAUDE_PLUGIN_DATA"] = str(data)

    env.update(extra)

    return env


def run(project, data, event, payload=None, fmt="claude", env=None, script=TASK_LIST_SYNC_HOOK):
    result = run_bounded(
        [HOOK_PYTHON, "-S", "-E", str(script), "--event", event, "--format", fmt],
        input=payload if isinstance(payload, str) else json.dumps(payload if payload is not None else {}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(project),
        env=env if env is not None else environment(data),
    )

    return result.returncode, result.stdout, result.stderr


def task(task_id, subject, session=SESSION, **extra):
    return {"session_id": session, "task_id": task_id, "task_subject": subject, **extra}


def task_update(task_id, status, session=SESSION, key="taskId", **extra):
    tool_input = {key: task_id, "status": status}

    return {"session_id": session, "hook_event_name": "PostToolUse", "tool_name": "TaskUpdate", "tool_input": tool_input, **extra}


def plan(tool_input, session=SESSION, tool=PLAN_TOOL, **extra):
    return {"session_id": session, "hook_event_name": "PostToolUse", "tool_name": tool, "tool_input": tool_input, **extra}


def steps(*pairs):
    return {"items": [{"content": content, "status": status} for content, status in pairs]}


def codex_steps(*pairs):
    return {"explanation": "Starting.", "plan": [{"step": text, "status": status} for text, status in pairs]}


def session_folder(data, session=SESSION):
    return data / "sessions" / session


def lines(data, session=SESSION):
    path = session_folder(data, session) / TASK_LIST

    if not path.is_file():
        return []

    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("- [")]


def statuses(data, session=SESSION):
    return [line.split("]")[0][3:] for line in lines(data, session)]


def sections(data, session=SESSION):
    """The file's task lines, grouped under the heading they sit under."""
    found = {}
    current = None

    for line in (session_folder(data, session) / TASK_LIST).read_text(encoding="utf-8").splitlines():
        if line.startswith("### "):
            current = line[4:]
            found[current] = []
        elif line.startswith("- ["):
            found[current].append(line)

    return found


def write_list(data, text, session=SESSION):
    folder = session_folder(data, session)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / TASK_LIST).write_text(text, encoding="utf-8")


def context(out):
    return json.loads(out)["hookSpecificOutput"]["additionalContext"]


def every_file(folder):
    return sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*"))


def stop(session=SESSION, **fields):
    return {"session_id": session, "last_assistant_message": "Done.", **fields}


def age(path, days):
    then = time.time() - days * 86400
    os.utime(path, (then, then))


def old_session(data, name, days=OLD_DAYS):
    folder = session_folder(data, name)
    folder.mkdir(parents=True)

    for entry in (TASK_LIST, WIDGET):
        (folder / entry).write_text("- [open] `1`: Old\n", encoding="utf-8")
        age(folder / entry, days)

    age(folder, days)

    return folder


def load_hook(path=TASK_LIST_SYNC_HOOK, name="task_list_sync_under_test"):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    return module


HOOK = load_hook()
