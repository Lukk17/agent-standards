#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# Script: setup-global.sh
# Description: Installs or updates the shared configuration from the mounted
#              agent-standards repository in the container's own home directory,
#              the way docs/GLOBAL_SETUP.md describes a person doing it on their
#              machine: a temporary clone, ~/.config/agents as the one shared folder,
#              and nothing of the repository left behind afterwards. Claude
#              Code gets the import of the shared AGENTS.md and its plugins
#              with the user scope (lib-claude-plugins.sh), and no skill link,
#              subagent copy or hook in its own directory.
#              Global counterpart of setup-project.sh.
# Usage: setup-global.sh [-h] [AGENT...]
#        setup-global.sh [-h] --update
# Agents: claude, codex, opencode, kilo, copilot. With none named, all five.
# Options:
#   -h, --help  Print this help and exit.
#   --update    Refresh only what is already installed, as the guide's
#               Updating section does. Takes no agent names.
# Environment:
#   AGENT_STANDARDS_REPO  Mounted upstream repository. Default /repo.
#   TMPDIR                Where the temporary clone is made. Default /tmp.
# Exit codes:
#   0  Every selected agent is installed, or the update ran, and nothing needs
#      a decision.
#   1  A step failed, the Claude Code plugins could not be installed, or
#      --update found nothing installed.
#   2  Bad arguments, or a required command is missing.
#   3  Installed, but one or more paths already existed and were left alone.
#      Nothing this script writes is ever deleted or overwritten in place.
# -----------------------------------------------------------------------------
set -euo pipefail
IFS=$'\n\t'

# --- Constants ---------------------------------------------------------------

SCRIPT_NAME="$(basename "$0")"
readonly SCRIPT_NAME
SCRIPT_DIR="$(dirname "${BASH_SOURCE[0]:-$0}")"
readonly SCRIPT_DIR
readonly REPO="${AGENT_STANDARDS_REPO:-/repo}"
readonly KNOWN_AGENTS=(claude codex opencode kilo copilot)

readonly SHARED="${HOME}/.config/agents"
readonly SHARED_TREES=(skills agents hooks plugin instructions)
readonly SHARED_SKILLS="${SHARED}/skills"
readonly SHARED_PLUGIN="${SHARED}/plugin"
readonly SHARED_BIN="${SHARED}/bin"
readonly UPDATER="${SHARED_BIN}/update-global.sh"
readonly UPSTREAM_COMMIT="${SHARED}/.upstream-commit"
readonly INSTRUCTIONS="${SHARED}/AGENTS.md"
readonly CLAUDE_INSTRUCTIONS="${HOME}/.claude/CLAUDE.md"
readonly CLAUDE_IMPORT='@~/.config/agents/AGENTS.md'
readonly CODEX_DIR="${CODEX_HOME:-${HOME}/.config/codex}"
readonly COPILOT_DIR="${COPILOT_HOME:-${HOME}/.config/copilot}"
readonly GATE_SCRIPT="${SHARED}/hooks/preflight-gate/preflight_gate.py"
readonly MARKER_SCRIPT="${SHARED}/hooks/no-ai-markers-check/no_ai_markers_check.py"
readonly TASKS_SCRIPT="${SHARED}/hooks/task-list-sync/task_list_sync.py"
readonly PROMPT_SCRIPT="${SHARED}/hooks/copilot/prompt-reminder/prompt_reminder.py"
readonly SKILL_LINK_SCRIPT="${SHARED}/hooks/claude/sync-skill-links/sync_skill_links.py"

# --- State -------------------------------------------------------------------

SELECTED=()
UPDATE=0
MANUAL=0
EXIT_CODE=0
CLONE_PARENT=""
SRC=""

# --- Logging -----------------------------------------------------------------

log_step()  { echo "[STEP]  $*" >&2; }
log_info()  { echo "[INFO]  $*" >&2; }
log_warn()  { echo "[WARN]  $*" >&2; }
log_error() { echo "[ERROR] $*" >&2; }

trap 'log_error "${SCRIPT_NAME} failed at line ${LINENO}"' ERR

