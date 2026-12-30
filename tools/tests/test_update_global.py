"""Tests for the global updater in global/bin, in its POSIX sh and its PowerShell form.

Every test builds a throwaway upstream repository and a fake home directory
under tmp_path, installs the fake home the way docs/GLOBAL_SETUP.md does, and
runs the updater with --home-dir pointing at it. No test reads or writes the
real home directory: HOME and USERPROFILE point at the fake one as well, and
the isolated_home_directory fixture in conftest.py removes CODEX_HOME and the
other variables that would send the skill link hook to a folder outside it.

Claude Code takes its skills, subagents and hooks as plugins, so the upstream
still ships .claude/agents and .claude/settings.json, and the updater has to
leave everything under ~/.claude alone but the reply rules output style. The
copies of the reply rules are tested in test_update_global_reply_rules.py.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import REPO_ROOT, SYNC_SKILL_LINKS_HOOK, hook_python_as
from tests.process_tree import run_bounded

UPDATER_DIR = REPO_ROOT / "global" / "bin"
SH = os.environ.get("AGENT_STANDARDS_UPDATER_SHELL") or shutil.which("sh")
PWSH = shutil.which("pwsh")

IMPLEMENTATIONS = [
    pytest.param("sh", marks=pytest.mark.skipif(SH is None, reason="sh is not installed")),
    pytest.param("pwsh", marks=pytest.mark.skipif(PWSH is None, reason="pwsh is not installed")),
]

ACTION_VERBS = ("update ", "add ", "remove ", "keep ", "skip ")

FIRST_RELEASE = {
    ".agents/hooks/preflight-gate/preflight_gate.py": "gate v1\n",
    ".agents/hooks/old_hook.py": "old hook\n",
    ".agents/hooks/copilot/prompt-reminder/prompt_reminder.py": "reminder\n",
    ".agents/plugin/hooks.js": "plugin v1\n",
    "global/bin/update-global.sh": "updater v1\n",
    ".agents/skills/alpha/SKILL.md": "alpha v1\n",
    ".agents/skills/alpha/references/old.md": "old reference\n",
    ".agents/skills/beta/SKILL.md": "beta v1\n",
    ".agents/skills/delta/SKILL.md": "delta v1\n",
    ".agents/agents/a.md": "a v1\n",
    ".agents/agents/b.md": "b v1\n",
    ".agents/agents/c.md": "c v1\n",
    ".claude/agents/a/a.md": "claude a v1\n",
    ".claude/agents/b/b.md": "claude b v1\n",
    ".claude/agents/c/c.md": "claude c v1\n",
    ".codex/agents/a.toml": "codex a v1\n",
    ".codex/agents/c.toml": "codex c v1\n",
    ".github/agents/a.agent.md": "copilot a v1\n",
    ".github/agents/c.agent.md": "copilot c v1\n",
    ".claude/settings.json": "{}\n",
    ".codex/config.toml": "\n",
    ".github/hooks/preflight.json": "{}\n",
    "docs/GLOBAL_SETUP.md": "guide v1\n",
}

SECOND_RELEASE_CHANGES = {
    ".agents/hooks/preflight-gate/preflight_gate.py": "gate v2\n",
    ".agents/hooks/new_hook.py": "new hook\n",
    "global/bin/update-global.sh": "updater v2\n",
    ".agents/skills/alpha/SKILL.md": "alpha v2\n",
    ".agents/skills/alpha/references/new.md": "new reference\n",
    ".agents/skills/beta/SKILL.md": "beta v2\n",
    ".agents/skills/gamma/SKILL.md": "gamma v2\n",
    ".agents/agents/a.md": "a v2\n",
    ".agents/agents/b.md": "b v2\n",
    ".agents/agents/d.md": "d v2\n",
    ".claude/agents/a/a.md": "claude a v2\n",
    ".claude/agents/b/b.md": "claude b v2\n",
    ".codex/agents/a.toml": "codex a v2\n",
    ".github/agents/a.agent.md": "copilot a v2\n",
    ".claude/settings.json": '{"hooks": {}}\n',
    ".codex/config.toml": "# wiring v2\n",
}

SECOND_RELEASE_REMOVALS = (
    ".agents/hooks/old_hook.py",
    ".agents/hooks/copilot/prompt-reminder/prompt_reminder.py",
    ".agents/skills/alpha/references/old.md",
    ".agents/skills/delta/SKILL.md",
    ".agents/agents/c.md",
    ".claude/agents/c/c.md",
    ".codex/agents/c.toml",
    ".github/agents/c.agent.md",
)

INSTALLED_TREES = {
    ".agents/skills": ".config/agents/skills",
    ".agents/agents": ".config/agents/agents",
    ".agents/hooks": ".config/agents/hooks",
    ".agents/plugin": ".config/agents/plugin",
    "global/bin": ".config/agents/bin",
    ".codex/agents": ".config/codex/agents",
    ".github/agents": ".config/copilot/agents",
}

INSTALL_ROOTS = (".config/agents", ".config/codex", ".config/copilot", ".claude")

AGENT_HOME_VARIABLES = ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "COPILOT_HOME")

WIRING_ADVICE = 'Take it in with the one-line command that writes the hook file of Codex or Copilot, under "Per-agent setup" in docs/GLOBAL_SETUP.md, run against a new temporary copy.'

CLAUDE_NOTICE = (
    "Claude Code: this home still holds the user-wide install made before the plugins: {found}. "
    'No update refreshes it any more. Move it once, see "Moving Claude Code to the plugins" in docs/GLOBAL_SETUP.md.'
)

OLD_CLAUDE_HOOKS = '{"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": "python3 -S -E HOME/.config/agents/hooks/preflight-gate/preflight_gate.py --format claude ; exit 0"}]}]}}\n'

USER_SETTINGS ='{"permissions": {"allow": ["mine"]}}\n'
USER_SKILL = "---\nname: mine\ndescription: The user's own skill.\n---\n"


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
        capture_output=True,
        text=True,
        check=True,
    )

    return result.stdout.strip()


def write_files(root: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))


def commit_all(repo: Path, message: str) -> str:
    git(repo, "add", "--all")
    git(repo, "commit", "--quiet", "-m", message)

    return git(repo, "rev-parse", "HEAD")


def make_upstream(root: Path) -> tuple[Path, str]:
    repo = root / "upstream"
    repo.mkdir()
    git(repo, "init", "--quiet")
    git(repo, "config", "core.autocrlf", "false")
    write_files(repo, FIRST_RELEASE)

    return repo, commit_all(repo, "first release")


def release_second(repo: Path) -> str:
    write_files(repo, SECOND_RELEASE_CHANGES)
    for relative in SECOND_RELEASE_REMOVALS:
        (repo / relative).unlink()

    return commit_all(repo, "second release")


def install_home(root: Path, repo: Path, commit: str) -> Path:
    """Install the fake home from the upstream checkout the way docs/GLOBAL_SETUP.md does, then personalise it."""
    home = root / "home"
    for upstream, installed in INSTALLED_TREES.items():
        shutil.copytree(repo / upstream, home / installed)
    (home / ".config" / "agents" / ".upstream-commit").write_bytes(f"{commit}\n".encode("ascii"))

    shutil.rmtree(home / ".config" / "agents" / "skills" / "beta")
    (home / ".config" / "agents" / "agents" / "b.md").unlink()
    write_files(home, {
        ".config/agents/skills/mine/SKILL.md": USER_SKILL,
        ".claude/agents/mine.md": "my own subagent\n",
        ".claude/settings.json": USER_SETTINGS,
    })

    return home


def snapshot(home: Path) -> dict[str, bytes]:
    """Every file under the directories the install lives in, keyed by its path, leaving out what pwsh caches."""
    return {
        path.relative_to(home).as_posix(): path.read_bytes()
        for top in INSTALL_ROOTS
        for path in sorted(home.joinpath(*top.split("/")).rglob("*"))
        if path.is_file()
    }


def updater_command(implementation: str, home: Path, source: str, *, dry_run: bool = False, output_style: bool = False, updater_dir: Path = UPDATER_DIR, interactive: bool = False) -> list[str]:
    if implementation == "sh":
        command = [SH, (updater_dir / "update-global.sh").as_posix(), "--source", source, "--home-dir", home.as_posix()]
        flags = {"--dry-run": dry_run, "--output-style": output_style}
    else:
        mode = [] if interactive else ["-NonInteractive"]
        command = [PWSH, "-NoProfile", *mode, "-File", str(updater_dir / "update-global.ps1"), "-Source", source, "-HomeDir", str(home)]
        flags = {"-DryRun": dry_run, "-OutputStyle": output_style}

    return command + [flag for flag, wanted in flags.items() if wanted]


def updater_environment(home: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    return {**os.environ, "HOME": str(home), "USERPROFILE": str(home), **(extra or {})}


def run_updater(implementation: str, home: Path, source: str, *, dry_run: bool = False, output_style: bool = False, updater_dir: Path = UPDATER_DIR, environment: dict[str, str] | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Run one updater with the null device on standard input, run_bounded's default, so it asks nothing."""
    command = updater_command(implementation, home, source, dry_run=dry_run, output_style=output_style, updater_dir=updater_dir)

    return run_bounded(command, capture_output=True, text=True, env=updater_environment(home, environment), cwd=cwd)


