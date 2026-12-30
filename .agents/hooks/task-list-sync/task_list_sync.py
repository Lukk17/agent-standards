#!/usr/bin/env python3
"""Keeps the task list on disk and puts it back in context.

The model's own task list lives only in the session, so a compaction loses it
and a finished turn can leave items open with nothing to show for them. This
hook mirrors it into TASK_LIST_NAME at the project root, one line per task:

    - [open] `task-001`: Implement user authentication

The identifier is written inside backticks so that an id carrying a colon,
which several trackers use, still reads back as one field. A line written
before that, or by hand, with a bare id is still parsed, but an id holding a
backtick is refused rather than written, because it would break the delimiter
and leave an item that can never be closed.

Statuses are open, in progress, done, and blocked. The hook itself writes only
open (on TaskCreated) and done (on TaskCompleted), because no task-updated
event exists on any surface today. The model writes the other two by editing
the file, which the preflight gate exempts from Rule A for this one path.

Three modes, chosen with --event, and an output shape chosen with --format:

Record (--event taskcreated, --event taskcompleted). Reads `task_id` and
`task_subject` out of the payload and upserts the matching line. Prints
nothing.

Inject (--event sessionstart, --event precompact). Prints the file as
`additionalContext` so the list survives a compaction. Claude Code and Codex
take it nested under `hookSpecificOutput`, Copilot takes it flat. Only
SessionStart actually delivers it on all three: none of the three documents
PreCompact as a delivery point, and the working path after a compaction is
SessionStart firing again with source "compact".

Guard (--event stop). Blocks once when the file still holds an open or an
in-progress item, naming them. `stop_hook_active` short-circuits the check so
the block cannot loop. A turn that ends with no text while background work
runs is allowed too: the reply rules tell the model to stay silent until every
subagent and background task has finished, so its items are rightly still in
progress. Claude Code's Stop payload says both, an empty
`last_assistant_message` and a non-empty `background_tasks` list
(https://code.claude.com/docs/en/hooks, "Stop input"), and a payload that
carries neither field is checked as before. Every format that has a stop event takes the same flat
`decision` and `reason` pair, Claude Code and Codex on `Stop` and Copilot on
`agentStop`, so the guard has one shape and no per-format branch.

--format plain is the runner contract, which this hook never applies to, so it
returns 0 before reading anything.

A target that is a link, is no regular file, or sits in a folder that resolves
outside the project is refused rather than written, and the refusal is named in
one stderr line, which no surface hands to the model at exit 0.

Every failure path allows: a broken hook must never break a session.
"""

import json
import os
import re
import stat
import sys
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Runner order. After the gate and the formatting check, both of which decide
# whether the call or the reply may stand at all.
HOOK_ORDER = 30

TASK_LIST_NAME = "tasks.md"

WIDGET_NAME = "tasks.widget.json"

# Where the user-level install in docs/GLOBAL_SETUP.md keeps the hooks
# directory, relative to the home directory.
GLOBAL_INSTALL_DIRECTORY = (".config", "agents")

# The project folders that can hold the hooks directory, in the order the widget
# prefers them: .agents, the folder every agent shares, then .opencode for a
# project that keeps every OpenCode file there and has no .agents/hooks.
PROJECT_INSTALL_DIRECTORIES = (".agents", ".opencode")

READ_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)

# A write goes through ".<name>.<random>.tmp" beside the file, which the
# shipped .gitignore lines cover as ".tasks.*.tmp".
TEMPORARY_PREFIX = "."
TEMPORARY_SUFFIX = ".tmp"

NEW_FILE_MODE = 0o666

DEFAULT_STATE_DIRECTORY = (".local", "state")

STATE_SUBDIRECTORY = "agents"

OPEN = "open"
IN_PROGRESS = "in progress"
DONE = "done"
BLOCKED = "blocked"

UNFINISHED = (OPEN, IN_PROGRESS)

FORMATS = ("claude", "codex", "copilot")

