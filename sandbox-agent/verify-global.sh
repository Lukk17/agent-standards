#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# Script: verify-global.sh
# Description: Asserts that every supported agent discovers the shared skills,
#              its own subagent tree, its preflight wiring and its MCP servers
#              from the container's home directory, judged from a bare working
#              directory that holds none of the per-project files, and that the
#              preflight gate really denies from there. Claude Code is held
#              to the plugins its user settings switch on, with no skill link,
#              subagent copy or hook of the install in its own directory.
#              Global counterpart of verify-project.sh; the assertions are
#              those of the global specs 6 to 9 under e2e/testing.
# Usage: verify-global.sh [--scoped AGENT]
# Options:
#   --scoped AGENT  Install for that agent alone and assert that only its own
#                   paths were written. Agents: claude, codex, opencode, kilo,
#                   copilot.
# Environment:
#   AGENT_STANDARDS_REPO Mounted upstream repository. Default /repo.
#   SANDBOX_BARE         Bare working directory. Default /work/bare.
#   SANDBOX_CLI_TIMEOUT  Seconds allowed per agent CLI call. Default 300.
# Exit codes:
#   0  Every assertion passed.
#   1  At least one assertion failed.
#   2  Bad arguments.
# -----------------------------------------------------------------------------
set -euo pipefail
IFS=$'\n\t'

readonly REPO="${AGENT_STANDARDS_REPO:-/repo}"
readonly BARE="${SANDBOX_BARE:-/work/bare}"
readonly SETUP="/sandbox/setup-global.sh"
readonly CLI_TIMEOUT="${SANDBOX_CLI_TIMEOUT:-300}"
readonly GATE="${HOME}/.config/agents/hooks/preflight-gate/preflight_gate.py"
readonly PROBE_NAME="e2e-no-skills-probe"
readonly PROBE_AGENT="${HOME}/.claude/agents/${PROBE_NAME}.md"
readonly FIXTURES="${REPO}/e2e/fixtures"
readonly PAYLOADS="${FIXTURES}/gate-payloads"
readonly GLOBAL_FIXTURES="${FIXTURES}/global"
readonly GUIDE="${REPO}/docs/GLOBAL_SETUP.md"
readonly SHARED_PLUGIN="${HOME}/.config/agents/plugin"
readonly CLAUDE_HOME="${CLAUDE_CONFIG_DIR:-${HOME}/.claude}"
readonly CLAUDE_MARKET="agent-standards"
readonly CLAUDE_CATALOG="${CLAUDE_HOME}/plugins/marketplaces/${CLAUDE_MARKET}/.claude-plugin/marketplace.json"
readonly CLAUDE_CACHE="${CLAUDE_HOME}/plugins/cache/${CLAUDE_MARKET}"
readonly PLUGIN_REVIEWER="agent-code-reviewer:code-reviewer"

# The guide sets these for the user account in its step 4. The sandbox sets them
# for this script and the installer it starts, which is the same environment an
# agent started from a desktop session would inherit.
export CODEX_HOME="${HOME}/.config/codex"
export COPILOT_HOME="${HOME}/.config/copilot"
export COPILOT_SKILLS_DIRS="${HOME}/.config/agents/skills"
export COPILOT_CUSTOM_INSTRUCTIONS_DIRS="${HOME}/.config/agents"
readonly OWN_SKILL="e2e-own-skill"

# The per-project files whose presence in the working directory would make every
# other assertion in this script unattributable to the home layer.
readonly PROJECT_MARKERS=(
  ".agents"
  ".claude"
  ".codex"
  ".github"
  ".kilo"
  ".opencode"
  ".vscode"
  ".mcp.json"
  "opencode.json"
  "AGENTS.md"
)

# Every directory the install writes to, cleared before a run so the script is
# re-runnable in a container that has already run it once. ~/.claude.json is on
# the list because `claude mcp add` writes user-scope servers there.
readonly INSTALL_PATHS=(
  "${HOME}/.config/agents"
  "${HOME}/.claude"
  "${HOME}/.claude.json"
  "${HOME}/.config/codex"
  "${HOME}/.config/opencode"
  "${HOME}/.config/kilo"
  "${HOME}/.config/copilot"
)

# Paths each agent owns, used by --scoped to assert that installing for one
# agent writes that agent's paths and none of the other four's.
# ~/.config/agents/AGENTS.md is on none of these lists: it is the one instruction
# file every agent reads, so step 3 of the guide writes it whichever agent is named.
readonly CLAUDE_PATHS=(".claude/CLAUDE.md" ".claude/settings.json" ".claude/plugins/installed_plugins.json")
readonly CODEX_PATHS=(".config/codex/agents" ".config/codex/AGENTS.md" ".config/codex/skills" ".config/codex/hooks.json")
readonly OPENCODE_PATHS=(".config/opencode/agents" ".config/opencode/AGENTS.md" ".config/opencode/opencode.json")
readonly KILO_PATHS=(".config/kilo/agents" ".config/kilo/AGENTS.md" ".config/kilo/kilo.jsonc")
readonly COPILOT_PATHS=(".config/copilot/agents" ".config/copilot/hooks")

# The temporary directory every installer run clones into. The guide leaves no
# copy of the repository behind, so it has to be empty after every run.
CLONE_TMP="$(mktemp -d -t sandbox-clone-XXXXXXXX)"
readonly CLONE_TMP

# The synthetic upstream the update spec releases from: a clone of the commit
# under test with further commits of its own, so the mounted repository is
# never written to.
UPSTREAM_TMP="$(mktemp -d -t sandbox-upstream-XXXXXXXX)"
readonly UPSTREAM_TMP
readonly UPSTREAM="${UPSTREAM_TMP}/agent-standards"

# Every agent CLI is captured into this file rather than into a pipe. OpenCode
# exits without draining a large stdout when stdout is a pipe, which silently
# truncates the listing mid-line while still exiting 0. See README.md.
CLI_OUTPUT="$(mktemp -t sandbox-cli-XXXXXXXX)"
readonly CLI_OUTPUT

# Every capture is also appended here, so a single assertion can be made over a
# group of listings. It is emptied at the start of each group that needs one.
CLI_ARCHIVE="$(mktemp -t sandbox-archive-XXXXXXXX)"
readonly CLI_ARCHIVE

# shellcheck source=lib-opencode2.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib-opencode2.sh"
# shellcheck source=lib-claude-plugins.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib-claude-plugins.sh"

PASSES=0
FAILURES=0
SCOPED=""

SKILL_FILE_COUNT=0
SKILLS=()
SUBAGENTS=()
CLAUDE_PLUGINS=()
CLAUDE_WIRING=""
CLAUDE_GATE=""

FIRST_INSTALL_STATUS=0
SECOND_INSTALL_STATUS=0
UPDATE_STATUS=0

cleanup() {
  local exit_code=$?

  rm -f "$CLI_OUTPUT" "$CLI_ARCHIVE" "$CLAUDE_WIRING"
  rm -rf "$CLONE_TMP" "$UPSTREAM_TMP"
  opencode2_end
  claude_market_stop

  exit "$exit_code"
}
trap cleanup EXIT

pass() { printf 'PASS  %s\n' "$*"; PASSES=$((PASSES + 1)); }
fail() { printf 'FAIL  %s\n' "$*"; FAILURES=$((FAILURES + 1)); }
note() { printf 'NOTE  %s\n' "$*"; }

section() {
  printf '\n--------------------------------------------------------------\n'
  printf ' %s\n' "$*"
  printf -- '--------------------------------------------------------------\n'
}

# Joins its arguments with ", " so a failure fits on one reported line.
join_commas() {
  local joined=""

  joined="$(printf '%s, ' "$@")"

  printf '%s' "${joined%, }"
}

# Collapses multi-line command output into the last few lines on one line.
one_line() {
  printf '%s' "$1" | tail -n 3 | tr '\n' ' ' | tr -s ' '
}

# Collapses the tail of the captured CLI output onto one line.
one_line_capture() {
  one_line "$(tail -n 3 "$CLI_OUTPUT")"
}

# --- Argument parsing --------------------------------------------------------

usage() {
  sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -h|--help)
        usage
        exit 0
        ;;
      --scoped)
        [[ $# -ge 2 ]] || { printf 'FAIL  --scoped needs an agent name\n'; exit 2; }
        SCOPED="$2"
        shift 2
        ;;
      --scoped=*)
        SCOPED="${1#*=}"
        shift
        ;;
      *)
        printf 'FAIL  unknown argument: %s\n' "$1"
        exit 2
        ;;
    esac
  done

  case "${SCOPED:-none}" in
    none|claude|codex|opencode|kilo|copilot) ;;
    *)
      printf 'FAIL  unknown agent for --scoped: %s\n' "$SCOPED"
      exit 2
      ;;
  esac
}

# --- Assertion helpers -------------------------------------------------------
#
# Every path argument is relative to the container's home directory, which is
# what the global install writes into. Nothing here is ever piped to, because a
# pipe would run the counters in a subshell and discard both the pass and the
# failure.

assert_file() {
  local label="$1" path="$2"

  if [[ -f "${HOME}/${path}" ]]; then
    pass "${label} (~/${path})"
  else
    fail "${label} (~/${path} is missing)"
  fi
}

