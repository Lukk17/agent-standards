"""The plugin map of tools/plugins.yaml: its names, its types and how it is read.

tools/gen_plugins.py reads the map with parse_map and the items' own files
into Sources, tools/plugin_map_rules.py checks the result, and
tools/check_versions.py and the tests share the names below.
"""
from __future__ import annotations

import pathlib
import re
from dataclasses import dataclass, field


MAP_FILE = pathlib.PurePosixPath("tools/plugins.yaml")
MARKETPLACE_FILE = pathlib.PurePosixPath(".claude-plugin/marketplace.json")
PROJECT_SETTINGS_FILE = pathlib.PurePosixPath(".claude/settings.json")
SKILLS_DIR = pathlib.PurePosixPath(".agents/skills")
HOOKS_DIR = pathlib.PurePosixPath(".agents/hooks")
SUBAGENTS_DIR = pathlib.PurePosixPath("subagents")
CLAUDE_AGENTS_DIR = pathlib.PurePosixPath(".claude/agents")

ENTRY_ONLY_SOURCE = "./.claude-plugin"
# The marketplace root, the source of a skill plugin that ships files from outside its own folder.
ROOT_SOURCE = "./"
# What Claude Code loads from a plugin root on its own, the standard layout of
# https://code.claude.com/docs/en/plugins/manifest-reference, plus settings.json. None of it may sit at the repository
# root while a skill plugin ships from there, because that plugin would then load it as well.
ROOT_DISCOVERED = (
    ".claude-plugin/plugin.json", "skills", "commands", "agents", "hooks", ".mcp.json", ".lsp.json", "output-styles",
    "workflows", "themes", "monitors", "bin", "settings.json",
)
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
# A hook plugin command starts in the session's project and runs a script of the plugin's own folder.
PROJECT_START = 'cd "${CLAUDE_PROJECT_DIR}" && '
PLUGIN_SCRIPT = re.compile(r'"\$\{CLAUDE_PLUGIN_ROOT\}"/([A-Za-z0-9_]+\.py)')
# A script named by its path in a project, which a plugin copied into the plugin cache does not have.
PROJECT_SCRIPT = re.compile(rf"\.agents/hooks/{HOOK_FOLDER}/[A-Za-z0-9_]+\.py")
COMMAND_HANDLER = "command"
# Every handler lets the action go ahead when its hook fails. Claude Code 2.1.299 and later block a failed PreToolUse
# hook on Windows without Git Bash when the field is unset, and the field has existed since 2.1.295.
FAILURE_FIELD = "onFailure"
FAIL_OPEN = "continue"
# The oldest Python every hook runs on: /usr/bin/python3 on macOS is 3.9.
PYTHON_FLOOR = (3, 9)
# How every POSIX hook command picks its interpreter: python3, then python, at every absolute PATH folder in order, the
# first that starts and is at least PYTHON_FLOOR. A Windows Store alias that only prints "Python was not found" and an
# older Python are passed over for the next match, and an empty or relative entry, which the project folder resolves,
# is never tried.
PYTHON_PICK = (
    'PY=$(IFS=:; set -f; for n in python3 python; do for d in $PATH; do case $d in (/*) "$d/$n" -S -E -c '
    f'"import sys; sys.exit(sys.version_info < ({PYTHON_FLOOR[0]}, {PYTHON_FLOOR[1]}))" >/dev/null 2>&1 '
    '&& printf %s "$d/$n" && exit 0 ;; esac; done; done; exit 1) && "$PY" -S -E '
)

MARKETPLACE_KEYS = frozenset({"name", "description", "owner", "repository", "homepage", "license"})
AUTHOR_KEYS = ("name", "email", "url")
HOOK_KEYS = frozenset({"name", "version", "description", "folder", "wiring"})
SERVER_KEYS = frozenset({"name", "version", "description", "block"})
BUNDLE_KEYS = frozenset({"name", "version", "category", "description", "dependencies", "agents", "skills"})


class PluginMapError(Exception):
    """The plugin map or a file it reads cannot be rendered."""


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
    def commands(self) -> list[tuple[str, str]]:
        """Every command the wiring runs, each with its event."""
        return [(event, str(handler["command"])) for event, groups in self.wiring.items() for group in groups for handler in group["hooks"]]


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
    skill_files: dict[str, tuple[str, ...]] = field(default_factory=dict)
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
    if not isinstance(value, dict) or value.get("type") != COMMAND_HANDLER or not isinstance(value.get("command"), str) or not value["command"].strip():
        raise PluginMapError(f"{where} takes handlers of type '{COMMAND_HANDLER}' with a 'command' only")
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


def skill_files_of(raw: object, path: pathlib.Path) -> dict[str, tuple[str, ...]]:
    """The 'skill_files' mapping: a skill name to the repository paths outside its folder it ships.

    Each path is relative to the repository root, written with forward
    slashes, and never climbs out of it.
    """
    value = raw.get("skill_files") if isinstance(raw, dict) else None
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise PluginMapError(f"{path} 'skill_files' must map a skill name to a list of paths")
    found: dict[str, tuple[str, ...]] = {}
    for skill, paths in value.items():
        names = _names(paths, f"{path} 'skill_files' of {skill!r}")
        for name in names:
            parts = pathlib.PurePosixPath(name).parts
            if not parts or name.startswith("/") or "\\" in name or ".." in parts or "." in parts:
                raise PluginMapError(f"{path} 'skill_files' of {skill!r} names {name!r}, which is not a plain path inside the repository")
        if not names:
            raise PluginMapError(f"{path} 'skill_files' of {skill!r} lists no path")
        found[str(skill)] = names
    return found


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
    return PluginMap(market, hooks, servers, bundles, skill_files_of(raw, path), repository)


def load_map(path: pathlib.Path) -> PluginMap:
    import yaml  # here, so the tag plan job can import the names above with no third-party package

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise PluginMapError(f"cannot read the plugin map {path}: {exc}") from exc
    return parse_map(raw, path)