EVENT_NAMES = {
    "taskcreated": "TaskCreated",
    "taskupdated": "TaskUpdated",
    "taskcompleted": "TaskCompleted",
    "sessionstart": "SessionStart",
    "precompact": "PreCompact",
    "stop": "Stop",
}

RECORDED_STATUS = {"taskcreated": OPEN, "taskcompleted": DONE}

ID_DELIMITER = "`"

# The id is read out of backticks first, which is how this hook writes it, and
# out of a bare run with no colon in it second, which is how an older or a
# hand-written line spells it.
TASK_LINE_RE = re.compile(
    r"^- \[(?P<status>"
    + "|".join((OPEN, IN_PROGRESS, DONE, BLOCKED))
    + r")\] (?:`(?P<quoted>[^`]+)`|(?P<bare>[^:`]+)): ?(?P<subject>.*)$"
)

INJECTION_HEAD = "The task list mirrored in " + TASK_LIST_NAME + " at the project root holds:\n"

GUARD_HEAD = "The task list in " + TASK_LIST_NAME + " still holds unfinished items: "

GUARD_TAIL = (
    ". Update each one to done or blocked, or say which of them is still running, "
    "before finishing the turn."
)

# The one stderr line a refused write prints. Every wiring exits 0 here, and no
# surface hands the stderr of a hook that exits 0 to the model: the plugin
# runner reads stderr only on exit 2, the Codex and Copilot wirings send it to
# the null device, and Claude Code keeps it for its debug log.
REFUSED_HEAD = "task-list-sync: refused to write "
REFUSED_TAIL = ", not a regular file in place inside the project"


def _stdin_text() -> str:
    """Decode stdin as UTF-8 explicitly, never through the system code page."""
    return sys.stdin.buffer.read().decode("utf-8", errors="replace")


def _flag(argv: List[str], name: str) -> str:
    """Read one --flag value by hand.

    argparse exits 2 on a usage error and 2 is the deny code in the runner
    contract, so no hook in this directory may use it.
    """
    for index, token in enumerate(argv):
        if token == name and index + 1 < len(argv):
            return argv[index + 1]

        if token.startswith(name + "="):
            return token.split("=", 1)[1]

    return ""


def _state_directory(home: Path) -> Path:
    """$XDG_STATE_HOME/agents, where a relative value is ignored as the spec says."""
    configured = Path(os.environ.get("XDG_STATE_HOME", ""))
    base = configured if configured.is_absolute() else home.joinpath(*DEFAULT_STATE_DIRECTORY)
    directory = base / STATE_SUBDIRECTORY

    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

    return directory


def _project_directory() -> Path:
    """The session's project: CLAUDE_PROJECT_DIR when Claude Code names it, else the working directory."""
    named = os.environ.get(PROJECT_DIR_VARIABLE, "")

    return Path(named).resolve() if named else Path.cwd().resolve()


def _install_kind() -> Tuple[str, Path]:
    """Where this copy is installed: a project, the user-level install, or anywhere else.

    A project keeps the hook at <project>/.opencode/hooks/task-list-sync/ or
    <project>/.agents/hooks/task-list-sync/ and the user-level install at
    ~/.config/agents/hooks/task-list-sync/. Anywhere
    else, such as a Claude Code plugin cache, is "other", and the copy then
    serves the session's project the way the user-level copy does, so it never
    writes into its own folder.
    """
    script = Path(__file__).resolve()
    hooks, installed = script.parents[1], script.parents[2]

    if hooks.name != "hooks":
        return "other", installed

    try:
        if installed == Path.home().resolve().joinpath(*GLOBAL_INSTALL_DIRECTORY).resolve():
            return "global", installed
    except (OSError, RuntimeError):
        pass

    return ("project", installed) if installed.name in PROJECT_INSTALL_DIRECTORIES else ("other", installed)


