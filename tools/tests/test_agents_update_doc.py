"""Runs the POSIX update commands of docs/AGENTS-UPDATE.md against a throwaway project.

The guide is the only way a project imported with git takes an upstream
change, so the steps that move or rename upstream paths are run here for real:
a fake upstream with the current layout, a project imported from an older
one, and the guide's own fenced bash blocks, picked by a phrase each holds.
The PowerShell blocks mirror them line for line. Most are compared as text,
and the ones that tell a link from a real folder also run under pwsh where it
is installed, because that test differs between the two shells.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.conftest import REPO_ROOT
from tests.document_support import documented_imports, fenced_block

GUIDE = REPO_ROOT / "docs" / "AGENTS-UPDATE.md"
BASH = shutil.which("bash")
PWSH = shutil.which("pwsh")
IDENTITY = ("-c", "user.name=test", "-c", "user.email=test@example.invalid")
OLD_FLAT_HOOKS = (
    "preflight_gate.py",
    "task_list_sync.py",
    "no_ai_markers_check.py",
    "markdown_lint_check.py",
    "_check_markdown.py",
    "question_numbering_check.py",
    "status_block_check.py",
    "task_watchdog.py",
    "claude/sync_skill_links.py",
    "claude/standards_advisory_check.py",
    "copilot/prompt_reminder.py",
)
REMOVED_HOOK_SCRIPTS = (
    "status-block-check/status_block_check.py",
    "task-watchdog/task_watchdog.py",
)
REMOVED_HOOKS_STEP = "git rm -r -q --ignore-unmatch -- .agents/hooks/status-block-check"

pytestmark = pytest.mark.skipif(BASH is None, reason="bash is not installed")


def bash_block(phrase: str) -> str:
    """The one fenced bash block of the guide that holds phrase."""
    return fenced_block(GUIDE, "bash", phrase)


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *IDENTITY, *args], capture_output=True, text=True, check=True).stdout


def write(root: Path, relative: str, text: str = "x\n") -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def project(tmp_path) -> Path:
    """A project imported from the flat layout, with an agent-standards remote at the current one."""
    upstream = tmp_path / "upstream"
    for name in ("preflight-gate/preflight_gate.py", "task-list-sync/task_list_sync.py", "claude/sync-skill-links/sync_skill_links.py"):
        write(upstream, f".agents/hooks/{name}", "new\n")
    write(upstream, ".agents/skills/application-security-review/SKILL.md", "renamed\n")
    write(upstream, ".agents/skills/kept/SKILL.md", "kept v2\n")
    git(upstream.parent, "init", "--quiet", "--initial-branch=master", str(upstream))
    git(upstream, "add", "--all")
    git(upstream, "commit", "--quiet", "-m", "current layout")

    root = tmp_path / "project"
    for name in OLD_FLAT_HOOKS:
        write(root, f".agents/hooks/{name}", "old\n")
    write(root, ".agents/skills/security-review/SKILL.md", "old name\n")
    write(root, ".agents/skills/kept/SKILL.md", "kept v1\n")
    git(tmp_path, "init", "--quiet", "--initial-branch=main", str(root))
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "-m", "flat import")
    git(root, "remote", "add", "agent-standards", str(upstream))
    git(root, "fetch", "--quiet", "agent-standards")
    return root


def run(root: Path, block: str) -> None:
    result = subprocess.run([BASH, "-c", block], cwd=root, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_the_update_removes_every_old_flat_hook_before_it_refreshes_the_hook_folders(project):
    run(project, bash_block("git rm -q --ignore-unmatch -- .agents/hooks/preflight_gate.py"))
    run(project, bash_block("for p in .agents/hooks .agents/plugin"))

    left = sorted(p.relative_to(project / ".agents" / "hooks").as_posix() for p in (project / ".agents" / "hooks").rglob("*.py"))
    assert left == ["claude/sync-skill-links/sync_skill_links.py", "preflight-gate/preflight_gate.py", "task-list-sync/task_list_sync.py"]


@pytest.mark.parametrize("tracked", [True, False], ids=["tracked", "untracked"])
@pytest.mark.parametrize("removed", REMOVED_HOOK_SCRIPTS, ids=lambda script: script.split("/")[0])
def test_the_update_removes_the_folder_of_a_hook_upstream_no_longer_ships(project, tracked, removed):
    folder = f".agents/hooks/{removed.split('/')[0]}"
    write(project, f".agents/hooks/{removed}", "old\n")
    if tracked:
        git(project, "add", "--all")
        git(project, "commit", "--quiet", "-m", "import with the removed hook")

    run(project, bash_block(REMOVED_HOOKS_STEP))
    run(project, bash_block("for p in .agents/hooks .agents/plugin"))

    assert not (project / folder).exists()
    assert (project / ".agents" / "hooks" / "preflight-gate" / "preflight_gate.py").read_text(encoding="utf-8") == "new\n"


def test_the_removal_step_leaves_a_project_without_the_removed_hooks_alone(project):
    before = git(project, "status", "--porcelain")

    run(project, bash_block(REMOVED_HOOKS_STEP))

    assert git(project, "status", "--porcelain") == before


def test_moving_claude_code_to_the_plugins_removes_the_link_and_the_agent_tree_and_keeps_the_skills(tmp_path):
    root = tmp_path / "project"
    write(root, ".agents/skills/kept/SKILL.md", "kept\n")
    write(root, ".claude/agents/pro/pro.md", "agent\n")
    write(root, ".claude/settings.json", "{}\n")
    (root / ".claude" / "skills").symlink_to("../.agents/skills")
    git(tmp_path, "init", "--quiet", "--initial-branch=main", str(root))
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "-m", "import with the Claude Code trees")

    run(root, bash_block("git rm -r -q --ignore-unmatch -- .claude/skills .claude/agents"))

    assert sorted(p.name for p in (root / ".claude").iterdir()) == ["settings.json"]
    assert (root / ".agents" / "skills" / "kept" / "SKILL.md").read_text(encoding="utf-8") == "kept\n"


REMOVE_MCP_JSON_STEP = "git rm -q --ignore-unmatch -- .mcp.json"


def test_moving_claude_code_to_the_plugins_removes_the_root_mcp_json_and_keeps_github_mcp_json(tmp_path):
    # Given a project whose import still tracks the root .mcp.json beside .github/mcp.json
    root = tmp_path / "project"
    write(root, ".mcp.json", '{"mcpServers": {"context7": {}}}\n')
    write(root, ".github/mcp.json", '{"mcpServers": {"context7": {}, "docs": {}}}\n')
    git(tmp_path, "init", "--quiet", "--initial-branch=main", str(root))
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "-m", "import with the root .mcp.json")

    # When
    run(root, bash_block(REMOVE_MCP_JSON_STEP))

    # Then the Copilot CLI is left with .github/mcp.json, and running the step again changes nothing
    assert not (root / ".mcp.json").exists()
    assert (root / ".github" / "mcp.json").is_file()
    run(root, bash_block(REMOVE_MCP_JSON_STEP))


def test_every_old_flat_hook_is_named_in_the_removal(project):
    block = bash_block("git rm -q --ignore-unmatch -- .agents/hooks/preflight_gate.py")

    assert all(f".agents/hooks/{name}" in block for name in OLD_FLAT_HOOKS)


def test_the_update_moves_the_renamed_security_skill_and_refreshes_the_rest(project):
    run(project, bash_block("security-review"))
    run(project, bash_block("for d in .agents/skills/*/"))

    skills = project / ".agents" / "skills"
    assert sorted(p.name for p in skills.iterdir()) == ["application-security-review", "kept"]
    assert (skills / "application-security-review" / "SKILL.md").read_text(encoding="utf-8") == "renamed\n"
    assert (skills / "kept" / "SKILL.md").read_text(encoding="utf-8") == "kept v2\n"


def test_the_rename_step_leaves_a_project_without_the_old_skill_alone(project):
    shutil.rmtree(project / ".agents" / "skills" / "security-review")

    run(project, bash_block("security-review"))

    assert sorted(p.name for p in (project / ".agents" / "skills").iterdir()) == ["kept"]


README = REPO_ROOT / "README.md"
OPENCODE_COPY = "tarfile"
OPENCODE_CONFIG = "'.opencode/opencode.json','w'"
OPENCODE_QUALITY_LOOP_TOOLS = ".opencode/skills/quality-loop/tools"
OPENCODE_UPSTREAM = {
    ".agents/skills/kept/SKILL.md": "skill\n",
    ".agents/skills/quality-loop/SKILL.md": "loop\n",
    ".agents/skills/quality-loop/references/running.md": "running\n",
    ".agents/skills/quality-loop/tools/run": "wrapper\n",
    ".agents/skills/quality-loop/tools/crapper/cli.py": "crapper\n",
    ".agents/agents/pro.md": "agent\n",
    ".agents/hooks/preflight-gate/preflight_gate.py": "gate\n",
    ".agents/hooks/copilot/prompt-reminder/prompt_reminder.py": "reminder\n",
    ".agents/hooks/claude/sync-skill-links/sync_skill_links.py": "claude only\n",
    ".agents/hooks/claude-extra/claude_extra.py": "every agent\n",
    ".agents/instructions/reply-rules.md": "rules\n",
    ".agents/plugin/index.js": "index\n",
    ".agents/plugin/hooks.js": "hooks\n",
    "AGENTS.md.example": "template\n",
    "opencode.json": '{"$schema": "s", "plugin": ["./.agents/plugin"], "plugins": ["./.agents/plugin"], "instructions": ["AGENTS.md", ".agents/instructions/reply-rules.md"], "mcp": {"docs": {"type": "remote"}}}\n',
    ".opencode/opencode.json": '{"$schema": "s", "permissions": [{"action": "edit", "resource": "*", "effect": "deny"}]}\n',
}


@pytest.fixture
def opencode_project(tmp_path) -> Path:
    """An empty project with an agent-standards remote whose master holds the folders the .opencode layout copies."""
    upstream = tmp_path / "upstream"
    for relative, text in OPENCODE_UPSTREAM.items():
        write(upstream, relative, text)
    git(upstream.parent, "init", "--quiet", "--initial-branch=master", str(upstream))
    git(upstream, "add", "--all")
    git(upstream, "commit", "--quiet", "-m", "current layout")

    root = tmp_path / "project"
    write(root, "README.md", "mine\n")
    git(tmp_path, "init", "--quiet", "--initial-branch=main", str(root))
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "-m", "project")
    git(root, "remote", "add", "agent-standards", str(upstream))
    git(root, "fetch", "--quiet", "agent-standards")
    return root


def test_the_opencode_layout_copy_puts_every_upstream_folder_under_opencode_and_leaves_out_the_claude_hooks(opencode_project):
    # When the refresh's folder copy runs
    run(opencode_project, bash_block(OPENCODE_COPY))

    # Then every file sits at its .opencode path, the quality-loop skill's own files and a hook whose name only starts with claude included, with no .agents folder and no Claude Code hook
    copied = sorted(path.relative_to(opencode_project).as_posix() for path in (opencode_project / ".opencode").rglob("*") if path.is_file() or path.is_symlink())
    assert copied == [
        ".opencode/agents/pro.md",
        ".opencode/hooks/claude-extra/claude_extra.py",
        ".opencode/hooks/copilot/prompt-reminder/prompt_reminder.py",
        ".opencode/hooks/preflight-gate/preflight_gate.py",
        ".opencode/instructions/reply-rules.md",
        ".opencode/plugins/agent-standards/hooks.js",
        ".opencode/plugins/agent-standards/index.js",
        ".opencode/skills/kept/SKILL.md",
        ".opencode/skills/quality-loop/SKILL.md",
        ".opencode/skills/quality-loop/references/running.md",
        ".opencode/skills/quality-loop/tools/crapper/cli.py",
        ".opencode/skills/quality-loop/tools/run",
    ]
    assert not (opencode_project / ".agents").exists()


def test_the_opencode_layout_copy_refreshes_upstream_files_and_keeps_a_skill_of_the_project(opencode_project):
    # Given a project with an old copy of an upstream skill and a skill of its own
    write(opencode_project, ".opencode/skills/kept/SKILL.md", "old\n")
    write(opencode_project, ".opencode/skills/mine/SKILL.md", "mine\n")

    # When the refresh's folder copy runs
    run(opencode_project, bash_block(OPENCODE_COPY))

    # Then the upstream skill is refreshed and the project's own skill is left alone
    assert (opencode_project / ".opencode" / "skills" / "kept" / "SKILL.md").read_text(encoding="utf-8") == "skill\n"
    assert (opencode_project / ".opencode" / "skills" / "mine" / "SKILL.md").read_text(encoding="utf-8") == "mine\n"


def test_the_opencode_layout_config_holds_upstream_s_servers_rules_and_backstop_and_declares_no_plugin(opencode_project):
    # Given the folder copy has run
    run(opencode_project, bash_block(OPENCODE_COPY))

    # When the command that writes .opencode/opencode.json runs
    run(opencode_project, bash_block(OPENCODE_CONFIG))

    # Then the file merges upstream's two OpenCode files, finds the reply rules where the copy put them, and has no plugin or plugins key
    config = json.loads((opencode_project / ".opencode" / "opencode.json").read_text(encoding="utf-8"))
    assert config == {
        "$schema": "s",
        "instructions": ["AGENTS.md", ".opencode/instructions/reply-rules.md"],
        "mcp": {"docs": {"type": "remote"}},
        "permissions": [{"action": "edit", "resource": "*", "effect": "deny"}],
    }
    assert all((opencode_project / path).is_file() for path in config["instructions"][1:])


@pytest.mark.parametrize("phrase", [OPENCODE_COPY, OPENCODE_CONFIG])
def test_the_readme_gives_the_opencode_layout_the_same_commands_as_the_guide(phrase):
    # Given the guide's Unix command for the .opencode layout
    unix = bash_block(phrase)

    # When
    powershell = fenced_block(GUIDE, "powershell", phrase)

    # Then the README shows the same Unix command, and both show it run by python in PowerShell
    assert fenced_block(README, "bash", phrase) == unix
    assert powershell == fenced_block(README, "powershell", phrase) == "python " + unix.removeprefix("python3 ")


OPENCODE_REMOVED_HOOKS_STEP = "git rm -r -q --ignore-unmatch -- .opencode/hooks/status-block-check"


@pytest.mark.parametrize("language", ["bash", "powershell"])
def test_the_readme_gives_the_opencode_layout_the_same_hook_removal_as_the_guide(language):
    # Given the guide's step that removes the hooks upstream removed from the .opencode layout
    guide = fenced_block(GUIDE, language, OPENCODE_REMOVED_HOOKS_STEP)

    # When
    readme = fenced_block(README, language, OPENCODE_REMOVED_HOOKS_STEP)

    # Then the README's update shows the same step
    assert readme == guide


@pytest.mark.parametrize("tracked", [True, False], ids=["tracked", "untracked"])
@pytest.mark.parametrize("removed", REMOVED_HOOK_SCRIPTS, ids=lambda script: script.split("/")[0])
def test_the_opencode_layout_refresh_removes_the_folder_of_a_hook_upstream_no_longer_ships(opencode_project, tracked, removed):
    # Given a project of the .opencode layout that still holds a hook upstream removed
    folder = f".opencode/hooks/{removed.split('/')[0]}"
    write(opencode_project, f".opencode/hooks/{removed}", "old\n")
    if tracked:
        git(opencode_project, "add", "--all")
        git(opencode_project, "commit", "--quiet", "-m", "import with the removed hook")

    # When the removal step and the folder copy run
    run(opencode_project, bash_block(OPENCODE_REMOVED_HOOKS_STEP))
    run(opencode_project, bash_block(OPENCODE_COPY))

    # Then the old hook is gone and the upstream hooks are in place
    assert not (opencode_project / folder).exists()
    assert (opencode_project / ".opencode" / "hooks" / "preflight-gate" / "preflight_gate.py").read_text(encoding="utf-8") == "gate\n"


def test_the_opencode_layout_hook_removal_leaves_a_project_without_the_removed_hooks_alone(opencode_project):
    # Given a project that holds none of the removed hooks
    before = git(opencode_project, "status", "--porcelain")

    # When
    run(opencode_project, bash_block(OPENCODE_REMOVED_HOOKS_STEP))

    # Then nothing changed
    assert git(opencode_project, "status", "--porcelain") == before


def link_removal(folder: str) -> str:
    """The Unix shell step that removes an old quality-loop tools link, or the text file Windows made of one."""
    return f"if [ -L {folder} ] || [ -f {folder} ]; then git rm -q --cached --ignore-unmatch -- {folder}; rm -f -- {folder}; fi"


def link_removal_powershell(folder: str) -> str:
    return (
        f"$t = Get-Item -Force -LiteralPath {folder} -ErrorAction SilentlyContinue; if ($t -and ($t.LinkType -or -not $t.PSIsContainer)) "
        f"{{ git rm -q --cached --ignore-unmatch -- {folder}; $t.Delete() }}"
    )


OPENCODE_TOOLS_LINK_STEP = link_removal(OPENCODE_QUALITY_LOOP_TOOLS)
OPENCODE_VENDORED_REMOVAL_STEP = f"if [ -d {OPENCODE_QUALITY_LOOP_TOOLS} ] && [ ! -L {OPENCODE_QUALITY_LOOP_TOOLS} ]; then"
AGENTS_QUALITY_LOOP_TOOLS = ".agents/skills/quality-loop/tools"
AGENTS_TOOLS_LINK_STEP = link_removal(AGENTS_QUALITY_LOOP_TOOLS)
AGENTS_VENDORED_REMOVAL_STEP = f"if [ -d {AGENTS_QUALITY_LOOP_TOOLS} ] && [ ! -L {AGENTS_QUALITY_LOOP_TOOLS} ]; then"
AGENTS_SKILL_PULL = "for d in .agents/skills/*/; do"
OLD_TOOLS_REMOVAL_STEP = "if [ -d .metrics/tools ]; then git rm -r -q --ignore-unmatch -- .metrics/tools && rm -rf -- .metrics/tools; fi"


def test_the_readme_gives_the_opencode_layout_the_same_tools_link_removal_as_the_guide():
    # Given the guide's step that removes the quality-loop tools link an earlier copy left in the .opencode layout
    guide = bash_block(OPENCODE_TOOLS_LINK_STEP)

    # When
    readme = fenced_block(README, "bash", OPENCODE_TOOLS_LINK_STEP)

    # Then the README's update shows the same step, in both shells, and the same removal of the vendored tools
    assert readme == guide == OPENCODE_TOOLS_LINK_STEP
    powershell = link_removal_powershell(OPENCODE_QUALITY_LOOP_TOOLS)
    assert fenced_block(README, "powershell", powershell) == fenced_block(GUIDE, "powershell", powershell) == powershell
    vendored = vendored_removal_powershell(OPENCODE_QUALITY_LOOP_TOOLS)
    assert fenced_block(README, "powershell", vendored) == vendored
    assert fenced_block(README, "bash", OPENCODE_VENDORED_REMOVAL_STEP) == bash_block(OPENCODE_VENDORED_REMOVAL_STEP)


@pytest.mark.parametrize("folder", [AGENTS_QUALITY_LOOP_TOOLS, OPENCODE_QUALITY_LOOP_TOOLS])
def test_the_guide_gives_powershell_the_link_removal_of_the_unix_shell(folder):
    powershell = fenced_block(GUIDE, "powershell", link_removal_powershell(folder))

    assert powershell == link_removal_powershell(folder)


@pytest.mark.parametrize("kind", ["tracked", "untracked", "windows-text-file"])
def test_the_opencode_layout_refresh_removes_the_tools_link_an_earlier_copy_left(opencode_project, kind):
    # Given a project of the .opencode layout that holds the quality-loop tools link from an earlier copy
    link = opencode_project / OPENCODE_QUALITY_LOOP_TOOLS
    link.parent.mkdir(parents=True)
    if kind == "windows-text-file":
        link.write_text("../../../.metrics/tools", encoding="utf-8")
    else:
        link.symlink_to("../../../.metrics/tools")
    if kind != "untracked":
        git(opencode_project, "add", "--all")
        git(opencode_project, "commit", "--quiet", "-m", "import with the tools link")

    # When the removal steps and the folder copy run
    run(opencode_project, bash_block(OPENCODE_TOOLS_LINK_STEP))
    run(opencode_project, bash_block(OPENCODE_VENDORED_REMOVAL_STEP))
    run(opencode_project, bash_block(OPENCODE_COPY))

    # Then the link is gone and the skill's tools folder is in its place
    assert not link.is_symlink()
    assert (link / "run").read_text(encoding="utf-8") == "wrapper\n"
    assert (opencode_project / ".opencode" / "skills" / "quality-loop" / "SKILL.md").read_text(encoding="utf-8") == "loop\n"


def test_the_opencode_layout_refresh_replaces_the_vendored_tools_and_keeps_the_rest_of_the_folder(opencode_project):
    # Given a project of the .opencode layout already on the tools folder, with a file upstream since deleted
    run(opencode_project, bash_block(OPENCODE_COPY))
    write(opencode_project, f"{OPENCODE_QUALITY_LOOP_TOOLS}/crapper/gone.py", "deleted upstream\n")
    git(opencode_project, "add", "--all")
    git(opencode_project, "commit", "--quiet", "-m", "import")
    before = git(opencode_project, "status", "--porcelain")

    # When the link step, the vendored removal and the copy run
    run(opencode_project, bash_block(OPENCODE_TOOLS_LINK_STEP))
    run(opencode_project, bash_block(OPENCODE_VENDORED_REMOVAL_STEP))
    run(opencode_project, bash_block(OPENCODE_COPY))

    # Then the deleted file is gone, the real folder was never taken for a link, and the rest came back unchanged
    assert before == ""
    assert not (opencode_project / OPENCODE_QUALITY_LOOP_TOOLS / "crapper" / "gone.py").exists()
    assert (opencode_project / OPENCODE_QUALITY_LOOP_TOOLS / "crapper" / "cli.py").read_text(encoding="utf-8") == "crapper\n"
    assert (opencode_project / OPENCODE_QUALITY_LOOP_TOOLS / "run").read_text(encoding="utf-8") == "wrapper\n"


def test_the_guide_removes_the_tools_link_before_the_skills_are_pulled():
    text = GUIDE.read_text(encoding="utf-8")

    assert bash_block(AGENTS_TOOLS_LINK_STEP) == AGENTS_TOOLS_LINK_STEP
    assert text.index(AGENTS_TOOLS_LINK_STEP) < text.index(AGENTS_SKILL_PULL)
    assert text.index(link_removal_powershell(AGENTS_QUALITY_LOOP_TOOLS)) < text.index("foreach ($d in Get-ChildItem -Directory .agents/skills)")


@pytest.mark.parametrize("kind", ["tracked", "untracked", "windows-text-file"])
def test_the_refresh_removes_the_tools_link_an_earlier_import_left_in_the_skill(opencode_project, kind):
    # Given a project that imported the quality-loop skill with its old tools link
    project = opencode_project
    git(project, "checkout", "--quiet", "agent-standards/master", "--", ".agents/skills/quality-loop/SKILL.md", ".agents/skills/quality-loop/references")
    link = project / AGENTS_QUALITY_LOOP_TOOLS
    if kind == "windows-text-file":
        link.write_text("../../../.metrics/tools", encoding="utf-8")
    else:
        link.symlink_to("../../../.metrics/tools")
    if kind != "untracked":
        git(project, "add", "--all")
        git(project, "commit", "--quiet", "-m", "import with the tools link")

    # When the vendored removal, the link removal and the skill pull run
    run(project, bash_block(AGENTS_VENDORED_REMOVAL_STEP))
    run(project, bash_block(AGENTS_TOOLS_LINK_STEP))
    run(project, bash_block(AGENTS_SKILL_PULL))

    # Then the link is gone, and the skill's tools folder came with the skill
    assert not link.is_symlink()
    assert (link / "run").read_text(encoding="utf-8") == "wrapper\n"
    assert (project / ".agents" / "skills" / "quality-loop" / "SKILL.md").read_text(encoding="utf-8") == "loop\n"


def test_the_refresh_leaves_a_real_tools_folder_to_the_skill_pull_and_drops_a_file_upstream_deleted(opencode_project):
    # Given a project already on the new layout, with a vendored file upstream has since deleted
    project = opencode_project
    git(project, "checkout", "--quiet", "agent-standards/master", "--", ".agents/skills/quality-loop")
    write(project, f"{AGENTS_QUALITY_LOOP_TOOLS}/crapper/gone.py", "deleted upstream\n")
    git(project, "add", "--all")
    git(project, "commit", "--quiet", "-m", "import")

    # When the vendored removal, the link removal and the skill pull run
    for block in (AGENTS_VENDORED_REMOVAL_STEP, AGENTS_TOOLS_LINK_STEP, AGENTS_SKILL_PULL):
        run(project, bash_block(block))

    # Then only the deleted file is gone
    assert not (project / AGENTS_QUALITY_LOOP_TOOLS / "crapper" / "gone.py").exists()
    assert (project / AGENTS_QUALITY_LOOP_TOOLS / "crapper" / "cli.py").read_text(encoding="utf-8") == "crapper\n"
    assert (project / AGENTS_QUALITY_LOOP_TOOLS / "run").read_text(encoding="utf-8") == "wrapper\n"


@pytest.mark.parametrize("layout", ["agents", "opencode"])
def test_the_move_to_the_new_layout_removes_the_old_tools_copy_and_keeps_the_scores(opencode_project, layout):
    # Given a project that an older import gave .metrics/tools, with scores beside it and a tool environment inside it
    project = opencode_project
    write(project, ".metrics/tools/run", "old wrapper\n")
    write(project, ".metrics/crap.edn", "{:entries []}\n")
    git(project, "add", "--all")
    git(project, "commit", "--quiet", "-m", "older import")
    write(project, ".metrics/tools/crapper/.venv/bin/python", "env\n")

    # When the step of the section runs
    guide = GUIDE.read_text(encoding="utf-8")
    section = guide.split("### OpenCode 2.x with everything in .opencode")[layout == "opencode"]
    assert section.count(OLD_TOOLS_REMOVAL_STEP) == 1
    run(project, OLD_TOOLS_REMOVAL_STEP)

    # Then the old copy is gone from the folder and the index, and the scores stay
    assert not (project / ".metrics" / "tools").exists()
    assert git(project, "ls-files", "--", ".metrics/tools") == ""
    assert (project / ".metrics" / "crap.edn").is_file()


def test_the_move_to_the_new_layout_does_nothing_in_a_project_without_the_old_copy(opencode_project):
    before = git(opencode_project, "status", "--porcelain")

    run(opencode_project, OLD_TOOLS_REMOVAL_STEP)

    assert git(opencode_project, "status", "--porcelain") == before


def run_powershell(root: Path, block: str) -> None:
    """Run one pasted PowerShell line. Only its error output counts: a Remove-Item told to stay silent about a path
    already gone leaves the exit status at 1, which a pasted line never shows."""
    result = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-Command", block], cwd=root, capture_output=True, text=True)
    assert not result.stderr, result.stderr


def vendored_removal_powershell(folder: str) -> str:
    return fenced_block(GUIDE, "powershell", f"$t.PSIsContainer -and -not $t.LinkType) {{ git rm -r -q --ignore-unmatch -- {folder}/crapper")


OLD_TOOLS_REMOVAL_POWERSHELL = "if (Test-Path .metrics/tools) { git rm -r -q --ignore-unmatch -- .metrics/tools; Remove-Item -Recurse -Force -LiteralPath .metrics/tools -ErrorAction SilentlyContinue }"


@pytest.mark.skipif(PWSH is None, reason="pwsh is not installed")
@pytest.mark.parametrize("folder", [AGENTS_QUALITY_LOOP_TOOLS, OPENCODE_QUALITY_LOOP_TOOLS])
@pytest.mark.parametrize("kind", ["link", "windows-text-file"])
def test_the_powershell_steps_remove_an_old_tools_link_and_keep_its_target(opencode_project, folder, kind):
    # Given a project whose skill holds the old tools link, or the text file Windows made of it, beside the old copy
    project = opencode_project
    write(project, ".metrics/tools/run", "old wrapper\n")
    link = project / folder
    link.parent.mkdir(parents=True)
    if kind == "link":
        link.symlink_to("../../../.metrics/tools")
    else:
        link.write_text("../../../.metrics/tools", encoding="utf-8")
    git(project, "add", "--all")
    git(project, "commit", "--quiet", "-m", "older import")

    # When the vendored removal and the link removal run in PowerShell
    run_powershell(project, vendored_removal_powershell(folder))
    run_powershell(project, link_removal_powershell(folder))

    # Then the link is gone from the folder and the index, and the folder it pointed at was not touched
    assert not os.path.lexists(link)
    assert git(project, "ls-files", "--", folder) == ""
    assert (project / ".metrics" / "tools" / "run").read_text(encoding="utf-8") == "old wrapper\n"


@pytest.mark.skipif(PWSH is None, reason="pwsh is not installed")
@pytest.mark.parametrize("folder", [AGENTS_QUALITY_LOOP_TOOLS, OPENCODE_QUALITY_LOOP_TOOLS])
def test_the_powershell_steps_leave_a_real_tools_folder_and_drop_only_the_vendored_tools(opencode_project, folder):
    # Given a project already on the new layout
    project = opencode_project
    write(project, f"{folder}/run", "wrapper\n")
    write(project, f"{folder}/crapper/gone.py", "deleted upstream\n")
    git(project, "add", "--all")
    git(project, "commit", "--quiet", "-m", "import")

    # When the link removal and the vendored removal run in PowerShell
    run_powershell(project, link_removal_powershell(folder))
    run_powershell(project, vendored_removal_powershell(folder))

    # Then the folder stays a folder with the wrapper, and only the vendored tool files went
    assert (project / folder / "run").read_text(encoding="utf-8") == "wrapper\n"
    assert not (project / folder / "crapper" / "gone.py").exists()
    assert git(project, "ls-files", "--", f"{folder}/crapper") == ""


@pytest.mark.skipif(PWSH is None, reason="pwsh is not installed")
def test_the_powershell_move_to_the_new_layout_removes_the_old_copy_and_keeps_the_scores(opencode_project):
    project = opencode_project
    write(project, ".metrics/tools/run", "old wrapper\n")
    write(project, ".metrics/crap.edn", "{:entries []}\n")
    git(project, "add", "--all")
    git(project, "commit", "--quiet", "-m", "older import")
    write(project, ".metrics/tools/crapper/.venv/bin/python", "env\n")
    assert GUIDE.read_text(encoding="utf-8").count(OLD_TOOLS_REMOVAL_POWERSHELL) == 2
    assert fenced_block(README, "powershell", OLD_TOOLS_REMOVAL_POWERSHELL) == OLD_TOOLS_REMOVAL_POWERSHELL

    run_powershell(project, OLD_TOOLS_REMOVAL_POWERSHELL)

    assert not (project / ".metrics" / "tools").exists()
    assert git(project, "ls-files", "--", ".metrics/tools") == ""
    assert (project / ".metrics" / "crap.edn").is_file()


@pytest.mark.parametrize("step", [OPENCODE_TOOLS_LINK_STEP, AGENTS_TOOLS_LINK_STEP, OPENCODE_VENDORED_REMOVAL_STEP, AGENTS_VENDORED_REMOVAL_STEP])
def test_the_tools_steps_leave_a_project_without_the_skill_alone(opencode_project, step):
    # Given a project that holds no quality-loop skill
    before = git(opencode_project, "status", "--porcelain")

    # When
    run(opencode_project, bash_block(step))

    # Then nothing changed
    assert git(opencode_project, "status", "--porcelain") == before


README_UNLINK_STEP = "git rm -q --ignore-unmatch -- .opencode/agents"
README_LAYOUT_REMOVAL_STEP = "git rm -r -q --ignore-unmatch -- .agents opencode.json .kilo/agents"
README_LAYOUT_CLEAN_STEP = "git clean -f -d -x -q -- .agents"


def test_the_readme_moves_a_project_of_the_agents_layout_into_opencode(opencode_project):
    # Given a project of the .agents layout, with both agent links, an ignored file and a file of the project
    write(opencode_project, ".agents/agents/pro.md", "agent\n")
    write(opencode_project, ".agents/plugin/hooks.js", "hooks\n")
    write(opencode_project, "opencode.json", "{}\n")
    write(opencode_project, ".gitignore", "/.agents/tasks.widget.json\n")
    (opencode_project / ".opencode").mkdir()
    (opencode_project / ".opencode" / "agents").symlink_to("../.agents/agents")
    (opencode_project / ".kilo").mkdir()
    (opencode_project / ".kilo" / "agents").symlink_to("../.agents/agents")
    git(opencode_project, "add", "--all")
    git(opencode_project, "commit", "--quiet", "-m", "import with the .agents layout")
    write(opencode_project, ".agents/tasks.widget.json", "{}\n")

    # When the README's steps run, the link removed first and the .agents layout last
    run(opencode_project, fenced_block(README, "bash", README_UNLINK_STEP))
    run(opencode_project, bash_block(OPENCODE_COPY))
    run(opencode_project, fenced_block(README, "bash", README_LAYOUT_REMOVAL_STEP))
    run(opencode_project, fenced_block(README, "bash", README_LAYOUT_CLEAN_STEP))

    # Then the agents sit in .opencode as real files, and no .agents folder, root opencode.json or Kilo Code link is left
    agents = opencode_project / ".opencode" / "agents"
    assert not agents.is_symlink() and (agents / "pro.md").read_text(encoding="utf-8") == "agent\n"
    assert not (opencode_project / ".agents").exists()
    assert not (opencode_project / "opencode.json").exists()
    assert not (opencode_project / ".kilo" / "agents").is_symlink()
    assert (opencode_project / "README.md").read_text(encoding="utf-8") == "mine\n"


@pytest.mark.parametrize("step", [README_UNLINK_STEP, README_LAYOUT_REMOVAL_STEP, README_LAYOUT_CLEAN_STEP])
def test_the_readme_s_layout_removal_steps_leave_a_project_without_the_agents_layout_alone(opencode_project, step):
    # Given a project with no .agents layout
    before = git(opencode_project, "status", "--porcelain")

    # When
    run(opencode_project, fenced_block(README, "bash", step))

    # Then nothing changed
    assert git(opencode_project, "status", "--porcelain") == before


REPLY_RULES_STEP = "grep -o '\\.agents/instructions/"
IMPORT_DOCUMENTS = (README, REPO_ROOT / "docs" / "AGENT_TOOLING.md", GUIDE)


def opencode_json_paths() -> list[str]:
    """Every project file this repository's opencode.json names, but AGENTS.md, which each project writes from the template."""
    config = json.loads((REPO_ROOT / "opencode.json").read_text(encoding="utf-8"))
    return [path.removeprefix("./") for path in [*config["instructions"], *config["plugin"]] if path != "AGENTS.md"]


