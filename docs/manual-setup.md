# Manual setup

Fallback steps for when the standard import needs a hand, plus a per-agent start reference. The Step 1 checkout in
[AGENT_TOOLING.md](AGENT_TOOLING.md) normally does everything. Reach for this file when:

- Symlinks did not survive the checkout, which is the usual Windows failure.
- You want to know which command starts which agent.
- You are wiring a project up without the `git remote add` flow.

This file stays in the agent-standards repo only. It is not shipped to consumer projects.

---

### Prerequisites

Git for the checkout, Python 3 for the hooks, and Node only if you run OpenCode or Kilo Code, whose gate adapter is
[.agents/plugin/hooks.js](../.agents/plugin/hooks.js). Every script in [.agents/hooks/](../.agents/hooks/) is Python,
and every wiring discards a failed call so a broken hook can never break a session, so a missing interpreter reads as
an allow rather than an error. Confirm one answers. PowerShell:

```powershell
python --version
```

Unix shell:

```bash
python3 --version
```

---

### Repairing the symlinks

Three paths are symlinks, and all three are load-bearing:

| Link | Points at | Who breaks without it |
| --- | --- | --- |
| `.claude/skills` | `../.agents/skills` | Claude Code, which reads no other skills path |
| `.opencode/agents` | `../.agents/agents` | OpenCode, which then has no subagents |
| `.kilo/agents` | `../.agents/agents` | Kilo Code, same |

Check what you actually have before repairing anything. PowerShell:

```powershell
Get-Item .claude/skills, .opencode/agents, .kilo/agents | Select-Object Name, LinkType, Target
```

Unix shell:

```bash
ls -l .claude/skills .opencode/agents .kilo/agents
```

A healthy result shows three links. A broken checkout leaves small text files containing the target path instead. If
that is what you see, delete them and recreate the links.

#### Windows

Enable Developer Mode first (Settings, System, For developers), or run the shell as Administrator. Then, from the
project root:

```powershell
New-Item -ItemType SymbolicLink -Path .claude\skills -Target ..\.agents\skills
```

```powershell
New-Item -ItemType SymbolicLink -Path .opencode\agents -Target ..\.agents\agents
```

```powershell
New-Item -ItemType SymbolicLink -Path .kilo\agents -Target ..\.agents\agents
```

Then tell git to honour symlinks so the next checkout does not undo this:

```powershell
git config core.symlinks true
```

#### Linux or macOS

From the project root:

```bash
ln -s ../.agents/skills .claude/skills
```

```bash
ln -s ../.agents/agents .opencode/agents
```

```bash
ln -s ../.agents/agents .kilo/agents
```

Inside this repository there is a shortcut for the two agent links, because the generator owns them:

```bash
python tools/gen_subagents.py
```

That recreates `.opencode/agents` and `.kilo/agents` if they are missing or pointing at the wrong place. It does not
touch `.claude/skills`, which has nothing to do with subagent generation.

---

### Activating the imported files

There is only one rename left. Config files ship as real files now.

PowerShell:

```powershell
Rename-Item AGENTS.md.example AGENTS.md
```

Unix shell:

```bash
mv AGENTS.md.example AGENTS.md
```

