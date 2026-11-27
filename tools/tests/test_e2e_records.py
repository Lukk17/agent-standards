"""Tests for sandbox-agent/e2e-mock/records.py, the agent-record witness.

Each test lays out the on-disk record one agent keeps, in a shape measured on
the pinned binaries or on a newer release named in the test, and checks that a write naming the proof path is counted
for the session that made it and that a spawn call naming the same path is not
counted as a write.
"""

import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

from tests.conftest import REPO_ROOT

TARGET = "/work/project/e2e-subagent-proof.txt"

spec = importlib.util.spec_from_file_location("e2e_records", REPO_ROOT / "sandbox-agent" / "e2e-mock" / "records.py")
records = importlib.util.module_from_spec(spec)
spec.loader.exec_module(records)


def write_lines(path: Path, lines: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")


def tool_use(name: str, arguments: dict) -> dict:
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name, "input": arguments}]}}


def test_claude_counts_the_write_in_the_subagents_transcript_and_not_the_spawn(tmp_path):
    session = tmp_path / "claude-config" / "projects" / "-work-project"
    write_lines(session / "s1.jsonl", [tool_use("Agent", {"prompt": f"E2E-SUBAGENT-WRITE {TARGET} t"})])
    write_lines(session / "s1" / "subagents" / "agent-a1.jsonl", [tool_use("Write", {"file_path": TARGET})])
    assert records.count_writes("claude-code", tmp_path, TARGET) == (1, 0)


def test_codex_places_a_rollout_by_its_session_meta_source(tmp_path):
    sessions = tmp_path / "codex-home" / "sessions" / "2026" / "11" / "01"
    call = {"type": "response_item", "payload": {"type": "function_call", "name": "exec_command",
                                                 "arguments": json.dumps({"cmd": f"printf x > '{TARGET}'"})}}
    write_lines(sessions / "rollout-main.jsonl", [{"type": "session_meta", "payload": {"source": "exec"}}, call])
    write_lines(sessions / "rollout-sub.jsonl", [
        {"type": "session_meta", "payload": {"source": {"subagent": {"thread_spawn": {"agent_role": "python-pro"}}}}}, call])
    assert records.count_writes("codex", tmp_path, TARGET) == (1, 1)


def test_copilot_counts_a_1_0_103_subagent_call_once(tmp_path):
    start = {"type": "tool.execution_start", "agentId": "a1", "data": {
        "toolCallId": "c2", "parentToolCallId": "c1", "toolName": "create", "arguments": {"path": TARGET}}}
    write_lines(tmp_path / "copilot-home" / "session-state" / "s1" / "events.jsonl", [start, start])
    assert records.count_writes("copilot", tmp_path, TARGET) == (1, 0)


def test_copilot_places_a_1_0_116_call_by_its_envelope_agent_id_alone(tmp_path):
    # Given the 1.0.116 shape: no parentToolCallId, the subagent named only by the envelope agentId
    data = {"toolName": "create", "arguments": {"path": TARGET}}
    lines = [
        {"type": "tool.execution_start", "agentId": "a1", "data": {**data, "toolCallId": "c5", "ownerNativeSessionId": "n1"}},
        {"type": "tool.execution_start", "agentId": None, "data": {**data, "toolCallId": "c12"}},
    ]
    write_lines(tmp_path / "copilot-home" / "session-state" / "s1" / "events.jsonl", lines)

    # When / Then the first is a subagent write and the second a main-thread one
    assert records.count_writes("copilot", tmp_path, TARGET) == (1, 1)


def copilot_start(call_id: str | None, **envelope: object) -> dict:
    data = {"toolName": "create", "arguments": {"path": TARGET}}
    if call_id is not None:
        data["toolCallId"] = call_id
    parent = envelope.pop("parentToolCallId", None)
    if parent is not None:
        data["parentToolCallId"] = parent

    return {"type": "tool.execution_start", **envelope, "data": data}


def test_copilot_places_a_1_0_81_call_by_its_parent_tool_call_id_alone(tmp_path):
    # Given the 1.0.81 shape: no envelope agentId, the subagent named only by data.parentToolCallId
    lines = [copilot_start("c5", parentToolCallId="c2"), copilot_start("c12")]
    write_lines(tmp_path / "copilot-home" / "session-state" / "s1" / "events.jsonl", lines)

    # When / Then the first is a subagent write and the second a main-thread one
    assert records.count_writes("copilot", tmp_path, TARGET) == (1, 1)


def test_copilot_counts_a_call_with_an_empty_agent_id_as_the_main_thread_s(tmp_path):
    write_lines(tmp_path / "copilot-home" / "session-state" / "s1" / "events.jsonl", [copilot_start("c12", agentId="")])

    assert records.count_writes("copilot", tmp_path, TARGET) == (0, 1)