def covered(path: str, pathspec: list[str]) -> bool:
    return any(path == entry or path.startswith(entry.rstrip("/") + "/") for entry in pathspec)


def test_every_import_of_the_opencode_plugin_brings_every_file_opencode_json_names():
    # Given every import and update in the documents that brings the OpenCode and Kilo Code plugin of the .agents layout
    pathspecs = documented_imports(IMPORT_DOCUMENTS)
    bringing_plugin = [(name, pathspec) for name, pathspec in pathspecs if covered(".agents/plugin", pathspec)]

    # When
    missing = [(name, path) for name, pathspec in bringing_plugin for path in opencode_json_paths() if not covered(path, pathspec)]

    # Then each one also brings the reply rules and the plugin that opencode.json names
    assert ".agents/instructions/reply-rules.md" in opencode_json_paths()
    assert len(bringing_plugin) >= 8
    assert missing == []


def test_the_refresh_pulls_the_reply_rules_opencode_json_names_into_a_project_that_lacks_them(opencode_project):
    # Given a project imported without .agents/instructions, whose opencode.json names the reply rules
    write(opencode_project, "opencode.json", '{"instructions": ["AGENTS.md", ".agents/instructions/reply-rules.md"]}\n')

    # When the refresh step runs
    run(opencode_project, bash_block(REPLY_RULES_STEP))

    # Then the reply rules arrive from upstream and nothing else under .agents does
    assert (opencode_project / ".agents" / "instructions" / "reply-rules.md").read_text(encoding="utf-8") == "rules\n"
    assert sorted(path.relative_to(opencode_project).as_posix() for path in (opencode_project / ".agents").rglob("*") if path.is_file()) == [".agents/instructions/reply-rules.md"]


def test_the_reply_rules_step_leaves_a_project_without_opencode_json_alone(opencode_project):
    # Given a project with no opencode.json
    before = git(opencode_project, "status", "--porcelain")

    # When the refresh step runs
    run(opencode_project, bash_block(REPLY_RULES_STEP))

    # Then it brings nothing and changes nothing
    assert not (opencode_project / ".agents").exists()
    assert git(opencode_project, "status", "--porcelain") == before


def test_no_import_names_a_root_mcp_json():
    # Given every import and update a consumer copies
    imports = documented_imports([README, *sorted((REPO_ROOT / "docs").glob("*.md"))])

    # When
    bringing = [(document, paths) for document, paths in imports if ".mcp.json" in paths]

    # Then none names the file upstream no longer ships, which the Copilot CLI would read in place of .github/mcp.json
    assert imports
    assert bringing == []
