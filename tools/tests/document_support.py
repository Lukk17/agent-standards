"""The commands the documents show, as the suites read them.

A document holds each runnable command in a fenced block of its own, so a
suite picks one block by its language and a phrase only that block holds. A
consumer takes upstream's files with one `git checkout agent-standards/master
--` line per import, so a suite reads each such line as its pathspec.
"""

import re
import shlex
from collections.abc import Iterable
from pathlib import Path

IMPORT_PREFIX = "git checkout agent-standards/master -- "


def fenced_block(path: Path, language: str, phrase: str) -> str:
    """The one fenced block of path in language that holds phrase."""
    blocks = [block for block in re.findall(rf"```{language}\n(.*?)\n```", path.read_text(encoding="utf-8"), re.S) if phrase in block]
    assert len(blocks) == 1, f"expected one {language} block of {path.name} holding {phrase!r}, found {len(blocks)}"
    return blocks[0]


def documented_imports(documents: Iterable[Path]) -> list[tuple[str, list[str]]]:
    """Every checkout of upstream in documents, as document name and pathspec."""
    return [
        (document.name, shlex.split(line.strip().removeprefix(IMPORT_PREFIX)))
        for document in documents
        for line in document.read_text(encoding="utf-8").splitlines()
        if line.strip().startswith(IMPORT_PREFIX)
    ]
