"""Tests for tools/gen_subagents.py.

The generator is installed as a top-level module (`py-modules` in
tools/pyproject.toml), so it imports normally rather than through the
importlib dance the hyphenated scripts need.

Validation failures are `sys.exit(message)` calls, so they surface as a
`SystemExit` whose `code` is the message string. The emitters are pure
functions over a frontmatter dict, so each one is exercised directly on a
fixture rather than through the filesystem.
"""

import importlib.util
import json
import re
import tomllib

import pytest
import yaml

import gen_subagents as gen
from tests.conftest import GATE_RULES


def _load_gate():
    """The preflight gate in-process, so the native map can be held against Rule E itself."""
    spec = importlib.util.spec_from_file_location("preflight_gate_for_gen_subagents", GATE_RULES)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    return module


GATE = _load_gate()

SKILLS = {"coding-standards", "python-patterns", "markdown-writer"}

BODY = "You do one thing.\n\n### Done when\n\nIt is done.\n"

WRITER = {
    "name": "fixture-writer",
    "description": "Use when a fixture needs writing.",
    "level": 3,
    "tools": ["read", "write", "edit", "grep", "glob", "bash"],
    "skills": ["coding-standards", "python-patterns"],
}

TRICKY = {
    "name": "fixture-tricky",
    "description": 'Use when auditing a "live" system. Read-only: produces a report, applies no fix.',
    "level": 2,
    "tools": ["read", "grep", "glob"],
    "skills": ["markdown-writer"],
}

FRONT_MATTER = re.compile(r"^---\n(.*?)\n---\n", re.S)

READER = {
    "name": "fixture-reader",
    "description": "Use when a fixture needs reading only.",
    "level": 1,
    "tools": ["read", "grep", "glob"],
    "skills": ["markdown-writer"],
}


def front_matter(rendered):
    """The parsed front matter of a rendered markdown agent file."""
    match = FRONT_MATTER.match(rendered)

    assert match, f"no front matter block in:\n{rendered}"

    return yaml.safe_load(match.group(1))


def write_agent(directory, name, frontmatter, body=BODY):
    path = directory / f"{name}.md"
    path.write_text(f"---\n{frontmatter}\n---\n\n{body}", encoding="utf-8")

    return path


def test_parse_accepts_a_skill_that_has_a_folder(tmp_path):
    path = write_agent(
        tmp_path,
        "ok",
        "name: ok\nlevel: 3\ndescription: Use when fine.\nskills:\n  - coding-standards",
    )

    frontmatter, body = gen.parse(path, SKILLS)

    assert frontmatter["skills"] == ["coding-standards"]
    assert body.startswith("You do one thing.")


def test_parse_rejects_a_skill_with_no_folder(tmp_path):
    path = write_agent(
        tmp_path,
        "dangling",
        "name: dangling\nlevel: 3\ndescription: Use when broken.\n"
        "skills:\n  - coding-standards\n  - flutter-accessibility\n  - nextjs-best-practices",
    )

    with pytest.raises(SystemExit) as exc:
        gen.parse(path, SKILLS)

    message = str(exc.value)
    assert "dangling.md" in message
    assert "flutter-accessibility" in message
    assert "nextjs-best-practices" in message
    assert "coding-standards" not in message


def test_parse_rejects_a_scalar_skills_value(tmp_path):
    # Given a skills key written as one name rather than a list, which would
    # otherwise iterate as characters and report every letter as dangling
    path = write_agent(
        tmp_path,
        "scalar",
        "name: scalar\nlevel: 3\ndescription: Use when broken.\nskills: coding-standards",
    )

    # When
    with pytest.raises(SystemExit) as exc:
        gen.parse(path, SKILLS)

    # Then the message names the file and the shape it wanted
    message = str(exc.value)

    assert "scalar.md" in message
    assert "must be a list" in message


def test_parse_accepts_a_missing_skills_key(tmp_path):
    path = write_agent(tmp_path, "none", "name: none\nlevel: 3\ndescription: Use when fine.")

    frontmatter, _body = gen.parse(path, SKILLS)

    assert "skills" not in frontmatter


def test_parse_rejects_an_unknown_tool(tmp_path):
    path = write_agent(
        tmp_path, "bad-tool", "name: bad-tool\nlevel: 3\ndescription: Use when broken.\ntools: [read, telepathy]"
    )

    with pytest.raises(SystemExit) as exc:
        gen.parse(path, SKILLS)

    assert "telepathy" in str(exc.value)


@pytest.mark.parametrize("model", ["inherit", "opus", "sonnet", "gpt-9"])
def test_parse_rejects_any_model_key(tmp_path, model):
    # Given a canonical agent that pins a model, even the one that means the session model
    path = write_agent(tmp_path, "pinned", f"name: pinned\nlevel: 3\ndescription: Use when pinned.\nmodel: {model}")

    # When
    with pytest.raises(SystemExit) as exc:
        gen.parse(path, SKILLS)

    # Then the message names the file and says why no model is allowed
    message = str(exc.value)

    assert "pinned.md" in message
    assert "remove the 'model' key" in message
    assert "session model" in message


def test_parse_accepts_websearch_as_a_tool(tmp_path):
    path = write_agent(
        tmp_path, "searcher", "name: searcher\nlevel: 3\ndescription: Use when researching.\ntools: [read, webfetch, websearch]"
    )

    frontmatter, _ = gen.parse(path, SKILLS)

    assert gen.CLAUDE_TOOLS["websearch"] == "WebSearch"
    assert gen.emit_claude(frontmatter, BODY).splitlines()[3] == "tools: Read, WebFetch, WebSearch"


