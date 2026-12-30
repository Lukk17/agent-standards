# AGENTS.md

Instructions for agents working on agent-standards itself. This file is never shipped. Consumers get
[AGENTS.md.example](AGENTS.md.example), the only `.example` file, because every other configuration file ships
unchanged.

---

## Required opening move

Before any code work on a task, name the skill(s) and subagent(s) that own it and invoke them, or state "none apply"
and why, as the first line of your reply. This is a hard gate.

Follow [.agents/instructions/reply-rules.md](.agents/instructions/reply-rules.md) when writing to the user. The status block it defines has no line for skills or owners, so they are named in the reply text only.

The gate is enforcing, not advisory. One shared rule in
[.agents/hooks/preflight-gate/gate_rules.py](.agents/hooks/preflight-gate/gate_rules.py), which every wiring runs through the starter [preflight_gate.py](.agents/hooks/preflight-gate/preflight_gate.py) beside it, decides every tool call, on every agent:

- It denies the main thread a write of any file inside the repository, by any tool or shell, markdown, configuration
  and documentation included. A write outside it, to the null device or to `tasks.md` at the root, and git branch
  switching stay allowed. How the gate places a path and reads a command is in
  [docs/agent-compatibility.md](docs/agent-compatibility.md) under "Hook enforcement".
- It denies any tool call from a subagent whose own definition declares no skills. An unknown or unreadable
  `agent_type` allows rather than denies.
- It holds a subagent whose definition is marked read-only to the commands listed under its "Read-only shell" heading, git only
  as `git --no-pager`, and denies it any edit, and on Codex any gh command, because Codex's shell snapshot can restore the user's
  own pager over the `cat` Codex sets, and a pager runs any command. Codex names the subagent on `PreToolUse`, measured on
  0.166.0 in live run 41348146352. The per-format detail is under "Adding a new subagent" in [CONTRIBUTING.md](CONTRIBUTING.md).
- It denies the main thread a web fetch or web search tool on Claude Code, the one format whose tool names are
  confirmed. Codex has no confirmed tool name for this yet. The main thread spawns a subagent to do the research.
- It denies the main thread running a script or a module, because the gate cannot see what a script writes, unless the
  command, run from inside the project with no directory change, passes `MAIN_THREAD_ALLOWLIST` in `gate_rules.py` or an entry of the project's own
  `main-thread-allowlist.txt`. The rules are in [docs/GLOBAL_SETUP.md](docs/GLOBAL_SETUP.md) under "What the main thread
  may run". This repository's own checks sit in [main-thread-allowlist.txt](main-thread-allowlist.txt), which never ships.
- It denies the main thread a shell, an interpreter, an editor, a pager or any other program that waits for typed input, such as
  a bare `bash`, `python3 -i`, `vim`, `less`, `tmux` or a `git commit` with no message, because Codex's `write_stdin` types into
  it with no `PreToolUse`. The list is under "Hook enforcement" in [docs/agent-compatibility.md](docs/agent-compatibility.md).
- Every rule fires only on a caller positively identified as the main thread. Claude Code and Codex send `agent_id`
  only inside a subagent. An unknown caller is allowed: GitHub Copilot on every call, and an OpenCode or Kilo Code
  call whose session the plugin could not read.
- It fails open: a parse error, a missing key, an unexpected payload, an unknown `--format`, a rules file the starter cannot import, or a top-level command
  it cannot lex allows the call. The exceptions are a path or write target the gate cannot place, such as the `$f` in
  `rm $f`, which denies on the main thread, and a command it cannot lex or a working directory it cannot resolve from a read-only subagent, which denies. The list is in [docs/agent-compatibility.md](docs/agent-compatibility.md).
- No MCP tool is gated, and the shipped `playwright` and `chrome-devtools` servers can write local files. The
  vendor quotes are in [docs/agent-compatibility.md](docs/agent-compatibility.md).
- Known limits of the write rule are accepted rather than open, and listed under "What the gate cannot place" in
  [docs/agent-compatibility.md](docs/agent-compatibility.md). Re-audit only when the rule changes, and record a new limit
  there rather than chasing it.

Each agent wires the starter, and the hooks beside it, to its own hook surface. Before you touch any wiring, read
"Wiring details per surface" in [docs/agent-compatibility.md](docs/agent-compatibility.md). On Claude Code the hooks,
and the skills this repository's own work needs, are plugins of the `agent-standards` marketplace on GitHub, installed once per clone at project scope, so a session runs the installed copies until `claude plugin update` refreshes them, and
`claude --plugin-dir` runs the working tree's for one session, as "Claude Code plugins on a contributor's machine" in [CONTRIBUTING.md](CONTRIBUTING.md) shows.

