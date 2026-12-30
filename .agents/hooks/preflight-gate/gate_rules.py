"""Rules of the shared preflight gate for every agent surface.

preflight_gate.py beside this file is the starter every wiring runs. It imports
main() from here, so the interpreter loads this module from its compiled copy
instead of compiling it on every tool call.

Reads one hook payload as JSON on stdin and decides whether a tool call may
proceed. Six rules:

A. The main thread may not write any file. It delegates the change to a
   subagent that owns the area. This covers the edit tools and the shell: a
   command is lexed and matched against the programs that write files, so
   reaching for sed, a redirection or a patch is not a way around the rule.
   Deleting, moving or renaming a directory that contains the repository,
   or the repository root itself, is a write of the repository too. The
   inner command of a wrapper (cmd /c or /k, sh -c and its kin, powershell
   or pwsh -Command or -EncodedCommand) is read the same way, and inline
   Python or JavaScript is read for the path it actually writes.
B. A subagent whose own definition declares no skills may not act. The caller
   spawns a specialist that declares its skills instead.
C. The main thread may not run a web fetch or web search tool directly, on
   the formats where that tool is known by name (currently Claude Code only,
   see RESEARCH_TOOLS). It spawns a subagent to do the research and report
   back instead.
D. The main thread may not run a script or a module, because the gate cannot
   see what a script writes. That is an interpreter handed a file or a module
   (python x.py, python -m x, node x.js, bash x.sh, pwsh -File x.ps1 and
   their kin), a package or task runner handed any subcommand (npm, npx,
   pnpm, yarn, uv, pip and their kin), a git subcommand that runs a command
   of its own, and a program invoked by a relative path or a script file
   name. The one exception is a command that matches an entry of
   MAIN_THREAD_ALLOWLIST, or of the project's own ALLOWLIST_FILE, in full.
   Inline code (python -c, node -e) is not a script run: the inline-code
   reader below judges it under Rule A instead.
E. A subagent whose own definition carries a READ_ONLY_HEADING section may
   call only the read tools in READ_ONLY_READ_TOOLS and a shell not started
   on a terminal, and that shell may run only the commands the section
   lists. The call may carry no tool_input key outside READ_ONLY_SHELL_KEYS
   and no working directory outside the project, missing, or in or below a
   folder that holds a .git or any entry named HEAD, which git may take for a
   repository of its own. A linked worktree of the project's own repository
   is the one .git that passes.
   A command is first held to READ_ONLY_CHARACTERS, with `2>/dev/null` and
   `2>&1` the only redirects, so no quote, escape, expansion, separator or
   pipe reaches the lexer. Every resulting command has to match a listed
   pattern, and no word, nor any comma-separated part of one, may hold a `$`,
   a backslash, a brace expansion or a git output option, open with `@` or
   with a zsh negated glob, or be PowerShell's `--%`. A git command has to
   open with `git --no-pager`, whatever the list says, because git on a
   terminal pipes its output into a pager whose `!` runs any command. gh may
   not open a browser, name a URL, take a repository other than OWNER/REPO,
   run a --jq or --template expression, or poll with --watch, which waits
   with no upper bound, and on the codex format no gh
   command runs at all, because gh has no flag that keeps its pager off and
   Codex can type into a terminal through write_stdin, which the hook never
   sees (READ_ONLY_PAGER_REASON). Any exception while
   lexing or matching denies, the one rule where a parse failure does. The
   rule applies when any definition the name resolves to is read-only, a
   plugin's installed copy included, and an unreadable one counts as
   read-only. The generator writes that section from the canonical
   `readonly: true` marker into every format, so one rule covers them all.
F. The main thread may not start a shell, an interpreter or an editor that
   waits for typed input: one handed no script, no inline code and no piped
   or heredoc input, one whose flag keeps it waiting after its inline code,
   and any full-screen editor (_WAITING_PROGRAMS). Codex's write_stdin types
   into a running terminal without a PreToolUse event, so the gate never sees
   what is typed there.

Rules A, C, D and F deny only once the caller is positively identified as the
main thread, and rules B and E only once it is positively identified as a
subagent. A format whose payload carries nothing that could identify the
caller (currently Copilot, and a runner envelope with no is_subagent, see
_caller_identity) is left ungated rather than guessed at: denying blind risks
blocking a legitimate subagent as often as it blocks the main thread, and an
agent that cannot edit cannot work at all.

The output shape is picked with --format:

  claude, codex   PreToolUse JSON on stdout, exit 0
  copilot         flat permission JSON on stdout, exit 0
  plain           reason on stderr, exit 2

Claude Code, Codex and Copilot each run the starter directly with their own
format. The plain format is the runner contract described at
https://github.com/Lukk17/agent-standards/blob/master/docs/hooks-contract.md,
which the OpenCode and Kilo Code plugin uses: one envelope on stdin, exit 2 to
deny.

Allowing prints nothing and exits 0 in every format. Any parse error, missing
key, or unexpected payload also allows: a broken gate must never break a
session. The one deliberate exception is the repository-boundary helpers
(_resolves_inside_repo, _path_exists_in_repo, _contains_repo): a path they
cannot resolve fails toward True, which denies rather than allows, because
the whole point of those helpers is to decide what Rule A protects. A write
the gate recognises but cannot place (nesting past _MAX_NESTING, code piped
from a program whose output it cannot read, an unreadable sourced file, a
process spawned from inline code) is treated the same way and denies, and
so is a command Rule E cannot lex, because a read-only agent's shell is held
to a list and a command the gate cannot read matches nothing on it, and a
working directory Rule E cannot resolve, because the gate cannot tell which
repository a command run there would read.

Rule A protects a project, not the whole filesystem, and the boundary is
every root in _roots(): the process working directory, the project root the
payload names in its cwd field, and the project the gate itself sits in,
three folders up from <project>/.agents/hooks/preflight-gate/ or
<project>/.opencode/hooks/preflight-gate/. That last one
counts only while it really is a project. The user-level install in
docs/GLOBAL_SETUP.md puts the gate in ~/.config/agents/hooks/preflight-gate,
which _install_root() maps to the home directory, so it is dropped there, and a
Claude Code plugin copy has no install root at all, so only the project the
session is in stays protected.

Rule A exempts exactly one path, TASK_LIST_NAME at the project root. The main
thread owns the task list, so it keeps writing that one file directly.

Arguments are scanned by hand rather than with argparse, because argparse
exits 2 on a usage error and 2 is the deny code in the plain format (see
docs/hooks-contract.md).
"""

import ast
import base64
import binascii
import fnmatch
import functools
import io
import json
import os
import re
import shlex
import stat
import sys
from pathlib import Path, PurePosixPath
from typing import AbstractSet, Any, Callable, Dict, FrozenSet, List, NamedTuple, Optional, Set, TextIO, Tuple

EDIT_TOOLS = {
    "edit",
    "write",
    "multiedit",
    "notebookedit",
    "create",
    "update",
    "str_replace_editor",
    "apply_patch",
    "applypatch",
}

SHELL_TOOLS = {"bash", "shell", "powershell", "pwsh", "terminal", "run_command"}

# Read-only tools the main thread always keeps. These never write files, so
# the gate allows them before any write or script-run analysis runs.
MAIN_THREAD_READ_TOOLS = {
    "read",
    "glob",
    "grep",
    "list",
    "list_files",
    "search",
    "glob_files",
    "read_mcp_resource",
    "list_mcp_resources",
    "list_mcp_resource_templates",
}

# apply_patch carries no path key at all: Codex's own matcher in
# .codex/config.toml names it as a distinct tool from Edit/Write, and its
# call arguments are a patch body, not a file path.
APPLY_PATCH_TOOLS = {"apply_patch", "applypatch"}

PATH_KEYS = ("file_path", "filePath", "path", "notebook_path", "notebookPath")

COMMAND_KEYS = ("command", "cmd", "script")

# Every header apply_patch's own custom diff format and a standard unified or
# git diff use to name a file a patch adds, changes, deletes, or moves, on
# either side of the move. Every string value in the tool call is searched
# rather than one named key (docs/agent-compatibility.md "How the write rule
# reads a command"). Codex trims each line before it matches a file header
# (codex-rs/apply-patch/src/streaming_parser.rs at rust-v0.166.0), so blanks
# may lead one, any Unicode blank as Rust's str::trim reads it. It trims only
# the end of a Move to line (`line.trim_end()`), so blanks may not lead that.
# A name is read up to its last non-blank character, or as the blanks alone
# when it has nothing else, in time linear in the line: a lazy name followed
# by trailing blanks took quadratic time on a long run of blanks.
_PATCH_NAME = r"(?P<{}>.*\S|[^\S\n]+?)[^\S\n]*$"
_APPLY_PATCH_FILE_RE = re.compile(
    r"^[^\S\n]*\*\*\* (?:Update|Add|Delete) File: " + _PATCH_NAME.format("named")
    + r"|^\*\*\* Move to: " + _PATCH_NAME.format("moved")
    + r"|^\+\+\+ b/" + _PATCH_NAME.format("unified")
    + r"|^--- a/" + _PATCH_NAME.format("source")
    + r"|^rename (?:from|to) " + _PATCH_NAME.format("renamed"),
    re.MULTILINE,
)

# Formats whose payload names a fetch or search tool the gate recognises.
# Claude Code's tools are confirmed as WebFetch and WebSearch. Codex has no
# confirmed equivalent name (see AGENTS.md), so it stays out of this set
# until one is verified; adding it here is the whole follow-up once it is.
RESEARCH_FORMATS = frozenset({"claude"})
RESEARCH_TOOLS = {"webfetch", "websearch"}

FORMATS = ("claude", "codex", "copilot", "plain")

# Runner envelope versions this gate understands (docs/hooks-contract.md). A
# plain envelope naming any other version is allowed unread.
CONTRACTS = frozenset({3})

# The one file Rule A never protects, at the project root only. The main
# thread keeps the task list itself, so .agents/hooks/task-list-sync/task_list_sync.py and
# the model both write it without delegating.
TASK_LIST_NAME = "tasks.md"


class AgentTree(NamedTuple):
    directory: str
    extension: str


AGENT_TREES = (
    AgentTree(".claude/agents", ".md"),
    AgentTree(".agents/agents", ".md"),
    AgentTree(".codex/agents", ".toml"),
    AgentTree(".github/agents", ".agent.md"),
    AgentTree(".opencode/agents", ".md"),
    AgentTree(".kilo/agents", ".md"),
)

# Where the user-level install in docs/GLOBAL_SETUP.md keeps the gate's
# directory, relative to the home directory, and the agent trees that install
# writes there besides ~/.claude/agents: the shared OpenCode-format tree, and the
# Codex and Copilot trees under CODEX_HOME and COPILOT_HOME.
GLOBAL_INSTALL_DIRECTORY = (".config", "agents")

# The gate sits in <install>/hooks/preflight-gate/, where <install> is a
# project's .opencode or .agents, or the user-level ~/.config/agents above.
HOOKS_DIRECTORY_NAME = "hooks"
PROJECT_INSTALL_DIRECTORY_NAMES = frozenset({".opencode", ".agents"})

GLOBAL_AGENT_TREES = (
    AgentTree(".config/agents/agents", ".md"),
    AgentTree(".config/codex/agents", ".toml"),
    AgentTree(".config/copilot/agents", ".agent.md"),
)

# The trees each --format reads its own definitions from, looked at before
# every other tree, so Rule B judges the file the calling agent actually runs.
FORMAT_AGENT_TREES = {
    "claude": (".claude/agents",),
    "codex": (".codex/agents", ".config/codex/agents"),
    "copilot": (".github/agents", ".config/copilot/agents"),
    "plain": (".agents/agents", ".opencode/agents", ".kilo/agents", ".config/agents/agents"),
}

# Claude Code names a plugin's subagent `<plugin>:<name>` and installs the
# plugin under its configuration directory, CLAUDE_CONFIG_DIR or ~/.claude, at
# plugins/cache/<marketplace>/<plugin>/<version>/agents/<name>.md (measured
# on Claude Code 2.1.314 with a fake HOME and with CLAUDE_CONFIG_DIR set). An
# agent-<name> plugin of this repository's marketplace has the agent file at
# the version folder's root instead, <version>/<name>.md, and is named
# `agent-<name>:<name>` (measured on Claude Code 2.1.323).
CLAUDE_CONFIG_ENVIRONMENT = "CLAUDE_CONFIG_DIR"
CLAUDE_HOME_DIRECTORY = ".claude"
CLAUDE_PLUGIN_CACHE = ("plugins", "cache")
PLUGIN_AGENT_FOLDERS = (("agents",), ())
PLUGIN_AGENT_SEPARATOR = ":"

FRONT_MATTER_SKILLS_RE = re.compile(r"^skills:[ \t]*(.*)$")
SKILLS_HEADING_RE = re.compile(r"^#{1,6}[ \t]+.*\bskills\b", re.IGNORECASE)
LIST_ITEM_RE = re.compile(r"^[ \t]*[-*][ \t]+\S")

RULE_A_REASON = (
    "PREFLIGHT: the main thread may not write files directly. Delegate this "
    "change to a subagent that owns the area, name the skills it must load, and let "
    "it make the edit. Blocked target: {target}"
)

RULE_B_REASON = (
    "PREFLIGHT: subagent '{agent}' declares no skills in its definition, so it is not "
    "a specialist. Spawn a subagent that declares the skills the task needs and "
    "delegate the work to it."
)

RULE_E_REASON = (
    "PREFLIGHT: subagent '{agent}' is read-only. It may only read, search and list files, "
    "and run the shell commands its definition lists under '{heading}': {allowed}. "
    "Return anything else to the caller as a proposed command. Blocked: {blocked}"
)

# Rule E reads its allowlist from the definition text itself, the way Rule B
# reads the skills list, so every generated format carries it the same way:
# the Claude, OpenCode and Copilot bodies, and the Codex developer_instructions.
READ_ONLY_HEADING = "Read-only shell"
READ_ONLY_HEADING_RE = re.compile(r"^#{1,6}[ \t]+" + re.escape(READ_ONLY_HEADING) + r"[ \t]*$", re.IGNORECASE)
READ_ONLY_ITEM_RE = re.compile(r"^[ \t]*[-*][ \t]+`([^`]+)`[ \t]*$")
# A fence opening or closing a code block, inside which a heading is example
# text rather than the generator's section.
READ_ONLY_FENCE_RE = re.compile(r"^ {0,3}(?:`{3,}|~{3,})")
# A word bash would still expand into something else: brace expansion turns
# `{--output=x,}` into `--output=x`.
READ_ONLY_BRACE_RE = re.compile(r"\{[^{}]*(?:,|\.\.)[^{}]*\}")
# The tools that start another agent. A read-only agent may not hand its work
# to one that can write.
READ_ONLY_SPAWN_TOOLS = frozenset({"task", "agent"})
# gh opens a browser with --web or its short form -w, alone, in a cluster, or
# handed a value, as pflag reads `-w=true` and `-cw=1` too.
READ_ONLY_GH_WEB_RE = re.compile(r"^(?:--web(?:=.*)?|-[A-Za-z]*w(?:[A-Za-z]*|=.*))$")
# gh's -R and --repo take [HOST/]OWNER/REPO, and a host part, like a URL
# argument, sends the request to a server the caller names
# (https://cli.github.com/manual/gh_pr_view). A read-only agent may hand them
# OWNER/REPO and nothing else, which also refuses an scp-style git@host:o/r.
READ_ONLY_GH_REPO_SHORT_RE = re.compile(r"^-[A-Za-z]*R(?P<value>.*)$")
READ_ONLY_GH_REPO_VALUE_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
# gh runs a caller's expression with --jq or -q, and --template or -t, alone,
# in a cluster, or handed a value. go-gh compiles a jq expression with
# gojq.WithEnvironLoader(os.Environ) (pkg/jq/jq.go at go-gh v2.13.0, which gh
# 2.89.0 pins), so `env` and `$ENV` print the whole environment. A template
# has no environment function, and is denied with it so that neither flag
# carries code. A cluster stops at -R, whose value follows it, so
# `-Rowner/test` stays a repository.
READ_ONLY_GH_EXPRESSION_RE = re.compile(r"^(?:--(?:jq|template)(?:=.*)?|-[A-QS-Za-z]*[qt].*)$")
# gh pr checks --watch polls every interval until no check is pending, with no
# upper bound and no short form (checksRun in pkg/cmd/pr/checks/checks.go at gh
# v2.89.0), so a check stuck in the queue would hold the shell call open.
READ_ONLY_GH_WATCH_RE = re.compile(r"^--watch(?:=.*)?$")
# A pager is a shell: `less` runs any command typed after `!`. git pipes its
# output into one on a terminal unless told otherwise, and `--no-pager` sets
# use_pager to 0 before the subcommand's own pager choice is read, so neither
# pager.<cmd> nor core.pager can start one (handle_options and
# commit_pager_choice in git.c at v2.43.0; measured on git 2.43.0 under a
# pseudo-terminal: `git log` and `git show` started GIT_PAGER, `git --no-pager
# log`, `diff`, `show` and `status` did not, pager.status=true included).
# Rule E therefore takes git only as `git --no-pager <subcommand>`, on every
# format, so one spelling holds everywhere. The long form alone is accepted.
READ_ONLY_GIT_NO_PAGER = "--no-pager"
# gh starts $GH_PAGER, its `pager` setting or $PAGER whenever stdout is a
# terminal, `pr view --json` included, and offers no flag that turns it off
# (`gh help environment` and StartPager in pkg/iostreams/iostreams.go at gh
# v2.89.0). Only an environment prefix or a written config would, and Rule E
# refuses both. Claude Code, OpenCode and Kilo Code hand the gate the call's
# `tty` key, which Rule E denies, but Codex hands its hook the command alone
# and its write_stdin types into a terminal without a PreToolUse call, so on
# the codex format a read-only agent runs no gh command at all. Codex sets
# GH_PAGER to cat for each command (UNIFIED_EXEC_ENV in process_manager.rs at
# rust-v0.166.0), but its shell snapshot, on by default, sources the user's
# login-shell exports and re-exports only the configured overrides after
# them, so a GH_PAGER the user exports still reaches gh.
READ_ONLY_PAGER_FORMATS = frozenset({"codex"})
READ_ONLY_PAGER_REASON = {
    "git": "{words} (run git as git --no-pager <subcommand>: on a terminal git pipes its output into a pager, whose ! runs any command)",
    "gh": (
        "{words} (gh has no flag that keeps its pager off, and Codex can type into a terminal "
        "the gate never sees, so a read-only agent on Codex runs no gh command: return it to the caller)"
    ),
}
# Rule E reads a command only once every character in it is one a listed
# read-only command needs, so no quote, escape, expansion, glob, brace,
# separator, redirect or non-ASCII character reaches the lexer at all: a word
# character, a blank, a newline between commands, and the two literal stream
# redirects below. No quote is accepted either, because a quoted span is read
# differently by every shell an agent may run, so a git format string spells
# a space %x20 and a newline %n instead.
READ_ONLY_CHARACTERS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 \t._/:=,@^~%+-\n"
)
READ_ONLY_STREAM_REDIRECTS = ("2>/dev/null", "2>&1")
READ_ONLY_BLANKS = " \t\n"
# PowerShell's stop-parsing token, after which the rest of the line reaches the
# program unparsed but with cmd-style %VAR% expansion.
READ_ONLY_STOP_PARSING = "--%"
# The tool_input keys a read-only shell call may carry. Any other key can move
# the command or change the shell that runs it, which no check of the command
# text sees: `workdir` on OpenCode 1.19.5 and Kilo Code 7.8.18, and `workdir`,
# `shell` and `login` on Codex's exec_command. Claude Code 2.1.314 sends
# command, description, timeout and run_in_background, OpenCode and Kilo Code
# command, description and timeout, and Codex's hook payload command alone.
READ_ONLY_SHELL_KEYS = frozenset(
    {"command", "cmd", "description", "timeout", "yield_time_ms", "max_output_tokens", "run_in_background"}
)
# Keys a read-only shell call may carry only when they are null or false: a
# terminal, whose later input arrives through a tool call carrying no command
# (Codex's write_stdin), and Claude Code's sandbox override.
READ_ONLY_SHELL_OFF_KEYS = frozenset({"tty", "dangerouslyDisableSandbox"})
# The only tools a read-only subagent may call besides its shell: reading,
# searching and listing files, and loading a skill's own text, under each
# agent's name for them. Everything else denies, an MCP tool included.
READ_ONLY_READ_TOOLS = frozenset(
    {
        "read",
        "grep",
        "glob",
        "list",
        "ls",
        "view",
        "search",
        "glob_files",
        "list_files",
        "read_file",
        "list_dir",
        "grep_files",
        "skill",
    }
)

RULE_C_REASON = (
    "PREFLIGHT: the main thread may not run web research directly. Spawn a "
    "subagent that owns the area to fetch or search and report back, then "
    "continue from its findings. Blocked tool: {tool}"
)

RULE_D_REASON = (
    "PREFLIGHT: the main thread may not run a script or a module directly, because the "
    "gate cannot see what it writes. Delegate the run to a subagent that owns the area, "
    "or run one of the read-only checks in MAIN_THREAD_ALLOWLIST in "
    ".agents/hooks/preflight-gate/gate_rules.py or in the project's main-thread-allowlist.txt. "
    "Blocked command: {command}"
)

RULE_F_REASON = (
    "PREFLIGHT: the main thread may not start a shell, an interpreter or an editor that "
    "waits for typed input, because the gate never sees what is typed into it. Run the "
    "command itself, pass the code with -c or -e, or delegate the work to a subagent "
    "that owns the area. Blocked command: {command}"
)

class AllowedCheck(NamedTuple):
    """A built-in read-only check: the words it starts with and the only options it may carry.

    Any option outside `switches` (no value) and `valued` (a value, attached
    or following) denies. `operands` says whether a bare word may follow,
    and `inside` requires every such word to name a path in the repository.
    """

    words: Tuple[str, ...]
    switches: AbstractSet[str] = frozenset()
    valued: AbstractSet[str] = frozenset()
    operands: bool = True
    inside: bool = False


# pytest options that only select, report to the terminal, or stop early.
# Everything that loads a plugin, a configuration file, a root directory or a
# conftest from elsewhere, sets the temporary base, writes a report, or
# imports a warning category (-W) is left out and so denies.
_PYTEST_SWITCHES = frozenset(
    {
        "-q",
        "--quiet",
        "-v",
        "--verbose",
        "-x",
        "--exitfirst",
        "-s",
        "-l",
        "--showlocals",
        "--lf",
        "--last-failed",
        "--ff",
        "--failed-first",
        "--nf",
        "--new-first",
        "--sw",
        "--stepwise",
        "--co",
        "--collect-only",
        "--no-header",
        "--no-summary",
        "--strict-markers",
        "--runxfail",
    }
)
_PYTEST_VALUED = frozenset({"-k", "-m", "-r", "--tb", "--maxfail", "--durations", "--capture", "--color", "--deselect", "--ignore"})

# Rule D's built-in allowlist: the read-only checks the main thread may run
# itself, each with the exact options it may carry. The first word is a
# program compared by name once interpreter spellings fold together, so
# python3, python3.13 and py are all python (see _PROGRAM_ALIASES). A program
# spelled with a path is a different program and matches no entry here. git
# has no entry: git is judged by what it writes, like any other command, and
# never counts as a script run except where it runs one of its own. An entry
# exempts a command from Rule D only: a redirect or a write inside it is
# still Rule A's to judge.
MAIN_THREAD_ALLOWLIST = (
    AllowedCheck(("python", "-m", "pytest"), _PYTEST_SWITCHES, _PYTEST_VALUED, inside=True),
    AllowedCheck(("node", "--check")),
    AllowedCheck(("bash", "-n")),
)

# A project extends the allowlist without touching this file, which an update
# overwrites: one entry per line in this file at the project root, split into
# words on whitespace, with blank lines and lines starting with # ignored. A
# word holding a slash is a path and matches the file it names from where the
# command starts, and the first word is compared that way too. No entry
# applies to a command that changes directory, so a `cd` cannot make it name
# a different file. A trailing ANY_ARGUMENTS accepts any
# further arguments, and without it the command has to end where the entry
# ends. Those arguments include a tool's own options, such as -C, -f,
# --prefix or --manifest-path, which can point the run at another folder or
# file: an accepted limit, listed under "What the gate cannot place" in
# docs/agent-compatibility.md. It sits at
# the root rather than under .agents/, which consumers import whole, so an
# import neither ships one project's entries nor overwrites another's. The main
# thread cannot write it, because Rule A protects it like any project file.
# That holds only for the gate's own working directory and its install root,
# so the file is read from those two alone and never from the payload's cwd:
# Codex reports the workdir the main thread chose for the call there, and a
# folder outside the project, where the main thread may write, would
# otherwise bring an allowlist of its own (see _allowlist_roots).
ALLOWLIST_FILE = "main-thread-allowlist.txt"
ANY_ARGUMENTS = "..."


def _as_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _tool_name(payload: Dict[str, Any]) -> str:
    for key in ("tool_name", "toolName"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value.strip().lower()
    return ""


def _tool_input(payload: Dict[str, Any]) -> Dict[str, Any]:
    for key in ("tool_input", "toolArgs", "toolInput", "tool_args"):
        value = payload.get(key)
        if isinstance(value, dict):
            return value
    return {}


# One of "subagent", "main_thread", or "unknown". "unknown" means this
# format's payload carries nothing that could tell a subagent from the main
# thread, so none of the six rules may fire: a positive identification is
# required to deny, per the module docstring.
_SUBAGENT = "subagent"
_MAIN_THREAD = "main_thread"
_UNKNOWN = "unknown"
_COPILOT_CLI_MARKER = "COPILOT_CLI"


def _caller_identity(payload: Dict[str, Any], fmt: str, flag: bool) -> str:
    if flag:
        return _SUBAGENT

    if fmt == "claude" and os.environ.get(_COPILOT_CLI_MARKER) and "transcript_path" not in payload:
        # The Copilot CLI also runs the .claude/settings.json hooks, handing
        # them a Claude-shaped payload with no agent_id for a subagent and a
        # main thread alike, so on that host the absence proves nothing.
        # Claude Code always sends transcript_path and Copilot never does, so
        # a marker inherited by a Claude Code session leaves it identified.
        return _UNKNOWN

    if fmt in ("claude", "codex"):
        # Both formats document agent_id as present only inside a subagent
        # call (see AGENTS.md "Required opening move"), so its absence here
        # positively identifies the main thread rather than leaving it unknown.
        agent_id = payload.get("agent_id")
        return _SUBAGENT if isinstance(agent_id, str) and agent_id.strip() else _MAIN_THREAD

    if fmt == "copilot":
        # Copilot's own preToolUse payload carries no agent_id equivalent,
        # and its wiring in .github/hooks/preflight.json never passes
        # --subagent, so this surface cannot identify the caller at all.
        return _UNKNOWN

    # "plain": the runner envelope (docs/hooks-contract.md) sets is_subagent
    # only once it has positively placed the session, and leaves it out when
    # the lookup failed, so anything but a real boolean is unknown.
    subagent = payload.get("is_subagent")

    if subagent is True:
        return _SUBAGENT

    return _MAIN_THREAD if subagent is False else _UNKNOWN


def _agent_type(payload: Dict[str, Any]) -> str:
    for key in ("agent_type", "agentType", "subagent_type", "agent"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


# The project root the payload named, or None while no payload has been read.
# Claude Code, Codex and the runner envelope all send the open project as cwd,
# and it is the only root that still names the project once the gate is
# installed under the user's home directory instead of inside a project. Set
# only through _decide, which clears it again once the call has been decided.
_PAYLOAD_ROOT: Optional[Path] = None

# The Claude Code locations Rule A protects on the claude format besides the
# project: the folders that decide what runs and what an agent is. Set only
# through _decide, like _PAYLOAD_ROOT, and empty for every other format.
_PROTECTED_FOLDERS: List[Path] = []
_PROTECTED_SETTINGS: List[Path] = []
_PROTECTED_PROFILES: List[Path] = []
CLAUDE_FORMAT = "claude"
CLAUDE_USER_AGENTS = "agents"
PLUGIN_ROOT_ENVIRONMENT = "CLAUDE_PLUGIN_ROOT"
PLUGIN_DATA_ENVIRONMENT = "CLAUDE_PLUGIN_DATA"
PROTECTED_CONFIG_FOLDERS = ("plugins", "agents")
PROTECTED_SETTINGS_GLOB = "settings*.json"
PROTECTED_SETTINGS_NAMES = ("settings.json", "settings.local.json")

# The PowerShell profile files and module folders of the user, which PowerShell
# loads before a hook command runs, protected on the claude format beside the
# gate's own folder (docs/agent-compatibility.md, "Known limits of Rule A").
PROFILE_GLOB = "*profile*.ps1"
PROFILE_NAMES = ("profile.ps1", "Microsoft.PowerShell_profile.ps1", "Microsoft.VSCode_profile.ps1", "Microsoft.PowerShellISE_profile.ps1")
WINDOWS_PROFILE_FOLDERS = ("PowerShell", "WindowsPowerShell")
POWERSHELL_FOLDER = "powershell"
MODULES_FOLDER = "Modules"
DOCUMENTS_FOLDER = "Documents"
DOCUMENTS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
DOCUMENTS_VALUE = "Personal"
XDG_CONFIG_ENVIRONMENT = "XDG_CONFIG_HOME"
XDG_DATA_ENVIRONMENT = "XDG_DATA_HOME"
DEFAULT_CONFIG_HOME = (".config",)
DEFAULT_DATA_HOME = (".local", "share")
POWERSHELL_PROGRAMS = ("pwsh", "pwsh.exe", "powershell", "powershell.exe")
MODULE_PATH_ENVIRONMENT = "PSModulePath"
PROGRAM_FILES_ENVIRONMENT = "ProgramFiles"
WINDOWS_ALL_USERS_MODULES = (("PowerShell", MODULES_FOLDER), ("WindowsPowerShell", MODULES_FOLDER))
UNIX_ALL_USERS_MODULES = ("/usr/local/share/powershell/Modules",)

# The interpreters every hook command picks from (tools/plugin_model.py), which
# Rule A keeps a main-thread write from creating or replacing in a PATH folder
# on every format, beside the running interpreter's own install when the user
# can write there.
INTERPRETER_NAMES = ("python3", "python", "py")
DEFAULT_PATHEXT = (".com", ".exe", ".bat", ".cmd", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msc", ".ps1", ".py", ".pyw")
LAUNCHER_SETTINGS = "py.ini"
LOCAL_APPDATA_ENVIRONMENT = "LOCALAPPDATA"
ROAMING_APPDATA_ENVIRONMENT = "APPDATA"
INSTALL_MANAGER_FOLDER = "Python"
INSTALL_MANAGER_SETTINGS = "PyManager.json"
_PATH_FOLDERS: List[Path] = []
_INTERPRETER_HOMES: List[Path] = []
_INTERPRETER_FILES: List[Path] = []


def _payload_root(payload: Dict[str, Any]) -> Optional[Path]:
    """The project root the payload's cwd names, kept exactly as sent, or None.

    A blank at either end is part of the folder name, so it is never trimmed:
    `/x/project ` is a different folder from `/x/project`. Rule E's
    _read_only_location_blocked likewise keeps a non-blank cwd exactly as
    sent, but denies a blank-only or non-string one, where this returns None.
    """
    value = payload.get("cwd")

    if not isinstance(value, str) or not value.strip():
        return None

    try:
        return _native_path(value)
    except (OSError, ValueError):
        return None


# What a Rule A denial names for an edit path key whose value is neither a
# string nor null, which the gate cannot place.
_UNREADABLE_PATH_TARGET = "edit path (a path value that is not a string)"


def _unreadable_path(tool_input: Dict[str, Any]) -> bool:
    """True when a path key holds a value that is neither a string nor null, which a host may still turn into a path."""
    return any(not isinstance(tool_input.get(key), (str, type(None))) for key in PATH_KEYS)


def _direct_targets(tool_input: Dict[str, Any]) -> List[str]:
    """Every path the edit tool's path keys hold, exactly as sent, blanks included.

    Every key is read, because the gate does not know which one a host
    writes through when a call carries more than one.
    """
    return [value for key in PATH_KEYS if isinstance(value := tool_input.get(key), str) and value.strip()]


def _placements(value: str) -> List[str]:
    """A path as sent and, when a blank sits at either end, trimmed as well.

    A host that hands the value to the file system as sent keeps each blank
    as part of a name, so `/tmp/l ` is a link beside `/tmp/l` and ` /../x`
    is relative, while a host that trims first writes the trimmed path. Both
    readings are placed, and either one inside the repository denies.
    """
    trimmed = value.strip()

    return [value] if trimmed in (value, "") else [value, trimmed]


def _apply_patch_body(tool_input: Dict[str, Any]) -> str:
    """Every top-level string value in an apply_patch call, concatenated."""
    return "\n".join(value for value in tool_input.values() if isinstance(value, str))


def _apply_patch_candidates(tool_input: Dict[str, Any]) -> List[str]:
    """Every file path named in an apply_patch call's own file headers."""
    body = _apply_patch_body(tool_input)

    return [
        next(value for value in match.groups() if value)
        for match in _APPLY_PATCH_FILE_RE.finditer(body)
    ]


# Shell analysis. Rule A has to hold through the shell as well as through the
# edit tools, so a command is lexed the way a shell reads it (quotes,
# redirections, heredoc bodies, separators) and each resulting command is
# matched against a table of programs that write files. A regex over the raw
# string cannot do this: it misses `sed -i "s|a|b|" f.sh`, whose script holds
# the pipe character, and it fires on `git commit -m "fix > a.py"`, whose
# redirection is quoted prose.

_MAX_NESTING = 3

# Whether the command being read changes directory anywhere. The gate follows
# no directory change: every round of following cd, pushd, popd and their
# kin found another way for the shell to land somewhere the text did not say.
# So a command that changes directory in any spelling, at any depth, or
# carries a word the gate cannot rule out as one, has every relative write
# target unplaceable, which denies, and no allowlist entry applies to it. An
# absolute target is still placed. Set only through _shell_targets, which
# reads the command a second time once a first reading has set it.
_CHANGES_DIRECTORY = False

# The folders the command starts in: a shell call's own workdir, or None for
# every root. Set only through _shell_targets.
_START_BASES: Optional[Tuple[Path, ...]] = None

_QUOTED_LITERAL_RE = re.compile(r"""['"]([^'"]*)['"]""")
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z_0-9]*=")

# Environment variables that change which program, library, configuration,
# repository or directory a command uses: git's own configuration and
# repository location, the pagers and editors git starts, a preloaded library
# or interpreter option, a shell start-up file, the program search path, a
# test runner's own options, the temporary directory a runner writes under,
# and the CDPATH a `cd` looks a plain name up in. A command run with one of
# them set is not the command its words spell, so the gate cannot place it. Names compare without case, because
# Windows reads them that way.
_UNPLACEABLE_ENVIRONMENT = frozenset(
    {
        "CDPATH",
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_COMMON_DIR",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_EXTERNAL_DIFF",
        "GIT_PAGER",
        "GIT_EDITOR",
        "GIT_SEQUENCE_EDITOR",
        "GIT_SSH",
        "GIT_SSH_COMMAND",
        "GIT_ASKPASS",
        "SSH_ASKPASS",
        "GIT_EXEC_PATH",
        "GIT_TEMPLATE_DIR",
        "GIT_PROXY_COMMAND",
        "PAGER",
        "MANPAGER",
        "LESSOPEN",
        "LESSCLOSE",
        "EDITOR",
        "VISUAL",
        "HOME",
        "USERPROFILE",
        "XDG_CONFIG_HOME",
        "NODE_OPTIONS",
        "NODE_PATH",
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "PYTHONUSERBASE",
        "PYTHONEXECUTABLE",
        "PYTHONPLATLIBDIR",
        "PYTHONBREAKPOINT",
        "PYTHONPYCACHEPREFIX",
        "PYTHONINSPECT",
        "PYTEST_ADDOPTS",
        "PYTEST_PLUGINS",
        "PYTEST_DEBUG_TEMPROOT",
        "PERL5OPT",
        "PERL5LIB",
        "PERLLIB",
        "PERL5DB",
        "RUBYOPT",
        "RUBYLIB",
        "BASH_ENV",
        "ENV",
        "SHELLOPTS",
        "BASHOPTS",
        "PS4",
        "PROMPT_COMMAND",
        "JAVA_TOOL_OPTIONS",
        "_JAVA_OPTIONS",
        "JDK_JAVA_OPTIONS",
        "DOTNET_STARTUP_HOOKS",
        "DOTNET_ADDITIONAL_DEPS",
        "PATH",
        "PATHEXT",
        "COMSPEC",
        "TMPDIR",
        "TEMP",
        "TMP",
        "PSMODULEPATH",
    }
)
# Read by the py launcher and the Python install manager when a later session
# starts, but set by every virtual environment's activation script, so only a
# setting that outlives the command counts.
_PERSISTENT_ONLY_ENVIRONMENT = frozenset({"VIRTUAL_ENV"})
# The trailing four are what the Windows py launcher and the Python install
# manager read to choose the Python they start (docs/agent-compatibility.md,
# "Known limits of Rule A").
_UNPLACEABLE_ENVIRONMENT_PREFIXES = ("GIT_CONFIG", "GIT_TRACE", "LD_", "DYLD_", "BASH_FUNC_", "COR_", "CORECLR_", "PY_PYTHON", "PYLAUNCHER_", "_PYLAUNCHER_", "PYTHON_MANAGER_")
_UNPLACEABLE_ENVIRONMENT_TARGET = "environment variable (a setting that changes which program or file a command uses)"
# Builtins that set a shell variable for the rest of the shell and its children.
_POSIX_DECLARATIONS = {"export", "declare", "typeset", "readonly", "local"}
_PS_ENVIRONMENT_RE = re.compile(r"^env:[\\/]*(?P<name>[\w()]+)", re.IGNORECASE)
_PS_ENVIRONMENT_SETTERS = {"set-item", "new-item", "set-content", "add-content", "copy-item", "move-item", "rename-item"}
_VERSIONED_TOOL_RE = re.compile(r"^(python|pypy|ipython|node|php|ruby|perl|awk|gawk|lua|julia|tclsh)[0-9.]*$")
# Programs every rule reads as another, because they take the same options
# and run the same code.
_SAME_PROGRAM = {"pypy": "python", "ipython": "python"}
# perl and ruby switches that take the rest of their cluster as a value,
# and the ones that take only the digits after them.
_PERLISH_REST_SWITCHES = frozenset("eEIMmFxdDVCr")
# Switches followed by an optional number: perl's -l and -0, and ruby's
# warning and safe levels -W and -T, which take none in perl.
_PERLISH_DIGIT_SWITCHES = frozenset("l0WT")

_ESCAPABLE = set(" \t\"'\\;|&<>()$`")

_SED_TOOLS = {"sed", "gsed", "ssed"}
_AWK_TOOLS = {"awk", "gawk", "mawk", "nawk"}
_PERLISH_TOOLS = {"perl", "ruby"}
_INPLACE_TOOLS = _SED_TOOLS | _AWK_TOOLS | _PERLISH_TOOLS

_AWK_VALUE_FLAGS = {
    "-v",
    "--assign",
    "-f",
    "--file",
    "-F",
    "--field-separator",
    "-i",
    "--include",
    "--source",
}
_PERLISH_VALUE_FLAGS = {"-e", "-E", "-I", "-r", "-F", "-m", "-M"}

_INLINE_CODE_TOOLS = {
    "python",
    "py",
    "node",
    "nodejs",
    "bun",
    "deno",
    "ruby",
    "perl",
    "php",
    "lua",
    "luajit",
    "rscript",
    "r",
    "julia",
}
# -E is inline code only to these two. To python it means ignore the environment.
_UPPER_E_CODE_TOOLS = {"perl", "julia"}

_INLINE_CODE_FLAGS = ("-c", "--command", "-e", "--eval", "-p", "--print", "-r")

_WRITE_MODES = {
    "w",
    "wb",
    "wt",
    "w+",
    "w+b",
    "wb+",
    "a",
    "ab",
    "at",
    "a+",
    "a+b",
    "ab+",
    "x",
    "xb",
    "xt",
    "x+",
    "r+",
    "r+b",
    "rb+",
}

_COPY_TOOLS = {"cp", "mv", "install", "ln", "rsync", "copy", "move"}
_COPY_VALUE_FLAGS = {
    "-t",
    "--target-directory",
    "-S",
    "--suffix",
    "-m",
    "--mode",
    "-o",
    "--owner",
    "-g",
    "--group",
    "--backup",
    "-e",
    "--exclude",
}
_TRUNCATE_VALUE_FLAGS = {"-s", "--size", "-r", "--reference", "-o", "--io-blocks"}
_PATCH_VALUE_FLAGS = {
    "-p",
    "-i",
    "--input",
    "-o",
    "--output",
    "-d",
    "--directory",
    "-B",
    "--prefix",
    "-D",
    "-F",
    "-r",
    "--reject-file",
    "-z",
    "--suffix",
}
_PATCH_CHECK_FLAGS = {"--dry-run", "--check"}

_GIT_VALUE_FLAGS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}
_GIT_TREE_SUBCOMMANDS = {"checkout", "restore"}
# Only checkout switches branches, so only checkout is ambiguous between a
# branch/revision and a pathspec. restore has no branch semantics at all: a
# bare restore operand is always a file, existing or not.
_GIT_AMBIGUOUS_SUBCOMMANDS = {"checkout"}
_GIT_PATCH_SUBCOMMANDS = {"apply", "am"}
_GIT_CHECKOUT_VALUE_FLAGS = {"-b", "-B", "-s", "--source", "--conflict", "--pathspec-from-file"}
_GIT_PATCH_CHECK_FLAGS = {"--check", "--stat", "--numstat", "--summary", "--dry-run"}
_WILDCARD_PATHSPECS = {".", "./", "*", ":/", "*.*"}

# The POSIX null device. Never a write target, in any shell, unconditionally.
_POSIX_NULL_DEVICE = "/dev/null"

# Windows null-device spellings. Only meaningful inside a PowerShell (or cmd)
# context: a POSIX shell treats "nul" or "$null" as an ordinary filename, so
# these are gated on the invoking tool being a PowerShell tool rather than
# always excluded. Without that gate, `rm nul` from Bash would silently
# discard a real repository file named nul instead of writing to it.
_WINDOWS_NULL_DEVICE_TOKENS = {"$null", "nul"}

_POSIX_SHELLS = {"sh", "bash", "zsh", "dash", "ash", "ksh", "mksh", "yash"}
# Shells whose language the gate does not read, so their inline code and
# piped input are unplaceable and a script they run is a script run.
_OTHER_SHELLS = frozenset({"fish", "tcsh", "csh", "nu"})
_OTHER_SHELL_INLINE = frozenset({"-c", "--command", "--commands"})
_POWERSHELL_SHELLS = {"pwsh", "powershell"}
_CMD_SHELLS = {"cmd"}

# `bash -c`, and any short-option cluster holding c such as `bash -lc`. The
# command string is the one argument after it, the rest become $0, $1 and on.
_POSIX_CODE_FLAG_RE = re.compile(r"^-[A-Za-z]*c[A-Za-z]*$")

# cmd runs everything after the first /c, /k or /r as one command line, and
# stops reading its own switches there. /r runs it and exits as /c does
# (base/shell/cmd/cmd.c in ReactOS, the switch Microsoft's page leaves out).
_CMD_CODE_FLAGS = {"/c", "/k", "/r"}

# PowerShell parameter names are case-insensitive and take any unambiguous
# prefix. -Command takes every argument after it as the command, and
# -CommandWithArgs takes only the first one. -EncodedCommand carries the
# command as Base64 over UTF-16LE. See about_Pwsh.
_PS_COMMAND_FLAG = "-command"
_PS_COMMAND_ALIASES = {"-c", "--command", "/c"}
_PS_COMMAND_WITH_ARGS_FLAGS = {"-commandwithargs", "-cwa"}
_PS_ENCODED_FLAG = "-encodedcommand"
_PS_ENCODED_ALIASES = {"-e", "-ec"}
_PS_MIN_PREFIX = 4

class _OptionSpec(NamedTuple):
    """How one program's own options read, for _read_options and _wrapper_options.

    For a wrapper it is what lets the words after its options be read as the
    command it runs.

    `values` take a value, attached (`-D/tmp`, `--chdir=/tmp`) or as the
    next word, and `optional` take one only attached. `long_flags` are the
    long options that take none, listed so that an unambiguous prefix such
    as `--chd` reads as the option it abbreviates, the way getopt_long reads
    it. `chdir` options run the command in their value's folder, `split`
    ones split their value into words (env -S), `writes` name a file the
    wrapper writes itself, and `unplaceable` ones move every path the
    command names, as a chroot does. `operands` is how many words the
    wrapper takes before the command, as timeout takes its duration.
    """

    values: FrozenSet[str] = frozenset()
    optional: FrozenSet[str] = frozenset()
    long_flags: FrozenSet[str] = frozenset()
    chdir: FrozenSet[str] = frozenset()
    split: FrozenSet[str] = frozenset()
    writes: FrozenSet[str] = frozenset()
    unplaceable: FrozenSet[str] = frozenset()
    operands: int = 0


class _Options(NamedTuple):
    """What _read_options found: every option with its value, in order, and the operands."""

    options: List[Tuple[str, Optional[str]]]
    operands: List[str]

    @property
    def names(self) -> Set[str]:
        return {name for name, _value in self.options}


_NO_OPTIONS = _OptionSpec()
_RUNUSER_VALUES = frozenset({"-u", "--user", "-g", "--group", "-G", "--supp-group", "-w", "--whitelist-environment"})
# Each wrapper's own options, from its --help and manual page: coreutils env,
# nice, nohup, stdbuf, timeout and time, sudo and doas, util-linux ionice,
# taskset, chrt, prlimit, setsid and runuser, and the tracing and sandboxing
# wrappers. An option missing here reads as a flag, so its value would be
# read as the command, which only ever reads more.
_WRAPPERS: Dict[str, _OptionSpec] = {
    "env": _OptionSpec(
        values=frozenset({"-u", "--unset", "-C", "--chdir", "-S", "--split-string", "-a", "--argv0"}),
        long_flags=frozenset({
            "--ignore-environment", "--null", "--debug", "--help", "--version", "--block-signal",
            "--default-signal", "--ignore-signal", "--list-signal-handling",
        }),
        chdir=frozenset({"-C", "--chdir"}),
        split=frozenset({"-S", "--split-string"}),
    ),
    "sudo": _OptionSpec(
        values=frozenset({
            "-u", "--user", "-g", "--group", "-p", "--prompt", "-C", "--close-from", "-h", "--host", "-r", "--role",
            "-t", "--type", "-T", "--command-timeout", "-U", "--other-user", "-D", "--chdir", "-R", "--chroot",
        }),
        long_flags=frozenset({
            "--askpass", "--background", "--bell", "--edit", "--set-home", "--help", "--login", "--remove-timestamp",
            "--reset-timestamp", "--list", "--non-interactive", "--preserve-env", "--preserve-groups", "--stdin",
            "--shell", "--version", "--validate",
        }),
        chdir=frozenset({"-D", "--chdir"}),
        unplaceable=frozenset({"-R", "--chroot"}),
    ),
    "doas": _OptionSpec(values=frozenset({"-u", "-C"})),
    "exec": _OptionSpec(values=frozenset({"-a"})),
    "setsid": _OptionSpec(long_flags=frozenset({"--ctty", "--fork", "--wait", "--help", "--version"})),
    "stdbuf": _OptionSpec(values=frozenset({"-i", "-o", "-e", "--input", "--output", "--error"})),
    "nice": _OptionSpec(values=frozenset({"-n", "--adjustment"})),
    "ionice": _OptionSpec(
        values=frozenset({"-c", "--class", "-n", "--classdata", "-p", "--pid", "-P", "--pgid", "-u", "--uid"}),
        long_flags=frozenset({"--ignore", "--help", "--version"}),
    ),
    "time": _OptionSpec(
        values=frozenset({"-f", "--format", "-o", "--output"}),
        long_flags=frozenset({"--append", "--portability", "--quiet", "--verbose", "--help", "--version"}),
        writes=frozenset({"-o", "--output"}),
    ),
    "timeout": _OptionSpec(
        values=frozenset({"-s", "--signal", "-k", "--kill-after"}),
        long_flags=frozenset({"--preserve-status", "--foreground", "--verbose", "--help", "--version"}),
        operands=1,
    ),
    "pkexec": _OptionSpec(values=frozenset({"--user"}), long_flags=frozenset({"--disable-internal-agent", "--keep-cwd", "--help", "--version"})),
    "runuser": _OptionSpec(values=_RUNUSER_VALUES),
    "taskset": _OptionSpec(long_flags=frozenset({"--all-tasks", "--cpu-list", "--pid", "--help", "--version"}), operands=1),
    "chrt": _OptionSpec(
        values=frozenset({"-T", "--sched-runtime", "-P", "--sched-period", "-D", "--sched-deadline"}),
        long_flags=frozenset({
            "--all-tasks", "--batch", "--deadline", "--fifo", "--idle", "--other", "--rr", "--reset-on-fork", "--max",
            "--pid", "--verbose", "--help", "--version",
        }),
        operands=1,
    ),
    "prlimit": _OptionSpec(
        values=frozenset({"-p", "--pid", "-o", "--output"}),
        optional=frozenset("-" + letter for letter in "cdefilmnqrstuvxy"),
    ),
    "unbuffer": _NO_OPTIONS,
    "rlwrap": _OptionSpec(
        values=frozenset({
            "-b", "-C", "-D", "-e", "-f", "-F", "-g", "-H", "-l", "-O", "-P", "-q", "-M", "-s", "-S", "-t", "-w", "-z",
            "--break-chars", "--command-name", "--history-no-dupes", "--extra-char-after-completion", "--file",
            "--history-format", "--forget-matching", "--history-filename", "--logfile", "--multi-line-ext",
            "--only-cook", "--pre-given", "--quote-characters", "--histsize", "--substitute-prompt",
            "--set-term-name", "--wait-before-prompt", "--filter",
        }),
        optional=frozenset({"-a", "-p", "-m"}),
        writes=frozenset({"-l", "--logfile", "-H", "--history-filename"}),
    ),
    "strace": _OptionSpec(
        values=frozenset({
            "-e", "-o", "-p", "-s", "-u", "-E", "-a", "-b", "-I", "-O", "-S", "-P", "-X", "-U", "--output", "--attach",
            "--string-limit", "--user", "--env", "--columns", "--detach-on", "--interruptible", "--summary-sort-by",
            "--trace-path", "--const-print-style", "--summary-columns",
        }),
        writes=frozenset({"-o", "--output"}),
    ),
    "ltrace": _OptionSpec(
        values=frozenset({
            "-o", "--output", "-e", "-p", "-s", "-u", "-a", "--align", "-A", "-D", "--debug", "-F", "--config", "-l",
            "--library", "-n", "--indent", "-w", "--where", "-x",
        }),
        writes=frozenset({"-o", "--output"}),
    ),
    "fakeroot": _OptionSpec(values=frozenset({"-l", "--lib", "--faked", "-s", "-i", "-b"}), writes=frozenset({"-s"})),
    "firejail": _OptionSpec(
        unplaceable=frozenset({
            "--chroot", "--private", "--private-home", "--private-cwd", "--overlay", "--overlay-named",
            "--overlay-tmpfs", "--bind", "--tmpfs",
        }),
    ),
    "numactl": _OptionSpec(
        values=frozenset({
            "-C", "--physcpubind", "-N", "--cpunodebind", "-m", "--membind", "-i", "--interleave", "-p", "--preferred",
            "-P", "--preferred-many", "-w", "--weighted-interleave",
        }),
    ),
    "valgrind": _OptionSpec(writes=frozenset({"--log-file", "--xml-file"})),
    "caffeinate": _OptionSpec(values=frozenset({"-t", "-w"})),
    # xargs -i, -e and -l take their value attached or not at all.
    "xargs": _OptionSpec(
        values=frozenset({
            "-n", "--max-args", "-P", "--max-procs", "-I", "-a", "--arg-file", "-d", "--delimiter", "-E", "-L", "-s",
            "--max-chars", "--process-slot-var",
        }),
        optional=frozenset({"-i", "-e", "-l"}),
        long_flags=frozenset({
            "--null", "--no-run-if-empty", "--interactive", "--verbose", "--exit", "--open-tty", "--show-limits",
            "--help", "--version", "--max-lines", "--replace", "--eof",
        }),
    ),
}
_WRAPPERS["gtimeout"] = _WRAPPERS["timeout"]
# GNU sed's own options, read by the same option reader.
_SED_OPTIONS = _OptionSpec(
    values=frozenset({"-e", "--expression", "-f", "--file", "-l", "--line-length"}),
    optional=frozenset({"-i"}),
    long_flags=frozenset({
        "--in-place", "--null-data", "--zero-terminated", "--quiet", "--silent", "--regexp-extended", "--separate",
        "--sandbox", "--unbuffered", "--debug", "--posix", "--follow-symlinks", "--binary", "--help", "--version",
    }),
)
_WRAPPER_TOOLS = frozenset(set(_WRAPPERS) | {"busybox", "toybox", "command", "nohup"})

_FIND_EXEC_MARKERS = {"-exec", "-execdir", "-ok", "-okdir"}
_FIND_NAME_FLAGS = {"-name", "-iname"}
_FIND_PATH_FLAGS = {"-path", "-ipath", "-wholename", "-iwholename"}
_FIND_WRITE_FLAGS = {"-fprint", "-fprint0", "-fprintf", "-fls"}
_FIND_OPTIONS = {"-H", "-L", "-P", "-D"}

_TOUCH_VALUE_FLAGS = {"-d", "--date", "-t", "-r", "--reference"}
_MKDIR_VALUE_FLAGS = {"-m", "--mode", "--context"}

# curl's short options that take a value, the ones among them that name a
# file curl writes, and the long options that do. -O names its file after
# the URL instead of taking one.
_CURL_VALUE_SHORTS = set("AbcCdDeEFHKmoPQrtTuUwxXyYz")
_CURL_WRITE_SHORTS = set("ocD")
_CURL_WRITE_LONGS = {
    "--output",
    "--cookie-jar",
    "--dump-header",
    "--trace",
    "--trace-ascii",
    "--stderr",
    "--libcurl",
    "--etag-save",
    "--hsts",
    "--alt-svc",
}
_CURL_REMOTE_LONGS = {"--remote-name", "--remote-name-all"}
_WGET_VALUE_SHORTS = set("OoaPeiBtTwUQlARDIX")
_TAR_LONG_MODES = {"--extract": "x", "--get": "x", "--create": "c", "--append": "r", "--update": "u"}
_UNZIP_READ_FLAGS = {"-l", "-t", "-v", "-p", "-z", "-Z"}

_GIT_SWITCH_SUBCOMMANDS = {"checkout", "switch"}
_GIT_FORCE_FLAGS = {"-f", "--force", "--discard-changes"}
_GIT_WORKTREE_RESETS = {"--hard", "--keep", "--merge"}
_GIT_STASH_VALUE_FLAGS = {"-m", "--message", "--pathspec-from-file"}
_GIT_STASH_ACTIONS = {"push", "save", "pop", "apply", "branch", "drop", "clear", "list", "show", "create", "store"}
_GIT_STASH_WRITES = {"save", "pop", "apply", "branch"}

# Options that take a value, so the word after them is not a script operand.
_POSIX_SHELL_VALUE_FLAGS = {"-o", "+o", "-O", "+O", "--rcfile", "--init-file"}
_PYTHON_VALUE_FLAGS = {"-W", "-X", "-c", "-m"}
_INTERPRETER_VALUE_FLAGS = {"-r", "--require", "--import", "--loader", "-I", "-M", "-d", "-c", "-e", "-E"}
_PS_HOST_VALUE_FLAGS = {
    "-executionpolicy",
    "-ep",
    "-ex",
    "-workingdirectory",
    "-wd",
    "-configurationname",
    "-config",
    "-outputformat",
    "-of",
    "-o",
    "-inputformat",
    "-if",
    "-inp",
    "-windowstyle",
    "-w",
    "-version",
    "-v",
    "-psconsolefile",
    "-settingsfile",
    "-settings",
    "-custompipename",
}
_ECHO_FLAGS = {"-n", "-e", "-E", "-ne", "-en", "-nE", "-En"}

# A sourced or piped script larger than this is not read, and counts as code
# the gate cannot place.
_MAX_SCRIPT_BYTES = 1 << 20

# What a pipeline stage produces when the gate cannot tell. A NUL never
# reaches a command line, so it cannot collide with real output.
_UNKNOWN_INPUT = "\0"
_UNPLACEABLE_SHELL_TARGET = "shell code (a command the gate cannot read)"
# What _shell_commands holds for a command value that is not a string. No
# real command line holds a NUL, so it cannot collide with one.
_UNREADABLE_COMMAND = "\0"
_UNPLACEABLE_ARGUMENT = "xargs input (arguments the gate cannot read)"

# Commands that take their operand away from where it was: deleting it, or
# moving or renaming it. Their operand counts when it is inside the
# repository, and also when it contains the repository, because removing
# or moving a parent takes the repository with it. rmdir and rd are both a
# POSIX or cmd command and a PowerShell alias of Remove-Item, and del and
# erase are cmd commands as well as aliases.
_REMOVE_TOOLS = {"rm", "rmdir", "rd"}
_MOVE_TOOLS = {"mv", "move"}

# Commands and aliases that change the directory relative paths resolve
# against, in a POSIX shell, PowerShell and cmd. Any of them as a whole token
# of any word counts, so a cd behind a keyword, a wrapper, an alias value
# (`x=cd`) or inside trap code is caught as well as one leading a command.
_DIRECTORY_CHANGERS = frozenset({"cd", "chdir", "pushd", "popd", "sl", "set-location", "push-location", "pop-location"})
_DIRECTORY_CHANGE_TOKEN_SPLIT_RE = re.compile(r"\$\(|[\s;&|(){}`=,\x1f]+")
# Spellings that change directory inside code or a program of their own:
# os.chdir and its kin in every language that names it chdir, R's setwd, the
# .NET current directory, the PowerShell cmdlets under a module prefix, a
# -WorkingDirectory, the SessionState path methods SetLocation,
# PushCurrentLocation and PopLocation, and find -execdir and -okdir.
_DIRECTORY_CHANGE_FRAGMENTS = (
    "chdir",
    "setwd",
    "currentdirectory",
    "workingdirectory",
    "set-location",
    "push-location",
    "pop-location",
    "setlocation",
    "pushcurrentlocation",
    "poplocation",
    "execdir",
    "okdir",
)

# Programs that only print their operands. A changer an operand names is
# text, as in `echo 'cd docs first' >> tasks.md`, and is read as code only
# where the printed text reaches a shell, which the gate reads there.
_PRINTERS = frozenset({"echo", "printf", "write-output", "write-host"})

# PowerShell commands that bind a name to any command, so a later word may run
# Set-Location under a name the gate cannot know.
_PS_ALIAS_SETTERS = frozenset({"set-alias", "new-alias", "sal", "nal"})


class _ShellParseError(Exception):
    """The command cannot be lexed with confidence, so the gate allows."""


class ShellSegment(NamedTuple):
    """One command in a lexed line, or a marker for a grouping token.

    A segment with a `control` of "(", ")" or "|" carries no argv: it records
    where a subshell or a pipeline stage begins and ends. `stdin` holds the heredoc
    and here-string bodies the command reads, and `literal` marks a segment
    that is one fully quoted word, which PowerShell writes to its output.
    `expression` marks a PowerShell statement whose first word is a quoted
    string not handed to the call operator, which PowerShell evaluates as a
    value and never runs as a program. `reads_file` marks a POSIX or cmd
    command whose standard input a `< file` redirect points at a file.
    """

    argv: Tuple[str, ...] = ()
    redirects: Tuple[str, ...] = ()
    control: str = ""
    stdin: Tuple[str, ...] = ()
    literal: bool = False
    expression: bool = False
    reads_file: bool = False


# The three command-line grammars the gate reads. A POSIX shell escapes with
# a backslash, PowerShell with a backtick and leaves a backslash literal, and
# cmd escapes with a caret outside double quotes and has no escape inside
# them. Reading every dialect the POSIX way let `Remove-Item "D:\parent\"`
# fail to lex, and a lex failure allows.
_POSIX = "posix"
_POWERSHELL = "powershell"
_CMD = "cmd"

# An unquoted comma in a PowerShell argument builds an array, so `a,..` is two
# paths. The lexer marks it with a character no command line carries, and the
# cmdlet binder or _split_arrays turns it into separate values.
_ARRAY_SEPARATOR = "\x1f"

# What a PowerShell `(...)` or `$(...)` argument stands for: a value the gate
# cannot know, which resolves inside the repository and so denies wherever a
# path is expected.
_SUBEXPRESSION = "$(subexpression)"


# cmd's own commands, which read their arguments with cmd's quoting rather
# than the C runtime's, so a backslash before a quote stays a backslash.
_CMD_BUILTINS = frozenset(
    {
        "assoc", "break", "call", "cd", "chdir", "cls", "color", "copy", "date", "del", "dir", "echo", "endlocal",
        "erase", "exit", "for", "ftype", "goto", "if", "md", "mkdir", "mklink", "move", "path", "pause", "popd",
        "prompt", "pushd", "rd", "ren", "rename", "rmdir", "set", "setlocal", "shift", "start", "time", "title",
        "type", "ver", "verify", "vol",
    }
)

# Command substitutions a quoted word runs before its command does: the
# dialect of the code, and the code. _lex turns each into a child shell
# segment placed just before the command that holds it.
_Substitutions = List[Tuple[str, str]]

# PowerShell's tokenizer accepts the typographic quotes as well as the ASCII
# ones, so 'x’ is a complete string there.
_PS_SINGLE_QUOTES = "'\u2018\u2019\u201a\u201b"
_PS_DOUBLE_QUOTES = '"\u201c\u201d\u201e'

# Backtick escapes inside a PowerShell expandable string (about_Special_Characters).
_PS_ESCAPES = {"0": "\0", "a": "\a", "b": "\b", "e": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}

# Backslash escapes inside a bash $'...' string.
_ANSI_C_ESCAPES = {
    "a": "\a",
    "b": "\b",
    "e": "\x1b",
    "E": "\x1b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "\\": "\\",
    "'": "'",
    '"': '"',
    "?": "?",
}


# How deep a substitution may nest inside quotes, and parentheses inside one,
# before the lexer gives up. The readers recurse through each other, so an
# unbounded `$("$("...` would exhaust the interpreter's stack instead of
# raising the parse error every caller expects.
_MAX_LEXER_NESTING = 16


def _line_continuation(text: str, index: int, crlf: bool = True) -> int:
    """How many characters an escaped line break at index spans, or 0.

    PowerShell joins a line ending in LF or CR LF. A POSIX shell joins only
    LF: before CR LF the escape quotes the carriage return, which stays in the
    word, and the LF still ends the command.
    """
    if crlf and text.startswith("\r\n", index):
        return 2

    return 1 if index < len(text) and text[index] == "\n" else 0


def _code_point(digits: str) -> str:
    """The character a hexadecimal escape names, or a parse error past the last code point."""
    value = int(digits, 16)

    if value > sys.maxunicode:
        raise _ShellParseError("escape beyond the last Unicode code point")

    return chr(value)


def _read_balanced(text: str, index: int, dialect: str, level: int = 0) -> Tuple[str, int]:
    """The code of a `$(...)` whose opening parenthesis sits at index, and where it ends."""
    if level > _MAX_LEXER_NESTING:
        raise _ShellParseError("substitutions nested too deep")

    depth = 0
    position = index

    while position < len(text):
        char = text[position]

        if dialect == _POSIX and char == "\\" or dialect == _POWERSHELL and char == "`":
            position += 2
            continue

        if dialect == _POSIX and char == "'" or dialect == _POWERSHELL and char in _PS_SINGLE_QUOTES:
            if dialect == _POWERSHELL:
                _, position = _read_ps_single_quoted(text, position)
            else:
                close = text.find("'", position + 1)

                if close < 0:
                    raise _ShellParseError("unterminated single quote")

                position = close + 1
            continue

        if char == '"' or dialect == _POWERSHELL and char in _PS_DOUBLE_QUOTES:
            reader = _read_ps_double_quoted if dialect == _POWERSHELL else _read_double_quoted
            _, position = reader(text, position, None, level + 1)
            continue

        if dialect == _POSIX and char == "`":
            _, position = _read_backticks(text, position)
            continue

        if char == "(":
            depth += 1

            if depth > _MAX_LEXER_NESTING:
                raise _ShellParseError("parentheses nested too deep")
        elif char == ")":
            depth -= 1

            if depth == 0:
                return text[index + 1 : position], position + 1

        position += 1

    raise _ShellParseError("unterminated command substitution")


def _read_backticks(text: str, index: int) -> Tuple[str, int]:
    """The code of a POSIX backquoted substitution opened at index, and where it ends."""
    out: List[str] = []
    position = index + 1

    while position < len(text):
        char = text[position]

        if char == "\\" and position + 1 < len(text) and text[position + 1] in '`\\$"':
            out.append(text[position + 1])
            position += 2
            continue

        if char == "`":
            return "".join(out), position + 1

        out.append(char)
        position += 1

    raise _ShellParseError("unterminated backquote")


def _read_double_quoted(
    text: str, index: int, found: Optional[_Substitutions] = None, level: int = 0
) -> Tuple[str, int]:
    """A POSIX double-quoted string, with every `$(...)` and backquote in it recorded in found."""
    index += 1
    out: List[str] = []

    while index < len(text):
        char = text[index]

        if char == '"':
            return "".join(out), index + 1

        if char == "\\" and index + 1 < len(text):
            joined = _line_continuation(text, index + 1, crlf=False)

            if joined:
                index += 1 + joined
                continue

            if text[index + 1] in '"\\$`':
                out.append(text[index + 1])
                index += 2
                continue

        if char == "$" and text.startswith("$(", index):
            code, index = _read_balanced(text, index + 1, _POSIX, level + 1)

            out.append(_SUBEXPRESSION)

            if found is not None and not code.startswith("("):
                found.append((_POSIX, code))
            continue

        if char == "`":
            code, index = _read_backticks(text, index)
            out.append(_SUBEXPRESSION)

            if found is not None:
                found.append((_POSIX, code))
            continue

        out.append(char)
        index += 1

    raise _ShellParseError("unterminated double quote")


def _read_ansi_c_quoted(text: str, index: int) -> Tuple[str, int]:
    """A bash $'...' string opened at index (the `$`), with its escapes decoded."""
    index += 2
    out: List[str] = []

    while index < len(text):
        char = text[index]

        if char == "'":
            return "".join(out), index + 1

        if char != "\\" or index + 1 >= len(text):
            out.append(char)
            index += 1
            continue

        follower = text[index + 1]
        index += 2

        if follower in _ANSI_C_ESCAPES:
            out.append(_ANSI_C_ESCAPES[follower])
        elif follower in "xuU":
            size = {"x": 2, "u": 4, "U": 8}[follower]
            digits = re.match(r"[0-9A-Fa-f]{1,%d}" % size, text[index:])
            out.append(_code_point(digits.group(0)) if digits else "\\" + follower)
            index += len(digits.group(0)) if digits else 0
        elif follower in "01234567":
            digits = re.match(r"[0-7]{0,2}", text[index:])
            out.append(chr(int(follower + (digits.group(0) if digits else ""), 8) & 0xFF))
            index += len(digits.group(0)) if digits else 0
        elif follower == "c" and index < len(text):
            out.append(chr(ord(text[index]) & 0x1F))
            index += 1
        else:
            out.append("\\" + follower)

    raise _ShellParseError("unterminated ANSI-C quote")


def _read_ps_single_quoted(text: str, index: int) -> Tuple[str, int]:
    """A PowerShell verbatim string, where a doubled quote is one quote."""
    index += 1
    out: List[str] = []

    while index < len(text):
        char = text[index]

        if char in _PS_SINGLE_QUOTES:
            if index + 1 < len(text) and text[index + 1] in _PS_SINGLE_QUOTES:
                out.append(char)
                index += 2
                continue
            return "".join(out), index + 1

        out.append(char)
        index += 1

    raise _ShellParseError("unterminated single quote")


def _read_ps_double_quoted(
    text: str, index: int, found: Optional[_Substitutions] = None, level: int = 0
) -> Tuple[str, int]:
    """A PowerShell expandable string: a backtick escapes, a backslash does not, `$(...)` runs."""
    if level > _MAX_LEXER_NESTING:
        raise _ShellParseError("substitutions nested too deep")

    index += 1
    out: List[str] = []

    while index < len(text):
        char = text[index]

        if char == "`" and index + 1 < len(text):
            joined = _line_continuation(text, index + 1)
            follower = text[index + 1]

            if joined:
                index += 1 + joined
                continue

            unicode = re.match(r"u\{([0-9A-Fa-f]{1,6})\}", text[index + 1 :])

            if unicode:
                out.append(_code_point(unicode.group(1)))
                index += 1 + len(unicode.group(0))
                continue

            out.append(_PS_ESCAPES.get(follower, follower))
            index += 2
            continue

        if char in _PS_DOUBLE_QUOTES:
            if index + 1 < len(text) and text[index + 1] in _PS_DOUBLE_QUOTES:
                out.append(char)
                index += 2
                continue
            return "".join(out), index + 1

        if char == "$" and text.startswith("$(", index):
            code, index = _read_balanced(text, index + 1, _POWERSHELL, level + 1)
            out.append(_SUBEXPRESSION)

            if found is not None:
                found.append((_POWERSHELL, code))
            continue

        out.append(char)
        index += 1

    raise _ShellParseError("unterminated double quote")


def _windows_argv(text: str) -> List[str]:
    """Split a native command line the way CommandLineToArgvW and the C runtime do.

    Backslashes are literal except before a double quote: 2n of them and a
    quote are n backslashes and a quote that toggles quoting, 2n+1 of them and
    a quote are n backslashes and a literal quote. Inside quotes a doubled
    quote is one literal quote.
    """
    args: List[str] = []
    current: List[str] = []
    quoted = False
    started = False
    index = 0

    while index < len(text):
        char = text[index]

        if char == "\\":
            run = len(text[index:]) - len(text[index:].lstrip("\\"))
            index += run
            started = True

            if index < len(text) and text[index] == '"':
                current.append("\\" * (run // 2))

                if run % 2:
                    current.append('"')
                    index += 1
            else:
                current.append("\\" * run)
            continue

        if char == '"':
            if quoted and text.startswith('""', index):
                current.append('"')
                index += 2
                continue

            quoted = not quoted
            started = True
            index += 1
            continue

        if char in " \t\r\n" and not quoted:
            if started:
                args.append("".join(current))
                current = []
                started = False
            index += 1
            continue

        current.append(char)
        started = True
        index += 1

    if started:
        args.append("".join(current))

    return args


def _read_ps_here_string(text: str, index: int) -> Optional[Tuple[str, int]]:
    """A PowerShell here-string opened at index, or None when none opens there."""
    quote = text[index + 1]
    line_end = text.find("\n", index + 2)

    if line_end < 0 or text[index + 2 : line_end].strip():
        return None

    close = text.find("\n" + quote + "@", line_end)

    if close < 0:
        raise _ShellParseError("unterminated here-string")

    return text[line_end + 1 : close], close + 3


def _read_word(text: str, index: int) -> Tuple[str, int, bool]:
    """Read one bare word, honouring quotes. Used for heredoc delimiters.

    Returns the word, where it ends, and whether any part of it was quoted or
    escaped, which is what stops bash expanding the heredoc body it closes.
    """
    word = ""
    quoted = False

    while index < len(text):
        char = text[index]

        if char in " \t\n;|&<>()":
            break

        if char == "'":
            close = text.find("'", index + 1)
            if close < 0:
                raise _ShellParseError("unterminated single quote")
            word += text[index + 1 : close]
            index = close + 1
            quoted = True
            continue

        if char == '"':
            piece, index = _read_double_quoted(text, index)
            word += piece
            quoted = True
            continue

        if char == "\\" and index + 1 < len(text):
            word += text[index + 1]
            index += 2
            quoted = True
            continue

        word += char
        index += 1

    return word, index, quoted


class _Heredoc(NamedTuple):
    delimiter: str
    strip_tabs: bool
    body: List[str]
    expands: bool = False


def _expanded_substitutions(text: str) -> _Substitutions:
    """Every `$(...)` and backquote bash runs while expanding an unquoted heredoc body.

    Quotes are literal in such a body, and a backslash escapes only the next
    character, so only the substitutions themselves need reading.
    """
    found: _Substitutions = []
    index = 0

    while index < len(text):
        char = text[index]

        if char == "\\":
            index += 2
            continue

        if text.startswith("$(", index):
            code, index = _read_balanced(text, index + 1, _POSIX)

            if not code.startswith("("):
                found.append((_POSIX, code))
            continue

        if char == "`":
            code, index = _read_backticks(text, index)
            found.append((_POSIX, code))
            continue

        index += 1

    return found


def _consume_heredocs(text: str, index: int, pending: List[_Heredoc]) -> Tuple[int, _Substitutions]:
    """Read every pending heredoc body into the segment that declared it.

    Returns where the bodies end and the substitutions bash runs while
    expanding a body whose delimiter was not quoted.
    """
    found: _Substitutions = []

    while pending:
        heredoc = pending.pop(0)

        while index < len(text):
            end = text.find("\n", index)
            line = text[index:] if end < 0 else text[index:end]
            index = len(text) if end < 0 else end + 1

            if heredoc.strip_tabs:
                line = line.lstrip("\t")

            if line.strip() == heredoc.delimiter:
                break

            heredoc.body.append(line + "\n")

        if heredoc.expands:
            found.extend(_expanded_substitutions("".join(heredoc.body)))

    return index, found


def _literal_tilde(piece: str, started: bool) -> str:
    """A quoted piece, pinned relative when it would open a word with `~`.

    POSIX shells leave a quoted tilde literal, so `'~/x'` names `./~/x`.
    PowerShell's providers expand even a quoted one, and reading it as
    relative there resolves inside the repository, which errs toward a deny.
    """
    return "./" + piece if not started and piece.startswith("~") else piece


def _lex(command: str, dialect: str = _POSIX) -> List[ShellSegment]:
    """Split a command into segments of argv plus redirection targets."""
    posix = dialect == _POSIX
    powershell = dialect == _POWERSHELL
    cmd = dialect == _CMD
    escape = "\\" if posix else "`" if powershell else "^"

    segments: List[ShellSegment] = []
    owners: List[Tuple[int, List[List[str]]]] = []
    substitutions: _Substitutions = []
    argv: List[str] = []
    redirects: List[str] = []
    bodies: List[List[str]] = []
    heredocs: List[_Heredoc] = []
    token = ""
    started = False
    bare = False
    first_quoted = False
    opens_quoted = False
    first_opens_quoted = False
    called = False
    reads_file = False
    pending = ""
    cmd_quoted = False
    argv_quoted = False
    index = 0
    length = len(command)

    def flush() -> None:
        nonlocal token, started, bare, first_quoted, first_opens_quoted, pending

        if not started:
            return

        if pending == "redirect":
            redirects.append(token)
        elif pending == "dup":
            if not (token.isdigit() or token == "-"):
                redirects.append(token)
        elif pending == "herestring":
            bodies.append([token + "\n"])
        elif pending != "discard":
            if not argv:
                first_quoted = not bare
                first_opens_quoted = opens_quoted
            argv.append(token)

        token = ""
        started = False
        bare = False
        pending = ""

    def end_segment() -> None:
        nonlocal argv, redirects, bodies, argv_quoted, called, reads_file

        flush()
        argv_quoted = False

        # A substitution runs before the command that holds it, in a child
        # shell, so it is judged as one placed just ahead of that command.
        for child, code in substitutions:
            shell = ("sh", "-c", code) if child == _POSIX else ("pwsh", "-Command", code)
            segments.extend((ShellSegment(control="("), ShellSegment(shell), ShellSegment(control=")")))

        substitutions.clear()

        if argv or redirects or bodies:
            literal = len(argv) == 1 and first_quoted
            expression = powershell and bool(argv) and first_opens_quoted and not called
            segments.append(
                ShellSegment(tuple(argv), tuple(redirects), literal=literal, expression=expression, reads_file=reads_file)
            )

            if bodies:
                owners.append((len(segments) - 1, bodies))

        argv = []
        redirects = []
        bodies = []
        called = False
        reads_file = False

    def add(text: str, quoted: bool) -> None:
        nonlocal token, started, bare, opens_quoted

        opens_quoted = quoted if not started else opens_quoted
        token += text
        started = True
        bare = bare or not quoted

    def line_break() -> int:
        nonlocal cmd_quoted, argv_quoted

        end_segment()
        cmd_quoted = argv_quoted = False

        if not posix:
            return index + 1

        resume, expanded = _consume_heredocs(command, index + 1, heredocs)

        # bash expands an unquoted heredoc body before the command reads it,
        # so each substitution in it is judged as a child shell of its own.
        for _, code in expanded:
            segments.extend((ShellSegment(control="("), ShellSegment(("sh", "-c", code)), ShellSegment(control=")")))

        return resume

    while index < length:
        char = command[index]

        # cmd reads quotes twice over. cmd itself toggles its quoting on every
        # double quote when it looks for & | < > ( ), and the program then
        # splits its own argv by the C runtime's rules (see _windows_argv), so
        # a backslash-escaped quote can end cmd's quoting while leaving the
        # argument quoted, and the reverse.
        if cmd and char == "\\" and argv and _basename(argv[0]) not in _CMD_BUILTINS:
            run = len(command[index:]) - len(command[index:].lstrip("\\"))

            if index + run < length and command[index + run] == '"':
                add("\\" * (run // 2), cmd_quoted)
                index += run

                if run % 2:
                    add('"', True)
                    index += 1
                    cmd_quoted = not cmd_quoted
                continue

            add("\\" * run, cmd_quoted)
            index += run
            continue

        if cmd and char == '"':
            if argv_quoted and command.startswith('""', index) and argv and _basename(argv[0]) not in _CMD_BUILTINS:
                add('"', True)
                index += 2
                continue

            cmd_quoted = not cmd_quoted
            argv_quoted = not argv_quoted
            add("", True)
            index += 1
            continue

        if cmd and char == "^" and command.startswith('^"', index) and not cmd_quoted:
            argv_quoted = not argv_quoted
            add("", True)
            index += 2
            continue

        if cmd and char not in "\r\n" and (cmd_quoted or argv_quoted and char in " \t"):
            add(char, True)
            index += 1
            continue

        if powershell and char == "@" and not started and command.startswith(("@'", '@"'), index):
            here = _read_ps_here_string(command, index)

            if here is not None:
                add(here[0], True)
                index = here[1]
                continue

        if posix and char == "$" and command.startswith("$'", index):
            piece, index = _read_ansi_c_quoted(command, index)
            add(piece, True)
            continue

        if posix and char == "`":
            code, index = _read_backticks(command, index)
            substitutions.append((_POSIX, code))
            add(_SUBEXPRESSION, False)
            continue

        if powershell and char == "-" and not started and command.startswith("--%", index):
            stop = index + 3

            if stop == length or command[stop] in " \t\r\n|":
                # The stop-parsing token hands the rest of the line to the
                # native program verbatim, up to a newline or a pipe.
                end = min((found for found in (command.find(mark, stop) for mark in "\r\n|") if found >= 0), default=length)
                flush()
                argv.extend(_windows_argv(command[stop:end]))
                index = end
                continue

        if char == "'" and not cmd or powershell and char in _PS_SINGLE_QUOTES:
            if powershell:
                piece, index = _read_ps_single_quoted(command, index)
            else:
                close = command.find("'", index + 1)
                if close < 0:
                    raise _ShellParseError("unterminated single quote")
                piece, index = command[index + 1 : close], close + 1
            add(_literal_tilde(piece, started), True)
            continue

        if char == '"' or powershell and char in _PS_DOUBLE_QUOTES:
            if powershell:
                piece, index = _read_ps_double_quoted(command, index, substitutions)
            else:
                piece, index = _read_double_quoted(command, index, substitutions)
            add(_literal_tilde(piece, started), True)
            continue

        if char == escape:
            follower = command[index + 1] if index + 1 < length else ""
            joined = _line_continuation(command, index + 1, crlf=not posix)

            if joined:
                index += 1 + joined
                continue

            if posix and not (follower and follower in _ESCAPABLE):
                add(char, False)
                index += 1
                continue

            add(follower, False)
            index += 2
            continue

        if char in " \t":
            flush()
            index += 1
            continue

        # A POSIX shell reads a lone carriage return as part of the word it
        # sits in, so `git diff\rx` stays one command there. Before a LF it is
        # still dropped with the line break, which places `rm -rf ..` written
        # with CR LF line ends as the parent PowerShell would remove, should a
        # shell tool named Bash run PowerShell, as Codex's does on Windows.
        if posix and char == "\r" and not command.startswith("\r\n", index):
            add(char, False)
            index += 1
            continue

        # A CR LF is one line break, and elsewhere a lone CR is a line break of
        # its own, the way PowerShell reads it.
        if char == "\r" and command.startswith("\r\n", index):
            index += 1
            continue

        if char in "\r\n":
            index = line_break()
            continue

        if char == "#" and not started and not cmd:
            end = command.find("\n", index)
            index = length if end < 0 else end
            continue

        if char == ";":
            if cmd and argv and _basename(argv[0]) not in _CMD_BUILTINS:
                add(char, False)
            elif cmd:
                flush()
            else:
                end_segment()
            index += 1
            continue

        if char == "," and not posix:
            if cmd and argv and _basename(argv[0]) not in _CMD_BUILTINS:
                add(char, False)
            elif cmd:
                flush()
            else:
                add(_ARRAY_SEPARATOR, False)
            index += 1
            continue

        if powershell and char in "{}":
            if char == "{" and started and token.endswith("$"):
                close = command.find("}", index)
                if close < 0:
                    raise _ShellParseError("unterminated variable name")
                add(command[index : close + 1], False)
                index = close + 1
                continue

            end_segment()
            index += 1
            continue

        if char in "()":
            if char == "(" and powershell and (argv or started or called):
                flush()
                argv.append(_SUBEXPRESSION)

            end_segment()
            segments.append(ShellSegment(control=char))
            index += 1
            continue

        if char == "&":
            if posix and command.startswith("&>", index):
                flush()
                index += 3 if command.startswith("&>>", index) else 2
                pending = "redirect"
                continue

            end_segment()
            called = powershell and not command.startswith("&&", index)
            index += 2 if command.startswith("&&", index) else 1
            continue

        if char == "|":
            end_segment()

            if command.startswith("||", index):
                index += 2
                continue

            segments.append(ShellSegment(control="|"))
            index += 1
            continue

        if posix and char in "<>" and command.startswith("(", index + 1):
            # Process substitution: bash runs the code in a child shell and
            # hands the command a path to its output or input, so the code is
            # judged like a `$(...)` and the word stands for an unknown path.
            flush()
            code, index = _read_balanced(command, index + 1, _POSIX)
            substitutions.append((_POSIX, code))
            add(_SUBEXPRESSION, False)
            continue

        if char == ">":
            if started and (token.isdigit() or (powershell and token == "*")):
                token = ""
                started = False
                bare = False

            flush()
            index += 1

            if index < length and command[index] == ">":
                index += 1
            if index < length and command[index] == "|":
                index += 1

            if index < length and command[index] == "&":
                index += 1
                pending = "dup"
            else:
                pending = "redirect"

            continue

        if char == "<":
            if powershell:
                if not command.startswith("<#", index):
                    # PowerShell reserves `<` and refuses to run the line, but
                    # failing the lex here would allow the whole command, so
                    # the rest is still read as words.
                    add(char, False)
                    index += 1
                    continue

                close = command.find("#>", index + 2)
                index = length if close < 0 else close + 2
                continue

            descriptor = token if started and token.isdigit() else ""

            if descriptor:
                token = ""
                started = False
                bare = False

            flush()

            if posix and command.startswith("<<<", index):
                index += 3
                pending = "herestring"
                continue

            if posix and command.startswith("<<", index):
                index += 2
                strip_tabs = index < length and command[index] == "-"

                if strip_tabs:
                    index += 1

                while index < length and command[index] in " \t":
                    index += 1

                delimiter, index, delimiter_quoted = _read_word(command, index)

                if delimiter:
                    body: List[str] = []
                    heredocs.append(_Heredoc(delimiter, strip_tabs, body, not delimiter_quoted))
                    bodies.append(body)

                continue

            index += 1
            pending = "discard"
            reads_file = reads_file or descriptor in ("", "0") and not command.startswith("&", index)
            continue

        add(char, False)
        index += 1

    end_segment()

    for position, owned in owners:
        stdin = tuple("".join(body) for body in owned)
        segments[position] = segments[position]._replace(stdin=stdin)

    return segments


def _split_array(token: str) -> List[str]:
    """The elements of a PowerShell comma array, or the token itself."""
    return [item for item in token.split(_ARRAY_SEPARATOR) if item]


def _split_arrays(tokens: List[str]) -> List[str]:
    """Every argument with its comma arrays spread into separate arguments.

    PowerShell hands each element of an array to a native program as its own
    argument, and a handler that reads plain operands needs the same view.
    """
    return [item for token in tokens for item in _split_array(token)]


def _basename(token: str) -> str:
    name = token.replace("\\", "/").rsplit("/", 1)[-1].lower()

    if name.endswith(".exe"):
        name = name[:-4]

    return name


def _program_name(token: str) -> str:
    name = _basename(token)
    match = _VERSIONED_TOOL_RE.match(name)
    name = match.group(1) if match else name

    return _SAME_PROGRAM.get(name, name)


def _operands(tokens: List[str], value_flags: AbstractSet[str] = frozenset()) -> List[str]:
    """Positional operands, with flags and their separate values removed."""
    operands: List[str] = []
    index = 0
    literal = False

    while index < len(tokens):
        token = tokens[index]

        if literal:
            operands.append(token)
            index += 1
            continue

        if token == "--":
            literal = True
            index += 1
            continue

        if token.startswith("-") and len(token) > 1:
            if "=" not in token and token in value_flags:
                index += 2
                continue
            index += 1
            continue

        operands.append(token)
        index += 1

    return operands


def _sourced(candidates: List[str], powershell: bool = False) -> List[str]:
    return [candidate for candidate in candidates if _is_write_target(candidate, powershell)]


def _perlish_switches_inplace(word: str) -> bool:
    """True when a perl or ruby switch cluster holds -i, which takes the rest of the cluster as its backup suffix."""
    if not word.startswith("-") or word.startswith("--"):
        return False

    letters = word[1:]
    index = 0

    while index < len(letters):
        letter = letters[index]

        if letter == "i":
            return True

        if letter in _PERLISH_REST_SWITCHES or letters[index : index + 2] == "W:":
            return False

        index += 1

        if letter in _PERLISH_DIGIT_SWITCHES:
            while index < len(letters) and letters[index].isdigit():
                index += 1

    return False


class _SedCall(NamedTuple):
    """A sed command read the way GNU sed's getopt_long reads it."""

    inplace: bool
    expressions: List[str]
    files: List[str]
    operands: List[str]


def _sed_call(tokens: List[str]) -> _SedCall:
    """sed's options wherever they sit until `--`, `-i` with its optional attached suffix, long options by prefix."""
    read = _read_options(tokens[1:], _SED_OPTIONS)
    inplace = bool(read.names & {"-i", "--in-place"})
    # A short -e or -f with nothing after it is read as an empty value, a
    # script file the gate cannot read. A long one reads as no value.
    expressions = _sed_values(read, ("-e", "--expression"))
    files = _sed_values(read, ("-f", "--file"))

    return _SedCall(inplace, expressions, files, read.operands)


def _sed_values(read: _Options, names: Tuple[str, str]) -> List[str]:
    """The values of one sed option, a short one with nothing after it read as empty, a long one as absent."""
    return [value or "" for option, value in read.options if option in names and (value is not None or option == names[0])]


def _inplace_targets(name: str, tokens: List[str], powershell: bool = False) -> List[str]:
    """Files an in-place editor rewrites, in every spelling of the flag."""
    flags = tokens[1:]

    if name in _SED_TOOLS:
        call = _sed_call(tokens)
        operands = call.operands[0 if call.expressions or call.files else 1 :]

        return _sourced(operands, powershell) if call.inplace else []

    if name in _AWK_TOOLS:
        inplace = "inplace" in flags or any(flag.endswith("=inplace") for flag in flags)
        value_flags = _AWK_VALUE_FLAGS
        script_is_first = not any(flag == "-f" or flag.startswith("--file") for flag in flags)
    else:
        inplace = any(_perlish_switches_inplace(flag) for flag in flags)
        value_flags = _PERLISH_VALUE_FLAGS
        script_is_first = not any(flag in ("-e", "-E") for flag in flags)

    if not inplace:
        return []

    operands = _operands(flags, value_flags)

    if script_is_first and operands:
        operands = operands[1:]

    return _sourced(operands, powershell)


def _perlish_code(tokens: List[str]) -> str:
    """Every -e program perl or ruby runs, read inside a switch cluster too, joined one per line as perl joins them.

    `-ne CODE`, `-We CODE`, `-eCODE` and a second `-e` all add code. The
    switches end at the first word that is not one, which is the script or
    the first file the program reads.
    """
    program = _program_name(tokens[0])
    code_letters = "eE" if program in _UPPER_E_CODE_TOOLS else "e"
    pieces: List[str] = []
    index = 1

    while index < len(tokens):
        word = tokens[index]
        index += 1

        if word == "--" or not word.startswith("-") or word == "-":
            break

        if word.startswith("--"):
            continue

        letters = word[1:]
        position = 0

        while position < len(letters):
            letter = letters[position]
            attached = letters[position + 1 :]

            if letter in code_letters:
                pieces.append(attached or (tokens[index] if index < len(tokens) else ""))
                index += 0 if attached else 1
                break

            if letter in _PERLISH_REST_SWITCHES or letters[position : position + 2] == "W:":
                index += 1 if not attached and "-" + letter in _PERLISH_VALUE_FLAGS else 0
                break

            position += 1

            if letter in _PERLISH_DIGIT_SWITCHES:
                while position < len(letters) and letters[position].isdigit():
                    position += 1

    return "\n".join(pieces)


def _inline_code(tokens: List[str]) -> str:
    if _program_name(tokens[0]) in _PERLISH_TOOLS:
        return _perlish_code(tokens)

    flags = _INLINE_CODE_FLAGS + (("-E",) if _program_name(tokens[0]) in _UPPER_E_CODE_TOOLS else ())

    for index, token in enumerate(tokens[1:], start=1):
        if token in flags and index + 1 < len(tokens):
            return tokens[index + 1]

        for flag in flags:
            if token.startswith(flag + "="):
                return token[len(flag) + 1 :]

    return ""


def _inline_code_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """Paths an inline -c or -e program opens for writing."""
    code = _inline_code(tokens)

    if not code:
        return []

    return _program_code_targets(_program_name(tokens[0]), code, powershell)


def _program_code_targets(program: str, code: str, powershell: bool = False) -> List[str]:
    """Paths an interpreter's program writes, however the program reached it."""
    if _names_a_directory_change([code]):
        _note_directory_change()

    if program in _PYTHON_TOOLS:
        return _python_code_targets(code, powershell)

    if program in _JS_TOOLS:
        return _js_code_targets(code, powershell)

    language = _SCRIPT_LANGUAGES[program]
    literals = [_PERL_MODE_PREFIX_RE.sub("", item) for item in _QUOTED_LITERAL_RE.findall(code)]

    if language.spawns.search(code):
        return [_UNPLACEABLE_SCRIPT_TARGET]

    opens_for_writing = bool(language.opens.search(code)) and any(_is_write_mode_literal(item) for item in _QUOTED_LITERAL_RE.findall(code))

    if not (language.writes.search(code) or opens_for_writing):
        return []

    paths = [item for item in literals if item and not _is_option_literal(item)]

    return _sourced(paths, powershell) if paths else [_UNPLACEABLE_SCRIPT_TARGET]


def _is_write_mode_literal(literal: str) -> bool:
    return literal in _WRITE_MODES or bool(_PERL_WRITE_PREFIX_RE.match(literal))


def _is_option_literal(literal: str) -> bool:
    """True for a file mode or an encoding name, which is never the written path."""
    return literal in _WRITE_MODES or bool(_PERL_MODE_RE.match(literal)) or bool(_ENCODING_LITERAL_RE.match(literal))


# Inline Python is parsed rather than guessed at, since the standard library
# ships the parser. Each entry names the argument positions a call writes to
# and the ones it takes away, which also get the containing-directory check.
class _PythonWrite(NamedTuple):
    written: Tuple[int, ...] = ()
    removed: Tuple[int, ...] = ()


_PYTHON_TOOLS = {"python", "py"}
_PYTHON_OPEN_CALLS = {
    "open",
    "io.open",
    "codecs.open",
    "builtins.open",
    "gzip.open",
    "gzip.GzipFile",
    "bz2.open",
    "bz2.BZ2File",
    "lzma.open",
    "lzma.LZMAFile",
    "tarfile.open",
    "tarfile.TarFile",
    "zipfile.ZipFile",
}
_PYTHON_PATH_TYPES = {"Path", "PurePath", "PosixPath", "WindowsPath"}
_PYTHON_WRITE_CALLS = {
    "os.remove": _PythonWrite(removed=(0,)),
    "os.unlink": _PythonWrite(removed=(0,)),
    "os.rmdir": _PythonWrite(removed=(0,)),
    "os.removedirs": _PythonWrite(removed=(0,)),
    "os.rename": _PythonWrite(written=(1,), removed=(0,)),
    "os.renames": _PythonWrite(written=(1,), removed=(0,)),
    "os.replace": _PythonWrite(written=(1,), removed=(0,)),
    "os.truncate": _PythonWrite(written=(0,)),
    "os.mkdir": _PythonWrite(written=(0,)),
    "os.makedirs": _PythonWrite(written=(0,)),
    "os.symlink": _PythonWrite(written=(1,)),
    "os.link": _PythonWrite(written=(0, 1)),
    "os.mkfifo": _PythonWrite(written=(0,)),
    "os.mknod": _PythonWrite(written=(0,)),
    "shutil.rmtree": _PythonWrite(removed=(0,)),
    "shutil.move": _PythonWrite(written=(1,), removed=(0,)),
    "shutil.copy": _PythonWrite(written=(1,)),
    "shutil.copy2": _PythonWrite(written=(1,)),
    "shutil.copyfile": _PythonWrite(written=(1,)),
    "shutil.copytree": _PythonWrite(written=(1,)),
    "shutil.make_archive": _PythonWrite(written=(0,)),
    "shutil.unpack_archive": _PythonWrite(written=(1,)),
    "urllib.request.urlretrieve": _PythonWrite(written=(1,)),
    "sqlite3.connect": _PythonWrite(written=(0,)),
    "shelve.open": _PythonWrite(written=(0,)),
    "dbm.open": _PythonWrite(written=(0,)),
    "logging.FileHandler": _PythonWrite(written=(0,)),
    "logging.handlers.RotatingFileHandler": _PythonWrite(written=(0,)),
    "logging.handlers.TimedRotatingFileHandler": _PythonWrite(written=(0,)),
    "logging.handlers.WatchedFileHandler": _PythonWrite(written=(0,)),
}
# Calls whose only write lands in a keyword argument: the log file
# basicConfig opens, the directory a temporary file is created in, and the
# files fileinput rewrites in place.
_PYTHON_KEYWORD_WRITES = {
    "logging.basicConfig": ("filename", ()),
    "tempfile.mkstemp": ("dir", ()),
    "tempfile.mkdtemp": ("dir", ()),
    "tempfile.NamedTemporaryFile": ("dir", ()),
    "tempfile.TemporaryFile": ("dir", ()),
    "tempfile.TemporaryDirectory": ("dir", ()),
    "tempfile.SpooledTemporaryFile": ("dir", ()),
    "fileinput.input": ("inplace", (0, "files")),
    "fileinput.FileInput": ("inplace", (0, "files")),
}
# Database names that are not files.
_PYTHON_NO_FILE_NAMES = {":memory:", ""}
# Calls that load and run code from a file or a module the program names, or a
# native library. What that code does is outside the syntax tree.
_PYTHON_LOADER_CALLS = {
    "runpy.run_path",
    "runpy.run_module",
    "imp.load_source",
    "imp.load_module",
    "importlib.reload",
    "importlib.util.spec_from_file_location",
    "importlib.machinery.SourceFileLoader",
    "importlib.machinery.SourcelessFileLoader",
    "importlib.machinery.ExtensionFileLoader",
    "zipimport.zipimporter",
    "site.addsitedir",
    "ctypes.CDLL",
    "ctypes.PyDLL",
    "ctypes.WinDLL",
    "ctypes.OleDLL",
    "ctypes.cdll.LoadLibrary",
    "ctypes.windll.LoadLibrary",
}
# Calls that start another program. What that program does is outside the
# syntax tree, so each one is a write the gate cannot place.
_PYTHON_SPAWN_CALLS = {"os.system", "os.popen", "os.startfile", "pty.spawn", "platform.popen"}
_PYTHON_SPAWN_PREFIXES = ("subprocess.", "os.exec", "os.spawn", "os.posix_spawn", "asyncio.create_subprocess_")
# Calls that change the Windows registry, whose keys the gate cannot follow
# through a handle, so each one is a write the gate cannot place.
_PYTHON_REGISTRY_WRITES = frozenset(
    f"{module}.{call}"
    for module in ("winreg", "_winreg")
    for call in ("SetValue", "SetValueEx", "DeleteValue", "DeleteKey", "DeleteKeyEx", "CreateKey", "CreateKeyEx", "LoadKey", "SaveKey")
)
# Calls that run a string as Python. A literal string is read like the rest of
# the program, anything else is code the gate cannot see.
_PYTHON_CODE_CALLS = {"exec", "eval", "compile", "builtins.exec", "builtins.eval", "builtins.compile"}
_PYTHON_IMPORT_CALLS = {"__import__", "builtins.__import__", "importlib.import_module"}
# Modules whose attributes, looked up by a computed name, may be any of the
# calls above. A getattr on one of them with a name the gate cannot read is a
# write it cannot place.
_PYTHON_WATCHED_MODULES = {"os", "shutil", "subprocess", "pathlib", "io", "codecs", "builtins", "pty", "posix", "nt"}
_PYTHON_MAX_EXEC_DEPTH = 3
# The name segment standing for a module or attribute chosen at run time.
_COMPUTED = "?"
# Path methods by what they do to the path they are called on. The first
# set has no namesake on str, so it counts on any receiver. The others share
# a name with a str or file method, so they count only on a known Path.
_PYTHON_PATH_ONLY_WRITES = {"write_text", "write_bytes", "symlink_to", "hardlink_to", "link_to"}
# Path methods that link two names to one file: a write through either name
# lands in the other, so the argument is written as well as the receiver.
_PYTHON_PATH_HARD_LINKS = {"hardlink_to", "link_to"}
_PYTHON_PATH_WRITES = {"touch", "mkdir"}
_PYTHON_PATH_REMOVES = {"unlink", "rmdir"}
_PYTHON_PATH_MOVES = {"rename", "replace"}
_PYTHON_OS_OPEN_WRITE_RE = re.compile(r"O_(?:WRONLY|RDWR|CREAT|TRUNC|APPEND)")
_UNPLACEABLE_PYTHON_TARGET = "python -c (a write whose path the gate cannot place)"
# A Perl open mode, alone ('>', '+<', '>>:utf8') or leading a two-argument
# path ('>out.txt'), where the rest is the file.
_PERL_MODE_RE = re.compile(r"^\+?(?:<|>>?|\|)(?::\S*)?$")
_PERL_WRITE_PREFIX_RE = re.compile(r"^\s*(?:\+?>|\+<)")
_PERL_MODE_PREFIX_RE = re.compile(r"^\s*\+?(?:>>?|<)\s*(?=[^\s:])")
_UNPLACEABLE_SCRIPT_TARGET = "inline code (a write or a process the gate cannot place)"


class _ScriptLanguage(NamedTuple):
    """How to read a one-line program in a language the gate does not parse.

    writes: a call that writes, renames or deletes a file.
    opens: an open call that writes only when handed a write mode.
    spawns: a call that runs a process or evaluates code, which the gate cannot place.
    """

    writes: "re.Pattern[str]"
    opens: "re.Pattern[str]"
    spawns: "re.Pattern[str]"


_PERL_LANGUAGE = _ScriptLanguage(
    re.compile(
        r"\b(?:unlink|rename|mkdir|rmdir|link|symlink|truncate|utime|chmod|chown|sysopen|copy|move|make_path|"
        r"mkpath|remove_tree|rmtree)\b|File::(?:Copy|Path)"
    ),
    re.compile(r"\bopen\s*(?:\(|my\b|\$|[A-Z_]+\s*,)"),
    re.compile(r"\b(?:system|exec|qx|eval|fork|syscall)\b|`|\bopen\s*\(?[^;]*['\"]\s*\||\|\s*['\"]|-\|"),
)
_RUBY_LANGUAGE = _ScriptLanguage(
    re.compile(
        r"\bFile\s*\.\s*(?:write|binwrite|delete|unlink|rename|symlink|link|truncate|chmod|chown)\b"
        r"|\bIO\s*\.\s*(?:write|binwrite)\b|\bFileUtils\b|\bDir\s*\.\s*(?:mkdir|rmdir|delete|unlink)\b"
    ),
    re.compile(r"\b(?:File|IO)\s*\.\s*(?:open|new)\b|\bopen\s*\("),
    re.compile(r"\b(?:system|exec|spawn|fork|eval|instance_eval|class_eval)\b|`|%x|\bIO\s*\.\s*popen\b|\bOpen3\b|\bopen\s*\(\s*['\"]\|"),
)
_PHP_LANGUAGE = _ScriptLanguage(
    re.compile(
        r"\b(?:file_put_contents|unlink|rename|copy|mkdir|rmdir|touch|tempnam|symlink|link|chmod|chown|ftruncate|"
        r"move_uploaded_file)\s*\("
    ),
    re.compile(r"\b(?:fopen|SplFileObject|gzopen)\s*\("),
    re.compile(r"\b(?:system|exec|shell_exec|passthru|popen|proc_open|pcntl_exec|eval|assert|create_function|call_user_func\w*)\s*\(|`"),
)
_LUA_LANGUAGE = _ScriptLanguage(
    re.compile(r"\bio\s*\.\s*output\s*\(|\bos\s*\.\s*(?:remove|rename|tmpname)\s*\("),
    re.compile(r"\bio\s*\.\s*open\s*\("),
    re.compile(r"\bos\s*\.\s*execute\b|\bio\s*\.\s*popen\b|\bload(?:string)?\s*\(|\bpackage\s*\.\s*loadlib\b"),
)
_R_LANGUAGE = _ScriptLanguage(
    re.compile(
        r"\b(?:writeLines|sink|file\.create|file\.remove|file\.rename|file\.copy|file\.append|file\.symlink|"
        r"file\.link|unlink|dir\.create|saveRDS|save|save\.image|write\.csv2?|write\.table|writeBin|writeChar|"
        r"download\.file|zip|unzip|untar|tar)\s*\(|\bfile\s*="
    ),
    re.compile(r"\b(?:file|gzfile|bzfile|xzfile)\s*\("),
    re.compile(r"\b(?:system2?|shell|shell\.exec|pipe|eval|evalq|parse|do\.call|match\.fun)\s*\("),
)
_JULIA_LANGUAGE = _ScriptLanguage(
    re.compile(r"\b(?:rm|mv|cp|touch|mkdir|mkpath|symlink|hardlink|chmod|chown|download|writedlm|truncate)\s*\("),
    re.compile(r"\bopen\s*\("),
    re.compile(r"\b(?:run|pipeline|eval|include_string|ccall)\b|Meta\s*\.\s*parse|@eval|`"),
)
_SCRIPT_LANGUAGES = {
    "perl": _PERL_LANGUAGE,
    "ruby": _RUBY_LANGUAGE,
    "php": _PHP_LANGUAGE,
    "lua": _LUA_LANGUAGE,
    "luajit": _LUA_LANGUAGE,
    "r": _R_LANGUAGE,
    "rscript": _R_LANGUAGE,
    "julia": _JULIA_LANGUAGE,
}

_ENCODING_LITERAL_RE = re.compile(
    r"^(?:utf-?(?:8|16|32)(?:-?(?:le|be|sig))?|ascii|latin-?1|ucs-?2|binary|base64|hex)$",
    re.IGNORECASE,
)


def _is_path_type(name: str) -> bool:
    return name.rsplit(".", 1)[-1] in _PYTHON_PATH_TYPES


def _is_known_python_call(name: str) -> bool:
    return (
        name in _PYTHON_WRITE_CALLS
        or name in _PYTHON_OPEN_CALLS
        or name in _PYTHON_SPAWN_CALLS
        or name.startswith(_PYTHON_SPAWN_PREFIXES)
    )


class _PythonNames:
    """The dotted module path every imported or rebound name stands for.

    `import os as o`, `from shutil import rmtree`, `from os import *`, and
    `o = __import__('os')` all bind a local name to a module or a function,
    and a call through that name is judged as a call through the full path.
    """

    def __init__(self, tree: ast.AST) -> None:
        self.aliases: Dict[str, str] = {}
        self.stars: List[str] = []

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.asname:
                        self.aliases[alias.asname] = alias.name
            elif isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    if alias.name == "*":
                        self.stars.append(node.module)
                    else:
                        self.aliases[alias.asname or alias.name] = node.module + "." + alias.name

        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                module = self.imported(node.value)

                if module:
                    self.aliases[node.targets[0].id] = module

    def qualified(self, node: ast.AST) -> str:
        """The dotted name an expression refers to, or "" when it is not a name."""
        if isinstance(node, ast.Name):
            if node.id in self.aliases:
                return self.aliases[node.id]

            starred = [module + "." + node.id for module in self.stars]

            return next((name for name in starred if _is_known_python_call(name)), node.id)

        if isinstance(node, ast.Attribute):
            owner = self.qualified(node.value)
            return owner + "." + node.attr if owner else ""

        if isinstance(node, ast.Call):
            return self.imported(node) or self._looked_up(node)

        return ""

    def imported(self, node: ast.AST) -> str:
        """The module an __import__ or import_module call loads, if it is one."""
        if not isinstance(node, ast.Call) or not node.args:
            return ""

        if self.qualified(node.func) not in _PYTHON_IMPORT_CALLS:
            return ""

        module = node.args[0]

        if isinstance(module, ast.Constant) and isinstance(module.value, str):
            return module.value

        return _COMPUTED

    def _looked_up(self, call: ast.Call) -> str:
        """The attribute a getattr call reads, spelled as a dotted name."""
        if self.qualified(call.func) not in ("getattr", "builtins.getattr") or len(call.args) < 2:
            return ""

        owner = self.qualified(call.args[0])
        attribute = call.args[1]

        if not owner:
            return ""

        if isinstance(attribute, ast.Constant) and isinstance(attribute.value, str):
            return owner + "." + attribute.value

        return owner + "." + _COMPUTED


def _is_computed_call(name: str) -> bool:
    """True for a call through a module or attribute chosen at run time."""
    parts = name.split(".")

    if _COMPUTED not in parts:
        return False

    return parts[0] == _COMPUTED or parts[0] in _PYTHON_WATCHED_MODULES


class _PythonScope:
    """What each name was last assigned, as far as a literal reveals it."""

    def __init__(self, tree: ast.AST, names: _PythonNames) -> None:
        self.names = names
        self.values: Dict[str, Optional[str]] = {}
        self.paths: Set[str] = set()

        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign):
                continue

            for target in node.targets:
                if isinstance(target, ast.Name):
                    self.values[target.id] = self.value(node.value)

                    if self.is_path(node.value):
                        self.paths.add(target.id)

    def value(self, node: ast.AST) -> Optional[str]:
        """The string a path expression evaluates to, or None when unknown."""
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value

        if isinstance(node, ast.Name):
            return self.values.get(node.id)

        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return self._joined([node.left, node.right])

        if isinstance(node, ast.Call) and _is_path_type(self.names.qualified(node.func)):
            return self._joined(node.args) if node.args else "."

        return None

    def is_path(self, node: ast.AST) -> bool:
        if isinstance(node, ast.Name):
            return node.id in self.paths

        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return self.is_path(node.left)

        return isinstance(node, ast.Call) and _is_path_type(self.names.qualified(node.func))

    def _joined(self, parts: List[ast.AST]) -> Optional[str]:
        values = [self.value(part) for part in parts]

        if any(value is None for value in values):
            return None

        return "/".join(value for value in values if value is not None)


def _argument(call: ast.Call, position: int, keyword: str = "") -> Optional[ast.AST]:
    if position < len(call.args):
        return call.args[position]

    return next((item.value for item in call.keywords if keyword and item.arg == keyword), None)


def _opens_for_writing(call: ast.Call, name: str) -> bool:
    if name == "os.open":
        flags = _argument(call, 1, "flags")
        return flags is not None and bool(_PYTHON_OS_OPEN_WRITE_RE.search(ast.unparse(flags)))

    return _is_write_mode(_argument(call, 1, "mode"))


def _is_write_mode(mode: Optional[ast.AST]) -> bool:
    """True for a mode that writes, and for one the gate cannot read."""
    if mode is None:
        return False

    if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
        return any(char in mode.value for char in "wax+")

    return True


def _python_executed(call: ast.Call, depth: int) -> Tuple[List[Optional[str]], List[Optional[str]]]:
    """What a string handed to exec, eval, or compile writes when it runs."""
    source = _argument(call, 0, "source")

    if not (isinstance(source, ast.Constant) and isinstance(source.value, str)):
        return [None], []

    if depth >= _PYTHON_MAX_EXEC_DEPTH:
        return [None], []

    try:
        tree = ast.parse(source.value)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return [], []

    return _python_writes(tree, depth + 1)


@functools.lru_cache(maxsize=None)
def _standard_module_names() -> FrozenSet[str]:
    """The top-level module names the standard library ships.

    Python 3.10 and later list them in sys.stdlib_module_names. Python 3.9,
    the oldest the hooks run on, has no such list, so there they are read from
    the standard library folder, its lib-dynload folder and, on Windows, the
    DLLs folder: every module file and every package folder. A folder that
    cannot be read adds nothing, which judges more imports as unread code.
    """
    listed = getattr(sys, "stdlib_module_names", None)

    if listed is not None:
        return frozenset(listed)

    library = Path(os.__file__).parent
    names = set()

    for folder in (library, library / "lib-dynload", Path(sys.base_prefix) / "DLLs"):
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue

        for entry in entries:
            if entry.suffix in (".py", ".so", ".pyd"):
                names.add(entry.name.split(".", 1)[0])
            elif (entry / "__init__.py").is_file():
                names.add(entry.name)

    return frozenset(names)


def _loads_unread_code(module: str) -> bool:
    """True when importing a module may run code outside the standard library.

    That is any module the standard library does not ship, a relative import,
    and a standard module shadowed by a file of the same name in the directory
    the program runs in, which `python -c` searches first.
    """
    top = module.split(".", 1)[0]

    if not top:
        return True

    if top in sys.builtin_module_names:
        return False

    if top not in _standard_module_names():
        return True

    # After a directory change the gate does not know which folder the
    # program runs in, so it cannot rule a shadowing file out.
    if _CHANGES_DIRECTORY:
        return True

    bases = _current_bases()
    shadows = (top + ".py", top + ".pyc", top + ".pyd", top + ".so", top + "/__init__.py")

    for base in bases:
        try:
            if any((base / shadow).exists() for shadow in shadows):
                return True
        except (OSError, ValueError):
            return True

    return False


def _imports_unread_code(call: ast.Call) -> bool:
    """True for an __import__ or import_module call whose module is computed or loads code the gate cannot read."""
    module = _argument(call, 0, "name")

    if not (isinstance(module, ast.Constant) and isinstance(module.value, str)):
        return True

    return _loads_unread_code(module.value)


def _keyword_writes(call: ast.Call, name: str, scope: "_PythonScope") -> List[Optional[str]]:
    """What a call in _PYTHON_KEYWORD_WRITES writes, going by the keyword that turns the write on."""
    keyword, files = _PYTHON_KEYWORD_WRITES[name]
    value = next((item.value for item in call.keywords if item.arg == keyword), None)

    if value is None or (isinstance(value, ast.Constant) and not value.value):
        return []

    if not files:
        return [scope.value(value)]

    argument = _argument(call, files[0], files[1])

    return [scope.value(argument) if argument is not None else None]


def _python_writes(tree: ast.AST, depth: int = 0) -> Tuple[List[Optional[str]], List[Optional[str]]]:
    """Every path the program writes and every path it takes away.

    A None entry is a write the gate cannot place.
    """
    names = _PythonNames(tree)
    scope = _PythonScope(tree, names)
    written: List[Optional[str]] = []
    removed: List[Optional[str]] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            written += [None for alias in node.names if _loads_unread_code(alias.name)]
            continue

        if isinstance(node, ast.ImportFrom):
            if node.level or _loads_unread_code(node.module or ""):
                written.append(None)
            continue

        if not isinstance(node, ast.Call):
            continue

        name = names.qualified(node.func)

        if name in _PYTHON_SPAWN_CALLS or name.startswith(_PYTHON_SPAWN_PREFIXES) or _is_computed_call(name) or name in _PYTHON_REGISTRY_WRITES:
            written.append(None)
            continue

        if name in _PYTHON_LOADER_CALLS or (name in _PYTHON_IMPORT_CALLS and _imports_unread_code(node)):
            written.append(None)
            continue

        if name in _PYTHON_KEYWORD_WRITES:
            written += _keyword_writes(node, name, scope)
            continue

        if name in _PYTHON_CODE_CALLS:
            executed_written, executed_removed = _python_executed(node, depth)
            written += executed_written
            removed += executed_removed
            continue

        if name in _PYTHON_OPEN_CALLS or name == "os.open":
            if _opens_for_writing(node, name):
                path = _argument(node, 0, "file" if name != "os.open" else "path")
                written.append(scope.value(path) if path is not None else None)
            continue

        if name in _PYTHON_WRITE_CALLS:
            spec = _PYTHON_WRITE_CALLS[name]
            for bucket, positions in ((written, spec.written), (removed, spec.removed)):
                for position in positions:
                    argument = _argument(node, position)
                    value = scope.value(argument) if argument is not None else None
                    bucket += [] if value in _PYTHON_NO_FILE_NAMES else [value]
            continue

        if not isinstance(node.func, ast.Attribute):
            continue

        method = node.func.attr
        receiver = node.func.value
        known_path = scope.is_path(receiver)

        if method in _PYTHON_PATH_ONLY_WRITES or (known_path and method in _PYTHON_PATH_WRITES):
            written.append(scope.value(receiver))

            if method in _PYTHON_PATH_HARD_LINKS:
                source = _argument(node, 0, "target")
                written.append(scope.value(source) if source is not None else None)
        elif method in ("extractall", "extract"):
            destination = _argument(node, 0 if method == "extractall" else 1, "path")
            written.append(scope.value(destination) if destination is not None else ".")
        elif known_path and method in _PYTHON_PATH_REMOVES:
            removed.append(scope.value(receiver))
        elif known_path and method in _PYTHON_PATH_MOVES:
            removed.append(scope.value(receiver))
            destination = _argument(node, 0, "target")
            written.append(scope.value(destination) if destination is not None else None)
        elif known_path and method == "open" and _is_write_mode(_argument(node, 0, "mode")):
            written.append(scope.value(receiver))

    return written, removed


def _python_code_targets(code: str, powershell: bool = False) -> List[str]:
    """Paths an inline Python program writes, read from its syntax tree.

    Code that does not parse is allowed, because Python refuses to run it. A
    write whose path is not a literal the gate can follow is a path it cannot
    place, which denies, the same as the boundary helpers. So is a call that
    starts another process, a module or attribute picked at run time, and a
    string run through exec or eval that is not itself a literal.
    """
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []

    written, removed = _python_writes(tree)
    targets = _sourced([path for path in written if path is not None], powershell)
    targets += _removal_sourced([path for path in removed if path is not None], powershell)

    if None in written or None in removed:
        targets.append(_UNPLACEABLE_PYTHON_TARGET)

    return targets


# Inline JavaScript has no parser in the standard library, so the gate reads
# the file-system calls it knows by name and takes their path arguments only
# when each one is a plain string literal. Anything else in a path position
# is a path it cannot place, which denies.
_JS_TOOLS = {"node", "nodejs", "bun", "deno"}
_JS_WRITE_CALLS = {
    "writeFile": _PythonWrite(written=(0,)),
    "appendFile": _PythonWrite(written=(0,)),
    "createWriteStream": _PythonWrite(written=(0,)),
    "truncate": _PythonWrite(written=(0,)),
    "mkdir": _PythonWrite(written=(0,)),
    "rm": _PythonWrite(removed=(0,)),
    "rmdir": _PythonWrite(removed=(0,)),
    "unlink": _PythonWrite(removed=(0,)),
    "rename": _PythonWrite(written=(1,), removed=(0,)),
    "copyFile": _PythonWrite(written=(1,)),
    "cp": _PythonWrite(written=(1,)),
    "symlink": _PythonWrite(written=(1,)),
    "link": _PythonWrite(written=(0, 1)),
    "DatabaseSync": _PythonWrite(written=(0,)),
    "Database": _PythonWrite(written=(0,)),
    "Bun.write": _PythonWrite(written=(0,)),
    "Deno.writeTextFile": _PythonWrite(written=(0,)),
    "Deno.writeFile": _PythonWrite(written=(0,)),
    "Deno.create": _PythonWrite(written=(0,)),
    "Deno.mkdir": _PythonWrite(written=(0,)),
    "Deno.truncate": _PythonWrite(written=(0,)),
    "Deno.remove": _PythonWrite(removed=(0,)),
    "Deno.rename": _PythonWrite(written=(1,), removed=(0,)),
    "Deno.copyFile": _PythonWrite(written=(1,)),
    "Deno.symlink": _PythonWrite(written=(1,)),
    "Deno.link": _PythonWrite(written=(0, 1)),
}
_JS_IDENTIFIER = r"[A-Za-z_$][\w$]*"
_JS_CALL_RE = re.compile(r"(?<![\w$])(?:(?P<owner>Bun|Deno)\s*\.\s*)?(?P<ident>" + _JS_IDENTIFIER + r")\s*\(")
# Starting a process, or running a string as code. What either one does is
# outside the text the gate reads, so each is a write it cannot place. A
# require or import of a name that is not a literal may load any module.
_JS_OPAQUE_RE = re.compile(
    r"child_process|\bBun\s*\.\s*(?:spawn|spawnSync|\$)|\bDeno\s*\.\s*(?:Command|run)\b"
    r"|(?<![\w$.])eval\s*\(|(?<![\w$.])(?:new\s+)?Function\s*\(|\bvm\s*\.\s*run"
    r"|\b(?:require|import)\s*\(\s*[^\s'\"`]"
    r"|\bprocess\s*\.\s*(?:dlopen|binding)\b|\bcreateRequire\b|\bnew\s+Worker\s*\(",
)
# A module specifier handed to require, import() or an import statement.
_JS_SPECIFIER_RE = re.compile(
    r"\b(?:require|import)\s*\(\s*(?P<quote>['\"`])(?P<call>[^'\"`]*)(?P=quote)"
    r"|\b(?:from|import)\s*(?P<squote>['\"])(?P<static>[^'\"]*)(?P=squote)"
)
# Node's built-in modules. Any other specifier loads a file of the project,
# a package installed into it, or code from a URL.
_JS_BUILTIN_MODULES = {
    "assert",
    "async_hooks",
    "buffer",
    "child_process",
    "cluster",
    "console",
    "constants",
    "crypto",
    "dgram",
    "diagnostics_channel",
    "dns",
    "events",
    "fs",
    "http",
    "http2",
    "https",
    "inspector",
    "module",
    "net",
    "os",
    "path",
    "perf_hooks",
    "process",
    "punycode",
    "querystring",
    "readline",
    "repl",
    "stream",
    "string_decoder",
    "timers",
    "tls",
    "trace_events",
    "tty",
    "url",
    "util",
    "v8",
    "vm",
    "wasi",
    "worker_threads",
    "zlib",
}
# A name bound to a whole module, whose members a computed lookup can reach.
_JS_MODULE_BINDING_RE = re.compile(
    r"\b(?:const|let|var)\s+(" + _JS_IDENTIFIER + r")\s*=\s*(?:await\s+)?(?:require|import)\s*\("
    r"|\bimport\s+(?:\*\s+as\s+)?(" + _JS_IDENTIFIER + r")\s+from\b"
)
# Renames that give a file-system call a new local name.
_JS_DESTRUCTURE_RE = re.compile(
    r"\{([^{}]*)\}\s*=\s*(?:await\s+)?(?:require|import)\s*\(|\bimport\s*\{([^{}]*)\}\s*from\b"
)
_JS_RENAME_RE = re.compile(r"^\s*(" + _JS_IDENTIFIER + r")\s*(?::|\s+as\s+)\s*(" + _JS_IDENTIFIER + r")\s*$")
_JS_MEMBER_ALIAS_RE = re.compile(
    r"\b(?:const|let|var)\s+(" + _JS_IDENTIFIER + r")\s*=\s*" + _JS_IDENTIFIER + r"(?:\s*\([^()]*\))?"
    + r"(?:\s*\.\s*" + _JS_IDENTIFIER + r")*\s*\.\s*(" + _JS_IDENTIFIER + r")\s*(?=[;,\n]|$)"
)
_JS_MODULE_OWNERS = ("fs", "fsp", "Bun", "Deno")
# The fs.open flags that write, see the Node.js file system flags reference.
_JS_WRITE_FLAGS = {"w", "wx", "w+", "wx+", "a", "ax", "a+", "ax+", "as", "as+", "r+", "rs+"}
_UNPLACEABLE_JS_TARGET = "inline JavaScript (a write whose path the gate cannot place)"


def _js_aliases(code: str) -> Dict[str, str]:
    """Every local name the code gives to a member of another object."""
    aliases: Dict[str, str] = {}

    for match in _JS_DESTRUCTURE_RE.finditer(code):
        for item in (match.group(1) or match.group(2)).split(","):
            renamed = _JS_RENAME_RE.match(item)

            if renamed:
                aliases[renamed.group(2)] = renamed.group(1)

    for match in _JS_MEMBER_ALIAS_RE.finditer(code):
        aliases[match.group(1)] = match.group(2)

    return aliases


def _js_loads_unread_code(code: str) -> bool:
    """True when the code loads a module that is not built into the runtime."""
    for match in _JS_SPECIFIER_RE.finditer(code):
        specifier = match.group("call") if match.group("call") is not None else match.group("static")
        name = specifier[len("node:") :] if specifier.startswith("node:") else specifier

        if specifier.startswith(("node:", "bun:")) or name.split("/", 1)[0] in _JS_BUILTIN_MODULES:
            continue

        return True

    return False


def _js_is_opaque(code: str) -> bool:
    """True when the code spawns, evaluates, loads a module file, or reaches a module member by a computed name."""
    if _JS_OPAQUE_RE.search(code) or _js_loads_unread_code(code):
        return True

    owners = set(_JS_MODULE_OWNERS)
    owners.update(name for match in _JS_MODULE_BINDING_RE.finditer(code) for name in match.groups() if name)
    owner = "(?<![\\w$.])(?:" + "|".join(re.escape(name) for name in sorted(owners)) + ")"
    module = r"\b(?:require|import)\s*\([^()]*\)"
    member = r"(?:\s*(?:\?\.|\.)\s*" + _JS_IDENTIFIER + r")*"
    computed = re.compile("(?:" + owner + "|" + module + ")" + member + r"\s*(?:\?\.\s*)?\[")

    return bool(computed.search(code))


def _js_literal(code: str, index: int) -> Tuple[Optional[str], int]:
    """A plain JavaScript string literal at index, and where it ends.

    Anything else, an escape or an interpolation included, is not a literal,
    and the index stays put so the caller skips the argument as code.
    """
    quote = code[index]

    if quote not in "'\"`":
        return None, index

    close = code.find(quote, index + 1)
    text = code[index + 1 : close] if close > 0 else ""

    if close > 0 and "\\" not in text and not (quote == "`" and "${" in text):
        return text, close + 1

    return None, index


def _js_arguments(
    code: str,
    start: int,
    count: int,
    read_literal: Callable[[str, int], Tuple[Optional[str], int]] = _js_literal,
) -> List[Optional[str]]:
    """The first count arguments after an opening parenthesis.

    A plain string literal comes back as its text, and anything else as None.
    """
    arguments: List[Optional[str]] = []
    index = start

    while len(arguments) < count and index < len(code):
        while index < len(code) and code[index] in " \t\r\n":
            index += 1

        if index >= len(code) or code[index] == ")":
            break

        literal, index = read_literal(code, index)
        depth = 0

        while index < len(code):
            char = code[index]

            if char in "([{":
                depth += 1
            elif char in ")]}":
                if depth == 0:
                    break
                depth -= 1
            elif char == "," and depth == 0:
                break
            elif char in "'\"`":
                close = code.find(char, index + 1)
                index = close if close > 0 else len(code)

            if literal is not None and not code[index].isspace():
                literal = None

            index += 1

        arguments.append(literal)

        if index < len(code) and code[index] == ",":
            index += 1
        else:
            break

    return arguments


def _js_code_targets(code: str, powershell: bool = False) -> List[str]:
    written: List[Optional[str]] = []
    removed: List[Optional[str]] = []
    aliases = _js_aliases(code)

    if _js_is_opaque(code):
        written.append(None)

    for match in _JS_CALL_RE.finditer(code):
        owner = match.group("owner")
        ident = aliases.get(match.group("ident"), match.group("ident"))
        base = ident[:-4] if ident.endswith("Sync") and len(ident) > 4 else ident
        name = owner + "." + base if owner else base

        if name == "open":
            mode = _js_arguments(code, match.end(), 2)

            if len(mode) == 2 and (mode[1] is None or mode[1] in _JS_WRITE_FLAGS):
                written.append(mode[0])
            continue

        spec = _JS_WRITE_CALLS.get(name)

        if spec is None:
            continue

        arguments = _js_arguments(code, match.end(), 1 + max(spec.written + spec.removed))

        for bucket, positions in ((written, spec.written), (removed, spec.removed)):
            for position in positions:
                bucket.append(arguments[position] if position < len(arguments) else None)

    written = [path for path in written if path not in _PYTHON_NO_FILE_NAMES]
    targets = _sourced([path for path in written if path is not None], powershell)
    targets += _removal_sourced([path for path in removed if path is not None], powershell)

    if None in written or None in removed:
        targets.append(_UNPLACEABLE_JS_TARGET)

    return targets


def _tee_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    return _sourced(_operands(tokens[1:]), powershell)


def _joined(directory: str, name: str) -> str:
    """name placed inside directory, spelled with a forward slash."""
    return directory.rstrip("/\\") + "/" + name


def _under(directory: str, path: str) -> str:
    """path as seen from directory, unless it is absolute or there is no directory."""
    if not directory or _as_path(path).is_absolute():
        return path

    return _joined(directory, path)


def _is_existing_directory(target: str) -> bool:
    """True when target names a directory on disk, from any base."""
    if _has_glob(target):
        return False

    path = _as_path(target)
    bases = _current_bases()

    for base in bases:
        try:
            if (path if path.is_absolute() else base / path).is_dir():
                return True
        except (OSError, ValueError):
            continue

    return False


def _copy_destinations(sources: List[str], destination: str) -> List[str]:
    """Where each source lands: inside destination when it is a directory."""
    if not destination:
        return []

    if destination.endswith(("/", "\\")) or destination in (".", "..") or _is_existing_directory(destination):
        names = [PurePosixPath(source.replace("\\", "/")).name for source in sources]
        return [_joined(destination, name) for name in names if name] or [destination]

    return [destination]


def _links_hard(name: str, flags: List[str]) -> bool:
    """True when ln makes a hard link, which it does unless told -s, or cp is told -l."""
    short = [flag for flag in flags if flag.startswith("-") and not flag.startswith("--")]

    if name == "ln":
        return "--symbolic" not in flags and not any("s" in flag[1:] for flag in short)

    return name == "cp" and ("--link" in flags or any("l" in flag[1:] for flag in short))


def _copy_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """Where a copy, a move or a link lands, plus a hard link's own source.

    A hard link shares the file itself, so a link made outside the project,
    or at the task list, to a project file is a way to write that file later.
    rsync --link-dest hard-links every unchanged file out of that directory.
    """
    targets = _copy_landings(tokens, powershell)
    operands = _operands(tokens[1:], _COPY_VALUE_FLAGS)
    name = _basename(tokens[0])

    if name == "rsync":
        return targets + _sourced([value for _flag, value in _long_or_short_values(tokens, "--link-dest", "--link-dest")], powershell)

    if not _links_hard(name, tokens[1:]):
        return targets

    has_directory = any(token in ("-t", "--target-directory") or token.startswith("--target-directory=") for token in tokens)
    sources = operands if has_directory or len(operands) < 2 else operands[:-1]

    return targets + _sourced(sources, powershell)


def _copy_landings(tokens: List[str], powershell: bool = False) -> List[str]:
    directory = ""

    for index, token in enumerate(tokens):
        if token in ("-t", "--target-directory") and index + 1 < len(tokens):
            directory = tokens[index + 1]
        elif token.startswith("--target-directory="):
            directory = token.split("=", 1)[1]

    operands = _operands(tokens[1:], _COPY_VALUE_FLAGS)

    if _basename(tokens[0]) == "install" and any(_is_install_directory_flag(flag) for flag in tokens[1:]):
        return _sourced(operands, powershell)

    if directory:
        return _sourced(_copy_destinations(operands, directory.rstrip("/\\") + "/"), powershell)

    if len(operands) < 2:
        return []

    landings = _copy_destinations(operands[:-1], operands[-1])

    if _copies_into_the_destination(tokens, operands[:-1]):
        landings.append(operands[-1])

    return _sourced(landings, powershell)


def _copies_into_the_destination(tokens: List[str], sources: List[str]) -> bool:
    """True when the copy writes a source's contents straight into the destination itself.

    cp -T and --no-target-directory treat the destination as the copy, and
    rsync copies a source named with a trailing slash into the destination
    rather than into a folder of the source's name, so every file below the
    destination can be written.
    """
    name = _basename(tokens[0])

    if name == "cp" and any(
        token == "--no-target-directory" or (token.startswith("-") and not token.startswith("--") and "T" in token[1:])
        for token in tokens[1:]
    ):
        return True

    return name == "rsync" and any(source.endswith(("/", "\\")) for source in sources)


def _is_install_directory_flag(flag: str) -> bool:
    """install -d creates every operand as a directory instead of copying."""
    return flag == "--directory" or (flag.startswith("-") and not flag.startswith("--") and "d" in flag[1:])


_FSUTIL_FILE_WRITES = {"createnew", "seteof", "setzerodata", "setvaliddata", "setshortname", "setcasesensitiveinfo"}


def _fsutil_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """fsutil hardlink create <new> <existing>, where both name the same file, and fsutil file writers."""
    words = [token.lower() for token in tokens[1:3]]

    if words == ["hardlink", "create"]:
        return _sourced(tokens[3:5], powershell)

    if len(tokens) > 3 and words[:1] == ["file"] and words[1:2] and words[1] in _FSUTIL_FILE_WRITES:
        return _sourced(tokens[3:4], powershell)

    return []


# A Windows tool's switch: /x, /x:value, or //x as Git Bash spells it so MSYS
# leaves it alone. A POSIX path such as /tmp also fits, which errs toward
# reading a destination as a switch and so toward the current directory.
_WINDOWS_SWITCH_RE = re.compile(r"^//?[A-Za-z?][\w:+\-.*]*$")


def _is_windows_switch(token: str) -> bool:
    return bool(_WINDOWS_SWITCH_RE.match(token)) or token.startswith("-") and len(token) > 1


def _switches(tokens: List[str]) -> List[str]:
    return [token.lstrip("/-").lower() for token in tokens[1:] if _is_windows_switch(token)]


def _windows_operands(tokens: List[str], value_switches: AbstractSet[str] = frozenset()) -> List[str]:
    operands: List[str] = []
    skip = False

    for token in tokens[1:]:
        if skip:
            skip = False
        elif _is_windows_switch(token):
            skip = token.lstrip("/-").lower() in value_switches
        else:
            operands.append(token)

    return operands


def _xcopy_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """xcopy and replace write into their second operand, or the current directory."""
    operands = _windows_operands(tokens)

    return _sourced(operands[1:2] or ["."], powershell) if operands else []


def _robocopy_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """robocopy writes and purges the destination, and /MOV or /MOVE takes the source away."""
    operands = _windows_operands(tokens)

    if len(operands) < 2:
        return []

    moved = _removal_sourced(operands[:1], powershell) if {"mov", "move"} & set(_switches(tokens)) else []

    return _sourced(operands[1:2], powershell) + moved


def _expand_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """expand.exe writes its last operand, or the current directory when it names one file."""
    operands = _windows_operands(tokens)

    return _sourced(operands[-1:] if len(operands) > 1 else ["."], powershell) if operands else []


def _esentutl_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """esentutl /y copies to /d, and every other mode rewrites the database it names."""
    switches = _switches(tokens)

    if "y" in switches:
        return _sourced(_switch_values(tokens, "d"), powershell)

    return _sourced(_windows_operands(tokens, {"d", "l", "s", "t", "f", "o", "i"}), powershell)


def _switch_values(tokens: List[str], switch: str) -> List[str]:
    """Every value a /switch takes, as the next word or after a colon."""
    values: List[str] = []

    for index, token in enumerate(tokens[1:], start=1):
        if not _is_windows_switch(token):
            continue

        name, _colon, attached = token.lstrip("/-").partition(":")

        if name.lower() != switch:
            continue

        if attached:
            values.append(attached)
        elif index + 1 < len(tokens):
            values.append(tokens[index + 1])

    return values


_CERTUTIL_CODECS = {"decode", "decodehex", "encode", "encodehex"}


def _certutil_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """certutil -decode and its kin write their second file, -urlcache -f its download."""
    switches = set(_switches(tokens))
    operands = _windows_operands(tokens)

    if switches & _CERTUTIL_CODECS:
        return _sourced(operands[1:2], powershell)

    if "urlcache" in switches and "f" in switches and operands:
        return _sourced(operands[1:2] or [_url_name(operands[0]) or _UNPLACEABLE_ARGUMENT], powershell)

    return []


def _bitsadmin_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """bitsadmin downloads into each local file it names, and can be told to run a program."""
    switches = set(_switches(tokens))

    if "setnotifycmdline" in switches:
        return [_UNPLACEABLE_SHELL_TARGET]

    operands = _windows_operands(tokens, {"priority", "dynamic"})

    if "transfer" in switches and "upload" not in switches:
        return _sourced(operands[2::2], powershell)

    if "addfile" in switches:
        return _sourced(operands[2:3], powershell)

    return []


def _mklink_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """mklink writes the link, and /H makes a hard link whose target is the same file."""
    operands = _windows_operands(tokens)
    linked = operands[1:2] if "h" in _switches(tokens) else []

    return _sourced(operands[:1] + linked, powershell)


def _truncate_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    return _sourced(_operands(tokens[1:], _TRUNCATE_VALUE_FLAGS), powershell)


def _dd_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    return _sourced([token[3:] for token in tokens[1:] if token.startswith("of=")], powershell)


def _touch_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    return _sourced(_operands(tokens[1:], _TOUCH_VALUE_FLAGS), powershell)


def _mkdir_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    return _sourced(_operands(tokens[1:], _MKDIR_VALUE_FLAGS), powershell)


def _url_name(url: str) -> str:
    """The file name a download keeps from its URL, or "" when there is none."""
    location = url.split("?", 1)[0].split("#", 1)[0].split("://", 1)[-1]

    return location.rsplit("/", 1)[-1] if "/" in location else ""


def _short_option_value(tokens: List[str], index: int, position: int) -> Tuple[str, int]:
    """The value of a short option at a position in a cluster, and the tokens it used."""
    token = tokens[index]
    attached = token[position + 1 :]

    if attached:
        return attached, 1

    return (tokens[index + 1], 2) if index + 1 < len(tokens) else ("", 1)


def _curl_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """Files curl writes: -o and its kin, and -O named after the URL."""
    written: List[str] = []
    urls: List[str] = []
    directory = ""
    remote = False
    index = 1

    while index < len(tokens):
        token = tokens[index]

        if token.startswith("--"):
            flag, equals, inline = token.partition("=")
            value = inline if equals else (tokens[index + 1] if index + 1 < len(tokens) else "")

            if flag in _CURL_REMOTE_LONGS:
                remote = True
            elif flag == "--output-dir":
                directory = value
            elif flag in _CURL_WRITE_LONGS:
                written.append(value)
            else:
                index += 1
                continue

            index += 1 if equals or flag in _CURL_REMOTE_LONGS else 2
            continue

        if token.startswith("-") and len(token) > 1:
            used = 1

            for position, char in enumerate(token[1:], start=1):
                if char == "O":
                    remote = True
                    continue

                if char in _CURL_VALUE_SHORTS:
                    value, used = _short_option_value(tokens, index, position)

                    if char in _CURL_WRITE_SHORTS:
                        written.append(value)
                    break

            index += used
            continue

        urls.append(token)
        index += 1

    if remote:
        written += [name for name in (_url_name(url) for url in urls) if name]

    written = [_under(directory, path) for path in written if path and path != "-"]

    return _sourced(written, powershell)


def _wget_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """Files wget writes: the document, its logs, and by default the URL's file name."""
    written: List[str] = []
    urls: List[str] = []
    document: Optional[str] = None
    prefix = ""
    spider = False
    index = 1

    while index < len(tokens):
        token = tokens[index]

        if token.startswith("--"):
            flag, equals, inline = token.partition("=")
            value = inline if equals else (tokens[index + 1] if index + 1 < len(tokens) else "")
            used = 1 if equals else 2

            if flag == "--spider":
                spider = True
                used = 1
            elif flag == "--output-document":
                document = value
            elif flag in ("--output-file", "--append-output"):
                written.append(value)
            elif flag == "--directory-prefix":
                prefix = value
            else:
                used = 1

            index += used
            continue

        if token.startswith("-") and len(token) > 1:
            used = 1

            for position, char in enumerate(token[1:], start=1):
                if char in _WGET_VALUE_SHORTS:
                    value, used = _short_option_value(tokens, index, position)

                    if char == "O":
                        document = value
                    elif char in "oa":
                        written.append(value)
                    elif char == "P":
                        prefix = value
                    break

            index += used
            continue

        urls.append(token)
        index += 1

    if document is not None:
        written.append(document)
    elif not spider:
        written += [_under(prefix, _url_name(url) or "index.html") for url in urls]

    return _sourced([path for path in written if path and path != "-"], powershell)


def _tar_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """Where tar extracts to, or the archive it creates, appends to, or updates."""
    rest = tokens[1:]
    letters = ""
    archive = ""
    directory = "."

    if rest and not rest[0].startswith("-"):
        letters = rest[0]
        rest = rest[1:]

        if "f" in letters and rest:
            archive = rest[0]
            rest = rest[1:]

    index = 0

    while index < len(rest):
        token = rest[index]

        if token.startswith("--"):
            flag, equals, inline = token.partition("=")
            value = inline if equals else (rest[index + 1] if index + 1 < len(rest) else "")

            if flag in ("--directory", "--file"):
                directory, archive = (value, archive) if flag == "--directory" else (directory, value)
                index += 1 if equals else 2
                continue

            letters += _TAR_LONG_MODES.get(flag, "")
            index += 1
            continue

        if token.startswith("-") and len(token) > 1:
            used = 1

            for position, char in enumerate(token[1:], start=1):
                if char in "fC":
                    value, used = _short_option_value(rest, index, position)
                    directory, archive = (value, archive) if char == "C" else (directory, value)
                    break

                letters += char

            index += used
            continue

        index += 1

    if "x" in letters:
        return _sourced([directory], powershell)

    if any(mode in letters for mode in "cru") and archive and archive != "-":
        return _sourced([archive], powershell)

    return []


def _unzip_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """Where unzip extracts to, which is the working directory unless -d names one."""
    flags = tokens[1:]

    if any(flag in _UNZIP_READ_FLAGS for flag in flags):
        return []

    directory = next(
        (flags[index + 1] for index, flag in enumerate(flags[:-1]) if flag == "-d"),
        next((flag[2:] for flag in flags if flag.startswith("-d") and len(flag) > 2), "."),
    )

    return _sourced([directory], powershell)


def _removal_sourced(candidates: List[str], powershell: bool = False) -> List[str]:
    """Candidates a removal or a move would take away from the repository."""
    return [candidate for candidate in candidates if _is_removal_target(candidate, powershell)]


def _remove_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    return _removal_sourced(_operands(tokens[1:]), powershell)


def _move_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """What mv writes to, plus every source it would take out of place.

    With -t every operand is a source, otherwise the last one is the
    destination and everything before it is a source.
    """
    operands = _operands(tokens[1:], _COPY_VALUE_FLAGS)
    targeted = any(
        token in ("-t", "--target-directory") or token.startswith("--target-directory=")
        for token in tokens
    )
    sources = operands if targeted else operands[:-1]

    return _copy_targets(tokens, powershell) + _removal_sourced(sources, powershell)


def _patch_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """A patch writes whatever the diff says, so only a check run is allowed."""
    flags = tokens[1:]

    if any(flag in _PATCH_CHECK_FLAGS for flag in flags):
        return []

    named = _sourced(_operands(flags, _PATCH_VALUE_FLAGS), powershell)

    return named or [_basename(tokens[0])]


def _git_dry_run(flags: List[str]) -> bool:
    return any(
        flag == "--dry-run" or (flag.startswith("-") and not flag.startswith("--") and "n" in flag[1:])
        for flag in flags
    )


def _git_stash_paths(rest: List[str]) -> List[str]:
    """The working-tree paths a git stash invocation rewrites."""
    operands = _operands(rest, _GIT_STASH_VALUE_FLAGS)

    if operands and operands[0].lower() in _GIT_STASH_ACTIONS:
        action, pathspecs = operands[0].lower(), operands[1:]
    else:
        action, pathspecs = "push", operands

    if action == "push":
        return pathspecs or ["."]

    return ["."] if action in _GIT_STASH_WRITES else []


_GIT_COMMAND_KEYS = {
    "core.pager",
    "core.editor",
    "core.sshcommand",
    "core.fsmonitor",
    "core.hookspath",
    "core.askpass",
    "core.gitproxy",
    "sequence.editor",
    "diff.external",
    "gpg.program",
    "credential.helper",
    "uploadpack.packobjectshook",
}


def _git_config_runs_a_program(setting: str) -> bool:
    """True for a setting that makes git run a program, or read more settings, the gate cannot place."""
    key, _equals, value = setting.partition("=")
    key = key.lower()

    if key.startswith("alias."):
        return value.startswith("!") or not value

    return (
        key in _GIT_COMMAND_KEYS
        or key.startswith(("pager.", "filter.", "include.", "includeif."))
        or key.endswith((".textconv", ".command", ".driver", ".cmd"))
    )


# Options naming a file git writes its output to, on diff, log, show,
# format-patch, archive and the rest of the diff family. Git also takes any
# unambiguous prefix of a long option, so --out=x is --output=x.
_GIT_OUTPUT_OPTIONS = ("--output", "--output-directory")
_GIT_OUTPUT_PREFIX_MIN = len("--out")
_GIT_OUTPUT_SHORTS = {"format-patch": "-o", "archive": "-o"}
# Subcommands that start a program of the user's choosing, or a server.
_GIT_PROGRAM_SUBCOMMANDS = {"difftool", "mergetool", "instaweb", "web--browse"}
_GIT_CONFIG_VALUE_FLAGS = {"-f", "--file", "--blob", "--type", "--default", "--comment", "--value", "--url"}
_GIT_CONFIG_READ_FLAGS = {"--get", "--get-all", "--get-regexp", "--get-urlmatch", "-l", "--list", "--get-color", "--get-colorbool"}
_GIT_CONFIG_WRITE_FLAGS = {"--unset", "--unset-all", "--add", "--replace-all", "--rename-section", "--remove-section"}
_GIT_CONFIG_ACTIONS = {"get", "list", "set", "unset", "rename-section", "remove-section", "edit"}
_GIT_CONFIG_OUTSIDE_SCOPES = {"--global", "--system"}


def _git_output_option(token: str) -> Optional[str]:
    """The long output option a word spells, abbreviated or not, or None."""
    name = token.split("=", 1)[0]

    if name in _GIT_OUTPUT_OPTIONS:
        return name

    if len(name) >= _GIT_OUTPUT_PREFIX_MIN and "--output".startswith(name):
        return "--output"

    return None


def _git_output_files(subcommand: str, rest: List[str]) -> List[str]:
    """Every file or directory a git subcommand writes its output into."""
    files: List[str] = []
    short = _GIT_OUTPUT_SHORTS.get(subcommand)

    for index, token in enumerate(rest):
        following = rest[index + 1] if index + 1 < len(rest) else ""

        if token == "--":
            break

        if _git_output_option(token):
            files.append(token.split("=", 1)[1] if "=" in token else following)
        elif short and token == short:
            files.append(following)
        elif short and token.startswith(short) and len(token) > len(short):
            files.append(token[len(short) :])

    if subcommand == "format-patch" and not files and "--stdout" not in rest:
        files.append(".")

    if subcommand == "bundle":
        operands = _operands(rest)
        files += operands[1:2] if operands[:1] == ["create"] else []

    return [path for path in files if path]


def _git_config_targets(rest: List[str]) -> List[str]:
    """The configuration file a git config call writes, _UNPLACEABLE_SHELL_TARGET for a setting that runs a program."""
    flags = [token.split("=", 1)[0] for token in rest if token.startswith("-")]
    operands = _operands(rest, _GIT_CONFIG_VALUE_FLAGS)
    action = operands[0] if operands and operands[0] in _GIT_CONFIG_ACTIONS else ""
    arguments = operands[1:] if action else operands

    if action in ("get", "list") or any(flag in _GIT_CONFIG_READ_FLAGS for flag in flags):
        return []

    edits = action == "edit" or "-e" in flags or "--edit" in flags
    writes = edits or bool(action) or any(flag in _GIT_CONFIG_WRITE_FLAGS for flag in flags) or len(arguments) >= 2

    if not writes:
        return []

    setting = arguments[0] + "=" + (arguments[1] if len(arguments) > 1 else "") if arguments else ""

    if edits or (setting and _git_config_runs_a_program(setting)):
        return [_UNPLACEABLE_SHELL_TARGET]

    named = _option_value(["config"] + rest, ("-f", "--file"))

    if named:
        return [named]

    return [] if any(flag in _GIT_CONFIG_OUTSIDE_SCOPES for flag in flags) else [".git/config"]


def _git_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    index = 1
    directory = ""

    while index < len(tokens):
        token = tokens[index]

        if token == "-c" and index + 1 < len(tokens) and _git_config_runs_a_program(tokens[index + 1]):
            return [_UNPLACEABLE_SHELL_TARGET]

        if token.startswith("--config-env=") and _git_config_runs_a_program(token.split("=", 1)[1].rsplit("=", 1)[0] + "="):
            return [_UNPLACEABLE_SHELL_TARGET]

        if token in ("-C", "--work-tree") and index + 1 < len(tokens):
            directory = _under(directory, tokens[index + 1])
            index += 2
            continue

        if token.startswith("--work-tree="):
            directory = _under(directory, token.split("=", 1)[1])
            index += 1
            continue

        if token in _GIT_VALUE_FLAGS:
            index += 2
            continue

        if token.startswith("-"):
            index += 1
            continue

        break

    if index >= len(tokens):
        return []

    subcommand = tokens[index].lower()
    rest = tokens[index + 1 :]

    if subcommand in _GIT_PROGRAM_SUBCOMMANDS:
        return [_UNPLACEABLE_SHELL_TARGET]

    if subcommand == "grep" and any(token.startswith(("-O", "--open-files-in-pager")) for token in rest):
        return [_UNPLACEABLE_SHELL_TARGET]

    if subcommand == "config":
        written = _git_config_targets(rest)

        if written[:1] == [_UNPLACEABLE_SHELL_TARGET]:
            return written

        return _sourced([_under(directory, path) for path in written], powershell)

    outputs = _sourced([_under(directory, path) for path in _git_output_files(subcommand, rest)], powershell)

    return outputs + _git_subcommand_targets(subcommand, rest, directory, powershell)


def _git_subcommand_targets(subcommand: str, rest: List[str], directory: str, powershell: bool) -> List[str]:
    """The working-tree paths a git subcommand rewrites, read from `directory` when git -C named one."""

    def placed(paths: List[str]) -> List[str]:
        return _sourced([_under(directory, path) for path in paths], powershell)

    if subcommand in _GIT_PATCH_SUBCOMMANDS:
        if any(flag in _GIT_PATCH_CHECK_FLAGS for flag in rest):
            return []

        return _sourced([directory], powershell) if directory else ["git " + subcommand]

    if subcommand in _GIT_SWITCH_SUBCOMMANDS and any(flag in _GIT_FORCE_FLAGS for flag in rest):
        return placed(["."])

    if subcommand in _GIT_TREE_SUBCOMMANDS:
        if "--staged" in rest and "--worktree" not in rest and "-W" not in rest:
            return []

        if subcommand in _GIT_AMBIGUOUS_SUBCOMMANDS:
            return _checkout_targets(rest, powershell, directory)

        return placed(_operands(rest, _GIT_CHECKOUT_VALUE_FLAGS))

    if subcommand == "clean":
        return [] if _git_dry_run(rest) else placed(_operands(rest, {"-e", "--exclude"}) or ["."])

    if subcommand == "rm":
        if _git_dry_run(rest) or "--cached" in rest:
            return []

        return placed(_operands(rest, {"--pathspec-from-file"}) or ["."])

    if subcommand == "mv":
        return [] if _git_dry_run(rest) else placed(_operands(rest))

    if subcommand == "reset":
        return placed(["."]) if any(flag in _GIT_WORKTREE_RESETS for flag in rest) else []

    if subcommand == "stash":
        return placed(_git_stash_paths(rest))

    return []


def _checkout_targets(rest: List[str], powershell: bool = False, directory: str = "") -> List[str]:
    """git checkout is ambiguous only with a single bare operand and no --:
    the same bare word can switch to a branch or revert a file. With two or
    more operands and no --, git's own rule removes the ambiguity instead:
    operand zero is always a tree-ish and every operand after it is always a
    pathspec, so `git checkout HEAD~1 tools/gen.py` writes that file
    unconditionally even when it does not currently exist in the working
    tree. What follows -- is unconditionally a pathspec in every case. A
    lone bare operand (with no -- and no second operand) counts only when it
    is a git magic pathspec (see _WILDCARD_PATHSPECS) or resolves to a path
    that actually exists, so `git checkout master` is read as the branch it
    is rather than a file write. Every path is read from `directory` when a
    `git -C` named one.
    """
    if "--" in rest:
        split = rest.index("--")
        candidates = _operands(rest[:split], _GIT_CHECKOUT_VALUE_FLAGS)
        pathspecs = list(rest[split + 1 :])
    else:
        candidates = _operands(rest, _GIT_CHECKOUT_VALUE_FLAGS)
        pathspecs = []

    if not pathspecs and len(candidates) >= 2:
        return _sourced([_under(directory, path) for path in candidates[1:]], powershell)

    ambiguous = [
        candidate
        for candidate in candidates
        if candidate in _WILDCARD_PATHSPECS or _path_exists_in_repo(_under(directory, candidate))
    ]

    return _sourced([_under(directory, path) for path in pathspecs + ambiguous], powershell)


# PowerShell binds each argument to a named parameter, by name, by any
# unambiguous prefix of the name, by `-Name:value`, or by position, and it
# splits an unquoted comma list into an array. _ps_bind reproduces that for
# the cmdlets the gate judges, so `Copy-Item -Destination src/x -Path /tmp/a`
# and `Remove-Item a,..` place every path where PowerShell would.
class _Cmdlet(NamedTuple):
    positional: Tuple[str, ...]
    parameters: AbstractSet[str]
    aliases: Dict[str, str] = {}


_PS_UNBOUND = "*"
_PS_COMMON_VALUE_PARAMS = frozenset(
    {
        "-erroraction",
        "-ea",
        "-warningaction",
        "-wa",
        "-informationaction",
        "-infa",
        "-errorvariable",
        "-ev",
        "-warningvariable",
        "-wv",
        "-informationvariable",
        "-iv",
        "-outvariable",
        "-ov",
        "-outbuffer",
        "-ob",
        "-pipelinevariable",
        "-pv",
        "-progressaction",
        "-proga",
    }
)
_PS_PARAMETER_ALIASES = {"-lp": "-literalpath", "-pspath": "-literalpath"}
_PS_ITEM_FILTERS = frozenset({"-filter", "-include", "-exclude", "-credential"})
_PS_PATHS = frozenset({"-path", "-literalpath"})
_PS_CONTENT = _PS_PATHS | _PS_ITEM_FILTERS | {"-value", "-encoding", "-stream", "-delimiter"}
_PS_WEB = frozenset(
    {
        "-uri",
        "-outfile",
        "-method",
        "-body",
        "-headers",
        "-infile",
        "-contenttype",
        "-useragent",
        "-credential",
        "-sessionvariable",
        "-websession",
        "-timeoutsec",
        "-maximumredirection",
        "-proxy",
        "-form",
    }
)
_PS_CMDLETS = {
    "remove-item": _Cmdlet(("-path",), _PS_PATHS | _PS_ITEM_FILTERS | {"-stream"}),
    "set-content": _Cmdlet(("-path", "-value"), _PS_CONTENT),
    "add-content": _Cmdlet(("-path", "-value"), _PS_CONTENT),
    "clear-content": _Cmdlet(("-path",), _PS_PATHS | _PS_ITEM_FILTERS | {"-stream"}),
    "set-item": _Cmdlet(("-path", "-value"), _PS_PATHS | _PS_ITEM_FILTERS | {"-value"}),
    "out-file": _Cmdlet(
        ("-filepath", "-encoding"),
        frozenset({"-filepath", "-literalpath", "-encoding", "-inputobject", "-width"}),
        {"-path": "-filepath"},
    ),
    "tee-object": _Cmdlet(
        ("-filepath",),
        frozenset({"-filepath", "-literalpath", "-variable", "-inputobject", "-encoding"}),
        {"-path": "-filepath"},
    ),
    "export-csv": _Cmdlet(("-path",), _PS_PATHS | {"-delimiter", "-encoding", "-inputobject", "-usequotes"}),
    "export-clixml": _Cmdlet(("-path",), _PS_PATHS | {"-depth", "-encoding", "-inputobject"}),
    "new-item": _Cmdlet(
        ("-path",),
        frozenset({"-path", "-name", "-itemtype", "-value", "-credential"}),
        {"-target": "-value", "-type": "-itemtype"},
    ),
    "copy-item": _Cmdlet(("-path", "-destination"), _PS_PATHS | _PS_ITEM_FILTERS | {"-destination", "-tosession", "-fromsession"}),
    "move-item": _Cmdlet(("-path", "-destination"), _PS_PATHS | _PS_ITEM_FILTERS | {"-destination"}),
    "rename-item": _Cmdlet(("-path", "-newname"), _PS_PATHS | {"-newname", "-credential"}),
    "expand-archive": _Cmdlet(("-path", "-destinationpath"), _PS_PATHS | {"-destinationpath"}),
    "compress-archive": _Cmdlet(("-path", "-destinationpath"), _PS_PATHS | {"-destinationpath", "-compressionlevel"}),
    "invoke-webrequest": _Cmdlet(("-uri",), _PS_WEB),
    "invoke-restmethod": _Cmdlet(("-uri",), _PS_WEB),
    "invoke-expression": _Cmdlet(("-command",), frozenset({"-command"})),
    "start-transcript": _Cmdlet(("-path",), _PS_PATHS | {"-outputdirectory"}),
    "set-itemproperty": _Cmdlet(("-path", "-name", "-value"), _PS_PATHS | _PS_ITEM_FILTERS | {"-name", "-value", "-type"}),
    "start-process": _Cmdlet(
        ("-filepath", "-argumentlist"),
        frozenset(
            {
                "-filepath",
                "-argumentlist",
                "-workingdirectory",
                "-redirectstandardoutput",
                "-redirectstandarderror",
                "-redirectstandardinput",
                "-verb",
                "-windowstyle",
                "-credential",
                "-environment",
            }
        ),
        {"-args": "-argumentlist", "-path": "-filepath", "-rso": "-redirectstandardoutput", "-rse": "-redirectstandarderror"},
    ),
    "get-content": _Cmdlet(
        ("-path",),
        _PS_PATHS | _PS_ITEM_FILTERS | {"-encoding", "-totalcount", "-tail", "-readcount", "-delimiter", "-stream"},
    ),
}
# PowerShell's own aliases, honoured only where PowerShell reads the line,
# since several of them are real programs in a POSIX shell or in cmd.
_PS_ALIASES = {
    "ri": "remove-item",
    "rm": "remove-item",
    "rmdir": "remove-item",
    "rd": "remove-item",
    "del": "remove-item",
    "erase": "remove-item",
    "sc": "set-content",
    "ac": "add-content",
    "clc": "clear-content",
    "si": "set-item",
    "tee": "tee-object",
    "epcsv": "export-csv",
    "ni": "new-item",
    "md": "new-item",
    "mkdir": "new-item",
    "cpi": "copy-item",
    "cp": "copy-item",
    "copy": "copy-item",
    "mi": "move-item",
    "mv": "move-item",
    "move": "move-item",
    "rni": "rename-item",
    "ren": "rename-item",
    "epal": "export-alias",
    "epsn": "export-pssession",
    "sp": "set-itemproperty",
    "saps": "start-process",
    "start": "start-process",
    "iwr": "invoke-webrequest",
    "irm": "invoke-restmethod",
    "iex": "invoke-expression",
    "gc": "get-content",
    "cat": "get-content",
    "type": "get-content",
    "echo": "write-output",
    "write": "write-output",
}
# The aliases that name no program anywhere else, so they are safe to read
# as the cmdlet from any shell, as the gate always has.
_PS_PORTABLE_ALIASES = {"ri", "del", "erase", "ac", "clc", "ni", "cpi", "mi", "rni", "ren"}


def _is_number(token: str) -> bool:
    return token[1:].replace(".", "", 1).isdigit()


def _ps_parameter(name: str, cmdlet: _Cmdlet) -> str:
    """The value-taking parameter a -Name token selects, or "" for a switch."""
    name = cmdlet.aliases.get(name, _PS_PARAMETER_ALIASES.get(name, name))
    known = cmdlet.parameters | _PS_COMMON_VALUE_PARAMS

    if name in known:
        return name

    matches = [parameter for parameter in known if parameter.startswith(name)]

    return matches[0] if len(matches) == 1 else ""


def _ps_bind(tokens: List[str], cmdlet: _Cmdlet) -> Dict[str, List[str]]:
    """Every value a cmdlet call binds, keyed by lowercase parameter name.

    Values PowerShell would bind to no parameter the gate knows land under
    _PS_UNBOUND, so a caller can still judge them.
    """
    bound: Dict[str, List[str]] = {}
    positional: List[str] = []
    literal = False
    index = 1

    while index < len(tokens):
        token = tokens[index]

        if not literal and token == "--":
            literal = True
            index += 1
            continue

        if not literal and token.startswith("-") and len(token) > 1 and not _is_number(token):
            name, colon, inline = token.partition(":")
            parameter = _ps_parameter(name.lower(), cmdlet)

            if not parameter:
                index += 1
                continue

            if colon:
                value = inline
                index += 1
            elif index + 1 < len(tokens):
                value = tokens[index + 1]
                index += 2
            else:
                break

            bound.setdefault(parameter, []).extend(_split_array(value))
            continue

        positional.append(token)
        index += 1

    free = [parameter for parameter in cmdlet.positional if parameter not in bound]

    for parameter, value in zip(free, positional):
        bound.setdefault(parameter, []).extend(_split_array(value))

    bound[_PS_UNBOUND] = [item for value in positional[len(free) :] for item in _split_array(value)]

    return bound


def _ps_values(bound: Dict[str, List[str]], *parameters: str) -> List[str]:
    return [value for parameter in parameters for value in bound.get(parameter, [])]


def _ps_remove_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    bound = _ps_bind(tokens, _PS_CMDLETS["remove-item"])

    return _removal_sourced(_ps_values(bound, "-path", "-literalpath", _PS_UNBOUND), powershell)


def _ps_content_writer(cmdlet: str, *parameters: str) -> Callable[[List[str], bool], List[str]]:
    """A handler for a cmdlet that writes the item its path parameters name."""

    def targets(tokens: List[str], powershell: bool = False) -> List[str]:
        bound = _ps_bind(tokens, _PS_CMDLETS[cmdlet])

        return _sourced(_ps_values(bound, *parameters, _PS_UNBOUND), powershell)

    return targets


def _ps_new_item_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """New-Item writes -Name inside each -Path, or each -Path itself."""
    bound = _ps_bind(tokens, _PS_CMDLETS["new-item"])
    paths = _ps_values(bound, "-path")
    names = _ps_values(bound, "-name")

    if names:
        paths = [_under(path, name) for path in (paths or ["."]) for name in names]

    linked = []

    if any(kind.lower() == "hardlink" for kind in _ps_values(bound, "-itemtype")):
        linked = _ps_values(bound, "-value")

    return _sourced(paths + bound[_PS_UNBOUND] + linked, powershell)


def _ps_copy_bound(bound: Dict[str, List[str]], powershell: bool) -> List[str]:
    sources = _ps_values(bound, "-path", "-literalpath")
    destination = (_ps_values(bound, "-destination") or ["."])[0]

    return _sourced(_copy_destinations(sources, destination) + bound[_PS_UNBOUND], powershell)


def _ps_copy_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    return _ps_copy_bound(_ps_bind(tokens, _PS_CMDLETS["copy-item"]), powershell)


def _ps_move_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    bound = _ps_bind(tokens, _PS_CMDLETS["move-item"])
    moved = _removal_sourced(_ps_values(bound, "-path", "-literalpath"), powershell)

    return _ps_copy_bound(bound, powershell) + moved


def _ps_rename_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """Rename-Item takes each path away and writes the new name beside it."""
    bound = _ps_bind(tokens, _PS_CMDLETS["rename-item"])
    paths = _ps_values(bound, "-path", "-literalpath")
    renamed = [
        _under(str(PurePosixPath(path.replace("\\", "/")).parent), name)
        for path in paths
        for name in _ps_values(bound, "-newname")
    ]

    return _removal_sourced(paths + bound[_PS_UNBOUND], powershell) + _sourced(renamed, powershell)


def _ps_expand_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """Expand-Archive writes into -DestinationPath, or the current location."""
    bound = _ps_bind(tokens, _PS_CMDLETS["expand-archive"])

    return _sourced(_ps_values(bound, "-destinationpath") or ["."], powershell)


def _ps_transcript_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    bound = _ps_bind(tokens, _PS_CMDLETS["start-transcript"])

    return _sourced(_ps_values(bound, "-path", "-literalpath", "-outputdirectory", _PS_UNBOUND), powershell)


# The file parameters of the Export cmdlets. Export-ModuleMember writes no file.
_PS_EXPORT = _Cmdlet(
    ("-path",),
    _PS_PATHS | {"-filepath", "-outputmodule", "-destinationpath", "-destinationimagepath", "-outputdirectory"},
    {"-output": "-outputmodule"},
)


def _ps_export_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """Any Export-* cmdlet writes the file its path parameters, or its first word, name."""
    bound = _ps_bind(tokens, _PS_EXPORT)
    paths = _ps_values(bound, *sorted(_PS_EXPORT.parameters), _PS_UNBOUND)

    return _sourced(paths, powershell)


def _ps_process_redirects(tokens: List[str], powershell: bool = False) -> List[str]:
    bound = _ps_bind(tokens, _PS_CMDLETS["start-process"])

    return _sourced(_ps_values(bound, "-redirectstandardoutput", "-redirectstandarderror"), powershell)


def _ps_web_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    bound = _ps_bind(tokens, _PS_CMDLETS["invoke-webrequest"])

    return _sourced(_ps_values(bound, "-outfile"), powershell)


def _ps_download_targets(native: Callable[[List[str], bool], List[str]]) -> Callable[[List[str], bool], List[str]]:
    """curl or wget read in PowerShell, which is the web cmdlet in Windows
    PowerShell and the native program in PowerShell 7, so both readings count."""

    def targets(tokens: List[str], powershell: bool = False) -> List[str]:
        return _ps_web_targets(tokens, powershell) + native(_split_arrays(tokens), powershell)

    return targets


# Cmdlets whose path parameter also takes pipeline input, so
# `Get-ChildItem .. | Remove-Item -Recurse` names its path through the pipe.
_PS_PIPED_PATH_CMDLETS = {
    "remove-item",
    "set-content",
    "add-content",
    "clear-content",
    "set-item",
    "copy-item",
    "move-item",
    "rename-item",
    "new-item",
    "expand-archive",
    "set-itemproperty",
}
_PS_PIPED_REMOVALS = {"remove-item", "move-item", "rename-item"}
_UNPLACEABLE_PIPED_PATH = "PowerShell pipeline input (a path the gate cannot read)"


def _ps_piped_targets(name: str, tokens: List[str], feed: Callable[[], Optional[str]], powershell: bool) -> List[str]:
    """The paths a cmdlet with no path argument takes from the pipeline feeding it."""
    canonical = _PS_ALIASES.get(name, name)

    if canonical not in _PS_PIPED_PATH_CMDLETS:
        return []

    if _ps_values(_ps_bind(tokens, _PS_CMDLETS[canonical]), "-path", "-literalpath"):
        return []

    fed = feed()

    if fed is None:
        return []

    if fed == _UNKNOWN_INPUT:
        return [_UNPLACEABLE_PIPED_PATH]

    paths = [placement for line in fed.splitlines() if line.strip() for placement in _placements(line)]

    return (_removal_sourced if canonical in _PS_PIPED_REMOVALS else _sourced)(paths, powershell)


_CMDLET_HANDLERS: Dict[str, Callable[[List[str], bool], List[str]]] = {
    "remove-item": _ps_remove_targets,
    "set-content": _ps_content_writer("set-content", "-path", "-literalpath"),
    "add-content": _ps_content_writer("add-content", "-path", "-literalpath"),
    "clear-content": _ps_content_writer("clear-content", "-path", "-literalpath"),
    "set-item": _ps_content_writer("set-item", "-path", "-literalpath"),
    "out-file": _ps_content_writer("out-file", "-filepath", "-literalpath"),
    "tee-object": _ps_content_writer("tee-object", "-filepath", "-literalpath"),
    "export-csv": _ps_content_writer("export-csv", "-path", "-literalpath"),
    "export-clixml": _ps_content_writer("export-clixml", "-path", "-literalpath"),
    "new-item": _ps_new_item_targets,
    "copy-item": _ps_copy_targets,
    "move-item": _ps_move_targets,
    "rename-item": _ps_rename_targets,
    "expand-archive": _ps_expand_targets,
    "compress-archive": _ps_content_writer("compress-archive", "-destinationpath"),
    "invoke-webrequest": _ps_web_targets,
    "invoke-restmethod": _ps_web_targets,
    "start-transcript": _ps_transcript_targets,
    "set-itemproperty": _ps_content_writer("set-itemproperty", "-path", "-literalpath"),
    "start-process": _ps_process_redirects,
}
_PS_DOWNLOADERS = {"curl": _ps_download_targets(_curl_targets), "wget": _ps_download_targets(_wget_targets)}

_WRITE_HANDLERS: Dict[str, Callable[[List[str], bool], List[str]]] = {
    "tee": _tee_targets,
    "truncate": _truncate_targets,
    "dd": _dd_targets,
    "git": _git_targets,
    "patch": _patch_targets,
    "gpatch": _patch_targets,
    "touch": _touch_targets,
    "mkdir": _mkdir_targets,
    "md": _mkdir_targets,
    "curl": _curl_targets,
    "wget": _wget_targets,
    "tar": _tar_targets,
    "bsdtar": _tar_targets,
    "unzip": _unzip_targets,
    "fsutil": _fsutil_targets,
    "xcopy": _xcopy_targets,
    "robocopy": _robocopy_targets,
    "esentutl": _esentutl_targets,
    "certutil": _certutil_targets,
    "bitsadmin": _bitsadmin_targets,
    "mklink": _mklink_targets,
}
# Programs whose names mean something else to a POSIX shell: coreutils expand
# converts tabs to standard output there.
_WINDOWS_ONLY_HANDLERS: Dict[str, Callable[[List[str], bool], List[str]]] = {
    "replace": _xcopy_targets,
    "expand": _expand_targets,
}
_WRITE_HANDLERS.update({name: _copy_targets for name in _COPY_TOOLS - _MOVE_TOOLS})
_WRITE_HANDLERS.update({name: _remove_targets for name in _REMOVE_TOOLS})
_WRITE_HANDLERS.update({name: _move_targets for name in _MOVE_TOOLS})
_WRITE_HANDLERS.update(_CMDLET_HANDLERS)
_WRITE_HANDLERS.update({name: _CMDLET_HANDLERS[_PS_ALIASES[name]] for name in _PS_PORTABLE_ALIASES})


def _handler_for(name: str, dialect: str) -> Tuple[Optional[Callable[[List[str], bool], List[str]]], bool]:
    """The write handler for a program, and whether it binds PowerShell arrays itself."""
    if dialect == _POWERSHELL:
        if name in _PS_DOWNLOADERS:
            return _PS_DOWNLOADERS[name], True

        canonical = _PS_ALIASES.get(name, name)

        if canonical in _PS_CMDLETS:
            return _CMDLET_HANDLERS.get(canonical), True

        if canonical.startswith("export-") and canonical not in _PS_CMDLETS and canonical != "export-modulemember":
            return _ps_export_targets, True

    handler = _WRITE_HANDLERS.get(name)

    if handler is None and dialect != _POSIX:
        handler = _WINDOWS_ONLY_HANDLERS.get(name)

    return handler, handler in _CMDLET_HANDLERS.values()


# .NET file-system calls PowerShell can make directly, as
# [System.IO.File]::WriteAllText(...) or [IO.Directory]::Delete(...). Their
# arguments sit in a parenthesised list the command lexer does not keep
# together, so the raw PowerShell text is searched for them instead.
_DOTNET_IO_RE = re.compile(
    r"\[\s*(?:System\s*\.\s*)?IO\s*\.\s*(?P<type>File|Directory|StreamWriter|FileStream)\s*\]"
    r"\s*::\s*(?P<method>\w+)\s*\(",
    re.IGNORECASE,
)
_DOTNET_IO_CALLS = {
    ("file", "writealltext"): _PythonWrite(written=(0,)),
    ("file", "writealllines"): _PythonWrite(written=(0,)),
    ("file", "writeallbytes"): _PythonWrite(written=(0,)),
    ("file", "writealltextasync"): _PythonWrite(written=(0,)),
    ("file", "writealllinesasync"): _PythonWrite(written=(0,)),
    ("file", "writeallbytesasync"): _PythonWrite(written=(0,)),
    ("file", "appendalltext"): _PythonWrite(written=(0,)),
    ("file", "appendalllines"): _PythonWrite(written=(0,)),
    ("file", "appendallbytes"): _PythonWrite(written=(0,)),
    ("file", "appendalltextasync"): _PythonWrite(written=(0,)),
    ("file", "appendalllinesasync"): _PythonWrite(written=(0,)),
    ("file", "appendallbytesasync"): _PythonWrite(written=(0,)),
    ("file", "appendtext"): _PythonWrite(written=(0,)),
    ("file", "create"): _PythonWrite(written=(0,)),
    ("file", "createtext"): _PythonWrite(written=(0,)),
    ("file", "createsymboliclink"): _PythonWrite(written=(0,)),
    ("file", "open"): _PythonWrite(written=(0,)),
    ("file", "openhandle"): _PythonWrite(written=(0,)),
    ("file", "openwrite"): _PythonWrite(written=(0,)),
    ("file", "encrypt"): _PythonWrite(written=(0,)),
    ("file", "decrypt"): _PythonWrite(written=(0,)),
    ("file", "setattributes"): _PythonWrite(written=(0,)),
    ("file", "setcreationtime"): _PythonWrite(written=(0,)),
    ("file", "setcreationtimeutc"): _PythonWrite(written=(0,)),
    ("file", "setlastaccesstime"): _PythonWrite(written=(0,)),
    ("file", "setlastaccesstimeutc"): _PythonWrite(written=(0,)),
    ("file", "setlastwritetime"): _PythonWrite(written=(0,)),
    ("file", "setlastwritetimeutc"): _PythonWrite(written=(0,)),
    ("file", "setunixfilemode"): _PythonWrite(written=(0,)),
    ("file", "delete"): _PythonWrite(removed=(0,)),
    ("file", "move"): _PythonWrite(written=(1,), removed=(0,)),
    ("file", "copy"): _PythonWrite(written=(1,)),
    ("file", "replace"): _PythonWrite(written=(1,), removed=(0,)),
    ("directory", "delete"): _PythonWrite(removed=(0,)),
    ("directory", "move"): _PythonWrite(written=(1,), removed=(0,)),
    ("directory", "createdirectory"): _PythonWrite(written=(0,)),
    ("directory", "createsymboliclink"): _PythonWrite(written=(0,)),
    ("directory", "setcreationtime"): _PythonWrite(written=(0,)),
    ("directory", "setcreationtimeutc"): _PythonWrite(written=(0,)),
    ("directory", "setlastaccesstime"): _PythonWrite(written=(0,)),
    ("directory", "setlastaccesstimeutc"): _PythonWrite(written=(0,)),
    ("directory", "setlastwritetime"): _PythonWrite(written=(0,)),
    ("directory", "setlastwritetimeutc"): _PythonWrite(written=(0,)),
    ("streamwriter", "new"): _PythonWrite(written=(0,)),
    ("filestream", "new"): _PythonWrite(written=(0,)),
}
_UNPLACEABLE_DOTNET_TARGET = ".NET file call (a write whose path the gate cannot place)"

# Any other use of a System.IO type the table above does not read: a static
# call, a constructor, New-Object, and the FileSystemInfo instance methods
# that write. Reading and pure path arithmetic are left alone.
_DOTNET_ANY_IO_RE = re.compile(
    r"\[\s*(?:System\s*\.\s*)?IO\s*\.\s*(?P<type>[\w.]+)\s*\]\s*::\s*(?P<method>\w+)"
    r"|New-Object\s+(?:-TypeName\s+)?(?:System\s*\.\s*)?IO\s*\.\s*(?P<created>[\w.]+)",
    re.IGNORECASE,
)
_DOTNET_INSTANCE_WRITE_RE = re.compile(
    r"\.\s*(?:MoveTo|CopyTo|Delete|CreateSubdirectory|AppendText|CreateText|OpenWrite|Encrypt|Decrypt|SetAccessControl)"
    r"\s*\(",
    re.IGNORECASE,
)
# PowerShell that reaches a type, compiled code, a module, a WMI method or the
# process environment in a way no table above can follow: a System.IO type
# held as a value rather than called, a namespace or module imported by
# `using`, a type looked up from a string, reflection, C# compiled by
# Add-Type, and WMI or CIM method calls such as Win32_Process.Create. A WMI
# or CIM query that only reads stays allowed.
_POWERSHELL_OPAQUE_RE = re.compile(
    r"\[\s*(?:System\s*\.\s*)?IO\s*\.\s*(?!Path\s*\])[\w.]+\s*\](?!\s*::)"
    r"|^\s*using\s+(?:namespace|module|assembly)\b"
    r"|\[\s*(?:System\s*\.\s*)?(?:Type|Activator|AppDomain)\s*\]"
    r"|\bGetType\s*\(\s*['\"$]"
    r"|\bReflection\s*\.\s*(?:Assembly|Emit)\b"
    r"|\bAdd-Type\b(?![^;|\n]*\s-(?:AssemblyName|an)\b)"
    r"|\bAdd-Type\b[^;|\n]*\s-(?:TypeDefinition|MemberDefinition|Path|LiteralPath)\b"
    r"|\[\s*wmi(?:class)?\s*\]"
    r"|\b(?:Invoke-WmiMethod|Invoke-CimMethod|iwmi)\b"
    r"|\.\s*InvokeMethod\s*\("
    r"|(?:\bGet-WmiObject\b|\bgwmi\b|\[\s*wmisearcher\s*\])[\s\S]*\.\s*(?:Create|Change|StartService)\s*\("
    r"|\bWin32_(?:Process|ScheduledJob)\b[\s\S]*\bCreate\b|\bCreate\b[\s\S]*\bWin32_(?:Process|ScheduledJob)\b",
    re.IGNORECASE | re.MULTILINE,
)
_SET_ENVIRONMENT_RE = re.compile(r"\bSetEnvironmentVariable\s*\(\s*(?:(?P<quote>['\"])(?P<name>\w+)(?P=quote))?", re.IGNORECASE)
_SYSTEM_IO_MENTION_RE = re.compile(
    r"\bSystem\s*\.\s*IO\b|\[\s*IO\s*\.|\bNew-Object\s+(?:-TypeName\s+)?(?:System\s*\.\s*)?IO\s*\.",
    re.IGNORECASE,
)
_DOTNET_READ_TYPES = {"path"}
_DOTNET_READ_METHOD_RE = re.compile(r"^(?:Read|Get|Exists|Enumerate|OpenRead|OpenText|Is|Has|Combine|Join)", re.IGNORECASE)


_DOTNET_REGISTRY_RE = re.compile(r"\bMicrosoft\s*\.\s*Win32\b|\bRegistryKey\b|\[\s*Registry\s*\]", re.IGNORECASE)
_DOTNET_REGISTRY_WRITE_RE = re.compile(r"(?:\.|::)\s*(?:SetValue|DeleteValue|DeleteSubKey|DeleteSubKeyTree|CreateSubKey)\s*\(", re.IGNORECASE)
_REGISTRY_GUARDED_MENTION_RE = re.compile(r"environment|software\W+(?:wow6432node\W+|policies\W+)?python\b", re.IGNORECASE)


def _dotnet_registry_unread(command: str) -> bool:
    """True when the command writes the registry through .NET and names a key _registry_key_kind guards.

    A handle hides which key a call writes, so any guarded key named anywhere in
    the command counts.
    """
    return bool(
        _DOTNET_REGISTRY_RE.search(command) and _DOTNET_REGISTRY_WRITE_RE.search(command) and _REGISTRY_GUARDED_MENTION_RE.search(command)
    )


def _sets_environment_unread(command: str) -> bool:
    """True when [Environment]::SetEnvironmentVariable sets a variable in _UNPLACEABLE_ENVIRONMENT, or one it cannot name."""
    for match in _SET_ENVIRONMENT_RE.finditer(command):
        if not match.group("name") or _changes_the_program(match.group("name"), persistent=True):
            return True

    return False


def _dotnet_unread(command: str) -> bool:
    """True when the command reaches System.IO, or runs code, in a way the tables above do not place."""
    if _POWERSHELL_OPAQUE_RE.search(command) or _sets_environment_unread(command) or _dotnet_registry_unread(command):
        return True

    for match in _DOTNET_ANY_IO_RE.finditer(command):
        if match.group("created"):
            return True

        kind, method = match.group("type").lower(), match.group("method").lower()

        if (kind, method) in _DOTNET_IO_CALLS or kind in _DOTNET_READ_TYPES or _DOTNET_READ_METHOD_RE.match(method):
            continue

        return True

    return bool(_DOTNET_INSTANCE_WRITE_RE.search(command))


def _ps_literal(code: str, index: int) -> Tuple[Optional[str], int]:
    """A PowerShell string literal at index, and where it ends.

    An expandable string holding a variable is not a literal. Either way the
    index moves past the string, so what follows it is still read.
    """
    if code[index] not in _PS_SINGLE_QUOTES + _PS_DOUBLE_QUOTES:
        return None, index

    expandable = code[index] in _PS_DOUBLE_QUOTES
    reader = _read_ps_double_quoted if expandable else _read_ps_single_quoted

    try:
        text, end = reader(code, index)
    except _ShellParseError:
        return None, index

    return (None if expandable and "$" in code[index:end] else text), end


def _reaches_dotnet(command: str) -> bool:
    """True when the text names System.IO or the .NET registry types, whatever shell the tool name claims.

    Codex on Windows names its shell tool Bash and runs the command in
    PowerShell, so the tool name alone cannot decide whether the .NET scan runs.
    """
    return bool(_SYSTEM_IO_MENTION_RE.search(command) or _DOTNET_REGISTRY_RE.search(command))


def _dotnet_targets(command: str, powershell: bool = True) -> List[str]:
    written: List[Optional[str]] = []
    removed: List[Optional[str]] = []

    for match in _DOTNET_IO_RE.finditer(command):
        spec = _DOTNET_IO_CALLS.get((match.group("type").lower(), match.group("method").lower()))

        if spec is None:
            continue

        arguments = _js_arguments(command, match.end(), 1 + max(spec.written + spec.removed), _ps_literal)

        for bucket, positions in ((written, spec.written), (removed, spec.removed)):
            for position in positions:
                bucket.append(arguments[position] if position < len(arguments) else None)

    targets = _sourced([path for path in written if path is not None], powershell)
    targets += _removal_sourced([path for path in removed if path is not None], powershell)

    if None in written or None in removed or _dotnet_unread(command):
        targets.append(_UNPLACEABLE_DOTNET_TARGET)

    return targets


class _Stripped(NamedTuple):
    """A command with its wrappers peeled off, and what xargs, if present, adds.

    `xargs_settled` is True when the first xargs never reads names from its
    standard input: it reads a file of its own through -a, or only prints
    its version or help.
    """

    argv: List[str]
    xargs: bool = False
    replace: str = ""
    directories: Tuple[str, ...] = ()
    writes: Tuple[str, ...] = ()
    xargs_settled: bool = False


# An -a value that is still the terminal or standard input.
_TERMINAL_FILES = frozenset({"-", "/dev/stdin", "/dev/tty", "/dev/fd/0", "/proc/self/fd/0"})


# Reserved words that lead a POSIX command without being it, as in
# `if true; then rm -rf ..; fi` or `{ rm -rf ..; }`, and their cmd kin.
_POSIX_KEYWORDS = {"{", "}", "!", "if", "then", "elif", "else", "while", "until", "do"}
_CMD_KEYWORDS = {"do", "else"}
_CMD_CONDITIONS = {"exist", "errorlevel", "defined", "cmdextversion"}
_CMD_COMPARISONS = {"equ", "neq", "lss", "leq", "gtr", "geq", "=="}
_MAX_WRAPPERS = 2 * _MAX_NESTING + 2


def _peels(word: str, dialect: str) -> bool:
    """True when word leads a command without being the command."""
    name = _basename(word)

    if name in _WRAPPER_TOOLS:
        return True

    if dialect == _POSIX:
        return name in _POSIX_KEYWORDS

    return dialect == _CMD and (name in _CMD_KEYWORDS or name == "if" or (word.startswith("@") and len(word) > 1))


def _after_cmd_condition(rest: List[str]) -> List[str]:
    """What a cmd `if` runs once its condition is read off the front."""
    index = 1

    while index < len(rest) and rest[index].lower() in ("/i", "not"):
        index += 1

    if index < len(rest) and rest[index].lower() in _CMD_CONDITIONS:
        return rest[index + 2 :]

    if index + 1 < len(rest) and rest[index + 1].lower() in _CMD_COMPARISONS:
        return rest[index + 3 :]

    return rest[index + 1 :] if index < len(rest) and "==" in rest[index] else rest[index:]


def _long_option(name: str, spec: _OptionSpec) -> str:
    """The long option a word names, an unambiguous prefix read as the whole option, as getopt_long reads it."""
    options = {option for option in spec.values | spec.long_flags | spec.writes | spec.unplaceable if option.startswith("--")}

    if name in options:
        return name

    matches = [option for option in options if option.startswith(name)]

    return matches[0] if len(matches) == 1 else name


def _wrapper_options(
    word: str, spec: _OptionSpec, rest: List[str], clusters: bool = True
) -> List[Tuple[str, Optional[str]]]:
    """Every option one word sets, with its value, a separate value word popped from rest.

    A long option is read by its unambiguous prefix, as getopt_long reads it.
    A cluster such as `-lc` sets each letter, up to one that takes a value,
    unless `clusters` is False, as for socat, whose `-lf` is one option. A
    value option with no value left reports None.
    """
    if word.startswith("--") or not clusters:
        name, equals, attached = word.partition("=")
        name = _long_option(name, spec) if word.startswith("--") else name

        if equals:
            return [(name, attached)]

        return [(name, rest.pop(0) if name in spec.values and rest else None)]

    options: List[Tuple[str, Optional[str]]] = []

    for position, letter in enumerate(word[1:], start=2):
        option = "-" + letter

        if option in spec.values:
            options.append((option, word[position:] or (rest.pop(0) if rest else None)))
            break

        if option in spec.optional:
            options.append((option, word[position:] or None))
            break

        options.append((option, None))

    return options


def _read_options(words: List[str], spec: _OptionSpec, permute: bool = True, clusters: bool = True) -> _Options:
    """Every option and operand in words, read by spec through _wrapper_options.

    With `permute`, options are read wherever they sit until `--`, the way
    getopt permutes them. Without it they end at the first operand, as a
    shell's own options and POSIX getopt do. A lone `-` is an operand.
    """
    rest = list(words)
    options: List[Tuple[str, Optional[str]]] = []
    operands: List[str] = []

    while rest:
        word = rest.pop(0)

        if word == "--":
            operands += rest
            break

        if not word.startswith("-") or word == "-":
            operands.append(word)

            if not permute:
                operands += rest
                break

            continue

        options += _wrapper_options(word, spec, rest, clusters)

    return _Options(options, operands)


def _xargs_settles(option: str, value: Optional[str]) -> bool:
    """True for an xargs option that keeps it off its standard input: -a naming a file, --help or --version."""
    if option in ("--help", "--version"):
        return True

    return option in ("-a", "--arg-file") and value is not None and value not in _TERMINAL_FILES


def _xargs_replacement(option: str, value: Optional[str]) -> str:
    """The replace-string an xargs option sets, or "" when it sets none."""
    if option == "-I":
        return value or ""

    return (value or "{}") if option in ("-i", "--replace") else ""


# env -S splits its value the way a shell would, but escapes, `$` names and
# `#` comments of its own the gate does not follow.
_SPLIT_STRING_UNREAD = set("\\$#`")


def _split_string(value: str) -> Optional[List[str]]:
    """The words env -S splits its value into, or None when the gate cannot split it the way env does."""
    if _SPLIT_STRING_UNREAD & set(value):
        return None

    try:
        return shlex.split(value)
    except ValueError:
        return None


def _changes_the_program(name: str, persistent: bool = False) -> bool:
    """True for an environment variable that changes which program or file a command uses.

    With persistent set, for a setting that outlives the command, such as
    setx, the registry or SetEnvironmentVariable, _PERSISTENT_ONLY_ENVIRONMENT
    counts too.
    """
    upper = name.upper()

    if persistent and upper in _PERSISTENT_ONLY_ENVIRONMENT:
        return True

    return upper in _UNPLACEABLE_ENVIRONMENT or upper.startswith(_UNPLACEABLE_ENVIRONMENT_PREFIXES)


def _assigns_unplaceable_environment(word: str) -> bool:
    return bool(_ASSIGNMENT_RE.match(word)) and _changes_the_program(word.split("=", 1)[0])


def _strip_wrappers(tokens: List[str], dialect: str = _POSIX) -> Optional[_Stripped]:
    """Drop leading assignments, keywords, and wrappers such as sudo, env, timeout, xargs.

    Returns None when more wrappers are stacked than the gate follows, or when
    a leading assignment, the command's own or one handed to env, sets a
    variable in _UNPLACEABLE_ENVIRONMENT. The caller treats either as a
    command it cannot place.
    """
    rest = list(tokens)
    xargs = False
    settled = False
    replace = ""
    directories: List[str] = []
    writes: List[str] = []
    peeled = 0

    while True:
        while rest and _ASSIGNMENT_RE.match(rest[0]):
            if _assigns_unplaceable_environment(rest.pop(0)):
                return None

        if not rest or not _peels(rest[0], dialect):
            return _Stripped(rest, xargs, replace, tuple(directories), tuple(writes), settled)

        if peeled == _MAX_WRAPPERS:
            return None

        peeled += 1
        name = _basename(rest[0])

        # runuser wraps a command only in its -u form. Without -u it is su,
        # a shell or the -c code the code runners read.
        if name == "runuser" and not _runuser_wraps(rest):
            return _Stripped(rest, xargs, replace, tuple(directories), tuple(writes), settled)

        if dialect == _CMD and rest[0].startswith("@"):
            rest[0] = rest[0][1:]
            continue

        if dialect == _CMD and name == "if":
            rest = _after_cmd_condition(rest)
            continue

        if name in _POSIX_KEYWORDS or name in _CMD_KEYWORDS:
            rest.pop(0)
            continue

        spec = _WRAPPERS.get(name, _NO_OPTIONS)
        rest.pop(0)

        while rest and rest[0].startswith("-") and len(rest[0]) > 1:
            word = rest.pop(0)

            if word == "--":
                break

            if _only_describes(name, word):
                return _Stripped([], xargs, replace, tuple(directories), tuple(writes), settled)

            for option, value in _wrapper_options(word, spec, rest):
                if option in spec.unplaceable:
                    return None

                if name == "xargs":
                    replace = _xargs_replacement(option, value) or replace
                    settled = settled or (not xargs and _xargs_settles(option, value))

                if value is None:
                    continue

                if option in spec.chdir:
                    directories.append(value)
                elif option in spec.split:
                    split = _split_string(value)

                    if split is None:
                        return None

                    rest = split + rest
                elif option in spec.writes:
                    # strace -o |cmd and !cmd pipe the trace into a command.
                    if value.startswith(("|", "!")):
                        return None

                    writes.append(value)

        del rest[: spec.operands]
        xargs = xargs or name == "xargs"


def _only_describes(name: str, word: str) -> bool:
    """True for `command -v` and `command -V`, alone or in a cluster, which describe the name after them and run nothing."""
    return name == "command" and word.startswith("-") and not word.startswith("--") and bool(set(word[1:]) & {"v", "V"})


def _runuser_wraps(tokens: List[str]) -> bool:
    """True when runuser names its user with -u, the form that runs the words after it as a command.

    Its options are read with their values, so `runuser -g wheel -u nobody id`
    reaches the -u after the group.
    """
    # runuser reads a lone `-` as -l, so it is no operand here.
    words = [word for word in tokens[1:] if word != "-"]

    return bool(_read_options(words, _WRAPPERS["runuser"], permute=False).names & {"-u", "--user"})


def _sets_unplaceable_environment(tokens: List[str], dialect: str) -> bool:
    """True when a builtin or cmdlet sets a variable in _UNPLACEABLE_ENVIRONMENT for the commands after it."""
    first = tokens[0]
    name = _program_name(first)

    if dialect == _POWERSHELL:
        lowered = first.lower()

        if lowered.startswith(("$env:", "${env:")):
            assigns = "=" in first or (len(tokens) > 1 and tokens[1].endswith("="))
            variable = first.split(":", 1)[1].split("=", 1)[0].rstrip("+}")

            return assigns and _changes_the_program(variable)

        if _PS_ALIASES.get(name, name) in _PS_ENVIRONMENT_SETTERS:
            matches = [_PS_ENVIRONMENT_RE.match(token) for token in tokens[1:]]

            return any(match is not None and _changes_the_program(match.group("name")) for match in matches)

    if name == "setx":
        operands = [token for token in tokens[1:] if not _is_windows_switch(token)]

        return bool(operands) and _changes_the_program(operands[0], persistent=True)

    if dialect == _CMD and name == "set":
        return any(_assigns_unplaceable_environment(token) for token in tokens[1:] if not _is_windows_switch(token))

    return dialect == _POSIX and name in _POSIX_DECLARATIONS and any(_assigns_unplaceable_environment(token) for token in tokens[1:])


_REGISTRY_PATH_RE = re.compile(
    r"^(?:\\\\[^\\/]+[\\/])?(?:(?:microsoft\.powershell\.core\\)?registry::)?"
    r"(?P<hive>hkcu|hkey_current_user|hku|hkey_users|hklm|hkey_local_machine):?(?:[\\/]+(?P<rest>.*))?$",
    re.IGNORECASE,
)
_REGISTRY_USER_HIVES = ("hkcu", "hkey_current_user")
_REGISTRY_USERS_HIVES = ("hku", "hkey_users")
_REGISTRY_USER_ENVIRONMENTS = (("environment",), ("volatile environment",))
_REGISTRY_MACHINE_ENVIRONMENT = ("system", "*controlset*", "control", "session manager", "environment")
_REGISTRY_PYTHON_ROOTS = (("software", "python"), ("software", "wow6432node", "python"), ("software", "policies", "python"))
_REGISTRY_ENVIRONMENT = "environment"
_REGISTRY_PYTHON = "python"
_REGISTRY_ABOVE = "above"
_REGISTRY_UNREAD = "unread"
_UNPLACEABLE_REGISTRY_TARGET = "registry setting (a value that changes which program a command or hook uses)"


def _registry_key_parts(token: str) -> Optional[Tuple[str, Tuple[str, ...]]]:
    """The hive and the lowercase key path a reg or registry-provider path names, or None when it names no key."""
    match = _REGISTRY_PATH_RE.match(token.strip().strip("'\""))

    if match is None:
        return None

    hive = match.group("hive").lower()
    parts = tuple(part.lower() for part in re.split(r"[\\/]+", match.group("rest") or "") if part)

    if hive in _REGISTRY_USERS_HIVES:
        return ("hkcu", parts[1:]) if parts else ("hku", ())

    return ("hkcu" if hive in _REGISTRY_USER_HIVES else "hklm", parts)


def _registry_key_kind(token: str) -> Optional[str]:
    """Which guarded key a registry path names.

    _REGISTRY_ENVIRONMENT for a key Windows builds the environment from,
    _REGISTRY_PYTHON for one the py launcher or the Python install manager reads
    to choose a Python (PEP 514 and the install manager's policy key) or any key
    below one, _REGISTRY_ABOVE for a key holding one of those, _REGISTRY_UNREAD
    for a key named through a variable, and None for any other key or text.
    """
    if any(mark in token for mark in ("%", "$", "`")) and re.search(r"hk|registry", token, re.IGNORECASE):
        return _REGISTRY_UNREAD

    located = _registry_key_parts(token)

    if located is None:
        return None

    hive, parts = located
    environments = _REGISTRY_USER_ENVIRONMENTS if hive == "hkcu" else (_REGISTRY_MACHINE_ENVIRONMENT,) if hive == "hklm" else ()

    if any(len(parts) == len(key) and all(fnmatch.fnmatch(part, step) for part, step in zip(parts, key)) for key in environments):
        return _REGISTRY_ENVIRONMENT

    if hive != "hku" and any(parts[: len(root)] == root for root in _REGISTRY_PYTHON_ROOTS):
        return _REGISTRY_PYTHON

    guarded = (*environments, *_REGISTRY_PYTHON_ROOTS) if hive != "hku" else ()

    if hive == "hku" or any(len(parts) < len(key) and all(fnmatch.fnmatch(part, step) for part, step in zip(parts, key)) for key in guarded):
        return _REGISTRY_ABOVE

    return None


def _names_a_guarded_value(names: List[str]) -> bool:
    """True when a value name list is empty, unreadable, or holds a variable _changes_the_program covers."""
    if not names:
        return True

    return any(not name or any(mark in name for mark in "$(%`*?[") or _changes_the_program(name, persistent=True) for name in names)


def _registry_value_write_denied(kind: Optional[str], names: List[str], whole_key: bool) -> bool:
    """Whether a write of the named values, or of the whole key, under a key of this kind changes what a hook runs."""
    if kind in (_REGISTRY_PYTHON, _REGISTRY_UNREAD):
        return True

    if kind == _REGISTRY_ABOVE:
        return whole_key

    return kind == _REGISTRY_ENVIRONMENT and (whole_key or _names_a_guarded_value(names))


_REG_VALUE_SWITCHES = frozenset({"v", "d", "t", "se"})


def _reg_writes_a_guarded_key(tokens: List[str]) -> bool:
    """True when reg.exe adds, deletes, copies over or restores a guarded key or value, or imports a file it cannot read."""
    words = [token.lower() for token in tokens[1:]]

    if not words:
        return False

    subcommand = words[0].lstrip("/-")
    operands = _windows_operands(tokens[1:], _REG_VALUE_SWITCHES)
    names = [tokens[2 + index + 1] for index, word in enumerate(words[1:]) if word in ("/v", "-v") and 2 + index + 1 < len(tokens)]
    every_value = any(word in ("/va", "-va") for word in words[1:])
    default_value = any(word in ("/ve", "-ve") for word in words[1:])

    if subcommand == "import":
        return True

    if subcommand in ("copy", "restore"):
        destination = operands[1] if subcommand == "copy" and len(operands) > 1 else operands[0] if operands else ""

        return _registry_value_write_denied(_registry_key_kind(destination), [], True)

    if subcommand not in ("add", "delete") or not operands:
        return False

    kind = _registry_key_kind(operands[0])

    if subcommand == "add":
        return kind in (_REGISTRY_PYTHON, _REGISTRY_UNREAD) or (kind == _REGISTRY_ENVIRONMENT and bool(names) and _names_a_guarded_value(names))

    whole_key = every_value or not (names or default_value)

    return _registry_value_write_denied(kind, names, whole_key) if (names or whole_key) else False


_PS_REGISTRY_PROPERTY_CMDLETS = {
    "set-itemproperty": ("-path", "-name", "-value"),
    "new-itemproperty": ("-path", "-name", "-value"),
    "remove-itemproperty": ("-path", "-name"),
    "clear-itemproperty": ("-path", "-name"),
    "rename-itemproperty": ("-path", "-name", "-newname"),
    "copy-itemproperty": ("-path", "-destination", "-name"),
    "move-itemproperty": ("-path", "-destination", "-name"),
}
_PS_REGISTRY_ITEM_CMDLETS = frozenset({"new-item", "set-item", "remove-item", "clear-item", "copy-item", "move-item", "rename-item"})
_PS_REGISTRY_ALIASES = {"sp": "set-itemproperty", "rp": "remove-itemproperty", "clp": "clear-itemproperty", "rnp": "rename-itemproperty", "cpp": "copy-itemproperty", "mp": "move-itemproperty", "cli": "clear-item"}
_PS_REGISTRY_PARAMETERS = _PS_PATHS | _PS_ITEM_FILTERS | frozenset({"-name", "-newname", "-value", "-type", "-propertytype", "-destination", "-itemtype"})


def _ps_writes_a_guarded_key(name: str, tokens: List[str]) -> bool:
    """True when a PowerShell item or item-property cmdlet writes a guarded registry key or value."""
    canonical = _PS_REGISTRY_ALIASES.get(name, _PS_ALIASES.get(name, name))

    if canonical not in _PS_REGISTRY_PROPERTY_CMDLETS and canonical not in _PS_REGISTRY_ITEM_CMDLETS:
        return False

    positional = _PS_REGISTRY_PROPERTY_CMDLETS.get(canonical, ("-path", "-destination"))
    bound = _ps_bind(tokens, _Cmdlet(positional, _PS_REGISTRY_PARAMETERS))
    keys = _ps_values(bound, "-path", "-literalpath", "-destination")
    names = _ps_values(bound, "-name", "-newname")
    whole_key = canonical in _PS_REGISTRY_ITEM_CMDLETS

    return any(_registry_value_write_denied(_registry_key_kind(key), names, whole_key) for key in keys)


def _writes_a_guarded_registry_key(tokens: List[str], dialect: str) -> bool:
    """True when the command writes a registry key or value that changes which Python a hook starts or what PATH holds.

    That is reg.exe and the PowerShell item cmdlets on the user's or the
    machine's environment key, on a value _changes_the_program covers or a value
    it cannot name, any write under the Python keys the py launcher and the
    Python install manager read, and a .reg file merged by reg import, regedit
    or regini, whose contents the gate cannot see.
    """
    name = _program_name(tokens[0])

    if name == "reg":
        return _reg_writes_a_guarded_key(tokens)

    if name in ("regedit", "regedt32"):
        flags = [token.lower() for token in tokens[1:]]

        return not any(flag in ("/e", "-e") for flag in flags) and bool(_windows_operands(tokens))

    if name == "regini":
        return bool(_windows_operands(tokens))

    return dialect == _POWERSHELL and _ps_writes_a_guarded_key(name, tokens)


def _rejoined(tokens: List[str]) -> str:
    """Put a split command line back together, requoting any spaced word."""
    if len(tokens) == 1:
        return tokens[0]

    return " ".join('"' + token + '"' if re.search(r"\s", token) else token for token in tokens)


def _is_prefix_of(flag: str, name: str) -> bool:
    return len(flag) >= _PS_MIN_PREFIX and name.startswith(flag)


def _decoded_command(value: str) -> Optional[str]:
    """The text of a -EncodedCommand value, or None when it does not decode.

    PowerShell refuses a value that is not Base64 over UTF-16LE and runs
    nothing, so an undecodable value is an unlexable command, which allows.
    """
    try:
        return base64.b64decode(value, validate=True).decode("utf-16-le")
    except (binascii.Error, ValueError):
        return None


def _powershell_code(tokens: List[str]) -> Optional[str]:
    for index, token in enumerate(tokens[1:], start=1):
        flag = token.lower()
        rest = tokens[index + 1 :]

        if not rest:
            return None

        if flag in _PS_COMMAND_ALIASES or _is_prefix_of(flag, _PS_COMMAND_FLAG):
            return _rejoined(rest)

        if flag in _PS_COMMAND_WITH_ARGS_FLAGS:
            return rest[0]

        if flag in _PS_ENCODED_ALIASES or _is_prefix_of(flag, _PS_ENCODED_FLAG):
            return _decoded_command(rest[0])

    return None


def _powershell_directory(tokens: List[str]) -> str:
    """The -WorkingDirectory a pwsh or powershell host starts in, or "" when it names none."""
    for index, token in enumerate(tokens[1:-1], start=1):
        flag = token.lower()

        if _is_powershell_code_flag(flag) or flag in ("-f", "-file") or _is_prefix_of(flag, "-file"):
            return ""

        if flag in ("-wd", "-workingdirectory") or _is_prefix_of(flag, "-workingdirectory"):
            return tokens[index + 1]

    return ""


def _nested_shell_code(name: str, tokens: List[str]) -> Optional[str]:
    """The command a shell wrapper runs, or None when it runs none inline."""
    if name in _POWERSHELL_SHELLS:
        return _powershell_code(tokens)

    for index, token in enumerate(tokens[1:], start=1):
        rest = tokens[index + 1 :]
        lowered = token.lower()

        if name in _CMD_SHELLS and lowered[:2] in _CMD_CODE_FLAGS and len(token) > 2:
            return _rejoined([token[2:]] + rest)

        if not rest:
            return None

        if name in _CMD_SHELLS and lowered in _CMD_CODE_FLAGS:
            return _rejoined(rest)

        if name in _POSIX_SHELLS and (token == "--command" or _POSIX_CODE_FLAG_RE.match(token)):
            return rest[0]

    return None


def _shell_dialect(name: str) -> str:
    if name in _POWERSHELL_SHELLS:
        return _POWERSHELL

    return _CMD if name in _CMD_SHELLS else _POSIX


def _reads_program_from_stdin(name: str, tokens: List[str]) -> bool:
    """True when a shell or interpreter takes its program from standard input."""
    flags = tokens[1:]

    if name in _POSIX_SHELLS:
        if any(flag.startswith("-") and not flag.startswith("--") and "s" in flag[1:] for flag in flags):
            return True

        operands = _operands(flags, _POSIX_SHELL_VALUE_FLAGS)
        return not operands or operands[0] == "-"

    if name in _CMD_SHELLS:
        return True

    if name in _POWERSHELL_SHELLS:
        return _powershell_reads_stdin(flags)

    if name in _PYTHON_TOOLS:
        if any(flag.startswith("-m") for flag in flags):
            return False

        operands = _operands(flags, _PYTHON_VALUE_FLAGS)
        return not operands or operands[0] == "-"

    if name in _INLINE_CODE_TOOLS:
        operands = _operands(flags, _INTERPRETER_VALUE_FLAGS)
        return not operands or operands[0] == "-" or operands[:2] == ["run", "-"]

    return False


def _powershell_reads_stdin(flags: List[str]) -> bool:
    """pwsh reads commands from standard input unless it is handed a script or a command.

    `-File -` and `-Command -` read standard input too: "If the value of
    Command is -, the command text is read from standard input" (about_Pwsh).
    """
    index = 0

    while index < len(flags):
        lowered = flags[index].lower()
        reads_value = index + 1 < len(flags) and flags[index + 1] == "-"

        if lowered in ("-f", "-file") or _is_prefix_of(lowered, "-file"):
            return reads_value

        if lowered in _PS_COMMAND_ALIASES or _is_prefix_of(lowered, _PS_COMMAND_FLAG):
            return reads_value

        if _is_powershell_code_flag(lowered):
            return False

        if lowered in _PS_HOST_VALUE_FLAGS:
            index += 2
            continue

        if lowered.startswith("-") and len(lowered) > 1:
            index += 1
            continue

        return False

    return True


def _read_script(target: str) -> Optional[str]:
    """The text of a file the command runs as code, or None when it cannot be read.

    The file is read from every folder the command can stand in, and two
    copies that differ, or one too large or unreadable, are a file the gate
    cannot place: a Codex payload cwd is the workdir the main thread chose,
    so a harmless copy in the project says nothing about the one that runs.
    """
    if not target or _has_glob(target):
        return None

    path = _as_path(target)

    if _moved_away(path):
        return None

    bases = _current_bases()
    texts: Set[str] = set()

    for base in bases:
        candidate = path if path.is_absolute() else base / path

        try:
            if not candidate.is_file():
                continue

            if candidate.stat().st_size > _MAX_SCRIPT_BYTES:
                return None

            texts.add(candidate.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            return None

    return texts.pop() if len(texts) == 1 else None


def _printf_text(template: str) -> str:
    return template.replace("\\n", "\n").replace("\\t", "\t").replace("\\\\", "\\")


def _stage_output(segment: ShellSegment, dialect: str) -> str:
    """What a pipeline stage writes to the next one, or _UNKNOWN_INPUT."""
    if segment.literal and dialect == _POWERSHELL:
        return segment.argv[0] + "\n"

    stripped = _strip_wrappers(list(segment.argv), dialect)

    if stripped is None or not stripped.argv or stripped.xargs:
        return _UNKNOWN_INPUT

    name = _program_name(stripped.argv[0])
    canonical = _PS_ALIASES.get(name, name) if dialect == _POWERSHELL else name
    argv = _split_arrays(stripped.argv)

    if canonical in ("echo", "write-output"):
        words = argv[1:]

        while dialect == _POSIX and words and words[0] in _ECHO_FLAGS:
            words = words[1:]

        return " ".join(words) + "\n"

    if canonical == "printf" and len(argv) > 1 and "%" not in argv[1]:
        return _printf_text(argv[1])

    if canonical == "cat" or canonical == "get-content" or (canonical == "type" and dialect == _CMD):
        if canonical == "get-content":
            files = _ps_values(_ps_bind(stripped.argv, _PS_CMDLETS["get-content"]), "-path", "-literalpath", _PS_UNBOUND)
        else:
            files = _operands(argv[1:])

        if not files:
            return "".join(segment.stdin) if segment.stdin else _UNKNOWN_INPUT

        texts = [_read_script(path) for path in files]

        return _UNKNOWN_INPUT if any(text is None for text in texts) else "".join(text or "" for text in texts)

    return _UNKNOWN_INPUT


def _stdin_of(segments: List[ShellSegment], position: int, dialect: str) -> Optional[str]:
    """What a segment reads on standard input: a heredoc, a piped stage, or nothing."""
    segment = segments[position]

    if segment.stdin:
        return "".join(segment.stdin)

    if position < 2 or segments[position - 1].control != "|":
        return None

    producer = segments[position - 2]

    if producer.control or not producer.argv:
        return _UNKNOWN_INPUT

    return _stage_output(producer, dialect)


def _no_input() -> Optional[str]:
    return None


def _xargs_arguments(rest: List[str], replace: str, feed: Optional[str]) -> List[str]:
    """The command xargs runs, with the words it reads put where xargs puts them.

    With no feed xargs reads the terminal, so a replace string stands for
    words the gate never sees.
    """
    if feed is None:
        if not replace:
            return rest

        feed = _UNKNOWN_INPUT

    words = [_UNPLACEABLE_ARGUMENT] if feed == _UNKNOWN_INPUT else feed.split()

    if not replace:
        return rest + words

    # xargs -I runs its command once per input line, so no input runs nothing.
    if not words:
        return []

    expanded: List[str] = []

    for token in rest:
        expanded += [token.replace(replace, word) for word in words] if replace in token else [token]

    return expanded


def _runs_unread_words(name: str, rest: List[str]) -> bool:
    """True when words xargs read from a source the gate cannot see can become code or the program itself.

    They can when they stand in the program's place, when the program runs
    a command (_COMMAND_RUNNERS), or when it reads code, a program or a file
    to run from any argument (_CODE_FROM_ARGUMENTS). git takes code only at
    or before its subcommand, through -c, -C, --exec-path or the subcommand
    itself, so `git ls-files -m | xargs git add` stays readable.
    """
    unread = [index for index, token in enumerate(rest) if _UNPLACEABLE_ARGUMENT in token]

    if not unread:
        return False

    if unread[0] == 0 or name in _CODE_FROM_ARGUMENTS or name in _COMMAND_RUNNERS:
        return True

    return name == "git" and unread[0] <= _git_subcommand_index(rest)


def _git_subcommand_index(tokens: List[str]) -> int:
    """Where git's subcommand sits, past its global options and their values."""
    index = 1

    while index < len(tokens) and tokens[index].startswith("-"):
        index += 2 if tokens[index] in _GIT_VALUE_FLAGS else 1

    return index


def _child_shell_targets(code: str, depth: int, dialect: str, directory: str = "") -> List[str]:
    """What a child shell writes. A directory it starts in, or changes to, counts as a change of the whole command.

    A child that cannot be lexed is one the gate cannot place, which denies:
    only a command that fails to lex as a whole is allowed unread.
    """
    if directory:
        _note_directory_change()

    try:
        return _command_targets(code, depth + 1, dialect)
    except _ShellParseError:
        return [_UNPLACEABLE_SHELL_TARGET]


def _is_computed_name(word: str) -> bool:
    """True for a program name holding anything a shell expands first, which the gate cannot know until the shell runs.

    That is a `$` or a backtick anywhere in the word, as in `c${U}d`, a
    subexpression, and every POSIX, PowerShell or cmd expansion
    _has_expansion knows, such as `{a,b}`, `%X%` and `!X!`. Glob characters do
    not count, because `[` is test.
    """
    return "$" in word or "`" in word or _has_expansion(word) or _has_expansion(word, powershell=True)


def _runs_a_computed_program(code: str, dialect: str) -> bool:
    """True when evaluated code runs a command whose name is a variable or a subexpression."""
    for segment in _lex(code, dialect):
        stripped = _strip_wrappers(list(segment.argv), dialect) if segment.argv else None

        if stripped and stripped.argv and _is_computed_name(stripped.argv[0]):
            return True

    return False


def _evaluated_targets(code: str, depth: int, dialect: str) -> List[str]:
    """What eval or Invoke-Expression writes, running code in the current shell."""
    try:
        targets = _command_targets(code, depth + 1, dialect)

        if _runs_a_computed_program(code, dialect):
            targets.append(_UNPLACEABLE_SHELL_TARGET)
    except _ShellParseError:
        return [_UNPLACEABLE_SHELL_TARGET]

    return targets


def _trap_targets(rest: List[str], depth: int, dialect: str) -> List[str]:
    """What a trap action writes when its condition fires, read like eval code.

    The action is the first operand when a condition follows it. An empty
    action or `-` sets no code, and an option such as `-p` or `-l` lists.
    """
    operands = rest[1:]

    if operands[:1] == ["--"]:
        operands = operands[1:]
    elif operands[:1] and operands[0].startswith("-") and operands[0] != "-":
        return []

    if len(operands) < 2 or operands[0] in ("", "-"):
        return []

    return _evaluated_targets(operands[0], depth, dialect)


def _alias_targets(rest: List[str], depth: int, dialect: str) -> List[str]:
    """What the value of each `alias name=value` writes, read like eval code, since a later word may run it."""
    targets: List[str] = []

    for operand in rest[1:]:
        name, assigns, value = operand.partition("=")

        if assigns and name and not name.startswith("-"):
            targets += _evaluated_targets(value, depth, dialect)

    return targets


def _sourced_script_targets(path: str, depth: int, dialect: str) -> List[str]:
    """What a sourced or dot-sourced file writes, read as shell code."""
    text = _read_script(path)

    if text is None:
        return [_UNPLACEABLE_SHELL_TARGET]

    try:
        return _command_targets(text, depth + 1, dialect)
    except _ShellParseError:
        return [_UNPLACEABLE_SHELL_TARGET]


def _fed_targets(feed: Optional[str], depth: int, dialect: str, program: str = "", powershell: bool = False) -> List[str]:
    """What a program reading its code from standard input writes."""
    if feed is None:
        return []

    if feed == _UNKNOWN_INPUT:
        return [_UNPLACEABLE_SHELL_TARGET]

    if program:
        return _program_code_targets(program, feed, powershell)

    return _child_shell_targets(feed, depth, dialect)


def _code_runner_targets(
    name: str, rest: List[str], depth: int, dialect: str, feed: Callable[[], Optional[str]]
) -> Optional[List[str]]:
    """What a command that runs further code writes, or None when it runs none.

    That is eval and Invoke-Expression, source and dot-sourcing, a shell with
    an inline command or a program on standard input, and an interpreter
    reading its program from standard input.
    """
    powershell = dialect != _POSIX

    if dialect == _POSIX and name == "eval":
        return _evaluated_targets(" ".join(rest[1:]), depth, dialect)

    if dialect == _POSIX and name == "trap":
        return _trap_targets(rest, depth, dialect)

    if dialect == _POSIX and name == "alias":
        return _alias_targets(rest, depth, dialect)

    if dialect == _POWERSHELL and name in _PS_ALIAS_SETTERS:
        _note_directory_change()
        return []

    # fish, csh, tcsh, nu and Tcl code is not read, so inline or piped code
    # for them is unplaceable. A script they run is Rule D's.
    if name in _OTHER_SHELLS or name == "tclsh":
        inline = name in _OTHER_SHELLS and bool(_option_scan(rest[1:], frozenset(), known=_OTHER_SHELL_INLINE)[0] & _OTHER_SHELL_INLINE)

        return [_UNPLACEABLE_SHELL_TARGET] if inline or feed() is not None else None

    if name in _LINE_EDITORS and feed() is not None:
        return _line_editor_targets(name, rest, feed(), powershell)

    if dialect == _POWERSHELL and _PS_ALIASES.get(name, name) == "invoke-expression":
        bound = _ps_bind(rest, _PS_CMDLETS["invoke-expression"])
        code = " ".join(_ps_values(bound, "-command", _PS_UNBOUND))

        return _evaluated_targets(code, depth, dialect) if code else _fed_targets(feed(), depth, dialect)

    if name in ("source", ".") and dialect != _CMD and len(rest) > 1:
        return _sourced_script_targets(rest[1], depth, dialect)

    if name in _POSIX_SHELLS or name in _POWERSHELL_SHELLS or name in _CMD_SHELLS:
        child = _shell_dialect(name)
        code = _nested_shell_code(name, rest)

        if code is not None and code != "-":
            return _child_shell_targets(code, depth, child, _powershell_directory(rest) if child == _POWERSHELL else "")

        if code == "-" or _reads_program_from_stdin(name, rest):
            return _fed_targets(feed(), depth, child)

        script = _shell_script(name, rest)

        return _sourced_script_targets(script, depth, child) if script else []

    if name in _INLINE_CODE_TOOLS and not _inline_code(rest) and _reads_program_from_stdin(name, rest):
        return _fed_targets(feed(), depth, dialect, name, powershell)

    if name in ("su", "runuser"):
        code = _su_code(rest)

        return _child_shell_targets(code, depth, _POSIX) if code else []

    if name in APPLY_PATCH_TOOLS:
        return _apply_patch_command_targets(rest, feed, powershell)

    runner = _COMMAND_RUNNERS.get(name)

    return runner(rest, depth, dialect) if runner else None


def _apply_patch_command_targets(tokens: List[str], feed: Callable[[], Optional[str]], powershell: bool) -> List[str]:
    """What Codex's apply_patch writes when a shell runs it, read from its argument or its standard input.

    Codex runs `apply_patch <<'PATCH'` from exec_command as a file change of
    its own. A patch the gate cannot read, or one naming no file, denies.
    """
    body = "\n".join(tokens[1:]) if len(tokens) > 1 else feed()

    if body is None or body == _UNKNOWN_INPUT:
        return [_UNPLACEABLE_SHELL_TARGET]

    named = _apply_patch_candidates({"patch": body})

    return _sourced(named, powershell) if named else [_UNPLACEABLE_SHELL_TARGET]


def _shell_script(name: str, tokens: List[str]) -> str:
    """The script file a shell runs, or "" when it runs none or only checks its syntax."""
    flags = tokens[1:]

    if name in _POSIX_SHELLS:
        toggles = [flag[0] for flag in flags if flag[:1] in ("-", "+") and flag[1:2] != "-" and "n" in flag[1:]]

        if toggles and toggles[-1] == "-":
            return ""

        operands = _operands([flag for flag in flags if not (flag.startswith("+") and len(flag) > 1)], _POSIX_SHELL_VALUE_FLAGS)

        return operands[0] if operands else ""

    if name not in _POWERSHELL_SHELLS or not _powershell_runs_script(tokens):
        return ""

    index = 0

    while index < len(flags):
        lowered = flags[index].lower()

        if lowered in ("-f", "-file") or _is_prefix_of(lowered, "-file"):
            return flags[index + 1] if index + 1 < len(flags) else ""

        if lowered in _PS_HOST_VALUE_FLAGS:
            index += 2
            continue

        if lowered.startswith("-") and len(lowered) > 1:
            index += 1
            continue

        return flags[index]

    return ""


# su's and runuser's own options, from util-linux su(1) and runuser(1).
_SU_OPTIONS = _OptionSpec(
    values=frozenset({
        "-c", "--command", "--session-command", "-s", "--shell", "-g", "--group", "-G", "--supp-group", "-u",
        "--user", "-w", "--whitelist-environment",
    }),
    long_flags=frozenset({"--login", "--preserve-environment", "--pty", "--fast", "--help", "--version"}),
)
_SU_COMMANDS = frozenset({"-c", "--command", "--session-command"})


def _su_code(tokens: List[str]) -> str:
    """The shell code su or runuser runs: -c, --command or --session-command, clustered, abbreviated or not, or "".

    su reads its options wherever they sit, the way getopt_long permutes
    them, so `su nobody -c id` and `su -lc id nobody` both run `id`. The
    last one given wins, as getopt leaves it.
    """
    commands = [value for option, value in _read_options(tokens[1:], _SU_OPTIONS).options if option in _SU_COMMANDS]

    return next((value for value in reversed(commands) if value), "")


def _option_value(tokens: List[str], names: Tuple[str, ...]) -> str:
    """The value of the first of these options, spelled -c VALUE or --command=VALUE, or ""."""
    for index, token in enumerate(tokens[1:], start=1):
        if token in names and index + 1 < len(tokens):
            return tokens[index + 1]

        for name in names:
            if name.startswith("--") and token.startswith(name + "="):
                return token.split("=", 1)[1]

    return ""


_FLOCK_VALUE_FLAGS = {"-w", "--wait", "--timeout", "-E", "--conflict-exit-code"}


def _flock_targets(tokens: List[str], depth: int, dialect: str) -> List[str]:
    """flock creates its lock file and runs the command after it, or its -c shell code."""
    index = 1

    while index < len(tokens) and tokens[index].startswith("-") and len(tokens[index]) > 1:
        index += 2 if tokens[index] in _FLOCK_VALUE_FLAGS else 1

    if index >= len(tokens):
        return []

    lock, rest = tokens[index], tokens[index + 1 :]
    targets = [] if lock.isdigit() else _sourced([lock], dialect != _POSIX)

    if rest[:1] and rest[0] in ("-c", "--command"):
        return targets + (_child_shell_targets(rest[1], depth, _POSIX) if len(rest) > 1 else [])

    return targets + (_segment_targets(rest, depth + 1, dialect) if rest else [])


_WATCH_VALUE_FLAGS = {"-n", "--interval", "-q", "--equexit"}


def _watch_targets(tokens: List[str], depth: int, dialect: str) -> List[str]:
    """watch runs its words through sh -c, or directly with -x."""
    index = 1
    direct = False

    while index < len(tokens) and tokens[index].startswith("-") and len(tokens[index]) > 1:
        direct = direct or tokens[index] in ("-x", "--exec")
        index += 2 if tokens[index] in _WATCH_VALUE_FLAGS else 1

    rest = tokens[index:]

    if not rest:
        return []

    return _segment_targets(rest, depth + 1, dialect) if direct else _child_shell_targets(" ".join(rest), depth, _POSIX)


_SCRIPT_VALUE_FLAGS = {"-c", "--command", "-E", "--echo", "-I", "--log-in", "-O", "--log-out", "-B", "--log-io", "-T", "--log-timing", "-m", "--logging-format"}
_SCRIPT_LOG_FLAGS = {"-I", "--log-in", "-O", "--log-out", "-B", "--log-io", "-T", "--log-timing"}


def _script_targets(tokens: List[str], depth: int, dialect: str) -> List[str]:
    """script writes its typescript file and logs, and runs its -c shell code."""
    logs: List[str] = []
    operands: List[str] = []
    code = ""
    index = 1

    while index < len(tokens):
        token = tokens[index]
        name, equals, attached = token.partition("=")

        if token.startswith("-") and name in _SCRIPT_VALUE_FLAGS:
            value = attached if equals else (tokens[index + 1] if index + 1 < len(tokens) else "")
            index += 1 if equals else 2
            code = value if name in ("-c", "--command") else code
            logs += [value] if name in _SCRIPT_LOG_FLAGS else []
            continue

        if not (token.startswith("-") and len(token) > 1):
            operands.append(token)

        index += 1

    targets = _sourced(operands[:1] or ([] if logs else ["typescript"]), dialect != _POSIX) + _sourced(logs, dialect != _POSIX)

    return targets + (_child_shell_targets(code, depth, _POSIX) if code else [])


_WSL_VALUE_FLAGS = {"-d", "--distribution", "-u", "--user", "--shell-type", "--distribution-id"}
_WSL_ARCHIVES = {"--export": 2, "--import": 2}


def _wsl_targets(tokens: List[str], depth: int, dialect: str) -> List[str]:
    """What wsl runs inside the distribution, read with its /mnt/<drive> paths as Windows drives."""
    global _WSL_DEPTH
    index = 1
    directory = ""

    while index < len(tokens):
        flag = tokens[index].lower()

        if flag in ("-e", "--exec", "--"):
            index += 1
            break

        if flag in _WSL_ARCHIVES:
            return _sourced(tokens[index + _WSL_ARCHIVES[flag] : index + _WSL_ARCHIVES[flag] + 1], True)

        if flag == "--cd" and index + 1 < len(tokens):
            directory = tokens[index + 1]
            index += 2
            continue

        if flag in _WSL_VALUE_FLAGS:
            index += 2
            continue

        if flag.startswith("-"):
            return []

        break

    rest = tokens[index:]

    if not rest:
        return []

    _WSL_DEPTH += 1

    try:
        return _child_shell_targets(_rejoined(rest), depth, _POSIX, directory)
    finally:
        _WSL_DEPTH -= 1


_UNPLACEABLE_RUNNER_TARGET = "a command that runs code elsewhere (remote, scheduled, containerised or WMI)"
_SSH_VALUE_LETTERS = set("BbcDEeFIiJLlmOoPpQRSWw")
_SSH_LOCAL_COMMAND_RE = re.compile(r"^\s*(?:ProxyCommand|LocalCommand|PermitLocalCommand|KnownHostsCommand|Match)\b", re.IGNORECASE)
_PLINK_VALUE_FLAGS = {"-P", "-l", "-pw", "-i", "-m", "-hostkey", "-L", "-R", "-D", "-sercfg", "-sshlog", "-sshrawlog", "-loghost"}


def _names_this_machine(destination: str) -> bool:
    """True when an ssh-style destination, user@host:port or ssh://host, is this machine or cannot be read."""
    if _has_expansion(destination) or _has_expansion(destination, powershell=True):
        return True

    host = destination.split("://", 1)[-1].rsplit("@", 1)[-1]
    host = host[1:].split("]", 1)[0] if host.startswith("[") else host.split(":", 1)[0].split("/", 1)[0]

    return bool(host) and _is_this_machine(host)


def _ssh_targets(tokens: List[str], depth: int, dialect: str) -> List[str]:
    """ssh or plink to this machine, or with a local command option, runs code the gate cannot see."""
    plink = _program_name(tokens[0]) == "plink"
    index = 1

    while index < len(tokens):
        token = tokens[index]

        if token == "--":
            index += 1
            break

        if not token.startswith("-") or len(token) == 1:
            break

        if plink:
            if token.lower() == "-proxycmd":
                return [_UNPLACEABLE_RUNNER_TARGET]

            index += 2 if token in _PLINK_VALUE_FLAGS else 1
            continue

        letter, attached = token[1], token[2:]
        value = attached or (tokens[index + 1] if index + 1 < len(tokens) else "")

        if letter == "F" or (letter == "o" and _SSH_LOCAL_COMMAND_RE.match(value)):
            return [_UNPLACEABLE_RUNNER_TARGET]

        index += 1 if attached or letter not in _SSH_VALUE_LETTERS else 2

    destination = tokens[index] if index < len(tokens) else ""

    return [_UNPLACEABLE_RUNNER_TARGET] if destination and _names_this_machine(destination) else []


def _winrs_targets(tokens: List[str], depth: int, dialect: str) -> List[str]:
    """winrs runs on this machine unless -r names another host."""
    for token in tokens[1:]:
        lowered = token.lower()

        if lowered.startswith(("-r:", "/r:", "-remote:", "/remote:")):
            return [_UNPLACEABLE_RUNNER_TARGET] if _names_this_machine(token.split(":", 1)[1]) else []

    return [_UNPLACEABLE_RUNNER_TARGET]


def _always_unplaceable(tokens: List[str], depth: int, dialect: str) -> List[str]:
    return [_UNPLACEABLE_RUNNER_TARGET]


_PS_REMOTE_HOSTS = ("-computername", "-cn", "-hostname")
_PS_REMOTE_OPAQUE = ("-session", "-connectionuri", "-uri", "-vmname", "-vmid", "-containerid", "-filepath", "-sshconnection")


def _is_ps_parameter(word: str, names: Tuple[str, ...]) -> bool:
    return any(word == name or (len(word) >= _PS_MIN_PREFIX and name.startswith(word)) for name in names)


def _ps_remote_targets(tokens: List[str], depth: int, dialect: str) -> List[str]:
    """Invoke-Command and PowerShell sessions aimed at this machine, a session, a VM, a container or a script file."""
    index = 1

    while index < len(tokens):
        word = tokens[index].lower().split(":", 1)[0]
        following = tokens[index + 1] if index + 1 < len(tokens) else ""

        if not word.startswith("-"):
            hosts = [host for part in _split_array(tokens[index]) for host in part.split(",") if host]

            if any(_names_this_machine(host) for host in hosts):
                return [_UNPLACEABLE_RUNNER_TARGET]

            index += 1
            continue

        if _is_ps_parameter(word, _PS_REMOTE_OPAQUE):
            return [_UNPLACEABLE_RUNNER_TARGET]

        if _is_ps_parameter(word, _PS_REMOTE_HOSTS):
            hosts = [host for part in _split_array(following) for host in part.split(",") if host]

            if not hosts or any(_names_this_machine(host) for host in hosts):
                return [_UNPLACEABLE_RUNNER_TARGET]

            index += 2
            continue

        index += 1

    return []


_CONTAINER_TOOLS = {"docker", "podman", "nerdctl"}
_CONTAINER_GLOBAL_VALUE_FLAGS = {"-H", "--host", "-c", "--context", "--config", "-l", "--log-level", "--tlscacert", "--tlscert", "--tlskey"}
_CONTAINER_MOUNTS = {"-v", "--volume", "--mount"}
_CONTAINER_GROUPS = {"container", "image", "builder"}
# Subcommands that run code in a container that may already have the
# repository mounted, or that build from a file which may mount it.
_CONTAINER_OPAQUE = {"exec", "start", "restart", "unpause", "attach", "build", "runlabel"}
_CONTAINER_OPAQUE_PAIRS = {
    ("buildx", "build"),
    ("buildx", "b"),
    ("buildx", "bake"),
    ("buildx", "debug"),
    ("kube", "play"),
    ("play", "kube"),
    ("machine", "ssh"),
    ("stack", "deploy"),
    ("service", "create"),
    ("service", "update"),
}
_CONTAINER_OPAQUE_PAIR_VALUE_FLAGS = {"--builder"}
_CONTAINER_ARCHIVE_WRITERS = {"save", "export"}
_CONTAINER_OUTPUT_FLAGS = {"-o", "--output"}
_COMPOSE_RUNS = {"up", "run", "create", "start", "restart", "unpause", "exec", "attach", "watch", "build", "scale"}
_COMPOSE_VALUE_FLAGS = {
    "-f",
    "--file",
    "-p",
    "--project-name",
    "--profile",
    "--env-file",
    "--project-directory",
    "--ansi",
    "--progress",
    "--parallel",
    "-H",
    "--host",
    "-c",
    "--context",
}
_WINDOWS_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:[\\/]")
_CONTAINER_PATH = re.compile(r"^[\w.-]+:")
_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")


def _mount_source(flag: str, value: str) -> str:
    """The host path a -v or --mount value binds, or "" for a named or anonymous volume."""
    if flag == "--mount":
        fields = dict(item.split("=", 1) for item in value.split(",") if "=" in item)

        if fields.get("type", "volume").lower() != "bind":
            return ""

        return fields.get("source", fields.get("src", ""))

    split = value.find(":", 2 if _WINDOWS_DRIVE_PREFIX.match(value) else 0)

    if split < 0:
        return ""

    source = value[:split]

    return source if re.search(r"[/\\.~$%]", source) else ""


def _is_container_path(operand: str) -> bool:
    return bool(_CONTAINER_PATH.match(operand)) and not _WINDOWS_DRIVE.match(operand)


def _copy_destination_targets(operands: List[str], powershell: bool) -> List[str]:
    """What docker cp writes: a host path is placed, a path inside a container may be a repository mount."""
    destination = operands[-1] if len(operands) >= 2 else ""

    if not destination:
        return []

    return [_UNPLACEABLE_RUNNER_TARGET] if _is_container_path(destination) else _sourced([destination], powershell)


def _archive_output_targets(tokens: List[str], powershell: bool) -> List[str]:
    """The file docker save or docker export writes with -o or --output."""
    outputs: List[str] = []

    for position, token in enumerate(tokens):
        flag, equals, attached = token.partition("=")

        if token in _CONTAINER_OUTPUT_FLAGS and position + 1 < len(tokens):
            outputs.append(tokens[position + 1])
        elif equals and flag in _CONTAINER_OUTPUT_FLAGS:
            outputs.append(attached)
        elif token.startswith("-o") and len(token) > 2:
            outputs.append(token[2:])

    return _sourced(outputs, powershell)


def _compose_targets(tokens: List[str], powershell: bool) -> List[str]:
    """Compose subcommands that start or build services deny. Listing, logs, config and teardown stay allowed."""
    operands = _operands(tokens, _COMPOSE_VALUE_FLAGS)
    subcommand = operands[0] if operands else ""

    if subcommand in _COMPOSE_RUNS:
        return [_UNPLACEABLE_RUNNER_TARGET]

    if subcommand == "cp":
        return _copy_destination_targets(operands[1:], powershell)

    if subcommand == "export":
        return _archive_output_targets(tokens, powershell)

    return []


def _container_targets(tokens: List[str], depth: int, dialect: str) -> List[str]:
    """What a container run binds from the host and what docker cp writes. Running code in an existing container denies."""
    powershell = dialect != _POSIX

    if _program_name(tokens[0]).endswith("-compose"):
        return _compose_targets(tokens[1:], powershell)

    index = 1

    while index < len(tokens) and tokens[index].startswith("-"):
        index += 2 if tokens[index] in _CONTAINER_GLOBAL_VALUE_FLAGS else 1

    rest = tokens[index:]

    if rest[:1] and rest[0] in _CONTAINER_GROUPS:
        rest = rest[1:]

    subcommand = rest[0] if rest else ""

    if subcommand == "compose":
        return _compose_targets(rest[1:], powershell)

    leading_pair = tuple(_operands(rest, _CONTAINER_OPAQUE_PAIR_VALUE_FLAGS)[:2])

    if subcommand in _CONTAINER_OPAQUE or leading_pair in _CONTAINER_OPAQUE_PAIRS:
        return [_UNPLACEABLE_RUNNER_TARGET]

    if subcommand == "cp":
        return _copy_destination_targets(_operands(rest[1:]), powershell)

    if subcommand in _CONTAINER_ARCHIVE_WRITERS:
        return _archive_output_targets(rest[1:], powershell)

    if subcommand not in ("run", "create"):
        return []

    sources: List[str] = []

    for position, token in enumerate(rest[1:], start=1):
        following = rest[position + 1] if position + 1 < len(rest) else ""
        flag, equals, attached = token.partition("=")

        if token in _CONTAINER_MOUNTS:
            sources.append(_mount_source(token, following))
        elif equals and flag in _CONTAINER_MOUNTS:
            sources.append(_mount_source(flag, attached))
        elif token.startswith("-v") and len(token) > 2 and not token.startswith("--"):
            sources.append(_mount_source("-v", token[2:]))

    return _removal_sourced([source for source in sources if source], powershell)


_SCHEDULE_READS = {
    "at": ("-l", "-c", "-d", "-r", "-v"),
    "crontab": ("-l", "-r", "-i"),
}
_SCHTASKS_WRITES = ("/create", "-create", "/change", "-change", "/run", "-run")


def _scheduler_targets(tokens: List[str], depth: int, dialect: str) -> List[str]:
    """A job handed to a scheduler runs later, where the gate cannot see it. Listing and removing jobs stay allowed."""
    name = _program_name(tokens[0])
    flags = [token.lower() for token in tokens[1:]]

    if name == "schtasks":
        reads = not any(flag in _SCHTASKS_WRITES for flag in flags)
    elif name == "crontab":
        kept = [flag for position, flag in enumerate(flags) if flag != "-u" and (position == 0 or flags[position - 1] != "-u")]
        reads = bool(kept) and all(flag in _SCHEDULE_READS[name] for flag in kept)
    else:
        reads = bool(flags) and flags[0] in _SCHEDULE_READS[name]

    return [] if reads else [_UNPLACEABLE_RUNNER_TARGET]


def _wmic_targets(tokens: List[str], depth: int, dialect: str) -> List[str]:
    """wmic ... call create starts a process or a job the gate cannot see."""
    words = [token.lower() for token in tokens[1:]]

    return [_UNPLACEABLE_RUNNER_TARGET] if "call" in words and "create" in words else []


_COMMAND_RUNNERS: Dict[str, Callable[[List[str], int, str], List[str]]] = {
    "flock": _flock_targets,
    "watch": _watch_targets,
    "script": _script_targets,
    "wsl": _wsl_targets,
    "ssh": _ssh_targets,
    "slogin": _ssh_targets,
    "plink": _ssh_targets,
    "winrs": _winrs_targets,
    "psexec": _always_unplaceable,
    "psexec64": _always_unplaceable,
    "paexec": _always_unplaceable,
    "systemd-run": _always_unplaceable,
    "batch": _always_unplaceable,
    "register-scheduledtask": _always_unplaceable,
    "register-scheduledjob": _always_unplaceable,
    "set-scheduledtask": _always_unplaceable,
    "start-scheduledtask": _always_unplaceable,
    "invoke-command": _ps_remote_targets,
    "icm": _ps_remote_targets,
    "enter-pssession": _ps_remote_targets,
    "etsn": _ps_remote_targets,
    "new-pssession": _ps_remote_targets,
    "nsn": _ps_remote_targets,
    "schtasks": _scheduler_targets,
    "at": _scheduler_targets,
    "crontab": _scheduler_targets,
    "wmic": _wmic_targets,
    # chroot moves every path the command names under its new root.
    "chroot": _always_unplaceable,
    "docker-compose": _container_targets,
    "podman-compose": _container_targets,
}
_COMMAND_RUNNERS.update({name: _container_targets for name in _CONTAINER_TOOLS})

# Programs that take code, a program to run or a file to run from their
# arguments, so an argument the gate cannot read leaves that code unread.
_CODE_FROM_ARGUMENTS = frozenset(
    _POSIX_SHELLS
    | _OTHER_SHELLS
    | _POWERSHELL_SHELLS
    | _CMD_SHELLS
    | _INLINE_CODE_TOOLS
    | _INPLACE_TOOLS
    | {"eval", "source", ".", "su", "runuser", "sqlite3", "tclsh", "find", "start", "start-process", "invoke-expression", "iex", "apply_patch", "applypatch"}
)

# Line editors read their commands from standard input. ed and red are read
# here, ex is vim's command line, which can run anything, so it is not.
_LINE_EDITORS = frozenset({"ed", "red", "ex"})
_ED_VALUE_FLAGS = frozenset({"-p", "--prompt"})
_ED_ADDRESS_RE = re.compile(r"^[\s0-9.$,;+\-^]*(?:(?:'[a-z]|/(?:[^/\\]|\\.)*/|\?(?:[^?\\]|\\.)*\?)[\s0-9.$,;+\-^]*)*")
_ED_INPUT_COMMANDS = frozenset({"a", "i", "c"})
_ED_GLOBAL_COMMANDS = frozenset({"g", "G", "v", "V"})
_ED_FILE_COMMANDS = frozenset({"e", "E", "f"})


def _line_editor_targets(name: str, tokens: List[str], feed: Optional[str], powershell: bool) -> List[str]:
    """What ed or red writes from the commands piped into it, or unplaceable when the gate cannot follow them.

    `w`, `W` and `wq` write the named file or the one being edited, `!`
    runs a shell command, `e`, `E` and `f` change the file being edited, and
    a global command runs a command list of its own.
    """
    if name == "ex" or feed is None or feed == _UNKNOWN_INPUT:
        return [_UNPLACEABLE_SHELL_TARGET]

    operands = _operands(tokens[1:], _ED_VALUE_FLAGS)
    edited = operands[0] if operands else ""
    targets: List[str] = []
    inserting = False

    for line in feed.splitlines():
        if inserting:
            inserting = line != "."
            continue

        command = _ED_ADDRESS_RE.sub("", line, count=1)
        letter, argument = command[:1], command[1:]

        if letter == "!" or argument.lstrip().startswith("!") or letter in _ED_GLOBAL_COMMANDS:
            return [_UNPLACEABLE_SHELL_TARGET]

        if letter in _ED_INPUT_COMMANDS:
            inserting = True
        elif letter in _ED_FILE_COMMANDS and argument.strip():
            edited = argument.strip()
        elif letter in ("w", "W"):
            named = argument[1:] if argument.startswith("q") else argument
            target = named.strip() or edited

            targets += _sourced([target], powershell) if target else [_UNPLACEABLE_SHELL_TARGET]

    return targets


def _find_matches(starts: List[str], expression: List[str]) -> List[str]:
    """Glob patterns covering every entry a find expression can reach."""
    paths = [expression[index + 1] for index, token in enumerate(expression[:-1]) if token in _FIND_PATH_FLAGS]

    if paths:
        return paths

    leaves = [expression[index + 1] for index, token in enumerate(expression[:-1]) if token in _FIND_NAME_FLAGS]
    leaf = "**/" + leaves[-1] if leaves else "**"

    return [_joined(start, leaf) for start in starts]


def _find_targets(tokens: List[str], depth: int, dialect: str = _POSIX) -> List[str]:
    """What find deletes, writes with -fprint, or hands to -exec in place of {}."""
    powershell = dialect != _POSIX
    index = 1

    while index < len(tokens) and (tokens[index] in _FIND_OPTIONS or tokens[index].startswith("-O")):
        index += 2 if tokens[index] == "-D" else 1

    starts: List[str] = []

    while index < len(tokens) and not (tokens[index].startswith("-") or tokens[index] in ("(", "!", ",")):
        starts.append(tokens[index])
        index += 1

    expression = tokens[index:]
    found = _find_matches(starts or ["."], expression)
    targets: List[str] = []

    if "-delete" in expression:
        targets += _removal_sourced(found, powershell)

    for position, token in enumerate(expression):
        if token in _FIND_WRITE_FLAGS and position + 1 < len(expression):
            targets += _sourced([expression[position + 1]], powershell)

        if token not in _FIND_EXEC_MARKERS:
            continue

        command: List[str] = []

        for item in expression[position + 1 :]:
            if item in (";", "+"):
                break
            command.append(item)

        if not command:
            continue

        for entry in found:
            targets += _segment_targets([item.replace("{}", entry) for item in command], depth + 1, dialect)

    return targets


class _Rewriter(NamedTuple):
    """A program that rewrites the files it is handed.

    triggers: flags that turn the rewrite on, none meaning always.
    checks: flags that make it a dry run.
    subcommand: the subcommand that rewrites, "" when there is none.
    default: what it rewrites when handed no file.
    skip_first: the first operand is an expression rather than a file.
    """

    triggers: AbstractSet[str] = frozenset()
    checks: AbstractSet[str] = frozenset()
    subcommand: str = ""
    default: str = ""
    skip_first: bool = False
    value_flags: AbstractSet[str] = frozenset()


_EDITOR = (_Rewriter(value_flags={"-c", "-S", "-u", "-U", "-i", "-T", "-w", "-W", "-t", "-q", "--cmd"}),)
_REWRITERS: Dict[str, Tuple[_Rewriter, ...]] = {
    "ex": _EDITOR,
    "vi": _EDITOR,
    "vim": _EDITOR,
    "nvim": _EDITOR,
    "gvim": _EDITOR,
    "ed": _EDITOR,
    "red": _EDITOR,
    "dos2unix": _EDITOR,
    "unix2dos": _EDITOR,
    "mac2unix": _EDITOR,
    "unix2mac": _EDITOR,
    "sponge": _EDITOR,
    "black": (_Rewriter(checks={"--check", "--diff"}),),
    "isort": (_Rewriter(checks={"--check", "--check-only", "-c", "--diff"}),),
    "autopep8": (_Rewriter(triggers={"-i", "--in-place"}),),
    "ruff": (
        _Rewriter(subcommand="format", checks={"--check", "--diff"}, default="."),
        _Rewriter(subcommand="check", triggers={"--fix", "--unsafe-fixes"}, default="."),
    ),
    "gofmt": (_Rewriter(triggers={"-w"}),),
    "goimports": (_Rewriter(triggers={"-w"}),),
    "rustfmt": (_Rewriter(checks={"--check"}),),
    "cargo": (
        _Rewriter(subcommand="fmt", checks={"--check"}, default="."),
        _Rewriter(subcommand="fix", default="."),
        _Rewriter(subcommand="clippy", triggers={"--fix"}, default="."),
    ),
    "clang-format": (_Rewriter(triggers={"-i"}),),
    "prettier": (_Rewriter(triggers={"--write", "-w"}),),
    "eslint": (_Rewriter(triggers={"--fix"}, default="."),),
    "shfmt": (_Rewriter(triggers={"-w", "--write"}),),
    "terraform": (_Rewriter(subcommand="fmt", checks={"-check"}, default="."),),
    "dotnet": (_Rewriter(subcommand="format", checks={"--verify-no-changes"}, default="."),),
    "stylua": (_Rewriter(checks={"--check"}),),
    "perltidy": (_Rewriter(triggers={"-b", "--backup-and-modify-in-place"}),),
    "google-java-format": (_Rewriter(triggers={"-i", "--replace"}),),
    "ktlint": (_Rewriter(triggers={"-F", "--format"}, default="."),),
    "biome": (
        _Rewriter(subcommand="format", triggers={"--write"}, default="."),
        _Rewriter(subcommand="check", triggers={"--write", "--apply", "--fix"}, default="."),
        _Rewriter(subcommand="lint", triggers={"--write", "--apply", "--fix"}, default="."),
    ),
    "yq": (_Rewriter(triggers={"-i", "--inplace"}, skip_first=True),),
}
_YQ_SUBCOMMANDS = {"e", "eval", "ea", "eval-all"}


def _rewriter_rule_targets(rule: _Rewriter, name: str, words: List[str], powershell: bool) -> List[str]:
    if rule.subcommand:
        operands = _operands(words)

        if not operands or operands[0] != rule.subcommand:
            return []

        words = words[words.index(operands[0]) + 1 :]

    flags = {word.split("=", 1)[0] for word in words if word.startswith("-")}

    if rule.checks & flags or rule.triggers and not rule.triggers & flags:
        return []

    operands = [operand for operand in _operands(words, rule.value_flags) if not operand.startswith("+")]

    if name == "yq" and operands[:1] and operands[0] in _YQ_SUBCOMMANDS:
        operands = operands[1:]

    if rule.skip_first:
        operands = operands[1:]

    return _sourced(operands or ([rule.default] if rule.default else []), powershell)


def _rewriter_targets(name: str, tokens: List[str], powershell: bool = False) -> List[str]:
    """Files an editor, a line-ending converter or a formatter rewrites in place, and sort -o or uniq's output."""
    targets: List[str] = []

    for rule in _REWRITERS.get(name, ()):
        targets += _rewriter_rule_targets(rule, name, tokens[1:], powershell)

    if name == "sort":
        outputs = [value for flag, value in _long_or_short_values(tokens, "-o", "--output")]
        targets += _sourced(outputs, powershell)

    if name == "uniq":
        targets += _sourced(_operands(tokens[1:], {"-f", "-s", "-w", "--skip-fields", "--skip-chars", "--check-chars"})[1:2], powershell)

    return targets


def _long_or_short_values(tokens: List[str], short: str, long: str) -> List[Tuple[str, str]]:
    """Every value of an option spelled -o VALUE, -oVALUE, --output VALUE or --output=VALUE."""
    values: List[Tuple[str, str]] = []

    for index, token in enumerate(tokens[1:], start=1):
        following = tokens[index + 1] if index + 1 < len(tokens) else ""

        if token in (short, long) and following:
            values.append((token, following))
        elif token.startswith(long + "="):
            values.append((long, token.split("=", 1)[1]))
        elif token.startswith(short) and not token.startswith("--") and len(token) > len(short):
            values.append((short, token[len(short) :]))

    return values


_UNPLACEABLE_PROGRAM_TARGET = "awk or sed program (a write or a process the gate cannot place)"
_AWK_STRING_RE = re.compile(r'"(?:\\.|[^"\\])*"')


def _awk_program_targets(code: str) -> List[str]:
    """Files an awk program's print and printf redirect into, and whether it runs a process."""
    masked = _AWK_STRING_RE.sub(lambda match: "S" * len(match.group(0)), code)

    if re.search(r"\bsystem\s*\(|\|\s*getline|\|&", masked):
        return [_UNPLACEABLE_PROGRAM_TARGET]

    targets: List[str] = []

    for statement in re.finditer(r"\bprintf?\b", masked):
        depth = 0
        position = statement.end()

        while position < len(masked) and not (depth == 0 and masked[position] in ";}\n"):
            char = masked[position]
            depth += char == "("
            depth -= char == ")"

            if depth == 0 and char in ">|":
                if char == "|":
                    return [_UNPLACEABLE_PROGRAM_TARGET]

                start = position + (2 if masked.startswith(">>", position) else 1)
                literal = _AWK_STRING_RE.match(code[start:].lstrip())

                if not literal:
                    return [_UNPLACEABLE_PROGRAM_TARGET]

                targets.append(literal.group(0)[1:-1])
                break

            position += 1

    return targets


def _sed_script_targets(script: str) -> List[str]:
    """Files a sed script writes with w, W or the s///w flag, and whether it runs a command with e."""
    targets: List[str] = []
    index = 0

    while index < len(script):
        char = script[index]

        if char in " \t\n;{}!" or char.isdigit() or char in "$,~+":
            index += 1
            continue

        if char == "/" or char == "\\" and index + 1 < len(script):
            custom = char == "\\"
            close = _sed_delimited_end(script, index + (2 if custom else 1), script[index + 1] if custom else "/")
            index = close + 1
            continue

        if char in "wW":
            end = script.find("\n", index)
            targets += _sed_file_names(script[index + 1 : len(script) if end < 0 else end])
            index = len(script) if end < 0 else end
            continue

        if char in "sy" and index + 1 < len(script):
            delimiter = script[index + 1]
            middle = _sed_delimited_end(script, index + 2, delimiter)
            end = _sed_delimited_end(script, middle + 1, delimiter)
            flags_end = end + 1

            while flags_end < len(script) and script[flags_end] not in ";\n}":
                flags_end += 1

            flags = script[end + 1 : flags_end]

            if char == "s" and "e" in flags.split("w", 1)[0]:
                return [_UNPLACEABLE_PROGRAM_TARGET]

            if char == "s" and "w" in flags:
                line_end = script.find("\n", end)
                targets += _sed_file_names(script[end + 1 : len(script) if line_end < 0 else line_end].split("w", 1)[1])
                index = len(script) if line_end < 0 else line_end
                continue

            index = flags_end
            continue

        if char == "e":
            return [_UNPLACEABLE_PROGRAM_TARGET]

        end = min((found for found in (script.find(mark, index) for mark in ";\n") if found >= 0), default=len(script))
        index = end + 1 if char in "aicrRbtTvlqQL:#" else index + 1

    return [target for target in targets if target and target not in ("/dev/stdout", "/dev/stderr")]


def _sed_file_names(text: str) -> List[str]:
    """The file a sed w command or flag opens, as GNU sed and BSD sed each read the rest of its line.

    GNU sed's read_filename skips only leading blanks, through in_nonblank,
    and BSD sed's EATSPACE skips any leading whitespace before duptoeol,
    which keeps trailing whitespace after a warning. Neither trims the end,
    so `w /tmp/l ` opens a file whose name ends in a blank.
    """
    gnu = text.lstrip(" \t")
    bsd = text.lstrip(" \t\n\v\f\r")

    return [gnu] if gnu == bsd else [gnu, bsd]


def _sed_delimited_end(script: str, index: int, delimiter: str) -> int:
    """Where the next unescaped delimiter sits, or the end of the script."""
    while index < len(script):
        if script[index] == "\\":
            index += 2
            continue

        if script[index] == delimiter:
            return index

        index += 1

    return len(script)


def _program_texts(name: str, tokens: List[str]) -> Optional[List[str]]:
    """The sed script or awk program a command runs, or None when a program file cannot be read."""
    flags = tokens[1:]

    if name in _SED_TOOLS:
        call = _sed_call(tokens)
        expressions, files = call.expressions, call.files
    else:
        expressions, files = [], [value for _flag, value in _long_or_short_values(tokens, "-f", "--file")]

    texts = list(expressions)

    for path in files:
        text = _read_script(path)

        if text is None:
            return None

        texts.append(text)

    if texts or files:
        return texts

    operands = _sed_call(tokens).operands if name in _SED_TOOLS else _operands(flags, _AWK_VALUE_FLAGS)

    return operands[:1]


_SQLITE_VALUE_FLAGS = {"-cmd", "-init", "-separator", "-newline", "-nullvalue", "-vfs", "-maxsize", "-mmap", "-pagecache", "-lookaside", "-heap", "-escape"}
_SQLITE_WRITE_RE = re.compile(
    r"(?:^|[\s;])\.(?:output|once|backup|save|clone|excel|shell|system|log|open|import|trace)\b|\battach\b|\bvacuum\s+into\b",
    re.IGNORECASE,
)


def _sqlite_targets(tokens: List[str], powershell: bool = False) -> List[str]:
    """sqlite3 writes its database unless opened read-only, and some dot commands write elsewhere."""
    operands = _operands(tokens[1:], _SQLITE_VALUE_FLAGS)
    readonly = any(token in ("-readonly", "--readonly") for token in tokens[1:])
    commands = [tokens[index + 1] for index, token in enumerate(tokens[:-1]) if token == "-cmd"]
    targets = [] if readonly or not operands or operands[0] == ":memory:" else _sourced(operands[:1], powershell)

    if _SQLITE_WRITE_RE.search(" ".join(operands[1:] + commands)):
        targets.append(_UNPLACEABLE_SCRIPT_TARGET)

    return targets


def _script_program_targets(name: str, tokens: List[str], powershell: bool = False) -> List[str]:
    """Writes made from inside a sed script or an awk program, and by sqlite3."""
    if name == "sqlite3":
        return _sqlite_targets(tokens, powershell)

    if name not in _SED_TOOLS and name not in _AWK_TOOLS:
        return []

    texts = _program_texts(name, tokens)

    if texts is None:
        return [_UNPLACEABLE_PROGRAM_TARGET]

    reader = _sed_script_targets if name in _SED_TOOLS else _awk_program_targets
    found = [target for text in texts for target in reader(text)]
    unplaceable = [target for target in found if target == _UNPLACEABLE_PROGRAM_TARGET]

    return unplaceable or _sourced(found, powershell)


def _started_process_targets(tokens: List[str], depth: int) -> List[str]:
    """What Start-Process runs: its -FilePath with its -ArgumentList. A -WorkingDirectory is a directory change."""
    bound = _ps_bind(tokens, _PS_CMDLETS["start-process"])
    program = _ps_values(bound, "-filepath")

    if _ps_values(bound, "-environment"):
        return [_UNPLACEABLE_ENVIRONMENT_TARGET]

    if not program:
        return []

    arguments = [word for value in _ps_values(bound, "-argumentlist", _PS_UNBOUND) for word in _windows_argv(value)]

    if _ps_values(bound, "-workingdirectory"):
        _note_directory_change()

    return _segment_targets(program[:1] + arguments, depth + 1, _CMD)


_CMD_START_VALUE_SWITCHES = {"d", "node", "affinity"}


def _cmd_start_targets(tokens: List[str], depth: int) -> List[str]:
    """What cmd's start runs. A first quoted word may be the window title, so both readings are judged.

    A /d folder is a directory change.
    """
    index = 1
    directory = ""

    while index < len(tokens) and _is_windows_switch(tokens[index]):
        switch = tokens[index].lstrip("/-").lower()

        if switch in _CMD_START_VALUE_SWITCHES and index + 1 < len(tokens):
            directory = tokens[index + 1] if switch == "d" else directory
            index += 2
            continue

        index += 1

    rest = tokens[index:]

    if directory:
        _note_directory_change()

    targets: List[str] = []

    for start in (0, 1):
        if rest[start:] and rest[start]:
            targets += _segment_targets(rest[start:], depth + 1, _CMD)

    return targets


# What a Rule D denial carries in place of a write target, followed by the
# command. _apply_rules picks the reason by this prefix.
_SCRIPT_RUN = "script run: "
_WAITING_RUN = "waiting program: "

_PROGRAM_ALIASES = {"py": "python", "nodejs": "node", "pip3": "pip"}

# Package and task runners. Every subcommand they take runs project code, a
# package's own scripts, or an install that writes into the project.
_PACKAGE_RUNNERS = {
    "npm",
    "npx",
    "pnpm",
    "pnpx",
    "yarn",
    "bunx",
    "uv",
    "uvx",
    "pip",
    "pipx",
    "poetry",
    "pdm",
    "hatch",
    "tsx",
    "ts-node",
}
_SCRIPT_EXTENSIONS = (
    ".py",
    ".pyw",
    ".sh",
    ".bash",
    ".zsh",
    ".ksh",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".mts",
    ".cts",
    ".ps1",
    ".psm1",
    ".rb",
    ".pl",
    ".php",
    ".bat",
    ".cmd",
)
_PYTHON_OPTION_VALUES = {"-W", "-X"}
_JS_INLINE_FLAGS = {"-e", "--eval", "-p", "--print"}
_JS_SCRIPT_FLAGS = {"--test", "--run"}
_JS_OPTION_VALUES = {"-r", "--require", "--import", "--loader", "--experimental-loader", "--input-type", "--env-file"}
_PERLISH_SCRIPT_TOOLS = {"perl", "ruby", "php", "lua", "luajit", "rscript", "r", "julia"}
# Build runners and compilers. Each one runs a build file, build scripts or
# tests the project supplies, or writes its output into the project, so any
# argument beyond a version or help request is a script run. go is read by
# subcommand instead, see _GO_READ_SUBCOMMANDS.
_BUILD_RUNNERS = {
    "make",
    "gmake",
    "nmake",
    "mingw32-make",
    "cargo",
    "dotnet",
    "msbuild",
    "mvn",
    "mvnw",
    "gradle",
    "gradlew",
    "just",
    "rake",
    "ninja",
    "cmake",
    "bazel",
    "bazelisk",
    "meson",
    "scons",
    "ant",
    "sbt",
    "composer",
    "bundle",
    "tsc",
    "rustc",
    "gcc",
    "g++",
    "cc",
    "c++",
    "clang",
    "clang++",
    "javac",
    "csc",
}
_BUILD_INFO_ARGUMENTS = {
    "--version",
    "-version",
    "-v",
    "-V",
    "--help",
    "-help",
    "-h",
    "-?",
    "/?",
    "--info",
    "--list-sdks",
    "--list-runtimes",
    "version",
    "help",
}
_GO_READ_SUBCOMMANDS = {"version", "help", "doc", "list"}
# Programs that only read, which may be named by an absolute path outside the
# repository, as in /usr/bin/grep. Any other program named by a path is a
# script run, and so is any program at all whose path lands inside the
# repository.
_READ_ONLY_TOOLS = {
    "grep",
    "egrep",
    "fgrep",
    "rg",
    "cat",
    "head",
    "tail",
    "ls",
    "dir",
    "wc",
    "stat",
    "file",
    "which",
    "where",
    "whoami",
    "hostname",
    "uname",
    "id",
    "date",
    "pwd",
    "echo",
    "printf",
    "diff",
    "cmp",
    "du",
    "df",
    "tree",
    "realpath",
    "readlink",
    "dirname",
    "basename",
    "md5sum",
    "sha1sum",
    "sha256sum",
    "sha512sum",
    "findstr",
    "true",
    "false",
}


def _canonical_program(token: str) -> str:
    name = _program_name(token)

    return _PROGRAM_ALIASES.get(name, name)


def _python_runs_script(tokens: List[str]) -> bool:
    """python with a script file or -m, as opposed to -c, stdin, or no program."""
    index = 1

    while index < len(tokens):
        token = tokens[index]

        if token.startswith("-m"):
            return True

        if token.startswith("-c") or token == "-":
            return False

        if token in _PYTHON_OPTION_VALUES:
            index += 2
            continue

        if token.startswith("-"):
            index += 1
            continue

        return True

    return False


def _js_runs_script(tokens: List[str]) -> bool:
    """node, bun or deno with a script, a test run or a subcommand, not inline code."""
    index = 1

    while index < len(tokens):
        token = tokens[index]

        if token in _JS_INLINE_FLAGS or token.startswith(("--eval=", "--print=")) or token == "-":
            return False

        if token in _JS_SCRIPT_FLAGS or token.startswith(("--test=", "--run=")):
            return True

        if token in _JS_OPTION_VALUES:
            index += 2
            continue

        if token.startswith("-"):
            index += 1
            continue

        return True

    return False


def _perlish_runs_script(name: str, tokens: List[str]) -> bool:
    """perl, ruby or php with a script file, not -e (or php -r) inline code."""
    inline = "r" if name == "php" else "eE"

    for token in tokens[1:]:
        if token == "-" or (token.startswith("-") and not token.startswith("--") and token[-1] in inline):
            return False

        if not token.startswith("-"):
            return True

    return False


def _is_powershell_code_flag(flag: str) -> bool:
    return (
        flag in _PS_COMMAND_ALIASES
        or flag in _PS_COMMAND_WITH_ARGS_FLAGS
        or flag in _PS_ENCODED_ALIASES
        or _is_prefix_of(flag, _PS_COMMAND_FLAG)
        or _is_prefix_of(flag, _PS_ENCODED_FLAG)
    )


def _powershell_runs_script(tokens: List[str]) -> bool:
    """pwsh handed a script by -File or by position, as opposed to a command or standard input."""
    index = 1

    while index < len(tokens):
        flag = tokens[index].lower()

        if flag in ("-f", "-file") or _is_prefix_of(flag, "-file"):
            return index + 1 < len(tokens) and tokens[index + 1] != "-"

        if _is_powershell_code_flag(flag):
            return False

        if flag in _PS_HOST_VALUE_FLAGS:
            index += 2
            continue

        if flag.startswith("-") and len(flag) > 1:
            index += 1
            continue

        return True

    return False


def _git_runs_a_command(tokens: List[str]) -> bool:
    """git bisect run, rebase --exec, submodule foreach and filter-branch run a command of their own."""
    operands = _operands(tokens[1:], _GIT_VALUE_FLAGS)

    if not operands:
        return False

    if operands[0] == "rebase":
        return any(token in ("-x", "--exec") or token.startswith("--exec=") for token in tokens)

    return operands[0] == "filter-branch" or operands[:2] in (["bisect", "run"], ["submodule", "foreach"])


def _runs_a_program_by_path(program: str, name: str) -> bool:
    """True when a program named by a path is one the project supplies, or one the gate does not know.

    A script file name counts wherever it sits, and so does any program whose
    path resolves inside the repository, whatever its name. Outside the
    repository a read-only tool is allowed, and a program Rule D reads by its
    own rule below is left to that rule. Anything else is a native program the
    gate cannot see into.
    """
    if not (_names_a_path(program) or program.startswith("~")):
        return _basename(program).endswith(_SCRIPT_EXTENSIONS)

    if _basename(program).endswith(_SCRIPT_EXTENSIONS) or _resolves_inside_repo(program):
        return True

    return name not in _READ_ONLY_TOOLS and name not in _RULE_D_PROGRAMS


def _builds(name: str, tokens: List[str]) -> bool:
    """True when a build runner or compiler is asked for more than its version or help."""
    arguments = tokens[1:]

    if name == "go":
        return not arguments or arguments[0] not in _GO_READ_SUBCOMMANDS

    return not arguments or any(argument not in _BUILD_INFO_ARGUMENTS for argument in arguments)


def _runs_a_script(tokens: List[str], dialect: str) -> bool:
    """True when this command, wrappers already peeled, runs a script, a module or a build (Rule D)."""
    words = _split_array(tokens[0]) if tokens else []
    program = words[0] if words else ""
    name = _canonical_program(program)

    if dialect == _CMD and name == "call":
        return len(tokens) > 1 and _runs_a_script(tokens[1:], dialect)

    if _runs_a_program_by_path(program, name):
        return True

    if name in _OTHER_SHELLS:
        names, operands = _option_scan(tokens[1:], _OTHER_SHELL.values, known=_OTHER_SHELL_INLINE | _OTHER_SHELL.stays)

        return not names & _OTHER_SHELL_INLINE and bool(operands) and operands[0] != "-"

    if name == "tclsh":
        return any(not token.startswith("-") for token in tokens[1:])

    if name == "python":
        return _python_runs_script(tokens)

    if name in _JS_TOOLS:
        return _js_runs_script(tokens)

    if name in _PERLISH_SCRIPT_TOOLS:
        return _perlish_runs_script(name, tokens)

    if name in _PACKAGE_RUNNERS:
        return bool(_operands(tokens[1:]))

    if name in _BUILD_RUNNERS or name == "go":
        return _builds(name, tokens)

    if name == "git":
        return _git_runs_a_command(tokens)

    if name in _POWERSHELL_SHELLS:
        return _powershell_runs_script(tokens)

    if name in _POSIX_SHELLS:
        return _nested_shell_code(name, tokens) is None and not _reads_program_from_stdin(name, tokens)

    return False


# Programs the branches of _runs_a_script read by their own rule.
_RULE_D_PROGRAMS = (
    {"python", "git", "go", "call"}
    | _JS_TOOLS
    | _PERLISH_SCRIPT_TOOLS
    | _PACKAGE_RUNNERS
    | _BUILD_RUNNERS
    | _POWERSHELL_SHELLS
    | _POSIX_SHELLS
    | _OTHER_SHELLS
    | {"tclsh"}
    | _CMD_SHELLS
)


def _allowlist_roots() -> List[Path]:
    """The roots whose allowlist file the gate trusts: its working directory and its install root.

    Every wiring starts the gate in the project root, and Rule A keeps the
    main thread from writing there, which is what makes the file trusted.
    The payload's cwd is left out, because Codex fills it from the workdir
    the main thread picks per call, so it can name a folder outside the
    project that the main thread wrote a file into a moment earlier.
    """
    return _resolved_roots((Path.cwd(), _script_root()))


# Rule F. A program waits for typed input when it reads its program from the
# terminal: a shell, an interpreter or a REPL started with nothing to run, or
# an editor. Codex's write_stdin then types into it without a PreToolUse event
# (codex-rs/core/src/tools/handlers/unified_exec/write_stdin.rs returns None
# from pre_tool_use_payload), so whatever is typed there is never read.
class _Waiting(NamedTuple):
    """How Rule F reads one program's arguments.

    `inline` flags hand it code, which the other rules read or, for a
    language they cannot read, refuse as unplaceable, so it no longer
    waits. `stays` flags keep it waiting after that code or a script. `runs`
    flags hand it a script or a module, which is Rule D's. `values` take the
    next word as their value, so that word is not a script. `info` flags
    print something and exit. `always` marks a program that waits whatever it
    is handed, and `reads_feed` one that takes its commands from a pipe or a
    heredoc instead, as a line editor does.
    """

    inline: FrozenSet[str] = frozenset()
    stays: FrozenSet[str] = frozenset()
    runs: FrozenSet[str] = frozenset()
    values: FrozenSet[str] = frozenset()
    info: FrozenSet[str] = frozenset()
    always: bool = False
    reads_feed: bool = True


_INFO_FLAGS = frozenset({"--version", "--help"})
_OTHER_SHELL = _Waiting(
    inline=frozenset({"-c", "--command", "--commands"}),
    stays=frozenset({"-C", "--init-command"}),
    values=frozenset({"-C", "--init-command"}),
)
_PYTHON_WAITING = _Waiting(
    inline=frozenset({"-c"}), stays=frozenset({"-i"}), runs=frozenset({"-m"}),
    values=frozenset(_PYTHON_VALUE_FLAGS), info=frozenset({"-V", "-VV", "-h"}),
)
_REPL_ONLY = _Waiting(always=True, info=frozenset({"-v", "-h", "-version", "--numeric-version"}))
_SCREEN_EDITOR = _Waiting(always=True, reads_feed=False, info=frozenset({"-h", "-V"}))
_LINE_EDITOR = _Waiting(always=True, info=frozenset({"-h", "-V"}))
# A pager, a terminal multiplexer and the rest below read the keyboard from
# the terminal whatever they are handed. tmux is held with every subcommand,
# because send-keys types into a session and attach hands one over.
_PAGER = _Waiting(always=True, reads_feed=False, info=frozenset({"-V", "-?"}))
_ALWAYS_WAITING = _Waiting(always=True, reads_feed=False, info=frozenset({"-V", "-v", "-h"}))

# The programs Rule F knows by the name _canonical_program gives them. deno
# waits with no subcommand, read apart from this table, and its repl, like
# `bun repl`, is a subcommand Rule D already denies. The POSIX shells,
# PowerShell and cmd are read by the helpers Rule D already uses.
_WAITING_PROGRAMS: Dict[str, _Waiting] = {
    **{shell: _OTHER_SHELL for shell in _OTHER_SHELLS},
    "python": _PYTHON_WAITING,
    "node": _Waiting(
        inline=frozenset(_JS_INLINE_FLAGS), stays=frozenset({"-i", "--interactive"}), runs=frozenset(_JS_SCRIPT_FLAGS),
        values=frozenset(_JS_OPTION_VALUES | _JS_INLINE_FLAGS), info=frozenset({"-v", "-h"}),
    ),
    "perl": _Waiting(
        inline=frozenset({"-e", "-E"}),
        stays=frozenset({"-d"}),
        values=frozenset({"-e", "-E", "-I"}),
        info=frozenset({"-v", "-V", "-h"}),
    ),
    "ruby": _Waiting(
        inline=frozenset({"-e"}),
        values=frozenset({"-e", "-I", "-r", "-C"}),
        info=frozenset({"-v", "-h"}),
    ),
    "php": _Waiting(
        inline=frozenset({"-r", "-B", "-R", "-E"}),
        stays=frozenset({"-a"}),
        runs=frozenset({"-f", "-F", "-S"}),
        values=frozenset({"-r", "-B", "-R", "-E", "-f", "-F", "-S", "-c", "-d", "-z", "-t"}),
        info=frozenset({"-v", "-h", "-i", "-m"}),
    ),
    **{
        lua: _Waiting(
            inline=frozenset({"-e"}),
            stays=frozenset({"-i"}),
            values=frozenset({"-e", "-l"}),
            info=frozenset({"-v"}),
        )
        for lua in ("lua", "luajit")
    },
    "r": _Waiting(
        inline=frozenset({"-e"}),
        runs=frozenset({"-f", "--file"}),
        values=frozenset({"-e", "-f", "-d", "-g"}),
        info=frozenset({"-h"}),
    ),
    "julia": _Waiting(
        inline=frozenset({"-e", "-E", "--eval", "--print"}),
        stays=frozenset({"-i"}),
        values=frozenset({
            "-e", "-E", "--eval", "--print", "-t", "-p", "-J", "-L", "-C", "-O", "-g", "--threads", "--procs",
            "--sysimage", "--load",
        }),
        info=frozenset({"-v", "-h"}),
    ),
    "tclsh": _Waiting(),
    **{repl: _REPL_ONLY for repl in ("irb", "pry", "bpython", "ptpython", "ghci", "jshell")},
    **{
        editor: _SCREEN_EDITOR
        for editor in ("vi", "vim", "nvim", "view", "vimdiff", "nano", "pico", "emacs", "mg", "micro")
    },
    **{editor: _LINE_EDITOR for editor in ("ed", "red", "ex")},
    **{pager: _PAGER for pager in ("less", "more", "most")},
    "tmux": _Waiting(always=True, reads_feed=False, info=frozenset({"-V"})),
    "screen": _Waiting(always=True, reads_feed=False, info=frozenset({"-v"})),
    **{program: _ALWAYS_WAITING for program in ("expect", "newgrp", "pdb", "pdb3")},
}


class _Console(NamedTuple):
    """A program that waits unless an option or an operand hands it its work.

    `done` options hand it the work and it exits after, `stays` options keep
    it waiting even then, `values` take the next word, and `info` options
    print something and exit. An operand from index `command_operand` on is
    a command it runs and exits after, and an operand ending in one of
    `script_suffixes` a script. Options are read wherever they sit, the way
    getopt permutes them, bundled after one dash unless `clusters` is False,
    and `reads_feed` marks a program that takes its work from a pipe instead.
    """

    done: FrozenSet[str] = frozenset()
    stays: FrozenSet[str] = frozenset()
    values: FrozenSet[str] = frozenset()
    info: FrozenSet[str] = frozenset()
    command_operand: int = -1
    script_suffixes: Tuple[str, ...] = ()
    clusters: bool = True
    reads_feed: bool = True


_SQLITE_OPTIONS = frozenset(_SQLITE_VALUE_FLAGS | {"-" + flag for flag in _SQLITE_VALUE_FLAGS})
_MYSQL = _Console(
    done=frozenset({"-e", "--execute"}),
    values=frozenset({
        "-e", "--execute", "-u", "--user", "-h", "--host", "-P", "--port", "-D", "--database", "-S", "--socket",
        "--default-character-set", "--defaults-file", "--defaults-extra-file", "--login-path", "--protocol",
        "--init-command", "--ssl-ca", "--ssl-cert", "--ssl-key",
    }),
    info=frozenset({"-V", "-?", "-I"}),
)
# Database shells and debuggers. sqlite3 runs its second operand as SQL,
# redis-cli runs its first as a command, and gdb and lldb exit after their
# commands only in batch mode.
_CONSOLES: Dict[str, _Console] = {
    "sqlite3": _Console(
        done=frozenset({"-A", "--A"}), stays=frozenset({"-interactive", "--interactive"}), values=_SQLITE_OPTIONS,
        info=frozenset({"-version", "-help"}), command_operand=1, clusters=False,
    ),
    "psql": _Console(
        done=frozenset({"-c", "--command", "-f", "--file", "-l", "--list"}),
        values=frozenset({
            "-c", "--command", "-d", "--dbname", "-f", "--file", "-h", "--host", "-L", "--log-file", "-o", "--output",
            "-p", "--port", "-P", "--pset", "-T", "--table-attr", "-U", "--username", "-v", "--set", "--variable",
            "-F", "--field-separator", "-R", "--record-separator",
        }),
        info=frozenset({"-V", "-?"}),
    ),
    "mysql": _MYSQL,
    "mariadb": _MYSQL,
    "mongosh": _Console(
        done=frozenset({"--eval", "-f", "--file"}), stays=frozenset({"--shell"}),
        values=frozenset({
            "--eval", "-f", "--file", "--host", "--port", "-u", "--username", "-p", "--password",
            "--authenticationDatabase", "--authenticationMechanism", "--apiVersion", "--tlsCAFile",
            "--tlsCertificateKeyFile",
        }),
        info=frozenset({"-h"}), script_suffixes=(".js", ".mjs", ".cjs", ".mongodb"),
    ),
    "redis-cli": _Console(
        done=frozenset({
            "--eval", "--cluster", "--scan", "--bigkeys", "--memkeys", "--keystats", "--hotkeys", "--stat",
            "--latency", "--latency-history", "--latency-dist", "--lru-test", "--rdb", "--functions-rdb", "--pipe",
            "--intrinsic-latency", "--replica",
        }),
        stays=frozenset({"--ldb", "--ldb-sync-mode"}),
        values=frozenset({
            "-h", "-p", "-s", "-a", "-u", "-r", "-i", "-n", "-d", "-D", "-t", "-X", "--user", "--pass", "--sni",
            "--cacert", "--cacertdir", "--tls-ciphers", "--tls-ciphersuites", "--cert", "--key", "--pipe-timeout",
            "--memkeys-samples", "--keystats-samples", "--pattern", "--count", "--quoted-pattern",
            "--intrinsic-latency", "--eval", "--rdb", "--functions-rdb", "--lru-test", "--cluster",
        }),
        info=frozenset({"-v"}), command_operand=0, clusters=False,
    ),
    "gdb": _Console(
        done=frozenset({"-batch", "--batch", "-batch-silent", "--batch-silent", "--configuration"}),
        values=frozenset({
            "-ex", "--ex", "--eval-command", "-iex", "--init-eval-command", "-x", "--command", "-ix", "--init-command",
            "-p", "--pid", "-c", "--core", "-cd", "--cd", "-d", "--directory", "-s", "--symbols", "-e", "--exec",
            "-se", "--tty", "-b", "-l", "-D", "--data-directory",
        }),
        info=frozenset({"-v", "-h"}), clusters=False,
    ),
    "lldb": _Console(
        done=frozenset({"-b", "--batch"}),
        values=frozenset({
            "-o", "--one-line", "-O", "--one-line-before-file", "-s", "--source", "-S", "--source-before-file",
            "-k", "--one-line-on-crash", "-K", "--source-on-crash", "-p", "--attach-pid", "-n", "--attach-name",
            "-c", "--core", "-a", "--arch", "-f", "--file", "-l", "--script-language",
        }),
        info=frozenset({"-v", "-h"}), clusters=False,
    ),
    # script starts $SHELL on a terminal unless -c, or a second operand on
    # BSD, hands it a command. Piped input goes to that shell unread.
    "script": _Console(
        done=frozenset({"-c", "--command"}), values=frozenset(_SCRIPT_VALUE_FLAGS | {"-o", "--output-limit"}),
        info=frozenset({"-V", "-h"}), command_operand=1, reads_feed=False,
    ),
    # su, and runuser without -u, start the target user's shell unless -c
    # hands them a command.
    **{
        program: _Console(
            done=frozenset({"-c", "--command", "--session-command"}),
            values=frozenset({
                "-c", "--command", "--session-command", "-s", "--shell", "-g", "--group", "-G", "--supp-group", "-w",
                "--whitelist-environment",
            }),
            info=frozenset({"-h", "-V"}),
        )
        for program in ("su", "runuser")
    },
}

# Consoles that start a shell, for which a file on standard input is a script.
_SHELL_CONSOLES = frozenset({"su", "runuser", "script"})

# socat hands its terminal to a program through these address types.
_SOCAT_PROGRAM_ADDRESSES = frozenset({"exec", "system", "pty", "shell"})
_SOCAT_VALUE_FLAGS = frozenset({"-lf", "-lp", "-t", "-T", "-b", "-L", "-W", "-r", "-R"})
_SOCAT_INFO_FLAGS = frozenset({"-V", "-h", "-hh", "-hhh", "-?", "-??", "-???"})

# git subcommands whose options open an editor or a prompt on the terminal,
# with the options of theirs that take a value. A commit opens the editor
# unless its message comes from one of _GIT_COMMIT_MESSAGES.
_GIT_PROMPTS: Dict[str, FrozenSet[str]] = {
    "add": frozenset({"-p", "--patch", "-i", "--interactive", "-e", "--edit"}),
    "checkout": frozenset({"-p", "--patch"}),
    "restore": frozenset({"-p", "--patch"}),
    "reset": frozenset({"-p", "--patch"}),
    "stash": frozenset({"-p", "--patch"}),
    "clean": frozenset({"-i", "--interactive"}),
    "commit": frozenset({"-p", "--patch", "--interactive", "-e", "--edit", "-c", "--reedit-message"}),
    "rebase": frozenset({"-i", "--interactive", "--edit-todo"}),
    "config": frozenset({"-e", "--edit"}),
}
_GIT_PROMPT_VALUES: Dict[str, FrozenSet[str]] = {
    "add": frozenset({"--chmod", "--pathspec-from-file"}),
    "checkout": frozenset({"-b", "-B", "--orphan", "--conflict", "--pathspec-from-file"}),
    "restore": frozenset({"-s", "--source", "--conflict", "--pathspec-from-file"}),
    "reset": frozenset({"--pathspec-from-file"}),
    "stash": frozenset({"-m", "--message", "--pathspec-from-file"}),
    "clean": frozenset({"-e", "--exclude"}),
    "commit": frozenset({
        "-m", "--message", "-F", "--file", "-C", "--reuse-message", "-c", "--reedit-message", "-t", "--template",
        "--author", "--date", "--fixup", "--squash", "--cleanup", "--pathspec-from-file", "--trailer",
    }),
    "rebase": frozenset({
        "-x", "--exec", "-s", "--strategy", "-X", "--strategy-option", "-C", "--onto", "--empty", "--whitespace",
    }),
    "config": frozenset({"-f", "--file", "--blob", "--type", "--default", "--comment"}),
}
_GIT_STASH_PUSHES = frozenset({"push", "save"})
_GIT_COMMIT_MESSAGES = frozenset({
    "-m", "--message", "-F", "--file", "-C", "--reuse-message", "--no-edit", "--fixup", "--dry-run",
})
# A --fixup value that opens the editor on the commit message.
_GIT_EDITING_FIXUPS = ("amend:", "reword:")
# git notes add, append and edit open the editor unless a message comes with
# them, and -c or -e opens it on that message.
_GIT_NOTES_EDITORS = frozenset({"add", "append", "edit"})
_GIT_NOTES_VALUES = frozenset({"-m", "--message", "-F", "--file", "-C", "--reuse-message", "-c", "--reedit-message"})
_GIT_NOTES_MESSAGES = frozenset({"-m", "--message", "-F", "--file", "-C", "--reuse-message"})
_GIT_NOTES_PROMPTS = frozenset({"-c", "--reedit-message", "-e", "--edit"})

# sudo and doas start a shell of their own with -s or -i and no command, and
# pkexec with no program at all: "If PROGRAM is not specified, the default
# shell will be run" (pkexec(1)).
_SHELL_STARTING_WRAPPERS = frozenset({"sudo", "doas"})
_SHELL_STARTING_FLAGS = frozenset({"s", "i"})
_SHELL_STARTING_LONG_FLAGS = frozenset({"--shell", "--login"})
_BARE_SHELL_WRAPPERS = frozenset({"pkexec", "fakeroot", "firejail"})


def _program_flags(tokens: List[str], values: AbstractSet[str], known: AbstractSet[str] = frozenset()) -> Set[str]:
    """Every flag before the first operand, its value words skipped.

    `known` names the flags the caller checks for, so a long prefix reads
    as one of them or as a value option only when it is unambiguous among
    all of them.
    """
    spec = _OptionSpec(values=frozenset(values), long_flags=frozenset(known))

    return _read_options(tokens[1:], spec, permute=False).names


def _option_scan(
    words: List[str], values: AbstractSet[str], clusters: bool = True, known: AbstractSet[str] = frozenset()
) -> Tuple[Set[str], List[str]]:
    """Every option name and every operand, options read wherever they sit until `--`, value words skipped.

    `known` is as for _program_flags.
    """
    read = _read_options(words, _OptionSpec(values=frozenset(values), long_flags=frozenset(known)), clusters=clusters)

    return read.names, read.operands


def _names_one_of(names: AbstractSet[str], options: AbstractSet[str]) -> bool:
    """True when a name is one of the options or an abbreviation of a long one, as git accepts."""
    return any(
        name in options or (name.startswith("--") and len(name) > 2 and any(option.startswith(name) for option in options if option.startswith("--")))
        for name in names
    )


def _console_waits(console: _Console, tokens: List[str], fed: bool) -> bool:
    known = console.done | console.stays
    names, operands = _option_scan(tokens[1:], console.values, console.clusters, known)

    if names & console.stays:
        return True

    if names & (console.info | _INFO_FLAGS) or (fed and console.reads_feed) or _names_one_of(names, console.done):
        return False

    if 0 <= console.command_operand < len(operands):
        return False

    return not (console.script_suffixes and any(operand.lower().endswith(console.script_suffixes) for operand in operands))


def _socat_waits(tokens: List[str], _fed: bool = False) -> bool:
    """socat hands the terminal to a program through an EXEC, SYSTEM, SHELL or PTY address, whatever is piped in."""
    names, operands = _option_scan(tokens[1:], _SOCAT_VALUE_FLAGS, clusters=False)

    if names & _SOCAT_INFO_FLAGS:
        return False

    return any(re.split(r"[:,]", operand, maxsplit=1)[0].lower() in _SOCAT_PROGRAM_ADDRESSES for operand in operands)


def _git_waits(tokens: List[str], _fed: bool = False) -> bool:
    """git opens an editor or a prompt: a commit with no message, rebase -i, add -p and their kin, whatever is piped in."""
    index = _git_subcommand_index(tokens)
    subcommand = tokens[index] if index < len(tokens) else ""
    words = tokens[index + 1 :]

    if subcommand == "notes":
        return _git_notes_waits(words)

    prompts = _GIT_PROMPTS.get(subcommand)

    if prompts is None:
        return False

    # git stash takes -p only as push or save, which a bare `git stash -p`
    # means too. show and list hand -p to the diff they print.
    if subcommand == "stash" and words and not words[0].startswith("-"):
        if words[0] not in _GIT_STASH_PUSHES:
            return False

        words = words[1:]
    known = prompts | (_GIT_COMMIT_MESSAGES if subcommand == "commit" else frozenset())
    names, _operands = _option_scan(words, _GIT_PROMPT_VALUES.get(subcommand, frozenset()), known=known)

    if _names_one_of(names, prompts):
        return True

    if subcommand != "commit":
        return False

    return _fixup_edits(words) or not _names_one_of(names, _GIT_COMMIT_MESSAGES)


def _fixup_edits(words: List[str]) -> bool:
    """True when git commit --fixup, or an abbreviation of it, takes amend: or reword:, attached or as the next word."""
    for index, word in enumerate(words):
        if word == "--":
            break

        name, equals, value = word.partition("=")

        if len(name) < 5 or not "--fixup".startswith(name):
            continue

        if not equals:
            value = words[index + 1] if index + 1 < len(words) else ""

        if value.startswith(_GIT_EDITING_FIXUPS):
            return True

    return False


def _git_notes_waits(words: List[str]) -> bool:
    """git notes add, append and edit open the editor unless -m, -F or -C hands them the note."""
    index = 0

    while index < len(words) and words[index].startswith("-"):
        index += 2 if words[index] == "--ref" else 1

    if index >= len(words) or words[index] not in _GIT_NOTES_EDITORS:
        return False

    names, _operands = _option_scan(words[index + 1 :], _GIT_NOTES_VALUES, known=_GIT_NOTES_PROMPTS | _GIT_NOTES_MESSAGES)

    return _names_one_of(names, _GIT_NOTES_PROMPTS) or not _names_one_of(names, _GIT_NOTES_MESSAGES)


def _posix_shell_waits(name: str, tokens: List[str], fed: bool) -> bool:
    """A POSIX shell waits with no inline code, no script and nothing piped in."""
    # bash reads a long option only before its first operand or `--`, and
    # refuses one after a short option, so a later --version is an argument
    # of the script it reads.
    if _INFO_FLAGS & _program_flags(tokens, _POSIX_SHELL_VALUE_FLAGS):
        return False

    return not fed and _nested_shell_code(name, tokens) is None and _reads_program_from_stdin(name, tokens)


def _powershell_waits(tokens: List[str], fed: bool) -> bool:
    """pwsh waits with -NoExit, or reading the terminal with no script or command."""
    lowered = [token.lower() for token in tokens[1:]]

    if any(_is_prefix_of(flag, "-noexit") or flag == "-noe" for flag in lowered):
        return True

    if any(
        flag in ("-v", "-h", "-?", "/?") or _is_prefix_of(flag, "-version") or _is_prefix_of(flag, "-help")
        for flag in lowered
    ):
        return False

    return not fed and _powershell_reads_stdin(tokens[1:])


def _cmd_waits(tokens: List[str], fed: bool) -> bool:
    """cmd waits with /k, or with no /c or /r and nothing piped in."""
    # cmd reads no switch past the first /c, /k or /r, so a later /k is part
    # of the command it runs.
    first = next((token[:2].lower() for token in tokens[1:] if token[:2].lower() in _CMD_CODE_FLAGS | {"/?"}), "")

    return first == "/k" or (not fed and not first)


def _deno_waits(tokens: List[str], fed: bool) -> bool:
    """deno waits with no subcommand, read apart from the table because it takes no script flag."""
    return not fed and not _operands(tokens[1:]) and not (_INFO_FLAGS | {"-v", "-V", "-h"}) & set(tokens[1:])


def _program_waits(spec: _Waiting, tokens: List[str], fed: bool) -> bool:
    """A program from _WAITING_PROGRAMS waits as its spec says."""
    flags = _program_flags(tokens, spec.values, spec.stays | spec.inline | spec.runs)

    if flags & spec.stays:
        return True

    if flags & (spec.info | _INFO_FLAGS):
        return False

    if spec.always:
        return not (fed and spec.reads_feed)

    if fed or flags & (spec.inline | spec.runs):
        return False

    operands = _operands(tokens[1:], spec.values)

    return not operands or operands[0] == "-"


# Programs whose waiting is read by a function of their own, by name.
_FAMILY_WAITS: Dict[str, Callable[[List[str], bool], bool]] = {
    "deno": _deno_waits,
    "git": _git_waits,
    "socat": _socat_waits,
}


def _waits_for_typed_input(name: str, tokens: List[str], fed: bool, reads_file: bool = False) -> bool:
    """True when a command, wrappers already peeled, starts a program that waits for typed input (Rule F).

    A database shell or a debugger whose standard input a `< file` redirect
    points at a file reads its work from there. A shell or an interpreter fed
    a file runs a script the gate cannot read, and su, runuser and script
    start a shell, so a file redirect leaves those held.
    """
    if name in _POSIX_SHELLS:
        return _posix_shell_waits(name, tokens, fed)

    if name in _POWERSHELL_SHELLS:
        return _powershell_waits(tokens, fed)

    if name in _CMD_SHELLS:
        return _cmd_waits(tokens, fed)

    if name in _FAMILY_WAITS:
        return _FAMILY_WAITS[name](tokens, fed)

    if name in _CONSOLES:
        return _console_waits(_CONSOLES[name], tokens, fed or (reads_file and name not in _SHELL_CONSOLES))

    spec = _WAITING_PROGRAMS.get(name)

    return spec is not None and _program_waits(spec, tokens, fed)


def _starts_a_shell_of_its_own(tokens: List[str]) -> bool:
    """sudo -s, sudo -i, the doas forms and a bare pkexec, which start a shell when they wrap no command.

    Called only once the wrappers are peeled to nothing, so every word is a
    wrapper, one of its flags or a value. A `command -v` in front describes
    the name and starts nothing, and so does a version or help flag.
    """
    last = ""
    after_starter = False
    starts = False

    for token in tokens:
        if not token.startswith("-"):
            last = _basename(token)
            after_starter = after_starter or last in _SHELL_STARTING_WRAPPERS
            starts = starts or last in _BARE_SHELL_WRAPPERS
            continue

        short = not token.startswith("--")

        if _only_describes(last, token) or token in _INFO_FLAGS:
            return False

        if after_starter and (token in _SHELL_STARTING_LONG_FLAGS or (short and _SHELL_STARTING_FLAGS & set(token[1:]))):
            starts = True

    return starts


def _project_allowlist() -> List[List[str]]:
    """Every entry of each trusted root's own allowlist file, as words."""
    entries: List[List[str]] = []

    for root in _allowlist_roots():
        try:
            text = (root / ALLOWLIST_FILE).read_text(encoding="utf-8")
        except (OSError, ValueError):
            continue

        entries += [line.split() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]

    return entries


def _names_the_same_file(actual: str, expected: str) -> bool:
    """True when a command word and an allowlisted path name one file from every folder the command can stand in."""
    bases = _current_bases()
    written = _as_path(actual)

    try:
        wanted = {_resolve(root / _native_path(expected)) for root in _allowlist_roots()}

        return bool(bases) and all(_resolve(written if written.is_absolute() else base / written) in wanted for base in bases)
    except (OSError, ValueError, RuntimeError):
        return False


def _names_a_path(word: str) -> bool:
    return "/" in word or "\\" in word


def _same_program(actual: str, expected: str) -> bool:
    """True when a command's first word runs the program an allowlist entry names.

    An entry naming a path matches only the file it names. An entry naming a
    program matches only a word that names no path, so `./tools/python` is
    never the `python` an entry means.
    """
    if _names_a_path(expected):
        return _names_the_same_file(actual, expected)

    return not _names_a_path(actual) and _canonical_program(actual) == _canonical_program(expected)


def _matches_entry(tokens: List[str], entry: List[str]) -> bool:
    open_ended = bool(entry) and entry[-1] == ANY_ARGUMENTS
    words = entry[:-1] if open_ended else entry

    if not words or not _same_program(tokens[0], words[0]):
        return False

    arguments, expected = tokens[1:], words[1:]

    if len(arguments) < len(expected) or (not open_ended and len(arguments) != len(expected)):
        return False

    return all(
        _names_the_same_file(actual, wanted) if "/" in wanted else actual == wanted
        for actual, wanted in zip(arguments, expected)
    )


def _option_width(token: str, following: List[str], check: AllowedCheck) -> int:
    """How many words an option of a built-in check takes up, or 0 when the check does not allow it."""
    name = token.split("=", 1)[0]

    if token in check.switches or (name in check.valued and "=" in token and name.startswith("--")):
        return 1

    if token in check.valued:
        return 2 if following else 0

    if token.startswith(("--", "+")):
        return 0

    if token[:2] in check.valued:
        return 1

    return 1 if all("-" + letter in check.switches for letter in token[1:]) else 0


def _placed_inside(target: str) -> bool:
    """True only when target names a path that resolves inside a trusted root from every base.

    The trusted roots are _allowlist_roots(), never the payload cwd, which
    Codex fills from the workdir the main thread chose.
    """
    if not target or _has_glob(target) or _has_expansion(target) or _is_unplaceable_windows_path(target):
        return False

    path = _as_path(target)
    roots = _allowlist_roots()
    bases = _current_bases()

    for base in bases:
        try:
            resolved = _resolve(path if path.is_absolute() else base / path)
        except (OSError, ValueError, RuntimeError):
            return False

        if not any(_is_within(resolved, root) for root in roots):
            return False

    return True


def _passes_check(tokens: List[str], check: AllowedCheck) -> bool:
    """True when a command is this built-in check with only the options it allows."""
    count = len(check.words)

    if len(tokens) < count or not _same_program(tokens[0], check.words[0]) or tokens[1:count] != list(check.words[1:]):
        return False

    operands: List[str] = []
    index = count

    while index < len(tokens):
        token = tokens[index]

        if token == "--":
            operands += tokens[index + 1 :]
            break

        if token.startswith(("-", "+")) and len(token) > 1:
            width = _option_width(token, tokens[index + 1 : index + 2], check)

            if not width:
                return False

            index += width
            continue

        operands.append(token)
        index += 1

    if operands and not check.operands:
        return False

    return not check.inside or all(_placed_inside(operand.split("::", 1)[0]) for operand in operands)


def _runs_inside_trusted_roots() -> bool:
    """True when the command changes no directory and every folder it can start in is inside a trusted root.

    An allowlist entry vouches for the project's own files. Run from any
    other folder, pytest loads that folder's conftest.py and make its
    Makefile, so the entry says nothing there, and after a directory change
    the gate no longer knows which folder that is.
    """
    if _CHANGES_DIRECTORY:
        return False

    bases = _current_bases()
    trusted = _allowlist_roots()

    return bool(bases) and all(any(_is_within(base, root) for root in trusted) for base in bases)


def _allowlisted(tokens: List[str]) -> bool:
    if not _runs_inside_trusted_roots():
        return False

    if any(_passes_check(tokens, check) for check in MAIN_THREAD_ALLOWLIST):
        return True

    return any(_matches_entry(tokens, entry) for entry in _project_allowlist())


def _segment_targets(
    tokens: List[str],
    depth: int,
    dialect: str = _POSIX,
    feed: Callable[[], Optional[str]] = _no_input,
    reads_file: bool = False,
) -> List[str]:
    """What one command writes, or the Rule D or Rule F marker when it runs a script or waits for typed input.

    Args:
        feed: what the command reads on standard input, when the gate can tell.
        reads_file: True when a `< file` redirect points standard input at a file.
    """
    if depth > _MAX_NESTING:
        return [_UNPLACEABLE_SHELL_TARGET]

    if _may_change_directory(tokens, dialect):
        _note_directory_change()

    stripped = _strip_wrappers(tokens, dialect)

    if stripped is None:
        return [_UNPLACEABLE_SHELL_TARGET]

    # A program's own chdir, such as env --chdir, and a program name the
    # shell computes, which may be cd, both count as a directory change.
    program = stripped.argv[1:2] if stripped.argv[:1] in (["&"], ["."]) else stripped.argv[:1]

    if stripped.directories or any(_is_computed_name(word) for word in program):
        _note_directory_change()

    # xargs with nothing piped in and no file of its own reads names from the
    # terminal, which Codex's write_stdin types into. A `< file` redirect is
    # not counted, so `xargs rm < list.txt` is held too.
    if stripped.xargs and not stripped.xargs_settled and feed() is None:
        return [_WAITING_RUN + _rejoined(tokens)]

    if not stripped.argv and _starts_a_shell_of_its_own(tokens) and feed() is None:
        return [_WAITING_RUN + _rejoined(tokens)]

    # A file a wrapper writes itself, such as time -o.
    writes = _sourced(list(stripped.writes), dialect != _POSIX)

    return writes + _stripped_targets(stripped, depth, dialect, feed, reads_file)


def _stripped_targets(
    stripped: _Stripped, depth: int, dialect: str, feed: Callable[[], Optional[str]], reads_file: bool = False
) -> List[str]:
    rest = stripped.argv

    if not rest or not _split_array(rest[0]):
        return []

    powershell = dialect != _POSIX
    name = _program_name(_split_array(rest[0])[0])
    handler, binds = _handler_for(name, dialect)

    if _sets_unplaceable_environment(rest, dialect):
        return [_UNPLACEABLE_ENVIRONMENT_TARGET]

    if _writes_a_guarded_registry_key(rest, dialect):
        return [_UNPLACEABLE_REGISTRY_TARGET]

    if not binds:
        rest = _split_arrays(rest)

    if stripped.xargs:
        rest = _xargs_arguments(rest, stripped.replace, feed())
        feed = _no_input
        reads_file = False

    # What xargs leaves can be no command at all, and a crash here would
    # reach main()'s catch-all, which allows the whole call.
    program = _split_array(rest[0]) if rest else []

    if not program:
        return []

    if stripped.xargs:
        # xargs may have put its words in the program's place, and words it
        # read from a source the gate cannot see leave any code unread.
        name = _program_name(program[0])
        handler, binds = _handler_for(name, dialect)

        if _runs_unread_words(name, rest):
            return [_UNPLACEABLE_SHELL_TARGET]

    if _runs_a_script(rest, dialect) and not _allowlisted(rest):
        return [_SCRIPT_RUN + _rejoined(rest)]

    if _waits_for_typed_input(_canonical_program(program[0]), rest, feed() is not None, reads_file):
        return [_WAITING_RUN + _rejoined(rest)]

    runner = _code_runner_targets(name, rest, depth, dialect, feed)

    if runner is not None:
        return runner

    if name == "find":
        return _find_targets(rest, depth, dialect)

    targets: List[str] = []

    if name in _INPLACE_TOOLS:
        targets += _inplace_targets(name, rest, powershell)

    if name in _INLINE_CODE_TOOLS:
        targets += _inline_code_targets(rest, powershell)

    if handler is not None:
        targets += handler(rest, powershell)

    if dialect == _POWERSHELL and binds:
        targets += _ps_piped_targets(name, rest, feed, powershell)

    if dialect == _POWERSHELL and _PS_ALIASES.get(name, name) == "start-process":
        targets += _started_process_targets(rest, depth)

    if dialect != _POWERSHELL and name == "start":
        targets += _cmd_start_targets(rest, depth)

    targets += _rewriter_targets(name, rest, powershell)
    targets += _script_program_targets(name, rest, powershell)

    return targets


_ON_WINDOWS = sys.platform == "win32"

# Git Bash and MSYS2 spell a Windows drive as a leading `/<letter>/`, and
# WSL as a leading `/mnt/<letter>/`, read that way only for code run by wsl.
_MSYS_DRIVE = re.compile(r"^/([A-Za-z])(?:/|$)")
_WSL_DRIVE = re.compile(r"^/mnt/([A-Za-z])(?:/|$)")

# How many wsl commands the gate is inside while it reads their code.
_WSL_DEPTH = 0

# Windows spellings of a local path that a plain comparison misses: the
# extended-length and device prefixes \\?\ and \\.\ in front of a drive, the
# NT object prefix \??\, their UNC forms such as \\?\UNC\host\share, and an
# administrative share such as \\localhost\C$ on this machine. Each is read
# as the drive path it names.
_WINDOWS_DEVICE_DRIVE = re.compile(r"^(?:[\\/]{2}[?.]|\\\?\?)[\\/](?=[A-Za-z]:)")
_WINDOWS_DEVICE_UNC = re.compile(r"^(?:[\\/]{2}[?.]|\\\?\?)[\\/]UNC[\\/]", re.IGNORECASE)
_WINDOWS_ADMIN_SHARE = re.compile(r"^[\\/]{2}(?P<host>[^\\/]+)[\\/](?P<drive>[A-Za-z])\$(?P<rest>[\\/].*)?$", re.DOTALL)
# A volume named by its GUID or reached through the object manager's
# GLOBALROOT names a disk the gate has no mapping for.
_WINDOWS_VOLUME_PATH = re.compile(r"^(?:[\\/]{2}[?.]|\\\?\?)[\\/](?:Volume\{|GLOBALROOT[\\/])", re.IGNORECASE)
_LOOPBACK_HOSTS = {"localhost", "localhost.localdomain", "::1", "0:0:0:0:0:0:0:1", "."}
_IPV6_LITERAL_SUFFIX = ".ipv6-literal.net"


@functools.lru_cache(maxsize=None)
def _host_addresses(host: str) -> FrozenSet[str]:
    """Every address a host name or literal resolves to, or none when it does not resolve."""
    import socket

    try:
        found = socket.getaddrinfo(host, None)
    except (OSError, UnicodeError, ValueError):
        return frozenset()

    return frozenset(str(entry[4][0]).split("%", 1)[0] for entry in found)


@functools.lru_cache(maxsize=1)
def _machine_names() -> FrozenSet[str]:
    import socket

    names = {os.environ.get("COMPUTERNAME", ""), socket.gethostname()}

    return frozenset(name.lower() for name in names if name)


def _is_local_address(address: str) -> bool:
    import ipaddress

    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return False

    mapped = getattr(parsed, "ipv4_mapped", None)

    if mapped is not None:
        parsed = mapped

    return parsed.is_loopback or parsed.is_unspecified


def _is_this_machine(host: str) -> bool:
    """True when a UNC host names this machine by any spelling that resolves to it.

    That is a loopback or unspecified address in any form, IPv4-mapped IPv6
    included, the machine's own name with or without a domain or a trailing
    dot, and any name or address, a LAN address or an alias, that resolves to
    one of the addresses the machine's own name resolves to.
    """
    if host in _LOOPBACK_HOSTS:
        return True

    name = host.lower().rstrip(".").strip("[]")

    if name.endswith(_IPV6_LITERAL_SUFFIX):
        name = name[: -len(_IPV6_LITERAL_SUFFIX)].replace("-", ":").split("s", 1)[0]

    if name in _LOOPBACK_HOSTS or name.split(".", 1)[0] in _machine_names() or _is_local_address(name):
        return True

    addresses = _host_addresses(name)
    own = set().union(*(_host_addresses(machine) for machine in _machine_names()))

    return any(_is_local_address(address) or address in own for address in addresses)


def _local_windows_spelling(text: str) -> str:
    """A device, extended-length or loopback administrative-share path as the drive path it names."""
    unc = _WINDOWS_DEVICE_UNC.match(text)

    if unc:
        text = "\\\\" + text[unc.end() :]
    else:
        text = _WINDOWS_DEVICE_DRIVE.sub("", text, count=1)

    share = _WINDOWS_ADMIN_SHARE.match(text)

    if share and _is_this_machine(share.group("host")):
        return share.group("drive").upper() + ":" + (share.group("rest") or "\\")

    return text


# A path the boundary helpers cannot place: a loopback UNC share that is not
# an administrative drive share, such as \\localhost\share, names a folder
# only the share definition knows. An administrative drive share on any other
# host may still be this machine under a name the gate does not know, so it
# counts too. So does a volume GUID or GLOBALROOT path. The device namespaces
# \\.\ and \\?\ in front of a drive are not shares and stay out of this rule.
_WINDOWS_UNC_SHARE = re.compile(r"^[\\/]{2}(?P<host>[^\\/]+)[\\/][^\\/]+")
_DEVICE_NAMESPACE_HOSTS = {".", "?"}


def _is_unplaceable_windows_path(target: str) -> bool:
    if not _ON_WINDOWS:
        return False

    if _WINDOWS_VOLUME_PATH.match(target):
        return True

    spelled = _local_windows_spelling(target)

    if _WINDOWS_ADMIN_SHARE.match(spelled):
        return True

    share = _WINDOWS_UNC_SHARE.match(spelled)

    if share is None or share.group("host") in _DEVICE_NAMESPACE_HOSTS:
        return False

    return _is_this_machine(share.group("host"))


def _resolve(path: Path) -> Path:
    """path.resolve(), with a local Windows spelling the result lands on mapped back to its drive.

    A link or junction can resolve to an administrative share on this machine
    or to an extended-length drive path, which the text mapping in _native_path never saw, so the resolved form is mapped
    again and resolved again until it stops changing.
    """
    resolved = path.resolve(strict=False)

    if not _ON_WINDOWS:
        return resolved

    for _attempt in range(_MAX_NESTING):
        text = str(resolved)
        mapped = _local_windows_spelling(text)

        if mapped == text:
            break

        resolved = Path(mapped).resolve(strict=False)

    return resolved


def _native_path(text: str) -> Path:
    """The path a shell or payload string names, in this platform's terms.

    On Windows, a leading forward-slash MSYS drive such as `/c/Users` becomes
    `C:/Users`, because that is the directory Git Bash means by it. A
    backslash `\\c\\Users` stays drive-relative, because Windows resolves it
    against the current drive. POSIX keeps `/c` as the real directory it is
    there, and keeps a backslash as the literal filename character it is.
    """
    if not _ON_WINDOWS:
        return Path(text)

    text = _local_windows_spelling(text)

    if _WSL_DEPTH:
        text = _WSL_DRIVE.sub(lambda match: match.group(1).upper() + ":/", text, count=1)

    return Path(_MSYS_DRIVE.sub(lambda match: match.group(1).upper() + ":/", text, count=1))


def _as_path(target: str) -> Path:
    """The path a target names, with a leading `~` or `~user` expanded.

    Both shells expand the tilde before the command sees it, so without this a
    `rm -rf ~/.cache/x` read as a repository-relative `./~/.cache/x` and was
    denied. A tilde the shell leaves literal never reaches here as a leading
    `~`, because _lex prefixes a quoted one with `./`. A user the interpreter
    cannot look up leaves the path unexpanded, which resolves inside the
    repository and so denies.
    """
    path = _native_path(target)

    if not target.startswith("~"):
        return path

    try:
        return path.expanduser()
    except (RuntimeError, KeyError, OSError):
        return path


def _current_bases(roots: Optional[List[Path]] = None) -> Tuple[Path, ...]:
    """The folders a relative path resolves against: the call's own workdir, or every root when it names none.

    Args:
        roots: the roots the caller already holds, so they are not read twice.
    """
    if _START_BASES is not None:
        return _START_BASES

    return tuple(_roots() if roots is None else roots)


def _moved_away(path: Path) -> bool:
    """True for a relative path in a command that changes directory, which the gate no longer places."""
    return _CHANGES_DIRECTORY and not path.is_absolute()


def _note_directory_change() -> None:
    global _CHANGES_DIRECTORY
    _CHANGES_DIRECTORY = True


def _may_change_directory(tokens: List[str], dialect: str) -> bool:
    """True when a command's words name a directory change, leaving out the operands of a printer.

    A printer reached past its wrappers, and not run by xargs, only prints
    its operands, so only the words up to the printer itself are scanned.
    Printed text that becomes code is read where it does: piped into a
    shell, inside a substitution, or evaluated.
    """
    stripped = _strip_wrappers(tokens, dialect)

    if stripped is not None and stripped.argv and not stripped.xargs and _program_name(stripped.argv[0]) in _PRINTERS:
        operands = len(stripped.argv) - 1

        if operands and tokens[-operands:] == stripped.argv[1:]:
            return _names_a_directory_change(tokens[:-operands])

    return _names_a_directory_change(tokens)


def _names_a_directory_change(words: List[str]) -> bool:
    """True when any word holds a directory changer as a whole token, or a fragment that changes directory in code."""
    for word in words:
        lowered = word.lower()

        if any(fragment in lowered for fragment in _DIRECTORY_CHANGE_FRAGMENTS):
            return True

        tokens = _DIRECTORY_CHANGE_TOKEN_SPLIT_RE.split(lowered)

        if any(_program_name(token.rstrip(".\\")) in _DIRECTORY_CHANGERS for token in tokens if token):
            return True

    return False


def _command_targets(command: str, depth: int = 0, dialect: str = _POSIX) -> List[str]:
    """Every write target this command touches, as far as the text reveals it.

    Past _MAX_NESTING the gate stops reading, and a command it has not read
    is one it cannot place, which denies.
    """
    if depth > _MAX_NESTING:
        return [_UNPLACEABLE_SHELL_TARGET]

    powershell = dialect != _POSIX
    segments = _lex(command, dialect)
    targets = _dotnet_targets(command) if dialect == _POWERSHELL or _reaches_dotnet(command) else []

    for position, segment in enumerate(segments):
        if segment.control:
            continue

        targets += _sourced(list(segment.redirects), powershell)

        if not segment.argv:
            continue

        argv = list(segment.argv)

        # A directory change writes nothing itself. A statement opening with
        # a quoted string is a value PowerShell writes to its output, as in
        # [IO.File]::ReadAllText('a/b.py'), and runs nothing. The .NET scan
        # above reads the call itself. Every other segment has its words
        # scanned for a directory change in _segment_targets.
        if _program_name(argv[0]) in _DIRECTORY_CHANGERS or segment.expression:
            if _may_change_directory(argv, dialect):
                _note_directory_change()

            continue

        feed = functools.partial(_stdin_of, segments, position, dialect)
        targets += _segment_targets(argv, depth, dialect, feed, segment.reads_file)

    return targets


def _shell_targets(command: str, dialect: str = _POSIX, start: Optional[Tuple[Path, ...]] = None) -> List[str]:
    """Read one shell command, and read it again from the start once it is found to change directory.

    The first reading places each relative target before the gate knows a
    directory change comes later in the command, so a command that changes
    directory anywhere is read a second time with _CHANGES_DIRECTORY set
    from its first word.

    Args:
        start: the directories the shell starts in, or None for every root.
    """
    global _CHANGES_DIRECTORY, _START_BASES

    _CHANGES_DIRECTORY, _START_BASES = False, start

    try:
        targets = _command_targets(command, dialect=dialect)

        return _command_targets(command, dialect=dialect) if _CHANGES_DIRECTORY else targets
    finally:
        _CHANGES_DIRECTORY, _START_BASES = False, None


def _is_null_device(target: str, powershell: bool = False) -> bool:
    """True for the null device as the shell would name it.

    A POSIX file system keeps case and blanks, so only the exact spelling is
    the device there, and `/DEV/NULL` or ` /dev/null` is an ordinary file.
    PowerShell's Windows spellings are read without case but with their
    blanks, because ` nul` names an ordinary file in the working directory.
    """
    if target == _POSIX_NULL_DEVICE:
        return True

    if not powershell:
        return False

    normalized = target.lower()

    return normalized == _POSIX_NULL_DEVICE or normalized in _WINDOWS_NULL_DEVICE_TOKENS


# PowerShell drives and providers that hold no files: environment variables,
# functions, variables, aliases, certificates, the registry, WSMan. A path on
# one of them, such as `Env:PATH` or `Function:prompt`, is never a write of
# the repository, and a POSIX shell or cmd reads the same text as a filename.
_PS_NON_FILE_PATH_RE = re.compile(
    r"^(?:(?:env|function|variable|alias|cert|hklm|hkcu|wsman):"
    r"|(?:microsoft\.powershell\.\w+\\)?(?:environment|function|variable|alias|certificate|registry|wsman)::)",
    re.IGNORECASE,
)


def _names_no_file(target: str, powershell: bool = False) -> bool:
    """True for the null device and, in PowerShell, a path on a provider that holds no files."""
    if _is_null_device(target, powershell):
        return True

    return powershell and bool(_PS_NON_FILE_PATH_RE.match(target))


_GLOB_CHARACTERS = "*?["
_MAX_GLOBSTARS = 4


def _has_glob(target: str) -> bool:
    return any(char in target for char in _GLOB_CHARACTERS)


def _glob_parts(path: Path, base: Path) -> Tuple[str, ...]:
    """A glob pattern's components once made absolute, its literal lead resolved.

    Only the components before the first wildcard can be resolved on disk,
    so symlinks there are followed and the wildcard components are kept as
    they are, to be matched one component at a time.
    """
    absolute = Path(os.path.abspath(path if path.is_absolute() else base / path)).parts
    lead = next((index for index, part in enumerate(absolute) if _has_glob(part)), len(absolute))
    resolved = _resolve(Path(*absolute[:lead])).parts if lead else ()

    return tuple(resolved) + tuple(absolute[lead:])


def _part_matches(pattern: str, name: str, fold: bool = False) -> bool:
    if _ON_WINDOWS or fold:
        pattern, name = pattern.lower(), name.lower()

    return fnmatch.fnmatchcase(name, pattern)


def _glob_matches(pattern: Tuple[str, ...], parts: Tuple[str, ...], fold: bool = False) -> bool:
    """True when the pattern matches exactly these components, `**` spanning any number."""
    if not pattern:
        return not parts

    if pattern[0] == "**":
        return any(_glob_matches(pattern[1:], parts[skip:], fold) for skip in range(len(parts) + 1))

    return bool(parts) and _part_matches(pattern[0], parts[0], fold) and _glob_matches(pattern[1:], parts[1:], fold)


def _glob_reaches(pattern: Tuple[str, ...], root: Path, inside: bool) -> bool:
    """Whether a glob can name the root or a path below it, or, with inside
    False, the root or a directory above it.

    A pattern with more `**` components than the gate is willing to expand
    counts as reaching, which denies.
    """
    if pattern.count("**") > _MAX_GLOBSTARS:
        return True

    parts = root.parts
    fold = _folds_case(root)

    if inside:
        return any(_glob_matches(pattern[:cut], parts, fold) for cut in range(len(pattern) + 1))

    return any(_glob_matches(pattern, parts[:depth], fold) for depth in range(1, len(parts) + 1))


def _glob_reaches_a_root(target: str, inside: bool, writes: bool = False) -> bool:
    """_glob_reaches against every root, from every base, and for a write against every interpreter a hook may pick. Unresolvable is True."""
    path = _as_path(target)
    roots = _roots()
    bases = _current_bases(roots)

    for base in bases:
        try:
            pattern = _glob_parts(path, base)
        except (OSError, ValueError, RuntimeError):
            return True

        if any(_glob_reaches(pattern, root, inside) for root in roots) or _glob_reaches_protected(pattern):
            return True

        if writes and _glob_reaches_an_interpreter(pattern):
            return True

    return False


def _glob_reaches_protected(pattern: Tuple[str, ...]) -> bool:
    """Whether a glob can name a protected Claude Code location, on the claude format.

    A protected folder counts when the glob can name it, a path below it or a
    folder above it. A configuration directory counts when the glob can name
    it or a folder above it, and its settings files one by one: the ones on
    disk and the two Claude Code always reads.
    """
    if any(_glob_reaches(pattern, folder, True) or _glob_reaches(pattern, folder, False) for folder in _PROTECTED_FOLDERS):
        return True

    for directory in _PROTECTED_SETTINGS:
        if _glob_reaches(pattern, directory, False):
            return True

        if any(_glob_matches(pattern, directory.parts + (name,), _folds_case(directory)) for name in _settings_names(directory)):
            return True

    for directory in _PROTECTED_PROFILES:
        if _glob_reaches(pattern, directory, False):
            return True

        if any(_glob_matches(pattern, directory.parts + (name,), True) for name in _profile_names(directory)):
            return True

    return False


def _settings_names(directory: Path) -> Set[str]:
    """The settings file names of one configuration directory: those on disk and the two always read."""
    names = set(PROTECTED_SETTINGS_NAMES)

    try:
        names.update(entry.name for entry in directory.iterdir() if fnmatch.fnmatch(entry.name.lower(), PROTECTED_SETTINGS_GLOB))
    except (OSError, ValueError):
        pass

    return names


@functools.lru_cache(maxsize=None)
def _folds_case(root: Path) -> bool:
    """True when root sits on a case-insensitive POSIX file system, macOS or a WSL /mnt drive.

    Windows paths already compare without case. Elsewhere the root is looked
    up again with its case swapped, and finding the same directory means the
    file system ignores case, so every comparison against this root must too.
    """
    if _ON_WINDOWS:
        return False

    swapped = Path(str(root).swapcase())

    if swapped == root:
        return False

    try:
        return swapped.exists() and os.path.samefile(swapped, root)
    except (OSError, ValueError):
        return False


def _folded(path: Path, root: Path) -> Tuple[Path, Path]:
    if not _folds_case(root):
        return path, root

    return type(path)(str(path).casefold()), type(root)(str(root).casefold())


def _is_within(path: Path, root: Path) -> bool:
    """path.is_relative_to(root), with the root's own case rule."""
    folded_path, folded_root = _folded(path, root)

    return folded_path.is_relative_to(folded_root)


def _is_above(directory: Path, root: Path) -> bool:
    """root.is_relative_to(directory), with the root's own case rule."""
    folded_root, folded_directory = _folded(root, root)[0], _folded(directory, root)[0]

    return folded_root.is_relative_to(folded_directory)


def _same_path(path: Path, root: Path, other: Path) -> bool:
    """path == other, where other sits under root, with the root's own case rule."""
    return _folded(path, root)[0] == _folded(other, root)[0]


def _resolves_inside_repo(target: str, writes: bool = False) -> bool:
    """True when target resolves inside the repository boundary, and for a write also when it swaps an interpreter.

    Rule A protects this repository, not the rest of the filesystem. Every
    wiring is supposed to cd into the project root before invoking the gate
    (see AGENTS.md "Required opening move"), and that guarantee has broken
    silently once before, which would turn every file above a stray working
    directory into a writable target. A relative path is therefore resolved
    against, and checked against, every root in _roots() (the invocation
    directory, the project root the payload named, and the gate's own
    location two parents up while that is a project rather than a home
    directory), and it counts as inside when it resolves inside any one of
    them. A call with its own workdir resolves against that folder instead,
    and the roots stay the boundary being tested. A relative path in a
    command that changes directory cannot be placed (see
    _CHANGES_DIRECTORY). A glob counts as inside when any path it could
    match is. An unresolvable path fails toward True: failing safe here
    means denying, not allowing, and so does a loopback share no rule can
    map. With writes set, a target _swaps_an_interpreter refuses counts too,
    while a program run by its path, such as /usr/bin/python3, does not.
    """
    if _is_unplaceable_windows_path(target) or _moved_away(_as_path(target)):
        return True

    if _has_glob(target):
        return _glob_reaches_a_root(target, inside=True, writes=writes)

    path = _as_path(target)
    roots = _roots()
    bases = _current_bases(roots)

    for base in bases:
        try:
            resolved = _resolve(path if path.is_absolute() else (base / path))
        except (OSError, ValueError, RuntimeError):
            return True

        if _is_unplaceable_windows_path(str(resolved)) or any(_is_within(resolved, root) for root in roots):
            return True

        if _is_protected(resolved) or (writes and _swaps_an_interpreter(resolved)):
            return True

    return False


def _path_exists_in_repo(candidate: str) -> bool:
    """True when a bare git checkout/restore operand names a path that
    actually exists in any repository root (see _roots()), the one case
    where such an operand is unambiguously a file rather than a branch or
    revision. A glob is a pathspec, never a branch, so it counts. An
    unresolvable path fails toward True for the same reason as
    _resolves_inside_repo.
    """
    if _has_glob(candidate) or _is_unplaceable_windows_path(candidate):
        return True

    path = _as_path(candidate)

    if _moved_away(path):
        return True

    bases = _current_bases()

    for base in bases:
        try:
            if _resolve(path if path.is_absolute() else (base / path)).exists():
                return True
        except (OSError, ValueError, RuntimeError):
            return True

    return False


def _is_task_list(target: str) -> bool:
    """True for TASK_LIST_NAME sitting directly in a repository root.

    The main thread owns the task list, so Rule A steps aside for that one
    path. A same-named file in a subdirectory is an ordinary target, and so
    is a glob, which may match more than the task list.
    """
    path = _as_path(target)

    if _has_glob(target) or _moved_away(path):
        return False

    roots = _roots()
    bases = _current_bases(roots)

    for base in bases:
        try:
            resolved = _resolve(path if path.is_absolute() else (base / path))
        except (OSError, ValueError, RuntimeError):
            continue

        if any(_same_path(resolved, root, root / TASK_LIST_NAME) for root in roots):
            return True

    return False


# Text a shell expands before the command sees it: a POSIX parameter,
# command or brace expansion, a PowerShell variable, and a cmd %VAR% or
# delayed !VAR!. The gate does not know the value, so a target holding one,
# after an absolute prefix or not, is a target it cannot place.
_POSIX_EXPANSION_RE = re.compile(r"\$[A-Za-z_{(@*#?$!0-9-]|\{[^{}\s/]*(?:,|\.\.)[^{}\s/]*\}")
_WINDOWS_EXPANSION_RE = re.compile(r"\$[A-Za-z_{(]|%[^%\s\\/]+%|![^!\s\\/]+!")


def _has_expansion(target: str, powershell: bool = False) -> bool:
    return bool((_WINDOWS_EXPANSION_RE if powershell else _POSIX_EXPANSION_RE).search(target))


def _is_write_target(target: str, powershell: bool = False) -> bool:
    """True for any concrete file path inside the repository, with no
    exemption by extension.

    Rule A denies a main-thread write of any file inside this repository,
    documentation and configuration included, with no per-extension
    exemption (AGENTS.md "Required opening move"). The check stops at the
    repository boundary and never treats the null device as a write
    (docs/agent-compatibility.md "Where the write rule draws the repository
    boundary"). The root task list is the one exemption.
    """
    if not target:
        return False

    if _names_no_file(target, powershell):
        return False

    if _has_expansion(target, powershell):
        return True

    if _is_task_list(target):
        return False

    if target in _WILDCARD_PATHSPECS:
        return True

    return _resolves_inside_repo(target, writes=True)


def _contains_repo(target: str) -> bool:
    """True when target is a repository root or a directory above one.

    Resolved the same way as _resolves_inside_repo, against the call's
    workdir or else every root, and it fails the same way too: a path that
    cannot be resolved, or a relative one in a command that changes
    directory, counts as containing the repository, which denies. A glob
    such as `../agent-*` or `../*` counts when any directory it could match
    is the root or above it, matched one component at a time.
    """
    if _moved_away(_as_path(target)):
        return True

    if _has_glob(target):
        return _glob_reaches_a_root(target, inside=False)

    path = _as_path(target)
    roots = _roots()
    bases = _current_bases(roots)

    for base in bases:
        try:
            resolved = _resolve(path if path.is_absolute() else (base / path))
        except (OSError, ValueError, RuntimeError):
            return True

        if any(_is_above(resolved, root) for root in (*roots, *_PROTECTED_FOLDERS)):
            return True

    return False


def _is_removal_target(target: str, powershell: bool = False) -> bool:
    """True for a path a delete or a move may not take away from the main thread.

    That is every write target, and on top of those any directory holding a
    repository root, since removing or moving it removes the repository.
    """
    if _is_write_target(target, powershell):
        return True

    if not target or _names_no_file(target, powershell):
        return False

    return _contains_repo(target)


def _install_root() -> Optional[Path]:
    """The directory the gate was installed into, from the folder it sits in.

    A project keeps the gate in
    <project>/.agents/hooks/preflight-gate/, or in
    <project>/.opencode/hooks/preflight-gate/ when it keeps every OpenCode
    file in .opencode, and that project
    is where the agent trees Rule B reads sit beside it. The user-level install
    in docs/GLOBAL_SETUP.md keeps it in
    ~/.config/agents/hooks/preflight-gate/ instead, so there
    the home directory is the answer: every agent tree of that install,
    GLOBAL_AGENT_TREES included, hangs off it. Anywhere else, such as a Claude
    Code plugin cache, there is no install root, and the session's own project
    decides alone, so the cache never counts as a project.
    """
    try:
        script = Path(__file__).resolve()
        hooks, install = script.parents[1], script.parents[2]
    except (OSError, ValueError, IndexError, RuntimeError):
        return None

    if hooks.name != HOOKS_DIRECTORY_NAME:
        return None

    try:
        home = Path.home().resolve()
        installed = home.joinpath(*GLOBAL_INSTALL_DIRECTORY).resolve()
    except (OSError, ValueError, RuntimeError):
        installed = home = None

    if home is not None and install == installed:
        return home

    return install.parent if install.name in PROJECT_INSTALL_DIRECTORY_NAMES else None


def _script_root() -> Optional[Path]:
    """The install root, but only while it is a project rather than a home.

    Under the user-level install the install root is the user's home
    directory, or something above it. That is not a project, and keeping it
    as one would make Rule A deny every main-thread write anywhere the user
    keeps files, so it is dropped there and the session's own project decides
    the boundary alone. A home directory the interpreter cannot name leaves
    the root in place, which is the behaviour every project install has had
    all along.
    """
    root = _install_root()

    if root is None:
        return None

    try:
        home = Path.home().resolve()
    except (OSError, ValueError, RuntimeError):
        return root

    return None if home.is_relative_to(root) else root


def _roots() -> List[Path]:
    """Every directory Rule A treats as a project root.

    Path comparison carries the platform's own case rule, so a Windows root
    matches whatever case the payload or the shell spelled it in.
    """
    return _resolved_roots((Path.cwd(), _PAYLOAD_ROOT, _script_root()))


def _resolved_roots(candidates: Tuple[Optional[Path], ...]) -> List[Path]:
    """Each candidate root resolved, in order and once, with a missing or unresolvable one left out."""
    roots: List[Path] = []

    for candidate in candidates:
        if candidate is None:
            continue

        try:
            resolved = _resolve(candidate)
        except (OSError, ValueError, RuntimeError):
            continue

        if resolved not in roots:
            roots.append(resolved)

    return roots


def _is_safe_agent_name(name: str) -> bool:
    """True for a name that stays one file name inside the folder it is joined to, never `.` itself."""
    return name not in ("", ".") and not any(part in name for part in ("/", "\\", "..", "\0", PLUGIN_AGENT_SEPARATOR))


def _ordered_trees(fmt: str) -> Tuple[AgentTree, ...]:
    """Every agent tree, the calling format's own trees first."""
    preferred = FORMAT_AGENT_TREES.get(fmt, ())
    trees = AGENT_TREES + GLOBAL_AGENT_TREES

    return tuple(tree for tree in trees if tree.directory in preferred) + tuple(
        tree for tree in trees if tree.directory not in preferred
    )


def _claude_config_directories() -> List[Path]:
    """Where Claude Code keeps its configuration: CLAUDE_CONFIG_DIR when set, and ~/.claude."""
    directories: List[Path] = []
    configured = os.environ.get(CLAUDE_CONFIG_ENVIRONMENT, "").strip()

    # An unknown ~user raises RuntimeError, which would reach main() and allow
    # the call, so the setting is skipped and the other trees still decide.
    try:
        if configured:
            directories.append(Path(configured).expanduser())
    except (OSError, RuntimeError, KeyError):
        pass

    try:
        directories.append(Path.home() / CLAUDE_HOME_DIRECTORY)
    except (OSError, RuntimeError, KeyError):
        pass

    return directories


def _modified_at(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except (OSError, ValueError):
        return 0.0


def _plugin_agent_paths(plugin: str, name: str) -> List[Path]:
    """Every installed copy of one plugin's agent file, newest install first per marketplace."""
    paths: List[Path] = []

    for directory in _claude_config_directories():
        cache = directory.joinpath(*CLAUDE_PLUGIN_CACHE)

        try:
            marketplaces = sorted(cache.iterdir())
        except (OSError, ValueError):
            continue

        for marketplace in marketplaces:
            try:
                versions = sorted((marketplace / plugin).iterdir(), key=_modified_at, reverse=True)
            except (OSError, ValueError):
                continue

            paths.extend(version.joinpath(*folder, name + ".md") for version in versions for folder in PLUGIN_AGENT_FOLDERS)

    return paths


def _agent_definitions(agent_type: str, fmt: str) -> List[Optional[str]]:
    """The text of every definition a subagent name can resolve to, the deciding one first."""
    return [text for text, _own in _agent_definition_candidates(agent_type, fmt)]


def _agent_definition_candidates(agent_type: str, fmt: str) -> List[Tuple[Optional[str], bool]]:
    """Every definition a subagent name can resolve to, each with whether the calling format runs it.

    The calling format's own trees come first, so Rule B judges the file that
    agent runs, and Rule E is applied when any candidate is read-only. A
    plugin-scoped Claude Code name, `<plugin>:<name>`, also reads the plugin's
    installed copies ahead of the trees, and the claude format always reads
    the user-level agents under each Claude Code configuration directory,
    <config dir>/agents, flat and one folder deep. Each part has to be one plain
    file name. Every project root is read, and the install root as well: Rule
    A drops it as a project boundary, but a user-level install keeps its agent
    trees there. Each tree is read flat, <tree>/<name><ext>, and one folder
    deep, <tree>/<name>/<name><ext>, the layout the Claude Code tree is
    generated in. A candidate that exists but cannot be read is None, which
    Rule E treats as read-only with no command allowed. A candidate counts as
    the calling format's own when it sits in one of that format's trees or in
    the Claude Code plugin cache, since Claude Code may load any one of them.
    """
    plugin, separator, name = agent_type.rpartition(PLUGIN_AGENT_SEPARATOR)

    if not _is_safe_agent_name(name) or separator and not _is_safe_agent_name(plugin):
        return []

    paths = _plugin_agent_paths(plugin, name) if separator else []

    if fmt == CLAUDE_FORMAT:
        # A user-level agent: Claude Code reads <config dir>/agents on every session.
        paths += [
            directory / CLAUDE_USER_AGENTS / Path(*folder) / (name + ".md")
            for directory in _claude_config_directories()
            for folder in ((), (name,))
        ]

    own = set(paths)
    roots = _roots()
    install = _install_root()

    if install is not None and install not in roots:
        roots.append(install)

    preferred = FORMAT_AGENT_TREES.get(fmt, ())

    for tree in _ordered_trees(fmt):
        for root in roots:
            for folder in ((), (name,)):
                path = root / tree.directory / Path(*folder) / (name + tree.extension)
                paths.append(path)
                if tree.directory in preferred:
                    own.add(path)

    candidates: List[Tuple[Optional[str], bool]] = []

    for path in dict.fromkeys(paths):
        try:
            if not path.is_file():
                continue
        except (OSError, ValueError):
            continue

        try:
            candidates.append((path.read_text(encoding="utf-8", errors="replace"), path in own))
        except (OSError, ValueError):
            candidates.append((None, path in own))

    return candidates


def _rule_b_denies(candidates: List[Tuple[Optional[str], bool]]) -> bool:
    """True when the definition the caller runs declares no skills.

    Any readable copy in the calling format's own trees counts, because the
    agent may load any one of them. With no copy there, the first candidate
    found decides.
    """
    judged = [text for text, is_own in candidates if is_own and text is not None]

    if not judged and candidates and candidates[0][0] is not None:
        judged = [candidates[0][0]]

    return any(not _declares_skills(text) for text in judged)


def _front_matter_end(lines: List[str]) -> int:
    """Index of the closing front-matter marker, or 0 when there is none."""
    if not lines or lines[0].strip() != "---":
        return 0

    for index in range(1, len(lines)):
        if lines[index].strip() in ("---", "..."):
            return index

    return 0


def _front_matter_declares_skills(lines: List[str], end: int) -> bool:
    for index in range(1, end):
        match = FRONT_MATTER_SKILLS_RE.match(lines[index])
        if not match:
            continue

        inline = match.group(1).strip()
        if inline and inline not in ("[]", "~", "null", "''", '""'):
            return True

        for follower in lines[index + 1 : end]:
            stripped = follower.strip()
            if not stripped:
                continue
            if follower[:1] not in (" ", "\t", "-"):
                break
            if stripped.startswith("- ") and stripped[2:].strip():
                return True
            break

        return False

    return False


def _body_declares_skills(lines: List[str], start: int) -> bool:
    """True when a body section headed 'skills' lists at least one entry.

    The generated OpenCode-format definitions carry no front matter key. They
    name their skills under a `## Preloaded skills` heading instead.
    """
    in_section = False

    for line in lines[start:]:
        if line.startswith("#"):
            in_section = bool(SKILLS_HEADING_RE.match(line))
            continue

        if in_section and LIST_ITEM_RE.match(line):
            return True

    return False


def _declares_skills(text: str) -> bool:
    lines = text.splitlines()
    end = _front_matter_end(lines)

    if _front_matter_declares_skills(lines, end):
        return True

    return _body_declares_skills(lines, end + 1 if end else 0)


def _read_only_patterns(text: str) -> Optional[List[str]]:
    """The commands a read-only definition allows, or None when it is not read-only.

    A definition is read-only when any heading reads READ_ONLY_HEADING, and the
    backticked list items under that heading are its allowlist. An empty list
    still marks the agent read-only, with no shell command allowed. A heading
    inside a fenced code block is example text and counts for nothing.
    """
    patterns: List[str] = []
    found = False
    in_section = False
    fenced = False

    for line in text.splitlines():
        if READ_ONLY_FENCE_RE.match(line):
            fenced = not fenced
            continue

        if fenced:
            continue

        if line.startswith("#"):
            in_section = bool(READ_ONLY_HEADING_RE.match(line))
            found = found or in_section
            continue

        match = READ_ONLY_ITEM_RE.match(line) if in_section else None

        if match:
            patterns.append(match.group(1).strip())

    return patterns if found else None


def _matches_read_only(argv: Tuple[str, ...], pattern: str) -> bool:
    """True when one command's words match one pattern, word by word.

    A trailing `*` accepts any further arguments, so `git diff*` matches
    `git diff` and `git diff HEAD~1` but never `git difftool`, and a program
    spelled with a path or behind a variable assignment matches nothing.
    """
    words = pattern.split()
    open_ended = bool(words) and words[-1].endswith("*")

    if open_ended:
        words[-1] = words[-1][:-1]
        if not words[-1]:
            words.pop()

    if not words or list(argv[: len(words)]) != words:
        return False

    return open_ended or len(argv) == len(words)


def _read_only_word_blocked(word: str) -> bool:
    """True when the shell or git could still turn one word into something unlisted.

    A `$` or a backslash means the shell has not finished with the word, a
    brace expansion becomes other words, and a git output option, abbreviated
    or not, writes a file. A word opening with `@` is a splat or a hashtable
    in PowerShell, and READ_ONLY_STOP_PARSING hands PowerShell's line on
    unparsed. A `^` is a negated glob in zsh with EXTENDED_GLOB, which can
    expand a word into any file name it does not exclude, so it is refused at
    the start of a word and anywhere in a word opening with `-`, where the
    names it expands to could be options. Measured on zsh 5.9 with the files
    `--out` and `--output=pwned` present: `--out^x` expanded to both, while
    `HEAD^:path` expanded only to a name starting with HEAD.
    """
    return (
        "$" in word
        or "\\" in word
        or bool(READ_ONLY_BRACE_RE.search(word))
        or _git_output_option(word) is not None
        or word == READ_ONLY_STOP_PARSING
        or word.startswith("@")
        or ("^" in word and word[:1] in ("^", "-"))
    )


def _with_comma_parts(argv: Tuple[str, ...]) -> Tuple[str, ...]:
    """The words of a command, each followed by its comma-separated parts when it holds a comma.

    PowerShell reads an unquoted `a,b` as a two-item array for a cmdlet, a
    function or an alias, a `git` a profile wraps included, though about_Parsing
    says a native program gets the comma inside its string. The OpenCode and
    Kilo Code bash tool may run either shell under one name, so Rule E checks
    every part as a word of its own, in both dialects, as well as the whole
    word. A part stays beside the word it came from, so a value that
    follows an option inside one word, as in `x,-R,o/r`, still follows it here.
    The PowerShell lexer marks such a comma with _ARRAY_SEPARATOR, read here
    as the comma it was.
    """
    words: List[str] = []

    for word in argv:
        word = word.replace(_ARRAY_SEPARATOR, ",")
        words.append(word)

        if "," in word:
            words.extend(word.split(","))

    return tuple(words)


def _opens_a_browser(argv: Tuple[str, ...]) -> bool:
    """True for a gh command handed --web or -w, which opens a browser instead of printing."""
    return argv[:1] == ("gh",) and any(READ_ONLY_GH_WEB_RE.match(word) for word in argv[1:])


def _runs_gh_expression(argv: Tuple[str, ...]) -> bool:
    """True for a gh command handed a jq or template expression, which can print the environment."""
    return argv[:1] == ("gh",) and any(READ_ONLY_GH_EXPRESSION_RE.match(word) for word in argv[1:])


def _gh_polls_with_watch(argv: Tuple[str, ...]) -> bool:
    """True for a gh command handed --watch, which polls until every check finishes."""
    return argv[:1] == ("gh",) and any(READ_ONLY_GH_WATCH_RE.match(word) for word in argv[1:])


def _gh_repository_values(argv: Tuple[str, ...]) -> List[str]:
    """Every value a gh command hands -R or --repo, in each spelling pflag reads."""
    values: List[str] = []

    for index, word in enumerate(argv[1:], start=1):
        following = argv[index + 1] if index + 1 < len(argv) else ""
        short = READ_ONLY_GH_REPO_SHORT_RE.match(word)

        if word == "--repo":
            values.append(following)
        elif word.startswith("--repo="):
            values.append(word[len("--repo=") :])
        elif short and not word.startswith("--"):
            values.append(short.group("value").lstrip("=") or following)

    return values


def _opens_a_pager(argv: Tuple[str, ...], fmt: str) -> Optional[str]:
    """The deny reason for a command that could open a pager, or None.

    A git command passes only as `git --no-pager <subcommand>`, on every
    format. A gh command passes nowhere on a format in READ_ONLY_PAGER_FORMATS,
    because nothing on its command line keeps its pager off.
    """
    program = argv[0] if argv else ""
    words = " ".join(argv)

    if program == "git" and argv[1:2] != (READ_ONLY_GIT_NO_PAGER,):
        return READ_ONLY_PAGER_REASON["git"].format(words=words)

    if program == "gh" and fmt in READ_ONLY_PAGER_FORMATS:
        return READ_ONLY_PAGER_REASON["gh"].format(words=words)

    return None


def _names_another_repository(argv: Tuple[str, ...]) -> bool:
    """True for a gh command aimed at a server by URL, or handed -R or --repo with anything but OWNER/REPO."""
    if argv[:1] != ("gh",):
        return False

    return any("://" in word for word in argv[1:]) or any(
        not READ_ONLY_GH_REPO_VALUE_RE.match(value) for value in _gh_repository_values(argv)
    )


def _stands_alone(command: str, start: int, end: int) -> bool:
    """True when command[start:end] is a whole word, a blank or an edge on each side."""
    before = command[start - 1] if start else " "
    after = command[end] if end < len(command) else " "

    return before in READ_ONLY_BLANKS and after in READ_ONLY_BLANKS


def _refused_character(command: str) -> Optional[str]:
    """The first character Rule E refuses before lexing a command, or None when it accepts them all."""
    index = 0

    while index < len(command):
        redirect = next(
            (
                literal
                for literal in READ_ONLY_STREAM_REDIRECTS
                if command.startswith(literal, index) and _stands_alone(command, index, index + len(literal))
            ),
            None,
        )

        if redirect:
            index += len(redirect)
            continue

        if command[index] not in READ_ONLY_CHARACTERS:
            return command[index]

        index += 1

    return None


def _is_git_location(folder: Path) -> bool:
    """True when git could take this folder for a repository: it holds .git, or any entry named HEAD.

    git's own is_git_directory() needs only a valid HEAD in the folder itself.
    It looks for objects and refs under the folder a commondir file names, and
    tests them with access(X_OK), so a committed bare repository brings its own
    configuration along with no objects or refs folder beside its HEAD, or with
    both as executable regular files. Any HEAD therefore counts, and a plain
    folder that happens to hold a file named HEAD denies too.
    """
    return os.path.lexists(folder / ".git") or os.path.lexists(folder / "HEAD")


# The key git's read_gitfile_gently() requires at the start of a .git file.
_GITDIR_KEY = "gitdir: "
# Far above any path git writes into a .git, commondir or gitdir file, so a larger file is not one git wrote.
_GIT_POINTER_LIMIT = 4096
# Opens a pointer file without following a final symlink and without waiting on a named pipe. Windows has
# neither flag, and there the islink check before the open is the only symlink guard.
_GIT_POINTER_OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)


def _read_small_regular_file(path: Path) -> Optional[bytes]:
    """Up to _GIT_POINTER_LIMIT + 1 bytes of path, or None unless the descriptor opened is a regular file.

    The type is checked with fstat on the descriptor that is read, so a file
    swapped for a symlink, a pipe or a device after a path check is refused.
    """
    try:
        if os.path.islink(path):
            return None

        descriptor = os.open(path, _GIT_POINTER_OPEN_FLAGS)
    except (OSError, ValueError):
        return None

    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return None

        chunks: List[bytes] = []
        size = 0

        while size <= _GIT_POINTER_LIMIT:
            chunk = os.read(descriptor, _GIT_POINTER_LIMIT + 1 - size)

            if not chunk:
                break

            chunks.append(chunk)
            size += len(chunk)

        return b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(descriptor)


def _git_pointer_value(path: Path) -> Optional[str]:
    """The one line a small regular file holds, without its closing newline, or None.

    A symlink, anything but a regular file, a missing or oversized file,
    undecodable bytes, a carriage return, a NUL, a second line or an empty
    value all give None, so a .git, commondir or gitdir file counts only in the
    exact one-line shape git writes.
    """
    data = _read_small_regular_file(path)

    if data is None or len(data) > _GIT_POINTER_LIMIT:
        return None

    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None

    text = text[:-1] if text.endswith("\n") else text

    if not text or any(character in text for character in "\n\r\0"):
        return None

    return text


def _resolved_existing(base: Path, value: str) -> Optional[Path]:
    """value resolved against base with every symlink and `..` followed, or None when it is missing or unreadable."""
    try:
        return (base / value).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return None


def _is_project_worktree(folder: Path, project: Path) -> bool:
    """True when folder is a linked worktree of the project's own repository, the one .git file Rule E accepts.

    `git worktree add` leaves a .git file holding exactly `gitdir: <path>`,
    where <path> is <project>/.git/worktrees/<name>, a commondir file there
    leading back to <project>/.git, so git reads the project's own
    configuration in that folder, and a gitdir file there leading back to this
    folder's .git, which ties the worktree folder to one checkout. project and
    folder are already resolved, and every pointer is resolved with symlinks
    and `..` followed before it is compared, so a pointer that escapes, a
    symlinked worktree folder, a missing target, a deeper folder, a commondir
    that is missing or leads anywhere else, a back-pointer that is missing or
    names another checkout, and a project whose own .git or .git/worktrees is a
    symlink or a file all fail.
    """
    project_git = project / ".git"
    worktrees = project_git / "worktrees"
    pointer = _git_pointer_value(folder / ".git")

    if pointer is None or not pointer.startswith(_GITDIR_KEY):
        return False

    gitdir = _resolved_existing(folder, pointer[len(_GITDIR_KEY):])

    if gitdir is None or gitdir.parent != worktrees or not gitdir.is_dir():
        return False

    common = _git_pointer_value(gitdir / "commondir")

    if common is None or _resolved_existing(gitdir, common) != project_git:
        return False

    back = _git_pointer_value(gitdir / "gitdir")

    return back is not None and _resolved_existing(gitdir, back) == folder / ".git"


def _read_only_location_blocked(payload_cwd: Any) -> Optional[str]:
    """Where a read-only shell call would run outside the repository the gate runs in, or None.

    Codex from rust-v0.166.0 hands the hook only {"command": ...} and puts the
    call's own working directory, its `workdir` resolved, in the payload's cwd
    while the hook process stays in the session's directory (tool_cwd in
    codex-rs/hooks/src/events/pre_tool_use.rs). git looks for its repository
    from there upward, so a folder below this one that is a repository of its
    own runs a listed command under that repository's configuration. A cwd
    equal to the gate's own working directory, or a plain folder inside it,
    passes, and a missing cwd means the call runs where the gate does. So does
    a folder inside a linked worktree of the project's own repository, where
    git stops looking and reads the project's configuration
    (_is_project_worktree). The cwd is checked exactly as sent, blanks
    included, because the call runs there, and one that does not exist denies.
    """
    if payload_cwd is None or payload_cwd == "":
        return None

    if not isinstance(payload_cwd, str):
        return "a working directory the gate cannot read"

    here = Path(os.getcwd()).resolve()

    try:
        there = _native_path(payload_cwd).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return f"a working directory that does not exist or cannot be resolved ({payload_cwd})"

    if there == here:
        return None

    if here not in there.parents:
        return f"a working directory outside the project ({payload_cwd})"

    folder = there

    while folder != here:
        if _is_git_location(folder):
            if _is_project_worktree(folder, here):
                return None
            return f"a working directory inside another git repository ({payload_cwd})"
        folder = folder.parent

    return None


def _read_only_key_blocked(tool_input: Dict[str, Any]) -> Optional[str]:
    """The first tool_input key a read-only shell call may not carry, named for the deny reason, or None."""
    for key in sorted(tool_input):
        value = tool_input[key]

        if key in READ_ONLY_SHELL_KEYS or (key in READ_ONLY_SHELL_OFF_KEYS and (value is None or value is False)):
            continue

        return f"the {key!r} key, which a read-only shell call may not carry (run from the project root and leave it out)"

    return None


def _read_only_blocked(
    tool: str, tool_input: Dict[str, Any], patterns: List[str], payload_cwd: Any = None, fmt: str = ""
) -> Optional[str]:
    """What a read-only subagent's call would do outside its allowlist, or None to allow.

    Only the read tools in READ_ONLY_READ_TOOLS and the shell pass. Every
    other tool denies, an edit, an agent spawn, a web fetch and an MCP tool
    alike, and a tool the gate does not know that carries a command is named
    as unreadable shell code.
    """
    if tool in SHELL_TOOLS:
        return _read_only_shell_blocked(tool, tool_input, patterns, payload_cwd, fmt)

    if tool in READ_ONLY_READ_TOOLS:
        return None

    if tool not in EDIT_TOOLS and tool not in READ_ONLY_SPAWN_TOOLS and _shell_commands(tool_input) is not None:
        return _UNPLACEABLE_SHELL_TARGET

    return f"the {tool or 'unnamed'} tool"


def _read_only_shell_blocked(
    tool: str, tool_input: Dict[str, Any], patterns: List[str], payload_cwd: Any = None, fmt: str = ""
) -> Optional[str]:
    """What a read-only subagent's shell call would run outside its allowlist, or None to allow.

    A shell started on a terminal denies, because its later input arrives
    through a tool call that carries no command to read, Codex's write_stdin.
    So does any key outside READ_ONLY_SHELL_KEYS, and a working directory
    _read_only_location_blocked refuses, because both change what a listed
    command does without changing its text.
    """
    if tool_input.get("tty") not in (None, False):
        return "a shell started on a terminal (tty), whose later input the gate never reads"

    blocked = _read_only_key_blocked(tool_input) or _read_only_location_blocked(payload_cwd)

    if blocked is not None:
        return blocked

    commands = _shell_commands(tool_input)

    if commands is None:
        return _UNPLACEABLE_SHELL_TARGET

    for command in commands:
        blocked = _read_only_command_blocked(command, tool in _POWERSHELL_SHELLS, patterns, fmt)

        if blocked is not None:
            return blocked

    return None


def _read_only_command_blocked(command: str, powershell: bool, patterns: List[str], fmt: str = "") -> Optional[str]:
    """What one shell command would run outside a read-only allowlist, or None to allow.

    The character check comes first, so the lexer only ever reads plain words
    and single-quoted text. Any failure after it denies, a parse error and
    every other exception alike, because a command the gate cannot read
    matches nothing on the list.
    """
    if command == _UNREADABLE_COMMAND:
        return _UNPLACEABLE_SHELL_TARGET

    refused = _refused_character(command)

    if refused is not None:
        return (
            f"the character {refused!r}, which no read-only command needs "
            "(quote nothing, and spell a space in a git format %x20 and a newline %n)"
        )

    # The PowerShell lexer consumes the stop-parsing token itself, so it is
    # refused here, in both dialects, before any lexer reads the line.
    if READ_ONLY_STOP_PARSING in command.split():
        return command

    try:
        return _read_only_segments_blocked(command, powershell, patterns, fmt)
    except Exception:
        return _UNPLACEABLE_SHELL_TARGET


def _read_only_segments_blocked(command: str, powershell: bool, patterns: List[str], fmt: str = "") -> Optional[str]:
    """What the lexed commands of one shell line run outside a read-only allowlist, or None.

    fmt is the gate's --format, which decides whether gh may run at all
    (_opens_a_pager).
    """
    segments = _lex(command, _POWERSHELL if powershell else _POSIX)

    for segment in segments:
        for target in segment.redirects:
            if not _names_no_file(target, powershell):
                return f"redirect to {target}"

        words = " ".join(segment.argv).replace(_ARRAY_SEPARATOR, ",")

        if segment.stdin:
            # No listed command reads its input, and an unquoted heredoc
            # body runs every substitution in it.
            return f"heredoc or here-string fed to {words or 'the shell'}"

        if not segment.argv:
            continue

        parts = _with_comma_parts(segment.argv)

        if any(_read_only_word_blocked(word) for word in parts) or _opens_a_browser(parts):
            return words

        if _names_another_repository(parts) or _runs_gh_expression(parts) or _gh_polls_with_watch(parts):
            return words

        pager = _opens_a_pager(segment.argv, fmt)

        if pager is not None:
            return pager

        if not any(_matches_read_only(segment.argv, pattern) for pattern in patterns):
            return words

    return None


_WORKDIR_KEY = "workdir"
_UNPLACEABLE_WORKDIR = "workdir (a working directory the gate cannot place)"


def _workdir_bases(tool_input: Dict[str, Any]) -> Optional[Tuple[Path, ...]]:
    """The directories a shell call's own workdir names, () when it cannot be placed, None when it names none.

    The OpenCode and Kilo Code bash tool runs the command in its `workdir`,
    and the plugin hands that key through while it sends the project root as
    the envelope's cwd. The value is a literal path, so it is kept exactly as
    sent, read with and without a leading `~` expanded, and resolved against
    every root when relative. A value that does not resolve to a directory
    from any root cannot be placed.
    """
    value = tool_input.get(_WORKDIR_KEY)

    if not isinstance(value, str) or not value:
        return None

    if _is_unplaceable_windows_path(value):
        return ()

    landings: List[Path] = []

    for path in dict.fromkeys((_native_path(value), _as_path(value))):
        for base in _roots():
            try:
                resolved = _resolve(path if path.is_absolute() else base / path)
                found = resolved.is_dir()
            except (OSError, ValueError, RuntimeError):
                return ()

            if _is_unplaceable_windows_path(str(resolved)):
                return ()

            if found and resolved not in landings:
                landings.append(resolved)

    return tuple(landings)


def _shell_commands(tool_input: Dict[str, Any]) -> Optional[List[str]]:
    """Every command a tool call carries under any COMMAND_KEYS key, for Rules A and E.

    A runner could execute any one of them, so each is judged, not only the
    first. None when the call carries none, [_UNREADABLE_COMMAND] when a value
    is not a string, and an empty list when every value is blank.
    """
    values = [tool_input[key] for key in COMMAND_KEYS if tool_input.get(key) not in (None, "")]

    if not values:
        return None

    if any(not isinstance(value, str) for value in values):
        return [_UNREADABLE_COMMAND]

    return [value for value in values if value.strip()]


def _protected_locations() -> Tuple[List[Path], List[Path], List[Path]]:
    """The folders, the settings folders and the PowerShell profile folders Rule A protects on the claude format besides the project.

    A main-thread write there would change which hooks, plugins and agents run
    or what an agent may do: the gate's own folder, the plugin root of a hook
    plugin and its data folder, which may hold the compiled rules, `plugins/`
    and `agents/` under each Claude Code configuration
    directory, the user-level install in ~/.config/agents, and the
    PowerShell module folders this user can change. The second list holds the configuration
    directories, whose `settings*.json` files are protected one by one, and the
    third the folders of the user's PowerShell profiles, whose `*profile*.ps1`
    files are protected one by one, because PowerShell may load them before a
    hook command runs. Claude Code installs a plugin or edits its settings
    itself, never through a tool call, so none of this stands in its way, and
    Rule A never applies to a subagent.
    """
    folders: List[Optional[Path]] = [Path(__file__).parent]
    settings: List[Path] = []
    profiles, modules = _powershell_locations()
    folders.extend(modules)
    plugin_root = os.environ.get(PLUGIN_ROOT_ENVIRONMENT, "")

    if plugin_root:
        folders.append(Path(plugin_root))

    plugin_data = os.environ.get(PLUGIN_DATA_ENVIRONMENT, "")

    if os.path.isabs(plugin_data):
        folders.append(Path(plugin_data))

    for directory in _claude_config_directories():
        settings.append(directory)
        folders.extend(directory / name for name in PROTECTED_CONFIG_FOLDERS)

    try:
        folders.append(Path.home().joinpath(*GLOBAL_INSTALL_DIRECTORY))
    except (OSError, RuntimeError, KeyError):
        pass

    return _resolved_roots(tuple(folders)), _resolved_roots(tuple(settings)), _resolved_roots(tuple(profiles))


def _documents_folders(home: Path) -> List[Path]:
    """The user's Documents folder on Windows: ~/Documents and the folder the registry names, which OneDrive may move."""
    folders = [home / DOCUMENTS_FOLDER]

    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, DOCUMENTS_KEY) as key:
            value = os.path.expandvars(str(winreg.QueryValueEx(key, DOCUMENTS_VALUE)[0]))
    except (ImportError, OSError, ValueError):
        return folders

    if os.path.isabs(value):
        folders.append(Path(value))

    return folders


def _user_base(variable: str, default: Tuple[str, ...], home: Path) -> List[Path]:
    """The XDG base folder of the variable when it is absolute, and the default under home, which pwsh may also use."""
    configured = os.environ.get(variable, "")

    return [*([Path(configured)] if os.path.isabs(configured) else []), home.joinpath(*default)]


def _powershell_locations() -> Tuple[List[Path], List[Path]]:
    """The folders of the user's PowerShell profiles, and the PowerShell module folders this user can change: the user's own and those of _all_users_powershell."""
    try:
        home = Path.home()
    except (OSError, RuntimeError, KeyError):
        return [], []

    if _ON_WINDOWS:
        profiles = [documents / name for documents in _documents_folders(home) for name in WINDOWS_PROFILE_FOLDERS]

        return profiles, [*(folder / MODULES_FOLDER for folder in profiles), *_all_users_powershell()]

    profiles = [base / POWERSHELL_FOLDER for base in _user_base(XDG_CONFIG_ENVIRONMENT, DEFAULT_CONFIG_HOME, home)]
    modules = [base / POWERSHELL_FOLDER / MODULES_FOLDER for base in _user_base(XDG_DATA_ENVIRONMENT, DEFAULT_DATA_HOME, home)]

    return profiles, [*modules, *_all_users_powershell()]


def _user_can_write(path: Path) -> bool:
    """True when this user can write to path, or to the nearest folder above it that exists, which a write would create it in."""
    for candidate in (path, *path.parents):
        try:
            if candidate.exists():
                return os.access(candidate, os.W_OK)
        except (OSError, ValueError):
            return False

    return False


def _all_users_powershell() -> List[Path]:
    """$PSHOME of every pwsh or powershell in an absolute PATH folder, the all-users module folders, and every absolute PSModulePath entry, that this user can write to.

    $PSHOME holds the all-users profiles, the built-in modules and the shell
    itself, so the whole folder is protected.
    """
    folders: List[Path] = [Path(entry) for entry in os.environ.get(MODULE_PATH_ENVIRONMENT, "").split(os.pathsep) if os.path.isabs(entry)]

    for entry in os.environ.get("PATH", "").split(os.pathsep):
        entry = entry.strip('"')

        if not os.path.isabs(entry):
            continue

        for program in POWERSHELL_PROGRAMS:
            try:
                candidate = Path(entry) / program

                if candidate.is_file():
                    folders.append(candidate.resolve().parent)
            except (OSError, ValueError, RuntimeError):
                continue

    program_files = os.environ.get(PROGRAM_FILES_ENVIRONMENT, "")

    if _ON_WINDOWS and os.path.isabs(program_files):
        folders += [Path(program_files).joinpath(*parts) for parts in WINDOWS_ALL_USERS_MODULES]
    elif not _ON_WINDOWS:
        folders += [Path(folder) for folder in UNIX_ALL_USERS_MODULES]

    return [folder for folder in folders if _user_can_write(folder)]


def _interpreter_file_names() -> FrozenSet[str]:
    """Every file name, in lower case, under which a PATH search can find python3, python or py, and the py.ini the py launcher reads beside itself."""
    configured = tuple(extension.strip().lower() for extension in os.environ.get("PATHEXT", "").split(";") if extension.strip())

    return frozenset({LAUNCHER_SETTINGS, *(name + extension for name in INTERPRETER_NAMES for extension in ("", *DEFAULT_PATHEXT, *configured))})


def _appdata_folder(variable: str) -> Optional[Path]:
    """The folder an application-data variable names, when it is absolute."""
    value = os.environ.get(variable, "")

    return Path(value) if os.path.isabs(value) else None


def _interpreter_locations() -> Tuple[List[Path], List[Path], List[Path]]:
    """The absolute PATH folders, the folders that hold a Python a hook may start, and the files that choose which one py starts.

    The folders are the running interpreter's prefix and base prefix when this
    user can write to them, and the Python install manager's install folder,
    %LOCALAPPDATA%\\Python. The files are the py launcher's
    %LOCALAPPDATA%\\py.ini and the install manager's user configuration,
    %APPDATA%\\Python\\PyManager.json.
    """
    entries = tuple(Path(entry.strip('"')) for entry in os.environ.get("PATH", "").split(os.pathsep) if os.path.isabs(entry.strip('"')))
    local, roaming = _appdata_folder(LOCAL_APPDATA_ENVIRONMENT), _appdata_folder(ROAMING_APPDATA_ENVIRONMENT)
    homes = tuple(Path(prefix) for prefix in {sys.prefix, sys.base_prefix} if prefix and os.access(prefix, os.W_OK))
    homes += (local / INSTALL_MANAGER_FOLDER,) if local else ()
    files = ((local / LAUNCHER_SETTINGS,) if local else ()) + ((roaming / INSTALL_MANAGER_FOLDER / INSTALL_MANAGER_SETTINGS,) if roaming else ())

    return _resolved_roots(entries), _resolved_roots(homes), _resolved_roots(files)


def _swaps_an_interpreter(resolved: Path) -> bool:
    """True for a target that creates or replaces an interpreter a hook command may pick, or writes into the running one.

    That is python3, python or py, under any PATHEXT extension, in an
    absolute PATH folder, a PATH folder itself or any folder above one, since
    a copy or an extraction into it can create one, py.ini beside a py there,
    any path in or above a folder of _interpreter_locations, and any of its
    files or a folder above one.
    """
    names = _interpreter_file_names()

    for folder in _PATH_FOLDERS:
        if _is_above(resolved, folder):
            return True

        if resolved.name.lower() in names and _same_path(resolved.parent, folder, folder):
            return True

    if any(_is_above(resolved, file) for file in _INTERPRETER_FILES):
        return True

    return any(_is_within(resolved, home) or _is_above(resolved, home) for home in _INTERPRETER_HOMES)


def _glob_reaches_an_interpreter(pattern: Tuple[str, ...]) -> bool:
    """Whether a glob can name what _swaps_an_interpreter refuses."""
    names = _interpreter_file_names()

    for folder in _PATH_FOLDERS:
        if _glob_reaches(pattern, folder, False) or any(_glob_matches(pattern, folder.parts + (name,), True) for name in names):
            return True

    if any(_glob_reaches(pattern, file, False) for file in _INTERPRETER_FILES):
        return True

    return any(_glob_reaches(pattern, home, True) or _glob_reaches(pattern, home, False) for home in _INTERPRETER_HOMES)


def _profile_names(directory: Path) -> Set[str]:
    """The profile file names of one PowerShell profile folder: those on disk and the ones PowerShell reads."""
    names = set(PROFILE_NAMES)

    try:
        names.update(entry.name for entry in directory.iterdir() if fnmatch.fnmatch(entry.name.lower(), PROFILE_GLOB))
    except (OSError, ValueError):
        pass

    return names


def _is_protected(resolved: Path) -> bool:
    """True for a resolved path inside a protected Claude Code folder, a protected settings file, or a folder holding either.

    A target that is a protected folder, a configuration directory or any
    folder above one denies too, because an archive extracted, a tree copied
    or a sync run into it writes the protected files underneath.
    """
    if any(_is_within(resolved, folder) for folder in _PROTECTED_FOLDERS):
        return True

    if any(_is_above(resolved, location) for location in (*_PROTECTED_FOLDERS, *_PROTECTED_SETTINGS, *_PROTECTED_PROFILES)):
        return True

    if any(
        _same_path(resolved.parent, directory, directory) and fnmatch.fnmatch(resolved.name.lower(), PROFILE_GLOB)
        for directory in _PROTECTED_PROFILES
    ):
        return True

    return any(
        _same_path(resolved.parent, directory, directory) and fnmatch.fnmatch(resolved.name.lower(), PROTECTED_SETTINGS_GLOB)
        for directory in _PROTECTED_SETTINGS
    )


def _decide(payload: Dict[str, Any], fmt: str, subagent_flag: bool) -> Optional[str]:
    """Return a deny reason, or None to allow."""
    global _PAYLOAD_ROOT, _PROTECTED_FOLDERS, _PROTECTED_SETTINGS, _PROTECTED_PROFILES, _PATH_FOLDERS, _INTERPRETER_HOMES, _INTERPRETER_FILES

    _PAYLOAD_ROOT = _payload_root(payload)
    _PATH_FOLDERS, _INTERPRETER_HOMES, _INTERPRETER_FILES = _interpreter_locations()

    if fmt == CLAUDE_FORMAT:
        _PROTECTED_FOLDERS, _PROTECTED_SETTINGS, _PROTECTED_PROFILES = _protected_locations()

    try:
        return _apply_rules(payload, fmt, subagent_flag)
    finally:
        _PAYLOAD_ROOT = None
        _PROTECTED_FOLDERS, _PROTECTED_SETTINGS, _PROTECTED_PROFILES = [], [], []
        _PATH_FOLDERS, _INTERPRETER_HOMES, _INTERPRETER_FILES = [], [], []


def _apply_rules(payload: Dict[str, Any], fmt: str, subagent_flag: bool) -> Optional[str]:
    identity = _caller_identity(payload, fmt, subagent_flag)

    if identity == _UNKNOWN:
        return None

    if identity == _SUBAGENT:
        agent_type = _agent_type(payload)
        candidates = _agent_definition_candidates(agent_type, fmt)
        definitions = [text for text, _own in candidates]

        if not definitions:
            return None

        if _rule_b_denies(candidates):
            return RULE_B_REASON.format(agent=agent_type)

        return _read_only_reason(agent_type, definitions, payload, fmt)

    tool = _tool_name(payload)
    tool_input = _tool_input(payload)

    if tool in MAIN_THREAD_READ_TOOLS:
        return None

    if fmt in RESEARCH_FORMATS and tool in RESEARCH_TOOLS:
        return RULE_C_REASON.format(tool=tool)

    if tool in EDIT_TOOLS:
        if _unreadable_path(tool_input):
            return RULE_A_REASON.format(target=_UNREADABLE_PATH_TARGET)

        targets = _direct_targets(tool_input)

        if tool in APPLY_PATCH_TOOLS:
            candidates = _apply_patch_candidates(tool_input)

            if not targets and not candidates:
                # No path key and no file header in the patch body: deny.
                return RULE_A_REASON.format(target="apply_patch (unreadable patch body)")

            write_targets = _sourced(candidates)

            if write_targets:
                return RULE_A_REASON.format(target=write_targets[0])

        for target in targets:
            for placement in _placements(target):
                if _is_write_target(placement):
                    return RULE_A_REASON.format(target=placement)

        return None

    commands = _shell_commands(tool_input)

    if commands is None:
        return None

    # A tool the gate does not know that still carries a command is a shell
    # by another name, and a command that is not a string cannot be read.
    if tool not in SHELL_TOOLS or _UNREADABLE_COMMAND in commands:
        return None if tool in RESEARCH_TOOLS else RULE_A_REASON.format(target=_UNPLACEABLE_SHELL_TARGET)

    # A call that runs in a workdir of its own is placed from there as well
    # as from the roots, and one whose workdir cannot be placed denies.
    workdir = _workdir_bases(tool_input)

    if workdir == ():
        return RULE_A_REASON.format(target=_UNPLACEABLE_WORKDIR)

    dialect = _POWERSHELL if tool in _POWERSHELL_SHELLS else _POSIX

    for command in commands:
        try:
            targets = _shell_targets(command, dialect)

            if not targets and workdir:
                targets = _shell_targets(command, dialect, workdir)
        except _ShellParseError:
            continue

        if targets and targets[0].startswith(_SCRIPT_RUN):
            return RULE_D_REASON.format(command=targets[0][len(_SCRIPT_RUN) :])

        if targets and targets[0].startswith(_WAITING_RUN):
            return RULE_F_REASON.format(command=targets[0][len(_WAITING_RUN) :])

        if targets:
            return RULE_A_REASON.format(target=targets[0])

    return None


def _read_only_reason(
    agent_type: str, definitions: List[Optional[str]], payload: Dict[str, Any], fmt: str = ""
) -> Optional[str]:
    """Rule E's deny reason when any candidate definition is read-only and the call leaves its list.

    A definition that could not be read counts as read-only with no command
    allowed. Every check runs inside one guard, so an exception denies here
    rather than reaching main(), whose catch-all allows.
    """
    tool = _tool_name(payload)
    tool_input = _tool_input(payload)

    for text in definitions:
        try:
            patterns = [] if text is None else _read_only_patterns(text)

            if patterns is None:
                continue

            blocked = _read_only_blocked(tool, tool_input, patterns, payload.get("cwd"), fmt)
        except Exception:
            patterns, blocked = [], _UNPLACEABLE_SHELL_TARGET

        if blocked is not None:
            return RULE_E_REASON.format(
                agent=agent_type, heading=READ_ONLY_HEADING, allowed=", ".join(patterns) or "none", blocked=blocked
            )

    return None


def _emit(reason: str, fmt: str, real_stderr: Optional[TextIO] = None) -> int:
    if fmt in ("claude", "codex"):
        payload = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
        sys.stdout.write(json.dumps(payload))
        return 0

    if fmt == "copilot":
        payload = {"permissionDecision": "deny", "permissionDecisionReason": reason}
        sys.stdout.write(json.dumps(payload))
        return 0

    (real_stderr if real_stderr is not None else sys.stderr).write(reason)
    return 2


def _parse_args(argv: Optional[List[str]]) -> Tuple[str, bool]:
    """Read --format and --subagent by hand, never through argparse.

    argparse exits 2 on a usage error, and 2 is the deny code in the plain
    format, so a stray flag would read as a block (docs/hooks-contract.md).
    An unknown or missing format returns "", which main() turns into an
    allow.
    """
    tokens = list(argv if argv is not None else sys.argv[1:])
    fmt = ""
    subagent = False
    index = 0

    while index < len(tokens):
        token = tokens[index]

        if token == "--format" and index + 1 < len(tokens):
            fmt = tokens[index + 1]
            index += 2
            continue

        if token.startswith("--format="):
            fmt = token.split("=", 1)[1]
        elif token == "--subagent":
            subagent = True

        index += 1

    return (fmt if fmt in FORMATS else ""), subagent


def _speaks_contract(payload: Dict[str, Any]) -> bool:
    """Whether a runner envelope names a version this gate understands.

    A payload with no `contract` field is read as the current version, so a
    hand-built plain payload keeps working.
    """
    version = payload.get("contract", max(CONTRACTS))

    return type(version) is int and version in CONTRACTS


def main(argv: Optional[List[str]] = None) -> int:
    real_stderr = sys.stderr
    sys.stderr = io.StringIO()

    try:
        fmt, subagent_flag = _parse_args(argv)

        if not fmt:
            return 0

        try:
            raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
            payload = _as_dict(json.loads(raw or "{}"))

            if fmt == "plain" and not _speaks_contract(payload):
                return 0

            reason = _decide(payload, fmt, subagent_flag)
        except Exception:
            return 0

        if not reason:
            return 0

        try:
            return _emit(reason, fmt, real_stderr)
        except Exception:
            return 0
    finally:
        sys.stderr = real_stderr

