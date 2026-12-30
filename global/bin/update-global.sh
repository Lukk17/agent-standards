#!/bin/sh
# -----------------------------------------------------------------------------
# Script: update-global.sh
# Description: Updates the global agent-standards install in a home directory
#              from the committed state of the repository. The install lives in
#              ~/.config/agents. The hook scripts, the plugin, the reply rules and
#              this updater are refreshed in full. Only the skills and subagents already installed
#              are refreshed, and none is ever added. A file is removed only when
#              the previously installed commit shipped it and the new one no
#              longer does. Afterwards the skill links in ~/.config/codex/skills
#              of that home are brought in step with the shared skills. From the
#              one source of the reply rules it generates the reply rules block in
#              ~/.config/agents/AGENTS.md, the claude.ai profile text beside the
#              rules, and, only with --output-style, on a yes, or when the file is
#              there already, the Claude Code output style. The first time it
#              adds the block it saves AGENTS.md as AGENTS.md.bak-<time>, and it
#              takes out the old writing sections only after a yes. When
#              AGENTS_BACKUP_DIR is set, or a folder is given at the prompt, it
#              first copies the two things it writes outside the upstream copies,
#              ~/.config/agents/AGENTS.md and ~/.claude/output-styles, there.
#              A file removed upstream that a hook wiring still names is kept,
#              listed in ~/.config/agents/.upstream-kept, and removed by the
#              first later run that finds it no longer wired.
#              Nothing else under ~/.claude is written: Claude Code takes its skills, subagents and hooks as
#              plugins, and an install made before them is only named, with a
#              pointer to its migration.
# Usage: sh update-global.sh [--dry-run] [--output-style] [--source PATH|URL] [--home-dir DIR]
# Options:
#   --dry-run       List what would change and write nothing.
#   --output-style  Write ~/.claude/output-styles/reply-rules.md without asking.
#   --source VALUE  A local clone, read at its HEAD commit, or a URL to clone.
#                   Default: https://github.com/Lukk17/agent-standards.git
#   --home-dir DIR  The home directory that holds the install. Default: $HOME.
#   -h, --help      Print this help and exit.
# Environment:
#   AGENTS_BACKUP_DIR  A folder that gets a copy of ~/.config/agents/AGENTS.md
#                      and ~/.claude/output-styles before the update.
# Exit codes:
#   0  Updated, or the dry run listed what it would do.
#   1  No install was found, the install predates ~/.config/agents, a git
#      step failed, or the backup could not be written.
#   2  Bad arguments, or a required command is missing.
# Requires: a POSIX sh, git, tar, find, cmp, sort, awk, mktemp, date, uname, tail.
# -----------------------------------------------------------------------------
set -eu

LC_ALL=C
export LC_ALL

readonly UPSTREAM_URL='https://github.com/Lukk17/agent-standards.git'
readonly UPSTREAM_PATHS='.agents/hooks .agents/plugin .agents/instructions global/bin .agents/skills .agents/agents .codex/agents .github/agents'
readonly WIRING_FILES='.codex/config.toml .github/hooks/preflight.json docs/GLOBAL_SETUP.md'
readonly INSTALL_DIR='.config/agents'
readonly CODEX_HOME_DIR='.config/codex'
readonly LEGACY_INSTALL_DIR='.agents'
readonly SUBAGENT_TREES=".config/agents/agents:.agents/agents $CODEX_HOME_DIR/agents:.codex/agents .config/copilot/agents:.github/agents"
readonly RESERVED_SKILL_NAMES='synced .trash'
# Skills upstream renamed, as old:new. An installed old one moves to the new name.
readonly RENAMED_SKILLS='security-review:application-security-review'
# The live hook wiring of each agent in the home directory. A hook file one of
# them still names is never pruned, because the agent would lose that hook.
readonly LIVE_WIRING_FILES=".claude/settings.json $CODEX_HOME_DIR/hooks.json $CODEX_HOME_DIR/config.toml"
readonly LIVE_WIRING_DIRS=".config/copilot/hooks .copilot/hooks"
readonly SKILL_LINK_HOOK='hooks/claude/sync-skill-links/sync_skill_links.py'
# The home-relative files kept because a wiring still named them, one per line,
# so a later run removes each once nothing names it, whatever commit it records.
readonly KEPT_FILE="$INSTALL_DIR/.upstream-kept"
# Folders of the hooks directory the OpenCode and Kilo Code plugin never runs a script from.
readonly RUNNER_SKIPPED_FOLDERS='claude copilot'
# Scripts that plugin never starts as a hook, because a hook imports them.
readonly RUNNER_IMPORTED_SCRIPTS='gate_rules.py'
readonly WIRING_ADVICE='Take it in with the one-line command that writes the hook file of Codex or Copilot, under "Per-agent setup" in docs/GLOBAL_SETUP.md, run against a new temporary copy.'
readonly CLAUDE_HOME_DIR='.claude'
readonly CLAUDE_HOOK_MARKER='.config/agents/hooks/'
readonly REPLY_RULES_SOURCE='.agents/instructions/reply-rules.md'
readonly AGENTS_FILE="$INSTALL_DIR/AGENTS.md"
readonly PROFILE_FILE="$INSTALL_DIR/instructions/claude-ai-profile.md"
readonly OUTPUT_STYLE_FILE="$CLAUDE_HOME_DIR/output-styles/reply-rules.md"
readonly RULES_BEGIN='<!-- BEGIN agent-standards reply rules, generated from .agents/instructions/reply-rules.md, edit that file and run the updater -->'
readonly RULES_END='<!-- END agent-standards reply rules -->'
# The sections of the reply rules the claude.ai profile leaves out, separated by colons.
readonly PROFILE_LEFT_OUT='When to write:Status block'
# The sections of ~/.config/agents/AGENTS.md the reply rules block replaces, separated by colons.
readonly OLD_WRITING_SECTIONS='No AI tells:Plain, common words'
readonly BACKUP_VARIABLE='AGENTS_BACKUP_DIR'
# The files and folders under the home directory the backup copies: what this
# updater writes that is not an upstream copy.
readonly BACKUP_ITEMS="$AGENTS_FILE $CLAUDE_HOME_DIR/output-styles"
readonly BACKUP_ENV_FILE='.config/environment.d/61-agents-backup.conf'