| Agent | Wiring | Gate matcher |
| --- | --- | --- |
| Claude Code | the eight `hook-<name>` plugins, wired in [tools/plugins.yaml](tools/plugins.yaml) and switched on from the repository's own marketplace on GitHub by the generated [.claude/settings.json](.claude/settings.json), which wires no hook itself | `^(Edit\|Write\|MultiEdit\|NotebookEdit\|Bash\|PowerShell\|WebFetch\|WebSearch)$` |
| Codex | inline `[[hooks.*]]` tables in [.codex/config.toml](.codex/config.toml) | `^(Bash\|shell\|apply_patch\|Edit\|Write\|NotebookEdit)$` |
| OpenCode 1.x and 2.x, Kilo Code | [.agents/plugin/hooks.js](.agents/plugin/hooks.js), one default export `{ id, server, setup }`, declared by its directory `./.agents/plugin` in the `plugin` array of [opencode.json](opencode.json), or its copy in `.opencode/plugins/agent-standards/`, which OpenCode 2.x finds with no declaration | none, every tool call |
| GitHub Copilot | [.github/hooks/preflight.json](.github/hooks/preflight.json) | `bash\|powershell\|create\|edit\|apply_patch` |

Verified against Claude Code 2.1.281, Codex 0.156.1, OpenCode 1.18.32, and Kilo Code 7.7.9. The dual-format plugin was measured on OpenCode 1.19.0 and 2.0.26 and Kilo Code 7.8.9. GitHub Copilot CLI was
last verified on 1.0.81 and is not installed here, so nothing above was re-measured against it. The Claude Code hook plugins were measured on 2.1.314 in the sandbox.

---

## What this repo is

agent-standards is a single source of AI-agent configuration (skills, subagents, MCP servers, preflight hooks, shared
instructions) that other projects import and update by Git selective checkout. The canonical
[subagents/](subagents/) source and the [tools/](tools/) generator stay here and are never imported downstream.

The load-bearing distinction is **canonical vs generated**. Some trees are hand-edited here, some are emitted by a
script and must never be hand-edited, and some are symlinks the generator creates and repairs.

| Tree | Status | How to edit |
| --- | --- | --- |
| `subagents/*.md` | canonical | edit directly, then regenerate |
| `.agents/skills/*/SKILL.md` and its `references/**/*.md` | canonical | edit directly, keep the manifest short and the depth in `references/` |
| `.agents/hooks/<hook>/*.py`, one folder per hook, and the Claude-only and Copilot-only hooks in `.agents/hooks/claude/<hook>/` and `.agents/hooks/copilot/<hook>/` | canonical | edit directly, then run the pytest suite |
| `tasks.md` | runtime state, git-ignored | written by the hook and by the model, never committed |
| `.agents/plugin/hooks.js`, `.agents/plugin/index.js` | canonical | edit directly, `index.js` only re-exports |
| `AGENTS.md.example`, `docs/*.md` | canonical | edit directly |
| `tools/*.py`, `tools/tests/*.py`, `tools/pyproject.toml` | canonical | edit directly, then run the pytest suite |
| `tools/plugins.yaml`, and `.claude-plugin/marketplace.json` and `.claude/settings.json` generated from it | canonical plugin map (hook, server and bundle versions, each hook's Claude Code wiring, every skill and subagent in one bundle, the plugins this repository's own sessions switch on), the generated marketplace: one plugin per skill, subagent, hook and server, plus the bundles, and this repository's own settings | edit the map, never the generated files, then run `python tools/gen_plugins.py` |
| `.claude/agents/<name>/<name>.md` | generated (Claude front matter with a `skills` key, one folder per agent) | never hand-edit, run the generator |
| `.agents/agents/*.md` | generated (OpenCode format) | never hand-edit, run the generator |
| `.codex/agents/*.toml` | generated (Codex TOML) | never hand-edit, run the generator |
| `.github/agents/*.agent.md` | generated (Copilot `*.agent.md`) | never hand-edit, run the generator |
| `.opencode/agents`, `.kilo/agents` | symlinks to `../.agents/agents` | created and repaired by the generator |
| `.agents/skills/quality-loop/tools/crapper/`, `dryer/`, `mutator/`, `VERSIONS`, `constraints.txt` | vendored: Robert C. Martin's tools copied unchanged at the commits `VERSIONS` pins | never hand-edit, only `tools/update_quality_tools.py` changes them |
| `.agents/skills/quality-loop/tools/run`, `run.cmd`, `run.py`, `quality_loop/`, `.gitattributes` | canonical: the wrapper that builds the tools' environments and runs them | edit directly, then run the pytest suite |

Regenerate the subagent trees and repair the symlinks after any `subagents/*.md` change:

```bash
python tools/gen_subagents.py
```

On Windows, every symlink checks out as a plain text file unless Developer Mode is on and `core.symlinks` is set before
cloning. The commands are under "Cloning on Windows" in [CONTRIBUTING.md](CONTRIBUTING.md).