def test_generating_two_agents_with_the_same_name_fails(tmp_path, monkeypatch):
    src = tmp_path / "subagents"
    src.mkdir()
    skills = tmp_path / "skills"
    (skills / "coding-standards").mkdir(parents=True)
    write_agent(src, "first", "name: clash\nlevel: 3\ndescription: Use when first.")
    write_agent(src, "second", "name: clash\nlevel: 3\ndescription: Use when second.")

    monkeypatch.setattr(gen, "SRC", src)
    monkeypatch.setattr(gen, "SKILLS", skills)
    monkeypatch.setattr(gen, "SYMLINKS", {})
    monkeypatch.setattr(gen, "TARGETS", {"claude": (tmp_path / "out", ".md")})
    monkeypatch.setattr(gen.sys, "argv", ["gen_subagents.py"])

    with pytest.raises(SystemExit) as exc:
        gen.main()

    assert "duplicate agent name: clash" in str(exc.value)


def test_claude_emits_name_tools_and_skills():
    rendered = gen.emit_claude(WRITER, BODY)
    head = rendered.split("---\n")[1].splitlines()

    assert head[0] == "name: fixture-writer"
    assert head[1] == 'description: "Use when a fixture needs writing. Level 3 of 4."'
    assert head[2] == "tools: Read, Write, Edit, Grep, Glob, Bash"
    assert head[3] == "effort: high"
    assert head[4:] == ["skills:", "  - coding-standards", "  - python-patterns"]
    assert "permissionMode" not in rendered


def test_opencode_emits_no_model_and_a_tool_map():
    rendered = gen.emit_opencode(WRITER, BODY)
    head = rendered.split("---\n")[1].splitlines()

    assert head[0] == 'description: "Use when a fixture needs writing. Level 3 of 4."'
    assert head[1] == "mode: subagent"
    assert head[2:5] == ["permission:", "  webfetch: deny", "  websearch: deny"]
    assert head[5] == "tools:"
    assert head[6:] == [f"  {tool}: true" for tool in WRITER["tools"]]


def test_opencode_no_longer_emits_a_permissions_block():
    researcher = {**WRITER, "tools": [*WRITER["tools"], "webfetch", "websearch"]}
    rendered = gen.emit_opencode({**researcher, "permissions": {"edit": "deny"}}, BODY)

    assert "permissions" not in rendered
    assert "deny" not in rendered


def test_codex_emits_a_toml_document_with_the_body_inline():
    parsed = tomllib.loads(gen.emit_codex(WRITER, BODY))

    assert parsed["name"] == "fixture-writer"
    assert parsed["description"] == "Use when a fixture needs writing. Level 3 of 4."
    assert parsed["developer_instructions"].startswith("You do one thing.")
    assert "- `coding-standards`" in parsed["developer_instructions"]


def test_copilot_emits_its_own_tool_names():
    rendered = gen.emit_copilot(WRITER, BODY)
    head = rendered.split("---\n")[1].splitlines()

    assert head[0] == "name: fixture-writer"
    assert head[1] == 'description: "Use when a fixture needs writing. Level 3 of 4."'
    assert head[2] == 'tools: ["read", "create", "apply_patch", "edit", "search", "bash", "powershell"]'


def test_a_copilot_writing_agent_can_write_on_a_model_that_edits_with_apply_patch():
    """Copilot hands a GPT model apply_patch as its only file tool, and neither create nor edit grants it.

    In live run 36168529868 the docs-architect subagent, declared with create and edit, reached
    gpt-6-luna with only view and bash, under a system prompt telling it not to write files.
    """
    generated = (gen.TARGETS["copilot"][0] / "docs-architect.agent.md").read_text(encoding="utf-8")

    assert "apply_patch" in front_matter(generated)["tools"]


def test_copilot_drops_a_tool_it_has_no_mapping_for():
    assert gen.copilot_tools(["read", "task"]) == ["read"]


def test_copilot_maps_webfetch_and_websearch_onto_its_single_web_tool():
    """Copilot documents one `web` alias covering both WebSearch and WebFetch."""
    assert gen.copilot_tools(["read", "webfetch", "websearch"]) == ["read", "web"]


def test_a_copilot_research_agent_renders_with_the_web_tool():
    researcher = dict(WRITER, tools=["read", "grep", "webfetch", "websearch"])

    assert front_matter(gen.emit_copilot(researcher, BODY))["tools"] == ["read", "search", "web"]


def test_the_generated_copilot_research_agent_carries_the_web_tool():
    generated = (gen.TARGETS["copilot"][0] / "agent-engineer.agent.md").read_text(encoding="utf-8")

    assert "web" in front_matter(generated)["tools"]


def test_claude_renders_task_as_the_agent_spawning_tool():
    """Claude Code renamed Task to Agent and keeps Task only as an alias."""
    orchestrator = dict(WRITER, tools=["read", "task"])

    assert front_matter(gen.emit_claude(orchestrator, BODY))["tools"] == "Read, Agent"


def test_copilot_emits_an_empty_list_when_every_tool_maps_to_nothing():
    """No key at all is how Copilot is told to grant everything.

    An agent whose whole canonical list has no Copilot name would otherwise be
    handed the full tool set, which is the opposite of what it declared.
    """
    researcher = dict(WRITER, tools=["task"])

    front_matter = gen.emit_copilot(researcher, BODY).split("---\n")[1]

    assert "tools: []" in front_matter


def test_copilot_omits_the_tool_key_when_the_agent_declares_none():
    inheritor = {key: value for key, value in WRITER.items() if key != "tools"}

    front_matter = gen.emit_copilot(inheritor, BODY).split("---\n")[1]

    assert "tools:" not in front_matter


@pytest.mark.parametrize(
    "emitter",
    [gen.emit_claude, gen.emit_opencode, gen.emit_copilot],
    ids=["claude", "opencode", "copilot"],
)
def test_a_description_holding_a_colon_and_a_quote_stays_valid_yaml(emitter):
    """A colon followed by a space ends the key unless the value is quoted.

    GitHub Copilot skips an agent whose front matter a strict parser rejects,
    so every markdown emitter writes the description as a quoted scalar.
    """
    parsed = front_matter(emitter(TRICKY, BODY))

    assert parsed["description"] == TRICKY["description"] + " Level 2 of 4."


