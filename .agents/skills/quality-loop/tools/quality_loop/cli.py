"""The command line: `measure`, `mutate [--changed]` and `summary [--limit N]`.

Exit status: 0 the run finished, 1 a tool or a setup step failed, 2 a usage error, 3 `mutate` left a surviving
mutant.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from quality_loop import loop, summary
from quality_loop.host import Host
from quality_loop.process import run_process

TOOLS_DIR = Path(__file__).resolve().parents[1]
DEFAULT_LIMIT = 10
OLD_HOME = ".metrics"
USAGE_ERROR = 2


class RootError(Exception):
    """The folder the run started in cannot be the project: outside git it is the home folder or a file system root."""


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--root",
        type=Path,
        default=None,
        help="the project to measure, default the git repository of the current folder, else the current folder",
    )
    commands = argparse.ArgumentParser(
        prog="run",
        description="Measure code with Robert C. Martin's crapper, dryer and mutator, and read the scores back.",
    )
    subcommands = commands.add_subparsers(dest="command", required=True)
    subcommands.add_parser(
        "measure", parents=[common], help="run all three tools in full and write their scores into .metrics/"
    )
    mutate = subcommands.add_parser("mutate", parents=[common], help="run mutator alone, with fresh coverage")
    mutate.add_argument("--changed", action="store_true", help="only the source files git reports as changed")
    report = subcommands.add_parser(
        "summary", parents=[common], help="print the worst entries of the three score files"
    )
    report.add_argument("--limit", type=_positive, default=DEFAULT_LIMIT, help="entries per section, default 10")
    return commands


def _say(message: str) -> None:
    print(f"quality-loop: {message}", flush=True)


def git_toplevel(folder: Path) -> Path | None:
    """The top folder of the git repository folder is in, or None outside one or without git."""
    try:
        result = subprocess.run(["git", "-C", str(folder), "rev-parse", "--show-toplevel"], capture_output=True, check=False)
    except OSError:
        return None
    top = os.fsdecode(result.stdout).strip()
    return Path(top) if result.returncode == 0 and top else None


def project_root(tools_dir: Path, current: Path, home: Path | None = None) -> Path:
    """The project to measure when `--root` names none.

    A copy of the tools in a project's `.metrics/tools`, where an older import put them, measures that project from
    any folder. Any other copy, such as the one in a skill folder, measures the git repository of the current folder,
    or the current folder outside one.

    Raises:
        RootError: outside a git repository the current folder is the home folder or a file system root, which a run
            would walk in full and change.
    """
    if tools_dir.parent.name == OLD_HOME:
        return tools_dir.parent.parent
    top = git_toplevel(current)
    if top is not None:
        return top
    folder = current.resolve()
    if folder == (Path.home() if home is None else home).resolve():
        raise RootError(f"{folder} is your home folder and not in a git repository.")
    if folder == Path(folder.anchor):
        raise RootError(f"{folder} is the root of the file system and not in a git repository.")
    return current


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parser().parse_args(argv)
    try:
        root = (arguments.root or project_root(TOOLS_DIR, Path.cwd())).resolve()
    except RootError as exc:
        _say(f"{exc} Start the run inside the project, or name it with --root PROJECT.")
        return USAGE_ERROR
    if arguments.command == "summary":
        sys.stdout.write(summary.render(root, arguments.limit, Host.current().launcher(TOOLS_DIR, root)))
        return loop.SUCCESS
    session = loop.Session(root=root, tools_dir=TOOLS_DIR, host=Host.current(), run=run_process, say=_say)
    if arguments.command == "measure":
        return loop.measure(session)
    return loop.mutate(session, changed=arguments.changed)
