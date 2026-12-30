"""What differs between Windows and the POSIX systems for the wrapper: paths, shells and executables."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath


@dataclass(frozen=True, slots=True)
class Host:
    """The operating system the wrapper runs on, passed around so tests can pick either one."""

    windows: bool
    macos: bool = False

    @classmethod
    def current(cls) -> Host:
        return cls(windows=os.name == "nt", macos=sys.platform == "darwin")

    def cache_home(self, environ: Mapping[str, str], home: Path) -> Path:
        """The folder this user keeps rebuildable files in: `%LOCALAPPDATA%` on Windows, `~/Library/Caches` on macOS,
        and `$XDG_CACHE_HOME` or `~/.cache` elsewhere."""
        if self.windows:
            local = environ.get("LOCALAPPDATA", "")
            return Path(local) if local else home / "AppData" / "Local"
        if self.macos:
            return home / "Library" / "Caches"
        xdg = environ.get("XDG_CACHE_HOME", "")
        return Path(xdg) if xdg and PurePosixPath(xdg).is_absolute() else home / ".cache"

    def launcher(self, tools_dir: Path, root: Path) -> str:
        """How a user in root starts the wrapper: `run.cmd` on Windows and `run` elsewhere, by its path from root when
        the tools sit inside the project, else by its full path."""
        path = tools_dir / ("run.cmd" if self.windows else "run")
        try:
            relative = path.relative_to(root)
        except ValueError:
            return str(path)
        return str(PureWindowsPath(relative.as_posix())) if self.windows else relative.as_posix()

    def venv_python(self, venv: Path) -> Path:
        """The interpreter inside a virtual environment, `Scripts\\python.exe` on Windows."""
        if self.windows:
            return venv / "Scripts" / "python.exe"
        return venv / "bin" / "python"

    def join(self, argv: Sequence[str]) -> str:
        """One command line for a tool's `--coverage-command` or `--test-command`.

        The tools run that string in a shell: cmd.exe on Windows, /bin/sh elsewhere,
        so each one gets the quoting its own shell reads.
        """
        if self.windows:
            return subprocess.list2cmdline(list(argv))
        return shlex.join(argv)

    def then(self, *commands: str) -> str:
        """Commands that run one after another whatever each one returns, ending with the last one's status."""
        return (" & " if self.windows else " ; ").join(commands)

    def which(self, name: str) -> str | None:
        """The full path of an executable on PATH, which finds `npm.cmd` for `npm` on Windows."""
        return shutil.which(name)
