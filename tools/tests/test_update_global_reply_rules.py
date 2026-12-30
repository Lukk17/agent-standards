"""Tests for the copies of the reply rules the updaters in global/bin generate, and for their backup step.

.agents/instructions/reply-rules.md in the upstream commit is the one source. Both updaters, sh and PowerShell, write
the shared copy, the claude.ai profile text, the block in ~/.config/agents/AGENTS.md and, when asked, the Claude Code
output style from it. Every test runs against a throwaway upstream and a fake home under tmp_path, the way
test_update_global.py does, and a run with no terminal asks nothing.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import REPO_ROOT
from tests.test_update_global import (
    IMPLEMENTATIONS,
    PWSH,
    SH,
    action_lines,
    commit_all,
    install_home,
    make_upstream,
    released,
    report_lines,
    run_updater,
    snapshot,
    updater_command,
    updater_environment,
    write_files,
)

REPLY_RULES = (REPO_ROOT / ".agents" / "instructions" / "reply-rules.md").read_text(encoding="utf-8")
RULES_BEGIN = "<!-- BEGIN agent-standards reply rules, generated from .agents/instructions/reply-rules.md, edit that file and run the updater -->"
RULES_END = "<!-- END agent-standards reply rules -->"
OUTPUT_STYLE_HEAD = "---\nname: Reply rules\ndescription: The agent-standards reply rules\nkeep-coding-instructions: true\n---\n\n"
PROFILE_LEFT_OUT = ("When to write", "Status block")
AGENTS_FILE = ".config/agents/AGENTS.md"
PROFILE_FILE = ".config/agents/instructions/claude-ai-profile.md"
SHARED_COPY = ".config/agents/instructions/reply-rules.md"
OUTPUT_STYLE_FILE = ".claude/output-styles/reply-rules.md"
BACKUP_ENV_FILE = ".config/environment.d/61-agents-backup.conf"
SAVED_COPY = re.compile(r"^\.config/agents/AGENTS\.md\.bak-\d{8}-\d{6}$")
LEGACY_HEAD = "# Global rules\n\nIntro.\n\n---\n\n### Verification\n\n1. Check.\n\n---\n\n"
LEGACY_WRITING = "### No AI tells\n\nNo dashes.\n\n---\n\n### Plain, common words\n\n1. Simple words.\n\n---\n\n"
LEGACY_TAIL = "### Version control\n\n1. Local commits.\n"
LEGACY_AGENTS = LEGACY_HEAD + LEGACY_WRITING + LEGACY_TAIL
RULE = "\n---\n\n"
BY_HAND = f"Reply rules: remove the old sections No AI tells and Plain, common words from ~/{AGENTS_FILE} by hand, because the reply rules block at its end replaces them."
BROKEN = f"Reply rules: ~/{AGENTS_FILE} does not hold exactly one begin marker above one end marker of the reply rules block, so it was left alone. Keep one of each, the begin marker first."
ON_LINUX = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="a pseudo-terminal and environment.d, Linux only")


def rules_body(rules: str = REPLY_RULES) -> str:
    """The rules as the block carries them: no title line, no blank lines after it, ending with a line break."""
    body = re.sub(r"^# [^\n]*\n\n*", "", rules)

    return body if body.endswith("\n") else body + "\n"


def rules_block(rules: str = REPLY_RULES) -> str:
    return f"{RULES_BEGIN}\n{rules_body(rules)}{RULES_END}\n"


def expected_profile(rules: str = REPLY_RULES) -> str:
    """The reply rules without their title and the sections a claude.ai chat has no use for."""
    sections = re.split(r"(?m)^(?=### )", rules)[1:]
    kept = [section for section in sections if section.split("\n", 1)[0].removeprefix("### ") not in PROFILE_LEFT_OUT]

    return "".join(kept).strip("\n") + "\n"


def ship_reply_rules(repo: Path, rules: str = REPLY_RULES) -> str:
    write_files(repo, {".agents/instructions/reply-rules.md": rules})

    return commit_all(repo, "ship the reply rules")


def without_saved_copies(files: dict[str, bytes]) -> dict[str, bytes]:
    return {name: content for name, content in files.items() if not SAVED_COPY.match(name)}


def saved_copies(home: Path) -> dict[str, bytes]:
    return {name: content for name, content in snapshot(home).items() if SAVED_COPY.match(name)}


def generated_actions(output: str) -> list[str]:
    return [line for line in action_lines(output) if any(name in line for name in (AGENTS_FILE, PROFILE_FILE, OUTPUT_STYLE_FILE))]


def headings(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("#")]


@pytest.fixture
def with_rules(released):
    repo, home, _first = released
    ship_reply_rules(repo)
    write_files(home, {AGENTS_FILE: LEGACY_AGENTS})

    return repo, home


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_the_shared_copy_is_refreshed_in_full_like_the_hooks(released, implementation):
    # Given an upstream release that starts shipping the reply rules
    repo, home, _first = released
    ship_reply_rules(repo, "rules v2\n")

    # When
    result = run_updater(implementation, home, str(repo))

    # Then they land beside the hooks, where the OpenCode 2.x plugin reads them
    assert result.returncode == 0, result.stderr
    assert f"add     ~/{SHARED_COPY}" in result.stdout
    assert (home / SHARED_COPY).read_bytes() == b"rules v2\n"


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_every_copy_of_the_reply_rules_is_generated_from_the_one_source(with_rules, implementation):
    # Given a home whose AGENTS.md still holds the writing sections the block replaces
    repo, home = with_rules

    # When a run with no terminal writes every copy
    result = run_updater(implementation, home, str(repo), output_style=True)

    # Then the block goes at the end, the old sections stay, and a line names them
    assert result.returncode == 0, result.stderr
    assert generated_actions(result.stdout) == [
        f"add     ~/{PROFILE_FILE}",
        f"update  ~/{AGENTS_FILE}",
        f"add     ~/{OUTPUT_STYLE_FILE}",
    ]
    assert BY_HAND in result.stdout.splitlines()
    files = without_saved_copies(snapshot(home))
    assert files[SHARED_COPY].decode("utf-8") == REPLY_RULES
    assert files[PROFILE_FILE].decode("utf-8") == expected_profile()
    assert files[AGENTS_FILE].decode("utf-8") == LEGACY_AGENTS + RULE + rules_block()
    assert files[OUTPUT_STYLE_FILE].decode("utf-8") == OUTPUT_STYLE_HEAD + REPLY_RULES


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_the_profile_the_updater_writes_leaves_out_only_what_a_claude_ai_chat_cannot_use(with_rules, implementation):
    repo, home = with_rules

    result = run_updater(implementation, home, str(repo))

    assert result.returncode == 0, result.stderr
    written = (home / PROFILE_FILE).read_text(encoding="utf-8")
    source_sections = [line for line in headings(REPLY_RULES) if line.startswith("### ")]
    assert headings(written) == [line for line in source_sections if line.removeprefix("### ") not in PROFILE_LEFT_OUT]
    assert "### When to write" in source_sections and "### Status block" in source_sections
    assert not written.startswith("\n") and written.endswith("\n") and not written.endswith("\n\n")


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_the_first_run_saves_agents_md_before_adding_the_block(with_rules, implementation):
    repo, home = with_rules

    result = run_updater(implementation, home, str(repo))

    assert result.returncode == 0, result.stderr
    saved = saved_copies(home)
    assert list(saved.values()) == [LEGACY_AGENTS.encode("utf-8")]
    name = next(iter(saved))
    assert f"Reply rules: saved ~/{AGENTS_FILE} as ~/{name} before adding the block." in result.stdout.splitlines()


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_a_second_run_changes_nothing(with_rules, implementation):
    # Given a home the updater already brought up to date
    repo, home = with_rules
    first_run = run_updater(implementation, home, str(repo), output_style=True)
    before = snapshot(home)

    # When
    second_run = run_updater(implementation, home, str(repo), output_style=True)

    # Then no copy changes, no second saved copy appears, and nothing is asked of the user again
    assert first_run.returncode == second_run.returncode == 0, second_run.stderr
    assert generated_actions(second_run.stdout) == []
    assert "Updated 0, added 0, removed 0." in second_run.stdout
    assert "Reply rules:" not in second_run.stdout
    assert snapshot(home) == before


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_a_changed_source_replaces_the_block_in_place_and_keeps_the_rest(with_rules, implementation):
    # Given a home with the block, a section of the user's own after it, and a new release of the rules
    repo, home = with_rules
    run_updater(implementation, home, str(repo))
    own = "\n### No AI tells\n\nMy own section, written after the block.\n"
    (home / AGENTS_FILE).write_text((home / AGENTS_FILE).read_text(encoding="utf-8") + own, encoding="utf-8")
    new_rules = "# Reply rules\n\n### Reader\n\nNew wording.\n"
    ship_reply_rules(repo, new_rules)

    # When
    result = run_updater(implementation, home, str(repo))

    # Then only the block changed, and the user's section with an old heading stays
    assert result.returncode == 0, result.stderr
    assert f"update  ~/{AGENTS_FILE}" in result.stdout
    assert (home / AGENTS_FILE).read_text(encoding="utf-8") == LEGACY_AGENTS + RULE + rules_block(new_rules) + own
    assert len(saved_copies(home)) == 1


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_the_block_never_carries_the_title_and_always_ends_its_rules_with_a_line_break(with_rules, implementation):
    # Given a source with no line break after its last line
    repo, home = with_rules
    ship_reply_rules(repo, "# Reply rules\n\n### Reader\n\nLast line.")

    # When
    result = run_updater(implementation, home, str(repo), output_style=True)

    # Then every copy ends that line with a line break, and the block starts at the first section
    assert result.returncode == 0, result.stderr
    agents = (home / AGENTS_FILE).read_text(encoding="utf-8")
    assert agents.endswith(f"{RULES_BEGIN}\n### Reader\n\nLast line.\n{RULES_END}\n")
    assert (home / OUTPUT_STYLE_FILE).read_text(encoding="utf-8") == OUTPUT_STYLE_HEAD + "# Reply rules\n\n### Reader\n\nLast line.\n"
    assert (home / PROFILE_FILE).read_text(encoding="utf-8") == "### Reader\n\nLast line.\n"


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_an_agents_file_without_the_old_sections_gets_the_block_at_its_end(with_rules, implementation):
    repo, home = with_rules
    (home / AGENTS_FILE).write_text("# Global rules\n\nMine.\n", encoding="utf-8")

    result = run_updater(implementation, home, str(repo))

    assert result.returncode == 0, result.stderr
    assert (home / AGENTS_FILE).read_text(encoding="utf-8") == "# Global rules\n\nMine.\n" + RULE + rules_block()
    assert BY_HAND not in result.stdout


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
@pytest.mark.parametrize(
    ("before", "after"),
    [
        (f"# Global rules\r\n\r\n{RULES_BEGIN}\r\nold\r\n{RULES_END}\r\n", "# Global rules\r\n\r\n" + rules_block().replace("\n", "\r\n")),
        ("# Global rules\r\n\r\nMine.\r\n", "# Global rules\r\n\r\nMine.\r\n" + (RULE + rules_block()).replace("\n", "\r\n")),
    ],
    ids=["replaced", "added"],
)
def test_a_crlf_file_gets_the_block_in_crlf(with_rules, implementation, before, after):
    # Given a file written on Windows
    repo, home = with_rules
    (home / AGENTS_FILE).write_bytes(before.encode("utf-8"))

    # When
    result = run_updater(implementation, home, str(repo))

    # Then every line ends with a carriage return and a line feed, and the block is there once
    assert result.returncode == 0, result.stderr
    text = (home / AGENTS_FILE).read_bytes().decode("utf-8")
    assert text == after
    assert re.search(r"(?<!\r)\n", text) is None
    assert text.count(RULES_BEGIN) == 1


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
@pytest.mark.parametrize(
    "markers",
    [
        f"{RULES_BEGIN}\nx\n",
        f"x\n{RULES_END}\n",
        f"{RULES_BEGIN}\n{RULES_END}\n{RULES_BEGIN}\n{RULES_END}\n",
        f"{RULES_END}\nx\n{RULES_BEGIN}\n",
    ],
    ids=["begin-only", "end-only", "two-blocks", "end-before-begin"],
)
def test_broken_markers_leave_the_agents_file_alone(with_rules, implementation, markers):
    repo, home = with_rules
    (home / AGENTS_FILE).write_text("# Global rules\n\n" + markers, encoding="utf-8")
    before = (home / AGENTS_FILE).read_bytes()

    result = run_updater(implementation, home, str(repo))

    assert result.returncode == 0, result.stderr
    assert BROKEN in result.stdout.splitlines()
    assert (home / AGENTS_FILE).read_bytes() == before
    assert saved_copies(home) == {}


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_a_home_without_an_agents_file_gets_none(with_rules, implementation):
    repo, home = with_rules
    (home / AGENTS_FILE).unlink()

    result = run_updater(implementation, home, str(repo))

    assert result.returncode == 0, result.stderr
    assert f"Reply rules: ~/{AGENTS_FILE} does not exist, so it got no reply rules block." in result.stdout
    assert not (home / AGENTS_FILE).exists()


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_the_output_style_is_not_written_without_the_flag_or_a_yes(with_rules, implementation):
    repo, home = with_rules

    result = run_updater(implementation, home, str(repo))

    assert result.returncode == 0, result.stderr
    flag = "--output-style" if implementation == "sh" else "-OutputStyle"
    assert f"Output style: ~/{OUTPUT_STYLE_FILE} was not written. Run again with {flag} to write it." in result.stdout
    assert not (home / OUTPUT_STYLE_FILE).exists()


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_an_output_style_the_user_already_has_is_refreshed_without_asking(with_rules, implementation):
    repo, home = with_rules
    write_files(home, {OUTPUT_STYLE_FILE: OUTPUT_STYLE_HEAD + "old rules\n"})

    result = run_updater(implementation, home, str(repo))

    assert result.returncode == 0, result.stderr
    assert f"update  ~/{OUTPUT_STYLE_FILE}" in result.stdout
    assert (home / OUTPUT_STYLE_FILE).read_text(encoding="utf-8") == OUTPUT_STYLE_HEAD + REPLY_RULES


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_a_dry_run_lists_the_generated_copies_and_writes_none(with_rules, implementation, tmp_path):
    repo, home = with_rules
    backup = tmp_path / "backup"
    before = snapshot(home)

    result = run_updater(implementation, home, str(repo), dry_run=True, output_style=True, environment={"AGENTS_BACKUP_DIR": str(backup)})

    assert result.returncode == 0, result.stderr
    assert generated_actions(result.stdout) == [f"add     ~/{PROFILE_FILE}", f"update  ~/{AGENTS_FILE}", f"add     ~/{OUTPUT_STYLE_FILE}"]
    assert f"Backup: would copy {AGENTS_FILE} from ~ to {backup.as_posix()}/agents-" in result.stdout.replace("\\", "/")
    assert "saved" not in result.stdout
    assert snapshot(home) == before
    assert not backup.exists()


def backup_copies(folder: Path) -> dict[str, str]:
    copies = list(folder.glob("agents-*"))
    assert len(copies) == 1 and re.fullmatch(r"agents-\d{8}-\d{6}", copies[0].name)

    return {path.relative_to(copies[0]).as_posix(): path.read_text(encoding="utf-8") for path in copies[0].rglob("*") if path.is_file()}


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_the_backup_holds_what_the_updater_writes_as_it_was_before_the_update(with_rules, implementation, tmp_path):
    # Given the two things the updater writes outside its upstream copies, and Claude Code files it never writes
    repo, home = with_rules
    backup = tmp_path / "backup"
    write_files(home, {
        ".claude/CLAUDE.md": "@~/.config/agents/AGENTS.md\n",
        ".claude/hooks/mine.py": "print('mine')\n",
        OUTPUT_STYLE_FILE: OUTPUT_STYLE_HEAD + "old rules\n",
    })

    # When
    result = run_updater(implementation, home, str(repo), environment={"AGENTS_BACKUP_DIR": str(backup)})

    # Then one dated folder holds those two, and only those, as they were before the update
    assert result.returncode == 0, result.stderr
    assert backup_copies(backup) == {AGENTS_FILE: LEGACY_AGENTS, OUTPUT_STYLE_FILE: OUTPUT_STYLE_HEAD + "old rules\n"}
    target = next(backup.glob("agents-*")).as_posix()
    assert f"Backup: copied {AGENTS_FILE} .claude/output-styles from ~ to {target}." in result.stdout.replace("\\", "/")
    assert (home / OUTPUT_STYLE_FILE).read_text(encoding="utf-8") == OUTPUT_STYLE_HEAD + REPLY_RULES


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
@pytest.mark.parametrize("value", ["~/backups", "backups"], ids=["tilde", "relative"])
def test_a_backup_folder_from_the_environment_is_made_absolute(with_rules, implementation, tmp_path, value):
    # Given a value that names the folder from the home directory or from the current directory
    repo, home = with_rules
    work = tmp_path / "work"
    work.mkdir()
    expected = home / "backups" if value.startswith("~") else work / "backups"

    # When
    result = run_updater(implementation, home, str(repo), environment={"AGENTS_BACKUP_DIR": value}, cwd=work)

    # Then the copy lands there, and no folder named ~ appears
    assert result.returncode == 0, result.stderr
    assert backup_copies(expected)[AGENTS_FILE] == LEGACY_AGENTS
    assert not (work / "~").exists()


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_without_the_variable_a_run_with_no_terminal_backs_up_nothing_and_asks_nothing(with_rules, implementation):
    repo, home = with_rules

    result = run_updater(implementation, home, str(repo))

    assert result.returncode == 0, result.stderr
    assert "Backup:" not in result.stdout
    assert "[y/N]" not in result.stdout
    assert not (home / BACKUP_ENV_FILE).exists()


def run_on_a_terminal(command: list[str], environment: dict[str, str], answers: str) -> tuple[int, str]:
    """Run a command whose standard input is a terminal that already holds the typed answers."""
    import pty

    controller, terminal = pty.openpty()
    try:
        process = subprocess.Popen(command, stdin=terminal, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=environment, start_new_session=True)
        os.write(controller, answers.encode("utf-8"))
        output, _ = process.communicate(timeout=120)
    finally:
        os.close(terminal)
        os.close(controller)

    return process.returncode, output.decode("utf-8")


def terminal_environment(home: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    return {key: value for key, value in updater_environment(home, extra).items() if key != "AGENTS_BACKUP_DIR"}


@ON_LINUX
@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_on_a_terminal_a_yes_to_every_question_backs_up_saves_the_folder_and_replaces_the_old_sections(with_rules, implementation):
    # Given the variable unset, and the answers a user types: a folder under home, then yes, yes and yes
    repo, home = with_rules
    command = updater_command(implementation, home, str(repo), interactive=True)

    # When
    code, output = run_on_a_terminal(command, terminal_environment(home), "~/backups\ny\ny\ny\n")

    # Then
    assert code == 0, output
    assert backup_copies(home / "backups")[AGENTS_FILE] == LEGACY_AGENTS
    assert (home / BACKUP_ENV_FILE).read_text(encoding="utf-8") == "AGENTS_BACKUP_DIR=${HOME}/backups\n"
    assert (home / AGENTS_FILE).read_text(encoding="utf-8") == LEGACY_HEAD + rules_block() + RULE + LEGACY_TAIL
    assert list(saved_copies(home).values()) == [LEGACY_AGENTS.encode("utf-8")]
    assert (home / OUTPUT_STYLE_FILE).read_text(encoding="utf-8") == OUTPUT_STYLE_HEAD + REPLY_RULES
    assert BY_HAND not in output


@ON_LINUX
@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_on_a_terminal_enter_and_no_keep_everything_the_user_has(with_rules, implementation):
    repo, home = with_rules
    command = updater_command(implementation, home, str(repo), interactive=True)

    code, output = run_on_a_terminal(command, terminal_environment(home), "\nn\nn\n")

    assert code == 0, output
    assert not (home / BACKUP_ENV_FILE).exists()
    assert not (home / OUTPUT_STYLE_FILE).exists()
    assert (home / AGENTS_FILE).read_text(encoding="utf-8") == LEGACY_AGENTS + RULE + rules_block()
    assert BY_HAND in output
    assert f"Output style: ~/{OUTPUT_STYLE_FILE} was not written." in output


@ON_LINUX
@pytest.mark.skipif(SH is None, reason="sh is not installed")
def test_on_macos_the_sh_updater_tells_the_user_what_to_export_instead_of_writing_environment_d(with_rules, tmp_path):
    # Given a uname that reports macOS, which reads no environment.d file
    repo, home = with_rules
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    (fake_bin / "uname").write_text("#!/bin/sh\necho Darwin\n", encoding="utf-8")
    (fake_bin / "uname").chmod(0o755)
    environment = terminal_environment(home)
    environment["PATH"] = f"{fake_bin}{os.pathsep}{environment['PATH']}"

    # When
    code, output = run_on_a_terminal(updater_command("sh", home, str(repo), interactive=True), environment, "~/backups\nn\nn\n")

    # Then
    assert code == 0, output
    folder = (home / "backups").as_posix()
    assert f'Backup: to use {folder} on the next runs, add export AGENTS_BACKUP_DIR="{folder}" to your shell profile.' in output
    assert not (home / BACKUP_ENV_FILE).exists()


@pytest.mark.skipif(SH is None or PWSH is None, reason="needs both sh and pwsh")
def test_both_implementations_generate_the_same_copies(tmp_path):
    # Given two identical homes behind the same release of the rules
    repo, first = make_upstream(tmp_path)
    homes = {}
    for implementation in ("sh", "pwsh"):
        homes[implementation] = install_home(tmp_path / implementation, repo, first)
        write_files(homes[implementation], {AGENTS_FILE: LEGACY_AGENTS})
    ship_reply_rules(repo)

    # When
    outputs = {name: run_updater(name, home, str(repo), output_style=True) for name, home in homes.items()}

    # Then the reports differ only in the time in the saved copy's name, and the files not at all
    assert outputs["sh"].returncode == outputs["pwsh"].returncode == 0

    def comparable(output: str) -> list[str]:
        return [re.sub(r"\.bak-\d{8}-\d{6}", ".bak-<time>", line) for line in report_lines(output)]

    assert comparable(outputs["sh"].stdout) == comparable(outputs["pwsh"].stdout)
    assert without_saved_copies(snapshot(homes["sh"])) == without_saved_copies(snapshot(homes["pwsh"]))
    assert list(saved_copies(homes["sh"]).values()) == list(saved_copies(homes["pwsh"]).values())


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_the_shipped_template_already_holds_the_current_block(released, implementation):
    # Given a home whose AGENTS.md is the template this repository ships, behind the current rules
    repo, home, _first = released
    ship_reply_rules(repo)
    template = (REPO_ROOT / "global" / "AGENTS.md.example").read_bytes()
    write_files(home, {AGENTS_FILE: template.decode("utf-8")})

    # When
    result = run_updater(implementation, home, str(repo))

    # Then the updater has nothing to change in it
    assert result.returncode == 0, result.stderr
    assert f"~/{AGENTS_FILE}" not in "\n".join(action_lines(result.stdout))
    assert (home / AGENTS_FILE).read_bytes() == template