def action_lines(output: str) -> list[str]:
    return [line for line in output.splitlines() if line.startswith(ACTION_VERBS)]


def report_lines(output: str) -> list[str]:
    """Every line both implementations print identically, which is all but the Source and Home header."""
    return [line for line in output.splitlines() if not line.startswith(("Source:", "Home:"))]


@pytest.fixture
def released(tmp_path):
    repo, first = make_upstream(tmp_path)
    home = install_home(tmp_path, repo, first)

    return repo, home, first


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_a_fresh_install_is_already_current(released, implementation):
    # Given a home installed from the commit the upstream is still at
    repo, home, first = released
    before = snapshot(home)

    # When
    result = run_updater(implementation, home, str(repo))

    # Then only the user's own items are reported, and nothing changed
    assert result.returncode == 0, result.stderr
    assert action_lines(result.stdout) == [
        "skip    ~/.config/agents/skills/mine (not an upstream skill)",
    ]
    assert "Updated 0, added 0, removed 0." in result.stdout
    assert "Claude Code:" not in result.stdout
    assert snapshot(home) == before


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_an_update_refreshes_only_what_is_installed(released, implementation):
    # Given a second upstream release with changed, added and removed files
    repo, home, first = released
    second = release_second(repo)

    # When
    result = run_updater(implementation, home, str(repo))

    # Then
    assert result.returncode == 0, result.stderr
    assert action_lines(result.stdout) == [
        "add     ~/.config/agents/hooks/new_hook.py",
        "update  ~/.config/agents/hooks/preflight-gate/preflight_gate.py",
        "remove  ~/.config/agents/hooks/copilot/prompt-reminder/prompt_reminder.py",
        "remove  ~/.config/agents/hooks/old_hook.py",
        "update  ~/.config/agents/bin/update-global.sh",
        "update  ~/.config/agents/skills/alpha/SKILL.md",
        "add     ~/.config/agents/skills/alpha/references/new.md",
        "remove  ~/.config/agents/skills/alpha/references/old.md",
        "keep    ~/.config/agents/skills/delta (removed upstream, left in place)",
        "skip    ~/.config/agents/skills/mine (not an upstream skill)",
        "update  ~/.config/agents/agents/a.md",
        "keep    ~/.config/agents/agents/c.md (removed upstream, left in place)",
        "update  ~/.config/codex/agents/a.toml",
        "keep    ~/.config/codex/agents/c.toml (removed upstream, left in place)",
        "update  ~/.config/copilot/agents/a.agent.md",
        "keep    ~/.config/copilot/agents/c.agent.md (removed upstream, left in place)",
    ]
    assert "Updated 6, added 2, removed 3. Unchanged 1. Left alone: 4 removed upstream, 1 not from upstream." in result.stdout
    assert f"Hook wiring changed upstream since {first}.\n  .codex/config.toml\n{WIRING_ADVICE}\n" in result.stdout
    assert ".claude/settings.json" not in result.stdout
    assert "by hand" not in result.stdout

    files = snapshot(home)
    assert files[".config/agents/hooks/preflight-gate/preflight_gate.py"] == b"gate v2\n"
    assert files[".config/agents/hooks/new_hook.py"] == b"new hook\n"
    assert ".config/agents/hooks/old_hook.py" not in files
    assert not (home / ".config" / "agents" / "hooks" / "copilot").exists()
    assert files[".config/agents/bin/update-global.sh"] == b"updater v2\n"
    assert files[".config/agents/skills/alpha/references/new.md"] == b"new reference\n"
    assert ".config/agents/skills/alpha/references/old.md" not in files
    assert not (home / ".config" / "agents" / "skills" / "beta").exists()
    assert not (home / ".config" / "agents" / "skills" / "gamma").exists()
    assert files[".config/agents/skills/delta/SKILL.md"] == b"delta v1\n"
    assert files[".config/agents/skills/mine/SKILL.md"] == USER_SKILL.encode("utf-8")
    assert ".config/agents/agents/d.md" not in files
    assert ".config/agents/agents/b.md" not in files
    assert sorted(name for name in files if name.startswith(".claude/")) == [".claude/agents/mine.md", ".claude/settings.json"]
    assert files[".claude/agents/mine.md"] == b"my own subagent\n"
    assert files[".claude/settings.json"] == USER_SETTINGS.encode("utf-8")
    assert files[".config/copilot/agents/a.agent.md"] == b"copilot a v2\n"
    assert files[".config/agents/.upstream-commit"] == f"{second}\n".encode("ascii")


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_a_dry_run_writes_nothing_and_lists_what_the_update_does(released, implementation):
    # Given a second upstream release
    repo, home, first = released
    release_second(repo)
    before = snapshot(home)

    # When
    planned = run_updater(implementation, home, str(repo), dry_run=True)

    # Then nothing changed, and the real run does exactly what the dry run listed
    assert planned.returncode == 0, planned.stderr
    assert snapshot(home) == before
    assert "Dry run, nothing was written. Would update 6, add 2, remove 3." in planned.stdout

    applied = run_updater(implementation, home, str(repo))

    assert applied.returncode == 0, applied.stderr
    assert action_lines(planned.stdout) == action_lines(applied.stdout)


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_uncommitted_work_in_the_source_never_reaches_the_home(released, implementation):
    # Given a source checkout with an edited and an untracked hook, neither committed
    repo, home, first = released
    write_files(repo, {".agents/hooks/preflight-gate/preflight_gate.py": "uncommitted\n", ".agents/hooks/dirty.py": "untracked\n"})

    # When
    result = run_updater(implementation, home, str(repo))

    # Then
    assert result.returncode == 0, result.stderr
    assert (home / ".config" / "agents" / "hooks" / "preflight-gate" / "preflight_gate.py").read_bytes() == b"gate v1\n"
    assert not (home / ".config" / "agents" / "hooks" / "dirty.py").exists()


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_an_unknown_previous_commit_removes_nothing(released, implementation):
    # Given an install whose recorded commit the source does not know
    repo, home, first = released
    release_second(repo)
    (home / ".config" / "agents" / ".upstream-commit").write_bytes(b"0" * 40 + b"\n")

    # When
    result = run_updater(implementation, home, str(repo))

    # Then files upstream removed stay, because nothing proves they came from upstream
    assert result.returncode == 0, result.stderr
    assert (home / ".config" / "agents" / "hooks" / "old_hook.py").exists()
    assert "remove " not in result.stdout
    assert "the previously installed commit is unknown here" in result.stdout
    assert f"and wiring changes could not be listed.\n{WIRING_ADVICE}\n" in result.stdout
    assert "by hand" not in result.stdout
    assert "skip    ~/.config/agents/skills/delta (not an upstream skill)" in result.stdout


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_a_home_without_an_install_exits_1(tmp_path, implementation):
    # Given
    repo, first = make_upstream(tmp_path)
    home = tmp_path / "empty-home"
    home.mkdir()

    # When
    result = run_updater(implementation, home, str(repo))

    # Then
    assert result.returncode == 1
    assert "no global install" in result.stderr
    assert snapshot(home) == {}