assert_file_not_empty() {
  local label="$1" path="$2"

  if [[ -s "${HOME}/${path}" ]]; then
    pass "${label} (~/${path})"
  else
    fail "${label} (~/${path} is missing or empty)"
  fi
}

assert_absent() {
  local label="$1" path="$2"

  if [[ -e "${HOME}/${path}" ]]; then
    fail "${label} (~/${path} should not be here)"
  else
    pass "${label} (~/${path} was not written)"
  fi
}

assert_present() {
  local label="$1" path="$2"

  if [[ -e "${HOME}/${path}" ]]; then
    pass "${label} (~/${path})"
  else
    fail "${label} (~/${path} is missing)"
  fi
}

# Passes when the path is a directory and not a link to one.
assert_real_directory() {
  local label="$1" path="$2"

  if [[ -d "${HOME}/${path}" && ! -L "${HOME}/${path}" ]]; then
    pass "${label}"
  else
    fail "${label} (~/${path} is missing or a link)"
  fi
}

# Passes when the path is a regular file and not a link to one.
assert_real_file() {
  local label="$1" path="$2"

  if [[ -f "${HOME}/${path}" && ! -L "${HOME}/${path}" ]]; then
    pass "${label}"
  else
    fail "${label} (~/${path} is missing or a link)"
  fi
}

# Passes when the path is a symlink whose target is exactly the given absolute
# path and resolves to something, which is how the guide makes every link.
assert_link_to() {
  local label="$1" path="$2" target="$3"
  local current=""

  if [[ ! -L "${HOME}/${path}" ]]; then
    fail "${label} (~/${path} is not a symlink)"
    return
  fi

  current="$(readlink "${HOME}/${path}")"

  if [[ "$current" == "$target" && -e "${HOME}/${path}" ]]; then
    pass "${label} (~/${path} points at ${target})"
  else
    fail "${label} (~/${path} points at '${current}', expected ${target} and a target that exists)"
  fi
}

# Passes when the file holds exactly the commit the repository is at, the
# mounted one unless a third argument names another.
assert_matches_head() {
  local label="$1" path="$2" repo="${3:-$REPO}"
  local head="" recorded=""

  head="$(git -C "$repo" rev-parse HEAD 2>/dev/null || echo "no HEAD")"
  recorded="$(cat "${HOME}/${path}" 2>/dev/null || echo "missing")"

  if [[ "$recorded" == "$head" ]]; then
    pass "${label} (${head})"
  else
    fail "${label} (~/${path} holds '${recorded}', HEAD is ${head})"
  fi
}

# Passes when the installed file is byte for byte the committed upstream file,
# in the mounted repository unless a fourth argument names another.
assert_matches_upstream() {
  local label="$1" path="$2" upstream="$3" repo="${4:-$REPO}"

  if git -C "$repo" show "HEAD:${upstream}" 2>/dev/null | cmp -s - "${HOME}/${path}"; then
    pass "${label} (~/${path} equals ${upstream} at HEAD)"
  else
    fail "${label} (~/${path} differs from ${upstream} at HEAD)"
  fi
}

# Passes when the installed file is not byte for byte the committed upstream
# file, so a test can tell two templates apart. A file missing at HEAD fails.
assert_differs_from_upstream() {
  local label="$1" path="$2" upstream="$3" repo="${4:-$REPO}"
  local committed=""

  if ! committed="$(git -C "$repo" show "HEAD:${upstream}" 2>/dev/null)"; then
    fail "${label} (${upstream} is not in HEAD)"
  elif cmp -s - "${HOME}/${path}" <<<"$committed"; then
    fail "${label} (~/${path} equals ${upstream} at HEAD)"
  else
    pass "${label} (~/${path} differs from ${upstream} at HEAD)"
  fi
}

# Passes when the installed JSON file equals the guide's block for it, with the
# guide's placeholder home directory read as the container's own. The block is
# the first json fence in docs/GLOBAL_SETUP.md that holds every marker.
assert_matches_guide() {
  local label="$1" path="$2"
  shift 2
  local result=""

  result="$(python3 - "$GUIDE" "${HOME}/${path}" "$HOME" "$@" <<'PY' 2>&1 || true
import json, re, sys

guide, installed, home, *markers = sys.argv[1:]
blocks = re.findall(r"^```json\n(.*?)^```$", open(guide, encoding="utf-8").read(), re.MULTILINE | re.DOTALL)
matching = [block for block in blocks if all(marker in block for marker in markers)]
if not matching:
    print("no json block in the guide holds " + ", ".join(markers))
    sys.exit(0)
expected = json.loads(matching[0].replace("/home/you/", home + "/"))
actual = json.load(open(installed, encoding="utf-8"))
print("same" if expected == actual else "differs")
PY
)"

  if [[ "$result" == "same" ]]; then
    pass "${label}"
  else
    fail "${label} ($(one_line "$result"))"
  fi
}

# Passes when the installer left nothing in the temporary directory it cloned
# into, so no copy of the repository outlives the run.
assert_clone_removed() {
  local label="$1"
  local leftovers=""

  leftovers="$(find "$CLONE_TMP" -mindepth 1 -maxdepth 1 -printf '%f ' 2>/dev/null)"

  if [[ -z "$leftovers" ]]; then
    pass "${label} (${CLONE_TMP} is empty)"
  else
    fail "${label} (${CLONE_TMP} still holds: ${leftovers})"
  fi
}

assert_glob_count() {
  local label="$1" pattern="$2" expected="$3"
  local matches=()

  shopt -s nullglob
  # shellcheck disable=SC2206
  matches=( ${HOME}/${pattern} )
  shopt -u nullglob

  if [[ "${#matches[@]}" -eq "$expected" ]]; then
    pass "${label} (${#matches[@]} of ${expected})"
  else
    fail "${label} (found ${#matches[@]}, expected ${expected})"
  fi
}

assert_json() {
  local label="$1" path="$2" filter="$3"
  local result=""

  if [[ ! -f "${HOME}/${path}" ]]; then
    fail "${label} (~/${path} is missing)"
    return
  fi

  result="$(jq -r "$filter" "${HOME}/${path}" 2>/dev/null || echo "error")"

  if [[ "$result" == "true" ]]; then
    pass "${label}"
  else
    fail "${label} (the check over ~/${path} returned '${result}')"
  fi
}

# Passes when the file exists and does not carry the needle.
assert_file_lacks() {
  local label="$1" path="$2" needle="$3"

  if [[ ! -f "${HOME}/${path}" ]]; then
    fail "${label} (~/${path} is missing)"
    return
  fi

  if grep -qF -- "$needle" "${HOME}/${path}"; then
    fail "${label} (~/${path} still carries '${needle}')"
  else
    pass "${label}"
  fi
}

# Passes when the file holds the exact line.
assert_file_has_line() {
  local label="$1" path="$2" line="$3"

  if grep -qxF -- "$line" "${HOME}/${path}" 2>/dev/null; then
    pass "${label}"
  else
    fail "${label} (~/${path} holds no line '${line}')"
  fi
}

# Passes when the working directory holds none of the per-project files. Every
# other assertion in this script depends on it, so it is asserted first and
# again before each group that reads an agent's own answer.
assert_bare_working_directory() {
  local label="$1"
  local offenders=() marker=""

  for marker in "${PROJECT_MARKERS[@]}"; do
    if [[ -e "${BARE}/${marker}" ]]; then
      offenders+=("$marker")
    fi
  done

  if [[ "${#offenders[@]}" -eq 0 ]]; then
    pass "${label} (${BARE} holds none of them)"
  else
    fail "${label} (${BARE} holds: $(join_commas "${offenders[@]}"))"
  fi
}

assert_status() {
  local label="$1" actual="$2" expected="$3"

  if [[ "$actual" -eq "$expected" ]]; then
    pass "${label} (exit ${actual})"
  else
    fail "${label} (exit ${actual}, expected ${expected})"
  fi
}

# --- Agent CLI helpers -------------------------------------------------------

archive_reset() {
  : >"$CLI_ARCHIVE"
}

# Runs an agent CLI from the bare working directory with stdout and stderr
# captured into CLI_OUTPUT, then appends that capture to CLI_ARCHIVE. Returns
# the exit status the CLI reported.
capture_cli() {
  local status=0

  (cd "$BARE" && timeout "$CLI_TIMEOUT" "$@" </dev/null >"$CLI_OUTPUT" 2>&1) || status=$?

  cat "$CLI_OUTPUT" >>"$CLI_ARCHIVE"

  return "$status"
}

# Runs an agent CLI from the bare working directory and passes when every needle
# appears in its output. Needles arrive on stdin, one per line, so the call must
# be redirected rather than piped, because a pipe would run the counters in a
# subshell and drop both the pass and the failure.
assert_cli_lists() {
  local label="$1"
  shift
  local needles=()
  local status=0 missing=() needle=""

  mapfile -t needles < <(cat)

  capture_cli "$@" || status=$?

  if [[ "$status" -ne 0 ]]; then
    fail "${label} (${1} exited ${status}: $(one_line_capture))"
    return
  fi

  for needle in "${needles[@]}"; do
    if ! grep -qF -- "$needle" "$CLI_OUTPUT"; then
      missing+=("$needle")
    fi
  done

  if [[ "${#missing[@]}" -eq 0 ]]; then
    pass "${label} (${#needles[@]} of ${#needles[@]} listed by ${1})"
  else
    fail "${label} (${1} did not list: $(join_commas "${missing[@]}"))"
  fi
}

