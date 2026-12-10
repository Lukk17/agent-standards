#!/usr/bin/env python3
"""Generate per-tool subagent files from canonical subagents/*.md

Source of truth:  subagents/<name>.md             (this repo only; not shipped to consumers)
Generated:        .claude/agents/<name>/<name>.md (Claude Code, one folder per agent)
                  .agents/agents/<name>.md        (OpenCode format, shared)
                  .codex/agents/<name>.toml       (Codex CLI + IDE custom agents)
                  .github/agents/<name>.agent.md  (GitHub Copilot, VS Code + JetBrains + CLI)

Symlinked, not generated:
                  .opencode/agents -> ../.agents/agents
                  .kilo/agents     -> ../.agents/agents

The Claude Code tree keeps each agent in its own folder, so the folder is the
source of that agent's own plugin in .claude-plugin/marketplace.json. Claude
Code "scans `.claude/agents/` and `~/.claude/agents/` recursively", and
"identity comes only from the `name` frontmatter field"
(https://code.claude.com/docs/en/sub-agents, "Choose the subagent scope"), so
the extra folder changes nothing for a project that reads the tree directly.

OpenCode and Kilo Code share one format and both follow symlinks when scanning
agent directories, so a single tree serves both. Neither tool has a config key
naming an agent directory, which is why this is a symlink rather than a setting.
Codex reads TOML custom agents from .codex/agents/. GitHub Copilot needs its own
.agent.md format in .github/agents/ and cannot read either of the others.

Consumer repos pull only the generated trees plus skills. They never see the
canonical subagents/ source or this generator.

Usage:
  python tools/gen_subagents.py            # generate all targets
  python tools/gen_subagents.py --check    # exit 1 if any output is stale
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "subagents"
SKILLS = ROOT / ".agents" / "skills"

TARGETS = {
    "claude": (ROOT / ".claude" / "agents", ".md"),
    "agents": (ROOT / ".agents" / "agents", ".md"),
    "codex": (ROOT / ".codex" / "agents", ".toml"),
    "copilot": (ROOT / ".github" / "agents", ".agent.md"),
}

# Targets whose files sit one folder deep, <dir>/<name>/<name><ext>.
NESTED_TARGETS = frozenset({"claude"})

SYMLINKS = {
    ROOT / ".opencode" / "agents": "../.agents/agents",
    ROOT / ".kilo" / "agents": "../.agents/agents",
}

CLAUDE_TOOLS = {
    "read": "Read",
    "write": "Write",
    "edit": "Edit",
    "grep": "Grep",
    "glob": "Glob",
    "bash": "Bash",
    "webfetch": "WebFetch",
    "websearch": "WebSearch",
    # Claude Code renamed the spawning tool from Task to Agent in 2.1.63, and
    # keeps Task only as an alias (https://code.claude.com/docs/en/sub-agents).
    "task": "Agent",
}

COPILOT_TOOLS = {
    "read": ("read",),
    "grep": ("search",),
    "glob": ("search",),
    "write": ("create", "apply_patch"),
    "edit": ("edit", "apply_patch"),
    "bash": ("bash", "powershell"),
    # Copilot's `web` alias covers both: "`web` | `WebSearch`, `WebFetch` |
    # Allows fetching content from URLs and performing a web search"
    # (https://docs.github.com/en/copilot/reference/custom-agents-configuration).
    "webfetch": ("web",),
    "websearch": ("web",),
}

# An agent whose `tools` list holds only these is read-only without any marker.
# Every target writes it a READ_ONLY_HEADING section with no command, so the
# gate's Rule E holds it to no shell and no edit on every format whose hook
# names the subagent and sees the tool. Codex needs that most: its agent file
# can switch the shell off but has no key for apply_patch, and web search stays
# open there, because neither the agent file nor the hook matcher reaches it.
READ_ONLY_TOOLS = frozenset({"read", "grep", "glob"})

# A canonical `readonly: true` keeps bash but limits it to these commands, plus
# any the definition adds under `readonly-commands`. Every target gets the list
# as a READ_ONLY_HEADING body section, which the preflight gate's Rule E reads
# and enforces on every format whose hook names the subagent. OpenCode and Kilo
# Code also enforce it natively through the bash permission map below. Each git
# command carries `--no-pager`, because Rule E denies git in any other form: on
# a terminal git pipes its output into a pager, whose `!` runs any command
# (READ_ONLY_GIT_NO_PAGER in .agents/hooks/preflight-gate/gate_rules.py).
READ_ONLY_GIT = "git --no-pager"
READ_ONLY_COMMANDS = tuple(f"{READ_ONLY_GIT} {command}*" for command in ("diff", "log", "show", "status"))
READ_ONLY_HEADING = "Read-only shell"
# Rule E denies a read-only agent every tool outside reading, searching,
# listing and its shell on every format whose hook sees the tool, so a listed
# web tool would never reach it there. Web search stays open to a read-only
# agent on Codex, because neither the agent file nor the hook matcher reaches it.
READ_ONLY_FORBIDDEN_TOOLS = frozenset({"write", "edit", "task", "webfetch", "websearch"})

# OpenCode matches a bash rule against the command's own source text, quotes
# and redirects included, with `*` matching "zero or more of any character" and
# "the last matching rule winning" (https://opencode.ai/docs/permissions/,
# Wildcard.match and Permission.evaluate in OpenCode 1.19.5). A listed `git
# diff*` would also match `git difftool`, so each listed command becomes an exact
# rule plus a "command *" rule, and these denies follow them all: a git output
# option in any spelling that keeps `--out`, anything the shell still expands,
# any redirect, gh opening a browser, running a --jq or --template
# expression or polling with --watch, and every character the gate's Rule E
# refuses that a pattern can name, a single quote included. `*` matches across lines there (the regex
# carries the `s` flag), so a newline or a carriage return denies the whole
# command. Two of the gate's refusals cannot be written as a rule: a
# backslash, because Wildcard.match turns every backslash into `/` in the
# pattern and the command alike, so `*\*` would deny every path; and `?`,
# which is itself a one-character wildcard, so `*?*` would deny everything
# (core/util/wildcard.ts in OpenCode 1.19.5). This map is therefore no
# security boundary on its own: the gate's Rule E, through the plugin, is the
# full check.
OPENCODE_READ_ONLY_DENIES = (
    "*--out*",
    "*$*",
    "*>*",
    "gh *--web*",
    "gh * -w*",
    "gh *--jq*",
    "gh * -q*",
    "gh *--template*",
    "gh * -t*",
    "gh *--watch*",
    '*"*',
    "*'*",
    "*{*",
    "*`*",
    "*<*",
    "*;*",
    "*&*",
    "*|*",
    "*[*",
    "*\n*",
    "*\r*",
)

# The tools a read-only agent is denied on OpenCode and Kilo Code besides edit
# and task, so the native map grants no more than Rule E's fixed tool set.
# OpenCode matches a permission key "as wildcard patterns against the underlying
# tool name, so the same syntax works for built-ins, custom tools, and MCP
# tools", and names an MCP tool <server>_<tool> (https://opencode.ai/docs/agents/,
# "Permissions"), so `*_*` denies every MCP tool. Each key is new to the map, so
# it holds whatever order OpenCode merges the legacy `tools` map in.
OPENCODE_READ_ONLY_TOOL_DENIES = ("*_*", "webfetch", "websearch", "todowrite", "lsp")

# OpenCode and Kilo Code read `tools` as overrides on top of everything the
# agent already has, so a map listing only read, grep and glob still leaves
# edit, bash and the web on: "Most permissions default to \"allow\"" (OpenCode
# 1, https://opencode.ai/v1/docs/permissions/, "Defaults"), and OpenCode 2
# starts "Every agent, including custom agents" from an allow-all base policy
# (https://opencode.ai/docs/permissions/, "Defaults"). Each of these
# permissions is therefore denied outright unless one of the canonical tools
# that grants it is listed.
OPENCODE_LISTED_PERMISSIONS = {
    "edit": ("write", "edit"),
    "bash": ("bash",),
    "webfetch": ("webfetch",),
    "websearch": ("websearch",),
}

# A Codex custom agent file can switch the shell off and nothing finer: "To
# reduce a custom agent's capabilities, set supported feature keys to `false`:
# `features.shell_tool`, `features.apps`, `features.plugins`,
# `features.memories`, or `features.request_permissions_tool`"
# (https://developers.openai.com/codex/subagents, "Custom agent file schema").
# apply_role_to_config in codex-rs/core/src/agent/role.rs at rust-v0.167.0
# applies only a `false` there, and add_shell_tools in
# codex-rs/core/src/tools/spec_plan.rs then registers neither exec_command nor
# write_stdin.
CODEX_SHELL_OFF = "features.shell_tool = false"

# Plan mode is a native layer only. Claude Code ignores a subagent's
# permissionMode while the main conversation is in auto, acceptEdits or
# bypassPermissions mode (https://code.claude.com/docs/en/sub-agents, "Permission
# modes"), and a `touch` from a plan-mode subagent ran under an auto-mode session
# on Claude Code 2.1.314. Rule E in the preflight gate is what enforces a
# read-only agent there.
CLAUDE_READ_ONLY_PERMISSION_MODE = "plan"

# Every canonical agent carries a difficulty `level` from 1 to 4. Every target
# ends the description with it, and Claude Code also runs the agent at the
# matching effort: "`effort` | No | Effort level when this subagent is active.
# Overrides the session effort level ... Options: `low`, `medium`, `high`,
# `xhigh`, `max`; available levels depend on the model"
# (https://code.claude.com/docs/en/sub-agents, "Frontmatter reference").
# A level the model lacks "falls back to the highest supported level at or
# below the one you set" (https://code.claude.com/docs/en/model-config,
# "Adjust effort level"). No other target gets an effort key.
LEVEL_MAX = 4
CLAUDE_EFFORTS = {1: "low", 2: "medium", 3: "high", 4: "xhigh"}

CLAUDE_CONFIG_ENVIRONMENT = "CLAUDE_CONFIG_DIR"
CLAUDE_SKILL_CACHE_FOLDER = "plugins/cache/agent-standards"
CLAUDE_SKILL_CACHE = f"~/.claude/{CLAUDE_SKILL_CACHE_FOLDER}"
CLAUDE_CONFIG_SKILL_CACHE = f"${CLAUDE_CONFIG_ENVIRONMENT}/{CLAUDE_SKILL_CACHE_FOLDER}"
CLAUDE_USER_SKILLS = "~/.claude/skills/"
CLAUDE_CONFIG_SKILLS = f"${CLAUDE_CONFIG_ENVIRONMENT}/skills/"

# Subagents never pin a model, and every target omits the key. Each agent then
# falls back to the user's configured subagent default, else the session model:
# Claude Code reads CLAUDE_CODE_SUBAGENT_MODEL, then the main conversation's model
# (https://code.claude.com/docs/en/sub-agents, "Choose a model"), and Codex reads
# agents.default_subagent_model, then the parent's model.


def installed_skills(skills_dir: pathlib.Path | None = None) -> set[str]:
    """Every skill name that has a folder under skills_dir, by default .agents/skills/."""
    directory = SKILLS if skills_dir is None else skills_dir
    if not directory.is_dir():
        sys.exit(f"ERROR missing skills dir {directory}")
    return {p.name for p in directory.iterdir() if p.is_dir()}


def parse(path: pathlib.Path, skills: set[str] | None = None) -> tuple[dict, str]:
    txt = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", txt, re.S)
    if not m:
        sys.exit(f"ERROR no frontmatter: {path}")
    fm = yaml.safe_load(m.group(1)) or {}
    for req in ("name", "description"):
        if req not in fm:
            sys.exit(f"ERROR {path} missing required field '{req}'")
    validate_level(path, fm)
    if "model" in fm:
        sys.exit(
            f"ERROR {path}: remove the 'model' key. Subagents never pin a model, "
            "so every agent runs on the user's session model."
        )
    unknown_tools = [t for t in fm.get("tools", []) if t not in CLAUDE_TOOLS]
    if unknown_tools:
        valid = ", ".join(sorted(CLAUDE_TOOLS))
        sys.exit(
            f"ERROR {path}: unknown tool(s) {unknown_tools!r}. Valid: {valid}"
        )
    validate_read_only(path, fm)
    declared = fm.get("skills")
    if declared is not None and not isinstance(declared, list):
        sys.exit(
            f"ERROR {path}: 'skills' must be a list of skill names, got "
            f"{type(declared).__name__}. Write 'skills:' followed by one '- name' per line."
        )
    known = installed_skills() if skills is None else skills
    dangling = [s for s in declared or [] if s not in known]
    if dangling:
        sys.exit(
            f"ERROR {path}: skill(s) with no folder under {SKILLS.name}/: "
            f"{', '.join(dangling)}"
        )
    return fm, m.group(2).lstrip("\n")


def validate_level(path: pathlib.Path, fm: dict) -> None:
    """Reject a missing `level`, or one that is not a whole number from 1 to LEVEL_MAX."""
    if "level" not in fm:
        sys.exit(
            f"ERROR {path} missing required field 'level'. Give the agent a difficulty "
            f"from 1 to {LEVEL_MAX}, such as 'level: 3'."
        )
    level = fm["level"]
    if type(level) is not int or level not in CLAUDE_EFFORTS:
        sys.exit(f"ERROR {path}: 'level' must be a whole number from 1 to {LEVEL_MAX}, got {level!r}")


def described(fm: dict) -> str:
    """The description every target writes: the canonical text, then the agent's level."""
    return f"{fm['description'].strip()} Level {fm['level']} of {LEVEL_MAX}."