@pytest.mark.skipif(SH is None or PWSH is None, reason="needs both sh and pwsh")
@pytest.mark.parametrize("dry_run", [True, False])
def test_both_implementations_print_the_same_report(tmp_path, dry_run):
    # Given two identical homes behind the same second release
    repo, first = make_upstream(tmp_path)
    homes = {}
    for implementation in ("sh", "pwsh"):
        homes[implementation] = install_home(tmp_path / implementation, repo, first)
    release_second(repo)

    # When
    outputs = {name: run_updater(name, home, str(repo), dry_run=dry_run) for name, home in homes.items()}

    # Then
    assert outputs["sh"].returncode == outputs["pwsh"].returncode == 0
    assert report_lines(outputs["sh"].stdout) == report_lines(outputs["pwsh"].stdout)
    assert snapshot(homes["sh"]) == snapshot(homes["pwsh"])


def drop_object(repo: Path, revision: str) -> str:
    """Delete the loose object a revision names, so git fails on the one read that needs it."""
    oid = git(repo, "rev-parse", revision)
    loose = repo / ".git" / "objects" / oid[:2] / oid[2:]
    loose.chmod(0o644)
    loose.unlink()

    return oid


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_a_user_skill_named_only_deep_inside_an_upstream_path_is_not_upstream(tmp_path, implementation):
    # Given an upstream that once shipped .agents/skills/mine/ nested inside another skill, never at the top
    repo, first = make_upstream(tmp_path)
    write_files(repo, {".agents/skills/alpha/references/.agents/skills/mine/SKILL.md": "nested\n"})
    first = commit_all(repo, "nested path")
    home = install_home(tmp_path, repo, first)
    release_second(repo)

    # When
    result = run_updater(implementation, home, str(repo))

    # Then the user's own skill is skipped as theirs, not kept as a removed upstream one
    assert result.returncode == 0, result.stderr
    assert "skip    ~/.config/agents/skills/mine (not an upstream skill)" in result.stdout
    assert "keep    ~/.config/agents/skills/mine" not in result.stdout


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_a_failed_listing_of_the_previous_commit_names_the_commit(released, implementation):
    # Given a previous commit whose root tree git can no longer read
    repo, home, first = released
    release_second(repo)
    drop_object(repo, f"{first}^{{tree}}")

    # When
    result = run_updater(implementation, home, str(repo))

    # Then
    assert result.returncode == 1
    assert f"update-global: git ls-tree failed at {first}" in result.stderr


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_a_failed_wiring_diff_names_both_commits(released, implementation):
    # Given a previous commit whose docs tree, read only by the wiring diff, git can no longer read
    repo, home, first = released
    write_files(repo, {"docs/GLOBAL_SETUP.md": "guide v2\n"})
    second = release_second(repo)
    drop_object(repo, f"{first}:docs")

    # When
    result = run_updater(implementation, home, str(repo))

    # Then
    assert result.returncode == 1
    assert f"update-global: git diff failed between {first} and {second}" in result.stderr


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_claude_code_owned_folders_in_the_skills_tree_are_not_reported(released, implementation):
    # Given the folders Claude Code writes into a skills directory it can reach
    repo, home, first = released
    write_files(home, {
        ".config/agents/skills/synced/abc/SKILL.md": "synced from claude.ai\n",
        ".config/agents/skills/Synced/SKILL.md": "any capitalisation\n",
        ".config/agents/skills/.trash/old/SKILL.md": "deleted\n",
    })

    # When
    result = run_updater(implementation, home, str(repo))

    # Then none of them is treated as a skill, reported, or touched
    assert result.returncode == 0, result.stderr
    assert "synced" not in result.stdout.lower()
    assert ".trash" not in result.stdout
    assert (home / ".config" / "agents" / "skills" / "synced" / "abc" / "SKILL.md").is_file()


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_an_install_in_the_old_layout_is_refused_with_the_migration_pointer(tmp_path, implementation):
    # Given an install made before ~/.config/agents, and nothing at the new place
    repo, first = make_upstream(tmp_path)
    home = tmp_path / "old-home"
    write_files(home, {".agents/.upstream-commit": f"{first}\n", ".agents/hooks/preflight-gate/preflight_gate.py": "gate v1\n"})

    # When
    result = run_updater(implementation, home, str(repo))

    # Then
    assert result.returncode == 1
    assert "Migrating from ~/.agents" in result.stderr
    assert not (home / ".config").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the skill link hook does nothing on Windows by design")
