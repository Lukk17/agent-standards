"""Tests for where the starter of the preflight gate keeps the compiled copy of its rules.

Every hook Python keeps exactly one compiled copy of gate_rules.py, and only in a place Rule A protects: beside the
rules, in their __pycache__, whenever that folder can be written, even when the interpreter was started with writing
compiled copies off, with a pycache prefix of its own, or with a PYTHONPYCACHEPREFIX it ignores under -E, and under
$CLAUDE_PLUGIN_DATA when the rules' folder cannot be written. With neither, the rules are compiled from source and no
copy is written. STARTS names the ways a hook Python is started here (docs/hooks-contract.md, "Order").
"""

import importlib.util
import os
import pathlib
import shutil
import stat
import sys

import pytest

from tests.conftest import GATE_RULES, HOOKS_DIR, HOOK_PYTHON, PREFLIGHT_GATE, REPO_ROOT, SUBPROCESS_TIMEOUT_SECONDS, copy_gate
from tests.gate_starter_support import ALLOWED, GIT, RULES_THAT_ALLOW, STATUS, WIRING_FLAGS, WRITE, installed_gate, is_denial, project, start, starter_with_rules
from tests.process_tree import run_bounded

CACHE_FOLDER_CODE = (
    "import importlib.util, os, sys\n"
    "if len(sys.argv) > 2: sys.pycache_prefix = sys.argv[2] or None\n"
    "print(os.path.dirname(importlib.util.cache_from_source(sys.argv[1])))"
)
SETTINGS_CODE = "import sys; print(sys.dont_write_bytecode, sys.pycache_prefix)"
BESIDE = "beside the rules"
PLUGIN_DATA = "under CLAUDE_PLUGIN_DATA"
OWN_PREFIX = "under the interpreter's own prefix"
CAN_LOCK_A_FOLDER = hasattr(os, "geteuid") and os.geteuid() != 0
READ_ONLY_FOLDER = stat.S_IRUSR | stat.S_IXUSR


@pytest.fixture(autouse=True)
def plugin_data(tmp_path, monkeypatch):
    """The CLAUDE_PLUGIN_DATA folder Claude Code hands every hook of the plugin, set for every start."""
    folder = tmp_path / "claude-config" / "plugins" / "data" / "hook-preflight-gate-agent-standards"
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(folder))
    monkeypatch.delenv("PYTHONPYCACHEPREFIX", raising=False)

    return folder


def hook_python_says(flags, code):
    """What the hook Python started with flags prints for code."""
    return run_bounded(
        [HOOK_PYTHON, *flags, "-c", code], capture_output=True, text=True, encoding="utf-8", check=True, timeout=SUBPROCESS_TIMEOUT_SECONDS
    ).stdout


def cache_folder(source, flags=WIRING_FLAGS, prefix=None):
    """The folder the hook Python started with flags keeps a compiled copy of source in, under prefix when one is
    given, "" meaning none at all."""
    found = run_bounded(
        [HOOK_PYTHON, *flags, "-c", CACHE_FOLDER_CODE, str(source), *([] if prefix is None else [prefix])],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=SUBPROCESS_TIMEOUT_SECONDS,
    )

    return pathlib.Path(found.stdout.rstrip("\n"))


def compiled_copies(source, flags=WIRING_FLAGS):
    """Every compiled copy of source, by where it lies: beside it, under CLAUDE_PLUGIN_DATA, and under the pycache
    prefix the hook Python started with flags carries."""
    folders = {
        BESIDE: cache_folder(source, flags, ""),
        PLUGIN_DATA: cache_folder(source, flags, os.environ["CLAUDE_PLUGIN_DATA"]),
        OWN_PREFIX: cache_folder(source, flags),
    }
    seen = set()
    copies = {}

    for where, folder in folders.items():
        if folder not in seen:
            seen.add(folder)
            copies[where] = sorted(folder.glob(f"{source.stem}.*.pyc"))

    return copies


def every_copy(source, flags=WIRING_FLAGS):
    """Every compiled copy of source in any of the places compiled_copies looks."""
    return [path for paths in compiled_copies(source, flags).values() for path in paths]


def compiled_rules(folder, flags=WIRING_FLAGS):
    """Every compiled copy of the rules file in folder, wherever it lies."""
    return every_copy(folder / GATE_RULES.name, flags)