# Deletes the temporary clone and stops the marketplace server however the
# script ends, so no copy of the repository is ever left in the container.
# shellcheck disable=SC2317,SC2329  # reached through the EXIT trap below
remove_clone() {
  if declare -F claude_market_stop >/dev/null; then
    claude_market_stop
  fi

  if [[ -n "$CLONE_PARENT" && -d "$CLONE_PARENT" ]]; then
    rm -rf -- "$CLONE_PARENT"
  fi
}
trap remove_clone EXIT

usage() {
  cat <<'USAGE'
Usage: setup-global.sh [-h] [AGENT...]
       setup-global.sh [-h] --update

Installs the shared agent configuration from the mounted repository into the
container's home directory. Name the agents to install for, or name none and
get all five. With --update, refreshes only what is already installed.

Agents:
  claude      Claude Code       ~/.claude, plugins with the user scope
  codex       Codex             ~/.config/codex (CODEX_HOME)
  opencode    OpenCode          ~/.config/opencode
  kilo        Kilo Code         ~/.config/kilo
  copilot     GitHub Copilot    ~/.config/copilot (COPILOT_HOME)

Options:
  -h, --help  Print this help and exit.
  --update    Refresh what is installed, add nothing. Takes no agent names.

Environment:
  AGENT_STANDARDS_REPO  Mounted upstream repository. Default /repo.
  TMPDIR                Where the temporary clone is made. Default /tmp.

Exit codes:
  0  Installed or updated, nothing left to decide.
  1  A step failed, the Claude Code plugins could not be installed, or
     --update found nothing installed.
  2  Bad arguments or a missing dependency.
  3  Installed, but a file already existed and was left alone.

Examples:
  setup-global.sh
  setup-global.sh codex
  setup-global.sh claude copilot
  setup-global.sh --update
USAGE
}

# --- Argument parsing --------------------------------------------------------

die_usage() {
  log_error "$1"
  echo >&2
  usage >&2
  exit 2
}

# Joins its arguments with a space, which "${array[*]}" cannot do here because
# the script sets IFS to newline and tab.
join_spaces() {
  local IFS=' '

  echo "$*"
}

is_known_agent() {
  local candidate="$1" known

  for known in "${KNOWN_AGENTS[@]}"; do
    [[ "$candidate" == "$known" ]] && return 0
  done

  return 1
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -h|--help)
        usage
        exit 0
        ;;
      --update)
        UPDATE=1
        shift
        ;;
      --)
        shift
        while [[ $# -gt 0 ]]; do
          SELECTED+=("$1")
          shift
        done
        ;;
      -*)
        die_usage "unknown option: $1"
        ;;
      *)
        SELECTED+=("$1")
        shift
        ;;
    esac
  done

  if [[ "$UPDATE" -eq 1 && "${#SELECTED[@]}" -gt 0 ]]; then
    die_usage "--update refreshes whatever is installed and takes no agent names"
  fi

  if [[ "${#SELECTED[@]}" -eq 0 ]]; then
    SELECTED=("${KNOWN_AGENTS[@]}")
  fi

  local agent
  for agent in "${SELECTED[@]}"; do
    if ! is_known_agent "$agent"; then
      die_usage "unknown agent: ${agent}. Known agents: $(join_spaces "${KNOWN_AGENTS[@]}")"
    fi
  done
}

# --- Preconditions -----------------------------------------------------------

require_tools() {
  if ! command -v git >/dev/null 2>&1; then
    log_error "git is required and was not found on PATH"
    exit 2
  fi
}

require_source_repo() {
  if [[ ! -d "${REPO}/.git" ]]; then
    log_error "no git repository at ${REPO}; mount the agent-standards checkout there"
    exit 2
  fi
}

# --- Filesystem helpers ------------------------------------------------------
#
# None of these deletes anything: a path that exists and is not what the install
# expects is reported and left exactly as it was.

needs_attention() {
  MANUAL=$((MANUAL + 1))
}

ensure_dir() {
  local directory="$1"

  if [[ -d "$directory" ]]; then
    return 0
  fi

  log_step "create directory ${directory}"
  mkdir -p "$directory"
}

