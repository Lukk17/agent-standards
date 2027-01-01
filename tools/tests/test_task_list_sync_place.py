"""Where .agents/hooks/task-list-sync/ keeps one chat's list, and the places it refuses to write.

The branches that pick a folder per operating system are pure functions, so
they are checked in process for every system on any machine.
"""

import os
import stat
import sys
from pathlib import PurePosixPath, PureWindowsPath

import pytest

from tests.conftest import REPO_ROOT
from tests.task_list_sync_support import (
    HOOK,
    SESSION,
    TASK_LIST,
    WIDGET,
    data,
    environment,
    every_file,
    lines,
    plan,
    project,
    run,
    sections,
    session_folder,
    steps,
    stop,
    task,
)

PLACE = HOOK.events.place_rules


def test_a_created_task_lands_in_this_chat_s_folder_under_the_plugin_data_and_prints_nothing(project, data):
    code, out, err = run(project, data, "taskcreated", task("task-001", "Implement auth"))

    assert (code, out, err) == (0, "", "")
    assert sections(data) == {"Tasks": ["- [open] `task-001`: Implement auth"]}


def test_no_event_ever_writes_in_the_project(project, data):
    env = environment(data, CLAUDE_PROJECT_DIR=str(project))
    before = every_file(project)

    for event, payload in (
        ("taskcreated", task("1", "One")),
        ("posttooluse", plan(steps(("Read", "in_progress"), ("Fix", "pending")))),
        ("posttooluse", plan({"advance": True})),
        ("taskcompleted", task("1", "One")),
        ("sessionstart", {"session_id": SESSION, "source": "compact"}),
        ("stop", stop()),
    ):
        assert run(project, data, event, payload, env=env)[0] == 0

    assert every_file(project) == before
    assert lines(data)


def test_an_old_task_list_at_the_project_root_is_neither_read_nor_blocking_nor_changed(project, data):
    old = "- [open] `1`: Left by another chat\n"
    (project / TASK_LIST).write_text(old, encoding="utf-8")

    injected = run(project, data, "sessionstart", {"session_id": SESSION, "source": "startup"})
    stopped = run(project, data, "stop", stop())

    assert injected == (0, "", "")
    assert stopped == (0, "", "")
    assert (project / TASK_LIST).read_text(encoding="utf-8") == old


def cache_base(cache, home):
    return home / "Library" / "Caches" if sys.platform == "darwin" else cache


def test_without_plugin_data_the_list_lands_in_the_user_cache_folder(project, tmp_path):
    cache, home = tmp_path / "cache", tmp_path / "home"
    env = environment(None, XDG_CACHE_HOME=str(cache), LOCALAPPDATA=str(cache), HOME=str(home), USERPROFILE=str(home))

    run(project, None, "taskcreated", task("1", "Cached"), env=env)

    listed = cache_base(cache, home) / "agent-standards" / "task-list-sync" / "sessions" / SESSION / TASK_LIST
    assert listed.read_text(encoding="utf-8").splitlines()[-1] == "- [open] `1`: Cached"


def test_a_relative_plugin_data_value_is_never_created_and_the_cache_folder_is_used(project, tmp_path):
    cache, home = tmp_path / "cache", tmp_path / "home"
    env = environment(None, CLAUDE_PLUGIN_DATA="relative/data", XDG_CACHE_HOME=str(cache), LOCALAPPDATA=str(cache), HOME=str(home), USERPROFILE=str(home))

    run(project, None, "taskcreated", task("1", "Cached"), env=env)

    assert not (project / "relative").exists()
    assert list(cache_base(cache, home).rglob(TASK_LIST))


POSIX_HOME = PurePosixPath("/home/someone")
WINDOWS_HOME = PureWindowsPath("C:/Users/someone")
WINDOWS_DATA = "C:\\Users\\someone\\.claude\\plugins\\data\\x"
WINDOWS_LOCAL = "C:\\Users\\someone\\AppData\\Local"
CACHE_PARTS = ("agent-standards", "task-list-sync", "sessions")
DATA_PARTS = ("sessions",)


