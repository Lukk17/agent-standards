#!/usr/bin/env python3
"""Starter of the shared preflight gate, the file every agent wiring runs.

The rules live in gate_rules.py beside this file. The starter first takes its
own folder off the import path, so no file planted there can stand in for a
standard module, and then loads the rules by their path with Python's source
loader, so no package, extension module or other file of that name can stand in
for them either. Where the compiled copy of the rules is kept, only in a place
Rule A protects, is under "Order" in docs/hooks-contract.md. A
rules file that is missing or cannot be loaded allows the call with exit 0 and
one line on stderr that names the failure, which no agent reads as a decision
on exit 0. On the claude format stdout carries one
fixed JSON object holding only a systemMessage, which Claude Code shows the user
and which decides nothing. Every other format keeps stdout empty, like every
other allow (docs/agent-compatibility.md).

HOOK_ORDER is the runner order of the gate, which the OpenCode and Kilo Code
runner reads from this file (docs/hooks-contract.md).
"""

import sys

HOOK_ORDER = 10

RULES_MODULE = "gate_rules"
RULES_FILE = RULES_MODULE + ".py"
PLUGIN_DATA = "CLAUDE_PLUGIN_DATA"
LOAD_FAILURE = "preflight-gate: gate_rules failed to load: {kind}: {message}\n"
MESSAGE_CAP = 300
WARNING_FORMAT = "claude"
LOAD_WARNING = (
    '{"systemMessage": "Preflight gate rules failed to load, so every tool call is allowed.'
    ' Run the gate by hand to see the error."}'
)


def _drop_own_folder() -> None:
    """Take the folder Python put first on the import path for this script off it.

    Run as a script, Python puts the script's folder first on sys.path, unless
    -P, -I or PYTHONSAFEPATH asked it not to. Only the standard library stays.
    """
    if sys.path and not getattr(sys.flags, "safe_path", False):
        del sys.path[0]


def _one_clean_line(text: str) -> str:
    """The text on one line, every character that cannot be printed as ?, cut to MESSAGE_CAP."""
    joined = " ".join(text.split())

    return "".join(character if character.isprintable() else "?" for character in joined)[:MESSAGE_CAP]


def _report_load_failure(error: BaseException) -> None:
    """Write one line naming the load failure to stderr, and never raise."""
    try:
        line = LOAD_FAILURE.format(kind=_one_clean_line(type(error).__name__), message=_one_clean_line(str(error)))
        sys.stderr.write(line)
        sys.stderr.flush()
    except Exception:
        pass


def _asked_format(argv: "list[str]") -> str:
    """The value of the last --format in argv, read the way the rules read it, or "" when there is none."""
    fmt = ""
    index = 0

    while index < len(argv):
        token = argv[index]

        if token == "--format" and index + 1 < len(argv):
            fmt = argv[index + 1]
            index += 2
            continue

        if token.startswith("--format="):
            fmt = token.split("=", 1)[1]

        index += 1

    return fmt


def _warn_on_claude(argv: "list[str]") -> None:
    """Print LOAD_WARNING on stdout when the format is WARNING_FORMAT, and never raise."""
    try:
        if _asked_format(argv) == WARNING_FORMAT:
            sys.stdout.write(LOAD_WARNING)
            sys.stdout.flush()
    except Exception:
        pass


def _can_write(folder: str) -> bool:
    """Whether a compiled copy can be written in folder: the nearest of the folder and its parents that exists is a
    folder that can be written."""
    import os

    while not os.path.lexists(folder):
        parent = os.path.dirname(folder)

        if parent == folder:
            return False

        folder = parent

    return os.path.isdir(folder) and os.access(folder, os.W_OK)


def _keep_one_copy(path: str) -> None:
    """Set sys.dont_write_bytecode and sys.pycache_prefix so the source loader keeps one compiled copy of path, and only
    in a place Rule A protects: beside it, in its __pycache__, when that folder can be written, whatever prefix the
    interpreter was given, else under CLAUDE_PLUGIN_DATA when that is an absolute folder that can be written, which
    Claude Code keeps under its protected plugins folder. Otherwise nothing is written, and only a copy beside the
    rules is read.

    Raises:
        Exception: anything that stops the settings being made, which the caller undoes.
    """
    import os
    from importlib.util import cache_from_source

    sys.pycache_prefix = None

    if _can_write(os.path.dirname(cache_from_source(path))):
        sys.dont_write_bytecode = False
        return

    data = os.environ.get(PLUGIN_DATA, "")

    if os.path.isabs(data) and _can_write(data):
        sys.pycache_prefix = data
        sys.dont_write_bytecode = False
        return

    sys.dont_write_bytecode = True


def _load_rules():
    """The rules module, loaded from RULES_FILE beside this file and nowhere else, its compiled copy read or written as
    _keep_one_copy sets it up, with the interpreter's own settings back in place before the rules run. A compiled copy
    that cannot be read, such as one whose header is valid and whose body is not, gives way to the source, and so does
    every compiled copy when _keep_one_copy fails, so no copy outside a protected place is ever read.

    Raises:
        Exception: any error the rules file raises while it is read or run.
        SystemExit: when the rules file calls sys.exit while it runs.
    """
    import os
    from importlib.machinery import SourceFileLoader
    from importlib.util import module_from_spec, spec_from_file_location

    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), RULES_FILE)
    spec = spec_from_file_location(RULES_MODULE, path, loader=SourceFileLoader(RULES_MODULE, path))
    module = module_from_spec(spec)
    sys.modules[RULES_MODULE] = module
    saved = (sys.dont_write_bytecode, getattr(sys, "pycache_prefix", None))

    try:
        try:
            _keep_one_copy(path)
            code = spec.loader.get_code(RULES_MODULE)
        except Exception:
            code = spec.loader.source_to_code(spec.loader.get_data(path), path)
    finally:
        sys.dont_write_bytecode, sys.pycache_prefix = saved

    exec(code, module.__dict__)

    return module


def main() -> int:
    try:
        decide = _load_rules().main
    except (Exception, SystemExit) as error:
        _report_load_failure(error)
        _warn_on_claude(sys.argv[1:])
        return 0

    return decide()


if __name__ == "__main__":
    _drop_own_folder()
    sys.exit(main())