# Copies the contents of a source tree over a destination tree, creating the
# destination first. Files the install owns are overwritten, anything else in
# the destination is left in place.
copy_tree() {
  local source="$1" destination="$2"

  log_step "copy ${source}/ into ${destination}/"

  if [[ ! -d "$source" ]]; then
    log_error "expected a directory at ${source}"
    return 1
  fi

  mkdir -p "$destination"
  cp -R "${source}/." "${destination}/"
}

copy_file() {
  local source="$1" destination="$2"

  log_step "copy ${source} to ${destination}"

  if [[ ! -f "$source" ]]; then
    log_error "expected a file at ${source}"
    return 1
  fi

  mkdir -p "$(dirname "$destination")"
  cp "$source" "$destination"
}

ensure_symlink() {
  local link="$1" target="$2"
  local current=""

  if [[ -L "$link" ]]; then
    current="$(readlink "$link")"

    if [[ "$current" == "$target" ]]; then
      log_info "${link} already points at ${target}"
      return 0
    fi

    log_warn "${link} points at ${current}, not at ${target}; left alone"
    needs_attention
    return 0
  fi

  if [[ -e "$link" ]]; then
    log_warn "${link} exists and is not a symlink; left alone, expected a link to ${target}"
    needs_attention
    return 0
  fi

  log_step "link ${link} to ${target}"
  mkdir -p "$(dirname "$link")"
  ln -s "$target" "$link"
}

# Writes a configuration file the install owns only when nothing is there yet.
# A file that already exists belongs to whoever put it there, so this never
# rewrites one. The marker is what makes a second run a no-op rather than a
# duplicate.
install_config() {
  local path="$1" marker="$2" content="$3"

  if [[ -e "$path" ]]; then
    if grep -qF -- "$marker" "$path"; then
      log_info "${path} already carries ${marker}"
      return 0
    fi

    log_warn "${path} exists and does not mention ${marker}; left alone"
    needs_attention
    return 0
  fi

  log_step "write ${path}"
  mkdir -p "$(dirname "$path")"
  printf '%s\n' "$content" >"$path"
}

# --- Step 1, the temporary clone ---------------------------------------------
#
# The guide clones GitHub into the temporary directory and deletes the clone
# when it is done. The one substitution here is the source: the mounted
# repository, so everything the install lands is the committed state of this
# checkout. The clone is removed by the EXIT trap, whatever happens.

ensure_safe_directory() {
  local directory="$1"

  if git config --global --get-all safe.directory 2>/dev/null | grep -qxF -- "$directory"; then
    return 0
  fi

  git config --global --add safe.directory "$directory"
}

clone_upstream() {
  ensure_safe_directory "$REPO"
  ensure_safe_directory "${REPO}/.git"

  CLONE_PARENT="$(mktemp -d)"
  SRC="${CLONE_PARENT}/agent-standards"

  log_step "clone ${REPO} into the temporary ${SRC}"
  git clone --quiet --filter=blob:none "file://${REPO}" "$SRC"
}

# --- Step 2, the one shared folder -------------------------------------------

record_upstream_commit() {
  log_step "record the installed commit in ${UPSTREAM_COMMIT}"
  git -C "$SRC" rev-parse HEAD >"$UPSTREAM_COMMIT"
}

install_shared_tree() {
  local tree

  log_info "installing the shared trees into ${SHARED}"

  ensure_dir "$SHARED"

  for tree in "${SHARED_TREES[@]}"; do
    copy_tree "${SRC}/.agents/${tree}" "${SHARED}/${tree}"
  done

  copy_tree "${SRC}/global/bin" "$SHARED_BIN"

  record_upstream_commit
}

# --- Step 3, the always-on instructions --------------------------------------

install_instructions() {
  if [[ -e "$INSTRUCTIONS" ]]; then
    log_info "${INSTRUCTIONS} exists; left alone"
    return 0
  fi

  copy_file "${SRC}/global/AGENTS.md.example" "$INSTRUCTIONS"
}

# Runs the skill link script for Codex the way the guide does after creating its skills folder.
sync_skill_links() {
  log_step "run ${SKILL_LINK_SCRIPT}"
  python3 -S -E "$SKILL_LINK_SCRIPT"
}

