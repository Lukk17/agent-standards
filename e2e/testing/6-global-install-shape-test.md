# Global install shape: e2e test

Suite B, global setup. Setup cost class 4: the whole documented global installation into the container's home
directory, plus a second bare directory to assert from.

The installation is one command, [setup-global.sh](../../sandbox-agent/setup-global.sh), the container's counterpart
of the per-agent procedure [docs/GLOBAL_SETUP.md](../../docs/GLOBAL_SETUP.md) describes a reader following on their
own machine. It lives beside [setup-project.sh](../../sandbox-agent/setup-project.sh) and runs only inside the
container, which is why it is a bash script with no Windows half and why it is not shipped to consumers.

This spec's Reset state and Run sections are the canonical global install for the whole suite.
[7-global-agent-discovery-test.md](7-global-agent-discovery-test.md),
[8-global-mcp-visibility-test.md](8-global-mcp-visibility-test.md), and
[9-global-gate-enforcement-test.md](9-global-gate-enforcement-test.md) run them by reference rather than repeating
them, so there is one copy to keep correct.

---

### What this verifies

- The installer follows [docs/GLOBAL_SETUP.md](../../docs/GLOBAL_SETUP.md) step for step. It clones into a temporary
  directory and deletes the clone when it is done, so no copy of the repository stays in the home directory. It fills
  `~/.config/agents`, the one shared folder, with the skills, the OpenCode-format subagents, the hook scripts, the plugin and the reply rules,
  and records the commit it installed in `~/.config/agents/.upstream-commit`.
- `~/.config/agents/AGENTS.md` is the one instruction file. It starts from `global/AGENTS.md.example` when none exists, never from the per-project `AGENTS.md.example`. `~/.claude/CLAUDE.md` is a real file importing it, which is the one shared file Claude Code reads, Codex, OpenCode and Kilo Code reach it through an `AGENTS.md` link each in their own directories, and Copilot through `COPILOT_CUSTOM_INSTRUCTIONS_DIRS`.
- Claude Code takes its skills, subagents and hooks as plugins with the user scope. The installer adds the marketplace and installs `core`, `review-and-security` and `hooks-all`, so `~/.claude/settings.json` names the marketplace, switches on exactly the plugins those three bundles install, none of them an MCP server, and holds no `hooks` key. No `~/.claude/skills` and no `~/.claude/agents` is written.
- `~/.config/codex/skills` is a real directory holding one link per shared skill, so the folder Codex writes there itself stays out of the shared tree.
- OpenCode and Kilo Code read `~/.config/agents/agents` through a link each rather than a copy. Codex and Copilot
  keep their own formats in their own directories, because neither can read the OpenCode format.
- OpenCode and Kilo Code both name the shared plugin directory by absolute path, OpenCode as a plain path in `opencode.json` and
  Kilo Code as a `file://` URL in `kilo.jsonc`, both name the shared skills in `skills.paths`, and neither holds a copy of the plugin, because a copy in their plugin
  directories would load the runner a second time.
- The Codex user hooks are exactly the block the guide prints, with the guide's placeholder home
  directory replaced by the container's own. That includes the `SubagentStart` text that tells a subagent to do its
  delegated task itself. The Claude Code hooks are the ones its hook plugins carry, each run from the plugin's own folder.
- Running the install a second time changes nothing and still exits 0, which is what makes adding a second agent later
  safe.
- The update refreshes only what is installed. It restores a damaged hook script, leaves a skill of the user's own
  alone, does not bring back a skill the user deleted, writes nothing under `~/.claude`, records the new commit,
  and leaves no clone behind.
- Every assertion runs from `/work/bare`, a directory that has had nothing imported into it. This is the point of the
  suite. A global install is only proven when the working directory contains none of the per-project files, because
  otherwise there is no way to tell which layer the agent read.
- Every hook call at user scope of Codex and Copilot names its script by absolute path. Each shipped wiring calls
  `.agents/hooks/<name>.py`, a project-relative path that resolves to nothing in a bare directory, so the
  installer rewrites it and this spec asserts that it did, for the gate and, on Codex, for the task-list mirror.