def validate_read_only(path: pathlib.Path, fm: dict) -> None:
    """Reject a `readonly` marker the generator could not honour on every target."""
    readonly = fm.get("readonly", False)
    extra = fm.get("readonly-commands")
    if not isinstance(readonly, bool):
        sys.exit(f"ERROR {path}: 'readonly' must be true or false, got {readonly!r}")
    if extra is not None and not readonly:
        sys.exit(f"ERROR {path}: 'readonly-commands' needs 'readonly: true'")
    if extra is not None and not (isinstance(extra, list) and all(isinstance(c, str) and c.strip() for c in extra)):
        sys.exit(f"ERROR {path}: 'readonly-commands' must be a list of command patterns")
    for command in extra or []:
        problem = read_only_pattern_problem(command)
        if problem:
            sys.exit(f"ERROR {path}: readonly-commands entry {command!r} {problem}")
    granted = READ_ONLY_FORBIDDEN_TOOLS.intersection(fm.get("tools") or [])
    if readonly and granted:
        sys.exit(f"ERROR {path}: a readonly agent may not list {', '.join(sorted(granted))}")
    if readonly and "bash" not in (fm.get("tools") or []):
        sys.exit(f"ERROR {path}: 'readonly: true' limits bash, so list bash or drop the marker")


def read_only_pattern_problem(command: str) -> str:
    """Why one readonly-commands entry cannot be held to the same meaning everywhere, or "".

    The gate reads a trailing `*` as "any further arguments" and nothing else,
    while OpenCode reads `*` and `?` anywhere, so only a trailing `*` means the
    same on both. A wildcard first word would allow every program, a
    backtick would end the backticked list item the gate reads, and a git
    entry without `--no-pager` would be listed yet always denied.
    """
    words = command.split()
    if "`" in command:
        return "holds a backtick, which the gate's list item cannot carry"
    if words[0] == "git" and words[1:2] != [READ_ONLY_GIT.split()[1]]:
        return f"runs git without --no-pager, which the gate denies, so write it as `{READ_ONLY_GIT} ...`"
    if "*" in words[0] or "?" in words[0]:
        return "starts with a wildcard, which would allow any program"
    if "?" in command or "*" in command[:-1]:
        return "may hold a wildcard only as its last character"
    return ""