dry_run=0
output_style=0
source_ref=$UPSTREAM_URL
home_dir=${HOME:-}
workspace=''
repo=''
tree=''
commit=''
old_commit=''
old_known=0
old_list=''
kept_list=''

count_update=0
count_add=0
count_remove=0
count_unchanged=0
count_keep=0
count_skip=0
still_wired_list=''

usage() {
  sed -n '/^# Script:/,/^# Requires:/s/^# \{0,1\}//p' "$0"
}

die() {
  printf 'update-global: %s\n' "$1" >&2
  exit "${2:-1}"
}

cleanup() {
  if [ -n "$workspace" ] && [ -d "$workspace" ]; then
    rm -rf -- "$workspace"
  fi
}

parse_args() {
  while [ $# -gt 0 ]; do
    case $1 in
      --dry-run) dry_run=1 ;;
      --output-style) output_style=1 ;;
      --source)
        [ $# -ge 2 ] || die '--source needs a value' 2
        source_ref=$2
        shift
        ;;
      --source=*) source_ref=${1#*=} ;;
      --home-dir)
        [ $# -ge 2 ] || die '--home-dir needs a value' 2
        home_dir=$2
        shift
        ;;
      --home-dir=*) home_dir=${1#*=} ;;
      -h|--help)
        usage
        exit 0
        ;;
      *) die "unknown argument: $1" 2 ;;
    esac
    shift
  done

  [ -n "$source_ref" ] || die '--source must not be empty' 2
  [ -n "$home_dir" ] || die 'no home directory: set HOME or pass --home-dir' 2
}

require_commands() {
  for required in git tar find cmp sort awk mktemp date uname tail; do
    command -v "$required" >/dev/null 2>&1 || die "required command not found: $required" 2
  done
}

report() {
  printf '%-7s ~/%s%s\n' "$1" "$2" "${3:-}"
}

open_source() {
  if [ -d "$source_ref" ]; then
    repo=$source_ref
  else
    repo=$workspace/clone
    git clone --quiet --filter=blob:none "$source_ref" "$repo" || die "could not clone $source_ref"
  fi

  commit=$(git -C "$repo" rev-parse --verify --quiet 'HEAD^{commit}') || die "no committed HEAD in $source_ref"
}

extract_commit() {
  present=''
  for upstream_path in $UPSTREAM_PATHS; do
    if git -C "$repo" cat-file -e "$commit:$upstream_path" 2>/dev/null; then
      present="$present $upstream_path"
    fi
  done

  case $present in
    *' .agents/hooks'*) ;;
    *) die "$source_ref holds no .agents/hooks at $commit, so it is not an agent-standards repository" ;;
  esac

  tree=$workspace/tree
  mkdir "$tree"
  # shellcheck disable=SC2086  # $present is a space-separated list of plain repository paths
  git -C "$repo" archive --format=tar -o "$workspace/upstream.tar" "$commit" -- $present || die "git archive failed at $commit"
  tar -xf - -C "$tree" <"$workspace/upstream.tar" || die 'could not unpack the archive'
}