def generated_header(tool, rendered):
    """The parsed header of one generated agent file: TOML for Codex, front matter elsewhere."""
    return tomllib.loads(rendered) if tool == "codex" else front_matter(rendered)


@pytest.mark.parametrize("tool", ["claude", "agents", "codex", "copilot"])
def test_every_generated_agent_parses_and_keeps_its_description_with_its_level(tool):
    sources = sorted(gen.SRC.glob("*.md"))

    assert sources, f"no canonical agents under {gen.SRC}"

    for source in sources:
        canonical = front_matter(source.read_text(encoding="utf-8"))
        generated = gen.target_path(tool, canonical["name"])

        assert generated.is_file(), f"{generated} was never generated"

        description = generated_header(tool, generated.read_text(encoding="utf-8"))["description"]

        assert description == f"{canonical['description'].strip()} Level {canonical['level']} of 4.", canonical["name"]
        assert DESCRIPTION_LIMITS[0] <= len(description) <= DESCRIPTION_LIMITS[1], (canonical["name"], len(description))


@pytest.mark.parametrize(
    ("emitter", "forbidden"),
    [
        (gen.emit_claude, ("Write", "Edit", "Bash")),
        (gen.emit_opencode, ("write: true", "edit: true", "bash: true")),
        (gen.emit_copilot, ("create", "apply_patch", "edit", "bash", "powershell")),
    ],
    ids=["claude", "opencode", "copilot"],
)
def test_a_read_only_agent_gets_no_write_tool(emitter, forbidden):
    front_matter = emitter(READER, BODY).split("---\n")[1]

    for name in forbidden:
        assert name not in front_matter


def test_a_read_only_agent_is_denied_edit_and_bash_on_opencode():
    """OpenCode and Kilo Code treat `tools` as overrides, so only a permission denial makes it read-only."""
    parsed = front_matter(gen.emit_opencode(READER, BODY))

    assert {key: parsed["permission"][key] for key in ("edit", "bash", "task")} == {"edit": "deny", "bash": "deny", "task": "deny"}
    assert all(parsed["permission"][tool] == "deny" for tool in gen.OPENCODE_READ_ONLY_TOOL_DENIES)
    assert parsed["tools"] == {"read": True, "grep": True, "glob": True}


def test_an_agent_with_bash_but_no_file_tool_is_denied_only_edit_and_the_web_on_opencode():
    runner = dict(READER, tools=["read", "grep", "glob", "bash"])

    assert front_matter(gen.emit_opencode(runner, BODY))["permission"] == {"edit": "deny", "webfetch": "deny", "websearch": "deny"}


def test_an_agent_with_write_alone_keeps_edit_on_opencode():
    drafter = dict(READER, tools=["read", "write", "grep", "glob"])

    assert front_matter(gen.emit_opencode(drafter, BODY))["permission"] == {"bash": "deny", "webfetch": "deny", "websearch": "deny"}


def test_a_writing_agent_is_denied_only_the_web_on_opencode():
    assert front_matter(gen.emit_opencode(WRITER, BODY))["permission"] == {"webfetch": "deny", "websearch": "deny"}


def test_an_agent_declaring_no_tools_gets_no_permission_block_on_opencode():
    inheritor = {key: value for key, value in WRITER.items() if key != "tools"}

    assert "permission" not in front_matter(gen.emit_opencode(inheritor, BODY))


def test_every_generated_read_only_opencode_agent_denies_edit():
    for source in sorted(gen.SRC.glob("*.md")):
        canonical = front_matter(source.read_text(encoding="utf-8"))

        if set(canonical.get("tools") or []) != gen.READ_ONLY_TOOLS:
            continue

        generated = front_matter((gen.TARGETS["agents"][0] / f"{canonical['name']}.md").read_text(encoding="utf-8"))

        assert generated["permission"]["edit"] == "deny", canonical["name"]
        assert generated["permission"]["bash"] == "deny", canonical["name"]


def test_read_only_agent_gets_plan_permission_mode_on_claude():
    assert "permissionMode: plan" in gen.emit_claude(READER, BODY)
    assert gen.CLAUDE_READ_ONLY_PERMISSION_MODE == "plan"


def test_a_writing_agent_gets_no_permission_mode_on_claude():
    assert "permissionMode" not in gen.emit_claude(WRITER, BODY)


# "To reduce a custom agent's capabilities, set supported feature keys to
# `false`: `features.shell_tool`, ..." (https://developers.openai.com/codex/subagents,
# "Custom agent file schema"). Codex has no key for apply_patch or web search.
@pytest.mark.parametrize("fixture", [READER, dict(WRITER, tools=["read", "write", "edit", "grep", "glob"])], ids=["reader", "drafter"])
def test_codex_switches_the_shell_off_for_an_agent_without_bash(fixture):
    parsed = tomllib.loads(gen.emit_codex(fixture, BODY))

    assert parsed["features"] == {"shell_tool": False}
    assert set(parsed) == {"name", "description", "features", "developer_instructions"}


def test_codex_keeps_the_shell_for_an_agent_with_bash_or_with_no_tool_list():
    inheritor = {key: value for key, value in WRITER.items() if key != "tools"}

    for fixture in (WRITER, REVIEWER, inheritor):
        assert "features" not in tomllib.loads(gen.emit_codex(fixture, BODY)), fixture["name"]


@pytest.mark.parametrize("target", ["claude", "agents", "codex", "copilot"])
def test_an_agent_with_only_read_tools_gets_an_empty_read_only_section(target):
    """Rule E reads a heading with no items as read-only with no command allowed."""
    rendered = gen.render(target, READER, BODY)

    assert GATE._read_only_patterns(rendered) == []
    assert "has no shell" in rendered


def test_every_generated_agent_listing_only_read_tools_is_read_only_in_every_tree():
    for source in sorted(gen.SRC.glob("*.md")):
        canonical = front_matter(source.read_text(encoding="utf-8"))

        if not canonical.get("tools") or not set(canonical["tools"]) <= gen.READ_ONLY_TOOLS:
            continue

        for tool in gen.TARGETS:
            text = gen.target_path(tool, canonical["name"]).read_text(encoding="utf-8")

            assert GATE._read_only_patterns(text) == [], (canonical["name"], tool)


