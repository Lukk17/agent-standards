"""The two runs the quality loop makes: `measure`, all three tools in full, and `mutate`, mutator alone.

When every language present runs on the tools' own commands, each tool runs once over the whole project. When a
language needs a command of the wrapper's, and the project holds more than one language, the tools run once per
language, selected by the file extensions they accept as filters, because a `--coverage-command` or a
`--test-command` applies to every file of a run. crapper then runs once more in full on the coverage already
written, because a partial run replaces `.metrics/crap.edn` with only what it measured.

Every run names what to walk with `--source-root`, from `languages.source_roots`, so the tools never measure the
agent folders, the quality-loop tools included. crapper never runs with `--changed`, and `mutate --changed` hands
mutator the changed source files the wrapper found itself, because the tools' own `--changed` reads git status
without those folders left out.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from quality_loop import build, environments, languages, plan, prepare
from quality_loop.host import Host
from quality_loop.plan import LanguagePlan
from quality_loop.process import Runner, tool_environment

SUCCESS = 0
FAILED = 1
SURVIVED = 3

# mutator's own exit statuses.
MUTATOR_SURVIVED = 3

WORKERS = Path("target") / "mutation-workers"
SYMLINK_FIX = (
    "mutator runs each mutant in a copy of the project built from symbolic links, and Windows refused to create "
    "one: {error}\n"
    "Turn on Developer Mode (Settings, System, For developers, Developer Mode), open a new terminal and run "
    "again. A terminal started as administrator works too."
)


@dataclass(frozen=True, slots=True)
class Session:
    """Everything one wrapper run works with, so a test can swap the system and the process runner."""

    root: Path
    tools_dir: Path
    host: Host
    run: Runner
    say: Callable[[str], None]

    @property
    def launcher(self) -> str:
        """The wrapper's own command, as the user in the project types it."""
        return self.host.launcher(self.tools_dir, self.root)


@dataclass(frozen=True, slots=True)
class Prepared:
    plans: list[LanguagePlan]
    pythons: dict[str, Path]
    roots: tuple[str, ...] = ()

    @property
    def split(self) -> bool:
        """True when the tools must run once per language."""
        return len(self.plans) > 1 and any(item.overridden for item in self.plans)


def prepare_project(session: Session) -> Prepared | None:
    """Ready the project and the three tool environments. None when the Gradle build file or a tool environment
    cannot be readied."""
    root = session.root
    files = languages.source_files(root)
    found = {languages.language_of(path) for path in files}
    present = tuple(language for language in languages.SUPPORTED if language in found)
    if not present:
        session.say(f"No Clojure, Go, Java, JavaScript, Python, Rust or TypeScript source under {root}.")
        return Prepared([], {})
    session.say(f"Languages: {', '.join(present)}.")
    if prepare.ensure_ignored(root, prepare.WORK_FOLDER):
        session.say("Added target/ to .gitignore, the folder the tools write their working files into.")
    interpreters: dict[Path, Path] = {}
    constraints = session.tools_dir / environments.CONSTRAINTS_NAME
    if languages.PYTHON in present:
        interpreters = prepare.project_interpreters(root, files, session.host, constraints, session.run, session.say)
    if languages.TYPESCRIPT in present:
        prepare.ensure_node_modules(root, session.host, session.run, session.say)
        prepare.ensure_vitest_provider(root, session.host, session.run, session.say)
    if languages.JAVA in present and build.java_build(root) == build.GRADLE:
        try:
            changed = build.ensure_gradle_report(root)
        except build.BuildFileError as exc:
            # Without the block crapper reads an old report or none, so the Java scores would be wrong.
            session.say(f"{exc} Save it as UTF-8 and run again. Nothing was measured.")
            return None
        if changed is not None:
            session.say(f"Added the JaCoCo report block to {changed.name}. Commit it on its own.")
    plans = plan.plan_languages(root, present, session.host, interpreters)
    for item in plans:
        if item.warning:
            session.say(item.warning)
    try:
        pythons = environments.ready_tools(session.tools_dir, session.host, session.run, session.say)
    except OSError as exc:
        session.say(f"Could not copy the tools into the cache folder: {exc}")
        return None
    if pythons is None:
        return None
    return Prepared(plans, pythons, tuple(languages.source_roots(root)))