load_previous_commit() {
  old_list=$workspace/previous.list
  : >"$old_list"

  if [ -f "$home_dir/$INSTALL_DIR/.upstream-commit" ]; then
    old_commit=$(tr -d ' \r\n' <"$home_dir/$INSTALL_DIR/.upstream-commit")
  fi

  if [ -n "$old_commit" ] && git -C "$repo" cat-file -e "$old_commit^{commit}" 2>/dev/null; then
    # shellcheck disable=SC2086  # $UPSTREAM_PATHS is a space-separated list of plain repository paths
    git -C "$repo" -c core.quotePath=false ls-tree -r --name-only "$old_commit" -- $UPSTREAM_PATHS >"$old_list" ||
      die "git ls-tree failed at $old_commit"
    old_known=1
  fi
}

# The files an earlier run kept as still wired, from ~/.config/agents/.upstream-kept.
# A line with a "." or ".." segment, a leading "/" or a backslash is skipped,
# because it could name a file outside the folder the run prunes.
load_kept() {
  kept_list=$workspace/kept.list
  : >"$kept_list"
  : >"$workspace/kept.next"

  if [ -f "$home_dir/$KEPT_FILE" ]; then
    tr -d '\r' <"$home_dir/$KEPT_FILE" | awk 'NF && !/\\/ && !/^\// && !/(^|\/)\.\.?(\/|$)/' >"$kept_list"
  fi
}

shipped_before() {
  [ "$old_known" -eq 1 ] && grep -qxF -- "$1" "$old_list"
}

shipped_before_under() {
  [ "$old_known" -eq 1 ] || return 1

  while IFS= read -r shipped_path; do
    case $shipped_path in
      "$1/"*) return 0 ;;
    esac
  done <"$old_list"

  return 1
}

put_file() {
  put_target=$home_dir/$2

  if [ -f "$put_target" ]; then
    if cmp -s "$1" "$put_target"; then
      count_unchanged=$((count_unchanged + 1))
      return 0
    fi
    report update "$2"
    count_update=$((count_update + 1))
  elif [ -e "$put_target" ]; then
    report skip "$2" ' (not a regular file, left alone)'
    count_skip=$((count_skip + 1))
    return 0
  else
    report add "$2"
    count_add=$((count_add + 1))
  fi

  if [ "$dry_run" -eq 0 ]; then
    mkdir -p "$(dirname "$put_target")"
    cp "$1" "$put_target"
  fi
}

remove_empty_parents() {
  empty_dir=$(dirname "$1")
  while [ "$empty_dir" != "$2" ] && rmdir "$empty_dir" 2>/dev/null; do
    empty_dir=$(dirname "$empty_dir")
  done
}

