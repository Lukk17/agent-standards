"""The plugin map of tools/plugins.yaml: its names, its types and how it is read.

tools/gen_plugins.py reads the map with parse_map and the items' own files
into Sources, tools/plugin_map_rules.py checks the result, and
tools/check_versions.py and the tests share the names below.
"""
from __future__ import annotations

import pathlib
import re
from dataclasses import dataclass


MAP_FILE = pathlib.PurePosixPath("tools/plugins.yaml")
MARKETPLACE_FILE = pathlib.PurePosixPath(".claude-plugin/marketplace.json")
PROJECT_SETTINGS_FILE = pathlib.PurePosixPath(".claude/settings.json")
SKILLS_DIR = pathlib.PurePosixPath(".agents/skills")
HOOKS_DIR = pathlib.PurePosixPath(".agents/hooks")
SUBAGENTS_DIR = pathlib.PurePosixPath("subagents")
CLAUDE_AGENTS_DIR = pathlib.PurePosixPath(".claude/agents")

ENTRY_ONLY_SOURCE = "./.claude-plugin"
AGENT_PREFIX = "agent-"
HOOK_PREFIX = "hook-"
MCP_PREFIX = "mcp-"
CORE = "core"
ALL = "all"
MCP_ALL = "mcp-all"
HOOKS_ALL = "hooks-all"
DEVELOPMENT = "development"
HOST = "host"
BUNDLE = "bundle"
BUNDLE_CATEGORIES = frozenset({DEVELOPMENT, HOST, BUNDLE})
DOMAIN_CATEGORIES = frozenset({DEVELOPMENT, HOST})
AGENT_CATEGORY = "agent"
SKILL_CATEGORY = "skill"
HOOK_CATEGORY = "hook"
MCP_CATEGORY = "mcp"

# Kebab-case, matched whole: lowercase words joined by single hyphens.
KEBAB = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.ASCII)
# MAJOR.MINOR.PATCH, each part without a leading zero, the form a release tag carries.
SEMVER = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", re.ASCII)
GITHUB_REPOSITORY = re.compile(r"https://github\.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+/?")
HTTPS_URL = re.compile(r"https://[A-Za-z0-9.-]+(?:/\S*)?", re.ASCII)
HOOK_FOLDER = r"(?:[a-z0-9-]+/)*[a-z0-9-]+"
COMMAND_HANDLER = "command"
# Every handler lets the action go ahead when its hook fails. Claude Code 2.1.299 and later block a failed PreToolUse
# hook on Windows without Git Bash when the field is unset, and the field has existed since 2.1.295.
FAILURE_FIELD = "onFailure"
FAIL_OPEN = "continue"
# The short field of a hook handler in the map: a script file of the hook's own folder and its arguments, from which
# hook_command renders the command the marketplace carries.
RUN_FIELD = "run"
HANDLER_KEYS = ("type", "timeout", FAILURE_FIELD, RUN_FIELD)
PLUGIN_SCRIPT = re.compile(r"[A-Za-z0-9_]+\.py", re.ASCII)
# An argument a run field may pass (docs/hooks-contract.md, "Claude Code on Windows").
SAFE_ARGUMENT = re.compile(r"-{0,2}[A-Za-z0-9][A-Za-z0-9_-]*", re.ASCII)
# The oldest Python every hook runs on (docs/hooks-contract.md, "Python floor").
PYTHON_FLOOR = (3, 9)
# How every POSIX hook command picks its interpreter (docs/hooks-contract.md, "Python floor").
PYTHON_PICK = (
    'PY=$(for n in python3 python; do p="$PATH:"; while [ -n "$p" ]; do d="${p%%:*}"; p="${p#*:}"; case "$d" in (/*) "$d/$n" -S -E -c '
    f'"import sys; sys.exit(sys.version_info < ({PYTHON_FLOOR[0]}, {PYTHON_FLOOR[1]}))" >/dev/null 2>&1 '
    '&& printf %s "$d/$n" && exit 0 ;; esac; done; done; exit 1) && "$PY" -S -E '
)
# The rule for an absolute path in PowerShell, on Windows and elsewhere (docs/hooks-contract.md, "Python floor").
POWERSHELL_ABSOLUTE = r"$abs = if ([IO.Path]::DirectorySeparatorChar -eq [char]92) { '^([A-Za-z]:[\\/]|[\\/]{2}[^\\/])' } else { '^/' }; "
# How every PowerShell hook command picks its interpreter once $abs is set (docs/hooks-contract.md, "Python floor"). It
# ends inside the block that runs the script, which the caller closes with "}".
POWERSHELL_FIRST_PYTHON = (
    r'$dirs = @(foreach ($e in "$env:PATH".Split([IO.Path]::PathSeparator)) { $e = $e.Trim([char]34); '
    r"if ($e -match $abs) { $e -replace '[\\/]+', '/' -replace '/$', '' } }); "
    r"$py = $null; :pick foreach ($n in 'python3', 'python', 'py') { "
    r"foreach ($c in @(Microsoft.PowerShell.Core\Get-Command $n -CommandType Application -All -ErrorAction Ignore)) { "
    r"if ($dirs -contains ((Microsoft.PowerShell.Management\Split-Path -Parent $c.Path) -replace '[\\/]+', '/' -replace '/$', '')) { "
    "$exe = $null; try { $out = @(& $c.Path -S -E -c "
    f"'import sys, base64; sys.version_info < ({PYTHON_FLOOR[0]}, {PYTHON_FLOOR[1]}) and sys.exit(1); "
    "print(base64.b64encode(sys.executable.encode()).decode())' 2> $null); "
    "if ($LASTEXITCODE -eq 0 -and $out.Count) { $exe = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(\"$($out[-1])\".Trim())) } } catch {}; "
    "if ($exe -and $exe -match $abs -and (Microsoft.PowerShell.Management\\Test-Path -LiteralPath $exe -PathType Leaf)) { $py = $exe; break pick } } } }; "
    "if ($py) { & $py -S -E "
)
# The whole PowerShell pick, as the Codex, Copilot and global wirings carry it.
POWERSHELL_PICK = POWERSHELL_ABSOLUTE + POWERSHELL_FIRST_PYTHON