# OpenCode starts every agent from "Most permissions default to \"allow\"" (OpenCode 1,
# https://opencode.ai/v1/docs/permissions/, "Defaults"), so web access is denied unless listed.
@pytest.mark.parametrize("fixture", [READER, WRITER, dict(WRITER, tools=["read", "write", "grep", "glob"])], ids=["reader", "writer", "drafter"])
def test_opencode_denies_web_access_unless_the_agent_lists_it(fixture):
    permission = front_matter(gen.emit_opencode(fixture, BODY))["permission"]

    assert (permission["webfetch"], permission["websearch"]) == ("deny", "deny")


def test_opencode_keeps_web_access_the_agent_lists():
    researcher = dict(WRITER, tools=[*WRITER["tools"], "webfetch"])
    permission = front_matter(gen.emit_opencode(researcher, BODY))["permission"]

    assert "webfetch" not in permission
    assert permission["websearch"] == "deny"


@pytest.mark.parametrize("tool", ["webfetch", "websearch"])
def test_parse_rejects_a_read_only_agent_with_web_access(tmp_path, tool):
    """Rule E denies every web tool to a read-only agent, so listing one would promise a tool it never gets."""
    path = write_agent(tmp_path, "marked", f"name: marked\nlevel: 3\ndescription: Use when marked.\ntools: [read, bash, {tool}]\nreadonly: true")

    with pytest.raises(SystemExit, match=f"may not list {tool}"):
        gen.parse(path, SKILLS)


def test_the_generator_keeps_no_model_table():
    assert not hasattr(gen, "OPENCODE_MODELS")
    assert not hasattr(gen, "MODEL")
    assert not hasattr(gen, "CLAUDE_MODEL_LINE")


@pytest.mark.parametrize("fixture", [WRITER, READER, TRICKY], ids=["writer", "reader", "tricky"])
def test_claude_emits_no_model_line(fixture):
    """An explicit `model: inherit` would outrank the user's CLAUDE_CODE_SUBAGENT_MODEL default."""
    assert "model" not in front_matter(gen.emit_claude(fixture, BODY))


@pytest.mark.parametrize("tool", ["claude", "agents", "codex", "copilot"])
def test_every_target_emits_no_model(tmp_path, tool):
    # Given a parsed canonical agent with no model key
    path = write_agent(tmp_path, "plain", "name: plain\nlevel: 3\ndescription: Use when plain.\ntools: [read]")
    frontmatter, body = gen.parse(path, SKILLS)

    # When
    rendered = gen.render(tool, frontmatter, body)

    # Then the target falls back on the user's subagent default or the session model
    header = tomllib.loads(rendered) if tool == "codex" else front_matter(rendered)

    assert "model" not in header


def test_every_generated_agent_runs_on_the_session_model():
    sources = sorted(gen.SRC.glob("*.md"))

    assert sources, f"no canonical agents under {gen.SRC}"

    for source in sources:
        canonical = front_matter(source.read_text(encoding="utf-8"))
        name = canonical["name"]

        assert "model" not in canonical, f"{source.name} pins a model"

        for tool in gen.TARGETS:
            rendered = gen.target_path(tool, name).read_text(encoding="utf-8")
            header = tomllib.loads(rendered) if tool == "codex" else front_matter(rendered)

            assert "model" not in header, f"{tool}: {name}"


LEVEL_EFFORTS = {1: "low", 2: "medium", 3: "high", 4: "xhigh"}


def test_parse_rejects_a_missing_level(tmp_path):
    path = write_agent(tmp_path, "unlevelled", "name: unlevelled\ndescription: Use when unlevelled.")

    with pytest.raises(SystemExit) as exc:
        gen.parse(path, SKILLS)

    message = str(exc.value)

    assert "unlevelled.md" in message
    assert "missing required field 'level'" in message
    assert "1 to 4" in message


@pytest.mark.parametrize("level", ["0", "5", "-1", "2.5", "1.0", '"3"', "true", "null", "high"])
def test_parse_rejects_a_level_outside_one_to_four(tmp_path, level):
    path = write_agent(tmp_path, "odd", f"name: odd\nlevel: {level}\ndescription: Use when odd.")

    with pytest.raises(SystemExit) as exc:
        gen.parse(path, SKILLS)

    message = str(exc.value)

    assert "odd.md" in message
    assert "'level' must be a whole number from 1 to 4" in message


@pytest.mark.parametrize(("level", "effort"), sorted(LEVEL_EFFORTS.items()))
def test_claude_runs_each_level_at_its_effort(tmp_path, level, effort):
    path = write_agent(tmp_path, "levelled", f"name: levelled\nlevel: {level}\ndescription: Use when levelled.")
    frontmatter, body = gen.parse(path, SKILLS)

    assert front_matter(gen.emit_claude(frontmatter, body))["effort"] == effort


@pytest.mark.parametrize("tool", ["agents", "codex", "copilot"])
def test_no_other_target_emits_an_effort_or_a_level(tool):
    header = generated_header(tool, gen.render(tool, WRITER, BODY))

    assert "effort" not in header
    assert "level" not in header


@pytest.mark.parametrize("level", sorted(LEVEL_EFFORTS))
@pytest.mark.parametrize("tool", ["claude", "agents", "codex", "copilot"])
def test_every_target_ends_the_description_with_the_level(tool, level):
    header = generated_header(tool, gen.render(tool, {**WRITER, "level": level}, BODY))

    assert header["description"] == f"Use when a fixture needs writing. Level {level} of 4."


def test_every_canonical_subagent_carries_a_level_from_one_to_four():
    for source in sorted(gen.SRC.glob("*.md")):
        level = front_matter(source.read_text(encoding="utf-8")).get("level")

        assert type(level) is int and level in LEVEL_EFFORTS, source.name