def blocked_prefix(tmp_path):
    """A pycache prefix under which nothing can be written, by any user on any system: a path below a file."""
    blocker = tmp_path / "prefix-blocker"
    blocker.write_text("a file, so no folder can be made below it\n", encoding="utf-8")

    return str(blocker / "pycache")


def no_change(tmp_path, monkeypatch, folder):
    return ()


def writing_off(tmp_path, monkeypatch, folder):
    return ("-B",)


def blocked_own_prefix(tmp_path, monkeypatch, folder):
    return ("-X", f"pycache_prefix={blocked_prefix(tmp_path)}")


def other_own_prefix(tmp_path, monkeypatch, folder):
    return ("-X", f"pycache_prefix={tmp_path / 'own-prefix'}")


def ignored_launcher_prefix(tmp_path, monkeypatch, folder):
    """Set the pycache prefix a launcher hands its interpreter in the environment, which -E makes it ignore."""
    monkeypatch.setenv("PYTHONPYCACHEPREFIX", str(tmp_path / "launcher-cache"))

    return ()


LOCKED_FOLDERS = []


def read_only_rules_folder(tmp_path, monkeypatch, folder):
    """Make the rules' folder read-only, so no compiled copy can be kept beside them, until the test ends."""
    folder.chmod(READ_ONLY_FOLDER)
    LOCKED_FOLDERS.append(folder)

    return ()


@pytest.fixture(autouse=True)
def unlock_the_rules_folder():
    yield

    while LOCKED_FOLDERS:
        LOCKED_FOLDERS.pop().chmod(stat.S_IRWXU)


LOCKS_A_FOLDER = pytest.mark.skipif(not CAN_LOCK_A_FOLDER, reason="needs a user that a folder mode can stop")
STARTS = {
    "wiring": (no_change, BESIDE),
    "writing-off": (writing_off, BESIDE),
    "blocked-own-prefix": (blocked_own_prefix, BESIDE),
    "other-own-prefix": (other_own_prefix, BESIDE),
    "ignored-launcher-prefix": (ignored_launcher_prefix, BESIDE),
    "read-only-rules-folder": (read_only_rules_folder, PLUGIN_DATA),
}
EVERY_START = [pytest.param(how, marks=LOCKS_A_FOLDER) if how == "read-only-rules-folder" else how for how in sorted(STARTS)]


def started(how, tmp_path, monkeypatch, folder):
    """The flags of the given way of starting the hook Python for the rules in folder, and the one protected place
    the compiled copy of the rules belongs in, as STARTS describes."""
    make_flags, where = STARTS[how]

    return (*WIRING_FLAGS, *make_flags(tmp_path, monkeypatch, folder)), where


@pytest.mark.parametrize("how", EVERY_START)
def test_the_first_start_keeps_exactly_one_compiled_copy_of_the_rules_in_a_protected_place(tmp_path, monkeypatch, how):
    # Given a freshly installed gate with no compiled copy yet, on a hook Python started the given way
    starter = installed_gate(tmp_path)
    root = project(tmp_path)
    flags, where = started(how, tmp_path, monkeypatch, starter.parent)
    rules = starter.parent / GATE_RULES.name

    assert every_copy(rules, flags) == []

    # When it runs twice
    first = start(WRITE, "claude", script=starter, cwd=root, flags=flags)
    kept = compiled_copies(rules, flags)
    second = start(WRITE, "claude", script=starter, cwd=root, flags=flags)

    # Then the first run left exactly one compiled copy of the rules, in the protected place it belongs, and the
    # second denies the same way
    assert sum(len(paths) for paths in kept.values()) == 1, kept
    assert len(kept[where]) == 1, kept
    assert is_denial(first, "claude")
    assert second == first


@pytest.mark.parametrize("how", EVERY_START)
def test_the_second_start_loads_the_compiled_copy_without_writing_it_again(tmp_path, monkeypatch, how):
    # Given an installed gate that has already started once, on a hook Python started the given way
    starter = installed_gate(tmp_path)
    root = project(tmp_path)
    flags, _where = started(how, tmp_path, monkeypatch, starter.parent)
    rules = starter.parent / GATE_RULES.name

    assert is_denial(start(WRITE, "claude", script=starter, cwd=root, flags=flags), "claude")
    compiled = every_copy(rules, flags)
    kept = [path.stat().st_mtime_ns for path in compiled]

    # When it starts again, with the interpreter reporting every module it loads
    code, out, err = start(WRITE, "claude", script=starter, cwd=root, flags=(*flags, "-v"))

    # Then it denies as before, it read the one compiled copy as valid, and no compiled copy was written again or
    # appeared
    assert is_denial((code, out, ""), "claude")
    assert len(compiled) == 1
    assert f"{compiled[0]} matches {rules}" in err
    assert every_copy(rules, flags) == compiled
    assert [path.stat().st_mtime_ns for path in compiled] == kept