@lru_cache(maxsize=1)
def _install_directory() -> Tuple[Path, Path]:
    """The root that holds the list and the directory that holds the widget.

    Every wiring moves to the project root before invoking a hook, so the
    session's project is the contract once it holds the hooks directory that
    proves it is a project root, and the widget sits in the project folder
    holding that directory, the first of PROJECT_INSTALL_DIRECTORIES that has
    one. Home is never a project, even when a linked
    ~/.agents gives it one. The user-level copy in ~/.config/agents/hooks, and
    a copy installed anywhere else, such as a Claude Code plugin cache, keep a
    non-project session's list and widget together in the start directory, or
    in the state directory when that is home. A project copy falls back to its
    own project, three folders up, and never to home. It is placed once per
    run, so every read and write of one event checks against the same root.
    """
    cwd = _project_directory()
    kind, installed = _install_kind()

    try:
        home = Path.home().resolve()
    except (OSError, RuntimeError):
        home = None

    if cwd != home:
        for name in PROJECT_INSTALL_DIRECTORIES:
            if (cwd / name / "hooks").is_dir():
                return cwd, cwd / name

    if kind == "project":
        root, widget_directory = installed.parent, installed
    else:
        root, widget_directory = cwd, cwd

    if home is not None and root == home:
        state = _state_directory(home)

        return state, state

    return root, widget_directory


def _project_root() -> Path:
    return _install_directory()[0]


def _task_list() -> Path:
    """The list's path at the project root."""
    return _project_root() / TASK_LIST_NAME


def _is_safe_target(path: Path, root: Path) -> bool:
    """True when path is absent or a regular file, and its folder resolves to where it sits under the resolved root.

    os.lstat never follows a link, so a link is refused here on its own,
    including on Windows, where os.O_NOFOLLOW does not exist.
    """
    try:
        if path.parent.resolve() != root.resolve() / path.parent.relative_to(root):
            return False

        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return True
    except (OSError, RuntimeError, ValueError):
        return False

    return stat.S_ISREG(mode)


def _read_lines(path: Path) -> List[str]:
    if not _is_safe_target(path, _project_root()):
        return []

    try:
        descriptor = os.open(path, READ_FLAGS)
    except FileNotFoundError:
        return []

    with os.fdopen(descriptor, "rb") as handle:
        return handle.read().decode("utf-8", errors="replace").splitlines()


def _current_umask() -> int:
    current = os.umask(0)
    os.umask(current)

    return current


def _target_mode(path: Path) -> int:
    """The mode path keeps, or the one a plain write would give a new file."""
    try:
        return stat.S_IMODE(os.lstat(path).st_mode)
    except FileNotFoundError:
        return NEW_FILE_MODE & ~_current_umask()


def _report_refused(path: Path) -> None:
    """Name a refused target in one stderr line, never failing the run over it."""
    shown = "".join(character if character.isprintable() else "?" for character in str(path))

    try:
        sys.stderr.buffer.write((REFUSED_HEAD + shown + REFUSED_TAIL + "\n").encode("utf-8", errors="replace"))
        sys.stderr.buffer.flush()
    except (OSError, ValueError, AttributeError):
        return


def _write_text(path: Path, text: str) -> None:
    """Replace path through a temporary file in its folder, so a link put there meanwhile is replaced, not followed."""
    if not _is_safe_target(path, _project_root()):
        _report_refused(path)
        return

    mode = _target_mode(path)
    descriptor, temporary = tempfile.mkstemp(
        prefix=TEMPORARY_PREFIX + path.name + ".", suffix=TEMPORARY_SUFFIX, dir=path.parent
    )

    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)

        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _parse(line: str) -> Optional[Tuple[str, str, str]]:
    match = TASK_LINE_RE.match(line)

    if not match:
        return None

    task_id = match.group("quoted") or match.group("bare")

    return match.group("status"), task_id.strip(), match.group("subject").strip()


def _entry(status: str, task_id: str, subject: str) -> str:
    return (
        "- [" + status + "] " + ID_DELIMITER + task_id + ID_DELIMITER + ": " + subject
    )