def test_every_generated_claude_agent_runs_at_the_effort_its_level_names():
    for source in sorted(gen.SRC.glob("*.md")):
        canonical = front_matter(source.read_text(encoding="utf-8"))
        generated = front_matter(gen.target_path("claude", canonical["name"]).read_text(encoding="utf-8"))

        assert generated["effort"] == LEVEL_EFFORTS[canonical["level"]], canonical["name"]


REVIEWER = {
    "name": "fixture-reviewer",
    "description": "Use when the user says review this diff.",
    "level": 3,
    "tools": ["read", "grep", "glob", "bash"],
    "readonly": True,
    "readonly-commands": ["gh pr diff*", "gh pr view*"],
    "skills": ["markdown-writer"],
}

REVIEWER_COMMANDS = ["git --no-pager diff*", "git --no-pager log*", "git --no-pager show*", "git --no-pager status*", "gh pr diff*", "gh pr view*"]


def read_only_section(text):
    """The backticked items under the read-only heading, in order."""
    section = text.split(f"### {gen.READ_ONLY_HEADING}\n", 1)[1].split("\n### ", 1)[0]

    return re.findall(r"^- `([^`]+)`$", section, re.M)


@pytest.mark.parametrize("fixture", [REVIEWER, READER], ids=["reviewer", "reader"])
def test_a_read_only_opencode_agent_names_each_permission_once(fixture):
    head = gen.emit_opencode(fixture, BODY).split("---\n")[1]
    block = head.split("permission:\n", 1)[1].split("\ntools:", 1)[0]
    keys = [line.split(":")[0].strip().strip('"') for line in block.splitlines() if not line.startswith("    ")]

    assert len(keys) == len(set(keys))


def read_only_prose(text):
    """The prose under the read-only heading, up to the next heading."""
    return text.split(f"### {gen.READ_ONLY_HEADING}\n", 1)[1].split("\n### ", 1)[0].strip()


# Copilot's preToolUse payload names no agent, so the gate never fires there and
# only the missing tools hold the agent.
def test_copilot_tells_an_agent_with_only_read_tools_that_the_target_grants_no_edit_or_shell():
    prose = read_only_prose(gen.emit_copilot(READER, BODY))

    assert prose.endswith("This target grants it no edit or shell tool.")
    assert "preflight gate" not in prose


@pytest.mark.parametrize("target", ["claude", "agents", "codex"])
def test_an_agent_with_only_read_tools_is_told_the_gate_denies_it_where_the_hook_names_it(target):
    prose = read_only_prose(gen.render(target, READER, BODY))

    assert prose.endswith("The preflight gate denies every edit and every shell command.")


@pytest.mark.parametrize(
    ("frontmatter", "message"),
    [
        ("readonly: yes-please\ntools: [read, bash]", "must be true or false"),
        ("readonly-commands: [\"gh pr view*\"]\ntools: [read, bash]", "needs 'readonly: true'"),
        ("readonly: true\nreadonly-commands: gh pr view\ntools: [read, bash]", "must be a list"),
        ("readonly: true\ntools: [read, edit, bash]", "may not list edit"),
        ("readonly: true\ntools: [read, task, bash]", "may not list task"),
        ("readonly: true\ntools: [read, grep]", "list bash"),
        ("readonly: true\nreadonly-commands: [\"*\"]\ntools: [read, bash]", "starts with a wildcard"),
        ("readonly: true\nreadonly-commands: [\"g* status\"]\ntools: [read, bash]", "starts with a wildcard"),
        ("readonly: true\nreadonly-commands: [\"gh pr * view\"]\ntools: [read, bash]", "only as its last character"),
        ("readonly: true\nreadonly-commands: [\"gh pr vie?\"]\ntools: [read, bash]", "only as its last character"),
        ("readonly: true\nreadonly-commands: [\"gh pr view `x`\"]\ntools: [read, bash]", "holds a backtick"),
        ("readonly: true\nreadonly-commands: [\"git blame*\"]\ntools: [read, bash]", "runs git without --no-pager"),
        ("readonly: true\nreadonly-commands: [\"git -P blame*\"]\ntools: [read, bash]", "runs git without --no-pager"),
    ],
)
def test_parse_rejects_a_read_only_marker_it_cannot_honour(tmp_path, frontmatter, message):
    path = write_agent(tmp_path, "marked", f"name: marked\nlevel: 3\ndescription: Use when marked.\n{frontmatter}")

    with pytest.raises(SystemExit) as exc:
        gen.parse(path, SKILLS)

    assert "marked.md" in str(exc.value)
    assert message in str(exc.value)


def test_parse_accepts_a_read_only_marker_with_extra_commands(tmp_path):
    path = write_agent(
        tmp_path,
        "marked",
        'name: marked\nlevel: 3\ndescription: Use when marked.\ntools: [read, bash]\nreadonly: true\nreadonly-commands: ["gh pr view*"]',
    )

    frontmatter, _ = gen.parse(path, SKILLS)

    assert gen.read_only_commands(frontmatter) == ["git --no-pager diff*", "git --no-pager log*", "git --no-pager show*", "git --no-pager status*", "gh pr view*"]


def test_read_only_commands_drop_an_extra_that_repeats_the_built_in_list():
    marked = {**REVIEWER, "readonly-commands": ["git --no-pager diff*", "gh pr view*", "gh pr view*"]}

    assert gen.read_only_commands(marked) == ["git --no-pager diff*", "git --no-pager log*", "git --no-pager show*", "git --no-pager status*", "gh pr view*"]


def test_claude_keeps_bash_and_plan_mode_for_a_read_only_agent():
    rendered = gen.emit_claude(REVIEWER, BODY)
    head = front_matter(rendered)

    assert head["tools"] == "Read, Grep, Glob, Bash"
    assert head["permissionMode"] == "plan"
    assert read_only_section(rendered) == REVIEWER_COMMANDS