- The user-scope wiring of Codex and Copilot keeps the shape of the project wiring it stands in for: the same event set per agent, the same
  tool matcher, the same canonical wording, the same trimmed interpreter flags, and the same forced zero exit that turns a
  missing or broken hook back into an allow. A global install that drops an event or a zero exit gates less than the
  project install does, which is the exact difference this spec is here to catch.
- `markdown_lint_check.py` is copied into the shared tree and wired by no file of Codex or Copilot. On Claude Code the markdown lint and the standards advisory arrive with `hooks-all`, so with the user scope they run after an edit in every project. This spec asserts both.
- Out of scope, because the container is given no provider credentials: this spec starts no agent. Whether each tool
  reports what it found is [7-global-agent-discovery-test.md](7-global-agent-discovery-test.md), and whether the
  global gate copy refuses anything is [9-global-gate-enforcement-test.md](9-global-gate-enforcement-test.md).
- Also out of scope for this suite: installing for one agent rather than all five, which the installer supports by
  taking agent names as arguments. Every spec in suite B needs all five installed, so no spec here can end in a
  single-agent home directory. That case is covered instead by
  [verify-global.sh](../../sandbox-agent/verify-global.sh) run with `--scoped <agent>`, which the sandbox job in CI
  runs as its own step.
- Also out of scope: what the OpenCode and Kilo Code plugin does at runtime. It prefers the project's own
  `.agents/hooks/` and falls back to the `~/.config/agents/hooks/` this installer fills, unless the project holds the
  `.agents/no-global-hooks` opt-out, so in a bare directory it runs the home copies. No agent is started here, so
  this spec asserts the plugin file and the hook scripts landed and leaves the fallback to the plugin's unit tests.

---

### Prerequisites

Check that Docker answers on the host. PowerShell:

```powershell
docker compose version
```

Unix shell:

```bash
docker compose version
```

Expect exit 0.

Check the sandbox image exists. PowerShell:

```powershell
docker image inspect agent-standards-sandbox:local
```

Unix shell:

```bash
docker image inspect agent-standards-sandbox:local
```

Expect exit 0.

Record the commit under test, because the global install clones committed state only. PowerShell:

```powershell
git rev-parse --short HEAD
```

Unix shell:

```bash
git rev-parse --short HEAD
```

Expect exit 0. Copy the short hash into the run record.

---

### Reset state

Move into the sandbox directory, which is where Compose finds its `compose.yaml`. The same line works in
PowerShell and in a Unix shell.

```bash
cd sandbox-agent
```

Start the container shell. Everything after this block is typed into that shell. PowerShell:

```powershell
docker compose run --rm sandbox /bin/bash
```

Unix shell:

```bash
docker compose run --rm sandbox /bin/bash
```

Clear every directory the install writes to, plus `~/.claude.json`, which is not written by the install but by the
`claude mcp add` in [8-global-mcp-visibility-test.md](8-global-mcp-visibility-test.md). In a fresh container none of
them exist, so this is what makes the spec, and every spec that inherits this reset, re-runnable in a container that
has already run it once.

```bash
rm -rf "$HOME/.config/agents" "$HOME/.claude" "$HOME/.claude.json" "$HOME/.config/codex" "$HOME/.config/opencode" "$HOME/.config/kilo" "$HOME/.config/copilot"
```

Clear and recreate the bare directory the assertions run from.

```bash
rm -rf /work/bare
```

```bash
mkdir -p /work/bare
```

Let git read the mounted repository, which it refuses by default because the checkout belongs to another user. Two
entries are needed: git checks the working tree it discovered and the repository directory it resolved, and a clone
whose source is a path is keyed on that path's `.git` directory.

```bash
git config --global --add safe.directory /repo
```

```bash
git config --global --add safe.directory /repo/.git
```

---

### Run

The installer performs the same steps [docs/GLOBAL_SETUP.md](../../docs/GLOBAL_SETUP.md) describes, with one
substitution that is a property of the container rather than a change to the procedure: its temporary clone is made
from the mounted repository at `/repo` instead of the GitHub address, so the run tests the committed state of this
checkout. With `--update` it performs the guide's Updating section instead. The script lives in the sandbox image at
`/sandbox/setup-global.sh`, alongside the per-project [setup-project.sh](../../sandbox-agent/setup-project.sh) it
mirrors, and it is baked into the image rather than read from the mount, so a change to the script itself needs a
rebuild before this spec sees it.