MARKETPLACE_KEYS = frozenset({"name", "description", "owner", "repository", "homepage", "license"})
AUTHOR_KEYS = ("name", "email", "url")
HOOK_KEYS = frozenset({"name", "version", "description", "folder", "wiring"})
SERVER_KEYS = frozenset({"name", "version", "description", "block"})
BUNDLE_KEYS = frozenset({"name", "version", "category", "description", "dependencies", "agents", "skills"})


class PluginMapError(Exception):
    """The plugin map or a file it reads cannot be rendered."""


def run_parts(run: str) -> tuple[str, tuple[str, ...]]:
    """The script and the arguments a handler's run field names.

    Raises:
        PluginMapError: the script is not the bare file name of a .py script, or an argument holds a character other
            than a letter, a digit, '_' or '-' after up to two leading hyphens.
    """
    script, *arguments = run.split() or [""]
    if not PLUGIN_SCRIPT.fullmatch(script):
        raise PluginMapError(f"runs {script!r}, which is not the bare file name of a .py script of the hook's own folder")
    for argument in arguments:
        if not SAFE_ARGUMENT.fullmatch(argument):
            raise PluginMapError(
                f"passes {argument!r}, which holds a character other than a letter, a digit, '_' or '-' after up to two leading "
                "hyphens, so a backtick, '<#', '#>', '$' or a quote cannot break the command in one of its two shells"
            )
    return script, tuple(arguments)


def hook_command(run: str) -> str:
    """The one command for a run field that sh and PowerShell both run (docs/hooks-contract.md, "Claude Code on Windows").

    Raises:
        PluginMapError: the run field is refused by run_parts, or a part holds a character that would end the other
            shell's comment early.
    """
    script, arguments = run_parts(run)
    tail = "".join(f" {argument}" for argument in arguments)
    powershell = (
        "try { $ErrorActionPreference = 'Continue'; "
        "Microsoft.PowerShell.Management\\Set-Location -LiteralPath $env:CLAUDE_PROJECT_DIR -ErrorAction Stop; "
        f'{POWERSHELL_ABSOLUTE}if ("$env:CLAUDE_PLUGIN_ROOT" -match $abs) {{ '
        f'{POWERSHELL_FIRST_PYTHON}"$env:CLAUDE_PLUGIN_ROOT/{script}"{tail} }} }} }} catch {{}}; exit 0'
    )
    posix = f'cd "${{CLAUDE_PROJECT_DIR}}" && {PYTHON_PICK}"${{CLAUDE_PLUGIN_ROOT}}"/{script}{tail} ; exit 0'
    if "`" in powershell or "#" in powershell or "${" in powershell or "#>" in posix:
        raise PluginMapError(f"cannot render {run!r} as one command for both shells")
    return f"set -- `#; {powershell} <#` ; {posix} #>"


def _rendered(handler: dict[str, object]) -> dict[str, object]:
    """One handler of the map with its run field replaced, in the same place, by the command it renders."""
    return {(COMMAND_HANDLER if key == RUN_FIELD else key): (hook_command(str(value)) if key == RUN_FIELD else value) for key, value in handler.items()}