# True when the OpenCode and Kilo Code plugin starts the home-relative file $1
# as a hook: a .py file directly in the hooks folder or one folder down, outside
# the folders and names it skips. That plugin is wired by no file naming it.
runner_runs() {
  case $1 in
    "$INSTALL_DIR/hooks/"*.py) ;;
    *) return 1 ;;
  esac

  runner_rel=${1#"$INSTALL_DIR/hooks/"}
  runner_name=${runner_rel##*/}

  case $runner_rel in
    */*/*) return 1 ;;
    */*)
      runner_folder=${runner_rel%%/*}
      case $runner_folder in .*) return 1 ;; esac
      for skipped_folder in $RUNNER_SKIPPED_FOLDERS; do
        [ "$runner_folder" = "$skipped_folder" ] && return 1
      done
      ;;
  esac

  case $runner_name in _*|.*) return 1 ;; esac
  for imported_script in $RUNNER_IMPORTED_SCRIPTS; do
    [ "$runner_name" = "$imported_script" ] && return 1
  done

  return 0
}

# True when a live wiring file names the home-relative path $1, with forward
# slashes, with backslashes, or with the doubled backslashes of a JSON or TOML
# string on Windows.
still_wired() {
  wired_back=$(printf '%s' "$1" | tr '/' '\\')
  wired_json=$(printf '%s' "$1" | sed 's#/#\\\\#g')

  for wiring_file in $LIVE_WIRING_FILES; do
    [ -f "$home_dir/$wiring_file" ] || continue
    grep -qF -e "$1" -e "$wired_back" -e "$wired_json" "$home_dir/$wiring_file" && return 0
  done

  for wiring_dir in $LIVE_WIRING_DIRS; do
    for wiring_file in "$home_dir/$wiring_dir"/*.json; do
      [ -f "$wiring_file" ] || continue
      grep -qF -e "$1" -e "$wired_back" -e "$wired_json" "$wiring_file" && return 0
    done
  done

  return 1
}

# Removes each file under the home folder $2 that the previous commit shipped
# under the upstream folder $1, or an earlier run kept, and that upstream no
# longer ships, unless a live wiring still names it, which keeps it for the
# next run to look at again.
prune() {
  : >"$workspace/prune.list"

  if [ "$old_known" -eq 1 ]; then
    awk -v prefix="$1/" 'index($0, prefix) == 1 { print substr($0, length(prefix) + 1) }' "$old_list" >>"$workspace/prune.list"
  fi

  awk -v prefix="$2/" 'index($0, prefix) == 1 { print substr($0, length(prefix) + 1) }' "$kept_list" >>"$workspace/prune.list"
  sort -u -o "$workspace/prune.list" "$workspace/prune.list"

  while IFS= read -r prune_rel; do
    [ -e "$tree/$1/$prune_rel" ] && continue
    [ -f "$home_dir/$2/$prune_rel" ] || continue

    if still_wired "$2/$prune_rel"; then
      report keep "$2/$prune_rel" ' (still wired)'
      count_keep=$((count_keep + 1))
      still_wired_list="$still_wired_list $2/$prune_rel"
      printf '%s\n' "$2/$prune_rel" >>"$workspace/kept.next"
      continue
    fi

    report remove "$2/$prune_rel"
    count_remove=$((count_remove + 1))

    if [ "$dry_run" -eq 0 ]; then
      rm -f -- "$home_dir/$2/$prune_rel"
      remove_empty_parents "$home_dir/$2/$prune_rel" "$home_dir/$2"
    fi
  done <"$workspace/prune.list"
}

mirror() {
  if [ -d "$tree/$1" ]; then
    (cd "$tree/$1" && find . -type f) | sed 's|^\./||' | sort >"$workspace/mirror.list"

    while IFS= read -r mirror_rel; do
      put_file "$tree/$1/$mirror_rel" "$2/$mirror_rel"
    done <"$workspace/mirror.list"
  fi

  prune "$1" "$2"
}

update_tooling() {
  mirror .agents/hooks "$INSTALL_DIR/hooks"
  mirror .agents/plugin "$INSTALL_DIR/plugin"
  mirror .agents/instructions "$INSTALL_DIR/instructions"
  mirror global/bin "$INSTALL_DIR/bin"
}

is_reserved_skill() {
  for reserved_name in $RESERVED_SKILL_NAMES; do
    [ "$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')" = "$reserved_name" ] && return 0
  done

  return 1
}

renamed_skill() {
  for renamed_pair in $RENAMED_SKILLS; do
    if [ "${renamed_pair%%:*}" = "$1" ]; then
      printf '%s' "${renamed_pair#*:}"
      return 0
    fi
  done

  return 1
}

# An installed skill upstream renamed: the new folder is mirrored in under its
# new name, and the old folder, which upstream no longer ships, is removed.
move_renamed_skill() {
  report remove "$INSTALL_DIR/skills/$1" " (renamed to $2)"
  count_remove=$((count_remove + 1))
  mirror ".agents/skills/$2" "$INSTALL_DIR/skills/$2"
  [ "$dry_run" -eq 1 ] || rm -rf -- "$home_dir/$INSTALL_DIR/skills/$1"
}

# Removes each link or plain file directly in the installed skill $2 where the
# upstream skill $1 ships a folder of that name, without following the link.
replace_links_with_folders() {
  for upstream_entry in "$tree/$1"/* "$tree/$1"/.[!.]*; do
    [ -d "$upstream_entry" ] && [ ! -L "$upstream_entry" ] || continue
    entry_rel=$2/${upstream_entry##*/}

    if [ -L "$home_dir/$entry_rel" ] || [ -f "$home_dir/$entry_rel" ]; then
      report remove "$entry_rel" ' (link replaced by folder)'
      count_remove=$((count_remove + 1))
      [ "$dry_run" -eq 1 ] || rm -f -- "$home_dir/$entry_rel"
    fi
  done
}

update_skills() {
  for skill_dir in "$home_dir/$INSTALL_DIR/skills"/*/; do
    [ -d "$skill_dir" ] || continue
    skill_name=$(basename "$skill_dir")

    # Claude Code's own folders are never skills of this install.
    is_reserved_skill "$skill_name" && continue

    if new_skill_name=$(renamed_skill "$skill_name") && [ ! -d "$tree/.agents/skills/$skill_name" ] &&
      [ -d "$tree/.agents/skills/$new_skill_name" ] && [ ! -e "$home_dir/$INSTALL_DIR/skills/$new_skill_name" ]; then
      move_renamed_skill "$skill_name" "$new_skill_name"
    elif [ -d "$tree/.agents/skills/$skill_name" ]; then
      replace_links_with_folders ".agents/skills/$skill_name" "$INSTALL_DIR/skills/$skill_name"
      mirror ".agents/skills/$skill_name" "$INSTALL_DIR/skills/$skill_name"
    elif shipped_before_under ".agents/skills/$skill_name"; then
      report keep "$INSTALL_DIR/skills/$skill_name" ' (removed upstream, left in place)'
      count_keep=$((count_keep + 1))
    else
      report skip "$INSTALL_DIR/skills/$skill_name" ' (not an upstream skill)'
      count_skip=$((count_skip + 1))
    fi
  done
}

update_subagents() {
  for subagent_pair in $SUBAGENT_TREES; do
    subagent_home=${subagent_pair%%:*}
    subagent_upstream=${subagent_pair#*:}
    [ -d "$home_dir/$subagent_home" ] || continue

    for subagent_file in "$home_dir/$subagent_home"/*; do
      [ -f "$subagent_file" ] || continue
      subagent_name=${subagent_file##*/}

      if [ -f "$tree/$subagent_upstream/$subagent_name" ]; then
        put_file "$tree/$subagent_upstream/$subagent_name" "$subagent_home/$subagent_name"
      elif shipped_before "$subagent_upstream/$subagent_name"; then
        report keep "$subagent_home/$subagent_name" ' (removed upstream, left in place)'
        count_keep=$((count_keep + 1))
      else
        report skip "$subagent_home/$subagent_name" ' (not an upstream subagent)'
        count_skip=$((count_skip + 1))
      fi
    done
  done
}