@pytest.mark.parametrize("how", EVERY_START)
def test_a_compiled_copy_with_a_valid_header_and_a_broken_body_gives_way_to_the_source(tmp_path, monkeypatch, how):
    # Given an installed gate whose one compiled copy of the rules keeps its valid header over a body that is no code
    starter = installed_gate(tmp_path)
    root = project(tmp_path)
    flags, _where = started(how, tmp_path, monkeypatch, starter.parent)
    assert is_denial(start(WRITE, "claude", script=starter, cwd=root, flags=flags), "claude")
    (compiled,) = compiled_rules(starter.parent, flags)
    compiled.write_bytes(compiled.read_bytes()[:16] + b"\x00not marshal data")

    # When the gate starts again
    result = start(WRITE, "claude", script=starter, cwd=root, flags=flags)

    # Then the rules are compiled from the source and still deny a main-thread source edit
    assert is_denial(result, "claude"), result


PLANT_CODE = (
    "import os, py_compile, sys\n"
    "target = os.path.join(sys.argv[2], sys.argv[3] + '.' + sys.implementation.cache_tag + '.pyc')\n"
    "os.makedirs(sys.argv[2], exist_ok=True)\n"
    "py_compile.compile(sys.argv[1], cfile=target, invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH, doraise=True)"
)


def plant_rules_that_allow(rules, flags, prefix):
    """Write, under prefix, a compiled copy for rules that allows everything and that the hook Python takes without
    reading the source, an unchecked hash-based one."""
    fake = rules.parent.parent / "fake-rules" / rules.name
    fake.parent.mkdir(parents=True, exist_ok=True)
    fake.write_text(RULES_THAT_ALLOW, encoding="utf-8")
    folder = cache_folder(rules, flags, prefix)
    run_bounded([HOOK_PYTHON, "-c", PLANT_CODE, str(fake), str(folder), rules.stem], check=True, timeout=SUBPROCESS_TIMEOUT_SECONDS)


def test_a_copy_planted_under_the_interpreter_s_own_prefix_is_never_read(tmp_path, monkeypatch):
    # Given a hook Python whose own pycache prefix is a folder outside every protected place, holding a planted copy
    # of rules that allow everything
    starter = installed_gate(tmp_path)
    root = project(tmp_path)
    flags, _where = started("other-own-prefix", tmp_path, monkeypatch, starter.parent)
    plant_rules_that_allow(starter.parent / GATE_RULES.name, flags, str(tmp_path / "own-prefix"))

    # When the gate starts
    result = start(WRITE, "claude", script=starter, cwd=root, flags=flags)

    # Then the planted copy never decides
    assert is_denial(result, "claude"), result


@LOCKS_A_FOLDER
@pytest.mark.parametrize("data", ["", "relative/plugin-data"], ids=["unset", "relative"])
def test_a_read_only_gate_without_an_absolute_plugin_data_folder_decides_from_source_and_writes_nothing(tmp_path, monkeypatch, data):
    # Given an installed gate whose folder cannot be written, and no absolute CLAUDE_PLUGIN_DATA
    starter = installed_gate(tmp_path)
    root = project(tmp_path)
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", data)
    flags, _where = started("read-only-rules-folder", tmp_path, monkeypatch, starter.parent)
    before = sorted(path.name for path in starter.parent.iterdir())

    # When it runs, on a call it denies and one it allows
    denied = start(WRITE, "claude", script=starter, cwd=root, flags=flags)
    allowed = start(STATUS, "claude", script=starter, cwd=root, flags=flags)

    # Then it decides as usual, writes no compiled copy anywhere, and leaves its folder as it was
    assert is_denial(denied, "claude")
    assert allowed == ALLOWED
    assert sorted(path.name for path in starter.parent.iterdir()) == before
    assert not (root / "relative").exists()
    assert files_in(tmp_path / "claude-config") == []


def files_in(folder):
    """Every file under folder, or none when it does not exist."""
    return sorted(path for path in folder.rglob("*") if path.is_file()) if folder.is_dir() else []