@pytest.mark.parametrize(
    "windows,macos,environ,expected",
    [
        (False, False, {"CLAUDE_PLUGIN_DATA": "/data/hook-task-list-sync"}, (PurePosixPath("/data/hook-task-list-sync"), DATA_PARTS)),
        (False, False, {"CLAUDE_PLUGIN_DATA": "relative/data"}, (POSIX_HOME / ".cache", CACHE_PARTS)),
        (False, False, {"XDG_CACHE_HOME": "/var/cache/someone"}, (PurePosixPath("/var/cache/someone"), CACHE_PARTS)),
        (False, False, {"XDG_CACHE_HOME": "relative/cache"}, (POSIX_HOME / ".cache", CACHE_PARTS)),
        (False, False, {"XDG_CACHE_HOME": "C:\\cache"}, (POSIX_HOME / ".cache", CACHE_PARTS)),
        (False, False, {}, (POSIX_HOME / ".cache", CACHE_PARTS)),
        (False, True, {"XDG_CACHE_HOME": "/var/cache/someone"}, (POSIX_HOME / "Library" / "Caches", CACHE_PARTS)),
        (True, False, {"CLAUDE_PLUGIN_DATA": WINDOWS_DATA}, (PureWindowsPath(WINDOWS_DATA), DATA_PARTS)),
        (True, False, {"CLAUDE_PLUGIN_DATA": "\\\\server\\share\\data"}, (PureWindowsPath("\\\\server\\share\\data"), DATA_PARTS)),
        (True, False, {"CLAUDE_PLUGIN_DATA": "/data/hook-task-list-sync", "LOCALAPPDATA": WINDOWS_LOCAL}, (PureWindowsPath(WINDOWS_LOCAL), CACHE_PARTS)),
        (True, False, {"CLAUDE_PLUGIN_DATA": "///data", "LOCALAPPDATA": WINDOWS_LOCAL}, (PureWindowsPath(WINDOWS_LOCAL), CACHE_PARTS)),
        (True, False, {"CLAUDE_PLUGIN_DATA": "C:data", "LOCALAPPDATA": WINDOWS_LOCAL}, (PureWindowsPath(WINDOWS_LOCAL), CACHE_PARTS)),
        (True, False, {"LOCALAPPDATA": WINDOWS_LOCAL}, (PureWindowsPath(WINDOWS_LOCAL), CACHE_PARTS)),
        (True, False, {"LOCALAPPDATA": "/Users/someone/AppData/Local"}, (WINDOWS_HOME / "AppData" / "Local", CACHE_PARTS)),
        (True, False, {"LOCALAPPDATA": "relative"}, (WINDOWS_HOME / "AppData" / "Local", CACHE_PARTS)),
        (True, False, {"XDG_CACHE_HOME": "/var/cache/someone"}, (WINDOWS_HOME / "AppData" / "Local", CACHE_PARTS)),
        (True, False, {}, (WINDOWS_HOME / "AppData" / "Local", CACHE_PARTS)),
    ],
    ids=[
        "posix-plugin-data",
        "posix-relative-plugin-data",
        "linux-xdg-cache-home",
        "linux-relative-xdg-cache-home",
        "linux-drive-letter-xdg-cache-home",
        "linux-default",
        "macos",
        "windows-plugin-data",
        "windows-unc-plugin-data",
        "windows-drive-less-rooted-plugin-data",
        "windows-three-separator-plugin-data",
        "windows-drive-relative-plugin-data",
        "windows-localappdata",
        "windows-drive-less-rooted-localappdata",
        "windows-relative-localappdata",
        "windows-ignores-xdg-cache-home",
        "windows-default",
    ],
)
def test_each_system_keeps_the_sessions_in_its_own_per_user_folder_in_its_own_path_spelling(windows, macos, environ, expected):
    home = WINDOWS_HOME if windows else POSIX_HOME

    base, parts = PLACE.sessions_base(windows, macos, environ, home)

    assert (type(base), base, parts) == (type(expected[0]), *expected)


def test_a_windows_absolute_path_follows_the_runner_s_rule_in_hooks_js():
    runner = (REPO_ROOT / ".agents" / "plugin" / "hooks.js").read_text(encoding="utf-8")

    assert "const WINDOWS_ABSOLUTE = /" + PLACE.WINDOWS_ABSOLUTE.pattern + "/\n" in runner


def modes(paths):
    return [stat.S_IMODE(os.stat(path).st_mode) for path in paths]


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps no POSIX mode bits")
def test_every_folder_the_hook_creates_and_every_file_it_writes_is_private_under_a_world_readable_umask(project, tmp_path):
    cache, home = tmp_path / "cache", tmp_path / "home"
    env = environment(None, XDG_CACHE_HOME=str(cache), HOME=str(home), USERPROFILE=str(home))
    previous = os.umask(0o022)

    try:
        run(project, None, "taskcreated", task("1", "Private"), env=env)
    finally:
        os.umask(previous)

    folder = cache_base(cache, home) / "agent-standards"
    created = [folder, folder / "task-list-sync", folder / "task-list-sync" / "sessions", folder / "task-list-sync" / "sessions" / SESSION]
    assert modes(created) == [0o700] * 4
    assert set(modes(created[-1].iterdir())) == {0o600}


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps no POSIX mode bits")
def test_an_existing_sessions_folder_and_session_folder_are_made_private_again(project, data):
    sessions = data / "sessions"
    session_folder(data).mkdir(parents=True)
    os.chmod(sessions, 0o755)
    os.chmod(session_folder(data), 0o755)

    run(project, data, "taskcreated", task("1", "Private again"))

    assert modes([sessions, session_folder(data)]) == [0o700, 0o700]