def tool_argv(session: Session, prepared: Prepared, tool: str, *arguments: str) -> list[str]:
    """One tool started from its own environment against the project root, with no `--source-root` of its own.

    On Windows mutator starts through `mutator_windows.py`, which gives it the process-group kill a timed-out
    mutant needs and Windows lacks.
    """
    python = str(prepared.pythons[tool])
    if tool == "mutator" and session.host.windows:
        entry = [python, str(session.tools_dir / "quality_loop" / "mutator_windows.py")]
    else:
        entry = [python, "-m", tool]
    return [*entry, "--root", str(session.root), *arguments]


def clear_reports(root: Path, item: LanguagePlan) -> None:
    """Remove a language's old coverage reports before the wrapper's command writes new ones, so none is read stale."""
    for pattern in item.stale_reports:
        for path in root.glob(pattern):
            shutil.rmtree(path, ignore_errors=True)
    if item.report_dir:
        (root / item.report_dir).mkdir(parents=True, exist_ok=True)


def coverage_written(root: Path, item: LanguagePlan) -> bool:
    """True when the wrapper's coverage command left a report where the tools read one."""
    return any(path.is_file() for pattern in item.reports for path in root.glob(pattern))


def _report_missing(session: Session, item: LanguagePlan | None) -> bool:
    """Say so when a coverage command of the wrapper's wrote no report, which crapper only scores as 0%."""
    if item is None or item.coverage_command is None or coverage_written(session.root, item):
        return False
    session.say(
        f"No {item.language} coverage report was written, so crapper scored every {item.language} function at "
        "0% coverage. The coverage command's output above says why. Fix that and measure again."
    )
    return True


def source_root_arguments(prepared: Prepared) -> list[str]:
    """The `--source-root` of every path the tools walk, so they leave out what the wrapper leaves out."""
    return [part for root in prepared.roots for part in ("--source-root", root)]


def _execute(session: Session, prepared: Prepared, tool: str, arguments: Sequence[str]) -> int:
    return session.run(tool_argv(session, prepared, tool, *arguments), session.root, tool_environment())


def _walking(session: Session, prepared: Prepared, tool: str, arguments: Sequence[str]) -> int:
    """One tool run over the project's measured paths."""
    return _execute(session, prepared, tool, [*source_root_arguments(prepared), *arguments])


def _coverage_arguments(session: Session, item: LanguagePlan | None) -> list[str]:
    if item is None or item.coverage_command is None:
        return []
    clear_reports(session.root, item)
    return ["--coverage-command", item.coverage_command]


def _test_arguments(item: LanguagePlan | None) -> list[str]:
    if item is None or item.test_command is None:
        return []
    return ["--test-command", item.test_command]


def _timeout_arguments(plans: Sequence[LanguagePlan]) -> list[str]:
    """The largest timeout factor any of the plans asks for, since one mutator run serves them all."""
    factors = [item.timeout_factor for item in plans if item.timeout_factor is not None]
    return ["--timeout-factor", str(max(factors))] if factors else []


def _only(prepared: Prepared) -> LanguagePlan | None:
    return prepared.plans[0] if len(prepared.plans) == 1 else None


def run_crapper(session: Session, prepared: Prepared) -> bool:
    """crapper in full, writing the whole `.metrics/crap.edn`. True when every run exited 0."""
    if not prepared.split:
        item = _only(prepared)
        ok = _walking(session, prepared, "crapper", _coverage_arguments(session, item)) == 0
        return ok and not _report_missing(session, item)
    ok = True
    for item in prepared.plans:
        session.say(f"crapper: coverage for {item.language}")
        ok &= _walking(session, prepared, "crapper", [*_coverage_arguments(session, item), *item.filters]) == 0
        ok &= not _report_missing(session, item)
    session.say("crapper: every language together, on the coverage just written")
    return _walking(session, prepared, "crapper", ["--use-existing-coverage"]) == 0 and ok


def symlinks_work(root: Path) -> str | None:
    """None when this account can create the symbolic links mutator's workers are made of, else the error."""
    folder = root / WORKERS
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "quality-loop-probe-target"
    link = folder / "quality-loop-probe-link"
    try:
        target.write_text("probe\n", encoding="utf-8")
        link.unlink(missing_ok=True)
        os.symlink(target, link)
    except OSError as exc:
        return str(exc)
    finally:
        link.unlink(missing_ok=True)
        target.unlink(missing_ok=True)
    return None


class ChangedFilesError(Exception):
    """git could not say which files changed."""