@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_an_update_brings_the_codex_skill_links_in_step_and_links_nothing_for_claude_code(tmp_path, implementation):
    # Given an upstream that ships the skill link hook, and a home with no links yet
    repo, first = make_upstream(tmp_path)
    write_files(repo, {".agents/hooks/claude/sync-skill-links/sync_skill_links.py": SYNC_SKILL_LINKS_HOOK.read_text(encoding="utf-8")})
    first = commit_all(repo, "ship the hook")
    home = install_home(tmp_path, repo, first)

    # When
    links = home / ".config" / "codex" / "skills"
    planned = run_updater(implementation, home, str(repo), dry_run=True)
    links_after_dry_run = links.exists()
    result = run_updater(implementation, home, str(repo))

    # Then the dry run linked nothing, the real run linked every installed skill for Codex, and Claude Code got none
    assert planned.returncode == 0, planned.stderr
    assert not links_after_dry_run
    assert result.returncode == 0, result.stderr
    assert "Skill links: the Codex skills folder checked against ~/.config/agents/skills." in result.stdout
    assert sorted(path.name for path in links.iterdir()) == ["alpha", "delta", "mine"]
    assert all((links / name).is_symlink() for name in ("alpha", "delta", "mine"))
    assert not (home / ".claude" / "skills").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the skill link hook does nothing on Windows by design")
@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_an_update_of_another_home_links_nothing_into_the_callers_agent_homes(tmp_path, monkeypatch, implementation):
    # Given a home that ships the skill link hook, and a caller whose own agent homes are stand-in folders
    repo, first = make_upstream(tmp_path)
    write_files(repo, {".agents/hooks/claude/sync-skill-links/sync_skill_links.py": SYNC_SKILL_LINKS_HOOK.read_text(encoding="utf-8")})
    first = commit_all(repo, "ship the hook")
    home = install_home(tmp_path, repo, first)
    stand_ins = {name: tmp_path / "caller" / name.lower() for name in AGENT_HOME_VARIABLES}
    for name, folder in stand_ins.items():
        folder.mkdir(parents=True)
        monkeypatch.setenv(name, str(folder))

    # When
    result = run_updater(implementation, home, str(repo))

    # Then every stand-in stays empty, and the links land in the Codex home of the home that was updated
    assert result.returncode == 0, result.stderr
    assert {name: sorted(path.name for path in folder.rglob("*")) for name, folder in stand_ins.items()} == {name: [] for name in stand_ins}
    codex_links = home / ".config" / "codex" / "skills"
    assert sorted(path.name for path in codex_links.iterdir()) == ["alpha", "delta", "mine"]


UPDATER_SCRIPTS = {"sh": "update-global.sh", "pwsh": "update-global.ps1"}

MEASURED_GROWTH_BYTES = 122