@dataclass(frozen=True, slots=True)
class Hook:
    name: str
    version: str
    description: str
    folder: str
    wiring: dict[str, list[dict[str, object]]]

    @property
    def plugin(self) -> str:
        return HOOK_PREFIX + self.name

    @property
    def runs(self) -> list[tuple[str, str]]:
        """Every run field of the wiring, each with its event."""
        return [(event, str(handler[RUN_FIELD])) for event, groups in self.wiring.items() for group in groups for handler in group["hooks"]]

    @property
    def claude_wiring(self) -> dict[str, list[dict[str, object]]]:
        """The wiring in the hooks form Claude Code reads, each run field replaced in place by the command it renders.

        Raises:
            PluginMapError: a run field names no script of the hook's folder by its file name, or passes an argument
                that is not safe in both shells.
        """
        return {event: [{**group, "hooks": [_rendered(handler) for handler in group["hooks"]]} for group in groups] for event, groups in self.wiring.items()}


@dataclass(frozen=True, slots=True)
class Server:
    name: str
    version: str
    description: str
    block: dict[str, object]

    @property
    def plugin(self) -> str:
        return MCP_PREFIX + self.name


@dataclass(frozen=True, slots=True)
class Bundle:
    name: str
    version: str
    category: str
    description: str
    dependencies: tuple[str, ...] = ()
    agents: tuple[str, ...] = ()
    skills: tuple[str, ...] = ()

    @property
    def members(self) -> tuple[str, ...]:
        """Every plugin this bundle installs, in entry order: listed plugins first, then agents, then skills."""
        return (*self.dependencies, *(AGENT_PREFIX + agent for agent in self.agents), *self.skills)


@dataclass(frozen=True, slots=True)
class PluginMap:
    marketplace: dict[str, object]
    hooks: tuple[Hook, ...]
    servers: tuple[Server, ...]
    bundles: tuple[Bundle, ...]
    repository_plugins: tuple[str, ...] = ()

    def bundle(self, name: str) -> Bundle | None:
        return next((bundle for bundle in self.bundles if bundle.name == name), None)


@dataclass(frozen=True, slots=True)
class Skill:
    name: str
    version: str
    description: str


@dataclass(frozen=True, slots=True)
class Agent:
    name: str
    version: str
    description: str
    skills: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Sources:
    """Everything the marketplace is rendered from, read once from one repository root."""

    root: pathlib.Path
    plugin_map: PluginMap
    skills: dict[str, Skill]
    agents: dict[str, Agent]

def _string(raw: dict, key: str, where: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise PluginMapError(f"{where} needs a non-empty string '{key}'")
    return value.strip()


def _names(raw: object, where: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(item, str) and item for item in raw):
        raise PluginMapError(f"{where} must be a list of names")
    return tuple(raw)


def _version(value: object, where: str) -> str:
    if not isinstance(value, str) or not SEMVER.fullmatch(value):
        raise PluginMapError(f"{where} needs a version of the form MAJOR.MINOR.PATCH, got {value!r}")
    return value


def _hook_folder(value: object, where: str) -> str:
    """A hook folder relative to .agents/hooks/: kebab-case names joined by slashes, never leaving it."""
    if not isinstance(value, str) or not re.fullmatch(HOOK_FOLDER, value):
        raise PluginMapError(f"{where} needs a 'folder' of kebab-case names joined by '/', got {value!r}")
    return value


def _block(value: object, where: str) -> dict[str, object]:
    """The server block of a server entry, in the mcpServers form Claude Code reads."""
    if not isinstance(value, dict) or not value:
        raise PluginMapError(f"{where} needs a 'block', the mapping Claude Code reads as the server's mcpServers entry")
    return value


def _handler(value: object, where: str) -> dict[str, object]:
    if isinstance(value, dict) and COMMAND_HANDLER in value:
        raise PluginMapError(f"{where} carries a raw '{COMMAND_HANDLER}'. Write '{RUN_FIELD}: <script> <arguments>' instead, and the generator renders the command")
    if not isinstance(value, dict) or value.get("type") != COMMAND_HANDLER or not isinstance(value.get(RUN_FIELD), str) or not value[RUN_FIELD].strip():
        raise PluginMapError(f"{where} takes handlers of type '{COMMAND_HANDLER}' with a '{RUN_FIELD}' only")
    if unknown := sorted(set(value) - set(HANDLER_KEYS)):
        raise PluginMapError(f"{where} has unknown handler key(s) {', '.join(unknown)}, a handler takes only {', '.join(HANDLER_KEYS)}")
    if value.get(FAILURE_FIELD) != FAIL_OPEN:
        raise PluginMapError(f"{where} needs '{FAILURE_FIELD}: {FAIL_OPEN}' on every handler, so a hook that fails never blocks the action")
    return value


def _wiring(value: object, where: str) -> dict[str, list[dict[str, object]]]:
    """The wiring of a hook entry, in the hooks form Claude Code reads: event, then matcher groups, then handlers."""
    if not isinstance(value, dict) or not value:
        raise PluginMapError(f"{where} needs a 'wiring', the mapping Claude Code reads as the plugin's hooks")
    for event, groups in value.items():
        at = f"{where} 'wiring' on {event}"
        if not isinstance(event, str) or not isinstance(groups, list) or not groups:
            raise PluginMapError(f"{at} needs a list of matcher groups")
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list) or not group["hooks"]:
                raise PluginMapError(f"{at} needs a 'hooks' list in every matcher group")
            for handler in group["hooks"]:
                _handler(handler, at)
    return value


