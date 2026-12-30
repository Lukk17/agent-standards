"""Tests for quality_loop/environments.py in the quality-loop tools: each tool's pinned environment in the user's cache."""

import os
import shutil
import sys
from pathlib import Path

import pytest
from tests.quality_loop_support import RecordingRunner, write

from quality_loop import environments, process
from quality_loop.host import Host

POSIX = Host(windows=False)
WINDOWS = Host(windows=True)
MACOS = Host(windows=False, macos=True)
NATIVE = Host(windows=os.name == "nt")


@pytest.fixture
def tools(tmp_path):
    folder = tmp_path / "skill" / "tools"
    write(folder, "constraints.txt", "tree-sitter==0.26.0\n")
    for tool in environments.TOOLS:
        write(folder, f"{tool}/pyproject.toml", f"[project]\nname = '{tool}'\n")
        write(folder, f"{tool}/src/{tool}/__init__.py")
    return folder


@pytest.fixture
def cache(tmp_path, monkeypatch):
    folder = tmp_path / "cache"
    monkeypatch.setenv("XDG_CACHE_HOME", str(folder))
    monkeypatch.setenv("LOCALAPPDATA", str(folder))
    return folder / "agent-standards" / "quality-loop"


def creating_runner(host):
    """A runner whose venv step leaves an interpreter behind, the way python -m venv does."""

    def respond(argv, _cwd):
        if argv[1:3] == ["-m", "venv"]:
            python = host.venv_python(Path(argv[3]))
            python.parent.mkdir(parents=True, exist_ok=True)
            python.write_text("", encoding="utf-8")
        return 0

    return RecordingRunner(respond)


def entry_of(tools, host=NATIVE):
    return environments.owned_cache(environments.cache_dir(host)) / environments.entry_name(tools)


def built(tools, host=NATIVE, runner=None):
    entry = environments.ready_entry(tools, entry_of(tools, host), lambda _m: None)
    return entry, environments.tool_python(tools, entry, "crapper", host, runner or creating_runner(host), lambda _m: None)


@pytest.mark.parametrize(("host", "relative"), [(POSIX, "bin/python"), (WINDOWS, "Scripts/python.exe")])
def test_a_missing_environment_is_built_pinned_and_editable_from_a_copy_in_the_cache(tools, cache, host, relative, monkeypatch):
    monkeypatch.setattr(environments, "cache_dir", lambda _host: cache)
    runner = creating_runner(host)

    entry, python = built(tools, host, runner)

    venv = entry / "crapper" / ".venv"
    assert entry.parent == cache
    assert python == venv / relative
    constraints = str(tools / "constraints.txt")
    assert runner.commands == [
        [sys.executable, "-m", "venv", str(venv)],
        [str(python), *process.PIP, "-c", constraints, "setuptools"],
        [str(python), *process.PIP, "--no-build-isolation", "-c", constraints, "-e", str(entry / "crapper")],
    ]


def test_the_copy_holds_all_three_tools_side_by_side_and_nothing_is_written_beside_the_tools(tools, cache):
    before = sorted(path.relative_to(tools) for path in tools.rglob("*"))

    entry, _python = built(tools)

    assert all((entry / tool / "pyproject.toml").is_file() for tool in environments.TOOLS)
    assert sorted(path.relative_to(tools) for path in tools.rglob("*")) == before


def test_what_a_tool_launcher_left_in_its_folder_is_not_copied_and_does_not_change_the_entry(tools, cache):
    name = environments.entry_name(tools)
    for leftover in ("crapper/.venv/bin/python", "crapper/src/crapper/__pycache__/x.pyc", "crapper/src/crapper.egg-info/PKG-INFO"):
        write(tools, leftover)

    entry, _python = built(tools)

    assert entry.name == name
    assert not (entry / "crapper" / "src" / "crapper.egg-info").exists()


def test_a_ready_environment_is_reused_without_running_anything(tools, cache):
    built(tools)
    runner = RecordingRunner()

    _entry, python = built(tools, runner=runner)

    assert python is not None
    assert runner.commands == []


