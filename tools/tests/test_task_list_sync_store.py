"""How .agents/hooks/task-list-sync/ reads, writes and prunes one chat's list under that chat's lock."""

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest

from tests.task_list_sync_support import (
    HOOK,
    LOCK,
    OLD_DAYS,
    OTHER_SESSION,
    SESSION,
    TASK_LIST,
    WIDGET,
    age,
    data,
    lines,
    old_session,
    plan,
    project,
    run,
    session_folder,
    steps,
    stop,
    task,
    write_list,
)

EVENTS = HOOK.events
STORE = EVENTS.store
PLACE = EVENTS.place_rules


def test_two_chats_keep_their_own_lists_and_the_same_task_id_never_collides(project, data):
    run(project, data, "taskcreated", task("1", "First chat's work"))
    run(project, data, "taskcreated", task("1", "Second chat's work", session=OTHER_SESSION))
    run(project, data, "taskcompleted", task("1", "First chat's work"))

    assert lines(data) == ["- [done] `1`: First chat's work"]
    assert lines(data, OTHER_SESSION) == ["- [open] `1`: Second chat's work"]


def test_two_chats_writing_twenty_tasks_at_once_each_keep_every_line(project, data):
    calls = [(session, str(number)) for number in range(10) for session in (SESSION, OTHER_SESSION)]

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        results = list(pool.map(lambda call: run(project, data, "taskcreated", task(call[1], "Job " + call[1], session=call[0])), calls))

    assert all(result[0] == 0 for result in results)

    for session in (SESSION, OTHER_SESSION):
        assert sorted(lines(data, session)) == sorted("- [open] `" + str(number) + "`: Job " + str(number) for number in range(10))


def test_the_widget_beside_the_list_shows_the_plan_and_the_tasks_with_their_totals(project, data):
    run(project, data, "posttooluse", plan(steps(("Read", "completed"), ("Fix", "in_progress"))))
    run(project, data, "taskcreated", task("1", "Tracked work"))

    widget = json.loads((session_folder(data) / WIDGET).read_text(encoding="utf-8"))

    assert widget == {
        "total": 3,
        "done": 1,
        "items": [
            {"id": "step-1", "status": "done", "subject": "Read"},
            {"id": "step-2", "status": "in progress", "subject": "Fix"},
            {"id": "1", "status": "open", "subject": "Tracked work"},
        ],
    }


@pytest.fixture
def locked_calls(monkeypatch, data):
    """Record, for every list read and every widget write, whether the chat's lock was held at that moment."""
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(data))
    held = []
    seen = []
    real_locked, real_read, real_widget = STORE._locked, STORE.read_list, STORE.sync_widget

    @contextmanager
    def tracking(folder, base, wait):
        with real_locked(folder, base, wait) as taken:
            held.append(taken)

            try:
                yield taken
            finally:
                held.pop()

    monkeypatch.setattr(STORE, "_locked", tracking)
    monkeypatch.setattr(STORE, "read_list", lambda place: seen.append(("read", bool(held) and held[-1])) or real_read(place))
    monkeypatch.setattr(STORE, "sync_widget", lambda place, items: seen.append(("widget", bool(held) and held[-1])) or real_widget(place, items))

    return seen


def test_every_read_and_every_widget_refresh_happens_under_the_chat_s_lock(data, locked_calls, capsys):
    write_list(data, "- [open] `1`: Listed\n")
    payload = {"session_id": SESSION}

    EVENTS.inject("sessionstart", payload)
    EVENTS.guard({**payload, "stop_hook_active": True})
    EVENTS.runner_mode({**payload, "tool_name": "read", "tool_input": {}})
    EVENTS.record("taskcompleted", task("1", "Listed"))

    assert {kind for kind, _held in locked_calls} == {"read", "widget"}
    assert all(held for _kind, held in locked_calls)
    assert "Listed" in capsys.readouterr().out


