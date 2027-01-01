#!/usr/bin/env python3
"""Keeps each chat's task list on disk and puts it back in that chat's context.

The model's task list and plan live only in the session, so a compaction loses
them and a finished turn can leave items open with nothing to show for them.
This hook mirrors them into one file per chat, never into a project. The
modules beside it hold the rules, each in its own docstring:

- _task_list_place.py: where a chat's file lives, per system, and the checks
  that keep every write there.
- _task_list_store.py: the lock, the atomic write, the widget and pruning.
- _task_list_model.py: the file's two sections and their lines.
- _task_list_plan.py: the Plan section, from the Claude desktop app's and
  Codex's plan tools, and the last step closed at Stop.
- _task_list_tasks.py: the Tasks section, from the Task tool and the runner's
  tool todos.
- _task_list_events.py: what each event does, and what it prints.

They are loaded by their path beside this file and nowhere else, with no
compiled copy written. A helper that is missing or fails to load leaves every
event allowed with nothing printed.

The modes, chosen with --event and --format, are in _task_list_events.py.

Every failure path allows: a broken hook must never break a session.
"""

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, List

# Runner order. After the gate and the formatting check, both of which decide
# whether the call or the reply may stand at all.
HOOK_ORDER = 30

# In load order: each module imports only the ones before it.
HELPERS = (
    "_task_list_model",
    "_task_list_place",
    "_task_list_store",
    "_task_list_plan",
    "_task_list_tasks",
    "_task_list_events",
)


def _load_helpers() -> List[Any]:
    """Every helper module, each loaded from its file beside this one, registered under its name for the next."""
    from importlib.machinery import SourceFileLoader
    from importlib.util import module_from_spec, spec_from_file_location

    folder = os.path.dirname(os.path.realpath(__file__))
    modules = []

    for name in HELPERS:
        path = os.path.join(folder, name + ".py")
        loader = SourceFileLoader(name, path)
        module = module_from_spec(spec_from_file_location(name, path, loader=loader))
        sys.modules[name] = module
        exec(loader.source_to_code(loader.get_data(path), path), module.__dict__)
        modules.append(module)

    return modules


try:
    events = _load_helpers()[-1]
except Exception:
    events = None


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

        if events is None or (fmt != "plain" and (event not in events.EVENT_NAMES or fmt not in events.FORMATS)):
            return 0

        payload = json.loads(_stdin_text() or "{}")

        if not isinstance(payload, dict):
            return 0

        if fmt == "plain":
            return events.runner_mode(payload)

        if _plugin_copy_is_shadowed(payload, fmt):
            return 0

        if event == "stop":
            return events.guard(payload)

        if event in events.INJECTED_EVENTS:
            return events.inject(event, payload)

        return events.record(event, payload)
    except Exception:
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