def lists_only_read_tools(fm: dict) -> bool:
    """True when the agent lists tools and every one of them only reads."""
    tools = fm.get("tools") or []
    return bool(tools) and set(tools) <= READ_ONLY_TOOLS


def is_read_only(fm: dict) -> bool:
    """True for an agent marked `readonly: true` or one that lists only read tools."""
    return bool(fm.get("readonly")) or lists_only_read_tools(fm)


def read_only_commands(fm: dict) -> list[str]:
    """The shell commands a read-only agent may run, deduplicated, or an empty list when it is not read-only."""
    if not fm.get("readonly"):
        return []
    return list(dict.fromkeys([*READ_ONLY_COMMANDS, *(fm.get("readonly-commands") or [])]))


def opencode_bash_rules(commands: list[str]) -> list[tuple[str, str]]:
    """The OpenCode bash map for a read-only agent, in order: deny all, allow the list, deny the escapes."""
    rules = [("*", "deny")]
    for command in commands:
        if command.endswith("*"):
            base = command[:-1].rstrip()
            rules += [(base, "allow"), (base + " *", "allow")]
        else:
            rules.append((command, "allow"))
    rules += [(pattern, "deny") for pattern in OPENCODE_READ_ONLY_DENIES]
    return list(dict.fromkeys(rules))