# --- Per-agent configuration content -----------------------------------------
#
# Each of these prints the file the install writes when there is none. Every
# hook script is named by absolute path, because the wirings this repository
# ships call them as .agents/hooks/<name>.py, which resolves against the
# session's working directory and finds nothing outside an imported project.
# Claude Code has no such file: its hooks are plugins.
#
# The event sets mirror the project wirings.

readonly PREFLIGHT_TEXT='Before code work, name the skills and subagents that own this task and invoke them, or say none apply and why, in one line. Write every reply to the user by the reply rules your instructions carry, and read them from .agents/instructions/reply-rules.md or ~/.config/agents/instructions/reply-rules.md when your instructions do not carry them.'

# Prints $1 with every newline replaced by $2, the escape a JSON string needs.
# Codex's JSON payload is two strings deep.
escape_newlines() {
  local newline=$'\n'
  printf '%s' "${1//"$newline"/"$2"}"
}

PREFLIGHT_NESTED_JSON="$(escape_newlines "$PREFLIGHT_TEXT" '\\n')"
readonly PREFLIGHT_NESTED_JSON
# The subagent text holds no newline, quote or backslash, so it goes into every
# JSON string as it is.
readonly SUBAGENT_TEXT='PREFLIGHT for a subagent: you are a subagent, and the main thread delegated this task to you. Do the work yourself with your own tools and load the skills your definition names. The rules that the main thread must delegate and may not write files apply to the main thread only, so do not hand this task on and do not refuse it for that reason. The preflight gate still checks every tool call you make. Report back what you changed and how you verified it.'

# Prints a value escaped for the replacement side of a sed s#...#...# command,
# where a bare & names the match, # ends the command, and \ starts an escape.
sed_replacement() {
  printf '%s' "$1" | sed -e 's/[\\&#]/\\&/g'
}