Everything the installer copies comes from the clone it makes, so those are committed state.

For Claude Code the installer runs the guide's `claude plugin` commands with `--scope user`, with one more substitution of the same kind: the marketplace is the import branch of `/repo`, served over smart HTTP on `127.0.0.1` for the length of the install, instead of the GitHub address. Claude Code refuses a `file://` address and loads a local folder in place instead of copying each plugin into its cache.

1. Install for all five agents. Read `echo $?` immediately after this step, before running the next one.

```bash
/sandbox/setup-global.sh
```

2. Install again, unchanged, the way a reader adds a second agent later. The assertions below check that it neither
   duplicated anything nor failed. Read `echo $?` immediately after this step too.

```bash
/sandbox/setup-global.sh
```

3. Prepare the update. Delete one installed skill, the way a reader drops one they do not want.

```bash
rm -rf "$HOME/.config/agents/skills/markdown-writer"
```

4. Add a skill of your own, which no upstream skill shares a name with.

```bash
mkdir -p "$HOME/.config/agents/skills/e2e-own-skill" && printf -- '---\nname: e2e-own-skill\ndescription: Own skill.\n---\n' > "$HOME/.config/agents/skills/e2e-own-skill/SKILL.md"
```

5. Damage an installed hook script, so the update has something to restore.

```bash
printf '\n# damaged\n' >> "$HOME/.config/agents/hooks/preflight-gate/preflight_gate.py"
```

6. Record the digest of the Claude Code settings, which hold the marketplace and the plugins and which the update must not touch.

```bash
sha256sum "$HOME/.claude/settings.json" > /tmp/global-settings-before.txt
```

7. Run the update. Read `echo $?` immediately after this step.

```bash
/sandbox/setup-global.sh --update
```

8. Record which skills the update left, before the next step puts the deleted one back.

```bash
ls "$HOME/.config/agents/skills" > /tmp/global-update-skills.txt
```

9. Put the deleted skill back the way the guide adds one, by copying its folder, and remove your own skill again, so
   every later spec sees the full canonical set.

```bash
cp -R /repo/.agents/skills/markdown-writer "$HOME/.config/agents/skills/markdown-writer" && rm -rf "$HOME/.config/agents/skills/e2e-own-skill"
```

10. Move to the bare directory. Every assertion below runs from here.

```bash
cd /work/bare
```

---

### Expected

The first install exited 0.

```bash
echo $?
```

Expect `0`, read straight after run step 1.

The second install exited 0 as well, which is what makes running a section again safe.

```bash
echo $?
```

Expect `0`, read straight after run step 2.

The update exited 0.

```bash
echo $?
```

Expect `0`, read straight after run step 7.

No temporary clone outlived the install or the update, and no permanent copy of the repository sits in the home
directory.

```bash
test -z "$(find "${TMPDIR:-/tmp}" -mindepth 2 -maxdepth 2 -name agent-standards)" -a ! -e "$HOME/.agent-standards"
```

Expect exit 0.

The shared folder records the commit the update refreshed from, which is the one under test.

```bash
test "$(cat "$HOME/.config/agents/.upstream-commit")" = "$(git -C /repo rev-parse HEAD)"
```

Expect exit 0.

The update restored the damaged hook script to the committed file.

```bash
git -C /repo show HEAD:.agents/hooks/preflight-gate/preflight_gate.py | cmp - "$HOME/.config/agents/hooks/preflight-gate/preflight_gate.py"
```

Expect exit 0.

The update did not bring back the skill you deleted.

```bash
grep -qx markdown-writer /tmp/global-update-skills.txt
```

Expect exit 1, meaning the name is absent. Exit 0 here is a failure of the test.

The update left your own skill alone.

```bash
grep -qx e2e-own-skill /tmp/global-update-skills.txt
```

Expect exit 0.

The update did not touch `~/.claude/settings.json`, which holds settings of your own.

```bash
sha256sum -c /tmp/global-settings-before.txt
```