def read_only_block(fm: dict, shell: bool = True, pager_escape: bool = False) -> str:
    """The body section the gate's Rule E reads, worded for a target with or without a shell.

    pager_escape marks a target whose hook never sees a terminal, Codex, where
    the gate denies every gh command, so the agent is told to hand them back.
    shell=False marks a target that grants the agent no shell and whose hook
    never names the agent, Copilot, so only the missing tools hold it there.
    """
    if lists_only_read_tools(fm):
        # No item follows the heading, which Rule E reads as no command allowed.
        holder = (
            "The preflight gate denies every edit and every shell command."
            if shell
            else "This target grants it no edit or shell tool."
        )
        return (
            f"\n\n### {READ_ONLY_HEADING}\n\n"
            "This agent is read-only and has no shell. Edit no file and run no command, and return "
            f"any change or command to the caller as a proposal. {holder}\n"
        )
    commands = read_only_commands(fm)
    if not commands:
        return ""
    items = "\n".join(f"- `{c}`" for c in commands)
    gh_note = ""
    if pager_escape and any(c.split()[0] == "gh" for c in commands):
        gh_note = (
            "On this agent the gate also denies every gh command listed below, because gh has no "
            "flag that keeps its pager off and a terminal here can be typed into unseen, so return "
            "a gh command to the caller as a proposal. "
        )
    if not shell:
        return (
            f"\n\n### {READ_ONLY_HEADING}\n\n"
            "This agent is read-only and gets no shell on this agent, because nothing here "
            "could hold the shell to the read-only commands below. Work from the diff and "
            "context the caller supplies and the files you can read. Elsewhere it runs only:\n\n"
            f"{items}\n"
        )
    return (
        f"\n\n### {READ_ONLY_HEADING}\n\n"
        "This agent is read-only. Edit no file, and run only these shell commands, from "
        "the project root, with no redirect to a file and no pipe into another program. "
        f"Run git only as `{READ_ONLY_GIT} <subcommand>`, because on a terminal git opens a "
        "pager that can run any command. "
        "Quote nothing: spell a space in a git format `%x20` and a newline `%n`, as in "
        f"`{READ_ONLY_GIT} log --format=%h%x20%s`, and name an upstream branch, such as "
        "`origin/main..HEAD`, rather than `@{u}`. "
        f"{gh_note}"
        "Return any other command to the caller "
        "as a proposal. The preflight gate denies everything else.\n\n"
        f"{items}\n"
    )


