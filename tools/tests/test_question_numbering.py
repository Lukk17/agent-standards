"""Tests for the question numbering hook at .agents/hooks/question-numbering-check/question_numbering_check.py.

Driven as a subprocess with --format plain and the envelope JSON on stdin.
"""

import json
import subprocess
import sys

import pytest

from tests.conftest import HOOKS_DIR, REPO_ROOT
from tests.process_tree import run_bounded

HOOK = HOOKS_DIR / "question-numbering-check" / "question_numbering_check.py"


def run(stdin: bytes) -> subprocess.CompletedProcess:
    return run_bounded(
        [sys.executable, "-S", "-E", str(HOOK), "--format", "plain"],
        input=stdin,
        capture_output=True,
        check=False,
    )


def payload(assistant_text: object) -> bytes:
    body = {
        "contract": 3,
        "event": "tool.execute.before",
        "tool_name": "Edit",
        "tool_input": {},
        "agent_type": "general",
        "is_subagent": False,
        "assistant_text": assistant_text,
        "cwd": str(REPO_ROOT),
    }

    return json.dumps(body).encode("utf-8")


def test_reply_with_no_questions_exits_zero():
    result = run(payload("The build is green and the docs are updated."))

    assert result.returncode == 0


def test_reply_with_only_numbered_questions_exits_zero():
    result = run(payload("1. Should we ship today?\n2. Should we tag the release?"))

    assert result.returncode == 0


def test_reply_with_one_unnumbered_question_denies():
    result = run(payload("Should we ship today?"))

    assert result.returncode == 2
    assert "Question numbering violation" in result.stderr.decode("utf-8")


def test_reply_with_mixed_numbered_and_unnumbered_denies():
    result = run(payload("1. Should we ship today?\nShould we tag the release?"))

    assert result.returncode == 2


def test_question_inside_fenced_code_block_is_ignored():
    result = run(payload("```\nShould we ship today?\n```\nThe build is green."))

    assert result.returncode == 0


def test_question_on_blockquote_line_is_ignored():
    result = run(payload("> Should we ship today?\nThe build is green."))

    assert result.returncode == 0


STATUS_BLOCK_WITH_QUESTION_MARKS = (
    "Running: `which port?`\n"
    "\n"
    "~~DONE: ask which port to use?~~\n"
    "~~DONE: is the build green?~~\n"
    "\n"
    "NOW: does the suite pass?\n"
    "\n"
    "Next: which version to raise?\n"
    "Then: who reviews?\n"
    "\n"
    "Waiting on: your answer to 3, commit now?"
)


def test_status_block_lines_are_never_read_as_questions():
    result = run(payload("The build is green.\n\n" + STATUS_BLOCK_WITH_QUESTION_MARKS))

    assert result.returncode == 0


def test_a_state_line_is_no_status_line_any_more():
    result = run(payload("State: should we ship today?"))

    assert result.returncode == 2


def test_subpoint_counts_as_numbered():
    result = run(payload("13.1 Should we ship today?"))

    assert result.returncode == 0


def test_empty_assistant_text_exits_zero():
    result = run(payload(""))

    assert result.returncode == 0


def test_malformed_json_exits_zero():
    result = run(b"not json")

    assert result.returncode == 0
    assert result.stdout == b""


def test_a_question_as_a_numbered_level_four_heading_counts_as_numbered():
    reply = (
        "#### 7.1. Should the job delete old copies?\n"
        "\n"
        "1. We clean the backup folder, and it keeps every copy today.\n"
        "2. The old copies fill the disk, which the retention decision in 7 left open.\n"
        "\n"
        "##### Recommendation\n"
        "\n"
        "Keep the newest seven, because a week covers every restore so far. The minus is less history."
    )

    assert run(payload(reply)).returncode == 0


@pytest.mark.parametrize("heading", ["### 4. Backups, keep them?", "##### 4.2 Keep them?"])
def test_a_numbered_heading_of_another_level_counts_as_numbered(heading):
    assert run(payload(heading)).returncode == 0


def test_an_unnumbered_question_heading_denies():
    result = run(payload("#### Should the job delete old copies?"))

    assert result.returncode == 2


def test_the_reason_asks_for_a_numbered_level_four_heading_and_subpoints():
    reason = run(payload("Should we ship today?")).stderr.decode("utf-8")

    assert "level-four heading that opens with its number" in reason
    assert "next subpoint" in reason
    assert "the reply rules give a full reply" in reason
    assert "status tail" not in reason