codex_hooks() {
  sed -e "s#@GATE@#$(sed_replacement "$GATE_SCRIPT")#g" -e "s#@MARKERS@#$(sed_replacement "$MARKER_SCRIPT")#g" -e "s#@TASKS@#$(sed_replacement "$TASKS_SCRIPT")#g" -e "s#@PREFLIGHT@#$(sed_replacement "$PREFLIGHT_NESTED_JSON")#g" -e "s#@SUBAGENT@#$(sed_replacement "$SUBAGENT_TEXT")#g" <<'JSON'
{
  "hooks": {
    "UserPromptSubmit": [
      {
        "hooks": [
          {
            "type": "command",
            "statusMessage": "Preflight gate",
            "command": "grep -F '\"agent_id\"' >/dev/null || printf '%s\\n' '{\"hookSpecificOutput\": {\"hookEventName\": \"UserPromptSubmit\", \"additionalContext\": \"@PREFLIGHT@\"}}'",
            "commandWindows": "if (-not [Console]::In.ReadToEnd().Contains(\"`\"agent_id`\"\")) { echo '{\"hookSpecificOutput\": {\"hookEventName\": \"UserPromptSubmit\", \"additionalContext\": \"@PREFLIGHT@\"}}' }; exit 0"
          }
        ]
      }
    ],
    "SubagentStart": [
      {
        "hooks": [
          {
            "type": "command",
            "statusMessage": "Preflight gate",
            "command": "printf '%s\\n' '{\"hookSpecificOutput\": {\"hookEventName\": \"SubagentStart\", \"additionalContext\": \"@SUBAGENT@\"}}'",
            "commandWindows": "echo '{\"hookSpecificOutput\": {\"hookEventName\": \"SubagentStart\", \"additionalContext\": \"@SUBAGENT@\"}}'; exit 0"
          }
        ]
      }
    ],
    "SessionStart": [
      {
        "hooks": [
          {
            "type": "command",
            "statusMessage": "Task list",
            "timeout": 10,
            "command": "PY=$(for n in python3 python; do p=\"$PATH:\"; while [ -n \"$p\" ]; do d=\"${p%%:*}\"; p=\"${p#*:}\"; case \"$d\" in (/*) \"$d/$n\" -S -E -c \"import sys; sys.exit(sys.version_info < (3, 9))\" >/dev/null 2>&1 && printf %s \"$d/$n\" && exit 0 ;; esac; done; done; exit 1) && \"$PY\" -S -E @TASKS@ --event sessionstart --format codex 2>/dev/null || exit 0",
            "commandWindows": "$root = git rev-parse --show-toplevel 2>$null; if ($root) { Set-Location -LiteralPath $root }; $abs = if ([IO.Path]::DirectorySeparatorChar -eq [char]92) { '^([A-Za-z]:[\\\\/]|[\\\\/]{2}[^\\\\/])' } else { '^/' }; $dirs = @(foreach ($e in \"$env:PATH\".Split([IO.Path]::PathSeparator)) { $e = $e.Trim([char]34); if ($e -match $abs) { $e -replace '[\\\\/]+', '/' -replace '/$', '' } }); $py = $null; :pick foreach ($n in 'python3', 'python', 'py') { foreach ($c in @(Microsoft.PowerShell.Core\\Get-Command $n -CommandType Application -All -ErrorAction Ignore)) { if ($dirs -contains ((Microsoft.PowerShell.Management\\Split-Path -Parent $c.Path) -replace '[\\\\/]+', '/' -replace '/$', '')) { $exe = $null; try { $out = @(& $c.Path -S -E -c 'import sys, base64; sys.version_info < (3, 9) and sys.exit(1); print(base64.b64encode(sys.executable.encode()).decode())' 2> $null); if ($LASTEXITCODE -eq 0 -and $out.Count) { $exe = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(\"$($out[-1])\".Trim())) } } catch {}; if ($exe -and $exe -match $abs -and (Microsoft.PowerShell.Management\\Test-Path -LiteralPath $exe -PathType Leaf)) { $py = $exe; break pick } } } }; if ($py) { & $py -S -E @TASKS@ --event sessionstart --format codex 2>$null }; exit 0"
          }
        ]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "^update_plan$",
        "hooks": [
          {
            "type": "command",
            "statusMessage": "Task list",
            "timeout": 10,
            "command": "PY=$(for n in python3 python; do p=\"$PATH:\"; while [ -n \"$p\" ]; do d=\"${p%%:*}\"; p=\"${p#*:}\"; case \"$d\" in (/*) \"$d/$n\" -S -E -c \"import sys; sys.exit(sys.version_info < (3, 9))\" >/dev/null 2>&1 && printf %s \"$d/$n\" && exit 0 ;; esac; done; done; exit 1) && \"$PY\" -S -E @TASKS@ --event posttooluse --format codex 2>/dev/null || exit 0",
            "commandWindows": "$root = git rev-parse --show-toplevel 2>$null; if ($root) { Set-Location -LiteralPath $root }; $abs = if ([IO.Path]::DirectorySeparatorChar -eq [char]92) { '^([A-Za-z]:[\\\\/]|[\\\\/]{2}[^\\\\/])' } else { '^/' }; $dirs = @(foreach ($e in \"$env:PATH\".Split([IO.Path]::PathSeparator)) { $e = $e.Trim([char]34); if ($e -match $abs) { $e -replace '[\\\\/]+', '/' -replace '/$', '' } }); $py = $null; :pick foreach ($n in 'python3', 'python', 'py') { foreach ($c in @(Microsoft.PowerShell.Core\\Get-Command $n -CommandType Application -All -ErrorAction Ignore)) { if ($dirs -contains ((Microsoft.PowerShell.Management\\Split-Path -Parent $c.Path) -replace '[\\\\/]+', '/' -replace '/$', '')) { $exe = $null; try { $out = @(& $c.Path -S -E -c 'import sys, base64; sys.version_info < (3, 9) and sys.exit(1); print(base64.b64encode(sys.executable.encode()).decode())' 2> $null); if ($LASTEXITCODE -eq 0 -and $out.Count) { $exe = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(\"$($out[-1])\".Trim())) } } catch {}; if ($exe -and $exe -match $abs -and (Microsoft.PowerShell.Management\\Test-Path -LiteralPath $exe -PathType Leaf)) { $py = $exe; break pick } } } }; if ($py) { & $py -S -E @TASKS@ --event posttooluse --format codex 2>$null }; exit 0"
          }
        ]
      }
    ],
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "statusMessage": "Formatting check",
            "timeout": 10,
            "command": "PY=$(for n in python3 python; do p=\"$PATH:\"; while [ -n \"$p\" ]; do d=\"${p%%:*}\"; p=\"${p#*:}\"; case \"$d\" in (/*) \"$d/$n\" -S -E -c \"import sys; sys.exit(sys.version_info < (3, 9))\" >/dev/null 2>&1 && printf %s \"$d/$n\" && exit 0 ;; esac; done; done; exit 1) && \"$PY\" -S -E @MARKERS@ --format codex 2>/dev/null || exit 0",
            "commandWindows": "$root = git rev-parse --show-toplevel 2>$null; if ($root) { Set-Location -LiteralPath $root }; $abs = if ([IO.Path]::DirectorySeparatorChar -eq [char]92) { '^([A-Za-z]:[\\\\/]|[\\\\/]{2}[^\\\\/])' } else { '^/' }; $dirs = @(foreach ($e in \"$env:PATH\".Split([IO.Path]::PathSeparator)) { $e = $e.Trim([char]34); if ($e -match $abs) { $e -replace '[\\\\/]+', '/' -replace '/$', '' } }); $py = $null; :pick foreach ($n in 'python3', 'python', 'py') { foreach ($c in @(Microsoft.PowerShell.Core\\Get-Command $n -CommandType Application -All -ErrorAction Ignore)) { if ($dirs -contains ((Microsoft.PowerShell.Management\\Split-Path -Parent $c.Path) -replace '[\\\\/]+', '/' -replace '/$', '')) { $exe = $null; try { $out = @(& $c.Path -S -E -c 'import sys, base64; sys.version_info < (3, 9) and sys.exit(1); print(base64.b64encode(sys.executable.encode()).decode())' 2> $null); if ($LASTEXITCODE -eq 0 -and $out.Count) { $exe = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(\"$($out[-1])\".Trim())) } } catch {}; if ($exe -and $exe -match $abs -and (Microsoft.PowerShell.Management\\Test-Path -LiteralPath $exe -PathType Leaf)) { $py = $exe; break pick } } } }; if ($py) { & $py -S -E @MARKERS@ --format codex 2>$null }; exit 0"
          }
        ]
      }
    ],
    "PreToolUse": [
      {
        "matcher": "^(Bash|shell|apply_patch|Edit|Write|NotebookEdit)$",
        "hooks": [
          {
            "type": "command",
            "statusMessage": "Preflight gate",
            "timeout": 10,
            "command": "PY=$(for n in python3 python; do p=\"$PATH:\"; while [ -n \"$p\" ]; do d=\"${p%%:*}\"; p=\"${p#*:}\"; case \"$d\" in (/*) \"$d/$n\" -S -E -c \"import sys; sys.exit(sys.version_info < (3, 9))\" >/dev/null 2>&1 && printf %s \"$d/$n\" && exit 0 ;; esac; done; done; exit 1) && \"$PY\" -S -E @GATE@ --format codex 2>/dev/null || exit 0",
            "commandWindows": "$root = git rev-parse --show-toplevel 2>$null; if ($root) { Set-Location -LiteralPath $root }; $abs = if ([IO.Path]::DirectorySeparatorChar -eq [char]92) { '^([A-Za-z]:[\\\\/]|[\\\\/]{2}[^\\\\/])' } else { '^/' }; $dirs = @(foreach ($e in \"$env:PATH\".Split([IO.Path]::PathSeparator)) { $e = $e.Trim([char]34); if ($e -match $abs) { $e -replace '[\\\\/]+', '/' -replace '/$', '' } }); $py = $null; :pick foreach ($n in 'python3', 'python', 'py') { foreach ($c in @(Microsoft.PowerShell.Core\\Get-Command $n -CommandType Application -All -ErrorAction Ignore)) { if ($dirs -contains ((Microsoft.PowerShell.Management\\Split-Path -Parent $c.Path) -replace '[\\\\/]+', '/' -replace '/$', '')) { $exe = $null; try { $out = @(& $c.Path -S -E -c 'import sys, base64; sys.version_info < (3, 9) and sys.exit(1); print(base64.b64encode(sys.executable.encode()).decode())' 2> $null); if ($LASTEXITCODE -eq 0 -and $out.Count) { $exe = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(\"$($out[-1])\".Trim())) } } catch {}; if ($exe -and $exe -match $abs -and (Microsoft.PowerShell.Management\\Test-Path -LiteralPath $exe -PathType Leaf)) { $py = $exe; break pick } } } }; if ($py) { & $py -S -E @GATE@ --format codex 2>$null }; exit 0"
          }
        ]
      }
    ]
  }
}
JSON
}