def _yaml_double_quoted(value: str) -> str:
    """A YAML double-quoted scalar, safe for a value holding a colon or a quote.

    json.dumps emits exactly the double-quoted form YAML 1.2 defines, escapes
    included, so a description is never re-read as a mapping by a strict parser.
    """
    return json.dumps(value)


def skills_block(skills: list[str] | None) -> str:
    if not skills:
        return ""
    items = "\n".join(f"- `{s}`" for s in skills)
    return (
        "\n\n### Preloaded skills\n\n"
        "Load and follow these skills before acting. On Claude Code they are already in "
        "your context, preloaded at startup. There, read a skill this prompt names to "
        "load on demand from "
        f"`{CLAUDE_SKILL_CACHE}/<name>/<version>/SKILL.md`, or "
        f"`{CLAUDE_CONFIG_SKILL_CACHE}/<name>/<version>/SKILL.md` when "
        f"`{CLAUDE_CONFIG_ENVIRONMENT}` is set, in the "
        "version folder with no `.orphaned_at` file, because each skill is a plugin, or "
        "from `<name>/SKILL.md` in `.claude/skills/`, "
        f"`{CLAUDE_USER_SKILLS}`, or `{CLAUDE_CONFIG_SKILLS}` when "
        f"`{CLAUDE_CONFIG_ENVIRONMENT}` is set, for a skill "
        "that is not. On every other agent, load a skill by name, or read "
        "`<name>/SKILL.md` from the skills folder of the layout this agent was installed "
        "with: `.opencode/skills/` in a project that has no `.agents` folder, "
        "`.agents/skills/` in any other project, and the global skills "
        "folder for an agent installed globally, and find a skill to load on demand "
        "the same way. The skills "
        "contain the reusable procedure and patterns, and this prompt only defines "
        "persona and scope.\n\n"
        f"{items}\n"
    )


