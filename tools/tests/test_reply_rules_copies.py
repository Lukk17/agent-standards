"""The reply rules have one source, and every file that carries a copy or its markers agrees with it.

.agents/instructions/reply-rules.md is the source. The updaters in global/bin
generate the copies in a home directory, which tools/tests/test_update_global.py
proves, and the cloud setup script writes the same block, which
tools/tests/test_cloud_setup.py proves. This module holds the files in the
repository itself to the source: the block in the global template, and the
block markers and the output style head every writer and reader spells out.
"""

import re
import shutil

import pytest

from tests.conftest import PLUGIN, REPO_ROOT
from tests.process_tree import run_bounded

SOURCE = REPO_ROOT / ".agents" / "instructions" / "reply-rules.md"
SH_UPDATER = REPO_ROOT / "global" / "bin" / "update-global.sh"
PS_UPDATER = REPO_ROOT / "global" / "bin" / "update-global.ps1"
CLOUD_SCRIPT = REPO_ROOT / "global" / "cloud" / "setup-claude-user.sh"
TEMPLATE = REPO_ROOT / "global" / "AGENTS.md.example"
BASH = shutil.which("bash")
OUTPUT_STYLE_HEAD = ("---", "name: Reply rules", "description: The agent-standards reply rules", "keep-coding-instructions: true", "---")


def sh_constant(name: str) -> str:
    return re.search(rf"^readonly {name}='([^']*)'$", SH_UPDATER.read_text(encoding="utf-8"), re.MULTILINE).group(1)


RULES_BEGIN = sh_constant("RULES_BEGIN")
RULES_END = sh_constant("RULES_END")


def test_the_markers_name_the_source_and_how_to_change_it():
    assert ".agents/instructions/reply-rules.md" in RULES_BEGIN
    assert RULES_BEGIN.startswith("<!-- BEGIN ") and RULES_END.startswith("<!-- END ")


@pytest.mark.parametrize(
    ("path", "spelling"),
    [
        (PS_UPDATER, "$Rules{name} = '{marker}'"),
        (CLOUD_SCRIPT, "readonly RULES_{upper}='{marker}'"),
        (PLUGIN, '"{marker}"'),
    ],
    ids=["powershell-updater", "cloud-script", "plugin"],
)
def test_every_writer_and_reader_spells_the_markers_alike(path, spelling):
    text = path.read_text(encoding="utf-8")

    for name, marker in (("Begin", RULES_BEGIN), ("End", RULES_END)):
        assert spelling.format(name=name, upper=name.upper(), marker=marker) in text


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
@pytest.mark.parametrize("path", [SH_UPDATER, CLOUD_SCRIPT], ids=["sh-updater", "cloud-script"])
def test_the_shell_writers_print_the_exact_output_style_head_in_order(path):
    # Given the one printf line of the writer that prints the front matter
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip().startswith("printf '%s\\n' '---'")]
    assert len(lines) == 1

    # When that line runs in bash, with the style name the cloud script reads from a constant
    result = run_bounded([BASH, "-c", f"STYLE_NAME='Reply rules'; {lines[0]}"], capture_output=True, text=True)

    # Then it prints the five front matter lines in order, then the blank line before the rules
    assert result.returncode == 0, result.stderr
    assert result.stdout == "\n".join(OUTPUT_STYLE_HEAD) + "\n\n"


def test_the_powershell_updater_writes_the_same_output_style_head():
    assert "`n".join(OUTPUT_STYLE_HEAD) + "`n`n$Rules" in PS_UPDATER.read_text(encoding="utf-8")


def test_the_global_template_holds_the_source_as_its_generated_block():
    template = TEMPLATE.read_text(encoding="utf-8")
    source = SOURCE.read_text(encoding="utf-8")
    body = source.split("\n", 1)[1].lstrip("\n")

    assert source.startswith("# Reply rules\n")
    assert template.count(RULES_BEGIN) == 1 and template.count(RULES_END) == 1
    assert f"{RULES_BEGIN}\n{body}{RULES_END}\n" in template
    assert "# Reply rules" not in template


@pytest.mark.parametrize("heading", ["### No AI tells", "### Plain, common words"])
def test_the_global_template_drops_the_writing_sections_the_block_replaced(heading):
    assert heading not in TEMPLATE.read_text(encoding="utf-8")


def test_outside_its_block_the_global_template_says_nothing_about_the_status_block():
    template = TEMPLATE.read_text(encoding="utf-8")
    outside = template[: template.index(RULES_BEGIN)] + template[template.index(RULES_END) :]

    assert "status block" not in outside.lower()
    assert "Running line" not in outside


def test_the_source_starts_with_its_title_and_keeps_headings_at_level_three():
    lines = SOURCE.read_text(encoding="utf-8").splitlines()

    assert lines[0] == "# Reply rules"
    assert all(not line.startswith("## ") for line in lines)
    assert [line for line in lines if line.startswith("### ")][0] == "### Reader"


@pytest.mark.parametrize(
    ("section", "rule"),
    [
        ("Reader", "These rules shape replies to the user on the main thread. A subagent writes its whole report for its caller in one reply, never ends a turn with no text, and adds no status block."),
        ("Shape of a reply", "Do not narrate what you are about to do or what you just did, and put no summary or recap at the top of a reply."),
        ("Words", 'Leave out filler openers and closers such as "it is worth noting", "furthermore", "in conclusion" and "ultimately", and empty adjectives such as comprehensive, robust, seamless, leverage and delve.'),
        ("Words", "Do not build three-beat rhythmic lists."),
        ("Words", "State sizes of instruction files or context in tokens only."),
        ("Words", "Write in simple, common English that a reader who is not a native speaker understands at once."),
        ("Words", "Use plain words instead of regional words, slang, idioms or rare synonyms."),
        ("Words", "Before sending, reread the reply and replace every word such a reader might have to look up."),
        ("Pictures, code blocks and links", "Write each paragraph of prose as one unbroken line, never hard-wrapped into narrow lines."),
        ("Characters", "Never use the em dash or the en dash."),
        ("Status block", "When several tasks run, list each name in backticks on the Running line, separated by commas, using the exact name the client's task panel shows."),
    ],
)
def test_the_source_keeps_the_rules_the_old_template_sections_held(section, rule):
    """The block replaced the template's own writing sections, so their rules live on in the section that fits them."""
    rules = SOURCE.read_text(encoding="utf-8")
    start = rules.index(f"### {section}\n")
    end = rules.find("\n### ", start + 1)

    assert rule in rules[start : end if end != -1 else len(rules)]