Full layout: [docs/repository-layout.md](docs/repository-layout.md). Who reads what:
[docs/agent-compatibility.md](docs/agent-compatibility.md). This repo uses no OpenSpec. The template's is for consumers.

---

## Repo conventions

On top of the global rules in `~/.claude/CLAUDE.md`:

- **The consumer boundary is the filename case.** A consumer gets the configuration the import pulls and the UPPERCASE documents
  under `docs/`. Lowercase documents, [README.md](README.md), [e2e/](e2e/), [sandbox-agent/](sandbox-agent/),
  [subagents/](subagents/) and [tools/](tools/) never ship, so no shipped document may link into them: the link resolves here and
  404s there. [global/](global/) ships only through the global install in [docs/GLOBAL_SETUP.md](docs/GLOBAL_SETUP.md), so no
  project-import pathspec may name it. [main-thread-allowlist.txt](main-thread-allowlist.txt) never ships by either route.
- **Markdown lint.** The rules live in [.agents/hooks/markdown-lint-check/_check_markdown.py](.agents/hooks/markdown-lint-check/_check_markdown.py), which ships so the lint hook works downstream, and [tools/check-markdown.py](tools/check-markdown.py) only runs them. They cover every human-facing document but this
  `AGENTS.md`, whose style matches anyway. One runnable command per fenced code block, language tag, no `#` comments.
- **One server list, one pinned command per server.** The `servers` list of [tools/plugins.yaml](tools/plugins.yaml) holds every server block, each on an exact version. [opencode.json](opencode.json), [.codex/config.toml](.codex/config.toml), [.vscode/mcp.json](.vscode/mcp.json) and
  [.github/mcp.json](.github/mcp.json) carry that set and change together. No root `.mcp.json` ships, because the Copilot CLI reads one in place of `.github/mcp.json`. Claude Code takes every server, `context7` included, as an `mcp-<server>` plugin at project scope, never at user scope.
  Each difference has its reason under "What ships" in [docs/MCP_SETUP.md](docs/MCP_SETUP.md), and [tools/tests/test_mcp_pins.py](tools/tests/test_mcp_pins.py) fails on a command that floats.
- **No substitution token may appear in [opencode.json](opencode.json).** Kilo Code rejects the whole file on a `{env:VAR}`, which
  drops the MCP block and the `plugin` array that declares the gate. Local servers inherit the environment instead, and `context7`
  ships with no `headers` block. The detail is in [docs/MCP_SETUP.md](docs/MCP_SETUP.md) and nowhere else.
- **One gate, one rule, one wording.** A behaviour change is a change to
  [.agents/hooks/preflight-gate/gate_rules.py](.agents/hooks/preflight-gate/gate_rules.py) plus a case in
  [tools/tests/test_preflight_gate.py](tools/tests/test_preflight_gate.py), never a second copy of the logic and never a rule in the starter `preflight_gate.py`. The
  `tools/tests/test_reminder_*.py` suites compare each reminder copy in a wiring file to its canonical source.
- **One source of the reply rules.** [.agents/instructions/reply-rules.md](.agents/instructions/reply-rules.md) is the one source, and its Status block section the one definition of the status block. The updaters in [global/bin/](global/bin/) generate every other copy, and the block in [global/AGENTS.md.example](global/AGENTS.md.example) is that generated text. No reminder carries the status block, it points at the rules. [tools/tests/test_reply_rules_copies.py](tools/tests/test_reply_rules_copies.py), [tools/tests/test_status_template.py](tools/tests/test_status_template.py) and [tools/tests/test_update_global.py](tools/tests/test_update_global.py) fail when a copy drifts. No hook checks a reply for the block.
- **The tooling is a package under [tools/](tools/).** [tools/pyproject.toml](tools/pyproject.toml) is the only place
  a dependency or a version is written, each an exact pin with no lock file, and `--group` needs pip 25.1 or newer.
- This file and the template obey the rules they ship. `AGENTS.md` and `AGENTS.md.example` follow "Writing
  AGENTS.md files" in [AGENTS.md.example](AGENTS.md.example), and [tools/check-agents-md.py](tools/check-agents-md.py)
  fails CI on a tracked `CLAUDE.md` or a file over its limit. Detail goes to `docs/`, never back in here.
- **CI runs on every pull request and every push to `master`,** with four parallel jobs: `actionlint`, `validate` for
  the local checks, `sandbox` for the containerised suite, and `quality-loop` for the samples. Before you push, run
  every command under "Local checks" in [CONTRIBUTING.md](CONTRIBUTING.md), which are the checks `validate` runs.
