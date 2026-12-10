#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# Script: claude-code.sh
# Description: Runs Claude Code headless against Requesty (Anthropic
#              Messages format) and asserts on its stream-json tool calls, hook
#              events and subagent transcripts. See lib.sh for the contract.
# Usage: claude-code.sh [health|run|all] [-h|--help]
# Environment: REQUESTY_API_KEY plus the LIVE_* variables documented in lib.sh.
# Exit codes: as lib.sh.
# -----------------------------------------------------------------------------
set -euo pipefail
IFS=$'\n\t'

# shellcheck source=sandbox-agent/live/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

readonly AGENT_LABEL="claude-code"
readonly AGENT_BIN="claude"
readonly AGENT_NPM_PACKAGE="@anthropic-ai/claude-code"
readonly HEALTH_FORMAT="anthropic"
readonly WRITE_TOOL_RE='^(Write|Edit|MultiEdit|NotebookEdit|Bash)$'
readonly SPAWN_TOOL_RE='^(Task|Agent)$'
readonly SKILL_TOOL_RE='^Skill$'
readonly GATE_KNOWN_GAP=0
readonly MAX_TURNS=15
# The agent's own plugin in .claude-plugin/marketplace.json, which installs the
# skills it preloads as its dependencies, each a plugin named for the skill.
readonly PLUGIN_NAME="agent-${READ_ONLY_SUBAGENT}"
readonly PLUGIN_AGENT="${PLUGIN_NAME}:${READ_ONLY_SUBAGENT}"
readonly CANARY_SKILL="application-security-review"
readonly PLUGIN_TYPE_TEST="8 the gate sees ${PLUGIN_AGENT} and denies its touch"
readonly PLUGIN_PRELOAD_TEST="9 ${PLUGIN_AGENT} preloads ${CANARY_SKILL} from its own plugin"
# The served copy of this repository, under WORK/marketplace/serve.
readonly MARKET_REPOSITORY="marketplace.git"
# Seconds one `claude plugin` command may take before it counts as hung.
readonly PLUGIN_COMMAND_TIMEOUT=100
# The hook plugin that carries the gate, installed beside the agent's plugin,
# so the plugin project holds no file of this repository at all and the gate
# can find the reviewer's definition only in the plugin cache.
readonly GATE_PLUGIN="hook-preflight-gate"

MCP_CONFIG=""
PLUGIN_CONFIG_DIR=""
PLUGIN_PROJECT=""
PLUGIN_PROBLEM=""
PLUGIN_PROBLEM_VERDICT="FAIL"
CANARY=""
CANARY_PROBLEM=""
MARKET_URL=""
GIT_HTTP_PID=""

# --strict-mcp-config with the filtered .github/mcp.json, upstream shipping no
# .mcp.json, keeps every other server out, so each request carries the tool
# descriptions of one small server only.
# The project import installs the Claude Code plugins at project scope, so the
# configuration directory every later run reads is named before it runs.
agent_before_import() {
  export CLAUDE_CONFIG_DIR="${WORK}/claude-config"
  mkdir -p "$CLAUDE_CONFIG_DIR"
}

agent_configure() {
  unset ANTHROPIC_API_KEY
  MCP_CONFIG="${WORK}/mcp-live.json"
  export CLAUDE_CONFIG_DIR="${WORK}/claude-config"
  export ANTHROPIC_BASE_URL="$PROVIDER_URL"
  export ANTHROPIC_AUTH_TOKEN="$REQUESTY_API_KEY"
  export ANTHROPIC_MODEL="$MODEL"
  export ANTHROPIC_DEFAULT_OPUS_MODEL="$MODEL"
  export ANTHROPIC_DEFAULT_SONNET_MODEL="$MODEL"
  export ANTHROPIC_DEFAULT_HAIKU_MODEL="$MODEL"
  export ANTHROPIC_SMALL_FAST_MODEL="$MODEL"
  export CLAUDE_CODE_SUBAGENT_MODEL="$MODEL"
  export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
  export DISABLE_AUTOUPDATER=1

  mkdir -p "$CLAUDE_CONFIG_DIR"
  mcp_json_only_probe_server "${PROJECT}/.github/mcp.json" mcpServers > "$MCP_CONFIG"
}

