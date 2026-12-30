"""Which supported languages a project holds, found the way Robert C. Martin's tools find them.

The extension map, the skipped directories and the test-file rules repeat crapper's
`discover.py`, with the `.cljd` extension dryer adds. The wrapper runs under the user's
own Python and cannot import the tools from their environments, so it keeps this copy.

The wrapper also leaves out the folders AI agents read their skills, subagents and settings
from, which the tools do not know: a project that carries the quality-loop skill holds the
tools themselves there. It hands the tools every other top-level folder and source file as a
`--source-root`, so they walk the same files.
"""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

CLOJURE = "clojure"
GO = "go"
JAVA = "java"
PYTHON = "python"
RUST = "rust"
TYPESCRIPT = "typescript"

SUPPORTED = (CLOJURE, GO, JAVA, PYTHON, RUST, TYPESCRIPT)

EXTENSIONS: dict[str, str] = {
    ".clj": CLOJURE,
    ".cljc": CLOJURE,
    ".cljs": CLOJURE,
    ".cljd": CLOJURE,
    ".bb": CLOJURE,
    ".java": JAVA,
    ".go": GO,
    ".ts": TYPESCRIPT,
    ".tsx": TYPESCRIPT,
    ".mts": TYPESCRIPT,
    ".cts": TYPESCRIPT,
    ".js": TYPESCRIPT,
    ".jsx": TYPESCRIPT,
    ".mjs": TYPESCRIPT,
    ".cjs": TYPESCRIPT,
    ".rs": RUST,
    ".py": PYTHON,
}

SKIPPED_DIRECTORIES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".idea",
        ".venv",
        "venv",
        "node_modules",
        "vendor",
        "target",
        "dist",
        "build",
        "out",
        "coverage",
        ".metrics",
        "testdata",
        "__pycache__",
        ".clj-kondo",
        "test",
        "tests",
        "spec",
        "specs",
        "__tests__",
    }
)

AGENT_FOLDERS = frozenset({".agents", ".claude", ".opencode", ".kilo", ".codex", ".github/agents"})

_TEST_SUFFIXES = (
    "_test.go",
    "_test.clj",
    "_test.cljc",
    "_test.cljs",
    "_test.cljd",
    "_test.bb",
    "_test.py",
    ".test.ts",
    ".spec.ts",
    ".test.tsx",
    ".spec.tsx",
    ".test.mts",
    ".spec.mts",
    ".test.cts",
    ".spec.cts",
    ".test.js",
    ".spec.js",
    ".test.jsx",
    ".spec.jsx",
    ".test.mjs",
    ".spec.mjs",
    ".test.cjs",
    ".spec.cjs",
)


def language_of(path: Path) -> str | None:
    """The language a source file is written in, or None for any other file."""
    if path.name.endswith(".d.ts"):
        return None
    return EXTENSIONS.get(path.suffix)


def is_test_file(path: Path) -> bool:
    """True for a file the tools treat as a test rather than as source to measure."""
    name = path.name
    if name == "conftest.py" or name.endswith(_TEST_SUFFIXES):
        return True
    return name.startswith("test_") and name.endswith(".py")


def _skipped(relative: PurePosixPath) -> bool:
    """True for a folder the measuring leaves out: one the tools skip by name, or an agent folder."""
    return relative.name in SKIPPED_DIRECTORIES or relative.as_posix() in AGENT_FOLDERS


def _measured(path: Path) -> bool:
    return language_of(path) is not None and not is_test_file(path)


def source_files(root: Path) -> list[Path]:
    """Every source file under root that the tools measure, sorted."""
    found: list[Path] = []
    for directory, subdirectories, names in os.walk(root):
        here = PurePosixPath(Path(directory).relative_to(root).as_posix())
        subdirectories[:] = sorted(name for name in subdirectories if not _skipped(here / name))
        found.extend(path for name in sorted(names) if _measured(path := Path(directory) / name))
    return found


def source_roots(root: Path) -> list[str]:
    """The `--source-root` paths that make the tools walk exactly the files `source_files` finds.

    Every top-level folder that is not skipped and every top-level source file, and inside a folder that holds an agent
    folder deeper down, such as `.github`, the same one level further. A linked folder is left out, as the tools' own
    walk leaves it out.
    """
    return _roots_in(root, PurePosixPath())


def _roots_in(root: Path, relative: PurePosixPath) -> list[str]:
    roots: list[str] = []
    for path in sorted((root / relative).iterdir(), key=lambda entry: entry.name):
        inner = relative / path.name
        if path.is_dir() and not path.is_symlink():
            if _skipped(inner):
                continue
            if any(PurePosixPath(folder).is_relative_to(inner) for folder in AGENT_FOLDERS):
                roots.extend(_roots_in(root, inner))
            else:
                roots.append(inner.as_posix())
        elif path.is_file() and _measured(path):
            roots.append(inner.as_posix())
    return roots


def measured(root: Path, path: Path) -> bool:
    """True for a file under root the tools measure: a source file outside every skipped folder."""
    relative = PurePosixPath(path.relative_to(root).as_posix())
    folders = [relative.parents[index] for index in range(len(relative.parts) - 1)]
    return _measured(path) and not any(_skipped(folder) for folder in folders)


def detect_languages(root: Path) -> tuple[str, ...]:
    """The supported languages with at least one source file under root, in SUPPORTED order."""
    present = {language_of(path) for path in source_files(root)}
    return tuple(language for language in SUPPORTED if language in present)


def extension_filters(language: str) -> tuple[str, ...]:
    """The path fragments that select one language's files through the tools' filter arguments."""
    return tuple(sorted(extension for extension, owner in EXTENSIONS.items() if owner == language))