def body_with_blocks(fm: dict, body: str, shell: bool = True, pager_escape: bool = False) -> str:
    """The prompt body with the read-only section and the skills section appended."""
    return body.rstrip() + read_only_block(fm, shell, pager_escape) + skills_block(fm.get("skills"))


def emit_claude(fm: dict, body: str) -> str:
    lines = [
        "---",
        f"name: {fm['name']}",
        f"description: {_yaml_double_quoted(described(fm))}",
    ]
    tools = [CLAUDE_TOOLS.get(t, t) for t in fm.get("tools", [])]
    if tools:
        lines.append("tools: " + ", ".join(tools))
    if is_read_only(fm):
        lines.append("permissionMode: " + CLAUDE_READ_ONLY_PERMISSION_MODE)
    lines.append("effort: " + CLAUDE_EFFORTS[fm["level"]])
    if fm.get("skills"):
        lines.append("skills:")
        lines += [f"  - {s}" for s in fm["skills"]]
    lines += ["---", "", body_with_blocks(fm, body)]
    return "\n".join(lines).rstrip() + "\n"


def emit_opencode(fm: dict, body: str) -> str:
    lines = [
        "---",
        f"description: {_yaml_double_quoted(described(fm))}",
        "mode: subagent",
    ]
    if fm.get("tools"):
        read_only = is_read_only(fm)
        commands = read_only_commands(fm)
        # A read-only agent denies the web below, among the tools outside the
        # gate's set, so each key is written once.
        denied = [
            permission
            for permission in opencode_denied_permissions(fm["tools"])
            if not (read_only and permission in OPENCODE_READ_ONLY_TOOL_DENIES)
        ]
        if denied or read_only:
            lines.append("permission:")
            lines += [f"  {permission}: deny" for permission in denied]
        if read_only:
            # A subagent session already gets task denied when its definition
            # names no task rule (tool/task.ts in OpenCode 1.19.5), and this
            # says so explicitly.
            lines.append("  task: deny")
            lines += [f"  {_yaml_double_quoted(tool)}: deny" for tool in OPENCODE_READ_ONLY_TOOL_DENIES]
        if commands:
            # OpenCode evaluates "with the last matching rule winning", so the
            # catch-all deny goes first and the escape denies last
            # (https://opencode.ai/docs/permissions/).
            lines.append("  bash:")
            lines += [f"    {_yaml_double_quoted(pattern)}: {action}" for pattern, action in opencode_bash_rules(commands)]
        lines.append("tools:")
        lines += [f"  {t}: true" for t in fm["tools"]]
    lines += ["---", "", body_with_blocks(fm, body)]
    return "\n".join(lines).rstrip() + "\n"