def grow_after_first_line(script: bytes, growth: int) -> bytes:
    """The same script with a comment line of exactly growth bytes after its first line, so every later byte shifts."""
    first_line, rest = script.split(b"\n", 1)
    padding = b"#" + b"-" * (growth - 2) + b"\n"

    return first_line + b"\n" + padding + rest


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_an_updater_that_replaces_itself_with_a_longer_copy_finishes_cleanly(tmp_path, implementation):
    # Given an installed updater that is the copy under test, and an upstream whose copy of it is 122 bytes longer,
    # the growth measured on 2026-10-23 when a real run ended with "line 395: ooling: command not found"
    script = UPDATER_SCRIPTS[implementation]
    current = (UPDATER_DIR / script).read_bytes()
    longer = grow_after_first_line(current, MEASURED_GROWTH_BYTES)
    repo, first = make_upstream(tmp_path)
    home = install_home(tmp_path, repo, first)
    installed_bin = home / ".config" / "agents" / "bin"
    (installed_bin / script).write_bytes(current)
    write_files(repo, {f"global/bin/{script}": longer.decode("utf-8")})
    commit_all(repo, "a longer updater")

    # When the installed copy runs and installs the longer copy over itself
    result = run_updater(implementation, home, str(repo), updater_dir=installed_bin)

    # Then it finishes as the copy it started from, and never reads the new copy at the old offset
    assert result.returncode == 0, result.stderr
    assert "not found" not in result.stderr
    assert result.stdout.count("agent-standards global update") == 1
    assert f"update  ~/.config/agents/bin/{script}" in result.stdout
    assert (installed_bin / script).read_bytes() == longer


def install_old_claude_code(home: Path, repo: Path) -> None:
    """Put the user-wide Claude Code install made before the plugins into the fake home."""
    shutil.copytree(repo / ".claude" / "agents", home / ".claude" / "agents", dirs_exist_ok=True)
    skills = home / ".claude" / "skills"
    skills.mkdir()
    (skills / "alpha").symlink_to(home / ".config" / "agents" / "skills" / "alpha", target_is_directory=True)
    write_files(home, {".claude/settings.json": OLD_CLAUDE_HOOKS.replace("HOME", home.as_posix())})


@pytest.mark.skipif(sys.platform == "win32", reason="the old install linked per skill on Linux and macOS only")
@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_an_update_leaves_an_older_claude_code_install_exactly_as_it_was(released, implementation):
    # Given a home that still holds the Claude Code copies, links and hooks block, and a release that changes them upstream
    repo, home, _first = released
    install_old_claude_code(home, repo)
    before = {name: content for name, content in snapshot(home).items() if name.startswith(".claude/")}
    release_second(repo)

    # When
    result = run_updater(implementation, home, repo.as_posix())

    # Then nothing under ~/.claude changed, no action line names it, and the report points at the migration
    assert result.returncode == 0, result.stderr
    assert {name: content for name, content in snapshot(home).items() if name.startswith(".claude/")} == before
    assert (home / ".claude" / "skills" / "alpha").is_symlink()
    assert [line for line in action_lines(result.stdout) if "~/.claude" in line] == []
    found = "the hooks block in ~/.claude/settings.json, skill links in ~/.claude/skills, subagent copies in ~/.claude/agents"
    assert CLAUDE_NOTICE.format(found=found) in result.stdout.splitlines()


def old_hooks_block(home: Path, _repo: Path) -> None:
    write_files(home, {".claude/settings.json": OLD_CLAUDE_HOOKS.replace("HOME", home.as_posix())})


def old_skill_link(home: Path, _repo: Path) -> None:
    skills = home / ".claude" / "skills"
    skills.mkdir()
    (skills / "alpha").symlink_to(home / ".config" / "agents" / "skills" / "alpha", target_is_directory=True)


def old_whole_skills_link(home: Path, _repo: Path) -> None:
    (home / ".claude" / "skills").symlink_to(home / ".config" / "agents" / "skills", target_is_directory=True)


def old_nested_subagent(home: Path, _repo: Path) -> None:
    write_files(home, {".claude/agents/a/a.md": "claude a v1\n"})


def old_flat_subagent(home: Path, _repo: Path) -> None:
    write_files(home, {".claude/agents/a.md": "claude a v1\n"})


OLD_CLAUDE_CODE_PARTS = [
    pytest.param(old_hooks_block, "the hooks block in ~/.claude/settings.json", id="hooks-block"),
    pytest.param(old_skill_link, "skill links in ~/.claude/skills", id="skill-link", marks=pytest.mark.skipif(sys.platform == "win32", reason="needs a symlink")),
    pytest.param(old_whole_skills_link, "skill links in ~/.claude/skills", id="whole-skills-link", marks=pytest.mark.skipif(sys.platform == "win32", reason="needs a symlink")),
    pytest.param(old_nested_subagent, "subagent copies in ~/.claude/agents", id="nested-subagent"),
    pytest.param(old_flat_subagent, "subagent copies in ~/.claude/agents", id="flat-subagent"),
]


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
@pytest.mark.parametrize(("leave", "found"), OLD_CLAUDE_CODE_PARTS)
def test_each_part_of_an_older_claude_code_install_is_named_on_its_own(released, implementation, leave, found):
    # Given a home that kept one part of the Claude Code install made before the plugins
    repo, home, _first = released
    leave(home, repo)

    # When
    planned = run_updater(implementation, home, repo.as_posix(), dry_run=True)
    result = run_updater(implementation, home, repo.as_posix())

    # Then the dry run and the real run both name that part, and only that part
    assert result.returncode == 0, result.stderr
    assert CLAUDE_NOTICE.format(found=found) in planned.stdout.splitlines()
    assert CLAUDE_NOTICE.format(found=found) in result.stdout.splitlines()


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_a_users_own_claude_code_files_are_not_taken_for_an_older_install(released, implementation):
    # Given the user's own subagent, their own skill folder and their own hook in ~/.claude
    repo, home, _first = released
    write_files(home, {
        ".claude/skills/my-own/SKILL.md": USER_SKILL,
        ".claude/settings.json": '{"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "sh ~/bin/my-hook.sh"}]}]}}\n',
    })
    before = snapshot(home)

    # When
    result = run_updater(implementation, home, repo.as_posix())

    # Then nothing is reported and nothing changed
    assert result.returncode == 0, result.stderr
    assert "Claude Code:" not in result.stdout
    assert snapshot(home) == before


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_an_update_moves_a_skill_upstream_renamed(released, implementation):
    # Given an installed security-review, which upstream renamed to application-security-review
    repo, home, _first = released
    write_files(repo, {".agents/skills/security-review/SKILL.md": "old name\n", ".agents/skills/security-review/references/a.md": "ref\n"})
    installed = commit_all(repo, "add security-review")
    shutil.copytree(repo / ".agents" / "skills" / "security-review", home / ".config" / "agents" / "skills" / "security-review")
    (home / ".config" / "agents" / ".upstream-commit").write_bytes(f"{installed}\n".encode("ascii"))
    git(repo, "mv", ".agents/skills/security-review", ".agents/skills/application-security-review")
    write_files(repo, {".agents/skills/application-security-review/SKILL.md": "new name\n"})
    commit_all(repo, "rename security-review")

    # When
    result = run_updater(implementation, home, repo.as_posix())

    # Then the renamed folder takes its place, and the old one is gone
    assert result.returncode == 0, result.stderr
    skills = home / ".config" / "agents" / "skills"
    assert not (skills / "security-review").exists()
    assert (skills / "application-security-review" / "SKILL.md").read_text(encoding="utf-8") == "new name\n"
    assert (skills / "application-security-review" / "references" / "a.md").read_text(encoding="utf-8") == "ref\n"
    assert "remove  ~/.config/agents/skills/security-review (renamed to application-security-review)" in result.stdout