# OpenCode names the shared plugin directory by absolute path, so an update of
# ~/.config/agents/plugin reaches it with nothing else to do, and names the
# shared skills in skills.paths.
opencode_config() {
  cat <<JSON
{
  "skills": { "paths": ["${SHARED_SKILLS}"] },
  "plugin": ["${SHARED_PLUGIN}"]
}
JSON
}

# Kilo Code reads its instructions from the AGENTS.md link in its own directory,
# the skills from skills.paths, and the same plugin directory as a file URL.
kilo_config() {
  cat <<JSONC
{
  "skills": { "paths": ["~/.config/agents/skills"] },
  "plugin": ["file://${SHARED_PLUGIN}"]
}
JSONC
}

# Copilot's hooks file is the one shipped in the repository with every hook call
# rewritten to an absolute path, so there is no second copy of its wording here.
# The bracket expressions keep the leading dot of the shipped relative path
# literal, so the match cannot slide onto a different directory.
copilot_hooks() {
  local shipped="${SRC}/.github/hooks/preflight.json"

  if [[ ! -f "$shipped" ]]; then
    log_error "expected a file at ${shipped}"
    return 1
  fi

  sed -e "s#[.]agents/hooks/preflight-gate/preflight_gate[.]py#$(sed_replacement "$GATE_SCRIPT")#g" -e "s#[.]agents/hooks/task-list-sync/task_list_sync[.]py#$(sed_replacement "$TASKS_SCRIPT")#g" -e "s#[.]agents/hooks/copilot/prompt-reminder/prompt_reminder[.]py#$(sed_replacement "$PROMPT_SCRIPT")#g" -e "s#[.]agents/hooks/no-ai-markers-check/no_ai_markers_check[.]py#$(sed_replacement "$MARKER_SCRIPT")#g" "$shipped"
}

