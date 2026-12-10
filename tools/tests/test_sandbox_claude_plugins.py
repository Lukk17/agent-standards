"""Tests for sandbox-agent/lib-claude-plugins.sh and the Claude Code step of sandbox-agent/setup-project.sh.

The sandbox gives Claude Code the plugin route docs/AGENT_TOOLING.md step 1
tells a consumer to take: no .claude tree by checkout but the workflows, the
marketplace added and the bundles and the context7 server plugin installed at
project scope, with `all` in
place of `core` and the domains so the suite covers every domain. For the whole
machine it takes the route docs/GLOBAL_SETUP.md gives: the same marketplace and
a few bundles with the user scope, and never a server. The library is
driven here with a real smart HTTP server over a small repository and a
`claude` that only records what it was asked, so nothing is installed and no
session starts.
"""

import json
import re
import shlex
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

from tests.conftest import REPO_ROOT, SUBPROCESS_TIMEOUT_SECONDS

SANDBOX = REPO_ROOT / "sandbox-agent"
LIBRARY = SANDBOX / "lib-claude-plugins.sh"
SETUP = SANDBOX / "setup-project.sh"
CONSUMER_DOCUMENT = REPO_ROOT / "docs" / "AGENT_TOOLING.md"
GLOBAL_DOCUMENT = REPO_ROOT / "docs" / "GLOBAL_SETUP.md"
MARKETPLACE = REPO_ROOT / ".claude-plugin" / "marketplace.json"
USER_SCOPE_INSTALL = re.compile(r"claude plugin install ([\w-]+)@agent-standards --scope user")
DOCUMENTS_A_USER_READS = (
    REPO_ROOT / "README.md",
    REPO_ROOT / "CONTRIBUTING.md",
    REPO_ROOT / "AGENTS.md.example",
    *sorted((REPO_ROOT / "docs").glob("*.md")),
    *sorted((REPO_ROOT / "global").glob("*.md")),
    *sorted((REPO_ROOT / "global").glob("*.example")),
    *sorted((REPO_ROOT / "e2e" / "testing").glob("*.md")),
    REPO_ROOT / "sandbox-agent" / "README.md",
)
BASH = shutil.which("bash")
GIT = shutil.which("git")
JQ = shutil.which("jq")
FAKE_CLAUDE = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$CLAUDE_RECORD"
if [[ "$2" == "marketplace" ]]; then
  settings=.claude
  [[ "$6" == "user" ]] && settings="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
  mkdir -p "$settings"
  printf '{"extraKnownMarketplaces": {"lab": {"source": {"source": "git", "url": "%s"}}}}\\n' "$4" > "$settings/settings.json"
fi
"""

needs_bash = pytest.mark.skipif(BASH is None or GIT is None, reason="bash and git are not installed")


def step_one() -> str:
    """The first import of the consumer document, from its checkout to the end of the setup."""
    text = CONSUMER_DOCUMENT.read_text(encoding="utf-8")

    return text[text.index("git checkout agent-standards/master -- ") : text.index("That is the whole setup.")]


def array(script: Path, name: str) -> list[str]:
    declared = re.search(rf"^readonly {name}=\(([^)]*)\)$", script.read_text(encoding="utf-8"), re.MULTILINE)
    assert declared, name

    return shlex.split(declared.group(1))


def claude_section() -> str:
    """The Claude Code section of the global guide, from its heading to the next agent's."""
    text = GLOBAL_DOCUMENT.read_text(encoding="utf-8")

    return text[text.index("#### Claude Code\n") : text.index("#### Codex\n")]


def plugin_closure(names: list[str]) -> dict[str, str]:
    """Every plugin the named ones install, with its category, read from the committed marketplace."""
    entries = {entry["name"]: entry for entry in json.loads(MARKETPLACE.read_text(encoding="utf-8"))["plugins"]}
    seen: dict[str, str] = {}
    stack = list(names)
    while stack:
        name = stack.pop()
        if name not in seen:
            seen[name] = entries[name]["category"]
            stack.extend(entries[name].get("dependencies", []))

    return seen


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_the_project_setup_checks_out_no_claude_tree_but_the_workflows():
    paths = array(SETUP, "IMPORT_PATHS")

    assert [path for path in paths if path.startswith(".claude")] == [".claude/workflows"]
    assert not [link for link in array(SETUP, "SYMLINKS") if link.startswith(".claude")]