WIRED_SETTINGS = {
    ".claude/settings.json": '{"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": "python3 -S -E HOME/.config/agents/hooks/old_hook.py --format claude"}]}]}}\n',
    ".config/codex/hooks.json": '{"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "python3 HOME/.config/agents/hooks/old_hook.py --format codex"}]}]}}\n',
    ".config/copilot/hooks/preflight.json": '{"hooks": {"preToolUse": [{"bash": "python3 HOME/.config/agents/hooks/old_hook.py --format copilot"}]}}\n',
    ".config/codex/config.toml": '[[hooks.Stop.hooks]]\ncommand = "python C:\\\\Users\\\\you\\\\.config\\\\agents\\\\hooks\\\\old_hook.py"\n',
}


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
@pytest.mark.parametrize("wiring", list(WIRED_SETTINGS))
def test_a_hook_the_live_wiring_still_runs_is_kept_and_named(released, implementation, wiring):
    # Given a home whose wiring still runs a hook file the second release removes
    repo, home, _first = released
    write_files(home, {wiring: WIRED_SETTINGS[wiring].replace("HOME", home.as_posix())})
    release_second(repo)

    # When
    result = run_updater(implementation, home, repo.as_posix())

    # Then the file stays, and the report says so, loudly
    assert result.returncode == 0, result.stderr
    assert (home / ".config" / "agents" / "hooks" / "old_hook.py").read_text(encoding="utf-8") == "old hook\n"
    assert "keep    ~/.config/agents/hooks/old_hook.py (still wired)" in result.stdout
    assert "WARNING: ~/.config/agents/hooks/old_hook.py is still run by your hook wiring" in result.stdout
    assert "remove  ~/.config/agents/hooks/old_hook.py" not in result.stdout


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_a_removed_hook_no_wiring_names_is_still_removed(released, implementation):
    repo, home, _first = released
    write_files(home, {".claude/settings.json": '{"hooks": {"Stop": [{"hooks": [{"command": "python3 hooks/new_hook.py"}]}]}}\n'})
    release_second(repo)

    result = run_updater(implementation, home, repo.as_posix())

    assert result.returncode == 0, result.stderr
    assert not (home / ".config" / "agents" / "hooks" / "old_hook.py").exists()
    assert "WARNING" not in result.stdout


CODEX_WIRING = ".config/codex/hooks.json"
KEPT_RECORD = (".config", "agents", ".upstream-kept")
RUNNER_NOTE = "OpenCode and Kilo Code also run it as a hook on every tool call while it is there"