Expect exit 0.

The working directory holds none of the per-project files. If any of them were here, no later assertion in this suite
could tell which layer an agent read.

```bash
ls -A /work/bare | grep -E "^(\.agents|\.claude|\.codex|\.github|\.kilo|\.opencode|\.vscode|\.mcp\.json|opencode\.json|AGENTS\.md)$"
```

Expect exit 1, meaning `grep` matched nothing. Exit 0 here is a failure of the test.

The shared skills tree holds every canonical skill, counted against the mounted repository rather than a number
written into this spec.

```bash
test "$(find "$HOME/.config/agents/skills" -mindepth 1 -maxdepth 1 -type d | wc -l)" -eq "$(find /repo/.agents/skills -mindepth 1 -maxdepth 1 -type d | wc -l)"
```

Expect exit 0.

Claude Code got no skills folder and no subagent copy, neither from the two installs nor from the update, because its skills and subagents are plugins.

```bash
test ! -e "$HOME/.claude/skills" -a ! -e "$HOME/.claude/agents"
```

Expect exit 0.

Codex's skills location is a real directory, not a link, so the skills it bundles itself stay its own.

```bash
test -d "$HOME/.config/codex/skills" -a ! -L "$HOME/.config/codex/skills"
```

Expect exit 0.

The same number of skills is reachable through its per-skill links.

```bash
test "$(find -L "$HOME/.config/codex/skills" -mindepth 2 -maxdepth 2 -name SKILL.md | wc -l)" -eq "$(find /repo/.agents/skills -mindepth 2 -maxdepth 2 -name SKILL.md | wc -l)"
```

Expect exit 0.

The gate script landed in the shared tree, which the user-scope wiring of Codex and Copilot below names by absolute path, and so did the rules file it imports.

```bash
test -f "$HOME/.config/agents/hooks/preflight-gate/preflight_gate.py" -a -f "$HOME/.config/agents/hooks/preflight-gate/gate_rules.py"
```

Expect exit 0.

The other three hook scripts landed beside it. The markdown lint is on this list because the copy is one directory
rather than a file list, and the assertions further down are what say it stays unwired.

```bash
test -f "$HOME/.config/agents/hooks/no-ai-markers-check/no_ai_markers_check.py" -a -f "$HOME/.config/agents/hooks/task-list-sync/task_list_sync.py" -a -f "$HOME/.config/agents/hooks/markdown-lint-check/markdown_lint_check.py"
```

Expect exit 0.

Codex has every subagent in TOML.

```bash
test "$(find "$HOME/.config/codex/agents" -maxdepth 1 -name '*.toml' | wc -l)" -eq "$(find /repo/.agents/agents -maxdepth 1 -name '*.md' | wc -l)"
```

Expect exit 0.

OpenCode and Kilo Code read their subagents through a link each to the shared tree, not a copy.

```bash
test "$(readlink "$HOME/.config/opencode/agents")" = "$HOME/.config/agents/agents" -a "$(readlink "$HOME/.config/kilo/agents")" = "$HOME/.config/agents/agents"
```

Expect exit 0.

The shared tree holds every subagent, and both links reach them. The trailing slash makes `find` follow the link.

```bash
test "$(find "$HOME/.config/opencode/agents/" -maxdepth 1 -name '*.md' | wc -l)" -eq "$(find /repo/.agents/agents -maxdepth 1 -name '*.md' | wc -l)" -a "$(find "$HOME/.config/kilo/agents/" -maxdepth 1 -name '*.md' | wc -l)" -eq "$(find /repo/.agents/agents -maxdepth 1 -name '*.md' | wc -l)"
```

Expect exit 0.

GitHub Copilot has every subagent as `*.agent.md`.

```bash
test "$(find "$HOME/.config/copilot/agents" -maxdepth 1 -name '*.agent.md' | wc -l)" -eq "$(find /repo/.agents/agents -maxdepth 1 -name '*.md' | wc -l)"
```

Expect exit 0.

The second install nested no tree inside the one the first install made. Copying a directory onto an existing
directory of the same name is the classic way an install stops being repeatable, and it would leave the agent tree one
level deeper than any agent looks.

