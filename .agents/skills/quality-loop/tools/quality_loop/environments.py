"""The Python environment of each tool, built by the wrapper rather than by the tools' POSIX `sh` launchers.

The environments live in the user's cache folder, never beside the tools, so the tools folder can sit anywhere, even
where it cannot be written, and two projects with the same copy share one build. One cache entry holds a copy of the
three tools, so mutator still finds crapper beside it, and one `.venv` per tool, created with the Python running the
wrapper and installed editable from that copy with the pinned `constraints.txt`. The entry's name is a digest of that
Python, the constraints and every file of the three tools, so a newer Python, a changed constraint or a newer copy of
a tool builds a new entry, and an unchanged one is reused. An entry no run used for PRUNE_AFTER_DAYS is removed.

The file `copied` in an entry marks its copy of the tools as complete, and its time of change is when a run last used
the entry. What a tool's own launcher or test run leaves in its folder, an environment, a cache or build output, is
never copied. A run holds the entry's lock file, `<entry>.lock`, while it copies the tools and builds the environments,
so two first runs at once never build into the same entry, and a prune never removes an entry a run holds. On a system
with user ids the cache folder is this user's alone, and a run refuses one another user owns or others can write to.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import stat
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import BinaryIO

from quality_loop.host import Host
from quality_loop.process import PIP, Runner

TOOLS = ("crapper", "dryer", "mutator")
STAMP_NAME = "quality-loop.json"
CONSTRAINTS_NAME = "constraints.txt"
CACHE_PARTS = ("agent-standards", "quality-loop")
COPIED_NAME = "copied"
LOCK_SUFFIX = ".lock"
PARTIAL_MARK = ".partial-"
PRUNE_AFTER_DAYS = 30
NOT_COPIED = (".venv", "__pycache__", "build", ".pytest_cache")
LOCK_RETRY_SECONDS = 0.5


class UnsafeCacheError(Exception):
    """The cache folder belongs to another user or others can write to it."""


def _left_out(name: str) -> bool:
    return name in NOT_COPIED or name.endswith(".egg-info")


def _tool_files(tool_dir: Path) -> Iterator[Path]:
    for directory, folders, files in os.walk(tool_dir):
        folders[:] = sorted(name for name in folders if not _left_out(name))
        for name in sorted(files):
            if not name.endswith(".pyc"):
                yield Path(directory) / name


def entry_name(tools_dir: Path) -> str:
    """The cache entry of this copy of the tools on this Python: a digest of everything an environment is built from."""
    hasher = hashlib.sha256()
    parts = [sys.version.encode("utf-8"), (tools_dir / CONSTRAINTS_NAME).read_bytes()]
    for tool in TOOLS:
        for path in _tool_files(tools_dir / tool):
            parts += [path.relative_to(tools_dir).as_posix().encode("utf-8"), path.read_bytes()]
    for part in parts:
        hasher.update(len(part).to_bytes(8, "big"))
        hasher.update(part)
    return hasher.hexdigest()[:16]


def cache_dir(host: Host, environ: Mapping[str, str] | None = None, home: Path | None = None) -> Path:
    """The folder every cache entry lives in."""
    base = host.cache_home(os.environ if environ is None else environ, Path.home() if home is None else home)
    return base.joinpath(*CACHE_PARTS)


def owned_cache(cache: Path) -> Path:
    """Create the cache folder for this user alone, and check an existing one is still this user's alone.

    Raises:
        UnsafeCacheError: on a system with user ids, the folder belongs to another user or its group or others can
            write to it, so the tools in it could have been changed.
    """
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not hasattr(os, "getuid"):
        return cache
    status = cache.stat()
    if status.st_uid != os.getuid() or status.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise UnsafeCacheError(
            f"The cache folder {cache} belongs to another user or others can write to it, so the tools in it could "
            f"have been changed. Remove it, or make it yours alone with: chmod 700 {cache}"
        )
    return cache


def _lock(handle: BinaryIO, wait: bool) -> bool:
    if os.name == "nt":
        import msvcrt

        while True:
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                return True
            except OSError:
                if not wait:
                    return False
                time.sleep(LOCK_RETRY_SECONDS)
    import fcntl

    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _unlock(handle: BinaryIO) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def entry_lock(cache: Path, name: str, wait: bool = True) -> Iterator[bool]:
    """Hold the lock of one cache entry, so no other run copies, builds or removes it meanwhile.

    Yields:
        True once the lock is held. False, at once, when wait is False and another run holds it.
    """
    path = cache / f"{name}{LOCK_SUFFIX}"
    while True:
        handle = open(path, "a+b")
        if not _lock(handle, wait):
            handle.close()
            yield False
            return
        try:
            same = os.path.samestat(os.fstat(handle.fileno()), os.stat(path))
        except FileNotFoundError:
            same = False
        if same:
            break
        _unlock(handle)
        handle.close()
    try:
        yield True
    finally:
        _unlock(handle)
        handle.close()


def _copy_tools(tools_dir: Path, entry: Path) -> None:
    """Copy the three tools into entry, through a folder of its own, so a run that stops half way leaves no entry, and
    never over an entry another run finished first."""
    partial = entry.with_name(f"{entry.name}{PARTIAL_MARK}{os.getpid()}")
    shutil.rmtree(partial, ignore_errors=True)
    for tool in TOOLS:
        shutil.copytree(tools_dir / tool, partial / tool, ignore=lambda _folder, names: [n for n in names if _left_out(n)])
    (partial / COPIED_NAME).write_text("", encoding="utf-8")
    if (entry / COPIED_NAME).is_file():
        shutil.rmtree(partial, ignore_errors=True)
        return
    shutil.rmtree(entry, ignore_errors=True)
    try:
        partial.rename(entry)
    except OSError:
        shutil.rmtree(partial, ignore_errors=True)
        if not (entry / COPIED_NAME).is_file():
            raise


def _last_used(entry: Path) -> float:
    marker = entry / COPIED_NAME
    return marker.stat().st_mtime if marker.is_file() else entry.stat().st_mtime


def _remove_entry(cache: Path, entry: Path) -> None:
    """Remove one finished entry and its lock file, unless a run holds its lock.

    On POSIX the lock file goes while the lock is held, and a run that opened it before sees it gone and opens it
    again. Windows refuses to delete a file anyone holds open, so there it goes once the lock is let go, and stays when
    another run opened it meanwhile.
    """
    lock = cache / f"{entry.name}{LOCK_SUFFIX}"
    with entry_lock(cache, entry.name, wait=False) as held:
        if not held:
            return
        shutil.rmtree(entry, ignore_errors=True)
        if os.name != "nt":
            with contextlib.suppress(OSError):
                lock.unlink()
    if os.name == "nt":
        with contextlib.suppress(OSError):
            lock.unlink()


def prune(cache: Path, keep: Path, now: float | None = None) -> None:
    """Remove every other entry no run used for PRUNE_AFTER_DAYS, and every copy a stopped run left half done."""
    oldest = (time.time() if now is None else now) - PRUNE_AFTER_DAYS * 86400
    for entry in cache.iterdir() if cache.is_dir() else ():
        try:
            if entry == keep or not entry.is_dir() or _last_used(entry) >= oldest:
                continue
        except FileNotFoundError:
            continue
        if PARTIAL_MARK in entry.name:
            shutil.rmtree(entry, ignore_errors=True)
        else:
            _remove_entry(cache, entry)


def ready_entry(tools_dir: Path, entry: Path, say: Callable[[str], None]) -> Path:
    """The cache entry for this copy of the tools, copied there first when it is not, and marked as used now.

    The caller holds the entry's lock.
    """
    if not (entry / COPIED_NAME).is_file():
        say(f"Copying the tools into {entry}.")
        _copy_tools(tools_dir, entry)
    os.utime(entry / COPIED_NAME)
    return entry


def ready_tools(tools_dir: Path, host: Host, run: Runner, say: Callable[[str], None]) -> dict[str, Path] | None:
    """The interpreter of each tool's environment, with the tools copied into the cache and every environment built
    first where it is not, all under the entry's lock.

    Returns:
        Each tool's interpreter, or None when the cache folder is unsafe or a build failed, which `say` has explained.

    Raises:
        OSError: the cache folder could not be created or written.
    """
    try:
        cache = owned_cache(cache_dir(host))
    except UnsafeCacheError as exc:
        say(str(exc))
        return None
    name = entry_name(tools_dir)
    entry = cache / name
    pythons: dict[str, Path] = {}
    with entry_lock(cache, name):
        try:
            ready_entry(tools_dir, entry, say)
        except FileNotFoundError:
            ready_entry(tools_dir, entry, say)
        for tool in TOOLS:
            python = tool_python(tools_dir, entry, tool, host, run, say)
            if python is None:
                return None
            pythons[tool] = python
    prune(cache, entry)
    return pythons


def read_stamp(venv: Path) -> dict[str, str] | None:
    try:
        data = json.loads((venv / STAMP_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def expected_stamp(entry: Path) -> dict[str, str]:
    """What a ready environment in entry was built from: the entry's name already digests the rest."""
    return {"python": sys.version, "entry": entry.name}