# --- Per-agent installers ----------------------------------------------------

# Adds the marketplace and installs the Claude Code plugins with the user
# scope, run from the temporary clone's parent. Writes no ~/.claude/skills
# link, no ~/.claude/agents copy and no hook wiring.
install_claude_plugins() {
  local IFS=' '

  if ! command -v claude >/dev/null 2>&1; then
    log_error "no claude command on PATH, so the Claude Code plugins cannot be installed"
    return 1
  fi

  # shellcheck source=lib-claude-plugins.sh
  source "${SCRIPT_DIR}/lib-claude-plugins.sh"

  log_step "add the marketplace and install ${CLAUDE_USER_PLUGINS[*]} with the user scope"

  if ! claude_market_start "$REPO"; then
    log_error "the marketplace could not be served from ${REPO} on port ${CLAUDE_MARKET_PORT}"
    return 1
  fi

  if ! claude_plugins_install_user "$CLONE_PARENT" >&2; then
    log_error "the Claude Code plugins could not be installed with the user scope"
    return 1
  fi

  claude_market_stop
}

install_claude() {
  log_info "installing for Claude Code"

  ensure_dir "${HOME}/.claude"
  install_config "$CLAUDE_INSTRUCTIONS" "$CLAUDE_IMPORT" "$CLAUDE_IMPORT"
  install_claude_plugins

  log_info "Claude Code gets no MCP server at user scope. Each project installs its own mcp-<server> plugins at project scope"
}

