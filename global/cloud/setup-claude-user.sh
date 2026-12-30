#!/bin/bash
# -----------------------------------------------------------------------------
# Script: setup-claude-user.sh
# Description: The setup script of a Claude Code on the web environment. It
#              downloads the agent-standards reply rules from the master branch
#              and writes them into the user-level Claude Code files of the
#              cloud machine, which no repository carries:
#              1. A marked block in ~/.claude/CLAUDE.md, replaced in place on a
#                 later run. Every other line of the file stays as it was.
#              2. As a second try, the output style
#                 ~/.claude/output-styles/reply-rules.md and its name in the
#                 outputStyle key of ~/.claude/settings.json, set only when the
#                 key is missing or already names it, every other key kept.
#              It always exits 0, because a setup script that fails stops the
#              session from starting. A download that fails, or whose first
#              line is not "# Reply rules", writes nothing.
# Usage: paste the whole file into the Setup script field of your own cloud
#        environment, or choose it there as a file.
# Environment:
#   AGENT_STANDARDS_REPLY_RULES_URL  Where the reply rules are read from.
#                                    Default: the raw file on master.
# Requires: bash, curl, awk, head, tail, mktemp, and python3 for the settings key.
# -----------------------------------------------------------------------------

readonly DEFAULT_URL='https://raw.githubusercontent.com/Lukk17/agent-standards/master/.agents/instructions/reply-rules.md'
readonly RULES_BEGIN='<!-- BEGIN agent-standards reply rules, generated from .agents/instructions/reply-rules.md, edit that file and run the updater -->'
readonly RULES_END='<!-- END agent-standards reply rules -->'
readonly STYLE_NAME='Reply rules'
readonly RULES_TITLE='# Reply rules'

claude_dir="${HOME}/.claude"
rules_url="${AGENT_STANDARDS_REPLY_RULES_URL:-$DEFAULT_URL}"

say() {
  printf 'setup-claude-user: %s\n' "$1"
}

# Whether file $1 holds no reply rules markers (none), exactly one begin marker
# above one end marker (one), or anything else (broken), a carriage return at
# the end of a line left out.
markers_state() {
  awk -v begin="$RULES_BEGIN" -v end="$RULES_END" '
    { sub(/\r$/, "") }
    $0 == begin { begins++; if (!first_begin) first_begin = NR }
    $0 == end { ends++; if (!first_end) first_end = NR }
    END {
      if (begins + ends == 0) print "none"
      else if (begins == 1 && ends == 1 && first_begin < first_end) print "one"
      else print "broken"
    }
  ' "$1"
}

# File $2 with the block in file $1 in place of the block it holds, or with the
# block added at the end after one blank line when it holds none. Every line
# the block adds ends as the file's own first line does.
write_with_block() {
  awk -v block_file="$1" -v begin="$RULES_BEGIN" -v end="$RULES_END" '
    NR == 1 { eol = /\r$/ ? "\r\n" : "\n"; while ((getline line < block_file) > 0) block = block line eol }
    { plain = $0; sub(/\r$/, "", plain) }
    plain == begin { printf "%s", block; placed = 1; in_block = 1; next }
    in_block { if (plain == end) in_block = 0; next }
    { print; lines++ }
    END {
      if (!placed) {
        if (lines) printf "%s", eol
        printf "%s", block
      }
    }
  ' "$2" >"$3"
}

write_claude_md() {
  local target="${claude_dir}/CLAUDE.md"

  if [[ -s "$target" ]]; then
    if [[ "$(markers_state "$target")" == broken ]]; then
      say "${target} does not hold exactly one begin marker above one end marker of the reply rules block, so it was left alone"
      return 0
    fi

    write_with_block "${workspace}/block.md" "$target" "${workspace}/CLAUDE.md" || return 0
  else
    cp "${workspace}/block.md" "${workspace}/CLAUDE.md" || return 0
  fi

  cp "${workspace}/CLAUDE.md" "$target" && say "wrote the reply rules block in ${target}"
}

write_output_style() {
  local target="${claude_dir}/output-styles/reply-rules.md"

  mkdir -p "${claude_dir}/output-styles" || return 0
  {
    printf '%s\n' '---' "name: ${STYLE_NAME}" 'description: The agent-standards reply rules' 'keep-coding-instructions: true' '---' ''
    cat "${workspace}/reply-rules.md"
  } >"$target" && say "wrote the output style ${target}"
}

select_output_style() {
  local settings="${claude_dir}/settings.json"

  if ! command -v python3 >/dev/null 2>&1; then
    say "no python3, so ${settings} was not changed"
    return 0
  fi

  if python3 -I -c '
import json, pathlib, sys
path, name = pathlib.Path(sys.argv[1]), sys.argv[2]
settings = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
if not isinstance(settings, dict):
    sys.exit(1)
if settings.get("outputStyle", name) != name:
    sys.exit(3)
if settings.get("outputStyle") != name:
    settings["outputStyle"] = name
    path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
' "$settings" "$STYLE_NAME" 2>/dev/null; then
    say "outputStyle in ${settings} is ${STYLE_NAME}"
  elif [[ $? -eq 3 ]]; then
    say "${settings} already chooses another output style, so it was not changed"
  else
    say "${settings} is not a JSON object, so it was not changed"
  fi
}

main() {
  workspace="$(mktemp -d)" || return 0
  trap 'rm -rf -- "$workspace"' EXIT

  if ! curl -fsSL --retry 2 --max-time 60 -o "${workspace}/download.md" "$rules_url" || [[ ! -s "${workspace}/download.md" ]]; then
    say "could not download ${rules_url}, so nothing was written"
    return 0
  fi

  tr -d '\r' <"${workspace}/download.md" >"${workspace}/reply-rules.md" || return 0
  [[ -z "$(tail -c 1 "${workspace}/reply-rules.md")" ]] || printf '\n' >>"${workspace}/reply-rules.md"

  if [[ "$(head -n 1 "${workspace}/reply-rules.md")" != "$RULES_TITLE" ]]; then
    say "${rules_url} does not start with the line ${RULES_TITLE}, so nothing was written"
    return 0
  fi

  {
    printf '%s\n' "$RULES_BEGIN"
    awk 'NR == 1 { title = 1; next } title && $0 == "" { next } { title = 0; print }' "${workspace}/reply-rules.md"
    printf '%s\n' "$RULES_END"
  } >"${workspace}/block.md" || return 0

  mkdir -p "$claude_dir" || return 0
  write_claude_md
  write_output_style
  select_output_style
}

main
exit 0
