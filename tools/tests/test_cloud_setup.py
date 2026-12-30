"""Tests for the Claude Code on the web setup script, global/cloud/setup-claude-user.sh.

Every test runs the script with HOME pointing at a fake home under tmp_path and
AGENT_STANDARDS_REPLY_RULES_URL naming a file:// copy of the reply rules, so no
test reaches the network or the real home directory.
"""

import json
import os
import re
import shutil
from pathlib import Path

import pytest

from tests.conftest import REPO_ROOT
from tests.process_tree import run_bounded

SCRIPT = REPO_ROOT / "global" / "cloud" / "setup-claude-user.sh"
BASH = shutil.which("bash")
CURL = shutil.which("curl")
REPLY_RULES = (REPO_ROOT / ".agents" / "instructions" / "reply-rules.md").read_text(encoding="utf-8")
RULES_BEGIN = "<!-- BEGIN agent-standards reply rules, generated from .agents/instructions/reply-rules.md, edit that file and run the updater -->"
RULES_END = "<!-- END agent-standards reply rules -->"
OUTPUT_STYLE_HEAD = "---\nname: Reply rules\ndescription: The agent-standards reply rules\nkeep-coding-instructions: true\n---\n\n"
RAW_URL = "https://raw.githubusercontent.com/Lukk17/agent-standards/master/.agents/instructions/reply-rules.md"

pytestmark = pytest.mark.skipif(BASH is None or CURL is None, reason="needs bash and curl")


def block(rules: str = REPLY_RULES) -> str:
    """The block as the updaters write it: the rules without their title line, ending with a line break."""
    body = re.sub(r"^# [^\n]*\n\n*", "", rules)

    return f"{RULES_BEGIN}\n{body if body.endswith(chr(10)) else body + chr(10)}{RULES_END}\n"


def publish(tmp_path: Path, rules: str = REPLY_RULES) -> str:
    source = tmp_path / "published" / "reply-rules.md"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(rules, encoding="utf-8")

    return source.as_uri()


def run_setup(home: Path, url: str):
    return run_bounded(
        [BASH, str(SCRIPT)],
        capture_output=True,
        text=True,
        env={**os.environ, "HOME": str(home), "AGENT_STANDARDS_REPLY_RULES_URL": url},
    )


@pytest.fixture
def home(tmp_path):
    folder = tmp_path / "home"
    folder.mkdir()

    return folder


def claude(home: Path, name: str) -> Path:
    return home / ".claude" / name


def test_a_fresh_cloud_home_gets_the_block_the_output_style_and_its_setting(tmp_path, home):
    result = run_setup(home, publish(tmp_path))

    assert result.returncode == 0, result.stderr
    assert claude(home, "CLAUDE.md").read_text(encoding="utf-8") == block()
    assert claude(home, "output-styles/reply-rules.md").read_text(encoding="utf-8") == OUTPUT_STYLE_HEAD + REPLY_RULES
    assert json.loads(claude(home, "settings.json").read_text(encoding="utf-8")) == {"outputStyle": "Reply rules"}


def test_the_users_own_lines_and_settings_are_kept(tmp_path, home):
    # Given a CLAUDE.md and a settings file the user wrote
    claude(home, "CLAUDE.md").parent.mkdir()
    claude(home, "CLAUDE.md").write_text("Use conventional commit messages.\n", encoding="utf-8")
    claude(home, "settings.json").write_text('{"model": "opus"}\n', encoding="utf-8")

    # When
    result = run_setup(home, publish(tmp_path))

    # Then the block goes after one blank line, and the setting joins the others
    assert result.returncode == 0, result.stderr
    assert claude(home, "CLAUDE.md").read_text(encoding="utf-8") == "Use conventional commit messages.\n\n" + block()
    assert json.loads(claude(home, "settings.json").read_text(encoding="utf-8")) == {"model": "opus", "outputStyle": "Reply rules"}


def test_a_second_run_changes_nothing(tmp_path, home):
    url = publish(tmp_path)
    claude(home, "CLAUDE.md").parent.mkdir()
    claude(home, "CLAUDE.md").write_text("Mine.\n", encoding="utf-8")
    run_setup(home, url)
    before = {path: path.read_bytes() for path in home.rglob("*") if path.is_file()}

    result = run_setup(home, url)

    assert result.returncode == 0, result.stderr
    assert {path: path.read_bytes() for path in home.rglob("*") if path.is_file()} == before


def test_new_rules_replace_the_block_in_place(tmp_path, home):
    claude(home, "CLAUDE.md").parent.mkdir()
    claude(home, "CLAUDE.md").write_text("Before.\n\n" + f"{RULES_BEGIN}\nold\n{RULES_END}\n" + "After.\n", encoding="utf-8")

    result = run_setup(home, publish(tmp_path))

    assert result.returncode == 0, result.stderr
    assert claude(home, "CLAUDE.md").read_text(encoding="utf-8") == "Before.\n\n" + block() + "After.\n"


