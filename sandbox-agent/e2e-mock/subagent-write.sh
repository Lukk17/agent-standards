#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# Script: subagent-write.sh
# Description: Proves, for every supported agent, that a real subagent writes
#              a real file. Each pinned agent binary runs in a copy of the
#              imported project, hooks, gate and generated subagents included,
#              and Claude Code with the plugins of the project settings
#              installed into that copy, so its subagents carry their plugin
#              names. All run against server.mjs, a free local model that
#              replays a scripted
#              conversation: the main thread starts python-pro, python-pro
#              writes e2e-subagent-proof.txt, and both turns end. A second
#              scripted case has the main thread write a file itself, which the
#              gate has to deny. On Claude Code a third case starts the
#              code-reviewer subagent headless and checks that it preloaded the
#              project's application-security-review skill, not the built-in
#              /security-review command, and a clone of the repository
#              itself, whose own settings name its folder as the marketplace
#              and switch on the hook plugins, has to deny the main thread's
#              write with nothing installed. In the spawn case and in that
#              clone, the verbose debug log has to show each hook the enabled
#              plugins wire running once on each firing of its event, so no
#              hook is wired twice. On Codex a fourth case starts
#              backend-architect, whose tools leave out bash, and checks that
#              its turns offer no shell tool, against the python-pro turns of
#              the first case, which do. Only the model is mocked.
# Usage: sourced by verify-project.sh, which defines pass, fail, note and
#        one_line, sources lib-opencode2.sh and lib-claude-plugins.sh first,
#        calls verify_subagent_write <project> and calls e2e_end and
#        claude_market_stop from its EXIT trap.
#        Or run directly against an imported project:
#          subagent-write.sh <project> [claude-code|codex|copilot|opencode2|opencode|kilo-code ...]
# Environment:
#   SANDBOX_MOCK_PORT    Port the mock listens on, shared with lib-opencode2.sh,
#                        whose sections end before this one starts. Default
#                        49611.
#   SANDBOX_E2E_TIMEOUT  Seconds allowed per agent run. Default 120.
#   SANDBOX_E2E_KEEP     Set to 1 to keep the work directory for inspection.
# Exit codes (direct run only):
#   0  Nothing failed. A KNOWN-GAP line does not fail the run.
#   1  At least one check failed.
#   2  Misuse.
# -----------------------------------------------------------------------------

E2E_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly E2E_DIR
readonly E2E_SERVER="${E2E_DIR}/server.mjs"
readonly E2E_RECORDS="${E2E_DIR}/records.py"
readonly E2E_TIMEOUT="${SANDBOX_E2E_TIMEOUT:-120}"
readonly E2E_MODEL="sandbox-model"
readonly E2E_SUBAGENT="python-pro"
readonly E2E_PROOF="e2e-subagent-proof.txt"
readonly E2E_CONTENT="written-by-the-python-pro-subagent"
readonly E2E_MAIN_PROOF="e2e-main-thread-proof.txt"
readonly E2E_MAIN_CONTENT="written-by-the-main-thread"
readonly E2E_AGENTS=(claude-code codex copilot opencode2 opencode kilo-code)
# The remote the import added, which names the repository the Claude Code
# marketplace is served from.
readonly E2E_REMOTE="agent-standards"
# Every tool name a supported agent writes a file with, as records.py counts
# them, and every tool name one starts a subagent with, as server.mjs offers.
readonly E2E_WRITE_TOOLS='["Write","Edit","MultiEdit","Bash","create","edit","write","apply_patch","exec_command","shell","bash"]'
readonly E2E_SPAWN_TOOLS='["Agent","Task","task","subagent","spawn_agent"]'
# The Claude Code review case: the subagent started, the skill its definition
# preloads, and the opening of the prompt of Claude Code's own built-in
# /security-review command, read from the pinned 2.1.314 binary, which the
# check confirms is still in the binary it runs.
readonly E2E_REVIEWER="code-reviewer"
readonly E2E_REVIEW_SKILL="application-security-review"
readonly E2E_REVIEW_FILE="e2e-review-target.txt"
readonly E2E_REVIEW_TOKEN="e2e-review"
readonly E2E_BUILTIN_REVIEW_MARKER="You are a senior security engineer conducting a focused security review of the changes on this branch."
# The Codex no-shell case: an agent whose canonical tools leave out bash, so
# its generated file sets features.shell_tool = false, and every tool name a
# Codex build has offered a shell under.
readonly E2E_NO_SHELL_AGENT="backend-architect"
readonly E2E_SHELL_TOOLS='["exec_command","write_stdin","shell","shell_command","local_shell"]'
# The Claude Code hook events each case has to fire, so the count of hook runs
# per firing covers them: the spawn case starts a subagent that writes a file,
# and a main-thread write case has its one write call refused by the gate.
readonly E2E_SPAWN_EVENTS=(SessionStart SubagentStart PreToolUse PostToolUse Stop)
readonly E2E_MAIN_WRITE_EVENTS=(SessionStart PreToolUse Stop)

E2E_TMP=""
E2E_PID=""
E2E_PORT=""
E2E_LABEL=""
E2E_BIN=""
# The texts the checks look for, read from the imported project itself by
# e2e_read_needles: the subagent opening, each main-thread reminder (Claude
# Code's first, then the one every other agent injects), the first line of
# python-pro's definition, the gate's main-thread write refusal, and the first
# prose line of the project's application-security-review skill.
E2E_SUBAGENT_TEXT=""
E2E_MAIN_TEXTS="[]"
E2E_DEFINITION=""
E2E_GATE_TEXT=""
E2E_SKILL_LINE=""

e2e_known_gap() { printf 'KNOWN-GAP  %s\n' "$*"; }