[opencode.json](../opencode.json), [.codex/config.toml](../.codex/config.toml),
[.vscode/mcp.json](../.vscode/mcp.json), and [.github/mcp.json](../.github/mcp.json) arrive ready to use and hold the full set. Claude Code takes every server, `context7` included, as an `mcp-<server>` plugin, and no root `.mcp.json` ships, as "What ships" in [MCP_SETUP.md](MCP_SETUP.md#what-ships) explains. Follow
[MCP_SETUP.md](MCP_SETUP.md) to install the prerequisites, acquire the keys, and export the environment variables.
Only the server plugins and the `context7` header of `.github/mcp.json` resolve a placeholder, `${VAR}` with a default. Every other value in the four files is a literal: a local
MCP server inherits the environment of the process that started the agent, so exporting the variable is what makes
the token arrive.

Three more lines belong in the project's own `.gitignore`. `.agents/hooks/task-list-sync/task_list_sync.py` mirrors the live session
task list into `tasks.md` at the project root so the plan survives a compaction, and that is per-session working
state, never shared history, as are its widget and the temporary `.tasks.*.tmp` files both are written through. PowerShell:

```powershell
Add-Content .gitignore "`n/tasks.md`n/.agents/tasks.widget.json`n.tasks.*.tmp"
```

Unix shell:

```bash
printf '\n/tasks.md\n/.agents/tasks.widget.json\n.tasks.*.tmp\n' >> .gitignore
```

---

### Per-agent start reference

All five agents share the same instructions and the same skills. Pick whichever you prefer.

#### Claude Code

Reads [AGENTS.md](../AGENTS.md) natively on 2.1.277 and later, because the project has no `CLAUDE.md`. Add none, or
Claude Code stops reading `AGENTS.md`. Skills come through the `.claude/skills` symlink, subagents from
[.claude/agents/](../.claude/agents/), hooks from the eight hook plugins of the repository's own marketplace on GitHub, which
[.claude/settings.json](../.claude/settings.json) switches on. Accept the workspace trust dialog, because Claude Code
loads those plugins only in a trusted folder, and install them once in the clone, as "Claude Code plugins on a
contributor's machine" in [CONTRIBUTING.md](../CONTRIBUTING.md) shows.

```bash
claude
```

#### Codex

Reads [AGENTS.md](../AGENTS.md) and [.agents/skills/](../.agents/skills/) natively. Custom agents come from
[.codex/agents/](../.codex/agents/) as TOML, and [.codex/config.toml](../.codex/config.toml) carries both the MCP
servers and the gate hooks.

```bash
codex
```

Codex loads that whole project layer only after you trust the project once, so approve it on first run or nothing in
`.codex/` applies. Global settings stay in `~/.codex/config.toml`:

```toml
project_doc_max_bytes = 65536
```

#### OpenCode

Reads [AGENTS.md](../AGENTS.md) and [.agents/skills/](../.agents/skills/) natively, subagents through the
`.opencode/agents` symlink. [opencode.json](../opencode.json) at the project root carries the MCP servers and declares
the gate plugin by path.

```bash
opencode
```

`opencode.json` stays at the project root, because that is the only place Kilo Code looks. OpenCode 1.x and 2.x also
read [.opencode/opencode.json](../.opencode/opencode.json) and merge it over the root one. It ships with nothing but
the native edit backstop, in the OpenCode 2.x `permissions` form, which Kilo Code ignores. OpenCode 1.x refuses to
start on that form, so on 1.x copy [.opencode/opencode.json.v1](../.opencode/opencode.json.v1), the same rule in the
1.x `permission` form, over it, and copy it again after every update. PowerShell:

```powershell
Copy-Item .opencode/opencode.json.v1 .opencode/opencode.json
```

Unix shell:

```bash
cp .opencode/opencode.json.v1 .opencode/opencode.json
```

What each version does with the two files is under "Hook enforcement" in
[agent-compatibility.md](agent-compatibility.md).

#### Kilo Code

Reads [AGENTS.md](../AGENTS.md) and [.agents/skills/](../.agents/skills/) natively, subagents through the
`.kilo/agents` symlink. Kilo accepts [opencode.json](../opencode.json) as a project config filename, so it picks up
the same MCP block and the same plugin declaration as OpenCode. Its own configuration root is `.kilo/`, not the old
`.kilocode/`.

Kilo does not expand `{env:VAR}` in project-level config, and it does not leave the placeholder standing either. It treats an environment reference as a fatal error and rejects the whole file, which would leave Kilo with no MCP servers and no preflight gate, so `opencode.json` ships without any. Run `kilocode config check` after editing it: it prints `No config warnings.` when the file is accepted. Local servers get their tokens from the environment you exported. Context7 therefore ships unauthenticated, and OpenCode and Kilo Code use its free tier. No global `~/.config/kilo/kilo.jsonc` takes a paid key instead, because no agent keeps an MCP server at user or global scope, as [Where a server is declared](MCP_SETUP.md#where-a-server-is-declared) explains.

#### GitHub Copilot

Reads [AGENTS.md](../AGENTS.md) and [.agents/skills/](../.agents/skills/) natively across VS Code, the JetBrains
plugin, the CLI, and the cloud agent. Subagents live in [.github/agents/](../.github/agents/) as `*.agent.md`, and the
gate ships as [.github/hooks/preflight.json](../.github/hooks/preflight.json). No bridge instruction file is needed.
Start it inside your editor, or from a terminal:

```bash
copilot
```

MCP differs per surface: VS Code reads [.vscode/mcp.json](../.vscode/mcp.json), the CLI reads
[.github/mcp.json](../.github/mcp.json),
the JetBrains plugin reads a global file only, and the cloud agent takes JSON pasted into
a repository settings page. See [MCP_SETUP.md](MCP_SETUP.md#the-copilot-cli-and-githubmcpjson).

---

### Invoking skills

The slash-syntax reference lives in [AGENT_TOOLING.md](AGENT_TOOLING.md#invoking-skills), so consumer projects get it
through the shipped document. Same content, one source.
