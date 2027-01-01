"""Where task_list_sync.py keeps one chat's list, and the checks that keep every write in that place.

The list of a chat lives in

    $CLAUDE_PLUGIN_DATA/sessions/<session id>/tasks.md

when CLAUDE_PLUGIN_DATA names an absolute folder, which Claude Code sets for
every hook of a plugin, and otherwise in the same sessions/<session id>/ path
under agent-standards/task-list-sync/ in the user's cache folder:
%LOCALAPPDATA% on Windows (else ~/AppData/Local), ~/Library/Caches on macOS,
and $XDG_CACHE_HOME (when absolute, else ~/.cache) everywhere else. A value
is absolute on Windows only with a drive letter and a separator, or as a UNC
path, the WINDOWS_ABSOLUTE rule of .agents/plugin/hooks.js, so a drive-less
rooted value such as /data falls back to the cache folder. The folder is built
in the path spelling of the system it is chosen for, whatever system runs the
choice.

The session id is the payload's `session_id`, which Claude Code, Codex and the
runner envelope send ("Subagent hooks use the parent session id",
https://developers.openai.com/codex/hooks). An id that is not a plain file name
of letters, digits, '.', '_' and '-', starting and ending with a letter or a
digit, or that Windows reserves as a device name, is refused.

The sessions folder and every session folder are private to the user (0700
on POSIX), set again on each write when they already exist. A target that is
a link, is no regular file, or sits in a folder that resolves anywhere but
where it sits under the base folder is refused, and the refusal is named in
one stderr line. Every wiring exits 0 here, and no surface hands the stderr of
a hook that exits 0 to the model: the plugin runner reads stderr only on exit
2, the Codex and Copilot wirings send it to the null device, and Claude Code
keeps it for its debug log.
"""

import os
import re
import stat
import sys
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import Any, Mapping, NamedTuple, Optional, Tuple, Type

TASK_LIST_NAME = "tasks.md"

PLUGIN_DATA_VARIABLE = "CLAUDE_PLUGIN_DATA"

SESSIONS_FOLDER = "sessions"

# The fallback location under the user's cache folder.
CACHE_PARTS = ("agent-standards", "task-list-sync")

PRIVATE_FOLDER_MODE = 0o700

WINDOWS_ABSOLUTE = re.compile(r"^(?:[A-Za-z]:[\\/]|[\\/]{2}[^\\/])")

SESSION_KEY = "session_id"

SESSION_ID_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,126}[A-Za-z0-9])?$")

# Names Windows keeps for devices, with or without an extension
# (https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file).
RESERVED_NAMES = frozenset(
    ["con", "prn", "aux", "nul"] + ["com" + str(n) for n in range(1, 10)] + ["lpt" + str(n) for n in range(1, 10)]
)


REFUSED_HEAD = "task-list-sync: refused to write "
REFUSED_TAIL = ", not a regular file in place inside the session folder"


class Place(NamedTuple):
    """Where one chat's list lives: the base folder every check is made against, and the session folder under it."""

    base: Path
    folder: Path


def session_id(payload: Mapping[str, Any]) -> Optional[str]:
    """The payload's session id when it is a safe folder name on every system, else None."""
    value = payload.get(SESSION_KEY)

    return value if isinstance(value, str) and is_safe_session_id(value) else None


def is_safe_session_id(value: str) -> bool:
    return SESSION_ID_RE.match(value) is not None and value.split(".", 1)[0].lower() not in RESERVED_NAMES


def is_absolute(value: str, windows: bool) -> bool:
    """True for an absolute path on Windows when windows is set, else on POSIX."""
    return bool(WINDOWS_ABSOLUTE.match(value)) if windows else value.startswith("/")


def flavour(windows: bool) -> Type[PurePath]:
    """The path spelling of Windows or of POSIX."""
    return PureWindowsPath if windows else PurePosixPath