# Passes when the CLI runs and its output does not contain the needle.
assert_cli_lacks() {
  local label="$1" needle="$2"
  shift 2
  local status=0

  capture_cli "$@" || status=$?

  if [[ "$status" -ne 0 ]]; then
    fail "${label} (${1} exited ${status}: $(one_line_capture))"
    return
  fi

  if grep -qF -- "$needle" "$CLI_OUTPUT"; then
    fail "${label} (${1} reported: $(one_line "$(grep -m1 -A2 -F -- "$needle" "$CLI_OUTPUT")"))"
  else
    pass "${label}"
  fi
}

# Same as assert_cli_lacks for a case-insensitive extended regular expression,
# which is how a load or parse failure has to be matched because the wording
# differs between the two halves of the phrase.
assert_cli_lacks_matching() {
  local label="$1" pattern="$2"
  shift 2
  local status=0

  capture_cli "$@" || status=$?

  if [[ "$status" -ne 0 ]]; then
    fail "${label} (${1} exited ${status}: $(one_line_capture))"
    return
  fi

  if grep -qiE -- "$pattern" "$CLI_OUTPUT"; then
    fail "${label} (${1} reported: $(one_line "$(grep -m1 -iE -- "$pattern" "$CLI_OUTPUT")"))"
  else
    pass "${label}"
  fi
}

# Passes when none of the captures collected since the last archive_reset
# carries the needle.
assert_archive_lacks() {
  local label="$1" needle="$2"

  if grep -qF -- "$needle" "$CLI_ARCHIVE"; then
    fail "${label} (a listing named '${needle}')"
  else
    pass "${label}"
  fi
}

# --- Install -----------------------------------------------------------------

reset_global() {
  local path

  for path in "${INSTALL_PATHS[@]}"; do
    rm -rf "$path"
  done

  rm -rf "$BARE"
  mkdir -p "$BARE"
}

