"""Reading and writing one chat's list for task_list_sync.py, under that chat's lock.

Every read and every write of a chat's files happens under the lock file in
its session folder, so two events of one chat never lose each other's lines
and a reader never sees half a change. A lock that cannot be had within
LOCK_WAIT_SECONDS is gone on without, which can lose a line, the one failure
a broken lock may cost, because a hook that waits forever breaks the session.

A file is written whole, through a temporary file in the same folder and an
atomic replace, and set to 0600. A replace refused with PermissionError,
which Windows gives while another process has the file open, is tried again
a few times. Beside each list the hook keeps tasks.widget.json, a snapshot of
the same items with their totals, rewritten after every change.

A session folder nothing wrote for PRUNE_AFTER_DAYS is removed whenever the
hook writes, one entry at a time and only while its own lock is free: a link
is never followed, a folder inside a session folder is never entered, and a
link or a junction in the sessions folder is left alone.

A refused target is named in one stderr line, as _task_list_place.py says.
"""

import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

import _task_list_model as model
import _task_list_place as place_rules
from _task_list_model import EMPTY, Change, TaskList
from _task_list_place import TASK_LIST_NAME, Place

WIDGET_NAME = "tasks.widget.json"

LOCK_NAME = ".lock"

PRUNE_AFTER_DAYS = 30

SECONDS_PER_DAY = 86400

PRIVATE_FILE_MODE = 0o600

LOCK_WAIT_SECONDS = 3.0

LOCK_RETRY_SECONDS = 0.05

REPLACE_ATTEMPTS = 5

READ_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)

LOCK_FLAGS = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)

# A write goes through ".<name>.<random>.tmp" beside the file.
TEMPORARY_PREFIX = "."
TEMPORARY_SUFFIX = ".tmp"


def _try_lock(descriptor: int) -> bool:
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)

        return True
    except OSError:
        return False


def _acquire(descriptor: int, wait: float) -> bool:
    """Take the lock on descriptor, trying for at most wait seconds."""
    deadline = time.monotonic() + wait

    while not _try_lock(descriptor):
        if time.monotonic() >= deadline:
            return False

        time.sleep(LOCK_RETRY_SECONDS)

    return True


def _release(descriptor: int) -> None:
    try:
        if os.name == "nt":
            import msvcrt

            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(descriptor, fcntl.LOCK_UN)
    except OSError:
        return


@contextmanager
def _locked(folder: Path, base: Path, wait: float) -> Iterator[bool]:
    """Hold the lock file of a session folder, yielding whether the lock is held."""
    lock = folder / LOCK_NAME
    descriptor = -1

    try:
        if place_rules.is_safe_target(lock, base):
            descriptor = os.open(lock, LOCK_FLAGS, PRIVATE_FILE_MODE)
    except OSError:
        descriptor = -1

    held = descriptor >= 0 and _acquire(descriptor, wait)

    try:
        yield held
    finally:
        if held:
            _release(descriptor)

        if descriptor >= 0:
            os.close(descriptor)


def read_list(place: Place) -> TaskList:
    path = place.folder / TASK_LIST_NAME

    if not place_rules.is_safe_target(path, place.base):
        return EMPTY

    try:
        descriptor = os.open(path, READ_FLAGS)
    except OSError:
        return EMPTY

    with os.fdopen(descriptor, "rb") as handle:
        return model.parse_list(handle.read().decode("utf-8", errors="replace"))


def _replace(temporary: str, path: Path) -> None:
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS - 1:
                raise

            time.sleep(LOCK_RETRY_SECONDS)


def write_text(path: Path, base: Path, text: str) -> None:
    """Replace path through a temporary file in its folder, so a link put there meanwhile is replaced, not followed."""
    if not place_rules.is_safe_target(path, base):
        place_rules.report_refused(path)
        return

    descriptor, temporary = tempfile.mkstemp(
        prefix=TEMPORARY_PREFIX + path.name + ".", suffix=TEMPORARY_SUFFIX, dir=str(path.parent)
    )

    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)

        os.chmod(temporary, PRIVATE_FILE_MODE)
        _replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass

        raise


def widget(task_list: TaskList) -> str:
    items = task_list.plan + task_list.tasks
    done = sum(1 for item in items if item.status == model.DONE)
    rows = [{"id": item.item_id, "status": item.status, "subject": item.subject} for item in items]

    return json.dumps({"total": len(items), "done": done, "items": rows}, indent=2) + "\n"


def sync_widget(place: Place, task_list: TaskList) -> None:
    """Mirror the list into the widget snapshot beside it, so both show the same state after every change."""
    try:
        write_text(place.folder / WIDGET_NAME, place.base, widget(task_list))
    except Exception:
        return


def _last_write(folder: Path) -> float:
    """When the list or its widget was last written, or when the folder last changed when it holds neither."""
    times = []

    for name in (TASK_LIST_NAME, WIDGET_NAME):
        try:
            times.append(os.lstat(folder / name).st_mtime)
        except OSError:
            continue

    return max(times) if times else os.lstat(folder).st_mtime


def _remove_session_folder(folder: Path, base: Path, oldest: float) -> None:
    """Remove one old session folder while its lock is free and nothing wrote to it since oldest.

    Every entry but the lock goes while the lock is held, then the lock, then
    the folder. A writer that slips in after the release leaves its list
    behind, so the folder is not empty and stays.
    """
    with _locked(folder, base, 0.0) as held:
        if not held or _last_write(folder) >= oldest:
            return

        with os.scandir(folder) as entries:
            children = [entry for entry in entries if entry.name != LOCK_NAME]

        for child in children:
            if not place_rules.is_real_folder(child.stat(follow_symlinks=False)):
                os.unlink(child.path)

    os.unlink(folder / LOCK_NAME)
    os.rmdir(folder)


def prune(place: Place, now: float) -> None:
    """Remove every other session folder nothing wrote for PRUNE_AFTER_DAYS."""
    oldest = now - PRUNE_AFTER_DAYS * SECONDS_PER_DAY
    sessions = place.folder.parent

    try:
        with os.scandir(sessions) as entries:
            found = list(entries)
    except OSError:
        return

    for entry in found:
        try:
            status = entry.stat(follow_symlinks=False)

            if entry.name == place.folder.name or not place_rules.is_real_folder(status) or status.st_mtime >= oldest:
                continue

            _remove_session_folder(Path(entry.path), place.base, oldest)
        except OSError:
            continue


def _save(place: Place, task_list: TaskList) -> None:
    write_text(place.folder / TASK_LIST_NAME, place.base, model.render(task_list))
    sync_widget(place, task_list)
    prune(place, time.time())


def transact(place: Optional[Place], change: Change, create: bool) -> TaskList:
    """Under the chat's lock, read its list, apply change, and save the result unless change returns None.

    With create False, a chat with no list yet is left alone and nothing is
    created for it. A chat whose list is unchanged gets its widget refreshed.

    Returns:
        The chat's list after the change, EMPTY when it has none.
    """
    if place is None or (not create and not (place.folder / TASK_LIST_NAME).is_file()):
        return EMPTY

    if not place_rules.make_private_folders(place):
        place_rules.report_refused(place.folder / TASK_LIST_NAME)
        return EMPTY

    with _locked(place.folder, place.base, LOCK_WAIT_SECONDS):
        stored = read_list(place)
        changed = change(stored)

        if changed is not None:
            _save(place, changed)
            return changed

        if stored != EMPTY:
            sync_widget(place, stored)

        return stored