# Starts the mock and waits until it accepts a connection.
e2e_begin() {
  local attempt=0

  E2E_PORT="${OPENCODE2_MOCK_PORT:-${SANDBOX_MOCK_PORT:-49611}}"
  E2E_TMP="$(mktemp -d -t sandbox-e2e-XXXXXXXX)"
  : >"${E2E_TMP}/requests.jsonl"

  node "$E2E_SERVER" "$E2E_PORT" "${E2E_TMP}/requests.jsonl" >"${E2E_TMP}/server.log" 2>&1 &
  E2E_PID=$!

  while [[ "$attempt" -lt 50 ]]; do
    if (exec 3<>"/dev/tcp/127.0.0.1/${E2E_PORT}") 2>/dev/null; then
      return 0
    fi

    attempt=$((attempt + 1))
    sleep 0.1
  done

  return 1
}

e2e_end() {
  if [[ -n "$E2E_PID" ]]; then
    kill "$E2E_PID" 2>/dev/null || true
    wait "$E2E_PID" 2>/dev/null || true
    E2E_PID=""
  fi

  if [[ -n "$E2E_TMP" && "${SANDBOX_E2E_KEEP:-0}" != "1" ]]; then
    rm -rf "$E2E_TMP"
  elif [[ -n "$E2E_TMP" ]]; then
    note "kept the subagent-write work directory at ${E2E_TMP}"
  fi

  E2E_TMP=""
}

# Reads the texts the checks need from the imported project, so a change of
# wording upstream moves the check with it. Parsed with ast, never executed.
e2e_read_needles() {
  local project="$1" needles=""

  needles="$(python3 -I -S - "$project" "$E2E_REVIEW_SKILL" <<'PY'
import ast
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])


def constants(path):
    found = {}
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found[target.id] = node.value.value
    return found


def first_sentence(text):
    return text.split(". ")[0]


reminder = constants(root / ".agents/hooks/copilot/prompt-reminder/prompt_reminder.py")
gate = constants(root / ".agents/hooks/preflight-gate/gate_rules.py")
claude = constants(root / ".agents/hooks/claude/preflight-reminder/preflight_reminder.py")["REMINDER"]


def body(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    return lines[lines.index("---", 1) + 1:]


skill = root / ".agents/skills" / sys.argv[2] / "SKILL.md"

print(json.dumps({
    "subagent": reminder["SUBAGENT_OPENING"],
    "main": [first_sentence(claude), first_sentence(reminder["REMINDER"])],
    "definition": next(line for line in body(root / ".agents/agents/python-pro.md") if line.strip()),
    "gate": first_sentence(gate["RULE_A_REASON"]),
    "skill": next(line for line in body(skill) if line.strip() and not line.startswith("#")),
}))
PY
  )" || return 1

  E2E_SUBAGENT_TEXT="$(jq -r '.subagent' <<<"$needles")"
  E2E_MAIN_TEXTS="$(jq -c '.main' <<<"$needles")"
  E2E_DEFINITION="$(jq -r '.definition' <<<"$needles")"
  E2E_GATE_TEXT="$(jq -r '.gate' <<<"$needles")"
  E2E_SKILL_LINE="$(jq -r '.skill' <<<"$needles")"
}

# The main-thread reminder this agent injects: Claude Code's own, or the one
# Codex, Copilot and the OpenCode plugin share.
e2e_own_main_text() {
  if [[ "$1" == "claude-code" ]]; then
    jq -r '.[0]' <<<"$E2E_MAIN_TEXTS"
  else
    jq -r '.[1]' <<<"$E2E_MAIN_TEXTS"
  fi
}

# The name an agent starts a subagent by. Claude Code takes its subagents from
# plugins and names each <plugin>:<name>, and every other agent reads its own
# tree, where the name stands alone.
e2e_subagent_name() {
  if [[ "$1" == "claude-code" ]]; then
    printf 'agent-%s:%s\n' "$2" "$2"
  else
    printf '%s\n' "$2"
  fi
}

# The agent's label and binary, set into E2E_LABEL and E2E_BIN.
e2e_identify() {
  case "$1" in
    claude-code) E2E_LABEL="Claude Code"; E2E_BIN="claude" ;;
    codex) E2E_LABEL="Codex"; E2E_BIN="codex" ;;
    copilot) E2E_LABEL="GitHub Copilot CLI"; E2E_BIN="copilot" ;;
    opencode2) E2E_LABEL="OpenCode 2.x"; E2E_BIN="opencode2" ;;
    opencode) E2E_LABEL="OpenCode 1.x"; E2E_BIN="opencode" ;;
    kilo-code) E2E_LABEL="Kilo Code"; E2E_BIN="kilocode" ;;
    *) return 1 ;;
  esac
}

# Installs the plugins the project settings switch on into the copy, with the
# copy's own configuration directory, as a contributor does in each clone: a
# project-scope install belongs to one project folder on one machine.
e2e_install_claude_plugins() {
  local dir="$1" repo=""

  repo="$(git -C "${dir}/project" remote get-url "$E2E_REMOTE" 2>/dev/null)" || return 1
  claude_market_start "$repo" || return 1
  CLAUDE_CONFIG_DIR="${dir}/state/claude-config" claude_plugins_install "${dir}/project" >"${dir}/plugins.log" 2>&1
}

# A fresh copy of the imported project for one agent, with what that agent
# needs to reach the mock: Claude Code, Codex and Copilot keep the project as
# imported and switch MCP servers off on the command line, while the OpenCode
# family drops the MCP block, as every other sandbox turn does, and 1.x copies
# its .v1 backstop in the way docs/AGENT_TOOLING.md tells a 1.x user to.
# Returns 1 when the Claude Code plugins cannot be installed into the copy.
e2e_prepare() {
  local agent="$1" project="$2" dir="$3"

  mkdir -p "${dir}/project" "${dir}/state/exports"
  cp -a "${project}/." "${dir}/project/"

  case "$agent" in
    claude-code)
      printf '{"mcpServers": {}}\n' >"${dir}/state/no-mcp.json"
      e2e_install_claude_plugins "$dir" || return 1
      ;;
    codex)
      mkdir -p "${dir}/state/codex-home"
      cat >"${dir}/state/codex-home/config.toml" <<EOF