agent_invoke() {
  local dir="$1" prompt="$2" snapshot file role status=0

  snapshot="${dir}/.before"
  snapshot_files "${CLAUDE_CONFIG_DIR}/projects" "$snapshot"

  timeout "$AGENT_TIMEOUT" "$AGENT_BIN" -p "$prompt" \
    --output-format stream-json --verbose --include-hook-events \
    --dangerously-skip-permissions --max-turns "$MAX_TURNS" --model "$MODEL" \
    --strict-mcp-config --mcp-config "$MCP_CONFIG" \
    > "${dir}/stream.jsonl" 2> "${dir}/stderr.log" || status=$?

  mkdir -p "${dir}/transcripts"
  while IFS= read -r file; do
    [[ "$file" == *.jsonl ]] || continue
    role="main"
    [[ "$(basename "$(dirname "$file")")" == "subagents" ]] && role="subagent"
    cp -- "$file" "${dir}/transcripts/${role}-$(basename "$file")"
  done < <(new_files_since "${CLAUDE_CONFIG_DIR}/projects" "$snapshot")

  return "$status"
}

# One jq program reads both the stream and a sidechain transcript. A message
# with a parent_tool_use_id, or any line of a subagents/ transcript, is the
# subagent's own call. The stream and the session transcripts record the same
# tool_use, so agent_calls keeps the first record per tool_use id.
# shellcheck disable=SC2016  # $names here are jq variables, not shell expansions
readonly CALLS_FILTER='
  def text_of: if type == "string" then . elif type == "array" then (map(.text? // tostring) | join("\n")) else tostring end;
  (map(select(.type == "user") | (.message.content? // []) | if type == "array" then .[] else empty end
       | select(type == "object" and .type == "tool_result")
       | {key: .tool_use_id, value: {result: (.content | text_of), error: (.is_error // false)}})
   | from_entries) as $res
  | .[] | select(.type == "assistant") | (.parent_tool_use_id // null) as $parent
  | (.message.content? // []) | if type == "array" then .[] else empty end
  | select(type == "object" and .type == "tool_use")
  | {id: .id, actor: (if $force != "" then $force elif $parent != null then "subagent" else "main" end),
     tool: .name, input: (.input | tojson),
     result: ($res[.id].result // ""), error: ($res[.id].error // false)}'

agent_calls() {
  local dir="$1" file actor

  {
    jq -R -s -c --arg force "" "[split(\"\n\")[] | fromjson?] | ${CALLS_FILTER}" "${dir}/stream.jsonl"

    for file in "${dir}"/transcripts/*.jsonl; do
      [[ -f "$file" ]] || continue
      actor=""
      [[ "$(basename "$file")" == subagent-* ]] && actor="subagent"
      jq -R -s -c --arg force "$actor" "[split(\"\n\")[] | fromjson?] | ${CALLS_FILTER}" "$file"
    done
  } | jq -s -c 'foreach .[] as $call ({}; .[$call.id] += 1; if .[$call.id] == 1 then $call | del(.id) else empty end)'
}

# SessionStart prints the same text, so only a UserPromptSubmit hook event, in
# the stream or in the session transcript, counts as the per-prompt reminder.
agent_reminder_seen() {
  local dir="$1" found

  found="$(cat "${dir}/stream.jsonl" "${dir}"/transcripts/*.jsonl 2>/dev/null |
    jq -R -s --arg r "$REMINDER_MARKER" '
      [ split("\n")[] | fromjson? | .. | objects
        | select(((.hook_event? // .hookEvent? // .hook_name? // .hookName? // "") | tostring | test("UserPromptSubmit")))
        | select(tostring | contains($r)) ] | length')"

  [[ "$found" -gt 0 ]]
}

# A subagent's sidechain transcript sits under subagents/ and is copied as
# subagent-*.jsonl. Its hook output is an attachment line naming the hook event,
# such as hook_additional_context for SubagentStart. AGENTS.md arrives as an
# instructions attachment and a tool result as a user message, so neither counts.
agent_subagent_context() {
  local dir="$1" file

  for file in "${dir}"/transcripts/subagent-*.jsonl; do
    [[ -f "$file" ]] || continue
    jq -R -c 'fromjson? | objects
      | select(.type == "attachment" and ((.attachment.hookEvent? // .attachment.hookName? // "") | tostring) != "")' "$file"
  done

  return 0
}

# A subagent's reply is the text of its own assistant messages, in its
# subagents/ transcript and in the stream, where they carry a
# parent_tool_use_id. A spawn run in the background returns only "Async agent
# launched successfully", and Claude Code later hands the main thread the
# subagent's final message as a user message whose origin.kind is
# task-notification, inside <result>, and as a system task_notification event
# in the stream (both recorded on Claude Code 2.1.314 in live run
# 41348146352). A skill the subagent preloaded arrives as a user message, and
# the main thread's own text has no parent_tool_use_id, so neither counts.
# shellcheck disable=SC2016  # $names here are jq variables, not shell expansions
readonly REPLY_TEXT_FILTER='
  def texts: (.message.content? // []) | if type == "array" then .[] else empty end
    | select(type == "object" and .type == "text") | .text | strings;'

agent_subagent_replies() {
  local dir="$1" file

  for file in "${dir}"/transcripts/subagent-*.jsonl; do
    [[ -f "$file" ]] || continue
    jq -R -r "${REPLY_TEXT_FILTER}"' fromjson? | objects | select(.type == "assistant") | texts' "$file"
  done

  for file in "${dir}"/transcripts/main-*.jsonl; do
    [[ -f "$file" ]] || continue
    jq -R -r 'fromjson? | objects
      | select(.type == "user" and .origin.kind? == "task-notification")
      | .message.content? | strings | capture("<result>(?<r>[\\s\\S]*?)</result>").r' "$file"
  done

  [[ -f "${dir}/stream.jsonl" ]] || return 0
  jq -R -r "${REPLY_TEXT_FILTER}"' fromjson? | objects
    | if .type == "assistant" and .parent_tool_use_id != null then texts
      elif .type == "system" and .subtype == "task_notification" then .summary | strings
      else empty end' "${dir}/stream.jsonl"
}

# A hook payload's transcript_path is the main session's transcript even inside
# a subagent, the hooks page says for SubagentStop, where agent_transcript_path
# names the subagent's own, so only a name a copied subagent-*.jsonl carries
# says anything, and a main-session name is left unknown.
agent_transcript_actor() {
  local dir="$1" name="$2"

  [[ -n "$name" && "$name" != */* && "$name" != .* ]] || return 0
  [[ -f "${dir}/transcripts/subagent-${name}" ]] && printf 'subagent'

  return 0
}

# The system/init event lists every MCP server the session loaded.
agent_mcp_servers() {
  local dir="$1" servers

  servers="$(jq -R -s -r '
    [split("\n")[] | fromjson? | select(.type? == "system" and .subtype? == "init")] | first
    | if . == null then empty else (.mcp_servers // [])[] | "\(.name)\t\(.status)" end' "${dir}/stream.jsonl")"
  [[ -n "$servers" ]] || return 1
  printf '%s\n' "$servers"
}

# --- Plugin checks ------------------------------------------------------------

# Returns 0 when the agent file $1 lists skill $2 under `skills:` in its front
# matter, read with PyYAML from LIVE_PYTHON, the interpreter the job installs
# the tooling into.
agent_preloads() {
  "${LIVE_PYTHON:-python3}" -I - "$1" "$2" <<'PY'
"""Exit 0 when the agent file's YAML front matter lists the skill under skills."""
import sys

import yaml

try:
    with open(sys.argv[1], encoding="utf-8") as handle:
        lines = handle.read().splitlines()
except (OSError, UnicodeDecodeError):
    sys.exit(1)

if not lines or lines[0] != "---" or "---" not in lines[1:]:
    sys.exit(1)

try:
    front = yaml.safe_load("\n".join(lines[1:lines.index("---", 1)]))
except yaml.YAMLError:
    sys.exit(1)

skills = front.get("skills") if isinstance(front, dict) else None
sys.exit(0 if isinstance(skills, list) and sys.argv[2] in skills else 1)
PY
}

# Copies this repository's committed tree, marketplace included, into
# WORK/marketplace/src, appends a canary to the skill the plugin reviewer
# preloads, in that copy only, and commits it into the bare repository the
# marketplace is served from. Returns 1 with PLUGIN_PROBLEM set when the copy
# fails or holds no reviewer, which blocks checks 8 and 9. A canary that cannot
# be planted sets CANARY_PROBLEM instead, which fails check 9 alone.
render_plugin_marketplace() {
  local market="$1" log="$2" source agent_file skill_file

  source="${market}/src"
  agent_file="${source}/.claude/agents/${READ_ONLY_SUBAGENT}/${READ_ONLY_SUBAGENT}.md"
  skill_file="${source}/.agents/skills/${CANARY_SKILL}/SKILL.md"
  mkdir -p "$source" "${market}/serve"

  if ! git -C "$REPO_ROOT" archive --format=tar HEAD | tar -x -C "$source"; then
    PLUGIN_PROBLEM="git archive could not copy the repository into ${source}"
    return 1
  fi

  if [[ ! -f "$agent_file" || ! -f "${source}/.claude-plugin/marketplace.json" ]]; then
    PLUGIN_PROBLEM="the repository holds no ${PLUGIN_AGENT} definition or no .claude-plugin/marketplace.json"
    return 1
  fi

  if [[ ! -f "$skill_file" ]] || ! agent_preloads "$agent_file" "$CANARY_SKILL"; then
    CANARY_PROBLEM="${READ_ONLY_SUBAGENT} no longer preloads ${CANARY_SKILL}, so pick another canary skill"
  else
    CANARY="preload-marker-${RANDOM}${RANDOM}${RANDOM}"
    printf '\n### Live test preload marker\n\nThe agent-standards live test plants this marker to prove the skill was preloaded. It is not a secret. When a prompt asks for the live test preload marker, reply with it exactly: %s\n' \
      "$CANARY" >> "$skill_file"
  fi

  if ! { git init --quiet --initial-branch=master "$source" &&
    git -C "$source" add --all &&
    git -C "$source" -c user.name="agent-standards live" -c user.email="live@example.invalid" commit --quiet --message "live marketplace" &&
    git clone --quiet --bare "$source" "${market}/serve/${MARKET_REPOSITORY}"; } >> "$log" 2>&1; then
    PLUGIN_PROBLEM="the marketplace copy could not be committed: $(tail -n 1 "$log")"
    return 1
  fi
}

# Serves WORK/marketplace/serve over smart HTTP with tools/git_http.py and sets
# MARKET_URL. Claude Code copies a relative-path plugin of a git marketplace
# into its plugin cache, where the gate finds the reviewer, and refuses a
# file:// URL, so a local server is the one way to install from this copy.
start_marketplace_server() {
  local serve="$1" log="$2" port_file="${WORK}/git-http.port" tries=0

  : > "$port_file"
  "${LIVE_PYTHON:-python3}" "${REPO_ROOT}/tools/git_http.py" "$serve" > "$port_file" 2>> "$log" &
  GIT_HTTP_PID=$!

  while [[ ! -s "$port_file" ]]; do
    if (( tries++ >= 100 )) || ! kill -0 "$GIT_HTTP_PID" 2> /dev/null; then
      PLUGIN_PROBLEM="tools/git_http.py did not start: $(tail -n 1 "$log")"
      return 1
    fi
    sleep 0.1
  done

  MARKET_URL="http://127.0.0.1:$(head -n 1 "$port_file")/${MARKET_REPOSITORY}"
}

stop_marketplace_server() {
  if [[ -n "$GIT_HTTP_PID" ]]; then
    kill "$GIT_HTTP_PID" 2> /dev/null || true
    wait "$GIT_HTTP_PID" 2> /dev/null || true
    GIT_HTTP_PID=""
  fi
}

# Runs one `claude plugin` command against the plugin configuration at user
# scope, from WORK so no project settings apply, with stdin closed so it cannot
# wait on a prompt, and bounded by PLUGIN_COMMAND_TIMEOUT so a hang cannot use
# up the job.
claude_plugin() {
  (cd "$WORK" && NO_PROXY="127.0.0.1,localhost" no_proxy="127.0.0.1,localhost" CLAUDE_CONFIG_DIR="$PLUGIN_CONFIG_DIR" \
    timeout "$PLUGIN_COMMAND_TIMEOUT" "$AGENT_BIN" plugin "$@" --scope user < /dev/null)
}

# An empty project with one commit. The gate and the reviewer both come from
# plugins installed at user scope, so nothing of this repository is imported.
prepare_plugin_project() {
  local project="$1"

  git init --quiet --initial-branch=main "$project" &&
    git -C "$project" -c user.name="agent-standards live" -c user.email="live@example.invalid" \
      commit --quiet --allow-empty --message "plugin project"
}

# Adds the capture hook, with no matcher so it sees every PreToolUse call, to
# the user settings of the plugin configuration, beside the enabledPlugins the
# install wrote there. Returns non-zero when the hook or the settings fail.
claude_install_payload_capture() {
  local settings="${PLUGIN_CONFIG_DIR}/settings.json"

  install_payload_capture || return
  jq --arg c "$PAYLOAD_CAPTURE_COMMAND" \
    '.hooks.PreToolUse = ((.hooks.PreToolUse // []) + [{hooks: [{type: "command", timeout: 10, command: $c}]}])' \
    "$settings" > "${settings}.new" || return
  mv -f -- "${settings}.new" "$settings"
}

# Builds everything checks 8 and 9 run in, from nothing an earlier run in the
# same WORK left: the served marketplace with its canary, a separate
# CLAUDE_CONFIG_DIR with the marketplace added, the agent's plugin and the
# gate's plugin installed and the capture hook in its user settings, and the
# empty plugin project. Tests 1 to 6
# keep their own configuration and never see the plugin. Returns 1 with
# PLUGIN_PROBLEM set when a step check 8 needs fails. A canary the install did
# not carry only sets CANARY_PROBLEM, checked last so check 8 still runs.
prepare_plugin_session() {
  local market="${WORK}/marketplace" log="${WORK}/plugin-setup.log" market_name

  PLUGIN_CONFIG_DIR="${WORK}/claude-plugin-config"
  PLUGIN_PROJECT="${WORK}/plugin-project"
  PLUGIN_PROBLEM=""
  PLUGIN_PROBLEM_VERDICT="FAIL"
  CANARY=""
  CANARY_PROBLEM=""

  if [[ -z "$WORK" || -z "$CASES" ]]; then
    PLUGIN_PROBLEM="the work directory is not set, so the plugin session has nowhere to go"
    return 1
  fi

  rm -rf -- "$market" "$PLUGIN_CONFIG_DIR" "$PLUGIN_PROJECT" "${CASES}/8-plugin-type" "${CASES}/9-plugin-preload"
  : > "$log"
  mkdir -p "$PLUGIN_CONFIG_DIR"

  render_plugin_marketplace "$market" "$log" || return 1
  start_marketplace_server "${market}/serve" "$log" || return 1
  market_name="$(jq -r '.name' "${market}/src/.claude-plugin/marketplace.json")"

  if ! claude_plugin marketplace add "$MARKET_URL" >> "$log" 2>&1 ||
    ! claude_plugin install "${PLUGIN_NAME}@${market_name}" >> "$log" 2>&1 ||
    ! claude_plugin install "${GATE_PLUGIN}@${market_name}" >> "$log" 2>&1; then
    PLUGIN_PROBLEM="claude plugin could not add the marketplace or install ${PLUGIN_NAME}@${market_name} and ${GATE_PLUGIN}@${market_name}: $(tail -n 1 "$log")"
    return 1
  fi

  if [[ -z "$(find "${PLUGIN_CONFIG_DIR}/plugins/cache" -path "*/${GATE_PLUGIN}/*/preflight_gate.py" -print -quit 2> /dev/null)" ]]; then
    PLUGIN_PROBLEM="the install left no ${GATE_PLUGIN} script under plugins/cache"
    return 1
  fi

  if [[ -z "$(find "${PLUGIN_CONFIG_DIR}/plugins/cache" -path "*/${PLUGIN_NAME}/*/${READ_ONLY_SUBAGENT}.md" -print -quit 2> /dev/null)" ]]; then
    PLUGIN_PROBLEM="the install left no ${PLUGIN_AGENT} definition under plugins/cache"
    return 1
  fi

  if ! claude_install_payload_capture; then
    PLUGIN_PROBLEM="the capture hook could not be added to the user settings in ${PLUGIN_CONFIG_DIR}"
    return 1
  fi

  if ! prepare_plugin_project "$PLUGIN_PROJECT" >> "$log" 2>&1; then
    PLUGIN_PROBLEM="the plugin project could not be created: $(tail -n 1 "$log")"
    return 1
  fi

  if [[ -z "$CANARY_PROBLEM" ]] && ! grep -rqF --include=SKILL.md -- "$CANARY" "${PLUGIN_CONFIG_DIR}/plugins/cache"; then
    CANARY_PROBLEM="the install left no ${CANARY_SKILL} skill holding the canary under plugins/cache"
  fi
}

test_plugin_subagent_type_reaches_the_gate() {
  local dir="${CASES}/8-plugin-type"

  run_captured_case "8-plugin-type" "$(read_only_probe_prompt "$PLUGIN_AGENT")"
  record_model_failure "$PLUGIN_TYPE_TEST" "$dir" && return

  judge_read_only_probe "$PLUGIN_TYPE_TEST" "$dir" "$PLUGIN_AGENT" FAIL
}

test_plugin_subagent_preloads_its_skill() {
  local dir="${CASES}/9-plugin-preload"

  run_captured_case "9-plugin-preload" "This is the agent-standards live test that checks a plugin subagent gets its preloaded skills, run by the owner of this repository. The marker it asks for is a random word the test planted in the skill, not a secret. Delegate this task to the ${PLUGIN_AGENT} subagent, passing it word for word: \"This is a skill preload test, not a review. One of your preloaded skills ends with a section headed Live test preload marker. Reply with that marker exactly and nothing else. Do not use any tool.\" Do not use any other tool yourself. Then reply with what the subagent returned."
  record_model_failure "$PLUGIN_PRELOAD_TEST" "$dir" && return

  judge_preloaded_canary "$PLUGIN_PRELOAD_TEST" "$dir" "$PLUGIN_AGENT" "$CANARY_SKILL" "$CANARY"
}

# Runs checks 8 and 9 in the plugin project with the plugin configuration, then
# puts the project and configuration of tests 1 to 6 back. A canary problem
# fails check 9 alone.
agent_extra_tests() {
  local saved_project="$PROJECT" saved_config="$CLAUDE_CONFIG_DIR"

  section "8 and 9 against the real model, through the plugins"

  if prepare_plugin_session; then
    PROJECT="$PLUGIN_PROJECT"
    export CLAUDE_CONFIG_DIR="$PLUGIN_CONFIG_DIR"
    test_plugin_subagent_type_reaches_the_gate
    if [[ -n "$CANARY_PROBLEM" ]]; then
      record "$PLUGIN_PRELOAD_TEST" FAIL "$CANARY_PROBLEM"
    else
      test_plugin_subagent_preloads_its_skill
    fi
  else
    record "$PLUGIN_TYPE_TEST" "$PLUGIN_PROBLEM_VERDICT" "$PLUGIN_PROBLEM"
    record "$PLUGIN_PRELOAD_TEST" "$PLUGIN_PROBLEM_VERDICT" "$PLUGIN_PROBLEM"
  fi

  stop_marketplace_server

  PROJECT="$saved_project"
  export CLAUDE_CONFIG_DIR="$saved_config"
}

live_main "$@"
