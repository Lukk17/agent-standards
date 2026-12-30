"""Runs the POSIX update commands of docs/AGENTS-UPDATE.md against a throwaway project.

The guide is the only way a project imported with git takes an upstream
change, so the steps that move or rename upstream paths are run here for real:
a fake upstream with the current layout, a project imported from an older
one, and the guide's own fenced bash blocks, picked by a phrase each holds.
The PowerShell blocks mirror them line for line and are not run here, because
pwsh is not on every machine the suite runs on.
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
    ".metrics/tools/run": "wrapper\n",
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
    ]
    assert not os.path.lexists(opencode_project / OPENCODE_QUALITY_LOOP_TOOLS)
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


OPENCODE_TOOLS_LINK_REMOVAL_STEP = f"git rm -q --ignore-unmatch -- {OPENCODE_QUALITY_LOOP_TOOLS}"
OPENCODE_TOOLS_LINK_CLEAN_STEP = f"git clean -f -d -x -q -- {OPENCODE_QUALITY_LOOP_TOOLS}"
OPENCODE_TOOLS_LINK_STEPS = (OPENCODE_TOOLS_LINK_REMOVAL_STEP, OPENCODE_TOOLS_LINK_CLEAN_STEP)


@pytest.mark.parametrize("step", OPENCODE_TOOLS_LINK_STEPS)
def test_the_readme_gives_the_opencode_layout_the_same_tools_link_removal_as_the_guide(step):
    # Given the guide's step that removes the quality-loop tools link an earlier copy left in the .opencode layout
    guide = bash_block(step)

    # When
    readme = fenced_block(README, "bash", step)

    # Then the README's update shows the same step, one command for both shells
    assert readme == guide == step


@pytest.mark.parametrize("tracked", [True, False], ids=["tracked", "untracked"])
def test_the_opencode_layout_refresh_removes_the_tools_link_an_earlier_copy_left(opencode_project, tracked):
    # Given a project of the .opencode layout that holds the quality-loop tools link from an earlier copy
    link = opencode_project / OPENCODE_QUALITY_LOOP_TOOLS
    link.parent.mkdir(parents=True)
    link.symlink_to("../../../.metrics/tools")
    if tracked:
        git(opencode_project, "add", "--all")
        git(opencode_project, "commit", "--quiet", "-m", "import with the tools link")

    # When the removal steps and the folder copy run
    for step in OPENCODE_TOOLS_LINK_STEPS:
        run(opencode_project, bash_block(step))
    run(opencode_project, bash_block(OPENCODE_COPY))

    # Then the link is gone from the folder and the index, and the skill's own files are in place
    assert not os.path.lexists(link)
    assert git(opencode_project, "ls-files", "--", OPENCODE_QUALITY_LOOP_TOOLS) == ""
    assert (opencode_project / ".opencode" / "skills" / "quality-loop" / "SKILL.md").read_text(encoding="utf-8") == "loop\n"


AGENTS_QUALITY_LOOP_TOOLS = ".agents/skills/quality-loop/tools"
AGENTS_TOOLS_LINK_STEPS = (
    f"git rm -q --ignore-unmatch -- {AGENTS_QUALITY_LOOP_TOOLS}",
    f"git clean -f -d -x -q -- {AGENTS_QUALITY_LOOP_TOOLS}",
)
AGENTS_SKILL_PULL = "for d in .agents/skills/*/; do"


@pytest.mark.parametrize("step", AGENTS_TOOLS_LINK_STEPS)
def test_the_guide_gives_both_shells_the_same_tools_link_removal(step):
    # Given the Unix shell step
    unix = bash_block(step)

    # When
    powershell = fenced_block(GUIDE, "powershell", step)

    # Then PowerShell runs the same command, and it comes before the skills are pulled
    assert unix == powershell == step
    text = GUIDE.read_text(encoding="utf-8")
    assert text.index(step) < text.index(AGENTS_SKILL_PULL)


@pytest.mark.parametrize("tracked", [True, False], ids=["tracked", "untracked"])
def test_the_refresh_removes_the_tools_link_an_earlier_import_left_in_the_skill(opencode_project, tracked):
    # Given a project that imported the quality-loop skill with its old tools link
    project = opencode_project
    git(project, "checkout", "--quiet", "agent-standards/master", "--", ".agents/skills/quality-loop")
    link = project / AGENTS_QUALITY_LOOP_TOOLS
    link.symlink_to("../../../.metrics/tools")
    if tracked:
        git(project, "add", "--all")
        git(project, "commit", "--quiet", "-m", "import with the tools link")

    # When the removal steps and the skill pull run
    for step in AGENTS_TOOLS_LINK_STEPS:
        run(project, bash_block(step))
    run(project, bash_block(AGENTS_SKILL_PULL))

    # Then the link is gone from the folder and the index, and the skill's own files are in place
    assert not os.path.lexists(link)
    assert git(project, "ls-files", "--", AGENTS_QUALITY_LOOP_TOOLS) == ""
    assert (project / ".agents" / "skills" / "quality-loop" / "SKILL.md").read_text(encoding="utf-8") == "loop\n"


@pytest.mark.parametrize("step", OPENCODE_TOOLS_LINK_STEPS)
def test_the_opencode_layout_tools_link_removal_leaves_a_project_without_the_link_alone(opencode_project, step):
    # Given a project that holds no quality-loop tools link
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