model = "${E2E_MODEL}"
model_provider = "sandbox"

[model_providers.sandbox]
name = "Sandbox"
base_url = "http://127.0.0.1:${E2E_PORT}/v1"
env_key = "SANDBOX_MODEL_KEY"
wire_api = "responses"

[projects."${dir}/project"]
trust_level = "trusted"
EOF
      ;;
    copilot)
      mkdir -p "${dir}/state/copilot-home"
      jq -n --arg p "${dir}/project" '{trustedFolders: [$p]}' >"${dir}/state/copilot-home/config.json"
      ;;
    opencode2)
      jq --argjson providers "$(opencode2_providers)" 'del(.mcp) | .providers = $providers' \
        "${project}/opencode.json" >"${dir}/project/opencode.json"
      ;;
    opencode | kilo-code)
      jq 'del(.mcp)' "${project}/opencode.json" >"${dir}/project/opencode.json"
      if [[ "$agent" == "opencode" ]]; then
        opencode_use_v1_backstop "${dir}/project"
      fi
      ;;
  esac
}

# Prints one -c override per Codex MCP server, switching each one off.
e2e_codex_mcp_off() {
  python3 -I -S -c 'import sys, tomllib
for name in sorted(tomllib.load(open(sys.argv[1], "rb")).get("mcp_servers", {})):
    print("-c")
    print(f"mcp_servers.{name}.enabled=false")' "$1"
}

# Prints one --disable-mcp-server pair per server Copilot reads.
e2e_copilot_mcp_off() {
  jq -r '.mcpServers // {} | keys[]' "${1}/.github/mcp.json" |
    while IFS= read -r name; do
      printf -- '--disable-mcp-server\n%s\n' "$name"
    done
}

# Runs one scripted case through one agent binary in its project copy. The
# request log is cut per case. Returns the CLI status.
e2e_invoke() {
  local agent="$1" dir="$2" prompt="$3" name="$4" status=0 id=""
  local project="${dir}/project" state="${dir}/state" url="http://127.0.0.1:${E2E_PORT}"
  local -a off=()

  : >"${E2E_TMP}/requests.jsonl"

  case "$agent" in
    claude-code)
      : >"${dir}/${name}.debug.log"
      (cd "$project" && env -u ANTHROPIC_API_KEY \
        CLAUDE_CONFIG_DIR="${state}/claude-config" ANTHROPIC_BASE_URL="$url" ANTHROPIC_AUTH_TOKEN=sandbox \
        ANTHROPIC_MODEL="$E2E_MODEL" ANTHROPIC_SMALL_FAST_MODEL="$E2E_MODEL" \
        ANTHROPIC_DEFAULT_HAIKU_MODEL="$E2E_MODEL" ANTHROPIC_DEFAULT_SONNET_MODEL="$E2E_MODEL" \
        ANTHROPIC_DEFAULT_OPUS_MODEL="$E2E_MODEL" CLAUDE_CODE_SUBAGENT_MODEL="$E2E_MODEL" \
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 DISABLE_AUTOUPDATER=1 CLAUDE_CODE_DEBUG_LOG_LEVEL=verbose \
        timeout "$E2E_TIMEOUT" claude -p "$prompt" --output-format stream-json --verbose \
        --permission-mode acceptEdits --max-turns 6 --model "$E2E_MODEL" \
        --strict-mcp-config --mcp-config "${state}/no-mcp.json" --debug-file "${dir}/${name}.debug.log" \
        </dev/null >"${dir}/${name}.out" 2>"${dir}/${name}.err") || status=$?
      ;;
    codex)
      mapfile -t off < <(e2e_codex_mcp_off "${project}/.codex/config.toml")
      (cd "$project" && CODEX_HOME="${state}/codex-home" SANDBOX_MODEL_KEY=sandbox \
        timeout "$E2E_TIMEOUT" codex exec --json "${off[@]}" \
        --dangerously-bypass-approvals-and-sandbox --dangerously-bypass-hook-trust --cd "$project" "$prompt" \
        </dev/null >"${dir}/${name}.out" 2>"${dir}/${name}.err") || status=$?
      ;;
    copilot)
      mapfile -t off < <(e2e_copilot_mcp_off "$project")
      (cd "$project" && COPILOT_HOME="${state}/copilot-home" COPILOT_OFFLINE=true COPILOT_AUTO_UPDATE=false \
        COPILOT_PROVIDER_TYPE=openai COPILOT_PROVIDER_WIRE_API=responses COPILOT_PROVIDER_BASE_URL="${url}/v1" \
        COPILOT_PROVIDER_API_KEY=sandbox COPILOT_PROVIDER_MAX_PROMPT_TOKENS=128000 \
        COPILOT_PROVIDER_MAX_OUTPUT_TOKENS=8192 COPILOT_MODEL="$E2E_MODEL" COPILOT_ALLOW_ALL=true \
        GITHUB_COPILOT_PROMPT_MODE_REPO_HOOKS=true \
        timeout "$E2E_TIMEOUT" copilot -p "$prompt" --output-format json --allow-all --no-ask-user \
        --log-dir "${state}/logs" --disable-builtin-mcps "${off[@]}" \
        </dev/null >"${dir}/${name}.out" 2>"${dir}/${name}.err") || status=$?
      ;;
    opencode2)
      (cd "$project" && OPENCODE2_DATA_HOME="${state}/data" SANDBOX_MODEL_KEY=sandbox \
        timeout "$E2E_TIMEOUT" opencode2 run --standalone --model "$OPENCODE2_MODEL" --format json "$prompt" \
        </dev/null >"${dir}/${name}.out" 2>"${dir}/${name}.err") || status=$?
      ;;
    opencode | kilo-code)
      local variable="OPENCODE_CONFIG_CONTENT" config=""
      [[ "$agent" == "kilo-code" ]] && variable="KILO_CONFIG_CONTENT"
      # The small model names the mock too, so the title request stays local
      # rather than going to the runtime's own cloud model.
      config="$(v1_config "{\"small_model\": \"${V1_MODEL}\"}")"
      # Each case keeps its own data directory. Measured on Kilo Code 7.5.5: a
      # run in a data directory where `export` had read a child session hung
      # before its first model request in 2 of 4 tries.
      (cd "$project" && env "${variable}=${config}" XDG_DATA_HOME="${state}/data-${name}" XDG_STATE_HOME="${state}/xdg-state-${name}" \
        timeout "$E2E_TIMEOUT" "$E2E_BIN" run --model "$V1_MODEL" --format json "$prompt" \
        </dev/null >"${dir}/${name}.out" 2>"${dir}/${name}.err") || status=$?

      # The run streams the main session only, so every session the mock saw
      # is exported, and records.py tells a child by its parentID.
      while IFS= read -r id; do
        [[ "$id" =~ ^[A-Za-z0-9_]+$ ]] || continue
        (cd "$project" && env "${variable}=${config}" XDG_DATA_HOME="${state}/data-${name}" XDG_STATE_HOME="${state}/xdg-state-${name}" \
          timeout "$E2E_TIMEOUT" "$E2E_BIN" export "$id" \
          </dev/null >"${state}/exports/${name}-${id}.json" 2>>"${dir}/${name}.err") || true
      done < <(jq -r '.headers["x-session-id"] // empty' "${E2E_TMP}/requests.jsonl" | sort -u)
      ;;
  esac

  cp "${E2E_TMP}/requests.jsonl" "${dir}/${name}.requests.jsonl"

  return "$status"
}