@pytest.mark.parametrize(
    "markers",
    [f"{RULES_BEGIN}\n", f"{RULES_BEGIN}\n{RULES_END}\n{RULES_BEGIN}\n{RULES_END}\n", f"{RULES_END}\nx\n{RULES_BEGIN}\n"],
    ids=["begin-only", "two-blocks", "end-before-begin"],
)
def test_broken_markers_leave_claude_md_alone(tmp_path, home, markers):
    claude(home, "CLAUDE.md").parent.mkdir()
    claude(home, "CLAUDE.md").write_text(markers, encoding="utf-8")

    result = run_setup(home, publish(tmp_path))

    assert result.returncode == 0, result.stderr
    assert claude(home, "CLAUDE.md").read_text(encoding="utf-8") == markers
    assert "so it was left alone" in result.stdout


@pytest.mark.parametrize("settings", ["[1, 2]\n", "not json\n"], ids=["not-an-object", "not-json"])
def test_a_settings_file_that_is_no_json_object_is_left_alone(tmp_path, home, settings):
    claude(home, "settings.json").parent.mkdir()
    claude(home, "settings.json").write_text(settings, encoding="utf-8")

    result = run_setup(home, publish(tmp_path))

    assert result.returncode == 0, result.stderr
    assert claude(home, "settings.json").read_text(encoding="utf-8") == settings
    assert claude(home, "CLAUDE.md").read_text(encoding="utf-8") == block()


def test_a_failed_download_writes_nothing_and_still_exits_0(tmp_path, home):
    result = run_setup(home, (tmp_path / "missing.md").as_uri())

    assert result.returncode == 0
    assert "could not download" in result.stdout
    assert list(home.iterdir()) == []


def test_the_script_reads_the_source_from_master_by_default():
    assert f"readonly DEFAULT_URL='{RAW_URL}'" in SCRIPT.read_text(encoding="utf-8")


def test_the_block_leaves_out_the_title_and_ends_the_rules_with_a_line_break(tmp_path, home):
    result = run_setup(home, publish(tmp_path, "# Reply rules\n\n### Reader\n\nLast line."))

    assert result.returncode == 0, result.stderr
    assert claude(home, "CLAUDE.md").read_text(encoding="utf-8") == f"{RULES_BEGIN}\n### Reader\n\nLast line.\n{RULES_END}\n"
    assert claude(home, "output-styles/reply-rules.md").read_text(encoding="utf-8") == OUTPUT_STYLE_HEAD + "# Reply rules\n\n### Reader\n\nLast line.\n"


@pytest.mark.parametrize("page", ["<html>Not found</html>\n", "### Reader\n\nNo title.\n"], ids=["error-page", "no-title"])
def test_a_download_that_is_not_the_reply_rules_writes_nothing(tmp_path, home, page):
    result = run_setup(home, publish(tmp_path, page))

    assert result.returncode == 0
    assert "does not start with the line # Reply rules, so nothing was written" in result.stdout
    assert list(home.iterdir()) == []


def test_another_output_style_the_user_chose_is_kept(tmp_path, home):
    claude(home, "settings.json").parent.mkdir()
    claude(home, "settings.json").write_text('{"outputStyle": "Explanatory"}\n', encoding="utf-8")

    result = run_setup(home, publish(tmp_path))

    assert result.returncode == 0, result.stderr
    assert claude(home, "settings.json").read_text(encoding="utf-8") == '{"outputStyle": "Explanatory"}\n'
    assert "already chooses another output style, so it was not changed" in result.stdout
    assert claude(home, "CLAUDE.md").read_text(encoding="utf-8") == block()


def test_a_settings_file_that_already_names_the_style_is_not_rewritten(tmp_path, home):
    claude(home, "settings.json").parent.mkdir()
    claude(home, "settings.json").write_text('{"outputStyle":"Reply rules"}\n', encoding="utf-8")

    result = run_setup(home, publish(tmp_path))

    assert result.returncode == 0, result.stderr
    assert claude(home, "settings.json").read_text(encoding="utf-8") == '{"outputStyle":"Reply rules"}\n'


def test_a_crlf_claude_md_gets_the_block_in_crlf(tmp_path, home):
    claude(home, "CLAUDE.md").parent.mkdir()
    claude(home, "CLAUDE.md").write_bytes(b"Mine.\r\n")

    result = run_setup(home, publish(tmp_path))

    assert result.returncode == 0, result.stderr
    assert claude(home, "CLAUDE.md").read_bytes().decode("utf-8") == "Mine.\r\n\r\n" + block().replace("\n", "\r\n")