def _widget_path() -> Path:
    """Snapshot the tool task widget on mobile plus WebUI reads."""
    return _install_directory()[1] / WIDGET_NAME


def _sync_widget(lines: List[str]) -> None:
    """Mirror the tasks file into the widget snapshot from the same source.

    The widget file and the tasks file then show the same state after every
    change.
    """
    items = []
    done = 0
    total = 0

    for line in lines:
        parsed = _parse(line)

        if parsed is None:
            continue

        status, task_id, subject = parsed
        total += 1

        if status == DONE:
            done += 1

        items.append({"id": task_id, "status": status, "subject": subject})

    try:
        _write_text(_widget_path(), json.dumps({"total": total, "done": done, "items": items}, indent=2) + "\n")
    except Exception:
        return


def _field(payload: Dict[str, Any], key: str) -> str:
    value = payload.get(key)

    if not isinstance(value, str):
        return ""

    return " ".join(value.split())


def _record(event: str, payload: Dict[str, Any]) -> int:
    """Upsert one task line, keeping the stored subject when none is sent."""
    task_id = _field(payload, "task_id")

    if not task_id or ID_DELIMITER in task_id:
        return 0

    subject = _field(payload, "task_subject")
    status = RECORDED_STATUS[event]
    path = _task_list()
    lines = _read_lines(path)

    for index, line in enumerate(lines):
        parsed = _parse(line)

        if parsed is None or parsed[1] != task_id:
            continue

        lines[index] = _entry(status, task_id, subject or parsed[2])
        break
    else:
        lines.append(_entry(status, task_id, subject))

    _write_text(path, "\n".join(lines) + "\n")
    _sync_widget(lines)

    return 0


def _record_updated(payload: Dict[str, Any]) -> int:
    """Apply a TaskUpdated event, including in progress and blocked by hand."""
    task_id = _field(payload, "task_id")

    if not task_id or ID_DELIMITER in task_id:
        return 0

    subject = _field(payload, "task_subject")
    status = _field(payload, "task_status").lower() or _field(payload, "status").lower()

    if status not in (OPEN, IN_PROGRESS, DONE, BLOCKED):
        return 0

    path = _task_list()
    lines = _read_lines(path)

    for index, line in enumerate(lines):
        parsed = _parse(line)

        if parsed is None or parsed[1] != task_id:
            continue

        lines[index] = _entry(status, task_id, subject or parsed[2])
        break
    else:
        lines.append(_entry(status, task_id, subject))

    _write_text(path, "\n".join(lines) + "\n")
    _sync_widget(lines)

    return 0


def _emit_context(event: str, fmt: str, text: str) -> None:
    if fmt == "copilot":
        sys.stdout.write(json.dumps({"additionalContext": text}))
        return

    sys.stdout.write(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": EVENT_NAMES[event],
                    "additionalContext": text,
                }
            }
        )
    )


def _inject(event: str, fmt: str) -> int:
    """Put the stored list back into context, or stay silent when it is empty."""
    lines = _read_lines(_task_list())
    _sync_widget(lines)
    body = "\n".join(line for line in lines if _parse(line) is not None)

    if not body:
        return 0

    _emit_context(event, fmt, INJECTION_HEAD + body)

    return 0


def _unfinished(lines: List[str]) -> List[str]:
    items = []

    for line in lines:
        parsed = _parse(line)

        if parsed is not None and parsed[0] in UNFINISHED:
            items.append(parsed[1] + " (" + parsed[0] + ")")

    return items


def _silent_while_work_runs(payload: Dict[str, Any]) -> bool:
    """True for a turn that ended with no text while background tasks still run."""
    message = payload.get("last_assistant_message")
    background = payload.get("background_tasks")

    return isinstance(message, str) and not message.strip() and isinstance(background, list) and len(background) > 0