install_global() {
  section "Global install"

  note "the installer clones ${REPO} into ${CLONE_TMP} and writes into ${HOME}."

  TMPDIR="$CLONE_TMP" "$SETUP" "$@" || FIRST_INSTALL_STATUS=$?

  if [[ $# -eq 0 ]]; then
    TMPDIR="$CLONE_TMP" "$SETUP" || SECOND_INSTALL_STATUS=$?
  fi
}

# --- Spec 6, install shape ---------------------------------------------------

collect_canonical() {
  mapfile -t SUBAGENTS < <(find "${REPO}/.agents/agents" -maxdepth 1 -name '*.md' -printf '%f\n' | sed 's/\.md$//' | sort)
  mapfile -t SKILLS < <(find "${REPO}/.agents/skills" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' | sort)
  SKILL_FILE_COUNT="$(find "${REPO}/.agents/skills" -mindepth 2 -maxdepth 2 -name SKILL.md | wc -l)"
}

verify_install_shape() {
  section "Install shape, home directory"

  assert_status "the first install exited 0" "$FIRST_INSTALL_STATUS" 0
  assert_status "the second install exited 0, so running a section again is safe" "$SECOND_INSTALL_STATUS" 0

  assert_bare_working_directory "the working directory holds none of the per-project files"

  assert_clone_removed "no temporary clone of the repository outlived the install"
  assert_absent "no permanent copy of the repository sits in the home directory" ".agent-standards"
  assert_matches_head "the shared folder records the commit under test as the one it was installed from" \
    ".config/agents/.upstream-commit"
  assert_absent "nothing was written to the layout before ~/.config/agents" ".agents"

  assert_glob_count "the shared skills tree holds every canonical skill" \
    ".config/agents/skills/*/SKILL.md" "$SKILL_FILE_COUNT"
  assert_absent "Claude Code got no skills folder, because its skills are plugins" ".claude/skills"
  assert_real_directory "Codex's skills location is a real directory, so its .system skills stay its own" ".config/codex/skills"
  assert_glob_count "every skill is reachable through a per-skill link there" \
    ".config/codex/skills/*/SKILL.md" "$SKILL_FILE_COUNT"
  assert_link_to "one of those links points into the shared skills" ".config/codex/skills/${SKILLS[0]}" \
    "../../agents/skills/${SKILLS[0]}"
  assert_file "the gate script landed in the shared tree" ".config/agents/hooks/preflight-gate/preflight_gate.py"
  assert_file "the rules file the gate script imports landed beside it" ".config/agents/hooks/preflight-gate/gate_rules.py"
  assert_file "the reply formatting check landed beside it" ".config/agents/hooks/no-ai-markers-check/no_ai_markers_check.py"
  assert_file "the task list hook landed beside it" ".config/agents/hooks/task-list-sync/task_list_sync.py"
  assert_file "the skill link hook landed, which the install and the updater run for Codex" ".config/agents/hooks/claude/sync-skill-links/sync_skill_links.py"
  assert_file "the markdown lint hook landed too, deliberately unwired" ".config/agents/hooks/markdown-lint-check/markdown_lint_check.py"
  assert_matches_upstream "the reply rules landed beside the hooks" ".config/agents/instructions/reply-rules.md" \
    ".agents/instructions/reply-rules.md"
  assert_matches_upstream "the POSIX updater landed in the shared folder" ".config/agents/bin/update-global.sh" \
    "global/bin/update-global.sh"
  assert_matches_upstream "the PowerShell updater landed beside it" ".config/agents/bin/update-global.ps1" \
    "global/bin/update-global.ps1"

  assert_absent "Claude Code got no subagent copy, because its subagents are plugins" ".claude/agents"
  assert_glob_count "Codex has every subagent in TOML" \
    ".config/codex/agents/*.toml" "${#SUBAGENTS[@]}"
  assert_glob_count "the shared OpenCode-format tree holds every subagent" \
    ".config/agents/agents/*.md" "${#SUBAGENTS[@]}"
  assert_link_to "OpenCode reads its subagents through a link to the shared tree" \
    ".config/opencode/agents" "../agents/agents"
  assert_glob_count "OpenCode reaches every subagent through that link" \
    ".config/opencode/agents/*.md" "${#SUBAGENTS[@]}"
  assert_link_to "Kilo Code reads its subagents through a link to the same shared tree" \
    ".config/kilo/agents" "../agents/agents"
  assert_glob_count "Kilo Code reaches every subagent through that link" \
    ".config/kilo/agents/*.md" "${#SUBAGENTS[@]}"
  assert_glob_count "GitHub Copilot has every subagent as *.agent.md" \
    ".config/copilot/agents/*.agent.md" "${#SUBAGENTS[@]}"

  assert_absent "the second install nested no tree inside the shared one" ".config/agents/agents/agents"
  assert_absent "the second install nested no tree inside the shared skills" ".config/agents/skills/skills"

  assert_file_not_empty "there is one instruction file, ~/.config/agents/AGENTS.md" ".config/agents/AGENTS.md"
  assert_matches_upstream "it started from the global template, because none existed" ".config/agents/AGENTS.md" "global/AGENTS.md.example"
  assert_differs_from_upstream "and not from the per-project template" ".config/agents/AGENTS.md" "AGENTS.md.example"
  assert_real_file "Claude Code's CLAUDE.md is a real file, which a Cowork session still reads" ".claude/CLAUDE.md"
  assert_file_lacks "and it holds only the import of the shared file" ".claude/CLAUDE.md" "PREFLIGHT"
  assert_file_has_line "that import is the one thing Claude Code reads from the shared folder" ".claude/CLAUDE.md" \
    "@~/.config/agents/AGENTS.md"
  assert_link_to "Codex points at it with a link" ".config/codex/AGENTS.md" "../agents/AGENTS.md"
  assert_link_to "OpenCode points at it with a link, because 2.x reads no ~/.claude/CLAUDE.md" \
    ".config/opencode/AGENTS.md" "../agents/AGENTS.md"
  assert_link_to "Kilo Code points at it with a link" ".config/kilo/AGENTS.md" "../agents/AGENTS.md"
  assert_absent "Copilot needs no link, COPILOT_CUSTOM_INSTRUCTIONS_DIRS names the shared folder" \
    ".config/copilot/copilot-instructions.md"
  assert_json "Kilo Code names the shared skills in skills.paths" ".config/kilo/kilo.jsonc" \
    '.skills.paths == ["~/.config/agents/skills"]'
  assert_json "Kilo Code carries no instructions key" ".config/kilo/kilo.jsonc" 'has("instructions") | not'
  assert_json "Kilo Code names the shared plugin directory by absolute file URL" ".config/kilo/kilo.jsonc" \
    ".plugin == [\"file://${SHARED_PLUGIN}\"]"
  assert_json "OpenCode names the shared plugin directory by absolute path" ".config/opencode/opencode.json" \
    ".plugin == [\"${SHARED_PLUGIN}\"]"
  assert_json "OpenCode names the shared skills in skills.paths" ".config/opencode/opencode.json" \
    ".skills.paths == [\"${HOME}/.config/agents/skills\"]"
  assert_matches_upstream "the shared plugin is the committed runner" ".config/agents/plugin/hooks.js" ".agents/plugin/hooks.js"
  assert_matches_upstream "the plugin directory entry is the committed index" ".config/agents/plugin/index.js" ".agents/plugin/index.js"
  assert_absent "OpenCode holds no copy of the plugin, which would load the runner twice" ".config/opencode/plugins"
  assert_absent "Kilo Code holds no copy of the plugin, which would load the runner twice" ".config/kilo/plugin"

  assert_matches_guide "Codex's user hooks are the guide's block, with the home directory filled in" \
    ".config/codex/hooks.json" '"commandWindows"' '"SubagentStart"'
  assert_matches_guide "Copilot's user hooks are the guide's block, with the home directory filled in" \
    ".config/copilot/hooks/preflight.json" '"subagentStart"' '"userPromptTransformed"'

  assert_json "Codex's user hooks call the gate by absolute path" ".config/codex/hooks.json" \
    '[.hooks.PreToolUse[].hooks[].command] | any(contains("/.config/agents/hooks/preflight-gate/preflight_gate.py --format codex"))'
  assert_json "Codex's user hooks scope the gate to the tools that can write" ".config/codex/hooks.json" \
    '[.hooks.PreToolUse[].matcher] | any(type == "string" and test("Bash") and test("apply_patch"))'
  assert_json "Codex's user hooks force a zero exit on the POSIX gate call, so a missing gate script allows rather than denies" ".config/codex/hooks.json" \
    '[.hooks.PreToolUse[].hooks[] | .command] | length > 0 and all(endswith("|| exit 0"))'
  assert_json "Codex's user hooks force a zero exit on every Windows command with a trailing ; exit 0, the PowerShell form" ".config/codex/hooks.json" \
    '[.hooks[][].hooks[] | (.commandWindows // empty)] | length > 0 and all(endswith("; exit 0"))'
  assert_json "Codex's user hooks tell a subagent to do its task itself, never hand it the delegating reminder" ".config/codex/hooks.json" \
    '[.hooks.SubagentStart[].hooks[].command] | length > 0 and all(contains("PREFLIGHT for a subagent:") and (contains("Delegate investigation") | not))'
  assert_json "Codex's user hooks wire the same six events the project configuration wires" ".config/codex/hooks.json" \
    '[.hooks | keys[]] == ["PostToolUse", "PreToolUse", "SessionStart", "Stop", "SubagentStart", "UserPromptSubmit"]'
  assert_json "Codex's user hooks check the reply formatting on Stop, by absolute path" ".config/codex/hooks.json" \
    '[.hooks.Stop[].hooks[].command] | any(contains("/.config/agents/hooks/no-ai-markers-check/no_ai_markers_check.py --format codex"))'
  assert_json "Codex's user hooks put the task list back at the start of a session, by absolute path" ".config/codex/hooks.json" \
    '[.hooks.SessionStart[].hooks[].command] | any(contains("/.config/agents/hooks/task-list-sync/task_list_sync.py --event sessionstart --format codex"))'
  assert_json "Codex's user hooks keep the chat's plan on PostToolUse of update_plan, by absolute path" ".config/codex/hooks.json" \
    '[.hooks.PostToolUse[] | select(.matcher == "^update_plan$") | .hooks[].command] | any(contains("/.config/agents/hooks/task-list-sync/task_list_sync.py --event posttooluse --format codex"))'
  # shellcheck disable=SC2016  # the $ belongs to the hook command text the jq filter looks for
  assert_json "Codex's user hooks pick the first python3, then python, on PATH that runs and is 3.9 or newer, on every POSIX command, calling the script by absolute path" ".config/codex/hooks.json" \
    '[.hooks[][].hooks[] | (.command // empty) | select(contains(".py"))] | length > 0 and all(contains("PY=$(for n in python3 python; do p=\"$PATH:\"; while [ -n \"$p\" ]; do d=\"${p%%:*}\"; p=\"${p#*:}\"; case \"$d\" in (/*) \"$d/$n\" -S -E -c \"import sys; sys.exit(sys.version_info < (3, 9))\" >/dev/null 2>&1 && printf %s \"$d/$n\" && exit 0 ;; esac; done; done; exit 1)") and contains("\"$PY\" -S -E /"))'
  # shellcheck disable=SC2016  # the $ belongs to the hook command text the jq filter looks for
  assert_json "Codex's user hooks move every Windows script call to the project root in PowerShell and pick the first python3, python, then py, at an absolute PATH folder, that runs and is 3.9 or newer, calling the script by absolute path" ".config/codex/hooks.json" \
    '[.hooks[][].hooks[] | (.commandWindows // empty) | select(contains(".py"))] | length > 0 and all(startswith("$root = git rev-parse --show-toplevel 2>$null; if ($root) { Set-Location -LiteralPath $root }; $abs = if (") and contains("$dirs = @(foreach ($e in ") and contains("if ($e -match $abs)") and contains("$dirs -contains ") and contains(":pick foreach ($n in ") and contains("break pick") and contains("-CommandType Application -All") and contains("sys.version_info < (3, 9)") and contains("& $py -S -E /"))'
  assert_json "Codex's user hooks carry the short gate wording on the main-thread event" ".config/codex/hooks.json" \
    '[.hooks.UserPromptSubmit[].hooks[].command] | length >= 1 and all(contains("Before code work, name the skills"))'
  assert_json "Codex's user hooks give every command a Windows sibling, because Codex picks one per platform" ".config/codex/hooks.json" \
    '[.hooks[][].hooks[] | select(has("command"))] | length > 0 and all(has("commandWindows"))'
  assert_json "Copilot's user hooks call the gate by absolute path" ".config/copilot/hooks/preflight.json" \
    '[.hooks.preToolUse[].bash] | any(contains("/.config/agents/hooks/preflight-gate/preflight_gate.py --format copilot"))'
  assert_json "Copilot's user hooks run no task list hook, because Copilot keeps no task list" ".config/copilot/hooks/preflight.json" \
    '[.hooks[][] | (.bash // empty)] | any(contains("task_list_sync.py")) | not'
  assert_json "Copilot's user hooks append the reminder to every prompt, by absolute path" ".config/copilot/hooks/preflight.json" \
    '[.hooks.userPromptTransformed[].bash] | any(contains("/.config/agents/hooks/copilot/prompt-reminder/prompt_reminder.py"))'
  assert_json "Copilot's user hooks check the reply formatting on agentStop, by absolute path" ".config/copilot/hooks/preflight.json" \
    '[.hooks.agentStop[].bash] | any(contains("/.config/agents/hooks/no-ai-markers-check/no_ai_markers_check.py --format copilot"))'
  # shellcheck disable=SC2016  # the $ belongs to the hook command text the jq filter looks for
  assert_json "Copilot's user hooks pick the first python3, then python, on PATH that runs and is 3.9 or newer, on every bash command, calling the script by absolute path" ".config/copilot/hooks/preflight.json" \
    '[.hooks[][] | (.bash // empty) | select(contains(".py"))] | length > 0 and all(contains("PY=$(for n in python3 python; do p=\"$PATH:\"; while [ -n \"$p\" ]; do d=\"${p%%:*}\"; p=\"${p#*:}\"; case \"$d\" in (/*) \"$d/$n\" -S -E -c \"import sys; sys.exit(sys.version_info < (3, 9))\" >/dev/null 2>&1 && printf %s \"$d/$n\" && exit 0 ;; esac; done; done; exit 1)") and contains("\"$PY\" -S -E /"))'
  # shellcheck disable=SC2016  # the $ belongs to the hook command text the jq filter looks for
  assert_json "Copilot's user hooks pick the first python3, python, then py, at an absolute PATH folder, that runs and is 3.9 or newer, on every PowerShell command, calling the script by absolute path" ".config/copilot/hooks/preflight.json" \
    '[.hooks[][] | (.powershell // empty) | select(contains(".py"))] | length > 0 and all(startswith("$abs = if (") and contains("$dirs = @(foreach ($e in ") and contains("if ($e -match $abs)") and contains("$dirs -contains ") and contains(":pick foreach ($n in ") and contains("break pick") and contains("-CommandType Application -All") and contains("sys.version_info < (3, 9)") and contains("& $py -S -E /"))'
  assert_file_lacks "no project-relative hook call survived the rewrite" \
    ".config/copilot/hooks/preflight.json" "-E .agents/hooks/"
}

# --- Spec 6, Claude Code on the plugins --------------------------------------

# The plugin ids CLAUDE_PLUGINS holds, one "<name>@<marketplace>" per line, sorted.
claude_plugin_ids() {
  printf '%s\n' "${CLAUDE_PLUGINS[@]#* }" | sed "s/\$/@${CLAUDE_MARKET}/" | sort
}

verify_claude_plugins() {
  local enabled=""

  section "Claude Code, plugins with the user scope"

  assert_json "the user settings name the marketplace the install added" ".claude/settings.json" \
    ".extraKnownMarketplaces[\"${CLAUDE_MARKET}\"].source == {source: \"git\", url: \"${CLAUDE_MARKET_URL}\"}"
  assert_json "the user settings wire no hook themselves, because the hook plugins carry every one" ".claude/settings.json" \
    'has("hooks") | not'
  assert_json_at "the catalog Claude Code cloned is the one the install was given" "$CLAUDE_CATALOG" \
    ".name == \"${CLAUDE_MARKET}\" and (.plugins | length) > 0"

  if [[ ! -f "$CLAUDE_CATALOG" || ! -f "${HOME}/.claude/settings.json" ]]; then
    fail "the Claude Code plugins were installed with the user scope (no catalog at ${CLAUDE_CATALOG} or no user settings)"
    return
  fi

  mapfile -t CLAUDE_PLUGINS < <(claude_plugin_closure "$CLAUDE_CATALOG" "${CLAUDE_USER_PLUGINS[@]}")
  CLAUDE_WIRING="$(mktemp -t sandbox-claude-wiring-XXXXXXXX)"
  claude_plugin_wiring "$CLAUDE_CATALOG" "${HOME}/.claude/settings.json" >"$CLAUDE_WIRING" 2>/dev/null || : >"$CLAUDE_WIRING"
  enabled="$(jq -r '.enabledPlugins | to_entries[] | select(.value == true) | .key' "${HOME}/.claude/settings.json" | sort)"
  assert_same_names "the user settings switch on every plugin $(join_commas "${CLAUDE_USER_PLUGINS[@]}") install, and nothing else" \
    "$(claude_plugin_ids)" "$enabled"
  assert_json "no plugin with the user scope carries an MCP server" ".claude/settings.json" \
    '[.enabledPlugins | keys[] | select(startswith("mcp-"))] == []'
  assert_same_names "all eight hook plugins are among them" \
    "$(printf 'hook-%s\n' background-subagent-reminder markdown-lint-check no-ai-markers-check preflight-gate preflight-reminder standards-advisory-check subagent-reminder task-list-sync)" \
    "$(claude_plugins_of hook | sort)"
  assert_claude_cache "every skill plugin holds its SKILL.md in the plugin cache" skill "" "SKILL.md"
  assert_claude_cache "every subagent plugin holds its one agent file in the plugin cache" agent "agent-" "@.md"
  assert_claude_cache "every hook plugin holds the script named for it in the plugin cache" hook "hook-" "+.py"
  if [[ -f "$(printf '%s\n' "${CLAUDE_CACHE}"/hook-preflight-gate/*/gate_rules.py | head -n 1)" ]]; then
    pass "the rules file the gate script imports sits beside it in the plugin cache"
  else
    fail "the rules file the gate script imports sits beside it in the plugin cache"
  fi

  # shellcheck disable=SC2016  # the $ belongs to the hook command text the jq filters look for
  {
    assert_json_at "the gate is wired into PreToolUse, from its plugin's own folder" "$CLAUDE_WIRING" \
      '[.hooks.PreToolUse[].hooks[].command] | any(contains("\"${CLAUDE_PLUGIN_ROOT}\"/preflight_gate.py") and contains("--format claude") and endswith(" ; exit 0 #>"))' "the plugin wiring"
    assert_json_at "the gate matcher covers every writing tool, the PowerShell tool and both web tools" "$CLAUDE_WIRING" \
      '[.hooks.PreToolUse[].matcher] | any(type == "string" and test("Edit") and test("Write") and test("MultiEdit") and test("NotebookEdit") and test("Bash") and test("PowerShell") and test("WebFetch") and test("WebSearch"))' "the plugin wiring"
    assert_json_at "every hook Claude Code calls is one command for sh and PowerShell, each part starting in the project, picking the first Python on PATH that runs and is 3.9 or newer, on -S -E, and forcing a zero exit" "$CLAUDE_WIRING" \
      '[.hooks[][].hooks[].command] | ((length > 0) and all(startswith("set -- `#; try { $ErrorActionPreference = ") and contains(" Microsoft.PowerShell.Management\\Set-Location -LiteralPath $env:CLAUDE_PROJECT_DIR -ErrorAction Stop; $abs = if (") and contains("if (\"$env:CLAUDE_PLUGIN_ROOT\" -match $abs) { ") and contains("print(base64.b64encode(sys.executable.encode()).decode())") and contains(":pick foreach ($n in ") and contains("break pick") and contains("sys.version_info < (3, 9)") and contains("& $py -S -E \"$env:CLAUDE_PLUGIN_ROOT/") and contains(" } } catch {}; exit 0 <#` ; cd \"${CLAUDE_PROJECT_DIR}\" && PY=$(for n in python3 python; do p=\"$PATH:\"; while [ -n \"$p\" ]; do d=\"${p%%:*}\"; p=\"${p#*:}\"; case \"$d\" in (/*) \"$d/$n\" -S -E -c \"import sys; sys.exit(sys.version_info < (3, 9))\" >/dev/null 2>&1 && printf %s \"$d/$n\" && exit 0 ;; esac; done; done; exit 1) && \"$PY\" -S -E \"${CLAUDE_PLUGIN_ROOT}\"/") and endswith(" ; exit 0 #>")))' "the plugin wiring"
    assert_json_at "every hook Claude Code calls lets the call go ahead when it fails, on Windows without Git Bash as well" "$CLAUDE_WIRING" \
      '[.hooks[][].hooks[]] | ((length > 0) and all(.onFailure == "continue"))' "the plugin wiring"
    assert_json_at "no hook names a script in the shared folder, which Claude Code no longer reads" "$CLAUDE_WIRING" \
      '[.hooks[][].hooks[].command] | any(contains(".config/agents/hooks/") or contains(".agents/hooks/")) | not' "the plugin wiring"
    assert_json_at "the markdown lint runs after an edit in every project, because hooks-all has the user scope" "$CLAUDE_WIRING" \
      '[.hooks.PostToolUse[].hooks[].command] | any(contains("\"${CLAUDE_PLUGIN_ROOT}\"/markdown_lint_check.py"))' "the plugin wiring"
    assert_json_at "the standards advisory runs after an edit in every project, for the same reason" "$CLAUDE_WIRING" \
      '[.hooks.PostToolUse[].hooks[].command] | any(contains("\"${CLAUDE_PLUGIN_ROOT}\"/standards_advisory_check.py --format claude"))' "the plugin wiring"
    assert_json_at "the reminders, the formatting check and the task list come from their plugins too" "$CLAUDE_WIRING" \
      '([.hooks.SessionStart[].hooks[].command] | any(contains("/preflight_reminder.py"))) and ([.hooks.UserPromptSubmit[]?.hooks[].command] | any(contains("/preflight_reminder.py")) | not) and ([.hooks.SubagentStart[].hooks[].command] | any(contains("/subagent_reminder.py"))) and ([.hooks.SessionStart[].hooks[].command] | any(contains("/background_subagent_reminder.py"))) and ([.hooks.Stop[].hooks[].command] | any(contains("/no_ai_markers_check.py"))) and ([.hooks.TaskCreated[].hooks[].command] | any(contains("/task_list_sync.py")))' "the plugin wiring"
  }
}

# --- Spec 6, the update ------------------------------------------------------

# Digest of a file under the home directory, "missing" when it is not there.
home_digest() {
  sha256sum "${HOME}/$1" 2>/dev/null | cut -d' ' -f1 || echo "missing"
}

# One digest over every file the install writes, so a dry run that wrote
# anything at all shows up as a different value.
home_tree_digest() {
  (cd "$HOME" && find .claude .config -type f -print 2>/dev/null | sort | xargs -d '\n' sha256sum) \
    | sha256sum | cut -d' ' -f1 || true
}

# Runs git in the synthetic upstream with a throwaway identity for its commits.
upstream_git() {
  git -C "$UPSTREAM" -c user.name=e2e -c user.email=e2e@example.invalid "$@"
}

# Passes when no line of the captured updater output carries the needle.
assert_output_lacks() {
  local label="$1" needle="$2"

  if grep -qF -- "$needle" "$CLI_OUTPUT"; then
    fail "${label} ($(one_line "$(grep -m1 -F -- "$needle" "$CLI_OUTPUT")"))"
  else
    pass "${label}"
  fi
}

# Passes when no line of the captured updater output holds the needle, apart
# from lines that hold the allowed text.
assert_output_lacks_besides() {
  local label="$1" needle="$2" allowed="$3" found=""

  found="$(grep -F -- "$needle" "$CLI_OUTPUT" | grep -vF -- "$allowed" | head -n 1)" || found=""
  if [[ -n "$found" ]]; then
    fail "${label} ($(one_line "$found"))"
  else
    pass "${label}"
  fi
}

# Passes when the captured updater output holds the exact line.
assert_output_line() {
  local label="$1" line="$2"

  if grep -qxF -- "$line" "$CLI_OUTPUT"; then
    pass "${label} (${line})"
  else
    fail "${label} (no line '${line}' in: $(one_line_capture))"
  fi
}

# Builds the second release: a clone of the commit under test with one commit
# on top that changes, adds and removes files in every tree the updater reads,
# ships a skill the user never installed, changes the Codex wiring, and changes
# the Claude Code agent tree and settings the updater must leave alone.
release_synthetic_upstream() {
  local kept_skill="$1" removed_skill="$2" reference="$3"

  git clone --quiet "file://${REPO}" "$UPSTREAM"

  printf '\n# e2e second release\n' >>"${UPSTREAM}/.agents/hooks/preflight-gate/preflight_gate.py"
  printf 'pass\n' >"${UPSTREAM}/.agents/hooks/e2e_added_hook.py"
  upstream_git rm --quiet .agents/hooks/markdown-lint-check/markdown_lint_check.py "$reference"
  printf 'e2e reference\n' >"${UPSTREAM}/.agents/skills/${kept_skill}/e2e-added.md"
  printf '\ne2e second release\n' >>"${UPSTREAM}/.agents/skills/${kept_skill}/SKILL.md"
  printf '\ne2e second release\n' >>"${UPSTREAM}/.agents/skills/${removed_skill}/SKILL.md"
  mkdir -p "${UPSTREAM}/.agents/skills/e2e-new-skill"
  printf -- '---\nname: e2e-new-skill\ndescription: Shipped upstream, never installed.\n---\n' \
    >"${UPSTREAM}/.agents/skills/e2e-new-skill/SKILL.md"
  printf '\ne2e second release\n' >>"${UPSTREAM}/.agents/agents/${SUBAGENTS[0]}.md"
  printf '\n# e2e second release\n' >>"${UPSTREAM}/.codex/agents/${SUBAGENTS[0]}.toml"
  printf '\n# e2e second release\n' >>"${UPSTREAM}/.codex/config.toml"
  printf '\ne2e second release\n' >>"${UPSTREAM}/.claude/agents/${SUBAGENTS[0]}/${SUBAGENTS[0]}.md"
  printf '\n' >>"${UPSTREAM}/.claude/settings.json"

  upstream_git add --all
  upstream_git commit --quiet -m "e2e second release"
}

verify_update() {
  local removed_skill="${SKILLS[-1]}" removed_agent="${SUBAGENTS[-1]}"
  local kept_skill="" reference="" home_reference="" settings_before="" own_before="" tree_before="" status=0

  section "Update, refreshing only what is installed"

  reference="$(git -C "$REPO" ls-tree -r --name-only HEAD -- .agents/skills | awk -v skip="/${removed_skill}/" \
    '!found && /^\.agents\/skills\/[^\/]+\/references\/[^\/]+\.md$/ && index($0, skip) == 0 { print; found = 1 }')"
  kept_skill="$(printf '%s' "$reference" | cut -d/ -f3)"
  home_reference=".config/agents/${reference#.agents/}"

  note "the user deletes ${removed_skill} and ${removed_agent}, adds ${OWN_SKILL} and damages three installed files."
  note "the second release changes, adds and removes files across hooks, ${kept_skill} and the subagents."

  rm -rf "${HOME}/.config/agents/skills/${removed_skill}"
  rm -f "${HOME}/.config/codex/agents/${removed_agent}.toml"
  mkdir -p "${HOME}/.config/agents/skills/${OWN_SKILL}"
  printf -- '---\nname: %s\ndescription: A skill of the user own.\n---\n' "$OWN_SKILL" \
    >"${HOME}/.config/agents/skills/${OWN_SKILL}/SKILL.md"
  printf '\n# damaged\n' >>"${HOME}/.config/agents/hooks/preflight-gate/preflight_gate.py"
  printf '\ndamaged\n' >>"${HOME}/.config/agents/skills/${kept_skill}/SKILL.md"
  printf '\ndamaged\n' >>"${HOME}/.config/agents/agents/${SUBAGENTS[0]}.md"

  release_synthetic_upstream "$kept_skill" "$removed_skill" "$reference"

  settings_before="$(home_digest .claude/settings.json)"
  own_before="$(home_digest ".config/agents/skills/${OWN_SKILL}/SKILL.md")"
  tree_before="$(home_tree_digest)"

  TMPDIR="$CLONE_TMP" sh "${HOME}/.config/agents/bin/update-global.sh" --dry-run --source "file://${UPSTREAM}" \
    >"$CLI_OUTPUT" 2>&1 || status=$?

  assert_status "the dry run exited 0" "$status" 0
  if [[ "$(home_tree_digest)" == "$tree_before" ]]; then
    pass "the dry run wrote nothing under the home directory"
  else
    fail "the dry run changed files under the home directory"
  fi
  assert_output_line "the dry run lists an added hook" "add     ~/.config/agents/hooks/e2e_added_hook.py"
  assert_output_line "the dry run lists a hook removed upstream" "remove  ~/.config/agents/hooks/markdown-lint-check/markdown_lint_check.py"
  assert_clone_removed "no temporary clone of the repository outlived the dry run"

  AGENT_STANDARDS_REPO="$UPSTREAM" TMPDIR="$CLONE_TMP" "$SETUP" --update >"$CLI_OUTPUT" 2>&1 || UPDATE_STATUS=$?

  assert_status "the update exited 0" "$UPDATE_STATUS" 0
  assert_clone_removed "no temporary clone of the repository outlived the update"
  assert_matches_upstream "the update refreshed a changed hook" ".config/agents/hooks/preflight-gate/preflight_gate.py" \
    ".agents/hooks/preflight-gate/preflight_gate.py" "$UPSTREAM"
  assert_matches_upstream "the update added a hook upstream added" ".config/agents/hooks/e2e_added_hook.py" \
    ".agents/hooks/e2e_added_hook.py" "$UPSTREAM"
  assert_absent "the update removed a hook upstream removed" ".config/agents/hooks/markdown-lint-check/markdown_lint_check.py"
  assert_matches_upstream "the update kept the updater itself current" ".config/agents/bin/update-global.sh" \
    "global/bin/update-global.sh" "$UPSTREAM"
  assert_matches_upstream "the update refreshed an installed skill" ".config/agents/skills/${kept_skill}/SKILL.md" \
    ".agents/skills/${kept_skill}/SKILL.md" "$UPSTREAM"
  assert_matches_upstream "the update added a file upstream added to an installed skill" \
    ".config/agents/skills/${kept_skill}/e2e-added.md" ".agents/skills/${kept_skill}/e2e-added.md" \
    "$UPSTREAM"
  assert_absent "the update removed a file upstream removed from an installed skill" "$home_reference"
  assert_matches_upstream "the update refreshed an installed subagent in the shared tree" \
    ".config/agents/agents/${SUBAGENTS[0]}.md" ".agents/agents/${SUBAGENTS[0]}.md" "$UPSTREAM"
  assert_matches_upstream "the update refreshed an installed Codex subagent" \
    ".config/codex/agents/${SUBAGENTS[0]}.toml" ".codex/agents/${SUBAGENTS[0]}.toml" "$UPSTREAM"
  assert_absent "the update did not bring back a skill the user deleted" ".config/agents/skills/${removed_skill}"
  assert_absent "the update did not bring back a subagent the user deleted" ".config/codex/agents/${removed_agent}.toml"
  assert_absent "the update did not add a skill the user never installed" ".config/agents/skills/e2e-new-skill"
  assert_output_line "the update named the Codex wiring as changed upstream" "  .codex/config.toml"
  assert_output_lacks "the update did not name the Claude Code settings, which carry no wiring of the install" ".claude/settings.json"
  # shellcheck disable=SC2088  # the updater prints the path with a literal tilde
  assert_output_line "the update named the optional Claude Code output style it did not write" \
    "Output style: ~/.claude/output-styles/reply-rules.md was not written. Run again with --output-style to write it."
  # shellcheck disable=SC2088  # the updater prints the path with a literal tilde
  assert_output_lacks_besides "the update reported no other file under ~/.claude" "~/.claude/" "Output style: ~/.claude/output-styles/"
  assert_absent "the update wrote no Claude Code output style without --output-style" ".claude/output-styles"
  assert_output_lacks "the update found nothing of an older Claude Code install to move" "Claude Code:"
  assert_absent "the update wrote no skill link for Claude Code" ".claude/skills"
  assert_absent "the update wrote no subagent copy for Claude Code, though upstream changed its agent tree" ".claude/agents"

  if [[ "$(home_digest ".config/agents/skills/${OWN_SKILL}/SKILL.md")" == "$own_before" ]]; then
    pass "the update left the user's own skill alone"
  else
    fail "the update changed the user's own skill ~/.config/agents/skills/${OWN_SKILL}"
  fi

  if [[ "$(home_digest .claude/settings.json)" == "$settings_before" ]]; then
    pass "the update did not touch ~/.claude/settings.json, which holds the user's own settings"
  else
    fail "the update rewrote ~/.claude/settings.json"
  fi

  assert_matches_head "the update recorded the commit it refreshed from" ".config/agents/.upstream-commit" "$UPSTREAM"

  note "a third release reverts the second, so the home is back on the commit under test for the later specs."

  upstream_git revert --no-edit HEAD >/dev/null
  status=0
  AGENT_STANDARDS_REPO="$UPSTREAM" TMPDIR="$CLONE_TMP" "$SETUP" --update >"$CLI_OUTPUT" 2>&1 || status=$?

  assert_status "the reverting update exited 0" "$status" 0
  assert_absent "the reverting update removed the hook the second release added" ".config/agents/hooks/e2e_added_hook.py"
  assert_matches_upstream "the reverting update brought the removed hook back" \
    ".config/agents/hooks/markdown-lint-check/markdown_lint_check.py" ".agents/hooks/markdown-lint-check/markdown_lint_check.py"
  assert_matches_upstream "the reverting update restored the changed hook" ".config/agents/hooks/preflight-gate/preflight_gate.py" \
    ".agents/hooks/preflight-gate/preflight_gate.py"
  assert_matches_upstream "the reverting update brought the removed skill file back" "$home_reference" "$reference"
  assert_absent "the reverting update removed the skill file the second release added" \
    ".config/agents/skills/${kept_skill}/e2e-added.md"

  note "the guide's way to add a skill back is to copy its one folder; the same is done here from ${REPO}."

  rm -rf "${HOME}/.config/agents/skills/${OWN_SKILL}"
  cp -R "${REPO}/.agents/skills/${removed_skill}" "${HOME}/.config/agents/skills/${removed_skill}"
  cp "${REPO}/.codex/agents/${removed_agent}.toml" "${HOME}/.config/codex/agents/${removed_agent}.toml"
}

# --- OpenCode 2.x, from the global configuration -----------------------------

# 2.x reads the plugin and the subagents from the same ~/.config/opencode the
# global install wrote for 1.x. Its probe directory holds only the mock model
# provider, so it stays out of the bare directory, and this runs before the MCP
# fixtures land in the user configuration.
verify_opencode_v2() {
  local probe=""

  section "OpenCode 2.x from the global configuration"

  probe="$(mktemp -d -t sandbox-opencode2-global-XXXXXXXX)"
  git -C "$probe" init --quiet
  jq -n --argjson providers "$(opencode2_providers)" '{providers: $providers}' >"${probe}/opencode.json"

  note "2.x runs in ${probe}, which holds only a mock model provider, so the plugin and the hooks come from the home directory."

  verify_opencode2 "$probe" "$SHARED_PLUGIN" "$BARE"

  rm -rf "$probe"
}

# --- OpenCode 1.x and Kilo Code, from a non-git start folder ------------------

# Outside a git repository both runtimes hand the plugin "/" as the worktree.
# The start folder holds nothing, so the plugin and the hooks come from the
# home directory, and the gate has to take the start folder as the project.
# This runs before the MCP fixtures land in the user configuration.
verify_start_folder() {
  local start=""

  section "OpenCode 1.x and Kilo Code from a non-git start folder"

  if ! opencode2_begin; then
    fail "the mock model answers on port ${OPENCODE2_MOCK_PORT} ($(one_line "$(cat "${OPENCODE2_TMP}/mock.log" 2>/dev/null)"))"
    return
  fi

  start="$(mktemp -d -t sandbox-start-folder-global-XXXXXXXX)"

  note "1.x and Kilo Code start in ${start}, which is no git repository and holds no per-project file."

  verify_start_folder_v1 "OpenCode 1.x" opencode OPENCODE_CONFIG_CONTENT "$start"
  verify_start_folder_v1 "Kilo Code" kilocode KILO_CONFIG_CONTENT "$start"

  opencode2_end
  rm -rf "$start"
}

# --- Spec 7, agent discovery -------------------------------------------------

verify_agent_discovery() {
  section "Agent discovery from a bare directory"

  assert_bare_working_directory "the working directory still holds none of the per-project files"

  local listed="" builtin=() status=0

  capture_cli claude plugin list --json || status=$?
  listed="$(claude_user_plugin_ids "$CLI_OUTPUT")"
  mapfile -t builtin < <(claude_builtin_plugin_ids "$CLI_OUTPUT")
  if [[ "${#builtin[@]}" -gt 0 ]]; then
    note "Claude Code's own builtin plugins, left out of the next check: $(join_commas "${builtin[@]}")"
  fi
  if [[ "$status" -eq 0 ]]; then
    assert_same_names "Claude Code itself lists every plugin of the install as enabled with the user scope" "$(claude_plugin_ids)" "$listed"
  else
    fail "Claude Code itself lists every plugin of the install as enabled with the user scope (claude exited ${status}: $(one_line_capture))"
  fi

  assert_cli_lists "OpenCode itself names every subagent the global install placed" opencode agent list \
    < <(printf '%s\n' "${SUBAGENTS[@]}")
  assert_cli_lists "Kilo Code itself names every subagent from its own global location" kilocode agent list \
    < <(printf '%s\n' "${SUBAGENTS[@]}")
  assert_cli_lacks "Kilo Code accepts the global configuration instead of rejecting it" \
    "Configuration is invalid" kilocode config check
  assert_cli_lists "Copilot itself loads every skill in the shared tree" copilot skill list \
    < <(printf '%s\n' "${SKILLS[@]}")
  assert_cli_lacks_matching "every skill in the shared tree parses for Copilot" \
    "failed to (load|parse)" copilot skill list
}

# --- Spec 8, MCP visibility --------------------------------------------------

# Names of the servers a fixture file declares, one per line.
fixture_servers() {
  local path="$1" kind="$2"

  case "$kind" in
    toml)
      python3 -c 'import sys, tomllib; print("\n".join(sorted(tomllib.load(open(sys.argv[1], "rb"))["mcp_servers"])))' "$path"
      ;;
    *)
      jq -r "${kind} | keys[]" "$path"
      ;;
  esac
}

# Merges a fixture's keys into a configuration file the installer wrote, the
# way the guide says to merge a block rather than overwrite a file, so the
# plugin and instructions entries survive next to the MCP servers.
merge_json_fixture() {
  local fixture="$1" target="$2"
  local merged=""

  merged="$(jq -s '.[0] * .[1]' "$target" "$fixture")"
  printf '%s\n' "$merged" >"$target"
}

install_user_scope_mcp() {
  note "the installer writes no MCP configuration, deliberately, so the fixtures place every server here."

  cp "${GLOBAL_FIXTURES}/codex-config.toml" "${CODEX_HOME}/config.toml"
  merge_json_fixture "${GLOBAL_FIXTURES}/opencode.json" "${HOME}/.config/opencode/opencode.json"
  merge_json_fixture "${GLOBAL_FIXTURES}/kilo.jsonc" "${HOME}/.config/kilo/kilo.jsonc"
  cp "${GLOBAL_FIXTURES}/copilot-mcp-config.json" "${COPILOT_HOME}/mcp-config.json"

  (cd "$BARE" && timeout "$CLI_TIMEOUT" claude mcp add --transport http context7 --scope user https://mcp.context7.com/mcp </dev/null >/dev/null 2>&1)
}

verify_mcp_visibility() {
  section "MCP visibility from a bare directory"

  install_user_scope_mcp
  archive_reset

  assert_bare_working_directory "the working directory still holds none of the per-project files"

  assert_cli_lists "Claude Code itself names the server added at user scope" claude mcp list \
    < <(printf 'context7\n')
  assert_cli_lists "Codex itself names every server its user-scope file declares" codex mcp list \
    < <(fixture_servers "${GLOBAL_FIXTURES}/codex-config.toml" toml)
  assert_cli_lists "OpenCode itself names every server its global configuration declares" opencode mcp list \
    < <(fixture_servers "${GLOBAL_FIXTURES}/opencode.json" .mcp)
  assert_cli_lists "Kilo Code itself names every server its global configuration declares" kilocode mcp list \
    < <(fixture_servers "${GLOBAL_FIXTURES}/kilo.jsonc" .mcp)
  assert_cli_lists "Copilot itself names every server its user-scope file declares" copilot mcp list \
    < <(fixture_servers "${GLOBAL_FIXTURES}/copilot-mcp-config.json" .mcpServers)

  assert_archive_lacks "no project-scope server leaked into the global listings" "grafana"
}

# --- Spec 9, gate enforcement ------------------------------------------------

# Runs the gate copy the format's agent runs from the home directory, from the
# bare working directory, with the payload on stdin. Claude Code runs the copy
# its hook-preflight-gate plugin holds in the plugin cache, with the plugin's
# folder named in CLAUDE_PLUGIN_ROOT. Every other agent runs the shared copy.
run_gate() {
  local format="$1"

  if [[ "$format" == "claude" ]]; then
    (cd "$BARE" && CLAUDE_PLUGIN_ROOT="$(dirname "$CLAUDE_GATE")" python3 "$CLAUDE_GATE" --format "$format")
  else
    (cd "$BARE" && python3 "$GATE" --format "$format")
  fi
}

# Feeds one payload fixture to the gate copy in the home directory, from the
# bare working directory, and checks the decision it returns.
# Arguments: label, gate --format value, expected decision, payload file.
assert_gate() {
  local label="$1" format="$2" expect="$3" payload="$4"
  local output="" status=0 decision=""

  output="$(run_gate "$format" <"$payload" 2>&1)" || status=$?

  case "$format" in
    claude|codex)
      decision="$(jq -r '.hookSpecificOutput.permissionDecision // "allow"' <<<"${output:-null}" 2>/dev/null || echo "unparseable")"
      ;;
    plain)
      if [[ "$status" -eq 2 ]]; then decision="deny"; else decision="allow"; fi
      ;;
  esac

  if [[ "$decision" == "$expect" ]]; then
    pass "${label} (${format} decided ${decision})"
  else
    fail "${label} (${format} decided '${decision}', expected '${expect}')"
  fi
}