install_codex() {
  log_info "installing for Codex"

  ensure_dir "$CODEX_DIR"
  ensure_symlink "${CODEX_DIR}/AGENTS.md" "../agents/AGENTS.md"
  ensure_dir "${CODEX_DIR}/skills"
  sync_skill_links
  copy_tree "${SRC}/.codex/agents" "${CODEX_DIR}/agents"
  install_config "${CODEX_DIR}/hooks.json" "$GATE_SCRIPT" "$(codex_hooks)"
}

install_opencode() {
  log_info "installing for OpenCode"

  ensure_dir "${HOME}/.config/opencode"
  ensure_symlink "${HOME}/.config/opencode/AGENTS.md" "../agents/AGENTS.md"
  ensure_symlink "${HOME}/.config/opencode/agents" "../agents/agents"
  install_config "${HOME}/.config/opencode/opencode.json" "$SHARED_PLUGIN" "$(opencode_config)"
}

install_kilo() {
  log_info "installing for Kilo Code"

  ensure_dir "${HOME}/.config/kilo"
  ensure_symlink "${HOME}/.config/kilo/AGENTS.md" "../agents/AGENTS.md"
  ensure_symlink "${HOME}/.config/kilo/agents" "../agents/agents"
  install_config "${HOME}/.config/kilo/kilo.jsonc" "$SHARED_PLUGIN" "$(kilo_config)"
}

install_copilot() {
  log_info "installing for GitHub Copilot"

  ensure_dir "$COPILOT_DIR"
  copy_tree "${SRC}/.github/agents" "${COPILOT_DIR}/agents"
  install_config "${COPILOT_DIR}/hooks/preflight.json" "$GATE_SCRIPT" "$(copilot_hooks)"
}

install_agent() {
  case "$1" in
    claude)   install_claude ;;
    codex)    install_codex ;;
    opencode) install_opencode ;;
    kilo)     install_kilo ;;
    copilot)  install_copilot ;;
  esac
}

# --- Update ------------------------------------------------------------------
#
# The guide's Updating section is one command: the updater the install put in
# ~/.config/agents/bin. It is run here exactly as a person runs it, with the mounted
# repository as the URL it clones instead of GitHub, so the logic lives in that
# one script and is not repeated here.

update_installed() {
  if [[ ! -f "$UPSTREAM_COMMIT" ]]; then
    log_error "nothing to update: ${UPSTREAM_COMMIT} is missing, so no global install was found"
    exit 1
  fi

  if [[ ! -f "$UPDATER" ]]; then
    log_error "nothing to run: ${UPDATER} is missing, so the install predates the updater"
    exit 1
  fi

  ensure_safe_directory "$REPO"
  ensure_safe_directory "${REPO}/.git"

  log_step "run ${UPDATER} against file://${REPO}"
  sh "$UPDATER" --source "file://${REPO}"
}

# --- Reporting ---------------------------------------------------------------

announce_plan() {
  echo "==============================================================" >&2
  echo " agent-standards global install" >&2
  echo "==============================================================" >&2
  log_info "home directory: ${HOME}"
  log_info "install source: ${REPO}"

  if [[ "$UPDATE" -eq 1 ]]; then
    log_info "mode: update what is installed"
  else
    log_info "agents: $(join_spaces "${SELECTED[@]}")"
  fi

  echo "==============================================================" >&2
}

report_result() {
  echo "==============================================================" >&2

  if [[ "$UPDATE" -eq 1 ]]; then
    log_info "updated from $(<"$UPSTREAM_COMMIT")"
    return 0
  fi

  if [[ "$MANUAL" -gt 0 ]]; then
    log_warn "installed, with ${MANUAL} path(s) left alone because something was already there"
    EXIT_CODE=3
    return 0
  fi

  log_info "installed for: $(join_spaces "${SELECTED[@]}")"
}

# --- Entry point -------------------------------------------------------------

main() {
  parse_args "$@"
  require_tools
  require_source_repo
  announce_plan

  if [[ "$UPDATE" -eq 1 ]]; then
    update_installed
    report_result
    return 0
  fi

  clone_upstream
  install_shared_tree
  install_instructions

  local agent
  for agent in "${SELECTED[@]}"; do
    install_agent "$agent"
  done

  report_result
}

main "$@"
exit "$EXIT_CODE"