def release_third(repo: Path) -> str:
    write_files(repo, {".agents/skills/alpha/SKILL.md": "alpha v3\n"})

    return commit_all(repo, "third release")


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_a_kept_hook_is_removed_by_a_later_run_once_no_wiring_names_it(released, implementation):
    # Given a run that kept a hook file because the Codex wiring still named it, and recorded the newer commit
    repo, home, _first = released
    write_files(home, {CODEX_WIRING: WIRED_SETTINGS[CODEX_WIRING].replace("HOME", home.as_posix())})
    release_second(repo)
    kept = run_updater(implementation, home, repo.as_posix())
    assert kept.returncode == 0, kept.stderr
    assert home.joinpath(*KEPT_RECORD).read_text(encoding="utf-8") == ".config/agents/hooks/old_hook.py\n"

    # When the wiring is rewired and a later release is installed
    write_files(home, {CODEX_WIRING: '{"hooks": {}}\n'})
    release_third(repo)
    result = run_updater(implementation, home, repo.as_posix())

    # Then the file the newer commit no longer lists is still removed, and the record of kept files with it
    assert result.returncode == 0, result.stderr
    assert "remove  ~/.config/agents/hooks/old_hook.py" in action_lines(result.stdout)
    assert not (home / ".config" / "agents" / "hooks" / "old_hook.py").exists()
    assert not home.joinpath(*KEPT_RECORD).exists()


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_a_kept_hook_still_wired_on_a_later_run_stays_listed(released, implementation):
    # Given a hook file kept on one run
    repo, home, _first = released
    write_files(home, {CODEX_WIRING: WIRED_SETTINGS[CODEX_WIRING].replace("HOME", home.as_posix())})
    release_second(repo)
    assert run_updater(implementation, home, repo.as_posix()).returncode == 0

    # When a later release is installed while the wiring still names it
    release_third(repo)
    result = run_updater(implementation, home, repo.as_posix())

    # Then it is kept and named again, and stays in the record
    assert result.returncode == 0, result.stderr
    assert "keep    ~/.config/agents/hooks/old_hook.py (still wired)" in result.stdout
    assert home.joinpath(*KEPT_RECORD).read_text(encoding="utf-8") == ".config/agents/hooks/old_hook.py\n"


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
@pytest.mark.parametrize(
    "line",
    [
        pytest.param(".config/agents/hooks/../../outside.txt", id="a-dot-dot-segment"),
        pytest.param(".config/agents/hooks/./../../outside.txt", id="a-dot-segment"),
        pytest.param("/{home}/.config/outside.txt", id="a-leading-slash"),
        pytest.param(".config/agents/hooks/..\\..\\outside.txt", id="a-backslash"),
    ],
)
def test_a_kept_line_that_could_name_a_file_outside_the_pruned_folder_is_skipped(released, implementation, line):
    # Given a record of kept files holding a line that leads out of the hooks folder, and a file at the place it names
    repo, home, _first = released
    outside = home / ".config" / "outside.txt"
    outside.write_text("not upstream's\n", encoding="utf-8")
    write_files(home, {"/".join(KEPT_RECORD): line.replace("/{home}", home.as_posix()) + "\n"})
    release_second(repo)

    # When
    result = run_updater(implementation, home, repo.as_posix())

    # Then the run succeeds and the file outside the folder is still there, untouched
    assert result.returncode == 0, result.stderr
    assert outside.read_text(encoding="utf-8") == "not upstream's\n"
    assert "outside.txt" not in result.stdout


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
@pytest.mark.parametrize(
    ("kept", "named"),
    [
        pytest.param(".config/agents/hooks/old_hook.py", True, id="a-hook-the-plugin-runs"),
        pytest.param(".config/agents/hooks/copilot/prompt-reminder/prompt_reminder.py", False, id="a-copilot-only-hook"),
    ],
)
def test_the_warning_names_opencode_and_kilo_code_only_for_a_file_their_plugin_runs(released, implementation, kept, named):
    # Given a home whose Codex wiring still names a file the second release removes
    repo, home, _first = released
    write_files(home, {CODEX_WIRING: '{"hooks": {"Stop": [{"hooks": [{"command": "python3 ' + (home / kept).as_posix() + '"}]}]}}\n'})
    release_second(repo)

    # When
    result = run_updater(implementation, home, repo.as_posix())

    # Then the warning says whether the OpenCode and Kilo Code plugin also runs the old copy
    assert result.returncode == 0, result.stderr
    warning = next(line for line in result.stdout.splitlines() if line.startswith(f"WARNING: ~/{kept} "))
    assert (RUNNER_NOTE in warning) is named


STORE_ALIAS = "#!/bin/sh\necho 'Python was not found; run without arguments to install from the Microsoft Store.'\nexit 9009\n"


@pytest.mark.skipif(sys.platform == "win32", reason="the stub is a POSIX shell script, and the skill link hook does nothing on Windows")
@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_the_skill_links_run_on_the_first_python_that_starts(tmp_path, implementation):
    # Given an upstream that ships the skill link hook, and a python3 first on PATH that only prints "Python was not found"
    repo, first = make_upstream(tmp_path)
    write_files(repo, {".agents/hooks/claude/sync-skill-links/sync_skill_links.py": SYNC_SKILL_LINKS_HOOK.read_text(encoding="utf-8")})
    first = commit_all(repo, "ship the hook")
    home = install_home(tmp_path, repo, first)
    tools = tmp_path / "stubs"
    tools.mkdir()
    (tools / "python3").write_text(STORE_ALIAS, encoding="utf-8")
    (tools / "python3").chmod(0o755)
    hook_python_as(tools / "python")

    # When
    result = run_updater(implementation, home, str(repo), environment={"PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"})

    # Then the python behind the alias linked every installed skill for Codex
    assert result.returncode == 0, result.stderr
    assert "Skill links: the Codex skills folder checked against ~/.config/agents/skills." in result.stdout
    assert sorted(path.name for path in (home / ".config" / "codex" / "skills").iterdir()) == ["alpha", "delta", "mine"]


@pytest.mark.skipif(sys.platform == "win32", reason="the stub is a POSIX shell script, and the skill link hook does nothing on Windows")
@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_the_skill_links_run_on_a_python3_further_down_path_when_the_first_one_does_not_start(tmp_path, implementation):
    # Given an upstream that ships the skill link hook, a python3 and a python first on PATH that only print
    # "Python was not found", and a real python3 in the next PATH folder
    repo, first = make_upstream(tmp_path)
    write_files(repo, {".agents/hooks/claude/sync-skill-links/sync_skill_links.py": SYNC_SKILL_LINKS_HOOK.read_text(encoding="utf-8")})
    first = commit_all(repo, "ship the hook")
    home = install_home(tmp_path, repo, first)
    alias, real = tmp_path / "alias", tmp_path / "real"
    alias.mkdir()
    real.mkdir()
    for name in ("python3", "python"):
        (alias / name).write_text(STORE_ALIAS, encoding="utf-8")
        (alias / name).chmod(0o755)
    hook_python_as(real / "python3")

    # When
    result = run_updater(implementation, home, str(repo), environment={"PATH": os.pathsep.join([str(alias), str(real), os.environ["PATH"]])})

    # Then the second python3 linked every installed skill for Codex
    assert result.returncode == 0, result.stderr
    assert "Skill links: the Codex skills folder checked against ~/.config/agents/skills." in result.stdout
    assert sorted(path.name for path in (home / ".config" / "codex" / "skills").iterdir()) == ["alpha", "delta", "mine"]


PLANTED_PYTHON = "#!/bin/sh\necho ran >> \"$PLANTED_OUT\"\nexit 0\n"