def build_steps(tool_dir: Path, python: Path, constraints: Path) -> list[list[str]]:
    """The commands that create one tool environment, in order.

    setuptools is installed first and the tool without build isolation, so the build backend is pinned too.
    """
    venv = tool_dir / ".venv"
    return [
        [sys.executable, "-m", "venv", str(venv)],
        [str(python), *PIP, "-c", str(constraints), "setuptools"],
        [str(python), *PIP, "--no-build-isolation", "-c", str(constraints), "-e", str(tool_dir)],
    ]


def tool_python(
    tools_dir: Path,
    entry: Path,
    tool: str,
    host: Host,
    run: Runner,
    say: Callable[[str], None],
) -> Path | None:
    """The interpreter of one tool's environment in entry, building or rebuilding the environment when it is not ready.

    Returns:
        The interpreter path, or None when a build step failed, which `say` has already explained.
    """
    tool_dir = entry / tool
    venv = tool_dir / ".venv"
    python = host.venv_python(venv)
    expected = expected_stamp(entry)
    if python.is_file() and read_stamp(venv) == expected:
        return python
    say(f"Building the {tool} environment in {venv}.")
    if venv.exists():
        shutil.rmtree(venv)
    for argv in build_steps(tool_dir, python, tools_dir / CONSTRAINTS_NAME):
        if run(argv, tool_dir) != 0:
            say(f"Could not build the {tool} environment. The command above failed. It needs network access to PyPI.")
            return None
    (venv / STAMP_NAME).write_text(json.dumps(expected, indent=2) + "\n", encoding="utf-8")
    return python