```bash
test ! -e "$HOME/.config/agents/agents/agents" -a ! -e "$HOME/.config/agents/skills/skills"
```

Expect exit 0.

There is one instruction file, `~/.config/agents/AGENTS.md`, and it started from the global template because none existed.

```bash
git -C /repo show HEAD:global/AGENTS.md.example | cmp - "$HOME/.config/agents/AGENTS.md"
```

Expect exit 0.

`~/.claude/CLAUDE.md` is a real file holding only the import, because a Cowork session skips a linked one. That import is the one thing Claude Code reads from the shared folder.

```bash
test -f "$HOME/.claude/CLAUDE.md" -a ! -L "$HOME/.claude/CLAUDE.md" && grep -qxF '@~/.config/agents/AGENTS.md' "$HOME/.claude/CLAUDE.md"
```

Expect exit 0.

Codex, OpenCode and Kilo Code point at it with a link each in their own directories, and Copilot has no link of its own.

```bash
for d in codex opencode kilo; do test "$(readlink "$HOME/.config/$d/AGENTS.md")" = "../agents/AGENTS.md" || exit 1; done; test ! -e "$HOME/.config/copilot/copilot-instructions.md"
```

Expect exit 0.

Kilo Code names the shared skills in `skills.paths` and carries no `instructions` key.

```bash
jq -e '.skills.paths == ["~/.config/agents/skills"] and (has("instructions") | not)' "$HOME/.config/kilo/kilo.jsonc"
```

Expect exit 0.

The Claude Code user settings name the marketplace the installer added and wire no hook themselves, because the hook plugins carry every one.

```bash
jq -e '(has("hooks") | not) and (.extraKnownMarketplaces["agent-standards"].source.source == "git")' "$HOME/.claude/settings.json"
```

Expect exit 0.

They switch on exactly the plugins that `core`, `review-and-security` and `hooks-all` install, read from the catalog Claude Code cloned, and nothing else.

```bash
python3 -c 'import json,os,sys;h=os.environ["HOME"];c={e["name"]:e for e in json.load(open(h+"/.claude/plugins/marketplaces/agent-standards/.claude-plugin/marketplace.json"))["plugins"]};f=lambda n:{n}.union(*[f(d) for d in c[n].get("dependencies",[])]);want={n+"@agent-standards" for b in sys.argv[1:] for n in f(b)};on={k for k,v in json.load(open(h+"/.claude/settings.json"))["enabledPlugins"].items() if v};sys.exit(on!=want)' core review-and-security hooks-all
```

Expect exit 0.

No plugin with the user scope carries an MCP server, because a server is declared in the project that uses it.

```bash
jq -e '[.enabledPlugins | keys[] | select(startswith("mcp-"))] == []' "$HOME/.claude/settings.json"
```

Expect exit 0.

A skill, a subagent, the gate script and the rules file it imports each sit in the plugin cache.

```bash
ls "$HOME"/.claude/plugins/cache/agent-standards/coding-standards/*/SKILL.md "$HOME"/.claude/plugins/cache/agent-standards/agent-code-reviewer/*/code-reviewer.md "$HOME"/.claude/plugins/cache/agent-standards/hook-preflight-gate/*/preflight_gate.py "$HOME"/.claude/plugins/cache/agent-standards/hook-preflight-gate/*/gate_rules.py
```

Expect exit 0 and four paths.

Every hook the switched-on hook plugins carry is one command for sh and PowerShell, whose two parts each start in the project, run a script of the plugin's own folder and force a zero exit, and names nothing in the shared folder.