def test_copilot_counts_each_call_without_a_tool_call_id_by_its_event_id(tmp_path):
    # Given two main-thread calls whose events carry no toolCallId, one of them recorded twice
    first = copilot_start(None, id="e1")
    write_lines(tmp_path / "copilot-home" / "session-state" / "s1" / "events.jsonl", [first, first, copilot_start(None, id="e2")])

    # When / Then each is counted once
    assert records.count_writes("copilot", tmp_path, TARGET) == (0, 2)


def test_copilot_places_a_call_as_a_subagent_s_when_any_copy_of_it_carries_the_marker(tmp_path):
    # Given a subagent call recorded twice, only its second copy naming the agent
    lines = [copilot_start("c5"), copilot_start("c5", agentId="a1")]
    write_lines(tmp_path / "copilot-home" / "session-state" / "s1" / "events.jsonl", lines)

    # When / Then it is one subagent write
    assert records.count_writes("copilot", tmp_path, TARGET) == (1, 0)


def test_copilot_skips_an_event_whose_data_is_not_an_object(tmp_path):
    # Given a start event with a string for its data beside a real main-thread call
    lines = [{"type": "tool.execution_start", "agentId": "a1", "data": "broken"}, copilot_start("c12")]
    write_lines(tmp_path / "copilot-home" / "session-state" / "s1" / "events.jsonl", lines)

    # When / Then the broken event is skipped and the real call counted
    assert records.count_writes("copilot", tmp_path, TARGET) == (0, 1)


@pytest.mark.parametrize("agent", ["opencode", "kilo-code"])
def test_opencode_family_reads_a_child_session_from_its_export(tmp_path, agent):
    exports = tmp_path / "exports"
    exports.mkdir()
    part = {"type": "tool", "tool": "write", "state": {"input": {"filePath": TARGET}}}
    (exports / "spawn-ses_child.json").write_text(
        json.dumps({"info": {"id": "ses_child", "parentID": "ses_main"}, "messages": [{"parts": [part]}]}), encoding="utf-8")
    (exports / "spawn-ses_main.json").write_text(
        json.dumps({"info": {"id": "ses_main"}, "messages": [{"parts": [{**part, "tool": "task"}]}]}), encoding="utf-8")
    assert records.count_writes(agent, tmp_path, TARGET) == (1, 0)


def test_opencode2_reads_the_parent_of_each_session_from_its_database(tmp_path):
    database = tmp_path / "data" / "opencode" / "opencode.db"
    database.parent.mkdir(parents=True)
    with sqlite3.connect(database) as connection:
        connection.execute("create table session_v2 (id text, parent_id text)")
        connection.execute("create table session_message (session_id text, data text)")
        connection.executemany("insert into session_v2 values (?, ?)", [("main", None), ("child", "main")])
        content = {"content": [{"type": "tool", "name": "write", "state": {"input": {"path": TARGET}}}]}
        connection.execute("insert into session_message values (?, ?)", ("child", json.dumps(content)))
    connection.close()
    assert records.count_writes("opencode2", tmp_path, TARGET) == (1, 0)


def test_opencode2_reads_the_tool_parts_2_4_keeps_in_their_own_table(tmp_path):
    # Given the 2.4.2 layout: assistant rows with empty content, each part a session_part row
    database = tmp_path / "data" / "opencode" / "opencode.db"
    database.parent.mkdir(parents=True)
    write = {"type": "tool", "name": "write", "state": {"input": {"path": TARGET}}}
    main_write = {**write, "state": {"input": {"path": f"{TARGET}.main"}}}
    with sqlite3.connect(database) as connection:
        connection.execute("create table session_v2 (id text, parent_id text)")
        connection.execute("create table session_message (session_id text, data text)")
        connection.execute("create table session_part (session_id text, data text)")
        connection.executemany("insert into session_v2 values (?, ?)", [("main", None), ("child", "main")])
        empty = json.dumps({"content": []})
        connection.executemany("insert into session_message values (?, ?)", [("main", empty), ("child", empty)])
        rows = [("child", json.dumps(write)), ("main", json.dumps(main_write)), ("main", "not json")]
        connection.executemany("insert into session_part values (?, ?)", rows)
    connection.close()

    # When / Then the child's part counts as a subagent write and the main session's as a main-thread one
    assert records.count_writes("opencode2", tmp_path, TARGET) == (1, 1)


def test_a_missing_opencode2_database_is_a_record_error(tmp_path):
    with pytest.raises(records.RecordError, match="no OpenCode 2.x database"):
        records.count_writes("opencode2", tmp_path, TARGET)


def test_an_unknown_agent_is_a_record_error(tmp_path):
    with pytest.raises(records.RecordError, match="unknown agent 'nope'"):
        records.count_writes("nope", tmp_path, TARGET)