ask_yes() {
  printf '%s [y/N] ' "$1"
  read -r ask_answer || ask_answer=''

  case $ask_answer in
    y|Y|yes|Yes|YES) return 0 ;;
  esac

  return 1
}

interactive() {
  [ "$dry_run" -eq 0 ] && [ -t 0 ]
}

# The folder a typed answer names, with a leading ~ read as the home directory.
expand_folder() {
  # shellcheck disable=SC2088  # the answer holds a literal ~, which is what this pattern matches
  case $1 in
    '~') printf '%s' "$home_dir" ;;
    '~/'*) printf '%s/%s' "$home_dir" "${1#'~/'}" ;;
    *) printf '%s' "$1" ;;
  esac
}

# The folder a value names as an absolute path: a leading ~ read as the home
# directory, and a relative path read against the current directory.
absolute_folder() {
  absolute_value=$(expand_folder "$1")

  case $absolute_value in
    /*|[A-Za-z]:[\\/]*) ;;
    *) absolute_value=$(pwd)/$absolute_value ;;
  esac

  printf '%s' "$absolute_value"
}

# Offers to keep the backup folder for the next runs: in environment.d on
# Linux, which macOS does not read, so there the user is told what to export.
save_backup_folder() {
  if [ "$(uname -s)" = Darwin ]; then
    printf 'Backup: to use %s on the next runs, add export %s="%s" to your shell profile.\n' "$1" "$BACKUP_VARIABLE" "$1"
    return 0
  fi

  ask_yes "Save $1 as $BACKUP_VARIABLE in ~/$BACKUP_ENV_FILE for the next runs?" || return 0

  backup_value=$1
  # shellcheck disable=SC2016  # environment.d expands ${HOME} itself, so it is written as is
  case $backup_value in
    "$home_dir"/*) backup_value='${HOME}'${backup_value#"$home_dir"} ;;
  esac

  mkdir -p "$(dirname "$home_dir/$BACKUP_ENV_FILE")"
  printf '%s=%s\n' "$BACKUP_VARIABLE" "$backup_value" >"$home_dir/$BACKUP_ENV_FILE"
  printf 'Backup: saved %s in ~/%s.\n' "$BACKUP_VARIABLE" "$BACKUP_ENV_FILE"
}

backup_written_files() {
  backup_dir=${AGENTS_BACKUP_DIR:-}
  backup_asked=0

  if [ -z "$backup_dir" ]; then
    interactive || return 0
    printf 'Backup: copy ~/%s and ~/%s first? Folder for the copy (Enter skips): ' "$AGENTS_FILE" "$CLAUDE_HOME_DIR/output-styles"
    read -r backup_dir || backup_dir=''
    [ -n "$backup_dir" ] || return 0
    backup_asked=1
  fi

  backup_dir=$(absolute_folder "$backup_dir")
  backup_found=''
  for backup_item in $BACKUP_ITEMS; do
    [ -e "$home_dir/$backup_item" ] && backup_found="$backup_found $backup_item"
  done

  backup_target=$backup_dir/agents-$(date +%Y%m%d-%H%M%S)

  if [ -z "$backup_found" ]; then
    printf 'Backup: neither ~/%s nor ~/%s exists, so nothing was copied.\n' "$AGENTS_FILE" "$CLAUDE_HOME_DIR/output-styles"
  elif [ "$dry_run" -eq 1 ]; then
    printf 'Backup: would copy%s from ~ to %s.\n' "$backup_found" "$backup_target"
  else
    for backup_item in $backup_found; do
      backup_parent=$backup_target/$(dirname "$backup_item")
      mkdir -p "$backup_parent" || die "could not create the backup folder $backup_parent"
      cp -pR "$home_dir/$backup_item" "$backup_parent/" || die "could not back up ~/$backup_item to $backup_parent"
    done
    printf 'Backup: copied%s from ~ to %s.\n' "$backup_found" "$backup_target"
  fi

  [ "$backup_asked" -eq 0 ] || save_backup_folder "$backup_dir"
}

# The claude.ai profile text: the reply rules without their title and without
# the sections PROFILE_LEFT_OUT names, with no blank line at either end.
write_profile() {
  awk -v left_out="$PROFILE_LEFT_OUT" '
    BEGIN {
      count = split(left_out, names, ":")
      for (i = 1; i <= count; i++) left["### " names[i]] = 1
    }
    NR == 1 && /^# / { next }
    /^(#|##|###) / { skipping = ($0 in left) }
    skipping { next }
    { kept[++total] = $0 }
    END {
      first = 1
      while (first <= total && kept[first] == "") first++
      last = total
      while (last >= first && kept[last] == "") last--
      for (i = first; i <= last; i++) print kept[i]
    }
  ' "$1" >"$2"
}

write_output_style() {
  {
    printf '%s\n' '---' 'name: Reply rules' 'description: The agent-standards reply rules' 'keep-coding-instructions: true' '---' ''
    cat "$1"
  } >"$2"
}

# The reply rules block: the rules without their title line and the blank
# lines after it, between the two markers.
write_rules_block() {
  {
    printf '%s\n' "$RULES_BEGIN"
    awk 'NR == 1 && /^# / { title = 1; next } title && $0 == "" { next } { title = 0; print }' "$1"
    printf '%s\n' "$RULES_END"
  } >"$2"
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

# The number of headings in file $1 that OLD_WRITING_SECTIONS names.
old_sections_count() {
  awk -v old_sections="$OLD_WRITING_SECTIONS" '
    BEGIN {
      count = split(old_sections, names, ":")
      for (i = 1; i <= count; i++) old["### " names[i]] = 1
    }
    { sub(/\r$/, "") }
    $0 in old { found++ }
    END { print found + 0 }
  ' "$1"
}

# AGENTS.md with the block in file $1: in place of the block it already holds,
# else, when drop_old is 1, in place of the sections OLD_WRITING_SECTIONS
# names, else at the end. Every line the block adds ends as the file's own
# first line does, with or without a carriage return. BINMODE=1 makes the
# gawk of Git Bash keep each carriage return it reads, which every other awk
# keeps anyway and ignores the variable. MSYS2 builds gawk to read files in
# text mode, which drops them ("For MSYS, restore behavior of working in text
# mode", posix/gawkmisc.c, gawk 5.4.2), and "If BINMODE is "r" or one, then
# binary mode is set on read" (https://www.gnu.org/software/gawk/manual/html_node/PC-Using.html).
write_agents_file() {
  awk -v BINMODE=1 -v block_file="$1" -v begin="$RULES_BEGIN" -v end="$RULES_END" -v old_sections="$OLD_WRITING_SECTIONS" -v drop_old="$4" -v crlf="$5" '
    BEGIN {
      eol = crlf ? "\r\n" : "\n"
      while ((getline line < block_file) > 0) block = block line eol
      count = split(old_sections, names, ":")
      for (i = 1; i <= count; i++) old["### " names[i]] = 1
    }
    function put_block() {
      if (!placed) printf "%s", block
      placed = 1
    }
    function put_rule() {
      printf "%s---%s%s", eol, eol, eol
    }
    {
      plain = $0
      sub(/\r$/, "", plain)
    }
    plain == begin { put_block(); in_block = 1; next }
    in_block { if (plain == end) in_block = 0; next }
    plain ~ /^(#|##|###) / {
      if (drop_old && (plain in old)) {
        if (!placed) { put_block(); put_rule() }
        dropping = 1
        next
      }
      dropping = 0
    }
    dropping { next }
    { print }
    END {
      if (!placed) { put_rule(); printf "%s", block }
    }
  ' "$2" >"$3"
}

update_agents_file() {
  agents_target=$home_dir/$AGENTS_FILE

  if [ ! -f "$agents_target" ]; then
    printf 'Reply rules: ~/%s does not exist, so it got no reply rules block.\n' "$AGENTS_FILE"
    return 0
  fi

  agents_markers=$(markers_state "$agents_target")

  if [ "$agents_markers" = broken ]; then
    printf 'Reply rules: ~/%s does not hold exactly one begin marker above one end marker of the reply rules block, so it was left alone. Keep one of each, the begin marker first.\n' "$AGENTS_FILE"
    return 0
  fi

  write_rules_block "$workspace/reply-rules.md" "$workspace/rules-block.md"
  agents_crlf=$(awk -v BINMODE=1 'NR == 1 { print (/\r$/ ? 1 : 0); exit }' "$agents_target")
  agents_drop_old=0
  agents_old_left=0

  if [ "$agents_markers" = none ]; then
    if [ "$(old_sections_count "$agents_target")" -gt 0 ]; then
      if interactive && ask_yes "Remove the old sections No AI tells and Plain, common words from ~/$AGENTS_FILE? The reply rules block takes their place."; then
        agents_drop_old=1
      else
        agents_old_left=1
      fi
    fi

    if [ "$dry_run" -eq 0 ]; then
      agents_saved=$AGENTS_FILE.bak-$(date +%Y%m%d-%H%M%S)
      cp -p "$agents_target" "$home_dir/$agents_saved"
      printf 'Reply rules: saved ~/%s as ~/%s before adding the block.\n' "$AGENTS_FILE" "$agents_saved"
    fi
  fi

  write_agents_file "$workspace/rules-block.md" "$agents_target" "$workspace/AGENTS.md" "$agents_drop_old" "${agents_crlf:-0}"
  put_file "$workspace/AGENTS.md" "$AGENTS_FILE"

  if [ "$agents_old_left" -eq 1 ]; then
    printf 'Reply rules: remove the old sections No AI tells and Plain, common words from ~/%s by hand, because the reply rules block at its end replaces them.\n' "$AGENTS_FILE"
  fi
}

update_output_style() {
  write_output_style "$workspace/reply-rules.md" "$workspace/output-style.md"

  if [ "$output_style" -eq 1 ] || [ -f "$home_dir/$OUTPUT_STYLE_FILE" ]; then
    put_file "$workspace/output-style.md" "$OUTPUT_STYLE_FILE"
  elif interactive && ask_yes "Write the reply rules as the Claude Code output style ~/$OUTPUT_STYLE_FILE?"; then
    put_file "$workspace/output-style.md" "$OUTPUT_STYLE_FILE"
  else
    printf 'Output style: ~/%s was not written. Run again with --output-style to write it.\n' "$OUTPUT_STYLE_FILE"
  fi
}

# Every copy of the reply rules this updater generates, each from the one
# source in the upstream commit. An upstream without that source gets none.
update_reply_rules() {
  [ -f "$tree/$REPLY_RULES_SOURCE" ] || return 0

  tr -d '\r' <"$tree/$REPLY_RULES_SOURCE" >"$workspace/reply-rules.md"
  [ -z "$(tail -c 1 "$workspace/reply-rules.md")" ] || printf '\n' >>"$workspace/reply-rules.md"
  write_profile "$workspace/reply-rules.md" "$workspace/claude-ai-profile.md"
  put_file "$workspace/claude-ai-profile.md" "$PROFILE_FILE"
  update_agents_file
  update_output_style
}

report_wiring() {
  if [ "$old_known" -eq 0 ]; then
    printf 'Hook wiring: the previously installed commit is unknown here, so files removed upstream were not detected\n'
    printf 'and wiring changes could not be listed.\n'
    printf '%s\n' "$WIRING_ADVICE"
    return 0
  fi

  # shellcheck disable=SC2086  # $WIRING_FILES is a space-separated list of plain repository paths
  wiring_changed=$(git -C "$repo" diff --name-only "$old_commit" "$commit" -- $WIRING_FILES) ||
    die "git diff failed between $old_commit and $commit"

  if [ -z "$wiring_changed" ]; then
    printf 'Hook wiring: unchanged upstream since %s.\n' "$old_commit"
    return 0
  fi

  printf 'Hook wiring changed upstream since %s.\n' "$old_commit"
  printf '%s\n' "$wiring_changed" | sed 's/^/  /'
  printf '%s\n' "$WIRING_ADVICE"
  printf 'See the change with: git diff %s %s -- %s\n' "$old_commit" "$commit" "$WIRING_FILES"
}

record_commit() {
  if [ "$dry_run" -eq 1 ]; then
    printf 'Would record %s in ~/%s/.upstream-commit.\n' "$commit" "$INSTALL_DIR"
    return 0
  fi

  printf '%s\n' "$commit" >"$home_dir/$INSTALL_DIR/.upstream-commit"
  printf 'Recorded %s in ~/%s/.upstream-commit.\n' "$commit" "$INSTALL_DIR"

  if [ -s "$workspace/kept.next" ]; then
    cp "$workspace/kept.next" "$home_dir/$KEPT_FILE"
  else
    rm -f -- "$home_dir/$KEPT_FILE"
  fi
}

sync_skill_links() {
  skill_link_hook=$home_dir/$INSTALL_DIR/$SKILL_LINK_HOOK

  if [ "$dry_run" -eq 1 ] || [ ! -f "$skill_link_hook" ]; then
    return 0
  fi

  python_command=$(
    IFS=:
    set -f
    for python_name in python3 python; do
      for python_dir in $PATH; do
        case $python_dir in
          (/*) ;;
          (*) continue ;;
        esac
        if "$python_dir/$python_name" -S -E -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
          printf '%s' "$python_dir/$python_name"
          exit 0
        fi
      done
    done
  ) || python_command=''

  if [ -z "$python_command" ]; then
    printf 'Skill links: no python3 or python of version 3.9 or newer runs here, so no skill link was refreshed.\n'
    return 0
  fi

  HOME=$home_dir CODEX_HOME=$home_dir/$CODEX_HOME_DIR "$python_command" -S -E "$skill_link_hook" </dev/null || true
  printf 'Skill links: the Codex skills folder checked against ~/%s/skills.\n' "$INSTALL_DIR"
}

claude_hooks_block_left() {
  [ -f "$home_dir/$CLAUDE_HOME_DIR/settings.json" ] && grep -qF -- "$CLAUDE_HOOK_MARKER" "$home_dir/$CLAUDE_HOME_DIR/settings.json"
}

claude_skill_links_left() {
  [ -L "$home_dir/$CLAUDE_HOME_DIR/skills" ] && return 0

  for shared_skill in "$home_dir/$INSTALL_DIR/skills"/*/; do
    [ -L "$home_dir/$CLAUDE_HOME_DIR/skills/$(basename "$shared_skill")" ] && return 0
  done

  return 1
}