def cache_home(windows: bool, macos: bool, environ: Mapping[str, str], home: PurePath) -> PurePath:
    """The folder this user keeps rebuildable files in, the same one the quality-loop cache uses, under home's spelling."""
    if windows:
        local = environ.get("LOCALAPPDATA", "")

        return flavour(windows)(local) if is_absolute(local, windows) else home / "AppData" / "Local"

    if macos:
        return home / "Library" / "Caches"

    xdg = environ.get("XDG_CACHE_HOME", "")

    return flavour(windows)(xdg) if is_absolute(xdg, windows) else home / ".cache"


def sessions_base(windows: bool, macos: bool, environ: Mapping[str, str], home: PurePath) -> Tuple[PurePath, Tuple[str, ...]]:
    """The folder the hook checks every path against, and the folders under it it creates, down to sessions.

    Args:
        home: the user's home folder, in the spelling of the system windows names.
    """
    data = environ.get(PLUGIN_DATA_VARIABLE, "")

    if is_absolute(data, windows):
        return flavour(windows)(data), (SESSIONS_FOLDER,)

    return cache_home(windows, macos, environ, home), CACHE_PARTS + (SESSIONS_FOLDER,)


def place_of(payload: Mapping[str, Any]) -> Optional[Place]:
    """Where this chat's list lives on this system, or None without a safe session id or a home folder."""
    chat = session_id(payload)

    if chat is None:
        return None

    try:
        home = Path.home()
    except (OSError, RuntimeError, KeyError):
        return None

    chosen, parts = sessions_base(os.name == "nt", sys.platform == "darwin", os.environ, home)
    base = Path(chosen)

    return Place(base, base.joinpath(*parts, chat))


def is_link(status: os.stat_result) -> bool:
    """True for a symbolic link, and on Windows for any reparse point, a junction among them."""
    return stat.S_ISLNK(status.st_mode) or bool(
        getattr(status, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def is_real_folder(status: os.stat_result) -> bool:
    return stat.S_ISDIR(status.st_mode) and not is_link(status)


def is_in_place(path: Path, base: Path) -> bool:
    """True when path's folder resolves to exactly where it sits under the resolved base, so no link is on the way."""
    try:
        return path.parent.resolve() == base.resolve() / path.parent.relative_to(base)
    except (OSError, RuntimeError, ValueError):
        return False


def is_safe_target(path: Path, base: Path) -> bool:
    """True when path is absent or a regular file, and it sits in place under base.

    os.lstat never follows a link, so a link is refused here on its own,
    including on Windows, where os.O_NOFOLLOW does not exist.
    """
    if not is_in_place(path, base):
        return False

    try:
        status = os.lstat(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False

    return stat.S_ISREG(status.st_mode) and not is_link(status)


def _make_private(folder: Path, private: bool) -> bool:
    """Create folder, or find it, and make it private when asked. False when it is anything but a real folder."""
    try:
        folder.mkdir(mode=PRIVATE_FOLDER_MODE)
    except FileExistsError:
        pass

    if not is_real_folder(os.lstat(folder)):
        return False

    if private and os.name != "nt":
        os.chmod(folder, PRIVATE_FOLDER_MODE)

    return True


def make_private_folders(place: Place) -> bool:
    """Create the session folder and every missing folder above it down from base.

    The sessions folder and the session folder are made private whether they
    are new or not, and every folder the hook creates is private from the
    start.

    Returns:
        True when the session folder is a real folder in place under base.
    """
    try:
        place.base.mkdir(parents=True, exist_ok=True, mode=PRIVATE_FOLDER_MODE)
        parts = place.folder.relative_to(place.base).parts
        folder = place.base

        for index, part in enumerate(parts):
            folder = folder / part

            if not _make_private(folder, index >= len(parts) - 2):
                return False
    except (OSError, RuntimeError, ValueError):
        return False

    return is_in_place(place.folder / TASK_LIST_NAME, place.base)


def report_refused(path: Path) -> None:
    """Name a refused target in one stderr line, never failing the run over it."""
    shown = "".join(character if character.isprintable() else "?" for character in str(path))

    try:
        sys.stderr.buffer.write((REFUSED_HEAD + shown + REFUSED_TAIL + "\n").encode("utf-8", errors="replace"))
        sys.stderr.buffer.flush()
    except (OSError, ValueError, AttributeError):
        return