```bash
jq -e --slurpfile s "$HOME/.claude/settings.json" '[.plugins[] | select(.category == "hook" and $s[0].enabledPlugins["\(.name)@agent-standards"] == true) | .hooks[][].hooks[].command] | length > 0 and all(startswith("set -- `#; try { $ErrorActionPreference = ") and contains(" Microsoft.PowerShell.Management\\Set-Location -LiteralPath $env:CLAUDE_PROJECT_DIR -ErrorAction Stop; ") and contains("& $py -S -E \"$env:CLAUDE_PLUGIN_ROOT/") and contains("<#` ; cd \"${CLAUDE_PROJECT_DIR}\" && ") and contains("\"${CLAUDE_PLUGIN_ROOT}\"/") and endswith(" ; exit 0 #>") and (contains(".config/agents/hooks/") | not))' "$HOME/.claude/plugins/marketplaces/agent-standards/.claude-plugin/marketplace.json"
```

Expect exit 0.

The markdown lint and the standards advisory are among them, so with the user scope both run after an edit in every project.

```bash
jq -e --slurpfile s "$HOME/.claude/settings.json" '[.plugins[] | select(.category == "hook" and $s[0].enabledPlugins["\(.name)@agent-standards"] == true) | .hooks.PostToolUse[]?.hooks[].command] | any(contains("markdown_lint_check.py")) and any(contains("standards_advisory_check.py"))' "$HOME/.claude/plugins/marketplaces/agent-standards/.claude-plugin/marketplace.json"
```

Expect exit 0.

The Codex user hooks are exactly the guide's block, with its placeholder home directory read as the
container's own, so the `SubagentStart` text and every other entry match what a reader pastes.

```bash
python3 -c 'import json,os,re,sys;h=os.environ["HOME"];g=open("/repo/docs/GLOBAL_SETUP.md").read();b=[x for x in re.findall(r"^\x60{3}json\n(.*?)^\x60{3}$",g,re.M|re.S) if "commandWindows" in x][0];sys.exit(json.loads(b.replace("/home/you/",h+"/"))!=json.load(open(h+"/.codex/hooks.json")))'
```

Expect exit 0.

Codex's user hooks file names the gate by absolute path, not by the project-relative path the shipped wiring uses, and the flag is part of the command string.

```bash
jq -e '[.hooks.PreToolUse[].hooks[].command] | any(contains("/.config/agents/hooks/preflight-gate/preflight_gate.py --format codex"))' "$HOME/.config/codex/hooks.json"
```

Expect exit 0.

Codex scopes the gate to the tools that can write, rather than firing it on every tool call.

```bash
jq -e '[.hooks.PreToolUse[].matcher] | any(type == "string" and test("Bash") and test("apply_patch"))' "$HOME/.config/codex/hooks.json"
```

Expect exit 0.

Codex forces a zero exit on the gate call, on the POSIX command and on its Windows sibling both. The codex format
denies with exit 0 and JSON on stdout and never uses a non-zero exit, so a bare invocation whose script is missing
would deny every tool call instead of allowing it.

```bash
jq -e '[.hooks.PreToolUse[].hooks[] | .command] | length > 0 and all(endswith("|| exit 0"))' "$HOME/.config/codex/hooks.json"
```

Expect exit 0.

The Windows siblings run in PowerShell, where `||` after a command is a parse error, so every one of them ends in
`; exit 0` instead.

```bash
jq -e '[.hooks[][].hooks[] | (.commandWindows // empty)] | length > 0 and all(endswith("; exit 0"))' "$HOME/.config/codex/hooks.json"
```

Expect exit 0.

Codex injects the short gate wording on a new prompt, and the subagent text at the
start of a subagent, because the gate wording tells its reader to name skills first and a subagent needs its own
scoped variant.

```bash
jq -e '[.hooks.UserPromptSubmit[].hooks[].command] | length >= 1 and all(contains("Before code work, name the skills"))' "$HOME/.config/codex/hooks.json"
```

Expect exit 0.

```bash
jq -e '[.hooks.SubagentStart[].hooks[].command] | length > 0 and all(contains("PREFLIGHT for a subagent:") and (contains("Delegate investigation") | not))' "$HOME/.config/codex/hooks.json"
```

Expect exit 0.

Codex wires the same six events its project configuration wires. `SessionStart` and `Stop` are the two that a
gate-only global install used to drop.

```bash
jq -e '[.hooks | keys[]] == ["PostToolUse", "PreToolUse", "SessionStart", "Stop", "SubagentStart", "UserPromptSubmit"]' "$HOME/.config/codex/hooks.json"
```

Expect exit 0.

Codex checks the reply formatting on `Stop`, by absolute path.

```bash
jq -e '[.hooks.Stop[].hooks[].command] | any(contains("/.config/agents/hooks/no-ai-markers-check/no_ai_markers_check.py --format codex"))' "$HOME/.config/codex/hooks.json"
```

Expect exit 0.

Codex puts the task list back at the start of a session, by absolute path. `SessionStart` is also what carries the
list through a compaction, because it fires again with `source` set to `compact`.

```bash
jq -e '[.hooks.SessionStart[].hooks[].command] | any(contains("/.config/agents/hooks/task-list-sync/task_list_sync.py --event sessionstart --format codex"))' "$HOME/.config/codex/hooks.json"
```

Expect exit 0.

Codex keeps the chat's plan in the task list on `PostToolUse` of its `update_plan` tool, by absolute path.

```bash
jq -e '[.hooks.PostToolUse[] | select(.matcher == "^update_plan$") | .hooks[].command] | any(contains("/.config/agents/hooks/task-list-sync/task_list_sync.py --event posttooluse --format codex"))' "$HOME/.config/codex/hooks.json"
```

Expect exit 0.

Every Codex POSIX command resolves the interpreter the same way the project wiring does, and still names the script
by absolute path.

```bash
jq -e '[.hooks[][].hooks[] | (.command // empty) | select(contains(".py"))] | length > 0 and all(contains("PY=$(for n in python3 python; do p=\"$PATH:\"; while [ -n \"$p\" ]; do d=\"${p%%:*}\"; p=\"${p#*:}\"; case \"$d\" in (/*) \"$d/$n\" -S -E -c \"import sys; sys.exit(sys.version_info < (3, 9))\" >/dev/null 2>&1 && printf %s \"$d/$n\" && exit 0 ;; esac; done; done; exit 1)") and contains("\"$PY\" -S -E /"))' "$HOME/.config/codex/hooks.json"
```

Expect exit 0.

Its Windows sibling moves to the project root in PowerShell first and then picks its interpreter with the PowerShell
pick: `python3`, `python`, then `py`, the launcher the python.org installer puts on the path, each at an absolute PATH
folder, the first that runs and is 3.9 or newer.

```bash
jq -e '[.hooks[][].hooks[] | (.commandWindows // empty) | select(contains(".py"))] | length > 0 and all(startswith("$root = git rev-parse --show-toplevel 2>$null; if ($root) { Set-Location -LiteralPath $root }; $abs = if (") and contains("$dirs = @(foreach ($e in ") and contains("if ($e -match $abs)") and contains("$dirs -contains ") and contains(":pick foreach ($n in ") and contains("break pick") and contains("-CommandType Application -All") and contains("sys.version_info < (3, 9)") and contains("& $py -S -E /"))' "$HOME/.config/codex/hooks.json"
```

Expect exit 0.

Every Codex command has a Windows sibling, because Codex picks one of the two per platform and a command with no
sibling is simply absent on the other.

```bash
jq -e '[.hooks[][].hooks[] | select(has("command"))] | length > 0 and all(has("commandWindows"))' "$HOME/.config/codex/hooks.json"
```

Expect exit 0.

Copilot's user hooks file does the same, from the shipped project wiring the installer rewrote.

```bash
jq -e '[.hooks.preToolUse[].bash] | any(contains("/.config/agents/hooks/preflight-gate/preflight_gate.py --format copilot"))' "$HOME/.config/copilot/hooks/preflight.json"
```

Expect exit 0.

Copilot keeps no task list, so no call in that file runs the task list hook.

```bash
jq -e '[.hooks[][] | (.bash // empty)] | any(contains("task_list_sync.py")) | not' "$HOME/.config/copilot/hooks/preflight.json"
```

Expect exit 0.

Copilot appends the reminder to every prompt on `userPromptTransformed`, by absolute path, which is the second call the
installer has to rewrite in that file.

```bash
jq -e '[.hooks.userPromptTransformed[].bash] | any(contains("/.config/agents/hooks/copilot/prompt-reminder/prompt_reminder.py"))' "$HOME/.config/copilot/hooks/preflight.json"
```

Expect exit 0.

Copilot checks the reply formatting on `agentStop`, by absolute path, which is the third call the installer has to
rewrite in that file.

```bash
jq -e '[.hooks.agentStop[].bash] | any(contains("/.config/agents/hooks/no-ai-markers-check/no_ai_markers_check.py --format copilot"))' "$HOME/.config/copilot/hooks/preflight.json"
```

Expect exit 0.

Every Copilot bash command resolves the interpreter the same way the project wiring does, and still names the
script by absolute path.

```bash
jq -e '[.hooks[][] | (.bash // empty) | select(contains(".py"))] | length > 0 and all(contains("PY=$(for n in python3 python; do p=\"$PATH:\"; while [ -n \"$p\" ]; do d=\"${p%%:*}\"; p=\"${p#*:}\"; case \"$d\" in (/*) \"$d/$n\" -S -E -c \"import sys; sys.exit(sys.version_info < (3, 9))\" >/dev/null 2>&1 && printf %s \"$d/$n\" && exit 0 ;; esac; done; done; exit 1)") and contains("\"$PY\" -S -E /"))' "$HOME/.config/copilot/hooks/preflight.json"
```

Expect exit 0.

Its PowerShell sibling picks its interpreter the same way, with the PowerShell pick.

```bash
jq -e '[.hooks[][] | (.powershell // empty) | select(contains(".py"))] | length > 0 and all(startswith("$abs = if (") and contains("$dirs = @(foreach ($e in ") and contains("if ($e -match $abs)") and contains("$dirs -contains ") and contains(":pick foreach ($n in ") and contains("break pick") and contains("-CommandType Application -All") and contains("sys.version_info < (3, 9)") and contains("& $py -S -E /"))' "$HOME/.config/copilot/hooks/preflight.json"
```

Expect exit 0.

No project-relative hook call survived that rewrite. The needle carries the space before the leading dot, because an
absolute path ends in the same `.agents/hooks/` the relative one starts with and a bare substring would match both.

```bash
grep -qF -- "-E .agents/hooks/" "$HOME/.config/copilot/hooks/preflight.json"
```

Expect exit 1, meaning the phrase is gone. Exit 0 here is a failure of the test.

The plugin sits once, in the shared folder, and OpenCode names its directory by absolute path. Its fallback to the home hooks is
runtime behaviour, for the reason given under What this verifies, so this asserts the wiring and claims nothing more.

```bash
jq -e --arg p "$HOME/.config/agents/plugin" '.plugin == [$p]' "$HOME/.config/opencode/opencode.json"
```

Expect exit 0.

Kilo Code names the same directory as an absolute `file://` URL.

