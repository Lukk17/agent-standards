#!/usr/bin/env python3
"""List the release tag of every plugin version master shipped that has no tag yet, with the commit that shipped it.

Each plugin in .claude-plugin/marketplace.json is tagged the way Claude Code
resolves a dependency's version range: "Tag each release as
`<plugin-name>--v<version>`", and for a plugin listed by a relative path the
tags go on "the marketplace repository, so the marketplace maintainer creates
the tags" (https://code.claude.com/docs/en/plugins/dependencies, "Tag plugin
releases for version resolution"). The Plugins workflow creates the tags this
prints on every push to master and on a manual run there, so a version is
tagged once, at the newest commit that was master's tip and still shipped it,
so the tag holds the version's finished content. The plan reads master's
history through tools/check_tags.py, not only the tested commit, so a version
a later commit raised again before any run tagged it, inside a push of several
commits or behind a failed run, still gets its tag. A repository with no
plugin tag on master yet tags the versions of the tested commit there.

Usage:
  python tools/plugin_tags.py              print every missing tag as <tag>@<commit>, one per line
  python tools/plugin_tags.py --all        print the tag of every plugin version
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys

import check_tags
from plugin_model import KEBAB, SEMVER

ROOT = pathlib.Path(__file__).resolve().parents[1]
MARKETPLACE = ROOT / ".claude-plugin" / "marketplace.json"
TAG_SEPARATOR = "--v"


def tag_names(document: dict) -> list[str]:
    """The tag of every plugin version the marketplace lists, in marketplace order.

    Raises:
        ValueError: a name is not kebab-case or a version not MAJOR.MINOR.PATCH,
            so it could not be one safe tag name.
    """
    tags = []
    for entry in document["plugins"]:
        name, version = entry.get("name"), entry.get("version")
        if not (isinstance(name, str) and KEBAB.fullmatch(name) and isinstance(version, str) and SEMVER.fullmatch(version)):
            raise ValueError(f"plugin {name!r} at version {version!r} cannot be tagged: the name must be kebab-case and the version MAJOR.MINOR.PATCH")
        tags.append(f"{name}{TAG_SEPARATOR}{version}")
    return tags


def missing(document: dict, existing: set[str]) -> list[str]:
    """The tags of the marketplace that are not among the existing ones."""
    return [tag for tag in tag_names(document) if tag not in existing]


def existing_tags(root: pathlib.Path) -> set[str]:
    listed = subprocess.run(
        ["git", "-C", str(root), "tag", "--list", f"*{TAG_SEPARATOR}*"], capture_output=True, text=True, check=True
    )
    return set(listed.stdout.split())


def plan(root: pathlib.Path, document: dict, master: str = "HEAD") -> list[str]:
    """Every tag to create, as <tag>@<commit>: each untagged version master shipped, at the newest commit of master
    that shipped it, and every untagged version the tested marketplace lists that the history missed, at the tested
    commit.

    A repository with no plugin tag on master yet gets the tag of each version the tested marketplace lists, at the
    tested commit.

    Raises:
        ValueError: a name or version cannot be one safe tag name.
        check_tags.TagCheckError: git cannot be read.
    """
    head = check_tags.git(root, "rev-parse", "--verify", f"{master}^{{commit}}").stdout.strip()
    tags = check_tags.plugin_tags(root)
    if not any(check_tags.TAG_PATTERN.fullmatch(tag.name) and check_tags.on_master(root, tag.commit, head) for tag in tags):
        return [f"{tag}@{head}" for tag in missing(document, existing_tags(root))]
    releases = check_tags.untagged_releases(root, tags, head)
    tag_names({"plugins": [{"name": release.name, "version": release.version} for release in releases]})
    planned = [f"{release.tag}@{release.commit}" for release in releases]
    seen = {release.tag for release in releases}
    return planned + [f"{tag}@{head}" for tag in missing(document, existing_tags(root)) if tag not in seen]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="List plugin release tags that do not exist yet.")
    parser.add_argument("--all", action="store_true", help="list every plugin version's tag, existing or not")
    args = parser.parse_args(argv)
    document = json.loads(MARKETPLACE.read_text(encoding="utf-8"))
    try:
        tags = tag_names(document) if args.all else plan(ROOT, document)
    except (ValueError, check_tags.TagCheckError) as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1
    sys.stdout.write("".join(f"{tag}\n" for tag in tags))
    return 0


if __name__ == "__main__":
    sys.exit(main())
