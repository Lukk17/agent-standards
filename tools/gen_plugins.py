#!/usr/bin/env python3
"""Render the Claude Code plugin marketplace from tools/plugins.yaml and the items' own files.

Source of truth:  tools/plugins.yaml               hooks with their wiring, servers and bundles, each with its version
                  .agents/skills/<name>/SKILL.md    one skill plugin each, version in metadata.version
                  subagents/<name>.md               one agent-<name> plugin each, version in version
Generated:        .claude-plugin/marketplace.json   committed, checked by --check in CI
                  .claude/settings.json             the same, never shipped to a consumer

Every plugin points at files that already sit in the repository, so no plugin
file is ever copied into it:

- a skill plugin is the skill folder itself, `./.agents/skills/<skill>`, with
  SKILL.md at the plugin root, which installs that one skill;
- an agent plugin is the agent's own folder of the generated Claude Code tree,
  `./.claude/agents/<name>`, with `strict: false` and an `agents` list naming
  the file, and the skills it preloads as its dependencies;
- a hook plugin is the hook's folder, `./.agents/hooks/<hook>`, with the
  wiring of its map entry inline, each command starting in the session's
  project and running the script from `${CLAUDE_PLUGIN_ROOT}`;
- a server plugin and a bundle point at `./.claude-plugin` and carry nothing
  but their entry: the server block of the map inline, or the plugin names a
  bundle installs as dependencies.

Every entry also carries the listing fields a plugin manifest documents
(https://code.claude.com/docs/en/plugins/manifest-reference, "Fields"):
`author`, `homepage`, `repository` and `license` from the `marketplace` block
of the map, and `keywords` naming the kind of plugin, the bundle that holds it
and the item. `tags`, which the marketplace reference lists for search
(https://code.claude.com/docs/en/plugins/marketplace-reference, "Plugin
entries"), repeats the keywords.

A marketplace entry with no plugin.json "is the manifest regardless of
`strict`" (https://code.claude.com/docs/en/plugins/marketplace-reference,
"How an entry combines with plugin.json"), so no plugin.json is ever written
and each version is stated once, in its entry. Claude Code keeps a user on the
cached copy until that string changes
(https://code.claude.com/docs/en/plugins/loading, "How Claude Code computes the
version"), which is why tools/check_versions.py makes every change raise it.

The repository's own .claude/settings.json is rendered from the same map: it
names the marketplace by its GitHub repository, the source a consumer install
records, and switches on at project scope every plugin with files that the
names in repository_plugins pull in, so this repository's own sessions take
their skills, subagents, hooks and servers from the marketplace like a
consumer's (https://code.claude.com/docs/en/settings, "enabledPlugins" and
"extraKnownMarketplaces"). A contributor tests an edit before release with
claude --plugin-dir on the working copy, as CONTRIBUTING.md shows.

Usage:
  python tools/gen_plugins.py            write both files
  python tools/gen_plugins.py --check    exit 1 when a committed file is stale
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

import yaml

import gen_subagents
from plugin_map_rules import check_map, dependency_closure, dependency_graph, find_cycle, plugin_names, repository_plugins, shared_skills
from plugin_model import (  # noqa: F401, the names tools/check_versions.py and the tests read from here
    AGENT_CATEGORY, AGENT_PREFIX, ALL, AUTHOR_KEYS, Agent, BUNDLE, BUNDLE_CATEGORIES, BUNDLE_KEYS, Bundle, CLAUDE_AGENTS_DIR,
    CORE, DEVELOPMENT, DOMAIN_CATEGORIES, ENTRY_ONLY_SOURCE, GITHUB_REPOSITORY, HOOKS_ALL,
    HOOKS_DIR, HOOK_CATEGORY, HOOK_FOLDER, HOOK_KEYS, HOOK_PREFIX, HOST, Hook, KEBAB, MAP_FILE,
    MARKETPLACE_FILE, MARKETPLACE_KEYS, PROJECT_SETTINGS_FILE, MCP_ALL, MCP_CATEGORY, MCP_PREFIX, PLUGIN_SCRIPT, PROJECT_SCRIPT,
    PROJECT_START, PYTHON_FLOOR, PYTHON_PICK, FAILURE_FIELD, FAIL_OPEN, PluginMap, PluginMapError, ROOT_DISCOVERED, ROOT_SOURCE, SEMVER, skill_files_of, SERVER_KEYS, SKILLS_DIR, SKILL_CATEGORY, SUBAGENTS_DIR, Server,
    Skill, Sources,
    load_map, parse_map, _version,
)

ROOT = pathlib.Path(__file__).resolve().parents[1]

__all__ = [
    "check_map", "dependency_closure", "dependency_graph", "entries", "find_cycle", "load_sources",
    "marketplace", "owned_paths", "plugin_names", "project_settings", "render_text", "repository_plugins", "shared_skills",
]


def front_matter(path: pathlib.Path) -> dict:
    """The YAML front matter of a manifest, as a mapping."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PluginMapError(f"cannot read {path}: {exc}") from exc
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not match:
        raise PluginMapError(f"{path} has no front matter")
    try:
        data = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        raise PluginMapError(f"{path} front matter is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise PluginMapError(f"{path} front matter is not a mapping")
    return data


def load_skills(root: pathlib.Path) -> dict[str, Skill]:
    """Every skill folder, with the version and description its SKILL.md declares."""
    skills: dict[str, Skill] = {}
    for manifest in sorted((root / SKILLS_DIR).glob("*/SKILL.md")):
        data = front_matter(manifest)
        metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
        version = _version(metadata.get("version"), f"{manifest} metadata.version")
        skills[manifest.parent.name] = Skill(manifest.parent.name, version, str(data.get("description", "")).strip())
    return skills


def load_agents(root: pathlib.Path, skills: set[str]) -> dict[str, Agent]:
    """Every canonical subagent, parsed and validated the way gen_subagents does."""
    agents: dict[str, Agent] = {}
    for path in sorted((root / SUBAGENTS_DIR).glob("*.md")):
        data, _body = gen_subagents.parse(path, skills)
        version = _version(data.get("version"), f"{path} version")
        agents[data["name"]] = Agent(data["name"], version, data["description"].strip(), tuple(data.get("skills") or ()))
    return agents


def load_sources(root: pathlib.Path = ROOT, map_path: pathlib.Path | None = None) -> Sources:
    """Read every input of the marketplace from one repository root."""
    plugin_map = load_map(map_path or root / MAP_FILE)
    skills = load_skills(root)
    return Sources(
        root=root,
        plugin_map=plugin_map,
        skills=skills,
        agents=load_agents(root, set(skills)),
    )


def _source(path: pathlib.PurePosixPath) -> str:
    return f"./{path}"


def listing(market: dict[str, object], *keywords: str | None) -> dict[str, object]:
    """The listing fields every entry carries: who publishes it, where it lives, and the words it is found by.

    The keywords keep their order and lose repeats and gaps, so a bundle whose
    category is its kind, or an item no bundle holds, names each word once.
    """
    words = list(dict.fromkeys(word for word in keywords if word))
    owner = market["owner"]
    return {
        "author": {key: owner[key] for key in AUTHOR_KEYS if key in owner},
        "homepage": market["homepage"],
        "repository": market["repository"],
        "license": market["license"],
        "keywords": words,
        "tags": words,
    }


def bundle_entry(bundle: Bundle, market: dict[str, object]) -> dict[str, object]:
    return {
        "name": bundle.name,
        "source": ENTRY_ONLY_SOURCE,
        "version": bundle.version,
        "description": bundle.description,
        "category": bundle.category,
        **listing(market, BUNDLE, bundle.category, bundle.name),
        "dependencies": list(bundle.members),
    }


def agent_entry(agent: Agent, market: dict[str, object], bundle: str | None) -> dict[str, object]:
    entry: dict[str, object] = {
        "name": AGENT_PREFIX + agent.name,
        "source": _source(CLAUDE_AGENTS_DIR / agent.name),
        "strict": False,
        "version": agent.version,
        "description": agent.description,
        "category": AGENT_CATEGORY,
        **listing(market, AGENT_CATEGORY, bundle, agent.name),
        "agents": [f"./{agent.name}.md"],
    }
    if agent.skills:
        entry["dependencies"] = list(agent.skills)
    return entry


def skill_entry(skill: Skill, market: dict[str, object], bundle: str | None, files: tuple[str, ...] = ()) -> dict[str, object]:
    """One skill's entry. A skill that ships files from outside its folder ships from the marketplace root.

    Claude Code copies a plugin's source folder into its cache and nothing
    outside it, so such a skill's source is the root, and its 'skills' list
    loads that one skill and nothing else from it.
    """
    entry: dict[str, object] = {
        "name": skill.name,
        "source": ROOT_SOURCE if files else _source(SKILLS_DIR / skill.name),
        "version": skill.version,
        "description": skill.description,
        "category": SKILL_CATEGORY,
        **listing(market, SKILL_CATEGORY, bundle, skill.name),
    }
    if files:
        entry["skills"] = [_source(SKILLS_DIR / skill.name)]
    return entry


def hook_entry(hook: Hook, market: dict[str, object]) -> dict[str, object]:
    return {
        "name": hook.plugin,
        "source": _source(HOOKS_DIR / hook.folder),
        "version": hook.version,
        "description": hook.description,
        "category": HOOK_CATEGORY,
        **listing(market, HOOK_CATEGORY, hook.name),
        "hooks": hook.wiring,
    }


def server_entry(server: Server, market: dict[str, object]) -> dict[str, object]:
    return {
        "name": server.plugin,
        "source": ENTRY_ONLY_SOURCE,
        "version": server.version,
        "description": server.description,
        "category": MCP_CATEGORY,
        **listing(market, MCP_CATEGORY, server.name),
        "mcpServers": {server.name: server.block},
    }


def bundle_of(bundles: tuple[Bundle, ...], attribute: str) -> dict[str, str]:
    """The development or host bundle that holds each skill or each subagent, by item name."""
    return {item: bundle.name for bundle in bundles if bundle.category in DOMAIN_CATEGORIES for item in getattr(bundle, attribute)}


def entries(sources: Sources) -> list[dict[str, object]]:
    """Every marketplace entry: bundles, then agents, skills, hooks and servers, each in a stable order."""
    plugin_map = sources.plugin_map
    market = plugin_map.marketplace
    agent_bundle = bundle_of(plugin_map.bundles, "agents")
    skill_bundle = bundle_of(plugin_map.bundles, "skills")
    return [
        *(bundle_entry(bundle, market) for bundle in plugin_map.bundles),
        *(agent_entry(agent, market, agent_bundle.get(agent.name)) for agent in sources.agents.values()),
        *(skill_entry(skill, market, skill_bundle.get(skill.name), plugin_map.skill_files.get(skill.name, ())) for skill in sources.skills.values()),
        *(hook_entry(hook, market) for hook in plugin_map.hooks),
        *(server_entry(server, market) for server in plugin_map.servers),
    ]


def marketplace(sources: Sources) -> dict[str, object]:
    """The whole marketplace document, after checking the map.

    Raises:
        PluginMapError: the map breaks one of its rules.
    """
    if problems := check_map(sources):
        raise PluginMapError("the plugin map breaks its rules:\n  " + "\n  ".join(problems))
    market = sources.plugin_map.marketplace
    document: dict[str, object] = {"name": market["name"], "owner": market["owner"]}
    if "description" in market:
        document["description"] = market["description"]
    document["plugins"] = entries(sources)
    return document


def owned_paths(entry: dict[str, object], skill_files: dict[str, tuple[str, ...]] | None = None) -> list[pathlib.PurePosixPath]:
    """The repository paths whose content an entry ships, besides the entry itself.

    A skill, an agent and a hook ship their source folder, and an agent also
    the canonical file its folder is generated from. A skill that ships from
    the marketplace root owns the skill folders its entry lists and the paths
    skill_files of the plugin map names for it, never the whole root. A server
    and a bundle point at the marketplace folder and ship nothing but their
    entry.
    """
    source = str(entry["source"])
    if source == ENTRY_ONLY_SOURCE:
        return []
    if source == ROOT_SOURCE:
        listed = [pathlib.PurePosixPath(str(path).removeprefix("./")) for path in entry.get("skills") or ()]
        return listed + [pathlib.PurePosixPath(path) for path in (skill_files or {}).get(str(entry["name"]), ())]
    paths = [pathlib.PurePosixPath(source.removeprefix("./"))]
    if entry.get("category") == AGENT_CATEGORY:
        paths.append(SUBAGENTS_DIR / (str(entry["name"]).removeprefix(AGENT_PREFIX) + ".md"))
    return paths


def render_text(document: dict[str, object]) -> str:
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def project_settings(sources: Sources) -> dict[str, object]:
    """This repository's own .claude/settings.json: its marketplace on GitHub and the plugins its sessions switch on."""
    market = sources.plugin_map.marketplace
    repository = str(market["repository"]).removeprefix("https://github.com/").rstrip("/")
    return {
        "enabledPlugins": {f"{name}@{market['name']}": True for name in repository_plugins(sources)},
        "extraKnownMarketplaces": {str(market["name"]): {"source": {"source": "github", "repo": repository}}},
    }


def rendered(sources: Sources) -> dict[pathlib.PurePosixPath, str]:
    """Every file the generator writes, by its path in the repository, after checking the map.

    Raises:
        PluginMapError: the map breaks one of its rules.
    """
    return {MARKETPLACE_FILE: render_text(marketplace(sources)), PROJECT_SETTINGS_FILE: render_text(project_settings(sources))}


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    check = "--check" in args
    try:
        files = rendered(load_sources(ROOT))
    except PluginMapError as exc:
        sys.exit(f"ERROR {exc}")
    count = len(json.loads(files[MARKETPLACE_FILE])["plugins"])
    enabled = len(json.loads(files[PROJECT_SETTINGS_FILE])["enabledPlugins"])
    stale = [path for path, text in files.items() if not (ROOT / path).is_file() or (ROOT / path).read_text(encoding="utf-8") != text]
    if check:
        if stale:
            sys.exit(f"STALE: {', '.join(map(str, stale))} does not match its sources. Run `python tools/gen_plugins.py` and commit")
        print(f"ok: {MARKETPLACE_FILE} lists {count} plugins, {PROJECT_SETTINGS_FILE} switches on {enabled}, and both are up to date")
        return
    for path in stale:
        target = ROOT / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(files[path], encoding="utf-8")
    print(f"done: {count} plugins -> {MARKETPLACE_FILE}, {enabled} switched on -> {PROJECT_SETTINGS_FILE}")


if __name__ == "__main__":
    main()