def test_opencode_denies_edit_and_every_command_but_the_list_for_a_read_only_agent():
    rendered = gen.emit_opencode(REVIEWER, BODY)
    permission = front_matter(rendered)["permission"]
    allowed = [rule for command in REVIEWER_COMMANDS for rule in (command[:-1], command[:-1] + " *")]

    assert permission["edit"] == "deny"
    assert permission["task"] == "deny"
    assert list(permission["bash"]) == ["*", *allowed, *gen.OPENCODE_READ_ONLY_DENIES]
    assert permission["bash"]["*"] == "deny"
    assert all(permission["bash"][rule] == "allow" for rule in allowed)
    assert all(permission["bash"][rule] == "deny" for rule in gen.OPENCODE_READ_ONLY_DENIES)
    assert read_only_section(rendered) == REVIEWER_COMMANDS


def opencode_match(text, pattern):
    """OpenCode 1.19.5 Wildcard.match (packages/opencode/src/util/wildcard.ts), ported line for line."""
    text, pattern = text.replace("\\", "/"), pattern.replace("\\", "/")
    escaped = re.sub(r"[.+^${}()|[\]\\]", lambda m: "\\" + m.group(0), pattern).replace("*", ".*").replace("?", ".")

    if escaped.endswith(" .*"):
        escaped = escaped[:-3] + "( .*)?"

    return re.fullmatch(escaped, text, re.S) is not None


def opencode_bash_verdict(bash_map, command):
    """OpenCode's Permission.evaluate for one bash pattern: the last matching rule wins."""
    return [action for pattern, action in bash_map.items() if opencode_match(command, pattern)][-1]


@pytest.mark.parametrize(
    ("command", "verdict"),
    [
        ("git --no-pager diff", "allow"),
        ("git --no-pager diff HEAD~1", "allow"),
        ("git diff", "deny"),
        ("git log --oneline", "deny"),
        ("git -P show HEAD", "deny"),
        ("git --no-pager log --oneline", "allow"),
        ("gh pr view 12 --comments", "allow"),
        ("git --no-pager difftool --extcmd=touch", "deny"),
        ("git --no-pager diff --output=src/app.py", "deny"),
        ("git --no-pager diff --out=src/app.py", "deny"),
        ('git --no-pager diff "--output=src/app.py"', "deny"),
        ("git --no-pager diff ${U:---output=src/app.py}", "deny"),
        ("git --no-pager diff > src/app.py", "deny"),
        ("gh pr view 12 --web", "deny"),
        ("gh pr diff 12 -w", "deny"),
        ("gh pr view 12 --json title --jq env", "deny"),
        ("gh pr view 12 --json title -q env", "deny"),
        ("gh pr view 12 --json title --template x", "deny"),
        ("gh pr view 12 --json title -t x", "deny"),
        ("gh pr view 12 --json title,state", "allow"),
        ("gh pr view 12 --watch", "deny"),
        ("gh pr view 12 --watch=true", "deny"),
        ("touch made.txt", "deny"),
        ("git --no-pager log --format=%h%x20%s -U0 HEAD~3..HEAD", "allow"),
        ("git --no-pager log -L10,20:src/app.py", "allow"),
        ("gh pr view 12 --repo owner/name", "allow"),
        ("git --no-pager log '@{u}..HEAD'", "deny"),
        ("git --no-pager log --format='%h %s'", "deny"),
        ("git --no-pager diff '--output=src/app.py'", "deny"),
        ("git --no-pager diff `touch made.txt`", "deny"),
        ("git --no-pager diff <(touch made.txt)", "deny"),
        ("git --no-pager diff; touch made.txt", "deny"),
        ("git --no-pager diff && touch made.txt", "deny"),
        ("git --no-pager diff | sh", "deny"),
        ("git --no-pager diff [ab]", "deny"),
        ("git --no-pager diff\ntouch made.txt", "deny"),
        ("git --no-pager diff\rtouch made.txt", "deny"),
    ],
)
def test_the_opencode_bash_map_is_no_wider_than_the_gate(command, verdict):
    bash_map = front_matter(gen.emit_opencode(REVIEWER, BODY))["permission"]["bash"]

    assert opencode_bash_verdict(bash_map, command) == verdict

    if verdict == "allow":
        assert GATE._read_only_command_blocked(command, False, REVIEWER_COMMANDS) is None


def test_opencode_denies_a_read_only_agent_every_tool_outside_the_gates_set():
    permission = front_matter(gen.emit_opencode(REVIEWER, BODY))["permission"]

    assert all(permission[tool] == "deny" for tool in gen.OPENCODE_READ_ONLY_TOOL_DENIES)
    assert opencode_match("context7_query-docs", "*_*")
    assert not any(opencode_match(tool, "*_*") for tool in ("read", "grep", "glob", "list", "bash", "skill"))


@pytest.mark.parametrize("pattern", ["*\\*", "*?*"])
def test_the_gate_refusals_opencode_cannot_express_stay_out_of_the_map(pattern):
    """Two rules OpenCode would widen to every command, so the plugin gate alone holds a backslash and a `?`."""
    assert pattern not in gen.OPENCODE_READ_ONLY_DENIES
    assert opencode_match("git diff src/app.py", pattern)


def test_the_opencode_map_denies_a_single_quote_now_the_gate_refuses_one():
    assert "*'*" in gen.OPENCODE_READ_ONLY_DENIES
    assert GATE._read_only_command_blocked("git --no-pager log --format='%h'", False, REVIEWER_COMMANDS) is not None


def test_codex_carries_the_read_only_list_in_its_instructions():
    instructions = tomllib.loads(gen.emit_codex(REVIEWER, BODY))["developer_instructions"]

    assert read_only_section(instructions) == REVIEWER_COMMANDS


@pytest.mark.parametrize("target", ["claude", "agents", "codex"])
def test_a_read_only_shell_section_shows_the_unquoted_forms_the_gate_accepts(target):
    rendered = gen.render(target, REVIEWER, BODY)
    example = re.search(r"as in `([^`]+)`", rendered).group(1)

    assert "Quote nothing" in rendered and "@{u}" in rendered
    assert GATE._read_only_command_blocked(example, False, REVIEWER_COMMANDS) is None
    assert GATE._read_only_command_blocked("git --no-pager log origin/main..HEAD", False, REVIEWER_COMMANDS) is None


