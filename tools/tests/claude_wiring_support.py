"""The Claude Code hook wiring of this repository, as the suites read it.

.claude/settings.json wires no hook itself. It names the repository's own
marketplace on GitHub and switches on its hook plugins, so the wiring Claude
Code runs here is what those plugins carry in the committed
.claude-plugin/marketplace.json. Claude Code copies each installed plugin into
its cache, and a --plugin-dir copy is a folder of its own, so CLAUDE_PLUGIN_ROOT
holds the files of the hook's folder in the repository, and the suites stand in
for it with that folder.

Claude Code runs the same command in PowerShell on Windows when Git Bash is
not installed. For a PowerShell shell-form command it rewrites each path
placeholder to PowerShell's `${env:NAME}` form (https://code.claude.com/docs/en/hooks,
"Reference scripts by path in PowerShell hooks"), which powershell_form
reproduces, and powershell_argv runs the command with that rewrite or without
it, and with the PowerShell profile skipped or loaded. POWERSHELLS names the
PowerShells the suites run it in: `pwsh` and Windows PowerShell's `powershell`
on Windows, and `pwsh` elsewhere when it is installed.

STORE_ALIAS, TOO_OLD and PLANTED are stub interpreters for the POSIX pick
cases: a Windows Store alias, which prints that Python was not found and exits
9009 when no Python is installed behind it, a Python older than the floor,
which fails the pick's version probe and would still run a script, and a
program planted where only a relative PATH entry reaches it. The last two
record in the file OLD_OUT names that they ran a script.
"""

import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from tests.conftest import REPO_ROOT

CLAUDE_SETTINGS = REPO_ROOT / ".claude" / "settings.json"
MARKETPLACE_FILE = REPO_ROOT / ".claude-plugin" / "marketplace.json"
HOOK_CATEGORY = "hook"
PLUGIN_ROOT_VARIABLE = "CLAUDE_PLUGIN_ROOT"
PROJECT_DIR_VARIABLE = "CLAUDE_PROJECT_DIR"
PLACEHOLDERS = (PROJECT_DIR_VARIABLE, PLUGIN_ROOT_VARIABLE, "CLAUDE_PLUGIN_DATA")
POWERSHELLS = [path for path in (shutil.which("pwsh"), shutil.which("powershell") if sys.platform == "win32" else None) if path]
STORE_ALIAS = "#!/bin/sh\necho 'Python was not found; run without arguments to install from the Microsoft Store.'\nexit 9009\n"
TOO_OLD = "#!/bin/sh\ncase $* in *version_info*) exit 1 ;; esac\necho ran >> \"$OLD_OUT\"\n"
PLANTED = "#!/bin/sh\necho ran >> \"$OLD_OUT\"\nexit 0\n"


@dataclass(frozen=True, slots=True)
class Handler:
    """One command a hook plugin runs: its plugin, its event, its matcher group and the handler itself."""

    plugin: str
    folder: Path
    event: str
    matcher: str | None
    timeout: int | None
    command: str

    @property
    def label(self) -> str:
        return f"{self.plugin}-{self.event}-{self.command.split('/')[-1].split(' ;')[0].replace(' ', '_')}"


def settings() -> dict:
    return json.loads(CLAUDE_SETTINGS.read_text(encoding="utf-8"))


def marketplace() -> dict:
    return json.loads(MARKETPLACE_FILE.read_text(encoding="utf-8"))


def hook_plugins() -> dict[str, dict]:
    """Every hook plugin of the committed marketplace, by the id settings.json enables it under."""
    document = marketplace()

    return {f"{entry['name']}@{document['name']}": entry for entry in document["plugins"] if entry.get("category") == HOOK_CATEGORY}


def marketplace_plugin_ids() -> list[str]:
    """Every plugin of the committed marketplace, by the id settings.json enables it under."""
    document = marketplace()

    return [f"{entry['name']}@{document['name']}" for entry in document["plugins"]]


def enabled_plugins() -> set[str]:
    """Every plugin id .claude/settings.json switches on."""
    return {plugin for plugin, enabled in settings().get("enabledPlugins", {}).items() if enabled is True}


def handlers() -> list[Handler]:
    """Every handler of every hook plugin .claude/settings.json switches on."""
    enabled = enabled_plugins()

    return [
        Handler(entry["name"], REPO_ROOT / entry["source"], event, group.get("matcher"), handler.get("timeout"), handler["command"])
        for plugin, entry in hook_plugins().items()
        if plugin in enabled
        for event, groups in entry["hooks"].items()
        for group in groups
        for handler in group["hooks"]
    ]


def wired(event: str, script: str | None = None) -> list[Handler]:
    """The handlers of one event, or only those that run one script."""
    return [handler for handler in handlers() if handler.event == event and (script is None or f"/{script} " in handler.command)]


def commands(event: str) -> list[str]:
    return [handler.command for handler in wired(event)]


def powershell_form(command: str) -> str:
    """The command as Claude Code hands it to PowerShell, with every path placeholder in the ${env:NAME} form."""
    for name in PLACEHOLDERS:
        command = command.replace("${" + name + "}", "${env:" + name + "}")

    return command


def powershell_argv(powershell: str, command: str, *, rewrite: bool = True, profile: bool = False) -> list[str]:
    """How the suites start a shell-form hook command in PowerShell: with Claude Code's placeholder rewrite applied
    unless rewrite is false, and with the PowerShell profile skipped unless profile is true."""
    return [powershell, *([] if profile else ["-NoProfile"]), "-NonInteractive", "-Command", powershell_form(command) if rewrite else command]


def hook_environment(handler: Handler, project: Path, base: dict[str, str]) -> dict[str, str]:
    """The environment Claude Code gives a handler of a plugin whose root holds the hook's folder, for a session in project."""
    return {**base, PLUGIN_ROOT_VARIABLE: str(handler.folder), PROJECT_DIR_VARIABLE: str(project)}