def _guard(payload: Dict[str, Any]) -> int:
    """Block a finished turn that left the list holding unfinished items.

    The output takes no format argument because every stop event that exists
    takes the same flat pair: Claude Code and Codex on `Stop`, and Copilot on
    `agentStop`, which documents `decision` and `reason` exactly as the other
    two spell them.
    """
    if payload.get("stop_hook_active") is True or _silent_while_work_runs(payload):
        return 0

    items = _unfinished(_read_lines(_task_list()))

    if not items:
        return 0

    reason = GUARD_HEAD + ", ".join(items) + GUARD_TAIL
    sys.stdout.write(json.dumps({"decision": "block", "reason": reason}))

    return 0


def _slug(text: str) -> str:
    """Stable id from a subject when the tool list carries no ids."""
    out = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")

    return out[:48] or "task"


def _tool_status(status: str) -> str:
    name = " ".join(status.split()).lower().replace("_", " ").replace("-", " ")

    if name in ("in progress", "inprogress", "in-progress"):
        return IN_PROGRESS

    if name in ("completed", "complete", "done"):
        return DONE

    if name in ("blocked", "cancelled", "canceled"):
        return BLOCKED

    return OPEN


def _sync_from_tool_todos(todos: Any) -> int:
    """Bridge live tool todos into the tasks file and the widget snapshot."""
    if not isinstance(todos, list) or not todos:
        return 0

    path = _task_list()
    lines = _read_lines(path)
    known: Dict[str, int] = {}

    for index, line in enumerate(lines):
        parsed = _parse(line)

        if parsed is not None:
            known[parsed[1]] = index
            known[parsed[2]] = index

    for item in todos:
        if not isinstance(item, dict):
            continue

        subject = _field(item, "content") or _field(item, "subject")
        raw_id = _field(item, "id") or _field(item, "task_id")

        if not subject and not raw_id:
            continue

        task_id = raw_id or _slug(subject)
        status = _tool_status(str(item.get("status", "")))
        line = _entry(status, task_id, subject or task_id)
        at = known.get(task_id, known.get(subject, -1))

        if at is None or at < 0:
            lines.append(line)
            known[task_id] = len(lines) - 1
        else:
            lines[at] = line

    try:
        _write_text(path, "\n".join(lines) + "\n")
    except Exception:
        return 0

    _sync_widget(lines)

    return 0


def _runner_mode(payload: Dict[str, Any]) -> int:
    """Plain runner: live todos update all three, other calls mirror hand edits."""
    try:
        tool = str(payload.get("tool_name", ""))
        tool_input = payload.get("tool_input")
        todos = tool_input.get("todos") if isinstance(tool_input, dict) else None

        if "todo" in tool.lower() and isinstance(todos, list) and todos:
            return _sync_from_tool_todos(todos)

        _sync_widget(_read_lines(_task_list()))
    except Exception:
        pass

    return 0


# A plugin copy of this hook stands down when the project's own Claude Code
# wiring already runs this same script for the same call, so one call never
# runs it twice. Claude Code exports CLAUDE_PLUGIN_ROOT and CLAUDE_PROJECT_DIR
# to a hook's process (https://code.claude.com/docs/en/hooks, "Reference
# scripts by path"). It stands down only on the claude format, only as a copy
# installed in the Claude Code plugin cache under CLAUDE_CONFIG_DIR or
# ~/.claude, only on a payload that names its event, for a wiring group of
# that event whose matcher takes the call's tool, and for a synchronous
# command hook that runs a script of the same name under the project's own
# .agents/hooks/ that exists and is not this very file. Anything else, or any
# doubt, runs the hook. The preflight gate never stands down: running it twice
# only repeats a deny. tools/tests/test_plugin_copy.py holds this block equal
# in every hook that carries it.
PLUGIN_ROOT_VARIABLE = "CLAUDE_PLUGIN_ROOT"
PROJECT_DIR_VARIABLE = "CLAUDE_PROJECT_DIR"
CONFIG_DIR_VARIABLE = "CLAUDE_CONFIG_DIR"
CLAUDE_HOME = ".claude"
PLUGIN_CACHE = ("plugins", "cache")
PROJECT_CLAUDE_WIRING = (".claude", "settings.json")
PROJECT_HOOK_PATH = r"\.agents/hooks/(?:[a-z0-9-]+/)*"
TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse", "PostToolUseFailure", "PermissionRequest"})
MATCH_ALL = (None, "", "*")
GUARDED_FORMAT = "claude"


