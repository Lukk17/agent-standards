"""Shared helpers of the preflight gate starter suites, tools/tests/test_gate_starter.py and
tools/tests/test_gate_starter_cache.py.

start runs the starter the way every wiring does, with -S -E and the hook Python, installed_gate puts the starter
and its rules into a folder of their own, and is_denial reads a deny on any format.
"""

import json
import shutil
import sys

from tests.conftest import GATE_RULES, HOOK_PYTHON, PREFLIGHT_GATE, REPO_ROOT, SUBPROCESS_TIMEOUT_SECONDS, copy_gate
from tests.process_tree import run_bounded

WIRING_FLAGS = ("-S", "-E")
STARTER = PREFLIGHT_GATE.relative_to(REPO_ROOT).as_posix()
GIT = shutil.which("git")
SHELL = None if sys.platform == "win32" else shutil.which("sh")
ALLOWED = (0, "", "")

WRITE = {"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": {"file_path": "src/app.py", "content": "x"}}
STATUS = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "git status"}}
RULES_THAT_ALLOW = "def main():\n    return 0\n"


def start(payload, fmt, script=STARTER, cwd=REPO_ROOT, flags=WIRING_FLAGS):
    """Start the gate the way every wiring does and return (returncode, stdout, stderr).

    Raises:
        subprocess.TimeoutExpired: when the gate is still running after the timeout.
    """
    result = run_bounded(
        [HOOK_PYTHON, *flags, str(script), "--format", fmt],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(cwd),
        timeout=SUBPROCESS_TIMEOUT_SECONDS,
    )

    return result.returncode, result.stdout, result.stderr


def is_denial(result, fmt):
    code, out, err = result

    if fmt == "plain":
        return code == 2 and out == "" and err.startswith("PREFLIGHT:")

    return code == 0 and err == "" and out != "" and json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"


def project(tmp_path):
    root = tmp_path / "project"
    root.mkdir()

    return root


def installed_gate(tmp_path):
    """The starter and the rules in a folder of their own, outside the project they judge."""
    folder = tmp_path / "install" / PREFLIGHT_GATE.parent.name
    folder.mkdir(parents=True)

    return copy_gate(folder)


def starter_with_rules(tmp_path, rules):
    """The starter in a folder of its own, beside the given rules text, or beside no rules file for None."""
    starter = tmp_path / PREFLIGHT_GATE.name
    shutil.copy2(PREFLIGHT_GATE, starter)

    if rules is not None:
        (tmp_path / GATE_RULES.name).write_text(rules, encoding="utf-8")

    return starter
