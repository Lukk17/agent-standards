"""zsh, a shell Codex runs a POSIX hook command in, as the suites start it.

Codex 0.178.0 starts a hook command as `<session shell> -c <command>`, and as
`$SHELL -lc <command>` when the turn has no session shell
(build_hooks_config in codex-rs/core/src/session/mod.rs, derive_exec_args in
codex-rs/core/src/shell.rs and build_command and default_shell_program in
codex-rs/hooks/src/engine/command_runner.rs, at tag rust-v0.178.0 of
https://github.com/openai/codex), so a user whose login shell is zsh, the
default on macOS, gets every hook command run by zsh. zsh does no field
splitting of an unquoted parameter unless SH_WORD_SPLIT is set ("Causes field
splitting to be performed on unquoted parameter expansions",
https://zsh.sourceforge.io/Doc/Release/Options.html), so a command that walks
PATH by splitting `$PATH` on `IFS=:` sees one folder there.

ZSH_FORMS are the two ways Codex starts zsh. zsh_startup writes every startup
file zsh reads into a folder of its own and returns the ZDOTDIR that points
zsh at it, so a run never reads the user's own files. TYPICAL sets the options
a common user configuration sets, and STRICT adds the ones that change how an
expansion, a glob or a failed command behaves. ZSH is None on Windows and
wherever zsh is not installed, and needs_zsh skips a case there.
"""

import shutil
import sys
from pathlib import Path

import pytest

ZSH = None if sys.platform == "win32" else shutil.which("zsh")
ZSH_FORMS = {"zsh-c": "-c", "zsh-lc": "-lc"}
STARTUP_FILES = (".zshenv", ".zprofile", ".zshrc", ".zlogin")
TYPICAL = (
    "setopt auto_cd auto_pushd pushd_ignore_dups interactive_comments extended_glob glob_dots no_nomatch "
    "prompt_subst long_list_jobs multios pipe_fail\ntypeset -U path\n"
)
STRICT = "setopt err_exit no_unset glob_subst glob_assign ksh_glob null_glob rc_expand_param ksh_arrays magic_equal_subst\n"
STARTUP_OPTIONS = {"typical": TYPICAL, "strict": TYPICAL + STRICT}

needs_zsh = pytest.mark.skipif(ZSH is None, reason="zsh is not installed on this machine")


def zsh_startup(folder: Path, options: str = "typical") -> dict[str, str]:
    """Write every zsh startup file into folder with the named options set.

    Returns:
        The environment entry that points zsh at folder.
    """
    folder.mkdir(parents=True, exist_ok=True)
    for name in STARTUP_FILES:
        (folder / name).write_text(STARTUP_OPTIONS[options], encoding="utf-8")

    return {"ZDOTDIR": str(folder)}


def zsh_argv(form: str, command: str) -> list[str]:
    """The arguments that start command in zsh the way ZSH_FORMS names."""
    return [str(ZSH), ZSH_FORMS[form], command]