def _plugin_caches() -> list:
    """The Claude Code plugin cache under CLAUDE_CONFIG_DIR, when set, and under ~/.claude."""
    caches = []

    for base in (os.environ.get(CONFIG_DIR_VARIABLE, ""), "~/" + CLAUDE_HOME):
        try:
            if base:
                caches.append(Path(base).expanduser().resolve().joinpath(*PLUGIN_CACHE))
        except (OSError, RuntimeError, ValueError, KeyError):
            continue

    return caches


def _project_runs_this_script(project: Path, command: str, script: Path) -> bool:
    """True when the command runs a copy of this script from the project's .agents/hooks/ other than this file."""
    for match in re.finditer(PROJECT_HOOK_PATH + re.escape(script.name) + r"(?![A-Za-z0-9_.])", command):
        own = project.joinpath(*match.group(0).split("/"))

        if own.is_file() and own.resolve() != script:
            return True

    return False


def _matcher_takes(group: object, event: str, tool: object) -> bool:
    """True when a wiring group of a tool event matches the call's tool, as Claude Code matches it."""
    if event not in TOOL_EVENTS:
        return True

    matcher = group.get("matcher") if isinstance(group, dict) else None

    if matcher in MATCH_ALL:
        return True

    try:
        return isinstance(tool, str) and re.fullmatch(str(matcher), tool) is not None
    except re.error:
        return False


def _plugin_copy_is_shadowed(payload: object, fmt: str) -> bool:
    """True when this copy runs from the Claude Code plugin cache and the project's own wiring runs it for this call."""
    try:
        plugin_root = os.environ.get(PLUGIN_ROOT_VARIABLE, "")
        script = Path(__file__).resolve()

        if fmt != GUARDED_FORMAT or not plugin_root:
            return False

        installed = Path(plugin_root).resolve()

        if not script.is_relative_to(installed) or not any(installed.is_relative_to(cache) for cache in _plugin_caches()):
            return False

        fields = payload if isinstance(payload, dict) else {}
        event = fields.get("hook_event_name")
        project = os.environ.get(PROJECT_DIR_VARIABLE) or fields.get("cwd")

        if not isinstance(event, str) or not event or not isinstance(project, str) or not project:
            return False

        root = Path(project)
        settings = json.loads(root.joinpath(*PROJECT_CLAUDE_WIRING).read_text(encoding="utf-8"))

        for group in settings["hooks"].get(event, []):
            if not _matcher_takes(group, event, fields.get("tool_name")):
                continue

            for entry in group["hooks"]:
                if entry.get("type") != "command" or entry.get("async"):
                    continue

                if _project_runs_this_script(root, str(entry.get("command", "")), script):
                    return True
    except Exception:
        return False

    return False


def main(argv: List[str]) -> int:
    try:
        event = _flag(argv, "--event").lower()
        fmt = _flag(argv, "--format").lower()

        if fmt == "plain":
            try:
                payload = json.loads(_stdin_text() or "{}")
            except Exception:
                return 0

            if not isinstance(payload, dict):
                return 0

            return _runner_mode(payload)

        if event not in EVENT_NAMES or fmt not in FORMATS:
            return 0

        payload = json.loads(_stdin_text() or "{}")

        if not isinstance(payload, dict) or _plugin_copy_is_shadowed(payload, fmt):
            return 0

        if event in RECORDED_STATUS:
            return _record(event, payload)

        if event == "taskupdated":
            return _record_updated(payload)

        if event == "stop":
            return _guard(payload)

        return _inject(event, fmt)
    except Exception:
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