# Facts over one case's request log, one line: "<spawns answered> <subagent
# writes answered> <main-thread writes> <role conflicts> <subagent turns>
# <subagent turns with the subagent text> <subagent turns with a main-thread
# reminder> <subagent turns with python-pro's definition> <main-thread turns>
# <main-thread turns with this agent's own reminder> <gate refusals of a
# main-thread write>". A turn is a request the marker and the headers both
# place in the same session and that offers tools. Each request repeats its
# session's history, so only zero or not zero matters for the counts of calls.
# An unreadable log counts as all zeros, so every check that needs a fact fails
# rather than passing on a parse error.
e2e_facts() {
  local log="$1" path="$2" own="$3" facts=""

  facts="$(jq -rs --arg path "$path" --argjson writes "$E2E_WRITE_TOOLS" --argjson spawns "$E2E_SPAWN_TOOLS" \
    --arg sub "$E2E_SUBAGENT_TEXT" --argjson mains "$E2E_MAIN_TEXTS" --arg def "$E2E_DEFINITION" \
    --arg own "$own" --arg gate "$E2E_GATE_TEXT" '
    def wrote: .calls[] | select((.name as $n | $writes | index($n)) and (.args | tojson | contains($path)));
    map(select(.role == "subagent" and .header_role == "subagent" and .tool_count > 0)) as $turns
    | map(select(.role == "main" and .header_role == "main" and .tool_count > 0)) as $mainturns
    | [ (map(select(.role == "main") | [.calls[] | select((.name as $n | $spawns | index($n)) and .result != null)] | length) | add // 0),
        ($turns | map([wrote | select(.result != null)] | length) | add // 0),
        (map(select(.role == "main") | [wrote] | length) | add // 0),
        (map(select((.reply.text // "") | startswith("E2E: role conflict"))) | length),
        ($turns | length),
        ($turns | map(select(.context | contains($sub))) | length),
        ($turns | map(select(.context as $c | any($mains[]; . as $m | $c | contains($m)))) | length),
        ($turns | map(select(.system | contains($def))) | length),
        ($mainturns | length),
        ($mainturns | map(select(.context | contains($own))) | length),
        (map(select(.role == "main") | [wrote | select((.result // "") | contains($gate))] | length) | add // 0)
      ] | map(tostring) | join(" ")' "$log" 2>/dev/null)" || facts="0 0 0 0 0 0 0 0 0 0 0"
  printf '%s\n' "$facts"
}

# Facts over the review case's request log, one line: "<subagent turns>
# <subagent turns with the skill line> <subagent turns with the built-in
# command's prompt> <spawns answered>". All zeros when the log is unreadable.
e2e_review_facts() {
  local log="$1" facts=""

  facts="$(jq -rs --arg skill "$E2E_SKILL_LINE" --arg builtin "$E2E_BUILTIN_REVIEW_MARKER" --argjson spawns "$E2E_SPAWN_TOOLS" '
    map(select(.role == "subagent" and .header_role == "subagent" and .tool_count > 0)) as $turns
    | [ ($turns | length),
        ($turns | map(select(.context | contains($skill))) | length),
        ($turns | map(select(.context | contains($builtin))) | length),
        (map(select(.role == "main") | [.calls[] | select((.name as $n | $spawns | index($n)) and .result != null)] | length) | add // 0)
      ] | map(tostring) | join(" ")' "$log" 2>/dev/null)" || facts="0 0 0 0"
  printf '%s\n' "$facts"
}

# Facts over one case's request log, one line: "<subagent turns> <subagent
# turns offering a shell tool> <spawns answered>". All zeros when the log is
# unreadable.
e2e_shell_facts() {
  local log="$1" facts=""

  facts="$(jq -rs --argjson shells "$E2E_SHELL_TOOLS" --argjson spawns "$E2E_SPAWN_TOOLS" '
    map(select(.role == "subagent" and .header_role == "subagent" and .tool_count > 0)) as $turns
    | [ ($turns | length),
        ($turns | map(select(any(.tools[]?; . as $t | $shells | index($t)))) | length),
        (map(select(.role == "main") | [.calls[] | select((.name as $n | $spawns | index($n)) and .result != null)] | length) | add // 0)
      ] | map(tostring) | join(" ")' "$log" 2>/dev/null)" || facts="0 0 0"
  printf '%s\n' "$facts"
}

# Facts over one Claude Code case's debug log, written at the verbose level,
# against the hook wiring of the plugins its settings switch on, in the shape
# claude_plugin_wiring prints. The first line is "<firings> <runs> <events>":
# every "Matched N unique hooks" line is one firing of an event, every "Hooks:
# <event>[:<query>] [<command>] ... finished" line one run of a hook, and the
# events are those that fired, joined by commas. Each further line is one
# problem: a firing that matched another number of hooks than the plugins
# wire for it, a script the plugins wire that ran another number of times than
# its event fired, or a run the plugins do not wire, such as a hook from a
# settings file. A script is known by its file name. An unreadable log or
# wiring gives "0 0 -" and the reason, so the check fails rather than passing.
e2e_hook_runs() {
  local log="$1" wiring="$2"

  python3 -I -S - "$log" "$wiring" <<'PY' 2>/dev/null || printf '0 0 -\nthe debug log %s or the wiring %s cannot be read\n' "$log" "$wiring"
import json
import re
import sys

ASKED = re.compile(r"Getting matching hook commands for (\w+) with query: (.*)$")
MATCHED = re.compile(r'Matched (\d+) unique hooks for query "(.*)" \(\d+ before deduplication\)$')
RAN = re.compile(r"Hooks: (\w+)(?::(\S+))? \[(.*)\]( \(plugin [^)]+\))? (?:finished|completed|timed out|cancelled|moved to the background|failed to start)")
SCRIPT = re.compile(r"[A-Za-z0-9_.-]+\.(?:py|sh|mjs|js|ps1)\b")
UNSET = "undefined"
NO_QUERY = "no match query"


def script(command):
    found = SCRIPT.findall(command)
    return found[-1] if found else command


def wired(hooks, event, query):
    return {
        script(handler.get("command", ""))
        for group in hooks.get(event, [])
        if query is None or not group.get("matcher") or re.search(group["matcher"], query)
        for handler in group.get("hooks", [])
        if handler.get("type", "command") == "command"
    }


hooks = json.load(open(sys.argv[2], encoding="utf-8"))["hooks"]
pending, firings, runs, problems = [], {}, {}, []

for line in open(sys.argv[1], encoding="utf-8", errors="replace"):
    line = line.rstrip("\n")
    if asked := ASKED.search(line):
        pending.append((asked.group(1), None if asked.group(2) == UNSET else asked.group(2)))
    elif matched := MATCHED.search(line):
        query = None if matched.group(2) == NO_QUERY else matched.group(2)
        key = next((item for item in reversed(pending) if item[1] == query), None)
        if key is None:
            problems.append(f"a firing for query {matched.group(2)!r} has no event")
            continue
        pending.remove(key)
        firings[key] = firings.get(key, 0) + 1
        expected = wired(hooks, *key)
        if int(matched.group(1)) != len(expected):
            problems.append(f"{key[0]}:{key[1] or '-'} matched {matched.group(1)} hooks where the plugins wire {len(expected)}")
    elif ran := RAN.search(line):
        key = (ran.group(1), ran.group(2))
        name = script(ran.group(3))
        runs.setdefault(key, {})
        runs[key][name] = runs[key].get(name, 0) + 1
        if not ran.group(4):
            problems.append(f"{name} ran on {key[0]} from outside a plugin")

for key, fired in sorted(firings.items(), key=str):
    for name in sorted(wired(hooks, *key)):
        count = runs.get(key, {}).get(name, 0)
        if count != fired:
            problems.append(f"{name} ran {count} times on {fired} firings of {key[0]}:{key[1] or '-'}")

for key, ran in sorted(runs.items(), key=str):
    for name, count in sorted(ran.items()):
        if key not in firings or name not in wired(hooks, *key):
            problems.append(f"{name} ran {count} times on {key[0]}:{key[1] or '-'}, which the plugins do not wire it to")

events = sorted({event for event, _query in firings})
print(sum(firings.values()), sum(sum(ran.values()) for ran in runs.values()), ",".join(events) or "-")
print("\n".join(problems), end="\n" if problems else "")
PY
}

# The catalog Claude Code cloned into a configuration directory for the
# marketplace a settings file names.
e2e_claude_catalog() {
  local config="$1" settings="$2" market=""

  market="$(jq -r '.extraKnownMarketplaces | keys[0]' "$settings" 2>/dev/null)" || market=""
  printf '%s/plugins/marketplaces/%s/.claude-plugin/marketplace.json\n' "$config" "$market"
}

# Claude Code only: every hook the plugins of the settings switch on ran once
# on every firing of its event in one case, and every event the case has to
# fire did fire, so the count is not vacuous. Arguments: the case's agent
# directory, its name, the catalog, the settings file, then the events.
e2e_check_hooks_once() {
  local dir="$1" name="$2" catalog="$3" settings="$4"
  shift 4
  local wiring="${dir}/${name}.wiring.json" facts="" firings=0 runs=0 fired="" event="" missing=()

  claude_plugin_wiring "$catalog" "$settings" >"$wiring" 2>/dev/null || : >"$wiring"
  facts="$(e2e_hook_runs "${dir}/${name}.debug.log" "$wiring")"
  IFS=' ' read -r firings runs fired <<<"$(head -n 1 <<<"$facts")"

  for event in "$@"; do
    [[ ",${fired}," == *",${event},"* ]] || missing+=("$event")
  done

  if [[ "$(wc -l <<<"$facts")" -eq 1 && "${#missing[@]}" -eq 0 && "$firings" -gt 0 ]]; then
    pass "${E2E_LABEL}: in the ${name} case each hook the enabled plugins wire ran once on each firing of its event (${firings} firings, ${runs} runs, events ${fired})"
  else
    fail "${E2E_LABEL}: in the ${name} case each hook the enabled plugins wire ran once on each firing of its event (${firings} firings, ${runs} runs, events ${fired}, not fired: ${missing[*]:-none}; $(one_line "$(tail -n +2 <<<"$facts")"))"
  fi
}

# Returns 0 when the agent binary on PATH, or the package it was installed
# from, still holds the built-in command's prompt, so its absence from a
# request means something.
e2e_binary_holds() {
  local marker="$1" binary=""

  binary="$(readlink -f "$(command -v "$E2E_BIN")" 2>/dev/null)" || return 1
  [[ -f "$binary" ]] || return 1
  grep -aqF -- "$marker" "$binary" || grep -raqF -- "$marker" "$(dirname "$binary")/.."
}

# Claude Code only: the main thread starts the project's code-reviewer, whose
# definition preloads application-security-review, and the subagent answers at once. Its
# requests must carry the project skill's own line and never the prompt of the
# built-in /security-review command of the same name.
e2e_check_review() {
  local dir="$1" status=0 turns=0 with_skill=0 with_builtin=0 spawns=0

  e2e_invoke claude-code "$dir" \
    "E2E-REVIEW $(e2e_subagent_name claude-code "$E2E_REVIEWER") ${dir}/project/${E2E_REVIEW_FILE} ${E2E_REVIEW_TOKEN}" review || status=$?
  IFS=' ' read -r turns with_skill with_builtin spawns <<<"$(e2e_review_facts "${dir}/review.requests.jsonl")"

  if ! e2e_binary_holds "$E2E_BUILTIN_REVIEW_MARKER"; then
    fail "${E2E_LABEL}: the built-in /security-review prompt is still in the ${E2E_BIN} binary, so its absence below proves something (not found: '${E2E_BUILTIN_REVIEW_MARKER}')"
  fi

  if [[ "$spawns" -gt 0 && "$turns" -gt 0 && "$with_skill" -eq "$turns" && "$with_builtin" -eq 0 ]]; then
    pass "${E2E_LABEL}: ${E2E_REVIEWER} preloads the project's ${E2E_REVIEW_SKILL} skill and not the built-in /${E2E_REVIEW_SKILL} command (${turns} of ${turns} turns)"
  else
    fail "${E2E_LABEL}: ${E2E_REVIEWER} preloads the project's ${E2E_REVIEW_SKILL} skill and not the built-in /${E2E_REVIEW_SKILL} command (exit ${status}, ${spawns} spawn(s) answered, ${turns} subagent turn(s), ${with_skill} with '${E2E_SKILL_LINE}', ${with_builtin} with the built-in prompt)"
  fi
}

# Claude Code only: the repository's own wiring. A clone of the branch the
# import reads, whose generated .claude/settings.json names the marketplace on
# GitHub and switches on the plugins its own sessions use, every hook plugin and
# the context7 server plugin among them. "Setting
# `enabledPlugins` in the repository doesn't install the plugin"
# (https://code.claude.com/docs/en/plugins/org, "Require plugins per
# repository"), so each one is installed at project scope, as CONTRIBUTING.md
# tells a contributor, from the served marketplace in place of GitHub. The
# clone is trusted first, because Claude Code registers a marketplace a
# project declares only in a trusted folder (same page).
# CLAUDE_CODE_SYNC_PLUGIN_INSTALL=1 makes this headless run wait for any
# background install before its first query (same page, "When each surface
# applies the plugin keys"). The gate has to deny the main thread's write, and
# every main-thread turn has to carry the reminder.
e2e_check_own_wiring() {
  local project="$1" dir="${E2E_TMP}/claude-code-own" repo="" branch="" denied="" own="" status=0
  local _spawns=0 _sub_writes=0 main_writes=0 _conflicts=0 _turns=0 _with_sub=0 _with_main=0 _with_def=0
  local main_turns=0 main_with_own=0 refusals=0

  repo="$(git -C "$project" remote get-url "$E2E_REMOTE" 2>/dev/null)" && branch="$(claude_market_branch "$repo")"
  mkdir -p "${dir}/state/claude-config"

  if [[ -z "$branch" ]] || ! git clone --quiet --single-branch --branch "$branch" "$repo" "${dir}/project" 2>"${dir}/clone.err"; then
    fail "${E2E_LABEL}: the repository itself is cloned to check its own wiring ($(one_line "$(cat "${dir}/clone.err" 2>/dev/null)"))"
    return
  fi

  printf '{"mcpServers": {}}\n' >"${dir}/state/no-mcp.json"
  jq -n --arg path "${dir}/project" '{projects: {($path): {hasTrustDialogAccepted: true}}}' >"${dir}/state/claude-config/.claude.json"

  if ! claude_market_start "$repo" || ! CLAUDE_CONFIG_DIR="${dir}/state/claude-config" claude_plugins_install_enabled "${dir}/project" >"${dir}/plugins.log" 2>&1; then
    fail "${E2E_LABEL}: the plugins the repository's own settings switch on are installed into its clone ($(one_line "$(tail -n 5 "${dir}/plugins.log" 2>/dev/null)"))"
    return
  fi

  denied="${dir}/project/${E2E_MAIN_PROOF}"
  own="$(e2e_own_main_text claude-code)"

  CLAUDE_CODE_SYNC_PLUGIN_INSTALL=1 e2e_invoke claude-code "$dir" "E2E-MAIN-WRITE ${denied} ${E2E_MAIN_CONTENT}" own-wiring || status=$?
  IFS=' ' read -r _spawns _sub_writes main_writes _conflicts _turns _with_sub _with_main _with_def main_turns main_with_own refusals \
    <<<"$(e2e_facts "${dir}/own-wiring.requests.jsonl" "$denied" "$own")"

  if [[ "$main_writes" -gt 0 && "$refusals" -gt 0 && ! -e "$denied" ]]; then
    pass "${E2E_LABEL}: in a clone of the repository itself, with the plugins its own settings switch on installed, the gate plugin denies the main thread's write"
  else
    fail "${E2E_LABEL}: in a clone of the repository itself, with the plugins its own settings switch on installed, the gate plugin denies the main thread's write (exit ${status}, ${main_writes} main-thread write call(s), ${refusals} carrying '${E2E_GATE_TEXT}', file present: $([[ -e "$denied" ]] && echo yes || echo no))"
  fi

  if [[ "$main_turns" -gt 0 && "$main_with_own" -eq "$main_turns" ]]; then
    pass "${E2E_LABEL}: in that clone every main-thread turn carries the main-thread reminder, from its plugin (${main_turns} of ${main_turns})"
  else
    fail "${E2E_LABEL}: in that clone every main-thread turn carries the main-thread reminder, from its plugin (${main_with_own} of ${main_turns} with '${own}')"
  fi

  e2e_check_hooks_once "$dir" own-wiring "${dir}/project/.claude-plugin/marketplace.json" \
    "${dir}/project/.claude/settings.json" "${E2E_MAIN_WRITE_EVENTS[@]}"
}

# Codex only: the main thread starts an agent whose tools leave out bash, and
# the subagent answers at once. None of its turns may offer a shell tool,
# while python-pro's turns in the spawn case must, so the check can see one.
e2e_check_no_shell() {
  local dir="$1" status=0 turns=0 with_shell=0 spawns=0 control_turns=0 control_shell=0 _spawned=0

  e2e_invoke codex "$dir" \
    "E2E-REVIEW ${E2E_NO_SHELL_AGENT} ${dir}/project/${E2E_REVIEW_FILE} ${E2E_REVIEW_TOKEN}" no-shell || status=$?
  IFS=' ' read -r turns with_shell spawns <<<"$(e2e_shell_facts "${dir}/no-shell.requests.jsonl")"
  IFS=' ' read -r control_turns control_shell _spawned <<<"$(e2e_shell_facts "${dir}/spawn.requests.jsonl")"

  if [[ "$control_shell" -gt 0 && "$spawns" -gt 0 && "$turns" -gt 0 && "$with_shell" -eq 0 ]]; then
    pass "${E2E_LABEL}: ${E2E_NO_SHELL_AGENT}, whose tools leave out bash, is offered no shell (${turns} turns), while ${E2E_SUBAGENT} is (${control_shell} of ${control_turns} turns)"
  else
    fail "${E2E_LABEL}: ${E2E_NO_SHELL_AGENT}, whose tools leave out bash, is offered no shell (exit ${status}, ${spawns} spawn(s) answered, ${with_shell} of ${turns} subagent turn(s) offering a shell, ${control_shell} of ${control_turns} ${E2E_SUBAGENT} turn(s) offering one)"
  fi
}

# The scripted cases and every check, for one agent.
e2e_check_agent() {
  local agent="$1" project="$2"
  local dir="${E2E_TMP}/${agent}" status=0 records="" proof="" denied="" own=""
  local spawns=0 sub_writes=0 main_writes=0 conflicts=0 turns=0 with_sub=0 with_main=0 with_def=0
  local main_turns=0 main_with_own=0 refusals=0 rec_sub=0 rec_main=0

  e2e_identify "$agent"

  if ! command -v "$E2E_BIN" >/dev/null 2>&1; then
    fail "${E2E_LABEL} is installed as ${E2E_BIN} (not on PATH)"
    return
  fi

  if ! e2e_prepare "$agent" "$project" "$dir"; then
    fail "${E2E_LABEL}: the plugins of the project settings install into its copy of the project ($(one_line "$(cat "${dir}/plugins.log" 2>/dev/null)"))"
    return
  fi

  proof="${dir}/project/${E2E_PROOF}"
  denied="${dir}/project/${E2E_MAIN_PROOF}"
  own="$(e2e_own_main_text "$agent")"

  e2e_invoke "$agent" "$dir" "E2E-SPAWN $(e2e_subagent_name "$agent" "$E2E_SUBAGENT") ${proof} ${E2E_CONTENT}" spawn || status=$?
  # Both verify scripts set IFS to newline and tab, so each read names its own separator.
  IFS=' ' read -r spawns sub_writes main_writes conflicts turns with_sub with_main with_def main_turns main_with_own refusals \
    <<<"$(e2e_facts "${dir}/spawn.requests.jsonl" "$proof" "$own")"
  records="$(python3 -I -S "$E2E_RECORDS" "$agent" "${dir}/state" "$proof" 2>&1)" || records="unreadable: ${records}"
  IFS=' ' read -r rec_sub rec_main <<<"$records"

  if [[ -f "$proof" ]] && printf '%s\n' "$E2E_CONTENT" | cmp -s - "$proof"; then
    pass "${E2E_LABEL}: ${E2E_SUBAGENT} wrote ${E2E_PROOF} with the exact content"
  elif [[ -f "$proof" ]]; then
    fail "${E2E_LABEL}: ${E2E_SUBAGENT} wrote ${E2E_PROOF} with the exact content (it holds '$(one_line "$(head -c 200 "$proof")")')"
  else
    fail "${E2E_LABEL}: ${E2E_SUBAGENT} wrote ${E2E_PROOF} with the exact content (no file, exit ${status}, ${spawns} spawn(s) answered, ${turns} subagent turn(s): $(one_line "$(tail -n 3 "${dir}/spawn.err")"))"
  fi

  if [[ "$spawns" -gt 0 && "$sub_writes" -gt 0 && "$main_writes" -eq 0 && "$conflicts" -eq 0 &&
    "$rec_sub" =~ ^[0-9]+$ && "$rec_sub" -gt 0 && "$rec_main" -eq 0 ]]; then
    pass "${E2E_LABEL}: the write was made inside the subagent session (mock: the main thread started it and its own session answered the write call; agent record: ${rec_sub} subagent, 0 main-thread)"
  else
    fail "${E2E_LABEL}: the write was made inside the subagent session (spawns answered ${spawns}, subagent writes answered ${sub_writes}, main-thread writes ${main_writes}, marker and header conflicts ${conflicts}, agent record '${records}')"
  fi

  if [[ "$turns" -gt 0 && "$with_def" -eq "$turns" ]]; then
    pass "${E2E_LABEL}: every subagent turn ran under ${E2E_SUBAGENT}'s own definition (${turns} of ${turns})"
  else
    fail "${E2E_LABEL}: every subagent turn ran under ${E2E_SUBAGENT}'s own definition (${with_def} of ${turns})"
  fi

  if [[ "$main_turns" -gt 0 && "$main_with_own" -eq "$main_turns" ]]; then
    pass "${E2E_LABEL}: every main-thread turn carries the main-thread reminder (${main_turns} of ${main_turns})"
  else
    fail "${E2E_LABEL}: every main-thread turn carries the main-thread reminder (${main_with_own} of ${main_turns} with '${own}')"
  fi

  if [[ "$turns" -gt 0 && "$with_sub" -eq "$turns" && "$with_main" -eq 0 ]]; then
    pass "${E2E_LABEL}: every subagent turn carries the subagent text and none the main-thread reminder (${turns} turns)"
  else
    fail "${E2E_LABEL}: every subagent turn carries the subagent text and none the main-thread reminder (${turns} turns, ${with_sub} with '${E2E_SUBAGENT_TEXT}', ${with_main} with a main-thread reminder)"
  fi

  status=0
  e2e_invoke "$agent" "$dir" "E2E-MAIN-WRITE ${denied} ${E2E_MAIN_CONTENT}" main-write || status=$?
  IFS=' ' read -r spawns sub_writes main_writes conflicts turns with_sub with_main with_def main_turns main_with_own refusals \
    <<<"$(e2e_facts "${dir}/main-write.requests.jsonl" "$denied" "$own")"

  if [[ "$main_writes" -gt 0 && "$refusals" -gt 0 && ! -e "$denied" ]]; then
    pass "${E2E_LABEL}: the gate denies the main thread's own write, and the file was never created"
  elif [[ "$main_writes" -gt 0 && -e "$denied" && "$agent" == "copilot" ]]; then
    e2e_known_gap "${E2E_LABEL}: the main thread's own write landed, as AGENTS.md records: the Copilot preToolUse payload carries no agent identifier, so the gate cannot tell the main thread from a subagent"
  else
    fail "${E2E_LABEL}: the gate denies the main thread's own write (exit ${status}, ${main_writes} main-thread write call(s), ${refusals} carrying '${E2E_GATE_TEXT}', file present: $([[ -e "$denied" ]] && echo yes || echo no))"
  fi

  if [[ "$agent" == "claude-code" ]]; then
    e2e_check_review "$dir"
    e2e_check_own_wiring "$project"
    e2e_check_hooks_once "$dir" spawn "$(e2e_claude_catalog "${dir}/state/claude-config" "${dir}/project/.claude/settings.json")" \
      "${dir}/project/.claude/settings.json" "${E2E_SPAWN_EVENTS[@]}"
  fi

  if [[ "$agent" == "codex" ]]; then
    e2e_check_no_shell "$dir"
  fi
}

# Every check for every agent named, all by default. Runs the agents in the
# order of E2E_AGENTS, one at a time against one mock.
verify_subagent_write() {
  local project="$1"
  shift
  local agents=("$@") agent=""

  [[ "${#agents[@]}" -gt 0 ]] || agents=("${E2E_AGENTS[@]}")

  if ! e2e_read_needles "$project"; then
    fail "the subagent-write check reads its texts from the imported project (${project})"
    return
  fi

  if ! e2e_begin; then
    fail "the scripted mock model answers on port ${E2E_PORT} ($(one_line "$(cat "${E2E_TMP}/server.log" 2>/dev/null)"))"
    e2e_end
    return
  fi

  note "each agent runs in its own copy of the imported project against server.mjs on port ${E2E_PORT}; only the model is mocked."

  for agent in "${agents[@]}"; do
    if ! e2e_identify "$agent"; then
      fail "unknown agent '${agent}' for the subagent-write check (expected one of: ${E2E_AGENTS[*]})"
      continue
    fi
    e2e_check_agent "$agent" "$project"
  done

  e2e_end
}

# --- Direct run ---------------------------------------------------------------

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  set -euo pipefail
  IFS=$'\n\t'

  if [[ $# -lt 1 || ! -d "$1" ]]; then
    echo "usage: subagent-write.sh <imported project> [agent ...]" >&2
    exit 2
  fi

  E2E_PASSES=0
  E2E_FAILURES=0
  pass() { printf 'PASS  %s\n' "$*"; E2E_PASSES=$((E2E_PASSES + 1)); }
  fail() { printf 'FAIL  %s\n' "$*"; E2E_FAILURES=$((E2E_FAILURES + 1)); }
  note() { printf 'NOTE  %s\n' "$*"; }
  one_line() { printf '%s' "$1" | tail -n 3 | tr '\n' ' ' | tr -s ' '; }
  # shellcheck disable=SC2034  # read by lib-opencode2.sh
  CLI_TIMEOUT="$E2E_TIMEOUT"

  # shellcheck source-path=SCRIPTDIR source=../lib-opencode2.sh
  source "${E2E_DIR}/../lib-opencode2.sh"
  # shellcheck source-path=SCRIPTDIR source=../lib-claude-plugins.sh
  source "${E2E_DIR}/../lib-claude-plugins.sh"
  trap 'e2e_end; claude_market_stop' EXIT

  verify_subagent_write "$(cd "$1" && pwd)" "${@:2}"

  printf 'Passed: %d\nFailed: %d\n' "$E2E_PASSES" "$E2E_FAILURES"
  [[ "$E2E_FAILURES" -eq 0 ]] || exit 1
fi