def _git(root: Path, *arguments: str) -> bytes:
    try:
        result = subprocess.run(["git", "-C", str(root), *arguments], capture_output=True, check=False)
    except OSError as exc:
        raise ChangedFilesError(f"git could not start: {exc}") from exc
    if result.returncode != 0:
        raise ChangedFilesError(os.fsdecode(result.stderr).strip() or f"git {arguments[0]} failed")
    return result.stdout


def changed_sources(root: Path) -> list[Path]:
    """The added and modified source files under root that the tools measure, the way mutator's `--changed` reads
    git status: a deleted file is left out and a renamed one counts as its new name.

    Raises:
        ChangedFilesError: git cannot read the project.
    """
    root = root.resolve()
    toplevel = Path(os.fsdecode(_git(root, "rev-parse", "--show-toplevel")).strip())
    status = _git(root, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all", "--", ".")
    found: list[Path] = []
    for entry in status.split(b"\0"):
        if len(entry) <= 3:
            continue
        path = (toplevel / os.fsdecode(entry[3:])).resolve()
        if path.is_file() and path.is_relative_to(root) and languages.measured(root, path):
            found.append(path)
    return sorted(set(found))


def run_mutator(
    session: Session,
    prepared: Prepared,
    leading: Sequence[str],
    own_coverage: bool,
    files: Sequence[Path] | None = None,
) -> tuple[bool, bool]:
    """mutator once, or once per language. Returns (every run worked, some mutant survived).

    Args:
        leading: the arguments every run starts with, such as `--reuse-coverage`.
        own_coverage: True when mutator produces coverage itself, so the wrapper's coverage command goes with it.
        files: the source files to mutate, or None for every measured file. A language with none of them is not run.
    """
    if (error := symlinks_work(session.root)) is not None:
        session.say(SYMLINK_FIX.format(error=error))
        return False, False
    walk = source_root_arguments(prepared) if files is None else []

    def selected(language: str | None) -> list[str]:
        return [str(path) for path in files or () if language is None or languages.language_of(path) == language]

    runs: list[list[str]] = []
    if not prepared.split:
        item = _only(prepared)
        coverage = _coverage_arguments(session, item) if own_coverage else []
        runs.append([*walk, *leading, *coverage, *_test_arguments(item), *_timeout_arguments(prepared.plans), *selected(None)])
    else:
        for item in prepared.plans:
            if files is not None and not selected(item.language):
                continue
            coverage = _coverage_arguments(session, item) if own_coverage else []
            runs.append(
                [*walk, *leading, *coverage, *_test_arguments(item), *_timeout_arguments([item]), *item.filters, *selected(item.language)]
            )
    ok, survived = True, False
    for arguments in runs:
        code = _execute(session, prepared, "mutator", arguments)
        survived |= code == MUTATOR_SURVIVED
        ok &= code in (SUCCESS, MUTATOR_SURVIVED)
    return ok, survived


def measure(session: Session) -> int:
    """crapper and dryer in full, then mutator on the coverage crapper wrote. Survivors are data, not a failure."""
    prepared = prepare_project(session)
    if prepared is None:
        return FAILED
    if not prepared.plans:
        return SUCCESS
    ok = run_crapper(session, prepared)
    ok &= _walking(session, prepared, "dryer", []) == 0
    mutated, survived = run_mutator(session, prepared, ["--reuse-coverage"], own_coverage=False)
    ok &= mutated
    session.say(f"Scores are in .metrics/. Read the worst with: {session.launcher} summary")
    if survived:
        session.say("Some mutants survived. Each one is a test the project is missing.")
    return SUCCESS if ok else FAILED


def mutate(session: Session, changed: bool) -> int:
    """mutator alone with fresh coverage, on the changed files when `changed` is set. Exit 3 when a mutant survives."""
    files: list[Path] | None = None
    if changed:
        try:
            files = changed_sources(session.root)
        except ChangedFilesError as exc:
            session.say(f"mutate --changed reads git status, and git could not: {exc}")
            return FAILED
        if not files:
            session.say("No changed source file to mutate.")
            return SUCCESS
    prepared = prepare_project(session)
    if prepared is None:
        return FAILED
    if not prepared.plans:
        return SUCCESS
    ok, survived = run_mutator(session, prepared, [], own_coverage=True, files=files)
    if not ok:
        return FAILED
    return SURVIVED if survived else SUCCESS