@pytest.mark.parametrize("changed", ["constraints.txt", "mutator/src/mutator/__init__.py"])
def test_a_changed_constraint_or_tool_file_builds_a_new_entry(tools, cache, changed):
    first, _python = built(tools)
    write(tools, changed, "# newer\n")
    runner = creating_runner(NATIVE)

    second, _python = built(tools, runner=runner)

    assert second != first
    assert len(runner.commands) == 3
    assert (second / "mutator" / "src" / "mutator" / "__init__.py").read_text(encoding="utf-8") == (
        tools / "mutator" / "src" / "mutator" / "__init__.py"
    ).read_text(encoding="utf-8")


def test_a_half_built_environment_is_built_again_from_scratch(tools, cache):
    entry, _python = built(tools)
    (entry / "crapper" / ".venv" / environments.STAMP_NAME).unlink()
    leftover = write(entry, "crapper/.venv/lib/stale.txt")
    runner = creating_runner(NATIVE)

    built(tools, runner=runner)

    assert len(runner.commands) == 3
    assert not leftover.exists()


def test_a_failed_install_reports_and_leaves_no_ready_stamp(tools, cache):
    said = []
    entry = environments.ready_entry(tools, entry_of(tools), said.append)
    runner = RecordingRunner(respond=lambda argv, _cwd: 1 if "-e" in argv else 0)

    python = environments.tool_python(tools, entry, "crapper", NATIVE, runner, said.append)

    assert python is None
    assert "network access to PyPI" in said[-1]
    assert environments.read_stamp(entry / "crapper" / ".venv") is None


def test_an_entry_no_run_used_for_the_prune_age_is_removed_and_a_recent_one_kept(tools, cache):
    days = 86400
    old = write(cache, f"old/{environments.COPIED_NAME}").parent
    recent = write(cache, f"recent/{environments.COPIED_NAME}").parent
    stopped = cache / "stopped.partial-1"
    stopped.mkdir()
    now = os.stat(recent).st_mtime
    os.utime(old / environments.COPIED_NAME, (now - 31 * days, now - 31 * days))
    os.utime(stopped, (now - 31 * days, now - 31 * days))

    assert environments.ready_tools(tools, NATIVE, creating_runner(NATIVE), lambda _m: None) is not None

    entry = entry_of(tools)
    assert sorted(path.name for path in cache.iterdir() if path.is_dir()) == sorted([entry.name, "recent"])


def test_a_copy_a_stopped_run_left_half_done_is_replaced(tools, cache):
    entry = cache / environments.entry_name(tools)
    write(entry, "crapper/pyproject.toml", "half")

    environments.ready_entry(tools, entry, lambda _m: None)

    assert (entry / "crapper" / "pyproject.toml").read_text(encoding="utf-8") == "[project]\nname = 'crapper'\n"
    assert (entry / environments.COPIED_NAME).is_file()


@pytest.mark.parametrize(
    ("host", "environ", "expected"),
    [
        pytest.param(POSIX, {"XDG_CACHE_HOME": "/xdg"}, "/xdg/agent-standards/quality-loop", id="linux-xdg"),
        pytest.param(POSIX, {"XDG_CACHE_HOME": "relative"}, "/home/u/.cache/agent-standards/quality-loop", id="linux-relative-xdg"),
        pytest.param(POSIX, {}, "/home/u/.cache/agent-standards/quality-loop", id="linux"),
        pytest.param(MACOS, {"XDG_CACHE_HOME": "/xdg"}, "/home/u/Library/Caches/agent-standards/quality-loop", id="macos"),
        pytest.param(WINDOWS, {"LOCALAPPDATA": "/appdata"}, "/appdata/agent-standards/quality-loop", id="windows"),
        pytest.param(WINDOWS, {}, "/home/u/AppData/Local/agent-standards/quality-loop", id="windows-no-localappdata"),
    ],
)
def test_the_cache_folder_is_the_users_own_on_each_system(host, environ, expected):
    assert environments.cache_dir(host, environ, Path("/home/u")).as_posix() == expected