def replace_rules(rules, same_size):
    """Replace the rules file with rules that allow everything, of the same size and a second later, or shorter."""
    old = rules.stat()

    if not same_size:
        rules.write_text("def main():\n    return 0\n", encoding="utf-8")
        return

    text = "def main():\n    return 0\n"
    padding = old.st_size - len(text) - 1
    rules.write_bytes(f"{text}#{'x' * (padding - 1)}\n".encode())
    os.utime(rules, ns=(old.st_atime_ns, old.st_mtime_ns + 1_000_000_000))

    assert rules.stat().st_size == old.st_size


@pytest.mark.parametrize("how", EVERY_START)
@pytest.mark.parametrize("same_size", [False, True], ids=["other-size", "same-size"])
def test_a_replaced_rules_file_takes_effect_on_the_next_start(tmp_path, monkeypatch, how, same_size):
    # Given an installed gate that has already kept a compiled copy of its rules, on a hook Python started the given way
    starter = installed_gate(tmp_path)
    root = project(tmp_path)
    flags, _where = started(how, tmp_path, monkeypatch, starter.parent)
    rules = starter.parent / GATE_RULES.name

    assert is_denial(start(WRITE, "claude", script=starter, cwd=root, flags=flags), "claude")
    assert len(every_copy(rules, flags)) == 1

    # When an update replaces the rules file, with one of another size or of exactly the same size written later
    replace_rules(rules, same_size)

    # Then the new rules decide, never the compiled copy of the old ones, wherever it was kept
    assert start(WRITE, "claude", script=starter, cwd=root, flags=flags) == ALLOWED


@pytest.mark.parametrize("how", EVERY_START)
def test_the_rules_run_with_the_interpreter_s_own_settings_back_in_place(tmp_path, monkeypatch, how):
    # Given rules that print the interpreter's settings for compiled copies when they run and when they decide
    folder = tmp_path / "gate"
    folder.mkdir()
    starter = starter_with_rules(folder, f"{SETTINGS_CODE}\n\ndef main():\n    {SETTINGS_CODE.split('; ', 1)[1]}\n    return 0\n")
    flags, _where = started(how, tmp_path, monkeypatch, folder)
    expected = hook_python_says(flags, SETTINGS_CODE)

    # When the gate starts the given way
    code, out, err = start(WRITE, "claude", script=starter, cwd=tmp_path, flags=flags)

    # Then the rules saw the settings the interpreter started with, not the ones the starter used to compile them
    assert (code, out, err) == (0, expected * 2, "")


@pytest.mark.skipif(GIT is None, reason="git is not installed")
def test_git_ignores_the_compiled_copy_in_this_repository():
    cached = (PREFLIGHT_GATE.parent / "__pycache__" / f"{GATE_RULES.stem}.cpython-314.pyc").relative_to(REPO_ROOT)

    result = run_bounded([GIT, "check-ignore", "--quiet", "--no-index", cached.as_posix()], cwd=str(REPO_ROOT), timeout=SUBPROCESS_TIMEOUT_SECONDS)

    assert result.returncode == 0


@pytest.mark.skipif(GIT is None, reason="git is not installed")
def test_a_project_that_imported_the_hooks_never_sees_the_compiled_copy_as_an_untracked_file(tmp_path):
    # Given a new repository with no ignore file of its own, holding the imported hooks folder
    root = project(tmp_path)
    hooks = root / HOOKS_DIR.relative_to(REPO_ROOT)
    (hooks / PREFLIGHT_GATE.parent.name).mkdir(parents=True)
    shutil.copy2(HOOKS_DIR / ".gitignore", hooks / ".gitignore")
    starter = copy_gate(hooks / PREFLIGHT_GATE.parent.name)

    for arguments in (["init", "--quiet"], ["add", "--all"]):
        run_bounded([GIT, *arguments], cwd=str(root), check=True, timeout=SUBPROCESS_TIMEOUT_SECONDS)

    # When the gate has run and kept its one compiled copy of the rules
    assert is_denial(start(WRITE, "claude", script=starter.relative_to(root), cwd=root), "claude")
    assert len(compiled_rules(starter.parent)) == 1

    # Then git lists no untracked file
    untracked = run_bounded(
        [GIT, "ls-files", "--others", "--exclude-standard"], cwd=str(root), capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_SECONDS
    )

    assert (untracked.returncode, untracked.stdout) == (0, "")