def test_a_replace_refused_while_the_file_is_open_elsewhere_is_tried_again(tmp_path, monkeypatch):
    real_replace = os.replace
    refusals = []

    def busy_twice(source, target):
        if len(refusals) < 2:
            refusals.append(target)
            raise PermissionError(13, "in use by another process")

        real_replace(source, target)

    monkeypatch.setattr(os, "replace", busy_twice)

    STORE.write_text(tmp_path / TASK_LIST, tmp_path, "- [open] `1`: Saved\n")

    assert len(refusals) == 2
    assert (tmp_path / TASK_LIST).read_text(encoding="utf-8") == "- [open] `1`: Saved\n"


def test_a_replace_refused_every_time_gives_up_and_leaves_no_temporary_file(tmp_path, monkeypatch):
    def always_busy(source, target):
        raise PermissionError(13, "in use by another process")

    monkeypatch.setattr(os, "replace", always_busy)

    with pytest.raises(PermissionError):
        STORE.write_text(tmp_path / TASK_LIST, tmp_path, "- [open] `1`: Lost\n")

    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(not hasattr(os, "O_NONBLOCK"), reason="the flag exists on POSIX only")
def test_the_list_is_opened_without_blocking_so_a_pipe_swapped_in_cannot_hang_the_hook():
    assert STORE.READ_FLAGS & os.O_NONBLOCK


def test_a_write_prunes_session_folders_nothing_wrote_for_thirty_days(project, data):
    stale = old_session(data, "stale-session")
    recent = old_session(data, "recent-session", days=29)

    run(project, data, "taskcreated", task("1", "New work"))

    assert not stale.exists()
    assert recent.is_dir()
    assert lines(data) == ["- [open] `1`: New work"]


def test_the_chat_that_writes_is_never_pruned_however_old_its_folder(project, data):
    old_session(data, SESSION)

    run(project, data, "taskcompleted", task("1", "Old"))

    assert lines(data) == ["- [done] `1`: Old"]


def test_a_read_never_prunes(project, data):
    stale = old_session(data, "stale-session")
    old_session(data, SESSION, days=1)

    run(project, data, "sessionstart", {"session_id": SESSION})
    run(project, data, "stop", stop(stop_hook_active=True))

    assert stale.is_dir()


def test_an_old_session_folder_whose_lock_is_held_is_left_for_a_later_write(project, data):
    stale = old_session(data, "stale-session")
    (stale / LOCK).write_text("", encoding="utf-8")
    age(stale, OLD_DAYS)

    with STORE._locked(stale, data, 0.0) as taken:
        assert taken
        run(project, data, "taskcreated", task("1", "New work"))

    assert (stale / TASK_LIST).is_file()


def test_an_old_session_folder_written_again_before_its_lock_was_taken_is_kept(data):
    stale = old_session(data, "stale-session")
    (stale / TASK_LIST).write_text("- [open] `1`: Written just now\n", encoding="utf-8")
    age(stale, OLD_DAYS)

    STORE._remove_session_folder(stale, data, time.time() - 30 * 86400)

    assert (stale / TASK_LIST).read_text(encoding="utf-8") == "- [open] `1`: Written just now\n"


def test_pruning_never_follows_a_link_and_never_enters_a_folder_inside_a_session(project, data, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("kept\n", encoding="utf-8")
    age(outside, OLD_DAYS)
    sessions = data / "sessions"
    sessions.mkdir(parents=True)
    (sessions / "linked-session").symlink_to(outside, target_is_directory=True)
    stale = old_session(data, "stale-session")
    (stale / "outside-file").symlink_to(outside / "keep.txt")
    (stale / "nested").mkdir()
    (stale / "nested" / "keep.txt").write_text("kept\n", encoding="utf-8")
    age(stale, OLD_DAYS)

    run(project, data, "taskcreated", task("1", "New work"))

    assert (outside / "keep.txt").read_text(encoding="utf-8") == "kept\n"
    assert (sessions / "linked-session").is_symlink()
    assert (stale / "nested" / "keep.txt").read_text(encoding="utf-8") == "kept\n"
    assert not (stale / TASK_LIST).exists()
    assert not (stale / "outside-file").is_symlink()