@pytest.mark.parametrize("target", ["claude", "agents", "codex", "copilot"])
def test_every_listed_git_command_carries_no_pager(target):
    """Rule E denies git in any other form, because on a terminal git pipes into a pager whose `!` runs any command."""
    listed = read_only_section(gen.render(target, REVIEWER, BODY))

    assert [c for c in listed if c.startswith("git ")] == [f"git --no-pager {c}*" for c in ("diff", "log", "show", "status")]
    assert all(GATE._read_only_command_blocked(c[:-1], False, listed) is None for c in listed if c.startswith("git "))


def test_only_codex_tells_the_agent_that_the_gate_denies_gh():
    """gh has no flag that keeps its pager off, and only the codex format hides the terminal from the gate."""
    codex = tomllib.loads(gen.emit_codex(REVIEWER, BODY))["developer_instructions"]

    assert "denies every gh command listed below" in codex
    assert GATE._read_only_command_blocked("gh pr diff 12", False, REVIEWER_COMMANDS, "codex") is not None
    for target in ("claude", "agents", "copilot"):
        assert "denies every gh command" not in gen.render(target, REVIEWER, BODY), target
        assert GATE._read_only_command_blocked("gh pr diff 12", False, REVIEWER_COMMANDS) is None


def test_codex_says_nothing_about_gh_to_an_agent_that_lists_none():
    plain = {**REVIEWER, "readonly-commands": None}

    assert "gh command" not in tomllib.loads(gen.emit_codex(plain, BODY))["developer_instructions"]


def test_copilot_drops_the_shell_for_a_read_only_agent():
    rendered = gen.emit_copilot(REVIEWER, BODY)

    assert front_matter(rendered)["tools"] == ["read", "search"]
    assert "gets no shell on this agent" in rendered
    assert read_only_section(rendered) == REVIEWER_COMMANDS


def test_an_agent_without_the_marker_gets_no_read_only_section():
    for tool in gen.TARGETS:
        assert gen.READ_ONLY_HEADING not in gen.render(tool, WRITER, BODY)


@pytest.mark.parametrize(
    ("agent", "needed"),
    [
        ("security-auditor", {"bash"}),
        ("debugger", {"write", "edit"}),
        ("legal-advisor", {"write", "edit", "webfetch"}),
        ("seo-content-marketer", {"write", "edit", "webfetch"}),
    ],
)
def test_an_agent_holds_every_tool_its_routine_uses(agent, needed):
    """Each routine writes a test, revises a draft in place, fetches a source or searches git history."""
    canonical = front_matter((gen.SRC / f"{agent}.md").read_text(encoding="utf-8"))

    assert needed <= set(canonical["tools"])


@pytest.mark.parametrize("agent", ["code-reviewer", "code-archaeologist", "security-auditor"])
def test_the_shipped_reviewers_are_read_only_with_bash(agent):
    canonical = front_matter((gen.SRC / f"{agent}.md").read_text(encoding="utf-8"))
    opencode = front_matter((gen.TARGETS["agents"][0] / f"{agent}.md").read_text(encoding="utf-8"))

    assert canonical["readonly"] is True
    assert "bash" in canonical["tools"]
    assert opencode["permission"]["edit"] == "deny"
    assert opencode["permission"]["bash"]["*"] == "deny"


def test_the_skills_block_names_no_project_only_path():
    block = gen.skills_block(["markdown-writer"])

    assert "load a skill by name" in block
    assert "the global skills folder for an agent installed globally" in block
    assert "from `.agents/skills/` before acting" not in block


def test_the_skills_block_names_the_skills_folder_of_each_project_layout():
    # Given the Preloaded skills section every generated agent carries
    block = gen.skills_block(["markdown-writer"])

    # When & Then it sends an agent to .opencode/skills only in a project with no .agents folder, to .agents/skills in any other
    assert "`.opencode/skills/` in a project that has no `.agents` folder" in block
    assert "`.agents/skills/` in any other project" in block
    assert "for an agent in `.opencode/agents/`" not in block
    assert "`.agents/skills/` in a project, the global skills folder otherwise" not in block


def test_the_skills_block_sends_a_claude_code_agent_to_the_plugin_cache_not_the_skill_tool():
    # Given a generated Claude Code agent, whose tools list grants no Skill tool
    rendered = gen.emit_claude({"name": "x", "description": "d", "level": 1, "tools": ["read"], "skills": ["markdown-writer"]}, "Body.")

    # When & Then it says the listed skills are preloaded and reads an on-demand skill from its plugin's cached copy
    assert "Skill" not in front_matter(rendered)["tools"]
    assert "On Claude Code they are already in your context, preloaded at startup." in rendered
    assert "`~/.claude/plugins/cache/agent-standards/<name>/<version>/SKILL.md`, or " in rendered
    assert "`CLAUDE_CONFIG_DIR` is set, in the version folder with no `.orphaned_at` file" in rendered
    assert "through the Skill tool" not in rendered


def test_the_skills_block_names_the_skill_cache_under_claude_config_dir_when_it_is_set():
    # Given the Preloaded skills section every generated agent carries
    block = gen.skills_block(["markdown-writer"])

    # When & Then it names the cache under CLAUDE_CONFIG_DIR, where Claude Code keeps its plugins when that variable is set
    assert "`$CLAUDE_CONFIG_DIR/plugins/cache/agent-standards/<name>/<version>/SKILL.md` when `CLAUDE_CONFIG_DIR` is set" in block


def test_the_skills_block_names_the_skills_folder_under_claude_config_dir_for_a_skill_that_is_no_plugin():
    # Given the Preloaded skills section every generated agent carries
    block = gen.skills_block(["markdown-writer"])

    # When & Then it names the user skills folder under CLAUDE_CONFIG_DIR beside the default one, where Claude Code reads skills when that variable is set
    assert "`.claude/skills/`, `~/.claude/skills/`, or `$CLAUDE_CONFIG_DIR/skills/` when `CLAUDE_CONFIG_DIR` is set, for a skill that is not" in block