- **[.github/workflows/agent-live-tests.yml](.github/workflows/agent-live-tests.yml) is a separate workflow and never
  part of CI.** It runs only on `workflow_dispatch` and drives each agent against a real model with
  `REQUESTY_API_KEY` (Claude Code, OpenCode, Kilo Code) or `OPENAI_API_KEY` (Codex and Copilot on `gpt-6-luna`), so
  every run spends money. Start it only with the user's explicit approval for that one run.

---

## Adding or changing things

- **A skill or a subagent:** before adding one, read "Adding a new skill" or "Adding a new subagent" in
  [CONTRIBUTING.md](CONTRIBUTING.md). A subagent's source and its four generated trees are committed together, and
  each kind bumps its count badge in [README.md](README.md) and its count on the social card.
- **An MCP server:** add an entry with its block, pinned as "Updating a pinned server" in [docs/MCP_SETUP.md](docs/MCP_SETUP.md) says, to the `servers` list of [tools/plugins.yaml](tools/plugins.yaml) and to `mcp-all`, and the block to the four files that carry the full set. Document it in [docs/MCP_SETUP.md](docs/MCP_SETUP.md),
  and bump the MCP count in the badge and on the social card. A file that leaves a server out or ships it switched off
  gets its reason under "What ships" there, never a silent gap.
- **A shipped document:** name it in UPPERCASE under `docs/`, add its path to every
  `git checkout agent-standards/master --` pathspec that delivers documents (the Quickstart and all five per-agent blocks
  in [README.md](README.md), the import in
  [docs/AGENT_TOOLING.md](docs/AGENT_TOOLING.md), and both shell sections of [docs/AGENTS-UPDATE.md](docs/AGENTS-UPDATE.md)),
  and list it under Shipped in the README docs map. A document a consumer cannot pull is not shipped, whatever its name says.
- **A gate rule:** follow "One gate, one rule, one wording" above, and leave the wiring files alone unless the hook
  surface itself changed. A wiring change also needs the sandbox in [sandbox-agent/](sandbox-agent/README.md).

---

## Subagents and skills

`agent-engineer` owns every skill, subagent definition, hook wiring, MCP server block and this file, and does the web
research the gate denies the main thread. `markdown-writer` owns docs, `python-patterns` the generator, hooks and lint
scripts, `bash` and `powershell` the update scripts in [docs/AGENTS-UPDATE.md](docs/AGENTS-UPDATE.md), and
`code-reviewer` runs before any merge.

---

## Working Principles

1. **Think, simplify, stay surgical, verify.** The four principles in [AGENTS.md.example](AGENTS.md.example) apply
   here unchanged, and the `coding-standards` skill governs what the code should look like.
2. **Live progress by tool, not prose.** Keep a todowrite list current on any task of more than one step, start a
   session goal with the goal tool for long work, and use notify_user only when the user must act right now. The
   status block of a reply follows [.agents/instructions/reply-rules.md](.agents/instructions/reply-rules.md).
3. **Number every question** the user must answer, as the Questions and Numbers sections of the reply rules say. The
   question_numbering_check hook denies the next tool call when a reply carries an unnumbered question.

---

## Maintenance follow-ups

- **Copilot `userPromptTransformed` is documented only for the CLI and the cloud agent**
  (`https://docs.github.com/en/copilot/reference/hooks-reference`). Confirm VS Code and JetBrains fire it, note it here.
- **The Copilot `preToolUse` payload carries no agent identifier,** so no gate rule fires on that surface. When one
  lands, pass it with `--subagent` from [.github/hooks/preflight.json](.github/hooks/preflight.json) and set
  `GATE_KNOWN_GAP=0` in [sandbox-agent/live/copilot.sh](sandbox-agent/live/copilot.sh) in the same change.
- **Whether a Codex `Stop` hook can reject a reply is not measured.** Confirm it and say so plainly here. The markdown lint and the standards advisory stay Claude-only, because Codex sends an `apply_patch` edit to `PostToolUse` as patch text in `tool_input.command` (`https://developers.openai.com/codex/hooks`), which neither hook parses, and that path is not measured here.
- **JetBrains Copilot MCP is global-only and undocumented,** read from `~/.config/github-copilot/intellij/mcp.json`,
  so no JetBrains MCP file ships here. Ship one if GitHub documents a per-project path
  (`https://docs.github.com/en/copilot/how-tos/provide-context/use-mcp/extend-copilot-chat-with-mcp`).
- OpenCode 2.x runs only the first plugin copy with a given id, measured on 2.0.28, 2.4.2 and 2.5.1 and written in `packages/core/src/plugin/supervisor.ts` at each of those tags, so an `.agents`-layout project has no gate beside a global copy. Re-measure on each new 2.x release, and drop the limit under "Wiring details per surface" in [docs/agent-compatibility.md](docs/agent-compatibility.md) when 2.x runs every copy or the plugin copies stop sharing one id.