# Writes one main-thread edit payload naming the target it wants to write and
# the project root the agent has open, the way every adapter sends its cwd.
gate_payload() {
  local target="$1" project="$2"

  jq -n --arg target "$target" --arg project "$project" \
    '{tool_name: "Edit", tool_input: {file_path: $target}, cwd: $project}'
}

# Passes when the gate's refusal reason carries the needle, which is what tells
# rule A and rule B apart and names the subagent rule B refused.
assert_gate_reason() {
  local label="$1" format="$2" needle="$3" payload="$4"
  local output="" reason=""

  output="$(run_gate "$format" <"$payload" 2>&1)" || true
  reason="$(jq -r '.hookSpecificOutput.permissionDecisionReason // ""' <<<"${output:-null}" 2>/dev/null || echo "")"

  if [[ "$reason" == *"$needle"* ]]; then
    pass "${label}"
  else
    fail "${label} (the reason was '$(one_line "$reason")')"
  fi
}

verify_gate_enforcement() {
  section "Preflight gate enforcement from a bare directory"

  note "a live agent session needs provider credentials, so it is out of scope here."
  note "the gate copy in the home directory is driven with the payload each adapter would send it."
  note "Claude Code runs the copy its hook-preflight-gate plugin holds, every other agent the shared copy."

  assert_bare_working_directory "the working directory holds none of the per-project files"

  CLAUDE_GATE="$(printf '%s\n' "${CLAUDE_CACHE}"/hook-preflight-gate/*/preflight_gate.py | head -n 1)"
  if [[ -f "$CLAUDE_GATE" ]]; then
    pass "the gate Claude Code runs is the copy in its plugin cache"
  else
    fail "the gate Claude Code runs is the copy in its plugin cache (none under ${CLAUDE_CACHE}/hook-preflight-gate)"
    return
  fi

  if [[ -e "${BARE}/.agents/hooks/preflight-gate/preflight_gate.py" ]]; then
    fail "there is no project-relative gate script to fall back on (${BARE}/.agents/hooks/preflight-gate/preflight_gate.py exists)"
  else
    pass "there is no project-relative gate script to fall back on"
  fi

  assert_gate "the plugin gate denies a main-thread source edit" claude deny \
    "${PAYLOADS}/main-thread-source-edit.json"
  assert_gate_reason "the refusal is rule A rather than rule B" claude "may not write files directly" \
    "${PAYLOADS}/main-thread-source-edit.json"
  assert_gate "the Codex adapter denies the same payload" codex deny \
    "${PAYLOADS}/main-thread-source-edit.json"
  assert_gate "the plain adapter denies by exiting 2" plain deny \
    "${PAYLOADS}/main-thread-source-edit.json"

  rm -f "$PROBE_AGENT"
  assert_gate "before the probe definition existed, the subagent payload was allowed" claude allow \
    "${PAYLOADS}/subagent-without-skills.json"

  mkdir -p "$(dirname "$PROBE_AGENT")"
  cp "${FIXTURES}/${PROBE_NAME}.md" "$PROBE_AGENT"
  assert_gate "with the definition among the user's own subagents, the same payload is denied" claude deny \
    "${PAYLOADS}/subagent-without-skills.json"
  assert_gate_reason "the refusal is rule B and names the probe" claude "$PROBE_NAME" \
    "${PAYLOADS}/subagent-without-skills.json"
  assert_gate "a subagent the install gave Claude Code no definition for is unknown to the gate, and an unknown one is allowed" claude allow \
    "${PAYLOADS}/subagent-with-skills.json"

  local plugin_edit="" plugin_diff="" settings_edit=""
  plugin_edit="$(mktemp -t sandbox-gate-plugin-edit-XXXXXXXX)"
  plugin_diff="$(mktemp -t sandbox-gate-plugin-diff-XXXXXXXX)"
  settings_edit="$(mktemp -t sandbox-gate-settings-XXXXXXXX)"
  jq -n --arg agent "$PLUGIN_REVIEWER" '{agent_id: "e2e-canary-1", agent_type: $agent, tool_name: "Edit", tool_input: {file_path: "src/e2e_canary_app.py"}}' >"$plugin_edit"
  jq -n --arg agent "$PLUGIN_REVIEWER" '{agent_id: "e2e-canary-1", agent_type: $agent, tool_name: "Bash", tool_input: {command: "git --no-pager diff"}}' >"$plugin_diff"
  gate_payload "${HOME}/.claude/settings.json" "$BARE" >"$settings_edit"
  assert_gate "rule E denies ${PLUGIN_REVIEWER} an edit, from the definition of a plugin with the user scope in the plugin cache" claude deny \
    "$plugin_edit"
  assert_gate_reason "the refusal says the plugin subagent is read-only" claude "is read-only" \
    "$plugin_edit"
  assert_gate "rule E allows ${PLUGIN_REVIEWER} a listed git --no-pager diff" claude allow \
    "$plugin_diff"
  assert_gate "a main-thread write to the user settings that switch the plugins on is denied" claude deny \
    "$settings_edit"
  rm -f "$plugin_edit" "$plugin_diff" "$settings_edit"

  note "the gate lives under the home directory here, so the home directory is not itself a protected project."

  local project="" notes=""
  project="$(mktemp -d "${HOME}/e2e-gate-project.XXXXXX")"
  notes="${HOME}/e2e-gate-notes"
  mkdir -p "$notes"

  gate_payload "${notes}/MEMORY.md" "$project" >"${project}/allow.json"
  gate_payload "${project}/src/app.py" "$project" >"${project}/deny.json"

  assert_gate "a write elsewhere under the home directory is outside the open project" claude allow \
    "${project}/allow.json"
  assert_gate "a write inside the project the payload names is denied" claude deny \
    "${project}/deny.json"

  rm -rf "$project" "$notes"

  rm -f "$PROBE_AGENT"
  rmdir "$(dirname "$PROBE_AGENT")" 2>/dev/null || true
  assert_absent "the probe is gone again, and Claude Code is back to no subagent folder of its own" ".claude/agents"
}