def test_the_project_setup_checks_out_only_paths_the_consumer_document_names():
    pathspec = set(step_one().splitlines()[0].removeprefix("git checkout agent-standards/master -- ").split())

    assert set(array(SETUP, "IMPORT_PATHS")) <= pathspec


def test_the_project_setup_installs_the_consumer_document_s_bundles_with_all_in_place_of_core_and_the_domains():
    documented = re.findall(r"^claude plugin install ([\w-]+)@agent-standards --scope project$", step_one(), re.MULTILINE)
    categories = plugin_closure(documented)
    installed = array(LIBRARY, "CLAUDE_PROJECT_PLUGINS")

    assert "development" in {categories[name] for name in documented}
    assert installed == ["all", *[name for name in documented if categories[name] != "development"]]
    assert set(categories) <= set(plugin_closure(installed))
    assert "claude plugin marketplace add Lukk17/agent-standards --scope project" in step_one()


@needs_bash
def test_the_library_serves_the_import_branch_and_installs_every_bundle_at_project_scope(tmp_path):
    # Given a repository with one commit on master and the real smart HTTP server among its tools
    upstream, project, tools, record = tmp_path / "upstream", tmp_path / "project", tmp_path / "bin", tmp_path / "record"
    (upstream / "tools").mkdir(parents=True)
    shutil.copyfile(REPO_ROOT / "tools" / "git_http.py", upstream / "tools" / "git_http.py")
    identity = ["-c", "user.name=lab", "-c", "user.email=lab@example.invalid"]
    subprocess.run([GIT, "init", "--quiet", "--initial-branch=master", str(upstream)], check=True)
    subprocess.run([GIT, "-C", str(upstream), "add", "--all"], check=True)
    subprocess.run([GIT, "-C", str(upstream), *identity, "commit", "--quiet", "-m", "served"], check=True)
    project.mkdir()
    tools.mkdir()
    (tools / "claude").write_text(FAKE_CLAUDE, encoding="utf-8")
    (tools / "claude").chmod(0o755)
    port = free_port()
    script = (
        f"source '{LIBRARY.as_posix()}'; trap claude_market_stop EXIT; "
        f"claude_market_start '{upstream.as_posix()}' && git ls-remote \"$CLAUDE_MARKET_URL\" && "
        f"claude_plugins_install '{project.as_posix()}' && claude_market_stop && "
        f"if (exec 3<>/dev/tcp/127.0.0.1/{port}) 2>/dev/null; then echo still-serving; else echo stopped; fi"
    )

    # When the library serves it, installs into a project and stops
    result = subprocess.run(
        [BASH, "-c", script],
        capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_SECONDS,
        env={"PATH": f"{tools}:{Path(BASH).parent}:{Path(GIT).parent}:{Path(shutil.which('python3')).parent}:/usr/bin:/bin",
             "HOME": str(tmp_path), "SANDBOX_CLAUDE_MARKET_PORT": str(port), "CLAUDE_RECORD": str(record), "TMPDIR": str(tmp_path)},
    )

    # Then the branch was readable over HTTP, the four commands ran in order at project scope, and the port is closed again
    assert result.returncode == 0, result.stderr
    url = f"http://127.0.0.1:{port}/marketplace.git"
    assert "refs/heads/master" in result.stdout and result.stdout.splitlines()[-1] == "stopped"
    assert record.read_text(encoding="utf-8").splitlines() == [
        f"plugin marketplace add {url} --scope project",
        "plugin install all@lab --scope project",
        "plugin install hooks-all@lab --scope project",
        "plugin install mcp-context7@lab --scope project",
    ]
    assert json.loads((project / ".claude" / "settings.json").read_text(encoding="utf-8"))["extraKnownMarketplaces"]["lab"]["source"]["url"] == url


FAKE_CLAUDE_READING_SETTINGS = """#!/usr/bin/env bash
printf '%s | %s\\n' "$*" "$(jq -c '.extraKnownMarketplaces' .claude/settings.json)" >> "$CLAUDE_RECORD"
"""