def test_a_payload_with_no_session_id_writes_nothing_and_allows(project, data):
    results = [
        run(project, data, "taskcreated", {"task_id": "1", "task_subject": "No chat"}),
        run(project, data, "posttooluse", {"tool_name": "mcp__ccd_turn__update_plan", "tool_input": steps(("Read", "in_progress"))}),
        run(project, data, "sessionstart", {}),
        run(project, data, "stop", {}),
    ]

    assert results == [(0, "", "")] * 4
    assert not data.exists()


def test_a_camel_case_session_id_is_not_a_session_id(project, data):
    assert run(project, data, "taskcreated", {"sessionId": SESSION, "task_id": "1", "task_subject": "Camel"}) == (0, "", "")
    assert not data.exists()


@pytest.mark.parametrize(
    "session",
    ["../escape", "a/b", "a\\b", "..", ".", ".hidden", "trailing.", "con", "NUL.txt", "lpt9", "x" * 129, " padded", "tab\tid", 123, None],
    ids=ascii,
)
def test_an_unsafe_session_id_writes_nothing_and_allows(project, data, session):
    code, out, err = run(project, data, "taskcreated", {"session_id": session, "task_id": "1", "task_subject": "Unsafe"})

    assert (code, out, err) == (0, "", "")
    assert not data.exists()
    assert every_file(project) == [".agents", ".agents/hooks"]


@pytest.mark.parametrize("session", ["ses_3f9a1b2c4d", "8f14e45f-ceea-467a-9575-6e0c0c0a1a01", "a", "v1.2_x"])
def test_a_session_id_of_letters_digits_dots_dashes_and_underscores_is_accepted(project, data, session):
    run(project, data, "taskcreated", task("1", "Safe", session=session))

    assert lines(data, session) == ["- [open] `1`: Safe"]


def test_a_linked_task_list_is_neither_read_into_context_nor_written_through(project, data, tmp_path):
    secret = tmp_path / "id_ed25519"
    secret.write_text("- [open] `1`: PRIVATE KEY MATERIAL\n", encoding="utf-8")
    session_folder(data).mkdir(parents=True)
    (session_folder(data) / TASK_LIST).symlink_to(secret)

    injected = run(project, data, "sessionstart", {"session_id": SESSION})
    run(project, data, "taskcreated", task("task-001", "Planted text"))

    assert injected == (0, "", "")
    assert secret.read_text(encoding="utf-8") == "- [open] `1`: PRIVATE KEY MATERIAL\n"


def test_a_linked_widget_is_not_written_through(project, data, tmp_path):
    victim = tmp_path / ".bashrc"
    victim.write_text("alias ll='ls -l'\n", encoding="utf-8")
    session_folder(data).mkdir(parents=True)
    (session_folder(data) / WIDGET).symlink_to(victim)

    run(project, data, "taskcreated", task("task-001", "Implement auth"))

    assert victim.read_text(encoding="utf-8") == "alias ll='ls -l'\n"


def test_a_session_folder_linked_elsewhere_is_refused_on_stderr_and_nothing_lands_behind_the_link(project, data, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (data / "sessions").mkdir(parents=True)
    session_folder(data).symlink_to(outside, target_is_directory=True)

    code, out, err = run(project, data, "taskcreated", task("task-001", "Implement auth"))

    assert (code, out) == (0, "")
    assert err.startswith("task-list-sync: refused to write ")
    assert list(outside.iterdir()) == []


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes need a POSIX system")
def test_a_task_list_that_is_a_named_pipe_is_refused_in_one_stderr_line(project, data):
    session_folder(data).mkdir(parents=True)
    os.mkfifo(session_folder(data) / TASK_LIST)

    code, out, err = run(project, data, "taskcreated", task("task-001", "Implement auth"))

    assert (code, out) == (0, "")
    assert err.splitlines() == [
        "task-list-sync: refused to write " + str(session_folder(data) / TASK_LIST) + ", not a regular file in place inside the session folder"
    ]