def opencode_denied_permissions(tools: list[str]) -> list[str]:
    """Every OpenCode permission in OPENCODE_LISTED_PERMISSIONS that none of the listed tools grants."""
    return [
        permission
        for permission, granting in OPENCODE_LISTED_PERMISSIONS.items()
        if not any(tool in tools for tool in granting)
    ]


def copilot_tools(tools: list[str]) -> list[str]:
    """Map canonical tool names onto Copilot's own names, in order, deduped.

    A canonical tool with no entry in COPILOT_TOOLS is dropped from the output,
    so an agent whose whole list maps to nothing comes back empty. The caller
    still writes the key in that case: no key at all means Copilot grants the
    full tool set, which is the opposite of what the definition asked for.
    """
    mapped: list[str] = []
    for tool in tools:
        for name in COPILOT_TOOLS.get(tool, ()):
            if name not in mapped:
                mapped.append(name)
    return mapped


def emit_copilot(fm: dict, body: str) -> str:
    lines = [
        "---",
        f"name: {fm['name']}",
        f"description: {_yaml_double_quoted(described(fm))}",
    ]
    canonical = fm.get("tools") or []
    if fm.get("readonly"):
        # Copilot grants `bash` whole and its preToolUse payload names no agent,
        # so nothing could hold a read-only agent to its command list there.
        canonical = [t for t in canonical if t != "bash"]
    tools = copilot_tools(canonical)
    if canonical:
        lines.append("tools: [" + ", ".join(f'"{t}"' for t in tools) + "]")
    lines += [
        "---",
        "",
        body_with_blocks(fm, body, shell=not is_read_only(fm)),
    ]
    return "\n".join(lines).rstrip() + "\n"


def _toml_basic(s: str) -> str:
    esc = s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t").replace("\r", "")
    return f'"{esc}"'


def emit_codex(fm: dict, body: str) -> str:
    content = body_with_blocks(fm, body, pager_escape=True)
    if "'''" in content:
        sys.exit(f"ERROR {fm['name']}: body contains ''' which breaks the Codex TOML literal string")
    lines = [
        f"name = {_toml_basic(fm['name'])}",
        f"description = {_toml_basic(described(fm))}",
    ]
    if fm.get("tools") and "bash" not in fm["tools"]:
        lines.append(CODEX_SHELL_OFF)
    lines += [
        "developer_instructions = '''",
        content,
        "'''",
    ]
    return "\n".join(lines).rstrip() + "\n"


def render(tool: str, fm: dict, body: str) -> str:
    if tool == "claude":
        return emit_claude(fm, body)
    if tool == "codex":
        return emit_codex(fm, body)
    if tool == "copilot":
        return emit_copilot(fm, body)
    return emit_opencode(fm, body)


def target_path(tool: str, name: str) -> pathlib.Path:
    """Where the generator writes one agent for one target."""
    outdir, ext = TARGETS[tool]
    if tool in NESTED_TARGETS:
        return outdir / name / f"{name}{ext}"
    return outdir / f"{name}{ext}"