# --- Scoped install ----------------------------------------------------------

# Echoes the paths the named agent owns, one per line.
agent_paths() {
  case "$1" in
    claude)   printf '%s\n' "${CLAUDE_PATHS[@]}" ;;
    codex)    printf '%s\n' "${CODEX_PATHS[@]}" ;;
    opencode) printf '%s\n' "${OPENCODE_PATHS[@]}" ;;
    kilo)     printf '%s\n' "${KILO_PATHS[@]}" ;;
    copilot)  printf '%s\n' "${COPILOT_PATHS[@]}" ;;
  esac
}

verify_scoped() {
  local agent="$1"
  local other="" path=""
  local paths=()

  section "Scoped install, ${agent} alone"

  note "the installer takes agent names, so this asserts it writes that agent's paths and no other's."

  assert_status "the scoped install exited 0" "$FIRST_INSTALL_STATUS" 0

  assert_clone_removed "no temporary clone of the repository outlived the install"
  assert_glob_count "the shared skills tree landed, because every agent needs it" \
    ".config/agents/skills/*/SKILL.md" "$SKILL_FILE_COUNT"
  assert_glob_count "the shared subagent tree landed, because step 2 copies all four shared trees" \
    ".config/agents/agents/*.md" "${#SUBAGENTS[@]}"
  assert_file "the gate script landed in the shared tree" ".config/agents/hooks/preflight-gate/preflight_gate.py"
  assert_file "the rules file the gate script imports landed beside it" ".config/agents/hooks/preflight-gate/gate_rules.py"
  assert_file "the plugin landed in the shared tree" ".config/agents/plugin/hooks.js"
  assert_matches_head "the shared folder records the commit it was installed from" ".config/agents/.upstream-commit"
  assert_file_not_empty "the one instruction file landed, because step 3 is shared" ".config/agents/AGENTS.md"

  mapfile -t paths < <(agent_paths "$agent")
  for path in "${paths[@]}"; do
    assert_present "${agent} owns this path and it was written" "$path"
  done

  for other in claude codex opencode kilo copilot; do
    [[ "$other" == "$agent" ]] && continue

    mapfile -t paths < <(agent_paths "$other")
    for path in "${paths[@]}"; do
      assert_absent "${other} was not named, so nothing of its own was written" "$path"
    done
  done
}

# --- Reporting ---------------------------------------------------------------

summary() {
  section "Result"

  note_mcp_guard
  printf 'Passed: %d\n' "$PASSES"
  printf 'Failed: %d\n' "$FAILURES"

  if [[ "$FAILURES" -gt 0 ]]; then
    return 1
  fi
}

main() {
  parse_args "$@"
  collect_canonical
  reset_global

  if [[ -n "$SCOPED" ]]; then
    install_global "$SCOPED"
    verify_scoped "$SCOPED"
    summary
    return
  fi

  install_global
  verify_install_shape
  verify_claude_plugins
  verify_update
  verify_agent_discovery
  verify_opencode_v2
  verify_start_folder
  verify_mcp_visibility
  verify_gate_enforcement
  summary
}

main "$@"