@pytest.mark.skipif(BASH is None or JQ is None, reason="bash and jq are not installed")
def test_the_library_installs_each_plugin_a_clone_s_own_settings_switch_on_from_the_served_marketplace(tmp_path):
    # Given a clone whose settings name the marketplace on GitHub and switch two plugins on and one off
    project, tools, record = tmp_path / "project", tmp_path / "bin", tmp_path / "record"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "settings.json").write_text(json.dumps({
        "enabledPlugins": {"hook-gate@lab": True, "hook-off@lab": False, "mcp-docs@lab": True},
        "extraKnownMarketplaces": {"lab": {"source": {"source": "github", "repo": "owner/lab"}}},
    }), encoding="utf-8")
    tools.mkdir()
    (tools / "claude").write_text(FAKE_CLAUDE_READING_SETTINGS, encoding="utf-8")
    (tools / "claude").chmod(0o755)
    port = free_port()

    # When the library installs what the settings switch on
    result = subprocess.run(
        [BASH, "-c", f"source '{LIBRARY.as_posix()}'; claude_plugins_install_enabled '{project.as_posix()}'"],
        capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_SECONDS,
        env={"PATH": f"{tools}:{Path(BASH).parent}:{Path(JQ).parent}:/usr/bin:/bin", "HOME": str(tmp_path),
             "SANDBOX_CLAUDE_MARKET_PORT": str(port), "CLAUDE_RECORD": str(record)},
    )

    # Then the entry points at the served marketplace before the first command, and each switched-on plugin is installed at project scope
    assert result.returncode == 0, result.stderr
    url = f"http://127.0.0.1:{port}/marketplace.git"
    served = json.dumps({"lab": {"source": {"source": "git", "url": url}}}, separators=(",", ":"))
    assert record.read_text(encoding="utf-8").splitlines() == [
        f"plugin marketplace add {url} --scope project | {served}",
        f"plugin install hook-gate@lab --scope project | {served}",
        f"plugin install mcp-docs@lab --scope project | {served}",
    ]


@needs_bash
def test_the_library_refuses_a_repository_with_no_import_branch(tmp_path):
    upstream = tmp_path / "upstream"
    subprocess.run([GIT, "init", "--quiet", "--initial-branch=feature", str(upstream)], check=True)

    result = subprocess.run(
        [BASH, "-c", f"source '{LIBRARY.as_posix()}'; claude_market_start '{upstream.as_posix()}'; echo \"status=$? pid=${{CLAUDE_MARKET_PID:-none}}\""],
        capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_SECONDS,
    )

    assert result.stdout.strip() == "status=1 pid=none"


def test_the_global_setup_installs_the_bundles_the_global_guide_installs_with_the_user_scope():
    documented = list(dict.fromkeys(USER_SCOPE_INSTALL.findall(claude_section())))
    single_items = {"skill", "agent", "hook", "mcp"}
    bundles = [name for name in documented if plugin_closure([name])[name] not in single_items]

    assert bundles
    assert array(LIBRARY, "CLAUDE_USER_PLUGINS") == bundles
    assert "claude plugin marketplace add Lukk17/agent-standards --scope user" in claude_section()


def test_the_bundles_the_sandbox_installs_with_the_user_scope_carry_no_server():
    closure = plugin_closure(array(LIBRARY, "CLAUDE_USER_PLUGINS"))

    assert "core" in closure
    assert [name for name, category in closure.items() if category == "mcp" or name.startswith("mcp-")] == []


@pytest.mark.parametrize("document", DOCUMENTS_A_USER_READS, ids=lambda path: path.relative_to(REPO_ROOT).as_posix())
def test_no_document_installs_a_server_or_every_skill_with_the_user_scope(document):
    installed = USER_SCOPE_INSTALL.findall(document.read_text(encoding="utf-8"))
    closure = plugin_closure(installed)

    assert [name for name in closure if name.startswith("mcp-")] == []
    assert "all" not in closure