```bash
jq -e --arg p "file://$HOME/.config/agents/plugin" '.plugin == [$p]' "$HOME/.config/kilo/kilo.jsonc"
```

Expect exit 0.

Neither holds a copy of the plugin in its own plugin directory, which it would load at startup as a second runner.

```bash
test -f "$HOME/.config/agents/plugin/hooks.js" -a -f "$HOME/.config/agents/plugin/index.js" -a ! -e "$HOME/.config/opencode/plugins" -a ! -e "$HOME/.config/kilo/plugin"
```

Expect exit 0.

---

### Fixtures

None. The installer writes every configuration file it needs, with the absolute paths taken from the container's own
`$HOME`, so there is nothing to copy in and nothing that hard-codes a home directory. The expected
Codex wiring is read out of [docs/GLOBAL_SETUP.md](../../docs/GLOBAL_SETUP.md) itself, so the guide and this spec
cannot drift apart, and the expected Claude Code plugins are read out of the catalog Claude Code cloned.

---

### Concurrency

- Mutates: the container's home directory, specifically `$HOME/.config/agents`, `$HOME/.claude`, `$HOME/.config/codex`,
  `$HOME/.config/opencode`, `$HOME/.config/kilo`, and `$HOME/.config/copilot`, plus `/work/bare`, the temporary clone the
  installer makes and deletes under `$TMPDIR`, and the `/tmp/global-*` records the update steps write. Nothing outside
  the container: `/repo` is mounted read-only and the container is discarded on exit.
- Conflicts with: every other spec in either suite when they share a container shell, because this one deletes and
  rewrites the whole global layer. Nothing at all when every spec gets its own `docker compose run --rm` container.
- Serial: false