@pytest.mark.skipif(sys.platform == "win32", reason="the planted interpreter is a POSIX shell script")
@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
@pytest.mark.parametrize("entry", [".", "", "bin"], ids=["dot", "empty", "relative"])
def test_the_skill_links_never_run_a_python3_a_relative_path_entry_finds(tmp_path, implementation, entry):
    # Given an upstream that ships the skill link hook, a python3 planted where a relative PATH entry first on PATH
    # reaches it from the folder the updater runs in, and a real python3 in the next PATH folder
    repo, first = make_upstream(tmp_path)
    write_files(repo, {".agents/hooks/claude/sync-skill-links/sync_skill_links.py": SYNC_SKILL_LINKS_HOOK.read_text(encoding="utf-8")})
    first = commit_all(repo, "ship the hook")
    home = install_home(tmp_path, repo, first)
    here = tmp_path / "here"
    planted = here / entry / "python3" if entry not in (".", "") else here / "python3"
    planted.parent.mkdir(parents=True)
    planted.write_text(PLANTED_PYTHON, encoding="utf-8")
    planted.chmod(0o755)
    marker = tmp_path / "planted-ran.txt"
    real = tmp_path / "real"
    real.mkdir()
    hook_python_as(real / "python3")

    # When
    path = os.pathsep.join([entry, str(real), os.environ["PATH"]])
    result = run_updater(implementation, home, str(repo), environment={"PATH": path, "PLANTED_OUT": str(marker)}, cwd=here)

    # Then the real python3 linked the skills and the planted one never started
    assert result.returncode == 0, result.stderr
    assert "Skill links: the Codex skills folder checked against ~/.config/agents/skills." in result.stdout
    assert not marker.exists()


def files_under(folder: Path) -> dict[str, str]:
    return {path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8") for path in sorted(folder.rglob("*")) if path.is_file()}


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
@pytest.mark.parametrize("kind", ["dangling-link", "link-to-a-folder", "text-file"])
def test_a_link_or_file_where_upstream_now_ships_a_folder_is_replaced_by_that_folder(tmp_path, implementation, kind):
    # Given an installed skill whose tools entry is the old link, dangling or not, or the text file Windows made of it
    repo, first = make_upstream(tmp_path)
    home = install_home(tmp_path, repo, first)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("not the install's\n", encoding="utf-8")
    tools = home / ".config" / "agents" / "skills" / "alpha" / "tools"
    if kind == "dangling-link":
        tools.symlink_to("../../../.metrics/tools")
    elif kind == "link-to-a-folder":
        tools.symlink_to(outside)
    else:
        tools.write_text("../../../.metrics/tools", encoding="utf-8")

    # When upstream ships the tools as a folder in that skill and the update runs
    write_files(repo, {".agents/skills/alpha/tools/run": "#!/bin/sh\necho run\n"})
    commit_all(repo, "ship the tools in the skill folder")
    result = run_updater(implementation, home, repo.as_posix())

    # Then the entry is replaced by the folder, the run finishes, and nothing outside the install was written
    assert result.returncode == 0, result.stderr
    assert "remove  ~/.config/agents/skills/alpha/tools (link replaced by folder)" in action_lines(result.stdout)
    assert not tools.is_symlink()
    assert (tools / "run").read_text(encoding="utf-8") == "#!/bin/sh\necho run\n"
    assert files_under(outside) == {"keep.txt": "not the install's\n"}
    assert not (home / ".config" / ".metrics").exists() and not (home / ".config" / "agents" / ".metrics").exists()
    assert (home / ".config" / "agents" / ".upstream-commit").read_text(encoding="utf-8").strip() == git(repo, "rev-parse", "HEAD")


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_a_dry_run_reports_the_link_it_would_replace_and_leaves_it(tmp_path, implementation):
    repo, first = make_upstream(tmp_path)
    home = install_home(tmp_path, repo, first)
    tools = home / ".config" / "agents" / "skills" / "alpha" / "tools"
    tools.symlink_to("../../../.metrics/tools")
    write_files(repo, {".agents/skills/alpha/tools/run": "#!/bin/sh\necho run\n"})
    commit_all(repo, "ship the tools in the skill folder")

    result = run_updater(implementation, home, repo.as_posix(), dry_run=True)

    assert result.returncode == 0, result.stderr
    assert "remove  ~/.config/agents/skills/alpha/tools (link replaced by folder)" in action_lines(result.stdout)
    assert os.readlink(tools) == "../../../.metrics/tools"


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_a_real_folder_upstream_still_ships_is_never_reported_as_a_link(tmp_path, implementation):
    repo, first = make_upstream(tmp_path)
    write_files(repo, {".agents/skills/alpha/tools/run": "#!/bin/sh\necho run\n"})
    second = commit_all(repo, "ship the tools in the skill folder")
    home = install_home(tmp_path, repo, second)

    result = run_updater(implementation, home, repo.as_posix())

    assert result.returncode == 0, result.stderr
    assert not [line for line in action_lines(result.stdout) if "link replaced by folder" in line]
    assert (home / ".config" / "agents" / "skills" / "alpha" / "tools" / "run").is_file()


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS)
def test_a_removed_file_takes_its_emptied_dot_folder_with_it(tmp_path, implementation):
    # Given a home whose last update installed a hook file inside a folder whose name starts with a dot
    repo, first = make_upstream(tmp_path)
    home = install_home(tmp_path, repo, first)
    write_files(repo, {".agents/hooks/dotted/.data/rule.json": "{}\n"})
    commit_all(repo, "ship a file in a dot folder")
    added = run_updater(implementation, home, repo.as_posix())
    dotted = home / ".config" / "agents" / "hooks" / "dotted"
    assert added.returncode == 0, added.stderr
    assert (dotted / ".data" / "rule.json").is_file()

    # When upstream deletes it and the next update runs
    shutil.rmtree(repo / ".agents" / "hooks" / "dotted")
    commit_all(repo, "drop the dot folder")
    result = run_updater(implementation, home, repo.as_posix())

    # Then the file goes with every folder it emptied, the hidden one included, and the hooks folder stays
    assert result.returncode == 0, result.stderr
    assert not dotted.exists()
    assert (home / ".config" / "agents" / "hooks").is_dir()
