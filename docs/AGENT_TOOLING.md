# Agent Standards and OpenSpec

This project imports a central set of AI agent standards from a shared repository:

- Skills in [.agents/skills/](https://github.com/Lukk17/agent-standards/tree/master/.agents/skills): reusable procedural guidance. Codex, OpenCode, Kilo Code, and
  every GitHub Copilot surface read this directory natively. Claude Code takes the same skills as plugins. Each skill
  carries standard front matter (`name`, `description`, and optionally `license` or `compatibility`) per the open
  [Agent Skills specification](https://agentskills.io/specification), and its description names the phrases that
  should trigger it.
- Subagents generated into
  [.agents/agents/](https://github.com/Lukk17/agent-standards/tree/master/.agents/agents) (OpenCode markdown, shared by OpenCode and Kilo Code through symlinks),
  [.codex/agents/](../.codex/agents/) (TOML), and [.github/agents/](../.github/agents/) (`*.agent.md`), and into one `agent-<name>` plugin each for Claude Code.
- Instructions in [AGENTS.md](../AGENTS.md): shared rules every agent reads natively, Claude Code included as long as
  the project holds no `CLAUDE.md`. See [instruction files](#instruction-files).
- A preflight gate in [.agents/hooks/preflight-gate/preflight_gate.py](https://github.com/Lukk17/agent-standards/blob/master/.agents/hooks/preflight-gate/preflight_gate.py), one shared rule wired into every agent's hook surface, with the rules themselves in [.agents/hooks/preflight-gate/gate_rules.py](https://github.com/Lukk17/agent-standards/blob/master/.agents/hooks/preflight-gate/gate_rules.py) beside it, that actually blocks work rather than just asking for it, plus three hooks beside it in [.agents/hooks/](https://github.com/Lukk17/agent-standards/tree/master/.agents/hooks): a reply formatting check, a markdown lint pass after an edit, and a task-list mirror that keeps the session plan alive across a compaction. On Claude Code an advisory check also warns after an edit about an action not pinned to a commit SHA, an image on `:latest`, a Spring Data `@Query` string, or a divider banner in a test, and never blocks.
- MCP servers in five real config files, one per agent surface.
- OpenSpec, optional, for spec-driven feature work.

---

### Importing the standards

The standards arrive through a Git selective checkout. Only production-ready folders and the one template file are
pulled. The remote is read-only: its push URL is set to an invalid address, so you can pull updates but never push.

#### Step 0, prerequisites

Git pulls the files. Python 3.9 or newer runs the hooks: every script in [.agents/hooks/](https://github.com/Lukk17/agent-standards/tree/master/.agents/hooks) is Python, and
every wiring lets the call go ahead when its hook fails, which means a missing or older interpreter reads as an
allow. The gate is then wired and disarmed, silently. A wiring that runs in PowerShell takes `python3`, `python` or
the `py` launcher, and the Claude Code hooks run in PowerShell when Git for Windows is not installed, so Git Bash is
optional for them. Check the interpreter before you rely on it. PowerShell:

```powershell
python --version
```

When the python.org installer put only the `py` launcher on the path, check it instead. PowerShell:

```powershell
py --version
```

Unix shell:

```bash
python3 --version
```

Node is needed only for OpenCode and Kilo Code, whose gate adapter is
[.agents/plugin/hooks.js](https://github.com/Lukk17/agent-standards/blob/master/.agents/plugin/hooks.js), loaded by their own runtime. The other three agents need none.

Windows also needs symlinks. Two paths in this import are symlinks (`.opencode/agents` and
`.kilo/agents`). Without symlink support git writes them as ordinary text files holding the target path, and the
agents that depend on them silently see nothing. Turn on Developer Mode (Settings, System, For developers), then tell
git to honour symlinks, from inside the project you are importing into. PowerShell:

```powershell
git config core.symlinks true
```

Unix shell:

```bash
git config core.symlinks true
```

Adding `--global` to that command sets it for every repository on the machine, including clones you have not made
yet, which is the form to use if you import the standards into more than one project.

To keep git from running the configuration of a bare repository hidden inside a project, set `safe.bareRepository` as
"Prerequisites" in [GLOBAL_SETUP.md](GLOBAL_SETUP.md#prerequisites) describes.

#### Step 1, initial import

Add the read-only remote. PowerShell or Unix shell, same command:

```bash
git remote add agent-standards https://github.com/Lukk17/agent-standards
```

Block pushes to it:

```bash
git remote set-url --push agent-standards no_push
```

Fetch:

```bash
git fetch agent-standards
```

Pull the production-ready paths. They leave out `.claude/skills`, `.claude/agents` and `.claude/settings.json`, because Claude Code takes its skills, subagents and hooks from the plugin marketplace, as [Claude Code plugins](#claude-code-plugins) explains:

```bash
git checkout agent-standards/master -- .agents .claude/workflows .opencode .kilo .codex .github/agents .github/hooks .vscode/mcp.json .github/mcp.json opencode.json docs/AGENT_TOOLING.md docs/MCP_SETUP.md docs/GLOBAL_SETUP.md docs/AGENTS-UPDATE.md AGENTS.md.example
```

Rename the one template. PowerShell:

```powershell
Rename-Item AGENTS.md.example AGENTS.md
```

Unix shell:

```bash
mv AGENTS.md.example AGENTS.md
```

Then ignore the agent task list. `.agents/hooks/task-list-sync/task_list_sync.py` mirrors the live session task list into `tasks.md`
at the project root so the plan survives a compaction, and that file is per-session working state rather than shared
history. The same hook writes the generated `.agents/tasks.widget.json` snapshot beside it, which is ignored too, and
writes each file through a temporary `.tasks.*.tmp` file, ignored as well, which only a killed write leaves behind.
The runner `event` hook keeps both files in sync whenever a `todo.updated` bus event arrives.
PowerShell:

```powershell
Add-Content .gitignore "`n/tasks.md`n/.agents/tasks.widget.json`n.tasks.*.tmp"
```

Unix shell:

```bash
printf '\n/tasks.md\n/.agents/tasks.widget.json\n.tasks.*.tmp\n' >> .gitignore
```

On OpenCode 1.x only, put the 1.x form of the edit backstop in place. The default
[.opencode/opencode.json](../.opencode/opencode.json) is written for OpenCode 2.x and Kilo Code ignores it, but 1.x
refuses to start on it with "V2 permissions are not supported by OpenCode V1", so
[.opencode/opencode.json.v1](../.opencode/opencode.json.v1) carries the same rule in the form 1.x reads. Copy it again
after any later checkout that names `.opencode`. PowerShell:

```powershell
Copy-Item .opencode/opencode.json.v1 .opencode/opencode.json
```

Unix shell:

```bash
cp .opencode/opencode.json.v1 .opencode/opencode.json
```

For Claude Code, add the marketplace to the project and install the plugins. Skip these five commands in a project that never runs Claude Code. PowerShell or Unix shell, same command:

```bash
claude plugin marketplace add Lukk17/agent-standards --scope project
```

Install `core`, the skills that subagents in two or more domains preload:

```bash
claude plugin install core@agent-standards --scope project
```

Install each domain bundle the project needs, and no other, such as `python`. Every bundle and what it holds is in the upstream [marketplace.json](https://github.com/Lukk17/agent-standards/blob/master/.claude-plugin/marketplace.json):

```bash
claude plugin install python@agent-standards --scope project
```

Keep the bundle `all`, every domain at once, for a model with a 1M token context window: Claude Code gives the skill list 1% of the window, as [GLOBAL_SETUP.md](GLOBAL_SETUP.md#claude-code) measures, and on a 200k window it drops descriptions past that, so the model stops picking those skills.

Install the hooks, the preflight gate included:

```bash
claude plugin install hooks-all@agent-standards --scope project
```

Install the `context7` documentation server. Claude Code takes every MCP server as its own plugin, and each other server the project uses installs the same way, as [Adding a server to Claude Code](MCP_SETUP.md#adding-a-server-to-claude-code) shows:

```bash
claude plugin install mcp-context7@agent-standards --scope project
```

That is the whole setup. Commit when you are ready, the `.claude/settings.json` the install commands wrote included.

What you just pulled:

- [.agents/skills/](https://github.com/Lukk17/agent-standards/tree/master/.agents/skills), the canonical skills, plus [.agents/agents/](https://github.com/Lukk17/agent-standards/tree/master/.agents/agents), the shared
  OpenCode-format subagents, [.agents/hooks/](https://github.com/Lukk17/agent-standards/tree/master/.agents/hooks), the hook scripts, and
  [.agents/plugin/hooks.js](https://github.com/Lukk17/agent-standards/blob/master/.agents/plugin/hooks.js), the OpenCode and Kilo adapter for the gate.
- [.claude/workflows/](../.claude/workflows/): the folder holding the [skill audit](#auditing-the-skills). The rest of `.claude/` upstream, its `skills` symlink, its `agents/` tree and its `settings.json`, stays out, because the plugins carry the same skills, subagents and hooks. The import holds no `CLAUDE.md`, on
  purpose, see [instruction files](#instruction-files).
- `.opencode/agents` and `.kilo/agents`: symlinks into [.agents/agents/](https://github.com/Lukk17/agent-standards/tree/master/.agents/agents). One tree, two agents.
- [.opencode/opencode.json](../.opencode/opencode.json) and [.opencode/opencode.json.v1](../.opencode/opencode.json.v1):
  a native edit backstop that denies the main session an edit of any project file but `tasks.md`, for a runtime where
  the plugin gate never fires. The first is the OpenCode 2.x form, the second the OpenCode 1.x form, and Kilo Code
  reads neither.
- [.codex/](../.codex/): the generated TOML custom agents and `config.toml`, which holds both the Codex MCP servers
  and the Codex gate hooks inline.
- [.github/agents/](../.github/agents/) and [.github/hooks/preflight.json](../.github/hooks/preflight.json): Copilot
  subagents and its hook configuration.
- [opencode.json](../opencode.json), [.vscode/mcp.json](../.vscode/mcp.json), and
  [.github/mcp.json](../.github/mcp.json): the remaining MCP config files. These are real files, ready to use, not
  templates. Claude Code reads none of them and takes every server as a plugin, see [MCP servers](#mcp-servers).
- The shipped documents: [AGENT_TOOLING.md](AGENT_TOOLING.md), [MCP_SETUP.md](MCP_SETUP.md),
  [GLOBAL_SETUP.md](GLOBAL_SETUP.md), and [AGENTS-UPDATE.md](AGENTS-UPDATE.md), plus
  [AGENTS.md.example](../AGENTS.md.example) to rename.

What you did not pull, and never will: the `subagents/` canonical source and the `tools/` generator. Both stay
upstream.

Verify the symlinks survived before you go further. PowerShell:

```powershell
Get-Item .opencode/agents, .kilo/agents | Select-Object Name, LinkType, Target
```

Unix shell:

```bash
ls -l .opencode/agents .kilo/agents
```

If either came through as a small text file instead of a link, go back to Step 0 and redo the checkout.

#### Step 2, pulling future updates

[docs/AGENTS-UPDATE.md](AGENTS-UPDATE.md) ships from upstream, holds the per-shell update commands, and refreshes
itself on every run. Open it and run the block for your shell. It refreshes the shipped documents, all four hook
scripts and the plugin, the Copilot hook file, and only the skills, subagents
and saved Claude Code workflows already present in your tree. Nothing new appears behind your back. Claude Code's plugins update through the marketplace instead, with the two update commands under [Installing the plugins](#installing-the-plugins).

It deliberately leaves your `AGENTS.md`, your five MCP config files, and `.claude/settings.json` alone. Those are
yours. A project imported before agent-standards stopped shipping `.claude/CLAUDE.md` still has one, and
[retiring .claude/CLAUDE.md](AGENTS-UPDATE.md#retiring-claudeclaudemd) says how to remove it. When you do want an
upstream change in one of the configuration files, each shell section of that document ends with a diff command and a
checkout for all five, and [what this skips](AGENTS-UPDATE.md#what-this-skips-and-why) names which half of each file
is yours.

---

### Claude Code plugins

Claude Code takes its skills, subagents and hooks as plugins from the upstream marketplace, not from the checkout, and its MCP servers too, so a project installs only what it uses. The marketplace is the [marketplace.json](https://github.com/Lukk17/agent-standards/blob/master/.claude-plugin/marketplace.json) on the upstream `master`, and every skill, every subagent, every Claude Code hook and every MCP server is its own plugin there, with its own version. Bundles install a group of plugins by name and hold no files. Every hook is a plugin, the three reminders the hook plugins print at session start, on each prompt and when a subagent starts included. `AGENTS.md` still arrives by Git, through the import in [Step 1](#step-1-initial-import), because no plugin can add it.

| Plugin | What it installs |
| --- | --- |
| The skill's own name, such as `python-patterns` | That one skill |
| `agent-<name>`, such as `agent-python-pro` | That one subagent and every skill it preloads |
| `hook-<name>`, such as `hook-preflight-gate` or `hook-preflight-reminder` | One Claude Code hook, with its events, matcher and command in the plugin itself |
| `mcp-<server>`, such as `mcp-mongodb` | One MCP server, on a pinned version. Install it at project scope only |
| `core`, one bundle per domain such as `python`, and the host groups `linux`, `windows-and-mac`, `homelab` and `personal-tools` | The plugins of that group |
| `all`, `hooks-all` and `mcp-all` | `core` and every domain, every hook, every MCP server |

The plugins are the one route for Claude Code, because of double loading. Claude Code loads a project skill and a plugin skill of the same name side by side, "because plugin skills are namespaced as `/plugin-name:skill-name`" ([skills docs](https://code.claude.com/docs/en/skills), "Resolve skills that share a name", read 2026-11-23), so a project that both imports `.claude/` and enables the plugins lists every skill and subagent twice, one under each name. The Git import in [Step 1](#step-1-initial-import) leaves `.claude/skills` and `.claude/agents` out and serves OpenCode, Kilo Code, Codex and Copilot beside the plugins. The GitHub Copilot CLI reads the same marketplace for the skill and MCP server plugins only: it "also looks for the `marketplace.json` file in the `.claude-plugin/` directory", while its plugin agents are `.agent.md` files and its hooks use their own format ([Copilot CLI plugin reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference)).

#### Installing the plugins

Every command below installs at project scope, which records the marketplace and the plugin in the project's `.claude/settings.json` for everyone who works there. A plugin that carries an MCP server must be installed at project scope and never at user scope, the default of `claude plugin install`, because a plugin at user scope is on in every project on the machine and its server would start in every chat. [MCP_SETUP.md](MCP_SETUP.md#adding-a-server-to-claude-code) has the vendor quotes. A bundle that carries no server may also be installed with the user scope, for every project on the machine: `core` and the bundles you use in every project, never `all`, and never `mcp-all` or an `mcp-<server>` plugin. [GLOBAL_SETUP.md](GLOBAL_SETUP.md#claude-code) has those commands, the listing sizes behind the choice, and what `hooks-all` with the user scope switches on in every project.

Add the marketplace to the project once:

```bash
claude plugin marketplace add Lukk17/agent-standards --scope project
```

Install one skill:

```bash
claude plugin install python-patterns@agent-standards --scope project
```

Install one subagent, which brings the skills it preloads:

```bash
claude plugin install agent-python-pro@agent-standards --scope project
```

Install one hook:

```bash
claude plugin install hook-preflight-gate@agent-standards --scope project
```

Install one MCP server, here `mongodb`. `mcp-context7` and each of the other seven install the same way:

```bash
claude plugin install mcp-mongodb@agent-standards --scope project
```

Install one domain bundle, such as `python`:

```bash
claude plugin install python@agent-standards --scope project
```

`all` installs `core` and every domain. The host groups, `hooks-all` and `mcp-all` stay separate installs. Install `all` only for a model with a 1M token context window, because on a 200k window its skill list is larger than the 1% of the window Claude Code gives it and descriptions get dropped:

```bash
claude plugin install all@agent-standards --scope project
```

Claude Code does not refresh this marketplace in the background. Refresh it first:

```bash
claude plugin marketplace update agent-standards
```

Then update each plugin you installed, such as:

```bash
claude plugin update agent-python-pro@agent-standards
```

A plugin updates only when its version rises, and every change upstream raises the version of each plugin it touches. Each version is also tagged `<name>--v<version>` upstream. A GitHub tag ruleset on `*--v*`, under which only GitHub Actions creates such a tag and nobody updates or deletes one, is the prevention, and a check of every tag against the marketplace on `master`, run on every tag push and deletion and on a manual run, is the detection.

Project scope writes two keys into the project's `.claude/settings.json`, measured with Claude Code 2.1.325 on 2026-11-23. Commit the file to give everyone on the project the same set. Claude Code registers the marketplace only after a contributor accepts the workspace trust dialog for the folder:

```json
{
  "extraKnownMarketplaces": {
    "agent-standards": {
      "source": { "source": "github", "repo": "Lukk17/agent-standards" }
    }
  },
  "enabledPlugins": {
    "python@agent-standards": true,
    "hook-preflight-gate@agent-standards": true
  }
}
```

Every component is namespaced under its plugin, so the Python subagent is `agent-python-pro:python-pro` and the Python skill is `/python-patterns:python-patterns`.

Each hook plugin runs its script from the plugin's own folder, from the project directory. The gate judges the session's project and finds a plugin subagent's definition in the plugin cache, under `CLAUDE_CONFIG_DIR` and `~/.claude`, so `agent-code-reviewer:code-reviewer` and `agent-code-archaeologist:code-archaeologist` are held to the commands under their "Read-only shell" heading and denied any edit, and a plugin subagent whose definition declares no skills is denied like any other. When the project's own `.claude/settings.json` also wires a hook that a plugin carries, both handlers start, every plugin copy but the gate stands down, and only the gate runs twice, which only repeats a deny, or the load failure warning when both copies cannot load their rules. A plugin copy stands down only when it is installed in the Claude Code plugin cache. On the claude format it also denies a main-thread write to its own folder, to the plugin root, to `plugins/`, `agents/` and `settings*.json` under each Claude Code configuration directory, and to `~/.config/agents`. A plugin loaded for one session with `--plugin-dir` is not in the cache, so the gate allows its agents as unknown, a read-only one included. That limit is accepted.

#### A project that still wires the hooks itself

An import made before Claude Code moved to the plugins put the Claude Code hooks into the project's own `.claude/settings.json`, as a `hooks` block that runs the scripts in [.agents/hooks/](https://github.com/Lukk17/agent-standards/tree/master/.agents/hooks). Upstream ships no such block any more: its own [.claude/settings.json](https://github.com/Lukk17/agent-standards/blob/master/.claude/settings.json) switches on upstream's own plugin set and holds none of your permissions, so never check it out. Move that project to the plugins by deleting the `hooks` block and installing `hooks-all`, or the hook plugins you want. While the block and a plugin both carry a hook, both handlers start, every plugin copy but the gate stands down, and only the gate runs twice, which only repeats a deny, or the load failure warning when both copies cannot load their rules.

#### The git import beside the plugins

The checkout in [Step 1](#step-1-initial-import) is the Git import that sits beside the plugins. It brings what OpenCode, Kilo Code, Codex and Copilot read, and leaves `.claude/skills`, `.claude/agents` and `.claude/settings.json` out, so Claude Code never finds a second copy of a skill or a subagent beside its plugins.

A skill of the project's own goes into `.claude/skills/<skill-name>/SKILL.md`, in a real folder the project commits, and a subagent of its own into `.claude/agents/`. Claude Code reads both beside the plugins. Never make `.claude/skills` a link to `.agents/skills`: that folder holds the agent-standards skills for the other agents, so the link would load each of them a second time.

---

### Instruction files

Every agent reads `AGENTS.md` natively, and loads a folder's own `AGENTS.md` only for work in that part of the tree.
Claude Code 2.1.277 and later does so only while the project holds no `CLAUDE.md`. Its
[memory docs](https://code.claude.com/docs/en/memory) say: "By default, Claude reads `AGENTS.md` only when you have no
`CLAUDE.md` in your working directory or above it." It then reads every `AGENTS.md` from the working directory up at
session start, and "a subdirectory's `AGENTS.md`, when Claude opens a file there with the Read tool". A `CLAUDE.md`,
`.claude/CLAUDE.md` or `CLAUDE.local.md` anywhere in the working directory or above it switches that off, and the
nested files then never load. An `@AGENTS.md` import does not replace it, because "imported files also load at
launch": every imported file costs its tokens in every session. Your own `~/.claude/CLAUDE.md` is outside the project,
does not count, and keeps loading alongside `AGENTS.md`. So no project file here ships a `CLAUDE.md`, and you add none.

Size matters to every agent. Codex "stops adding files once the combined size reaches the limit defined by
`project_doc_max_bytes` (32 KiB by default)"
([Codex AGENTS.md guide](https://learn.chatgpt.com/docs/agent-configuration/agents-md)), and the Claude Code memory
docs say "Longer files consume more context and reduce adherence". So the root `AGENTS.md` stays under 200 lines and
32 KiB, and every other `AGENTS.md` under 60 lines. The section "Writing AGENTS.md files" in
[AGENTS.md.example](../AGENTS.md.example) says what may go in one: links written as "before X, read Y", and only the
rules no test or guard catches and whose breaking is expensive. Everything else goes in `docs/`.

One example of what it saves. A Gradle multi-module project imported every `AGENTS.md` through one
`.claude/CLAUDE.md` until October 2026, then deleted it and shrank its 21 files to fit these limits. Measured on
2026-10-10 with Claude Code 2.1.281, a session at the repository root dropped from 206,376 to 4,739 tokens of
instructions, and work in one module folder from 42,757 to 6,516 tokens on average. The numbers describe that project
on that day and are not kept current.

List any `CLAUDE.md` your repository tracks. It should print nothing. PowerShell or Unix shell, same command:

```bash
git ls-files "*CLAUDE.md" "*CLAUDE.local.md"
```

Count the lines and bytes of every tracked `AGENTS.md`. PowerShell:

```powershell
git ls-files "*AGENTS.md" | ForEach-Object { "{0}: {1} lines, {2} bytes" -f $_, (Get-Content $_).Count, (Get-Item $_).Length }
```

Unix shell:

```bash
git ls-files "*AGENTS.md" | xargs wc -lc
```

---

### The preflight gate

The Required opening move section of [AGENTS.md](../AGENTS.md) is the canonical rule: before code work, name the
skills and subagents that own the task and invoke them, or say none apply and why. A rule read once at session start
loses its grip over a long session, so the gate is also enforced mechanically.

One shared rule file does the deciding, [.agents/hooks/preflight-gate/gate_rules.py](https://github.com/Lukk17/agent-standards/blob/master/.agents/hooks/preflight-gate/gate_rules.py). Every wiring runs the starter [.agents/hooks/preflight-gate/preflight_gate.py](https://github.com/Lukk17/agent-standards/blob/master/.agents/hooks/preflight-gate/preflight_gate.py) beside it, which loads the rules from that file by its path, so Python keeps a compiled copy of them in a `__pycache__` folder there and loads that copy on the next tool call. The starter keeps it there even when the Python was told to keep compiled copies elsewhere, or ignores the cache folder its launcher hands it, as macOS's `/usr/bin/python3` does under the wiring's `-E`. When that folder cannot be written, the copy goes under the plugin's `CLAUDE_PLUGIN_DATA` folder, or nowhere, so a copy is kept only where the gate protects it ([hooks-contract.md](https://github.com/Lukk17/agent-standards/blob/master/docs/hooks-contract.md)). [.agents/hooks/.gitignore](https://github.com/Lukk17/agent-standards/blob/master/.agents/hooks/.gitignore) keeps the `__pycache__` folder out of git. The gate reads
the hook payload and denies three things:

- A write of any file that resolves inside the repository working tree, coming straight from the main thread.
  Markdown, configuration, and the docs tree carry no exemption any more, so the main thread delegates every source,
  doc, and config change to a subagent that owns the area. A command that changes directory anywhere has every
  relative write denied, so changing directory first does not get a write past it. A write outside the
  repository, the null device, `tasks.md` at the project root, and switching a git branch stay allowed, so the main
  thread keeps full use of git and keeps ownership of its own task list.
- Any tool call, not only an edit, from a subagent whose own definition declares no skills. Spawn a specialist that
  names its skills instead.
- A web fetch or web search called straight from the main thread, on the one format whose payload names that tool
  today, Claude Code. Spawn a subagent to do the research and report back instead.

Caller identity is a tri-state, not a boolean: a subagent, the main thread, or unknown, when a format's own payload
carries nothing that could tell the two apart. None of the three rules fires on an unknown caller, because denying
blind would block a legitimate subagent as often as it blocks the main thread. Every error path also allows the
call, because a gate that breaks a session is worse than no gate.

Each agent wires that same script through its own hook surface:

| Agent | Where the hooks live | What it can stop |
| --- | --- | --- |
| Claude Code | the `hook-<name>` plugins, switched on in the project's `.claude/settings.json` | blocks the tool call, injects the gate at session start, tells a subagent to do its task itself on subagent start, lints markdown after an edit, blocks a main-thread reply on `Stop`, and mirrors the task list |
| Codex | inline `[[hooks.*]]` tables in [.codex/config.toml](../.codex/config.toml) | blocks the tool call, injects the gate every turn, tells a subagent to do its task itself on subagent start, runs the formatting check on `Stop`, and seeds the task list at session start |
| OpenCode | plugin [.agents/plugin/hooks.js](https://github.com/Lukk17/agent-standards/blob/master/.agents/plugin/hooks.js), declared by its directory in [opencode.json](../opencode.json), serving 1.x and 2.x | blocks the tool call, injects the gate on every prompt of the main thread, adds the reply rules to the main thread's system prompt when it lacks them, and tells a subagent to do its task itself in a subagent's session |
| Kilo Code | the same plugin, the same declaration | blocks the tool call, injects the gate on every prompt of the main thread, adds the reply rules to the main thread's system prompt when it lacks them, and tells a subagent to do its task itself in a subagent's session |
| GitHub Copilot | [.github/hooks/preflight.json](../.github/hooks/preflight.json) | fires on the tool call but always allows, caller identity is always unknown there; injects the gate at session start and on every prompt through `userPromptTransformed`, and tells a subagent to do its task itself on subagent start |

Only Claude Code has task events, so `tasks.md` is written from them there and merely injected at session start
elsewhere. Nothing has a task-updated event, so the hook writes only `open` and `done` and the model sets
`in progress` and `blocked` by editing the file, which is why that one path is exempt from the write rule above.

Every one of those wirings anchors the gate at the project root before calling it. A session started in a subdirectory
used to resolve the relative script path to nothing, and Python exits 2 when it cannot open the file it was handed,
which is the deny code, so the gate blocked every tool call instead of allowing them. Claude Code uses
`${CLAUDE_PROJECT_DIR}`, Codex resolves the git root, Copilot sets `"cwd": "."`, and the plugin takes the runtime's
`worktree` while it is a git root holding the folder the session started in and lies below the home folder, so a home folder that is itself a git repository, as a dotfiles setup makes it, is never the root. OpenCode 1.x and Kilo Code name `/` as the worktree outside a git repository, so there the plugin takes the nearest folder at or above the start folder that holds `.agents/plugin`, `.agents/hooks`, `.opencode/plugins/agent-standards`, `.opencode/hooks`, `.opencode/opencode.json` or `opencode.json`, never the home folder or a folder above it, and the start folder only when no such folder exists. OpenCode 2.x works the same way from `location.project.directory`, or `location.directory` when that is empty. A missing or broken script now allows: the three JSON formats deny with exit 0 on stdout and never use a
non-zero exit, so any non-zero exit is an error and is thrown away, and the plugin reads each hook file before spawning
it.

Two limits are worth knowing before you trust the gate too far. GitHub Copilot's pre-tool payload carries no agent
identifier at all, so caller identity there resolves to unknown and none of the three rules ever fires on
`preToolUse`: that surface runs with the gate entirely unenforced, not merely weaker. OpenCode and Kilo Code have no
event that can block a reply, so on those two the enforcement is the pre-tool block plus per-agent tool permissions
and nothing after the fact. Claude Code is the only surface that can stop a finished reply.

Codex loads its whole `.codex/` layer, hooks included, only after you trust the project once.

---

### Subagents

Subagents are specialised agents the main session delegates to. One canonical file per agent fans out to four trees:
[.claude/agents/](https://github.com/Lukk17/agent-standards/tree/master/.claude/agents) in Claude markdown, [.agents/agents/](https://github.com/Lukk17/agent-standards/tree/master/.agents/agents) in OpenCode markdown,
[.codex/agents/](../.codex/agents/) in TOML, and [.github/agents/](../.github/agents/) as `*.agent.md`. OpenCode and
Kilo Code both read the OpenCode format and both follow symlinks when scanning an agent directory, so `.opencode/agents`
and `.kilo/agents` are symlinks into the shared tree rather than two more copies. Claude Code, Codex, and Copilot each
need their own format, which is why the other three trees exist at all. The Claude tree stays upstream and reaches a project as the `agent-<name>` plugins, so the import brings the other three.

These are generated artifacts. Do not hand-edit them, your changes vanish on the next pull. To change a subagent
for good, edit its canonical source in the agent-standards repository (`subagents/<name>.md`), run
`python tools/gen_subagents.py` there, and re-import through Step 2.

The catalogue covers code review, architecture, debugging, stack specialists (Java, Python, Flutter, Angular, React
and Next.js), DevOps, databases, APIs, security, design, accessibility, documentation, content, and legal drafting.

List what you have. PowerShell:

```powershell
Get-ChildItem .agents/agents -Name
```

Unix shell:

```bash
ls .agents/agents
```

---

### The quality loop

The `quality-loop` subagent runs the measure-and-fix loop Robert C. Martin (Uncle Bob) practises on agent-written code,
with his three tools: [crapper](https://github.com/unclebob/crapper) scores every function by complexity and test
coverage, [dryer](https://github.com/unclebob/dryer) lists pairs of functions with the same shape, and
[mutator](https://github.com/unclebob/mutator) plants small bugs and reports the ones the tests miss. It fixes the worst
first, measures again, and stops when nothing is over the limits or after three rounds: no CRAP score over 30, no
surviving mutant in changed code, and every duplicate pair at or above 0.82 reviewed. `code-reviewer` then cites the
scores in later reviews without running anything.

The `quality-loop` skill carries his tools, copied unchanged, and the wrapper that runs them in its own
[tools/](../.agents/skills/quality-loop/tools/README.md) folder, so every agent that loads the skill has them, from a git import, a global install or
a Claude Code plugin alike. The scores go into `.metrics/` at the project root and are committed. Ask for a
cleanup, or hand finished work to the subagent, rather than running the wrapper from the main conversation, which the
preflight gate keeps from running scripts. The first run on a machine needs network access to build each tool's
environment and download the parsing grammars, and it readies the project: a `target/` line in `.gitignore`, a `.venv`
for a Python project with its own `.gitignore` line, and for Gradle a JaCoCo report block added to the build file once.

It measures Clojure, Java with Maven or Gradle, Go, TypeScript and JavaScript, Rust, and Python. Kotlin and other
languages are not measured. On Windows the wrapper is `run.cmd` in that folder, and mutator needs Developer Mode on
(Settings, System, For developers), because it builds each mutant's copy of the project from symbolic links, the same
setting the symlinks in [Step 0](#step-0-prerequisites) need. The wrapper says so when it is missing.

---

#### If your linters see it

`.agents/skills/quality-loop/tools` holds about 15,700 lines of Python, Robert C. Martin's and the wrapper's, in their own style. Its own
`.gitattributes` marks every file `linguist-vendored`, which keeps it out of GitHub's language statistics, but a linter
or a scanner pointed at the whole project still reads it. Leave it out in each tool's own setting:

| Tool | Setting | Source |
| --- | --- | --- |
| Ruff | `extend-exclude = [".agents/skills/quality-loop/tools"]` under `[tool.ruff]` | [extend-exclude](https://docs.astral.sh/ruff/settings/#extend-exclude) |
| Black | `extend-exclude = '^/\.agents/skills/quality-loop/tools/'` under `[tool.black]` | [--extend-exclude](https://black.readthedocs.io/en/stable/usage_and_configuration/the_basics.html#extend-exclude) |
| mypy | `exclude = ['^\.agents/skills/quality-loop/tools/']` under `[tool.mypy]` | [exclude](https://mypy.readthedocs.io/en/stable/config_file.html#confval-exclude) |
| CodeQL | `paths-ignore: [.agents/skills/quality-loop/tools]` in the code scanning configuration file | [Specifying directories to scan](https://docs.github.com/en/code-security/code-scanning/creating-an-advanced-setup-for-code-scanning/customizing-your-advanced-setup-for-code-scanning#specifying-directories-to-scan) |

mypy already skips a folder whose name starts with a dot when it walks a directory, so its `exclude` matters only when
its `files` setting or its command line names `.agents`. CodeQL honours `paths-ignore` for Python, JavaScript and
TypeScript, and for a compiled language only when it analyses without building.

---

### GitHub Copilot

Copilot reads this setup natively across its surfaces, so it needs no bridge instruction file.

- Skills: read from [.agents/skills/](https://github.com/Lukk17/agent-standards/tree/master/.agents/skills) natively in VS Code, the JetBrains plugin, the CLI, and
  the cloud agent. No symlink, no copy.
- Subagents: [.github/agents/](../.github/agents/) as `*.agent.md`, generated from the same canonical sources as
  every other tree.
- Instructions: [AGENTS.md](../AGENTS.md) is read natively by VS Code agent mode, the CLI, and the cloud agent.
  The JetBrains plugin reads it in agent mode too, per the March 2026 JetBrains changelog, even though GitHub's own
  published support matrix still leaves JetBrains out of the `AGENTS.md` column. The behaviour is real, the
  documentation is behind. Add a `.github/copilot-instructions.md` yourself only if you target Copilot code review or
  the editors that read nothing else (Visual Studio, Xcode, Eclipse).
- MCP: Copilot in VS Code reads [.vscode/mcp.json](../.vscode/mcp.json), key `servers`. The Copilot CLI reads the
  project [.github/mcp.json](../.github/mcp.json), key `mcpServers`, and expands its `${VAR:-default}` entries. A `.mcp.json` in the same folder would replace it, so none ships, see [MCP_SETUP.md](MCP_SETUP.md#the-copilot-cli-and-githubmcpjson). The JetBrains plugin reads a global file only, and the cloud agent takes JSON pasted into
  a repository settings page. Both manual blocks are in [MCP_SETUP.md](MCP_SETUP.md).
- Preflight: [.github/hooks/preflight.json](../.github/hooks/preflight.json), camelCase events, injecting the gate
  on `sessionStart`, telling a subagent to do its task itself on `subagentStart`, appending the gate to every prompt on
  `userPromptTransformed`, and blocking on
  `preToolUse`. The pre-tool payload carries no agent
  identifier, so caller identity there resolves to unknown and none of the gate's rules ever fires on that hook: this
  surface runs entirely unenforced rather than merely weaker. Copilot in JetBrains fires only six events, has no
  subagent event, and reads hook configuration only from `.github/hooks/`.

---

### Invoking skills

Skills are invoked from inside the agent shell with slash syntax:

```text
/code-reviewer
```

```text
/application-security-review
```

```text
/coding-standards
```

Depending on the agent, the autocomplete may show `/name` or `/name.md`. Use whichever form yours offers. The full
catalogue is [.agents/skills/](https://github.com/Lukk17/agent-standards/tree/master/.agents/skills), one directory per skill, each holding a `SKILL.md`.

---

### Auditing the skills

[.claude/workflows/skill-audit.js](../.claude/workflows/skill-audit.js) is a saved Claude Code workflow. It reads every
skill under [.agents/skills/](https://github.com/Lukk17/agent-standards/tree/master/.agents/skills) and reports contradictions, broken references, weak descriptions,
and overlaps between skills. A second agent tries to refute each finding before it is reported, so the result lists
confirmed and rejected findings separately.

It is read-only: no agent in it edits a file or runs a script. A full run is expensive in tokens, because it starts
one lister, then one reader and one checker per batch of skills, at most five batches. To gauge the cost first, audit
a few skills rather than all of them.

It runs only in Claude Code. Claude Code runs a saved workflow as a command named after it, so type:

```text
/skill-audit
```

To audit a few skills only, name them in the same prompt, and Claude passes them to the script as its `args` list:

```text
Run /skill-audit on python-patterns and bash
```

Run `/workflows` to watch the progress of a run or to stop it.

---

### MCP servers

Four real config files ship, one per agent surface, and they hold one server set. Claude Code reads none of them for its servers: it takes each server, `context7` included, as an `mcp-<server>` plugin at project scope, as [Adding a server to Claude Code](MCP_SETUP.md#adding-a-server-to-claude-code) shows. The reasons and the exceptions are under "What ships" in [MCP_SETUP.md](MCP_SETUP.md#what-ships), and every server command names one exact version:

| File | Schema key | Serves |
| --- | --- | --- |
| [opencode.json](../opencode.json) | `mcp` | OpenCode and Kilo Code |
| [.codex/config.toml](../.codex/config.toml) | `[mcp_servers.*]` | Codex |
| [.vscode/mcp.json](../.vscode/mcp.json) | `servers` | GitHub Copilot in VS Code |
| [.github/mcp.json](../.github/mcp.json) | `mcpServers` | the GitHub Copilot CLI |

Only the file name, the schema key, the `type` value, and the environment-variable syntax differ between them.
Nothing needs renaming, they arrive ready to use. No root `.mcp.json` ships, because the Copilot CLI reads one in place of
[.github/mcp.json](../.github/mcp.json) when both are in one folder, see
[MCP_SETUP.md](MCP_SETUP.md#the-copilot-cli-and-githubmcpjson) for the measurement. Two Copilot surfaces
get no file at all, the JetBrains plugin because it reads a global path only, and the cloud agent because its
configuration lives in a repository settings page.

Kilo Code accepts `opencode.json` as a project config filename, which is how one file serves both it and OpenCode. Kilo is unforgiving about substitution in that file. A `{env:VAR}` anywhere in project-level config makes it reject the file outright, taking the MCP servers and the `plugin` array that declares the preflight gate with it, so the shipped file carries no references at all. Local servers inherit their tokens from the environment that started the agent. The Context7 API key cannot be inherited, since it is an HTTP header, so `context7` ships unauthenticated in `opencode.json` and OpenCode and Kilo Code use the free tier. A global config would take the key, but no agent keeps an MCP server at user or global scope: each project declares its own, as [Where a server is declared](MCP_SETUP.md#where-a-server-is-declared) explains.

The full human setup, prerequisites, key acquisition, environment variables per operating system, the two manual
Copilot blocks, and verification, lives in [MCP_SETUP.md](MCP_SETUP.md). A person does that once per machine, not the
agent.

---

### OpenSpec integration

OpenSpec is a spec-driven workflow: propose a change, let the agent write the tasks, apply them, then archive the
result into living specifications. It is optional, and it is entirely a consumer concern. The agent-standards
repository ships no `openspec-*` skills of its own.

#### Initialising it

Install it globally. PowerShell:

```powershell
npm install -g @fission-ai/openspec@latest
```

Unix shell:

```bash
npm install -g @fission-ai/openspec@latest
```

Initialise it from the project root. OpenSpec 2.x keeps its skills once per machine, so one run installs them for every project and creates the project's own `openspec/` folder. PowerShell:

```powershell
openspec init --tools 'claude,opencode' --scope global
```

Unix shell:

```bash
openspec init --tools claude,opencode --scope global
```

The skills go to `~/.agents/skills/`, which Codex, OpenCode, Kilo Code and GitHub Copilot read natively, and `claude` links each of them into `~/.claude/skills/` for Claude Code, which does not read `~/.agents/skills/`. Name `--scope` every time: with no `--scope` and no terminal to ask in, OpenSpec 2.2.0 installs the skills globally anyway. In another project, run the same command there to create its `openspec/` folder.

What the init creates:

```text
openspec/
  config.yaml              OpenSpec project config
  specs/                   living documentation of your system
  changes/                 active feature work
    archive/               completed changes
~/.agents/skills/openspec/SKILL.md
~/.agents/skills/openspec-propose/SKILL.md
~/.agents/skills/openspec-explore/SKILL.md
~/.agents/skills/openspec-apply-change/SKILL.md
~/.agents/skills/openspec-update-change/SKILL.md
~/.agents/skills/openspec-sync-specs/SKILL.md
~/.agents/skills/openspec-archive-change/SKILL.md
```

Restart your editor and terminal afterwards so the new skills are picked up.

OpenSpec 2.x has no `/opsx:` commands. Each 1.x command became a skill with the same instructions, and you call a skill by its name: `/openspec-propose` on Claude Code, OpenCode and most other agents, and `$openspec-propose` on Codex. `/openspec` is the starting point when you are not sure which skill fits. The default set holds the seven skills above. The other six workflows, `new`, `continue`, `ff`, `bulk-archive`, `verify` and `onboard`, are added with `openspec config profile`.

#### Optional, a custom schema for end-to-end capability tests

For projects that want spec-driven end-to-end capability tests inside the OpenSpec lifecycle, install the
[e2e-runbooks](https://github.com/Lukk17/openspec-schemas/tree/master/openspec/schemas/e2e-runbooks) schema from the
companion repository. OpenSpec has no schema-install command yet, so you fetch the bundle straight into
`openspec/schemas/`, which is the same path it occupies upstream, so nothing has to be moved afterwards. Your project
has to be a git repository with OpenSpec already initialised, and every command runs from the project root.

The three commands below are the same in PowerShell and a Unix shell, and the same sequence installs the schema and upgrades it. First remove the schema folder you have, so a file upstream has since deleted does not stay behind. On a first install there is nothing to remove and the command does nothing:

```bash
git rm -r -q --ignore-unmatch -- openspec/schemas/e2e-runbooks
```

Fetch the schema from `master`. The tag `v0.1.0` predates the move to `openspec/schemas/` and still keeps the bundle
at the repository root, so that tag and the path below do not line up. Leave out `--depth`: a shallow fetch inside your own repository writes `.git/shallow` and marks your whole repository as shallow.

```bash
git fetch https://github.com/Lukk17/openspec-schemas master
```

Write only the schema directory into your tree:

```bash
git checkout FETCH_HEAD -- openspec/schemas/e2e-runbooks
```

The 13 files land in your working tree and staged at the same time, and a file upstream removed shows as staged for deletion. Review with `git diff --staged`, then commit. To upgrade later, run the same three commands again.

Use it for one change. The `change` subcommand is required and `--schema` is an option on it. PowerShell:

```powershell
openspec new change "add-weather-mcp-test" --schema e2e-runbooks
```

Unix shell:

```bash
openspec new change "add-weather-mcp-test" --schema e2e-runbooks
```

Or make it the project default in `openspec/config.yaml` and drive it with `/openspec-propose`. The key is `schema`. OpenSpec 2.x ignores the old `default_schema` key with no warning, and a change then gets the `spec-driven` schema.

```yaml
schema: e2e-runbooks
```

The methodology behind the schema is documented in the
[e2e-runbooks skill](https://github.com/Lukk17/agent-standards/blob/master/.agents/skills/e2e-runbooks/SKILL.md). Either works alone, and they reinforce each other.

---

### OpenSpec workflow

Start the agent:

```bash
claude
```

Propose a change. On Codex, write `$` in place of `/` in every skill call below:

```text
/openspec-propose add dark mode support
```

The agent writes the proposal, the design, and the task list under `openspec/changes/`. Review the generated
`tasks.md`, edit it directly or have the agent revise it with `/openspec-update-change`, then apply:

```text
/openspec-apply-change
```

The agent writes the code and ticks the boxes in `tasks.md`. When something breaks, hand the evidence back:

```text
/openspec-apply-change The toggle button is invisible on mobile. Fix it.
```

Archive when it is done:

```text
/openspec-archive-change
```

The agent merges the delta specifications into `openspec/specs/` and moves the change folder into
`openspec/changes/archive/`.