def _entries(raw: object, key: str, allowed: frozenset[str], path: pathlib.Path) -> list[tuple[dict, str]]:
    """The mappings under one top-level list, each with the name it is reported by."""
    if not isinstance(raw, dict) or key not in raw:
        raise PluginMapError(f"{path} needs a '{key}' list")
    items = raw[key] or []
    if not isinstance(items, list):
        raise PluginMapError(f"{path} '{key}' must be a list")
    found = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise PluginMapError(f"{key}[{index}] in {path} must be a mapping")
        name = item.get("name")
        where = f"{key[:-1]} {name!r}" if isinstance(name, str) else f"{key}[{index}]"
        if unknown := sorted(set(item) - allowed):
            raise PluginMapError(f"{where} has unknown key(s) {', '.join(unknown)}")
        found.append((item, where))
    return found


def _marketplace(raw: object, path: pathlib.Path) -> dict[str, object]:
    market = raw.get("marketplace") if isinstance(raw, dict) else None
    if not isinstance(market, dict) or set(market) - MARKETPLACE_KEYS:
        raise PluginMapError(f"{path} 'marketplace' takes only {', '.join(sorted(MARKETPLACE_KEYS))}")
    owner = market.get("owner")
    if not isinstance(market.get("name"), str) or not isinstance(owner, dict) or "name" not in owner:
        raise PluginMapError(f"{path} 'marketplace' needs a 'name' and an 'owner' with a 'name'")
    if not GITHUB_REPOSITORY.fullmatch(str(market.get("repository", ""))):
        raise PluginMapError(f"{path} 'marketplace' needs a 'repository' of the form https://github.com/<owner>/<repo>")
    if not HTTPS_URL.fullmatch(str(market.get("homepage", ""))):
        raise PluginMapError(f"{path} 'marketplace' needs a 'homepage' that is an https URL")
    if not isinstance(market.get("license"), str) or not market["license"].strip():
        raise PluginMapError(f"{path} 'marketplace' needs a 'license', an SPDX identifier such as MIT")
    return market


def parse_map(raw: object, path: pathlib.Path) -> PluginMap:
    """Type-check the plugin map. Cross-references are left to check_map."""
    market = _marketplace(raw, path)
    hooks = tuple(
        Hook(
            name=_string(item, "name", where),
            version=_version(item.get("version"), where),
            description=_string(item, "description", where),
            folder=_hook_folder(item.get("folder") or item["name"], where),
            wiring=_wiring(item.get("wiring"), where),
        )
        for item, where in _entries(raw, "hooks", HOOK_KEYS, path)
    )
    servers = tuple(
        Server(
            name=_string(item, "name", where),
            version=_version(item.get("version"), where),
            description=_string(item, "description", where),
            block=_block(item.get("block"), where),
        )
        for item, where in _entries(raw, "servers", SERVER_KEYS, path)
    )
    bundles = tuple(
        Bundle(
            name=_string(item, "name", where),
            version=_version(item.get("version"), where),
            category=_string(item, "category", where),
            description=_string(item, "description", where),
            dependencies=_names(item.get("dependencies"), f"{where} 'dependencies'"),
            agents=_names(item.get("agents"), f"{where} 'agents'"),
            skills=_names(item.get("skills"), f"{where} 'skills'"),
        )
        for item, where in _entries(raw, "bundles", BUNDLE_KEYS, path)
    )
    repository = _names(raw.get("repository_plugins"), f"{path} 'repository_plugins'")
    return PluginMap(market, hooks, servers, bundles, repository)


def load_map(path: pathlib.Path) -> PluginMap:
    import yaml  # here, so the tag plan job can import the names above with no third-party package

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise PluginMapError(f"cannot read the plugin map {path}: {exc}") from exc
    return parse_map(raw, path)