def test_every_tool_environment_is_readied_while_the_entry_lock_is_held(tools, cache):
    name = environments.entry_name(tools)
    held = []
    build = creating_runner(NATIVE)

    def respond(argv, cwd):
        with environments.entry_lock(cache, name, wait=False) as free:
            held.append(not free)
        return build.respond(argv, cwd)

    pythons = environments.ready_tools(tools, NATIVE, RecordingRunner(respond), lambda _m: None)

    assert sorted(pythons) == sorted(environments.TOOLS)
    assert held and all(held)
    with environments.entry_lock(cache, name, wait=False) as free:
        assert free


def test_a_copy_never_replaces_an_entry_another_run_finished_first(tools, cache):
    entry = write(cache, f"{environments.entry_name(tools)}/{environments.COPIED_NAME}").parent
    theirs = write(entry, "crapper/.venv/bin/python", "theirs")

    environments._copy_tools(tools, entry)

    assert theirs.read_text(encoding="utf-8") == "theirs"
    assert [path.name for path in cache.iterdir()] == [entry.name]


def test_an_old_entry_a_run_holds_is_not_pruned(tools, cache):
    old = write(cache, f"old/{environments.COPIED_NAME}").parent
    os.utime(old / environments.COPIED_NAME, (0, 0))

    with environments.entry_lock(cache, "old"):
        environments.prune(cache, cache / "keep")
        assert old.is_dir()
    environments.prune(cache, cache / "keep")

    assert not old.exists()
    assert not (cache / f"old{environments.LOCK_SUFFIX}").exists()


def test_an_entry_a_parallel_run_removed_meanwhile_is_passed_over(tools, cache, monkeypatch):
    for name in ("gone", "old"):
        os.utime(write(cache, f"{name}/{environments.COPIED_NAME}"), (0, 0))
    real = environments._last_used

    def last_used(entry):
        if entry.name == "gone":
            raise FileNotFoundError(entry)
        return real(entry)

    monkeypatch.setattr(environments, "_last_used", last_used)

    environments.prune(cache, cache / "keep")

    assert (cache / "gone").is_dir()
    assert not (cache / "old").exists()


def test_an_entry_removed_between_the_copy_and_its_use_is_copied_again(tools, cache, monkeypatch):
    real = os.utime
    calls = []

    def utime(path, *args, **kwargs):
        if Path(path).name == environments.COPIED_NAME:
            calls.append(path)
            if len(calls) == 1:
                shutil.rmtree(Path(path).parent)
                raise FileNotFoundError(path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(environments.os, "utime", utime)

    pythons = environments.ready_tools(tools, NATIVE, creating_runner(NATIVE), lambda _m: None)

    assert pythons is not None
    assert len(calls) == 2
    assert (entry_of(tools) / environments.COPIED_NAME).is_file()


posix_only = pytest.mark.skipif(not hasattr(os, "getuid"), reason="the cache owner check needs user ids")


@posix_only
def test_a_new_cache_folder_is_the_users_alone(tools, cache):
    environments.ready_tools(tools, NATIVE, creating_runner(NATIVE), lambda _m: None)

    assert cache.stat().st_mode & 0o777 == 0o700


@posix_only
def test_a_cache_folder_others_can_write_to_is_refused_with_its_fix(tools, cache):
    cache.mkdir(parents=True)
    cache.chmod(0o777)
    said = []
    runner = creating_runner(NATIVE)

    assert environments.ready_tools(tools, NATIVE, runner, said.append) is None
    assert runner.commands == []
    assert said == [
        f"The cache folder {cache} belongs to another user or others can write to it, so the tools in it could have been "
        f"changed. Remove it, or make it yours alone with: chmod 700 {cache}"
    ]


@posix_only
def test_a_cache_folder_another_user_owns_is_refused(tools, cache, monkeypatch):
    cache.mkdir(parents=True, mode=0o700)
    monkeypatch.setattr(environments.os, "getuid", lambda: cache.stat().st_uid + 1)

    with pytest.raises(environments.UnsafeCacheError, match="belongs to another user"):
        environments.owned_cache(cache)