def test_the_claude_code_skill_cache_path_names_the_marketplace_the_plugins_install_from():
    # Given the marketplace every skill plugin is installed from
    marketplace = json.loads((gen.ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))["name"]

    # When & Then the cache folders the skills block names are that marketplace's folder under each plugins root
    assert gen.CLAUDE_SKILL_CACHE == f"~/.claude/plugins/cache/{marketplace}"
    assert gen.CLAUDE_CONFIG_SKILL_CACHE == f"$CLAUDE_CONFIG_DIR/plugins/cache/{marketplace}"


def test_no_canonical_body_hard_codes_a_skill_path():
    for source in sorted(gen.SRC.glob("*.md")):
        assert ".agents/skills/" not in source.read_text(encoding="utf-8"), source.name


DESCRIPTION_LIMITS = (300, 400)


@pytest.mark.parametrize("source", sorted(gen.SRC.glob("*.md")), ids=lambda path: path.stem)
def test_every_subagent_description_follows_the_contributing_rule(source):
    """CONTRIBUTING.md, "Adding a new subagent": third person, 300 to 400 characters, one "Not for" pointer."""
    description = front_matter(source.read_text(encoding="utf-8"))["description"]

    assert description.startswith("Use when the user "), description
    assert DESCRIPTION_LIMITS[0] <= len(description) <= DESCRIPTION_LIMITS[1], len(description)
    assert description.count("Not for ") == 1, description
    pointer = re.search(r"Not for [^.]+, use `([a-z0-9-]+)`\.$", description)

    assert pointer, description
    assert pointer.group(1) != source.stem, "the pointer names the agent itself"
    assert (gen.SRC / f"{pointer.group(1)}.md").is_file(), pointer.group(1)


def nested_fixture(tmp_path, monkeypatch, names=("solo",)):
    """A canonical source tree and an output tree with the Claude target, for a full generator run."""
    src = tmp_path / "subagents"
    src.mkdir()
    skills = tmp_path / "skills"
    (skills / "coding-standards").mkdir(parents=True)
    for name in names:
        write_agent(src, name, f"name: {name}\nlevel: 3\ndescription: Use when {name}.\nskills:\n  - coding-standards")
    monkeypatch.setattr(gen, "SRC", src)
    monkeypatch.setattr(gen, "SKILLS", skills)
    monkeypatch.setattr(gen, "SYMLINKS", {})
    monkeypatch.setattr(gen, "TARGETS", {"claude": (tmp_path / "claude", ".md"), "agents": (tmp_path / "agents", ".md")})
    monkeypatch.setattr(gen, "ROOT", tmp_path)
    return tmp_path


def run_generator(monkeypatch, *argv):
    monkeypatch.setattr(gen.sys, "argv", ["gen_subagents.py", *argv])
    gen.main()


def test_the_claude_target_writes_one_folder_per_agent(tmp_path, monkeypatch):
    root = nested_fixture(tmp_path, monkeypatch)

    run_generator(monkeypatch)

    assert (root / "claude" / "solo" / "solo.md").is_file()
    assert not (root / "claude" / "solo.md").exists()
    assert (root / "agents" / "solo.md").is_file()


def test_a_flat_claude_file_from_the_old_layout_is_an_orphan(tmp_path, monkeypatch):
    # Given a tree generated before the Claude target moved each agent into its own folder
    root = nested_fixture(tmp_path, monkeypatch)
    (root / "claude").mkdir()
    (root / "claude" / "solo.md").write_text("old\n", encoding="utf-8")

    # When --check runs, it names the flat file
    with pytest.raises(SystemExit):
        run_generator(monkeypatch, "--check")

    # Then a normal run removes it and writes the nested copy
    run_generator(monkeypatch)
    assert not (root / "claude" / "solo.md").exists()
    assert (root / "claude" / "solo" / "solo.md").is_file()


def test_a_removed_agent_leaves_no_empty_folder_behind(tmp_path, monkeypatch):
    root = nested_fixture(tmp_path, monkeypatch, names=("solo", "gone"))
    run_generator(monkeypatch)
    (root / "subagents" / "gone.md").unlink()

    run_generator(monkeypatch)

    assert not (root / "claude" / "gone").exists()
    assert (root / "claude" / "solo" / "solo.md").is_file()


@pytest.mark.parametrize("tool", ["claude", "agents", "codex", "copilot"])
def test_the_plugin_version_never_reaches_a_generated_agent_file(tool):
    # Given a canonical agent carrying the version the marketplace entry takes
    versioned = {**WRITER, "version": "4.5.6"}

    # When / Then no target writes it, so no format has to accept or ignore the key
    assert "4.5.6" not in gen.render(tool, versioned, BODY)


def test_every_canonical_subagent_carries_a_version():
    for source in sorted(gen.SRC.glob("*.md")):
        assert isinstance(front_matter(source.read_text(encoding="utf-8")).get("version"), str), source.name


def test_a_user_subfolder_in_a_flat_tree_is_left_alone(tmp_path, monkeypatch):
    # Given a folder of the user's own inside a flat target tree, such as .codex/agents/mine/
    root = nested_fixture(tmp_path, monkeypatch)
    own = root / "agents" / "mine" / "mine.md"
    own.parent.mkdir(parents=True)
    own.write_text("my own agent\n", encoding="utf-8")

    # When the generator runs, and checks
    run_generator(monkeypatch)
    run_generator(monkeypatch, "--check")

    # Then the folder is neither an orphan nor removed
    assert own.read_text(encoding="utf-8") == "my own agent\n"


def test_every_canonical_subagent_quotes_its_version():
    # Quoted, the value stays a string under every YAML reader, the way a skill's metadata.version is written
    for source in sorted(gen.SRC.glob("*.md")):
        assert re.search(r'^version: "\d+\.\d+\.\d+"$', source.read_text(encoding="utf-8"), re.M), source.name
