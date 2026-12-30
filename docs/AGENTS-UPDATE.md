# Refreshing shared agent tooling

---

### What upstream owns

[agent-standards](https://github.com/Lukk17/agent-standards) is upstream for these paths in your project:

- [.agents/skills/](https://github.com/Lukk17/agent-standards/tree/master/.agents/skills), the canonical skills every agent loads.
- [.agents/agents/](https://github.com/Lukk17/agent-standards/tree/master/.agents/agents), the OpenCode-format subagents shared by OpenCode and Kilo Code, plus the
  per-tool trees generated beside it: [.codex/agents/](../.codex/agents/)
  and [.github/agents/](../.github/agents/), and `.claude/agents/` in a project imported before Claude Code moved to the plugins.
- [.claude/workflows/](../.claude/workflows/), the saved Claude Code workflows, such as the skill audit.
- [.agents/instructions/](https://github.com/Lukk17/agent-standards/tree/master/.agents/instructions), the reply rules that `opencode.json` names for OpenCode and Kilo Code.
- [.agents/hooks/](https://github.com/Lukk17/agent-standards/tree/master/.agents/hooks), the hook scripts, among them the shared preflight gate, the reply formatting check,
  the markdown lint pass that runs after an edit, and the task-list mirror. Beside them,
  [.agents/plugin/hooks.js](https://github.com/Lukk17/agent-standards/blob/master/.agents/plugin/hooks.js), the OpenCode and Kilo Code adapter that runs them all.
- [.github/hooks/preflight.json](../.github/hooks/preflight.json), the GitHub Copilot hook configuration.
- [.agents/skills/quality-loop/tools/](../.agents/skills/quality-loop/tools/README.md), Robert C. Martin's three quality
  tools, copied unchanged, and the wrapper that runs them, inside the `quality-loop` skill. The scores the tools write
  in `.metrics/` at the project root are yours.
- [AGENT_TOOLING.md](AGENT_TOOLING.md), [MCP_SETUP.md](MCP_SETUP.md), [GLOBAL_SETUP.md](GLOBAL_SETUP.md), and
  [AGENTS-UPDATE.md](AGENTS-UPDATE.md), this file, which refreshes itself.
- In a project that keeps every OpenCode file in `.opencode`, the same skills, subagents, hooks, reply rules and plugin under `.opencode/skills`, `.opencode/agents`, `.opencode/hooks`, `.opencode/instructions` and `.opencode/plugins/agent-standards`, refreshed as [OpenCode 2.x with everything in .opencode](#opencode-2x-with-everything-in-opencode) says.

The first-time import in [AGENT_TOOLING.md](AGENT_TOOLING.md) pulls all of it at once. That is right the first time
and wrong every time after, because it re-adds skills and subagents you removed on purpose.

The routine refresh, the Unix shell and PowerShell sections below, touches only what is already in your working
tree. A skill you added locally that does not exist upstream is left alone. A skill you deleted stays deleted. To
adopt a brand-new upstream skill or subagent, run a one-off `git checkout agent-standards/master -- <path>` for it
once, and later refreshes will keep it current. To adopt the quality loop, check out `.agents/skills/quality-loop`, which
holds the tools, and the `quality-loop` subagent file of each agent tree you hold once. On Claude Code, install the `agent-quality-loop` plugin, which brings the skill and the tools.

Your configuration files are outside that routine entirely. Each shell section below ends with the two commands that
handle them, and [what this skips](#what-this-skips-and-why) says which half of each file is yours.

Run everything from the repository root. Each block is one paste. Review `git diff --stat` when you have finished a
section, then commit when you are happy.

---

### Prerequisites

Git for the checkouts, and Python 3.9 or newer for the hooks this refresh pulls. Every script in
[.agents/hooks/](https://github.com/Lukk17/agent-standards/tree/master/.agents/hooks) is Python, and every wiring lets the call go ahead when its hook fails,
which means a missing or older interpreter reads as an allow: the gate refreshes fine and enforces nothing.
Confirm one answers. PowerShell:

```powershell
python --version
```

Unix shell:

```bash
python3 --version
```

While you are here, check that `/tasks.md`, `/.agents/tasks.widget.json` and `.tasks.*.tmp` are in your project's `.gitignore`.
The task-list hook writes `tasks.md` at the project root plus the generated widget snapshot every session, each through a
temporary `.tasks.*.tmp` file, and all of them are working state rather than shared history. This adds each line that is missing and leaves the rest alone. Unix shell:

```bash
for p in /tasks.md /.agents/tasks.widget.json '.tasks.*.tmp'; do grep -qxF "$p" .gitignore 2>/dev/null || printf '\n%s\n' "$p" >> .gitignore; done
```

PowerShell:

```powershell
foreach ($p in '/tasks.md', '/.agents/tasks.widget.json', '.tasks.*.tmp') { if (-not ((Test-Path .gitignore) -and (Get-Content .gitignore) -contains $p)) { Add-Content .gitignore "`n$p" } }
```

Check it. Each path prints with the `.gitignore` line that ignores it. PowerShell or Unix shell, same command:

```bash
git check-ignore -v tasks.md .agents/tasks.widget.json
```

---

### Windows prerequisite

Up to three paths in this setup are symlinks: `.opencode/agents`, `.kilo/agents`, and `.claude/skills` in a project imported before Claude Code moved to the plugins. Git on Windows
writes them as ordinary text files containing the target path unless symlink support is on, and every agent that
depends on them then quietly sees nothing.

Turn on Developer Mode first (Settings, System, For developers, Developer Mode), then tell git to honour symlinks.
For this repository only, PowerShell:

```powershell
git config core.symlinks true
```

Or globally, PowerShell:

```powershell
git config --global core.symlinks true
```

The Unix shells need neither, symlinks work out of the box.

---

### Retiring .claude/CLAUDE.md

A project imported before October 2026 got a `.claude/CLAUDE.md` holding nothing but `@../AGENTS.md`. Delete it once,
after updating Claude Code to 2.1.277 or later. Claude Code now reads `AGENTS.md` natively, but only while the project
has no `CLAUDE.md` ([memory docs](https://code.claude.com/docs/en/memory)), so the old file stops a folder's own
`AGENTS.md` from loading when work reaches that folder, and its import loads every imported file in every session.
Your `~/.claude/CLAUDE.md` is outside the project and stays.

Show what the file holds. Anything beyond the import moves into `AGENTS.md` or `docs/` before you delete it.
PowerShell:

```powershell
Get-Content .claude/CLAUDE.md
```

Unix shell:

```bash
cat .claude/CLAUDE.md
```

Delete it. PowerShell or Unix shell, same command:

```bash
git rm .claude/CLAUDE.md
```

List any other tracked `CLAUDE.md`. It should print nothing. PowerShell or Unix shell, same command:

```bash
git ls-files "*CLAUDE.md" "*CLAUDE.local.md"
```

An untracked `CLAUDE.local.md` of your own switches native loading off as well, for you alone.

With native loading every `AGENTS.md` should stay small: the root one under 200 lines and 32 KiB, every other one under
60 lines. The rules are in the "Writing AGENTS.md files" section of upstream's template, and the reasons in
[instruction files](AGENT_TOOLING.md#instruction-files). Read the template. PowerShell or Unix shell, same command:

```bash
git show agent-standards/master:AGENTS.md.example
```

---

### Moving Claude Code to the plugins

Claude Code now takes its skills, subagents and hooks as plugins from the upstream marketplace, as [Claude Code plugins](AGENT_TOOLING.md#claude-code-plugins) describes, and the first-time import no longer brings `.claude/skills` or `.claude/agents`. A project imported before that holds both, keeps working, and the refresh below still updates what it holds. Move it once all the same, before you install any plugin: Claude Code loads a project skill and a plugin skill of the same name side by side, "because plugin skills are namespaced as `/plugin-name:skill-name`" ([skills docs](https://code.claude.com/docs/en/skills), "Resolve skills that share a name", read 2026-11-23), so a project that holds both routes lists every skill twice. A user-wide install made before the plugins moves the same way, with the commands under [Moving Claude Code to the plugins](GLOBAL_SETUP.md#moving-claude-code-to-the-plugins) in the global guide.

Remove the skills link and the Claude Code agent tree. The skills themselves stay in `.agents/skills/` for the other agents, because git removes the link and never follows it. A subagent of your own in `.claude/agents/` goes too, so move it out first. PowerShell or Unix shell, same command:

```bash
git rm -r -q --ignore-unmatch -- .claude/skills .claude/agents
```

Add the marketplace to the project:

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

These commands write into your `.claude/settings.json` and keep what it holds. An import made before the plugins left a `hooks` block there, which runs the scripts in `.agents/hooks/`. Upstream ships no such block any more, so nothing refreshes it. Delete the block, then install the hooks as plugins. While the block and a plugin both carry a hook, both handlers start, every plugin copy but the gate stands down, and only the gate runs twice, which only repeats a deny, or the load failure warning when both copies cannot load their rules. Unix shell:

```bash
python3 -c 'import json;p=".claude/settings.json";s=json.load(open(p,encoding="utf-8"));s.pop("hooks",None);open(p,"w",encoding="utf-8").write(json.dumps(s,indent=2)+"\n")'
```

PowerShell 7.4 or later:

```powershell
python -c 'import json;p=".claude/settings.json";s=json.load(open(p,encoding="utf-8"));s.pop("hooks",None);open(p,"w",encoding="utf-8").write(json.dumps(s,indent=2)+"\n")'
```

PowerShell or Unix shell, same command:

```bash
claude plugin install hooks-all@agent-standards --scope project
```

Install the `context7` documentation server. Claude Code now takes every MCP server, `context7` included, as its own plugin at project scope:

```bash
claude plugin install mcp-context7@agent-standards --scope project
```

Install the plugin of each other server the project uses, as [Adding a server to Claude Code](MCP_SETUP.md#adding-a-server-to-claude-code) shows.

Upstream no longer ships a root `.mcp.json`. Remove yours. Claude Code still starts every server it lists, beside the plugins, and drops a plugin server that points at the same address or command as one of them: "It matches plugins and connectors by endpoint, so one that points at the same URL or command as an enabled server above counts as a duplicate" ([MCP docs](https://code.claude.com/docs/en/mcp), "Scope hierarchy and precedence", read 2026-12-10). The GitHub Copilot CLI reads it in place of `.github/mcp.json`, which in upstream's copy carries the full server set and sends your `CONTEXT7_API_KEY`, as [What ships](MCP_SETUP.md#what-ships) explains. A server of your own that only `.mcp.json` held needs a new home for each agent before you remove the file. For Claude Code, add each server of your own that no `mcp-<server>` plugin carries with `claude mcp add --scope local <name> -- <command>`, from the project root, as [Adding a server to Claude Code](MCP_SETUP.md#adding-a-server-to-claude-code) says. For the Copilot CLI, move it into `.github/mcp.json`. Then remove the file. PowerShell or Unix shell, same command:

```bash
git rm -q --ignore-unmatch -- .mcp.json
```

---

### Unix shell

Fetch upstream first.

```bash
git fetch agent-standards
```

Refresh the shipped documents, including this one.

```bash
git checkout agent-standards/master -- docs/AGENT_TOOLING.md docs/MCP_SETUP.md docs/GLOBAL_SETUP.md docs/AGENTS-UPDATE.md
```

Robert C. Martin's quality tools travel inside the `quality-loop` skill, in `.agents/skills/quality-loop/tools`, and the skills pull below brings them. Remove his three tools from that folder first, so a file upstream deleted does not linger. Only the files git tracks go.

```bash
if [ -d .agents/skills/quality-loop/tools ] && [ ! -L .agents/skills/quality-loop/tools ]; then git rm -r -q --ignore-unmatch -- .agents/skills/quality-loop/tools/crapper .agents/skills/quality-loop/tools/dryer .agents/skills/quality-loop/tools/mutator; fi
```

Every hook now sits in its own folder, such as `.agents/hooks/preflight-gate/preflight_gate.py`. Remove the copies an older import left directly in `.agents/hooks/`, keeping the folder itself so the refresh below still finds it, so the OpenCode and Kilo Code runner never runs a stale one beside the new folder. Until the wiring files are refreshed at the end of this page, a Claude Code, Codex or Copilot hook that still names an old path finds no script and allows the call.

```bash
if [ -d .agents/hooks ]; then git rm -q --ignore-unmatch -- .agents/hooks/preflight_gate.py .agents/hooks/task_list_sync.py .agents/hooks/no_ai_markers_check.py .agents/hooks/markdown_lint_check.py .agents/hooks/_check_markdown.py .agents/hooks/question_numbering_check.py .agents/hooks/status_block_check.py .agents/hooks/task_watchdog.py .agents/hooks/claude/sync_skill_links.py .agents/hooks/claude/standards_advisory_check.py .agents/hooks/copilot/prompt_reminder.py; mkdir -p .agents/hooks; fi
```

The status check hook, `.agents/hooks/status-block-check/status_block_check.py`, is gone upstream, because no shipped wiring ever let it reject a reply. The task watchdog hook, `.agents/hooks/task-watchdog/task_watchdog.py`, is gone too, because it checked a `Tasks:` line that no reply writes any more. Remove their folders if you have them, because the refresh below adds and updates files and never deletes one, so the OpenCode and Kilo Code runner would keep starting the old copies on every tool call:

```bash
if [ -d .agents/hooks/status-block-check ] || [ -d .agents/hooks/task-watchdog ]; then git rm -r -q --ignore-unmatch -- .agents/hooks/status-block-check .agents/hooks/task-watchdog && rm -rf -- .agents/hooks/status-block-check .agents/hooks/task-watchdog; fi
```

Refresh the hook folders, the OpenCode and Kilo plugin, and the Copilot hook file.

```bash
for p in .agents/hooks .agents/plugin .github/hooks; do [ -e "$p" ] && git checkout agent-standards/master -- "$p" 2>/dev/null || true; done
```

Move the project to the new layout of the quality tools. An older import put them in `.metrics/tools`, and they now come with the `quality-loop` skill. Remove the old copy and the tool environments inside it. The scores in `.metrics/` stay. The old copy keeps working until this step runs.

```bash
if [ -d .metrics/tools ]; then git rm -r -q --ignore-unmatch -- .metrics/tools && rm -rf -- .metrics/tools; fi
```

The `security-review` skill is now `application-security-review`. If you have the old one, take the new folder and remove the old, so the refresh below finds it:

```bash
if [ -d .agents/skills/security-review ]; then git checkout agent-standards/master -- .agents/skills/application-security-review && git rm -r -q --ignore-unmatch -- .agents/skills/security-review && rm -rf -- .agents/skills/security-review; fi
```

An older import left `.agents/skills/quality-loop/tools` as a link to `.metrics/tools`, or, on Windows, as a plain text file that holds the link's target. Remove it before the skills are pulled, because the pull cannot put the tools folder where a file stands. The command leaves a real tools folder alone and does nothing when there is no link.

```bash
if [ -L .agents/skills/quality-loop/tools ] || [ -f .agents/skills/quality-loop/tools ]; then git rm -q --cached --ignore-unmatch -- .agents/skills/quality-loop/tools; rm -f -- .agents/skills/quality-loop/tools; fi
```

Pull the upstream copy of every skill you currently have. Skills missing upstream are skipped silently.

```bash
for d in .agents/skills/*/; do [ -d "$d" ] || continue; git checkout agent-standards/master -- "$d" 2>/dev/null || true; done
```

```bash
for f in .agents/instructions/*.md; do [ -e "$f" ] || continue; git checkout agent-standards/master -- "$f" 2>/dev/null || true; done
```

`opencode.json` names the reply rules, `.agents/instructions/reply-rules.md`, which OpenCode and Kilo Code load. An older OpenCode or Kilo Code import did not bring that folder, so the loop above finds nothing to refresh there. Pull every file under `.agents/instructions` that your `opencode.json` names:

```bash
if [ -f opencode.json ]; then for f in $(grep -o '\.agents/instructions/[^"]*' opencode.json); do git checkout agent-standards/master -- "$f" 2>/dev/null || true; done; fi
```

Pull the upstream copy of every subagent you currently have, across the four generated trees, and of every saved
Claude Code workflow you currently have.

```bash
for f in .agents/agents/*.md .claude/agents/*/ .codex/agents/*.toml .github/agents/*.agent.md .claude/workflows/*.js; do [ -e "$f" ] || continue; git checkout agent-standards/master -- "$f" 2>/dev/null || true; done
```

The Claude Code tree keeps each subagent in its own folder, `.claude/agents/<name>/<name>.md`. A project imported while the tree was flat holds `.claude/agents/<name>.md` instead. Move each such file into its folder, leaving any subagent of your own in place:

```bash
for f in .claude/agents/*.md; do [ -e "$f" ] || continue; n=$(basename "$f" .md); git checkout agent-standards/master -- ".claude/agents/$n/$n.md" 2>/dev/null && rm -f -- "$f"; done
```

---

#### ⚠️ Stop here before the destructive part

The last command in this section overwrites the four configuration files the imports bring with the upstream copies. What you lose:

- API tokens you inlined.
- Servers you disabled or repointed.

Diff first, and run the checkout only once you are sure nothing of yours is in them.

Your configuration files are kept out of the loops above, for the reasons under
[what this skips](#what-this-skips-and-why). See what upstream would change in them.

```bash
git diff agent-standards/master -- opencode.json .vscode/mcp.json .github/mcp.json .codex/config.toml
```

Take upstream's copy of all four once the diff has shown you nothing of yours is in them.

```bash
git checkout agent-standards/master -- opencode.json .vscode/mcp.json .github/mcp.json .codex/config.toml
```

---

### PowerShell

Fetch upstream first.

```powershell
git fetch agent-standards
```

Refresh the shipped documents, including this one.

```powershell
git checkout agent-standards/master -- docs/AGENT_TOOLING.md docs/MCP_SETUP.md docs/GLOBAL_SETUP.md docs/AGENTS-UPDATE.md
```

Robert C. Martin's quality tools travel inside the `quality-loop` skill, in `.agents/skills/quality-loop/tools`, and the skills pull below brings them. Remove his three tools from that folder first, so a file upstream deleted does not linger. Only the files git tracks go.

```powershell
$t = Get-Item -Force -LiteralPath .agents/skills/quality-loop/tools -ErrorAction SilentlyContinue; if ($t -and $t.PSIsContainer -and -not $t.LinkType) { git rm -r -q --ignore-unmatch -- .agents/skills/quality-loop/tools/crapper .agents/skills/quality-loop/tools/dryer .agents/skills/quality-loop/tools/mutator }
```

Every hook now sits in its own folder, such as `.agents/hooks/preflight-gate/preflight_gate.py`. Remove the copies an older import left directly in `.agents/hooks/`, keeping the folder itself so the refresh below still finds it, so the OpenCode and Kilo Code runner never runs a stale one beside the new folder. Until the wiring files are refreshed at the end of this page, a Claude Code, Codex or Copilot hook that still names an old path finds no script and allows the call.

```powershell
if (Test-Path .agents/hooks) { git rm -q --ignore-unmatch -- .agents/hooks/preflight_gate.py .agents/hooks/task_list_sync.py .agents/hooks/no_ai_markers_check.py .agents/hooks/markdown_lint_check.py .agents/hooks/_check_markdown.py .agents/hooks/question_numbering_check.py .agents/hooks/status_block_check.py .agents/hooks/task_watchdog.py .agents/hooks/claude/sync_skill_links.py .agents/hooks/claude/standards_advisory_check.py .agents/hooks/copilot/prompt_reminder.py; New-Item -ItemType Directory -Force .agents/hooks | Out-Null }
```

The status check hook, `.agents/hooks/status-block-check/status_block_check.py`, is gone upstream, because no shipped wiring ever let it reject a reply. The task watchdog hook, `.agents/hooks/task-watchdog/task_watchdog.py`, is gone too, because it checked a `Tasks:` line that no reply writes any more. Remove their folders if you have them, because the refresh below adds and updates files and never deletes one, so the OpenCode and Kilo Code runner would keep starting the old copies on every tool call:

```powershell
if ((Test-Path .agents/hooks/status-block-check) -or (Test-Path .agents/hooks/task-watchdog)) { git rm -r -q --ignore-unmatch -- .agents/hooks/status-block-check .agents/hooks/task-watchdog; Remove-Item -Recurse -Force -LiteralPath .agents/hooks/status-block-check, .agents/hooks/task-watchdog -ErrorAction SilentlyContinue }
```

Refresh the hook folders, the OpenCode and Kilo plugin, and the Copilot hook file.

```powershell
foreach ($p in '.agents/hooks', '.agents/plugin', '.github/hooks') { if (Test-Path $p) { git checkout agent-standards/master -- $p 2>$null } }
```

Move the project to the new layout of the quality tools. An older import put them in `.metrics/tools`, and they now come with the `quality-loop` skill. Remove the old copy and the tool environments inside it. The scores in `.metrics/` stay. The old copy keeps working until this step runs.

```powershell
if (Test-Path .metrics/tools) { git rm -r -q --ignore-unmatch -- .metrics/tools; Remove-Item -Recurse -Force -LiteralPath .metrics/tools -ErrorAction SilentlyContinue }
```

The `security-review` skill is now `application-security-review`. If you have the old one, take the new folder and remove the old, so the refresh below finds it:

```powershell
if (Test-Path .agents/skills/security-review) { git checkout agent-standards/master -- .agents/skills/application-security-review; if ($LASTEXITCODE -eq 0) { git rm -r -q --ignore-unmatch -- .agents/skills/security-review; Remove-Item -Recurse -Force -LiteralPath .agents/skills/security-review -ErrorAction SilentlyContinue } }
```

An older import left `.agents/skills/quality-loop/tools` as a link to `.metrics/tools`, or, on Windows, as a plain text file that holds the link's target. Remove it before the skills are pulled, because the pull cannot put the tools folder where a file stands. The command leaves a real tools folder alone and does nothing when there is no link.

```powershell
$t = Get-Item -Force -LiteralPath .agents/skills/quality-loop/tools -ErrorAction SilentlyContinue; if ($t -and ($t.LinkType -or -not $t.PSIsContainer)) { git rm -q --cached --ignore-unmatch -- .agents/skills/quality-loop/tools; $t.Delete() }
```

Pull the upstream copy of every skill you currently have.

```powershell
if (Test-Path .agents/skills) { foreach ($d in Get-ChildItem -Directory .agents/skills) { git checkout agent-standards/master -- ".agents/skills/$($d.Name)/" 2>$null } }
```

```powershell
if (Test-Path .agents/instructions) { foreach ($f in Get-ChildItem -File .agents/instructions -Filter *.md) { git checkout agent-standards/master -- ".agents/instructions/$($f.Name)" 2>$null } }
```

`opencode.json` names the reply rules, `.agents/instructions/reply-rules.md`, which OpenCode and Kilo Code load. An older OpenCode or Kilo Code import did not bring that folder, so the loop above finds nothing to refresh there. Pull every file under `.agents/instructions` that your `opencode.json` names:

```powershell
if (Test-Path opencode.json) { foreach ($f in (Select-String -Path opencode.json -Pattern '\.agents/instructions/[^"]*' -AllMatches).Matches.Value) { git checkout agent-standards/master -- $f 2>$null } }
```

Pull the upstream copy of every subagent you currently have, across the four generated trees, and of every saved
Claude Code workflow you currently have.

```powershell
foreach ($base in '.agents/agents', '.codex/agents', '.github/agents', '.claude/workflows') { if (Test-Path $base) { foreach ($f in Get-ChildItem $base -File) { git checkout agent-standards/master -- "$base/$($f.Name)" 2>$null } } }; if (Test-Path .claude/agents) { foreach ($d in Get-ChildItem .claude/agents -Directory) { git checkout agent-standards/master -- ".claude/agents/$($d.Name)" 2>$null } }
```

The Claude Code tree keeps each subagent in its own folder, `.claude/agents/<name>/<name>.md`. A project imported while the tree was flat holds `.claude/agents/<name>.md` instead. Move each such file into its folder, leaving any subagent of your own in place:

```powershell
if (Test-Path .claude/agents) { foreach ($f in Get-ChildItem .claude/agents -File -Filter *.md) { git checkout agent-standards/master -- ".claude/agents/$($f.BaseName)/$($f.Name)" 2>$null; if ($LASTEXITCODE -eq 0) { Remove-Item -LiteralPath $f.FullName } } }
```

---

#### ⚠️ Stop here before the destructive part

The last command in this section overwrites the four configuration files the imports bring with the upstream copies. What you lose:

- API tokens you inlined.
- Servers you disabled or repointed.

Diff first, and run the checkout only once you are sure nothing of yours is in them.

Your configuration files are kept out of the loops above, for the reasons under
[what this skips](#what-this-skips-and-why). See what upstream would change in them.

```powershell
git diff agent-standards/master -- opencode.json .vscode/mcp.json .github/mcp.json .codex/config.toml
```

Take upstream's copy of all four once the diff has shown you nothing of yours is in them.

```powershell
git checkout agent-standards/master -- opencode.json .vscode/mcp.json .github/mcp.json .codex/config.toml
```

---

### OpenCode 2.x with everything in .opencode

A project that keeps every OpenCode file in `.opencode` and has no `.agents` folder cannot take the routine refresh above, because upstream's paths are not its own. It refreshes with the copy that imported it, which needs Python 3.12 or newer. That copy brings back every upstream skill and subagent, also one you removed on purpose, and leaves a skill or a subagent of your own alone.

Fetch first. PowerShell:

```powershell
git fetch agent-standards
```

Unix shell:

```bash
git fetch agent-standards
```

The folder copy adds and updates files and never deletes one, and the plugin runs every hook folder it finds in `.opencode/hooks/`, so a hook upstream removed keeps running from its old copy until you remove its folder. Upstream removed the status check hook, `status-block-check`, and the task watchdog hook, `task-watchdog`, and the next command removes their folders if a copy is there, tracked or not. Every hook upstream removes later is added to it. PowerShell:

```powershell
if ((Test-Path .opencode/hooks/status-block-check) -or (Test-Path .opencode/hooks/task-watchdog)) { git rm -r -q --ignore-unmatch -- .opencode/hooks/status-block-check .opencode/hooks/task-watchdog; Remove-Item -Recurse -Force -LiteralPath .opencode/hooks/status-block-check, .opencode/hooks/task-watchdog -ErrorAction SilentlyContinue }
```

Unix shell:

```bash
if [ -d .opencode/hooks/status-block-check ] || [ -d .opencode/hooks/task-watchdog ]; then git rm -r -q --ignore-unmatch -- .opencode/hooks/status-block-check .opencode/hooks/task-watchdog && rm -rf -- .opencode/hooks/status-block-check .opencode/hooks/task-watchdog; fi
```

An earlier copy brought `.opencode/skills/quality-loop/tools` as a link to `.metrics/tools`, or, on Windows, as a plain text file that holds the link's target. The tools now come in that folder with the skill, so remove the link first, because the copy cannot put a folder where a file stands. The command leaves a real tools folder alone and does nothing when there is no link. PowerShell:

```powershell
$t = Get-Item -Force -LiteralPath .opencode/skills/quality-loop/tools -ErrorAction SilentlyContinue; if ($t -and ($t.LinkType -or -not $t.PSIsContainer)) { git rm -q --cached --ignore-unmatch -- .opencode/skills/quality-loop/tools; $t.Delete() }
```

Unix shell:

```bash
if [ -L .opencode/skills/quality-loop/tools ] || [ -f .opencode/skills/quality-loop/tools ]; then git rm -q --cached --ignore-unmatch -- .opencode/skills/quality-loop/tools; rm -f -- .opencode/skills/quality-loop/tools; fi
```

The copy below adds and updates files and never deletes one, so remove Robert C. Martin's three tools from that folder first, so a file upstream deleted does not linger. PowerShell:

```powershell
$t = Get-Item -Force -LiteralPath .opencode/skills/quality-loop/tools -ErrorAction SilentlyContinue; if ($t -and $t.PSIsContainer -and -not $t.LinkType) { git rm -r -q --ignore-unmatch -- .opencode/skills/quality-loop/tools/crapper .opencode/skills/quality-loop/tools/dryer .opencode/skills/quality-loop/tools/mutator; Remove-Item -Recurse -Force -LiteralPath .opencode/skills/quality-loop/tools/crapper, .opencode/skills/quality-loop/tools/dryer, .opencode/skills/quality-loop/tools/mutator -ErrorAction SilentlyContinue }
```

Unix shell:

```bash
if [ -d .opencode/skills/quality-loop/tools ] && [ ! -L .opencode/skills/quality-loop/tools ]; then git rm -r -q --ignore-unmatch -- .opencode/skills/quality-loop/tools/crapper .opencode/skills/quality-loop/tools/dryer .opencode/skills/quality-loop/tools/mutator && rm -rf -- .opencode/skills/quality-loop/tools/crapper .opencode/skills/quality-loop/tools/dryer .opencode/skills/quality-loop/tools/mutator; fi
```

Copy upstream's `.agents` folders into `.opencode`, renaming every path on the way. Upstream's Claude Code hooks stay out, because OpenCode never runs them. PowerShell:

```powershell
python -c "import io,subprocess,tarfile;r='agent-standards/master';m={'.agents/skills':'.opencode/skills','.agents/agents':'.opencode/agents','.agents/hooks':'.opencode/hooks','.agents/instructions':'.opencode/instructions','.agents/plugin':'.opencode/plugins/agent-standards'};t=tarfile.open(fileobj=io.BytesIO(subprocess.run(['git','archive',r,*m],capture_output=True,check=True).stdout));d=lambda n:next((v+n[len(k):] for k,v in m.items() if n==k or n.startswith(k+'/')),None);e=('.agents/hooks/claude',);s=[x for x in t.getmembers() if d(x.name) and not (x.name in e or x.name.startswith(tuple(p+'/' for p in e)))];[setattr(x,'name',d(x.name)) for x in s];t.extractall('.',members=s,filter='data')"
```

Unix shell:

```bash
python3 -c "import io,subprocess,tarfile;r='agent-standards/master';m={'.agents/skills':'.opencode/skills','.agents/agents':'.opencode/agents','.agents/hooks':'.opencode/hooks','.agents/instructions':'.opencode/instructions','.agents/plugin':'.opencode/plugins/agent-standards'};t=tarfile.open(fileobj=io.BytesIO(subprocess.run(['git','archive',r,*m],capture_output=True,check=True).stdout));d=lambda n:next((v+n[len(k):] for k,v in m.items() if n==k or n.startswith(k+'/')),None);e=('.agents/hooks/claude',);s=[x for x in t.getmembers() if d(x.name) and not (x.name in e or x.name.startswith(tuple(p+'/' for p in e)))];[setattr(x,'name',d(x.name)) for x in s];t.extractall('.',members=s,filter='data')"
```

Pull the files whose paths stay the same. The quality-loop skill runs its tools as `.opencode/skills/quality-loop/tools/run` from the project and writes its scores to `.metrics/crap.edn`, `.metrics/dry.edn` and `.metrics/mutate/`. PowerShell:

```powershell
git checkout agent-standards/master -- docs/AGENT_TOOLING.md docs/MCP_SETUP.md docs/GLOBAL_SETUP.md docs/AGENTS-UPDATE.md
```

Unix shell:

```bash
git checkout agent-standards/master -- docs/AGENT_TOOLING.md docs/MCP_SETUP.md docs/GLOBAL_SETUP.md docs/AGENTS-UPDATE.md
```

Move the project to the new layout of the quality tools. An older import put them in `.metrics/tools`, and they now come with the `quality-loop` skill. Remove the old copy and the tool environments inside it. The scores in `.metrics/` stay. The old copy keeps working until this step runs. PowerShell:

```powershell
if (Test-Path .metrics/tools) { git rm -r -q --ignore-unmatch -- .metrics/tools; Remove-Item -Recurse -Force -LiteralPath .metrics/tools -ErrorAction SilentlyContinue }
```

Unix shell:

```bash
if [ -d .metrics/tools ]; then git rm -r -q --ignore-unmatch -- .metrics/tools && rm -rf -- .metrics/tools; fi
```

Check that the task list, its widget and their temporary `.tasks.*.tmp` files stay out of git. Each line that is missing is added and the rest is left alone. PowerShell:

```powershell
foreach ($p in '/tasks.md', '/.opencode/tasks.widget.json', '.tasks.*.tmp') { if (-not ((Test-Path .gitignore) -and (Get-Content .gitignore) -contains $p)) { Add-Content .gitignore "`n$p" } }
```

Unix shell:

```bash
for p in /tasks.md /.opencode/tasks.widget.json '.tasks.*.tmp'; do grep -qxF "$p" .gitignore 2>/dev/null || printf '\n%s\n' "$p" >> .gitignore; done
```

`.opencode/opencode.json` is yours and this refresh leaves it alone. To take upstream's servers, reply rules and backstop again, rebuild it with the next command, which drops your own changes. Run it on a committed file, so `git diff .opencode/opencode.json` shows what it dropped. PowerShell:

```powershell
python -c "import json,subprocess;g=lambda p:json.loads(subprocess.run(['git','show','agent-standards/master:'+p],capture_output=True,check=True).stdout);c={**g('opencode.json'),**g('.opencode/opencode.json')};[c.pop(k,None) for k in ('plugin','plugins')];c['instructions']=[x.replace('.agents/instructions/','.opencode/instructions/') for x in c.get('instructions',[])];open('.opencode/opencode.json','w',encoding='utf-8',newline='\n').write(json.dumps(c,indent=2)+'\n')"
```

Unix shell:

```bash
python3 -c "import json,subprocess;g=lambda p:json.loads(subprocess.run(['git','show','agent-standards/master:'+p],capture_output=True,check=True).stdout);c={**g('opencode.json'),**g('.opencode/opencode.json')};[c.pop(k,None) for k in ('plugin','plugins')];c['instructions']=[x.replace('.agents/instructions/','.opencode/instructions/') for x in c.get('instructions',[])];open('.opencode/opencode.json','w',encoding='utf-8',newline='\n').write(json.dumps(c,indent=2)+'\n')"
```

---

### What this skips and why

Nothing in this list is refreshed. Each one is either derived or yours.

- The symlinks, `.opencode/agents` and `.kilo/agents`, and `.claude/skills` where an older import left it. They point at
  [.agents/skills/](https://github.com/Lukk17/agent-standards/tree/master/.agents/skills) and [.agents/agents/](https://github.com/Lukk17/agent-standards/tree/master/.agents/agents), so they update the moment those
  directories do. Pulling the link itself would only risk turning it into a file.
- Your `.claude/settings.json`, which is yours alone. A project-scope plugin install writes the marketplace and the plugins into it, and it is also where your project permissions live. Never take upstream's copy: it switches on upstream's own plugin set, the one work on agent-standards itself needs, and holds none of your permissions.
- [opencode.json](../opencode.json) and [.codex/config.toml](../.codex/config.toml). Both carry your MCP servers
  next to a piece of gate wiring: `opencode.json` declares the plugin path, `.codex/config.toml` holds the Codex hook
  tables inline.
- [.vscode/mcp.json](../.vscode/mcp.json) and [.github/mcp.json](../.github/mcp.json), your MCP server sets.
- [AGENTS.md.example](../AGENTS.md.example) and your own `AGENTS.md`. The first is consumed once at setup, the
  second is the source of truth for your project's conventions.

Four of those are the configuration files the imports bring: [opencode.json](../opencode.json),
[.vscode/mcp.json](../.vscode/mcp.json), [.github/mcp.json](../.github/mcp.json), and
[.codex/config.toml](../.codex/config.toml). Between them
they carry every MCP server and two pieces of preflight wiring. That is why
they get their own two commands at the end of each shell section instead of riding the loops: `git checkout`
replaces a file whole, and everything local in it goes with it, an inlined token, a server you disabled, a host you
repointed. Diff first, every time, and run the checkout only once you are sure nothing of
yours is in them.

Who owns which half:

| File | Yours to customise | Tracks upstream |
| --- | --- | --- |
| [.vscode/mcp.json](../.vscode/mcp.json) | the whole file: server set, hosts, tokens | nothing |
| [.github/mcp.json](../.github/mcp.json) | the whole file: server set, hosts, tokens | nothing |
| [opencode.json](../opencode.json) | the `mcp` block, including the newly added `atlassian` server | the `plugin` array and the `instructions` array, which declare the gate and track upstream |
| [.codex/config.toml](../.codex/config.toml) | the `[mcp_servers.*]` tables | the `[[hooks.*]]` tables, which declare the gate |

The three MCP-only files become yours outright at import and never need to follow upstream again, unless you want a
newly added server. The other two are split: the gate half should stay identical to upstream so the preflight rule
keeps firing, and it shares a file with something of yours, so an upstream gate change is taken in on its own rather
than checked out. The release notes say when there is one.

#### Taking only the gate half

Each command below replaces the gate half of one file with upstream's copy, read through `git show`, and keeps
everything else in that file. Run them from the project root after `git fetch agent-standards`, only for the files you
have.

`opencode.json`, whose `plugin` and `instructions` arrays are replaced and whose `mcp` block stays. Unix shell:

```bash
python3 -c 'import re,subprocess;p="opencode.json";u=subprocess.check_output(["git","show","agent-standards/master:"+p],text=True,encoding="utf-8");t=open(p,encoding="utf-8").read();[t:=re.sub(r"\x22"+k+r"\x22: \[.*?\]",lambda m,k=k:re.search(r"\x22"+k+r"\x22: \[.*?\]",u,re.S).group(0),t,count=1,flags=re.S) for k in ("plugin","instructions")];open(p,"w",encoding="utf-8").write(t)'
```

PowerShell 7.4 or later:

```powershell
python -c 'import re,subprocess;p="opencode.json";u=subprocess.check_output(["git","show","agent-standards/master:"+p],text=True,encoding="utf-8");t=open(p,encoding="utf-8").read();[t:=re.sub(r"\x22"+k+r"\x22: \[.*?\]",lambda m,k=k:re.search(r"\x22"+k+r"\x22: \[.*?\]",u,re.S).group(0),t,count=1,flags=re.S) for k in ("plugin","instructions")];open(p,"w",encoding="utf-8").write(t)'
```

`.codex/config.toml`, where everything from the first `[[hooks.` table to the end of the file is replaced, and your
`[mcp_servers.*]` tables above it stay. It relies on the hook tables coming last, as they ship, so a table of your own
placed after them would be lost. Unix shell:

```bash
python3 -c 'import re,subprocess;p=".codex/config.toml";u=subprocess.check_output(["git","show","agent-standards/master:"+p],text=True,encoding="utf-8");t=open(p,encoding="utf-8").read();h=re.compile(r"^\[\[hooks\.",re.M);open(p,"w",encoding="utf-8").write(t[:h.search(t).start()]+u[h.search(u).start():])'
```

PowerShell 7.4 or later:

```powershell
python -c 'import re,subprocess;p=".codex/config.toml";u=subprocess.check_output(["git","show","agent-standards/master:"+p],text=True,encoding="utf-8");t=open(p,encoding="utf-8").read();h=re.compile(r"^\[\[hooks\.",re.M);open(p,"w",encoding="utf-8").write(t[:h.search(t).start()]+u[h.search(u).start():])'
```

Check the result against what you had. PowerShell or Unix shell, same command:

```bash
git diff -- opencode.json .codex/config.toml
```

---

### Bringing your own skills to the lean layout

The markdown lint that runs after an agent edits a file holds every skill under `.agents/skills/` to the lean layout, your own skills included. A skill of yours written before gets one violation for each rule it breaks, the next time an agent edits one of its files. The rules live in [.agents/hooks/markdown-lint-check/_check_markdown.py](https://github.com/Lukk17/agent-standards/blob/master/.agents/hooks/markdown-lint-check/_check_markdown.py):

1. The `description` in the front matter of `SKILL.md` is at most 220 characters.
2. `SKILL.md` is at most 4,500 characters, front matter included.
3. `SKILL.md` has no "When to activate", "Related skills" or "Checklist" section.
4. "When not to activate" holds at most 3 items, each on one line and each naming a skill or an agent in backticks, as in use `bash`.
5. Every file in `references/`, directly or in a topic subfolder at any depth, is linked from `SKILL.md`.
6. Every link inside the skill folder points at a file that exists.
7. A reference file over 100 lines opens with a `Contents:` list whose items link its own sections, as in `[Setup](#setup)`.

Bring each skill of yours in line once:

1. Keep in `SKILL.md` the purpose line, the rules that hold for every technology, and a routing table that links each reference file with a cue saying when to open it.
2. Move the technology detail to `references/`, one file per technology or operating system, and link every file from the routing table.
3. Move the triggers of "When to activate" into the description, the checklist to `references/checklist.md`, and each related skill into the description or under "When not to activate".

Refresh first, with the [Unix shell](#unix-shell) or [PowerShell](#powershell) section above, so the skills from upstream already follow the layout and a violation names a skill of yours. Then lint every skill file. Unix shell:

```bash
find .agents/skills -name '*.md' -exec python3 .agents/hooks/markdown-lint-check/_check_markdown.py {} +
```

PowerShell:

```powershell
python .agents/hooks/markdown-lint-check/_check_markdown.py (Get-ChildItem .agents/skills -Recurse -File -Filter *.md).FullName
```

The run ends with `Violations: 0.` once every skill follows the layout. It also reads skills another tool wrote there, such as OpenSpec's `openspec-*` skills. Leave those to the tool that writes them.

---

### Initialising OpenSpec

This repository ships no `openspec-*` skills of its own. OpenSpec is a consumer concern, and it matters here only
for where its skills go.

Install it globally, PowerShell:

```powershell
npm install -g @fission-ai/openspec@latest
```

Unix shell:

```bash
npm install -g @fission-ai/openspec@latest
```

Then initialise it from the project root. OpenSpec 2.x keeps its skills once per machine. PowerShell:

```powershell
openspec init --tools 'claude,opencode' --scope global
```

Unix shell:

```bash
openspec init --tools claude,opencode --scope global
```

The skills go to `~/.agents/skills/`, which Codex, OpenCode, Kilo Code and GitHub Copilot read natively, and `claude` links each of them into `~/.claude/skills/` for Claude Code. The run also creates the project's `openspec/` folder. Name `--scope` every time, because with no `--scope` and no terminal to ask in, OpenSpec 2.2.0 installs the skills globally anyway. The details are under [OpenSpec integration](AGENT_TOOLING.md#openspec-integration).

Keeping OpenSpec's own files current is a separate command, and it takes no tools flag: `openspec update` refreshes the skills, the global ones too when the project uses them, and on a project set up with OpenSpec 1.x it removes the `/opsx:` command files 1.x generated, keeping and listing one you edited. It replaces each OpenSpec skill folder whole, so an edit you made inside one is lost. PowerShell:

```powershell
openspec update
```

Unix shell:

```bash
openspec update
```

OpenSpec 2.x has no `/opsx:` commands. Call a skill by its name, `/openspec-propose` and the like, or `$openspec-propose` on Codex. A project configured for 1.x also renames the `default_schema` key in `openspec/config.yaml` to `schema`, because OpenSpec 2.x ignores the old key with no warning and gives a change the `spec-driven` schema.

---

### Maintenance

This file ships from upstream and is in its own refresh list, so a normal update keeps it current with the
agent-standards layout. Hand-edit the commands only when a layout change (a renamed directory, a split file, a new
top-level document) breaks the self-refresh before you can pull the corrected version. Keeping the update selective
makes that a conscious choice rather than an accident.