claude_subagent_copies_left() {
  for upstream_agent in "$tree/.agents/agents"/*.md; do
    [ -f "$upstream_agent" ] || continue
    upstream_agent_name=$(basename "$upstream_agent" .md)
    [ -f "$home_dir/$CLAUDE_HOME_DIR/agents/$upstream_agent_name/$upstream_agent_name.md" ] && return 0
    [ -f "$home_dir/$CLAUDE_HOME_DIR/agents/$upstream_agent_name.md" ] && return 0
  done

  return 1
}

report_claude_leftovers() {
  claude_left=''
  claude_hooks_block_left && claude_left="$claude_left, the hooks block in ~/$CLAUDE_HOME_DIR/settings.json"
  claude_skill_links_left && claude_left="$claude_left, skill links in ~/$CLAUDE_HOME_DIR/skills"
  claude_subagent_copies_left && claude_left="$claude_left, subagent copies in ~/$CLAUDE_HOME_DIR/agents"

  [ -n "$claude_left" ] || return 0

  printf 'Claude Code: this home still holds the user-wide install made before the plugins: %s. No update refreshes it any more. Move it once, see "Moving Claude Code to the plugins" in docs/GLOBAL_SETUP.md.\n' \
    "${claude_left#, }"
}

report_totals() {
  if [ "$dry_run" -eq 1 ]; then
    printf 'Dry run, nothing was written. Would update %d, add %d, remove %d. Unchanged %d.' \
      "$count_update" "$count_add" "$count_remove" "$count_unchanged"
  else
    printf 'Updated %d, added %d, removed %d. Unchanged %d.' \
      "$count_update" "$count_add" "$count_remove" "$count_unchanged"
  fi
  printf ' Left alone: %d removed upstream, %d not from upstream.\n' "$count_keep" "$count_skip"
}

report_still_wired() {
  for wired_path in $still_wired_list; do
    runner_note=''
    runner_runs "$wired_path" && runner_note=' OpenCode and Kilo Code also run it as a hook on every tool call while it is there, beside the new hooks.'
    printf 'WARNING: ~/%s is still run by your hook wiring, so it was kept, and that hook stays on this old copy until you rewire it.%s The next update removes it once no wiring names it. %s\n' \
      "$wired_path" "$runner_note" "$WIRING_ADVICE"
  done
}

main() {
  parse_args "$@"
  require_commands

  if [ ! -d "$home_dir/$INSTALL_DIR" ]; then
    if [ -f "$home_dir/$LEGACY_INSTALL_DIR/.upstream-commit" ]; then
      die "the install at $home_dir/$LEGACY_INSTALL_DIR predates $home_dir/$INSTALL_DIR; migrate it first, see \"Migrating from ~/.agents\" in docs/GLOBAL_SETUP.md"
    fi
    die "no global install at $home_dir/$INSTALL_DIR; install it first, see docs/GLOBAL_SETUP.md"
  fi

  workspace=$(mktemp -d)
  trap cleanup EXIT
  trap 'exit 130' INT TERM

  open_source
  extract_commit
  load_previous_commit
  load_kept

  if [ "$dry_run" -eq 1 ]; then
    printf 'agent-standards global update, dry run\n'
  else
    printf 'agent-standards global update\n'
  fi
  printf 'Source: %s at %s\n' "$source_ref" "$commit"
  printf 'Home:   %s\n' "$home_dir"

  backup_written_files
  update_tooling
  update_skills
  update_subagents
  update_reply_rules
  report_wiring
  record_commit
  sync_skill_links
  report_claude_leftovers
  report_still_wired
  report_totals
}

main "$@"; exit