def generated_files(tool: str) -> list[pathlib.Path]:
    """Every agent file a target tree holds that the generator owns, so a file in the wrong place is an orphan.

    A nested target owns its flat files and one folder down, so a file left
    in the old flat layout is found. A flat target owns only its flat files,
    so a folder of the user's own inside it is never touched.
    """
    outdir, ext = TARGETS[tool]
    if not outdir.is_dir():
        return []
    nested = [*outdir.glob(f"*/*{ext}")] if tool in NESTED_TARGETS else []
    return sorted([*outdir.glob(f"*{ext}"), *nested])


def find_orphans(tool: str, canonical_names: set[str]) -> list[pathlib.Path]:
    """Files in a target tree that no canonical agent renders at that exact path."""
    expected = {target_path(tool, name) for name in canonical_names}
    return [path for path in generated_files(tool) if path not in expected]


def ensure_symlinks(check: bool) -> list[str]:
    """Point the OpenCode and Kilo agent dirs at the shared tree."""
    problems: list[str] = []
    for link, target in SYMLINKS.items():
        if link.is_symlink():
            if os.readlink(link).replace(os.sep, "/") == target:
                continue
            problems.append(f"WRONG TARGET: {link.relative_to(ROOT)}")
            if not check:
                link.unlink()
            else:
                continue
        elif link.exists():
            problems.append(f"NOT A SYMLINK: {link.relative_to(ROOT)}")
            if not check:
                shutil.rmtree(link)
            else:
                continue
        else:
            problems.append(f"MISSING: {link.relative_to(ROOT)}")
        if not check:
            link.parent.mkdir(parents=True, exist_ok=True)
            try:
                link.symlink_to(target.replace("/", os.sep), target_is_directory=True)
            except OSError as exc:
                sys.exit(
                    f"ERROR cannot create symlink {link.relative_to(ROOT)} -> {target}: {exc}. "
                    "On Windows this needs Developer Mode or an elevated shell."
                )
    return problems


def main() -> None:
    check = "--check" in sys.argv
    if not SRC.is_dir():
        sys.exit(f"ERROR missing canonical source dir {SRC}")

    canonical_names: set[str] = set()
    stale_paths: list[pathlib.Path] = []
    written = 0

    skills = installed_skills()

    for f in sorted(SRC.glob("*.md")):
        fm, body = parse(f, skills)
        if fm["name"] in canonical_names:
            sys.exit(f"ERROR duplicate agent name: {fm['name']}")
        canonical_names.add(fm["name"])

        for tool in TARGETS:
            target = target_path(tool, fm["name"])
            new = render(tool, fm, body).encode("utf-8")
            old = target.read_bytes() if target.exists() else None
            if old != new:
                stale_paths.append(target)
                if not check:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(new)
                    written += 1

    orphans: list[pathlib.Path] = []
    for tool, (outdir, _ext) in TARGETS.items():
        for f in find_orphans(tool, canonical_names):
            orphans.append(f)
            if not check:
                f.unlink()
                if f.parent != outdir and not any(f.parent.iterdir()):
                    f.parent.rmdir()

    link_problems = ensure_symlinks(check)

    if check:
        if stale_paths or orphans or link_problems:
            for msg in link_problems:
                print(f"SYMLINK {msg}")
            for p in stale_paths:
                print(f"STALE: {p.relative_to(ROOT)}")
            for p in orphans:
                print(f"ORPHAN: {p.relative_to(ROOT)}")
            sys.exit("STALE: run `python tools/gen_subagents.py` and commit")
        print(f"ok: {len(canonical_names)} agents x {len(TARGETS)} targets up to date")
        return

    if orphans:
        for p in orphans:
            print(f"removed orphan: {p.relative_to(ROOT)}")
    for msg in link_problems:
        print(f"symlink fixed: {msg}")
    print(
        f"done: {len(canonical_names)} agents -> {len(TARGETS)} targets "
        f"({written} written, {len(orphans)} orphans removed)"
    )


if __name__ == "__main__":
    main()