@needs_bash
def test_the_library_installs_every_user_bundle_with_the_user_scope_and_writes_nothing_into_the_start_folder(tmp_path):
    # Given a served repository, a home with no Claude Code settings, and an empty start folder
    upstream, start, tools, record = tmp_path / "upstream", tmp_path / "start", tmp_path / "bin", tmp_path / "record"
    (upstream / "tools").mkdir(parents=True)
    shutil.copyfile(REPO_ROOT / "tools" / "git_http.py", upstream / "tools" / "git_http.py")
    identity = ["-c", "user.name=lab", "-c", "user.email=lab@example.invalid"]
    subprocess.run([GIT, "init", "--quiet", "--initial-branch=master", str(upstream)], check=True)
    subprocess.run([GIT, "-C", str(upstream), "add", "--all"], check=True)
    subprocess.run([GIT, "-C", str(upstream), *identity, "commit", "--quiet", "-m", "served"], check=True)
    start.mkdir()
    tools.mkdir()
    (tools / "claude").write_text(FAKE_CLAUDE, encoding="utf-8")
    (tools / "claude").chmod(0o755)
    port = free_port()
    script = (
        f"source '{LIBRARY.as_posix()}'; trap claude_market_stop EXIT; "
        f"claude_market_start '{upstream.as_posix()}' && claude_plugins_install_user '{start.as_posix()}'"
    )

    # When the library installs for the user
    result = subprocess.run(
        [BASH, "-c", script],
        capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_SECONDS,
        env={"PATH": f"{tools}:{Path(BASH).parent}:{Path(GIT).parent}:{Path(shutil.which('python3')).parent}:/usr/bin:/bin",
             "HOME": str(tmp_path), "SANDBOX_CLAUDE_MARKET_PORT": str(port), "CLAUDE_RECORD": str(record), "TMPDIR": str(tmp_path)},
    )

    # Then every command carried the user scope, in the order the guide gives, and the start folder stayed empty
    assert result.returncode == 0, result.stderr
    url = f"http://127.0.0.1:{port}/marketplace.git"
    assert record.read_text(encoding="utf-8").splitlines() == [
        f"plugin marketplace add {url} --scope user",
        *[f"plugin install {bundle}@lab --scope user" for bundle in array(LIBRARY, "CLAUDE_USER_PLUGINS")],
    ]
    assert list(start.iterdir()) == []
    assert json.loads((tmp_path / ".claude" / "settings.json").read_text(encoding="utf-8"))["extraKnownMarketplaces"]["lab"]["source"]["url"] == url


def listing_ids(tmp_path: Path, function: str, plugins: list[dict]) -> list[str]:
    """What a listing helper of the library prints for a `claude plugin list --json` listing."""
    listing = tmp_path / "list.json"
    listing.write_text(json.dumps(plugins), encoding="utf-8")
    result = subprocess.run(
        [BASH, "-c", f"source '{LIBRARY.as_posix()}'; {function} '{listing.as_posix()}'"],
        capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_SECONDS,
    )
    assert result.returncode == 0, result.stderr

    return result.stdout.splitlines()


NULL_ID_LISTING = [
    {"id": None, "version": "unknown", "scope": "user", "enabled": True},
    {"id": "cc-plugin-privacy@builtin", "version": "unknown", "scope": "user", "enabled": True},
    {"id": "core@agent-standards", "version": "1.0.0", "scope": "user", "enabled": True},
]


@pytest.mark.skipif(BASH is None or JQ is None, reason="bash and jq are not installed")
def test_the_user_plugin_listing_goes_on_past_a_plugin_with_no_id_and_shows_it(tmp_path):
    # Given a listing whose first plugin has a null id
    listing = NULL_ID_LISTING

    # When
    ids = listing_ids(tmp_path, "claude_user_plugin_ids", listing)

    # Then the plugins after it are still listed, and it shows as null so a check still sees it
    assert ids == ["core@agent-standards", "null"]


@pytest.mark.skipif(BASH is None or JQ is None, reason="bash and jq are not installed")
def test_the_builtin_plugin_listing_names_only_claude_code_s_own_plugins(tmp_path):
    # Given the same listing, with one builtin plugin
    listing = NULL_ID_LISTING

    # When
    ids = listing_ids(tmp_path, "claude_builtin_plugin_ids", listing)

    # Then only that plugin is named
    assert ids == ["cc-plugin-privacy@builtin"]


@pytest.mark.skipif(BASH is None or JQ is None, reason="bash and jq are not installed")
def test_the_user_plugin_listing_leaves_out_claude_code_s_builtin_plugins_and_nothing_else(tmp_path):
    # Given a listing in the shape Claude Code 2.1.332 prints, its builtin plugins enabled with the user scope
    listing = [
        {"id": "cc-plugin-agents-md@builtin", "version": "unknown", "scope": "user", "enabled": True, "hasUserConfig": True},
        {"id": "cc-plugin-privacy@builtin", "version": "unknown", "scope": "user", "enabled": True},
        {"id": "core@agent-standards", "version": "1.0.0", "scope": "user", "enabled": True},
        {"id": "builtin-notes@other", "version": "1.0.0", "scope": "user", "enabled": True},
        {"id": "off@agent-standards", "version": "1.0.0", "scope": "user", "enabled": False},
        {"id": "local@agent-standards", "version": "1.0.0", "scope": "project", "enabled": True},
    ]

    # When
    ids = listing_ids(tmp_path, "claude_user_plugin_ids", listing)

    # Then the builtin marketplace is gone and every other enabled user plugin stays, an unexpected one included
    assert ids == ["builtin-notes@other", "core@agent-standards"]
