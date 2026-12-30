"""The reply rules are the one source of the status block, and no reminder carries a copy.

The Status block section of .agents/instructions/reply-rules.md defines the
template. Every reminder an agent injects points at the reply rules instead of
repeating the block, so there is one wording to change. The generated copies
of the rules are held to the source in tools/tests/test_update_global.py and
tools/tests/test_reply_rules_copies.py.
"""
import pytest

from tests.conftest import BACKGROUND_SUBAGENT_REMINDER_HOOK, PREFLIGHT_REMINDER_HOOK
from tests.reminder_support import (
    CLAUDE_REMINDER,
    EXPECTED_REMINDERS,
    REPLY_RULES,
    STATUS_BLOCK,
    STATUS_BLOCK_LINES,
    SUBAGENT_MARKER,
    _load_module,
    canonical_reminder,
    canonical_status_block,
    canonical_subagent_reminder,
)

RULES_POINTER = ".agents/instructions/reply-rules.md or ~/.config/agents/instructions/reply-rules.md"


def test_the_reply_rules_define_the_status_block_exactly():
    assert canonical_status_block() == STATUS_BLOCK


def test_the_reply_rules_define_the_status_block_once():
    rules = REPLY_RULES.read_text(encoding="utf-8")

    assert rules.count(STATUS_BLOCK_LINES[0]) == 1
    assert rules.count(STATUS_BLOCK_LINES[-1]) == 1


def test_a_silent_turn_has_no_status_block():
    rules = REPLY_RULES.read_text(encoding="utf-8")

    assert "End every full reply with a horizontal rule, then the status block" in rules
    assert "A silent turn has no status block." in rules


@pytest.mark.parametrize(
    "reminder",
    [
        canonical_reminder(),
        CLAUDE_REMINDER,
        *[text for texts in EXPECTED_REMINDERS.values() for text in texts],
        _load_module("background_subagent_reminder_status", BACKGROUND_SUBAGENT_REMINDER_HOOK).SUPERVISION_TEXT,
    ],
)
def test_no_reminder_carries_a_copy_of_the_status_block(reminder):
    assert not [line for line in STATUS_BLOCK_LINES if line and line in reminder]
    assert "status block" not in reminder and "status tail" not in reminder


@pytest.mark.parametrize("reminder", [canonical_reminder(), CLAUDE_REMINDER], ids=["shared", "claude-code"])
def test_every_main_thread_reminder_points_at_the_reply_rules(reminder):
    assert RULES_POINTER in reminder


def test_the_claude_code_reminder_is_the_short_session_start_text():
    reminder = _load_module("preflight_reminder_block", PREFLIGHT_REMINDER_HOOK).REMINDER

    assert reminder == CLAUDE_REMINDER
    assert "Delegate investigation, review and bounded implementation by default." in reminder
    assert "If the prompt asks anything, answer every question first, then start the work." in reminder


def test_the_background_note_schedules_no_recurring_check():
    text = _load_module("background_subagent_reminder_check", BACKGROUND_SUBAGENT_REMINDER_HOOK).SUPERVISION_TEXT

    assert "recurring" not in text and "every 10 minutes" not in text
    assert text.startswith("When you launch a background subagent")


@pytest.mark.parametrize("character", ["'", '"', "\\", "\n"])
def test_the_canonical_reminder_survives_quoting_inside_a_shell_and_json(character):
    assert character not in canonical_reminder()


def test_the_canonical_subagent_text_survives_quoting_as_one_line():
    text = canonical_subagent_reminder()

    assert text.startswith(SUBAGENT_MARKER)
    assert not set("'\"\\\n") & set(text)
    assert "Delegate investigation" not in text
