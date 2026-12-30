#!/usr/bin/env python3
"""Check every plugin release tag against the marketplace on master. Never writes anything.

The Plugins workflow tags each plugin version `<name>--v<version>` at the
newest master commit that still ships it, and Claude Code resolves a dependency's
version range against those tags
(https://code.claude.com/docs/en/plugins/dependencies, "Tag plugin releases
for version resolution"). A tag that moved, or one that was deleted, would
make it install something master never shipped, so this check fails on:

- a tag that is not `<name>--v<version>`;
- a tag whose commit is not on master;
- a tag whose commit's committed .claude-plugin/marketplace.json does not list
  plugin `<name>` at exactly `<version>`;
- a missing tag: a version master's marketplace held at or after the oldest
  tagged commit, for a plugin master still lists at that version or a higher
  one, that has no tag. Versions master moved past before the first tag was
  ever pushed were never tagged and are not asked for.

A GitHub tag ruleset on `*--v*` that lets only GitHub Actions create a tag and
nobody update or delete one is the prevention. The Plugin tags workflow runs
this check on every tag push, every tag deletion and every manual run, as the
detection.

Usage:
  python tools/check_tags.py                      check against origin/master
  python tools/check_tags.py --master <ref>       check against another master ref

Exit codes: 0 every tag matches, 1 one or more do not, 2 git cannot be read.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys
from dataclasses import dataclass

from plugin_model import KEBAB, MARKETPLACE_FILE, SEMVER

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_MASTER = "origin/master"
TAG_SEPARATOR = "--v"
TAG_PATTERN = re.compile(rf"({KEBAB.pattern}){re.escape(TAG_SEPARATOR)}({SEMVER.pattern})", re.ASCII)


class TagCheckError(Exception):
    """git could not be read."""


@dataclass(frozen=True, slots=True)
class Tag:
    name: str
    commit: str


def git(root: pathlib.Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=check)
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = exc.stderr.strip() if isinstance(exc, subprocess.CalledProcessError) else str(exc)
        raise TagCheckError(f"git {' '.join(args)} failed: {detail}") from exc


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def plugin_tags(root: pathlib.Path) -> list[Tag]:
    """Every tag holding the separator, with the commit it points at."""
    listed = git(root, "for-each-ref", "--format=%(refname:strip=2)", f"refs/tags/*{TAG_SEPARATOR}*").stdout.split()
    return [Tag(name, git(root, "rev-parse", "--verify", "--end-of-options", f"refs/tags/{name}^{{commit}}").stdout.strip()) for name in listed]


def listed_versions(root: pathlib.Path, commit: str) -> dict[str, str]:
    """Plugin name to version in the marketplace a commit commits, empty when it commits none."""
    shown = git(root, "show", f"{commit}:{MARKETPLACE_FILE}", check=False)
    if shown.returncode != 0:
        return {}
    try:
        return {str(entry["name"]): str(entry["version"]) for entry in json.loads(shown.stdout)["plugins"]}
    except (ValueError, KeyError, TypeError) as exc:
        raise TagCheckError(f"the marketplace at {commit[:12]} cannot be read: {exc}") from exc


def on_master(root: pathlib.Path, commit: str, master: str) -> bool:
    return git(root, "merge-base", "--is-ancestor", commit, master, check=False).returncode == 0


def tag_problems(root: pathlib.Path, tags: list[Tag], master: str) -> list[str]:
    """Every tag that does not name a version master shipped at its commit."""
    problems = []
    for tag in tags:
        match = TAG_PATTERN.fullmatch(tag.name)
        if not match:
            problems.append(f"tag {tag.name}: not <name>--v<version>")
        elif not on_master(root, tag.commit, master):
            problems.append(f"tag {tag.name}: points at {tag.commit[:12]}, which is not on {master}")
        elif (listed := listed_versions(root, tag.commit).get(match.group(1))) != match.group(2):
            shown = f"lists {match.group(1)} at {listed}" if listed else f"does not list {match.group(1)}"
            problems.append(f"tag {tag.name}: the marketplace at {tag.commit[:12]} {shown}")
    return problems


@dataclass(frozen=True, slots=True)
class Release:
    """One plugin version master shipped, as its tag name, and the newest commit of master whose marketplace lists it."""

    name: str
    version: str
    commit: str

    @property
    def tag(self) -> str:
        return f"{self.name}{TAG_SEPARATOR}{self.version}"


def first_parent_chain(root: pathlib.Path, oldest: str, master: str) -> list[str]:
    """Every commit that was master's tip, oldest first, from the first one that holds the oldest tagged commit."""
    chain = git(root, "rev-list", "--first-parent", "--reverse", master).stdout.split()
    if oldest in chain:
        return chain[chain.index(oldest):]
    descendants = set(git(root, "rev-list", "--ancestry-path", f"{oldest}..{master}").stdout.split())
    return [commit for commit in chain if commit in descendants]


def marketplace_blobs(root: pathlib.Path, commits: list[str]) -> list[str | None]:
    """The object of each commit's committed marketplace, None where a commit has none, read in one git call."""
    lines = "".join(f"{commit}:{MARKETPLACE_FILE}\n" for commit in commits)
    try:
        listed = subprocess.run(["git", "-C", str(root), "cat-file", "--batch-check=%(objectname) %(objecttype)"], input=lines, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise TagCheckError(f"git cat-file failed: {exc}") from exc
    return [line.split()[0] if line.endswith(" blob") else None for line in listed.stdout.splitlines()]


def shipped_since(root: pathlib.Path, oldest: str, master: str) -> dict[tuple[str, str], str]:
    """Every plugin version master's marketplace held at the oldest tagged commit or after it, with the newest commit
    that was master's tip and still held it: master itself for a version it lists, the last commit before the raise
    for one it moved past."""
    chain = first_parent_chain(root, oldest, master)
    versions_of: dict[str | None, dict[str, str]] = {None: {}}
    newest: dict[tuple[str, str], str] = {}
    for commit, blob in zip(chain, marketplace_blobs(root, chain), strict=True):
        if blob not in versions_of:
            versions_of[blob] = listed_versions(root, commit)
        for pair in versions_of[blob].items():
            newest[pair] = commit
    return newest


def untagged_releases(root: pathlib.Path, tags: list[Tag], master: str) -> list[Release]:
    """Every version that should have a tag and has none, each at the newest commit of master that shipped it.

    That is a version master's marketplace listed at the oldest tagged commit or after it, of a plugin master still
    lists at that version or a higher one. A repository with no valid tag on master asks for none.
    """
    tagged = [tag for tag in tags if TAG_PATTERN.fullmatch(tag.name) and on_master(root, tag.commit, master)]
    if not tagged:
        return []
    tagged_commits = {tag.commit for tag in tagged}
    history = git(root, "rev-list", "--topo-order", "--reverse", master).stdout.split()
    oldest = next(commit for commit in history if commit in tagged_commits)
    current = listed_versions(root, master)
    names = {tag.name for tag in tags}
    releases = [
        Release(name, version, commit)
        for (name, version), commit in sorted(shipped_since(root, oldest, master).items())
        if name in current and version_key(version) <= version_key(current[name])
    ]
    return [release for release in releases if release.tag not in names]


def missing_problems(root: pathlib.Path, tags: list[Tag], master: str) -> list[str]:
    """Every version that should have kept its tag and has none."""
    current = listed_versions(root, master)
    return [
        f"tag {release.tag}: missing, though {master} shipped {release.name} {release.version} after the first tag and lists it at {current[release.name]}"
        for release in untagged_releases(root, tags, master)
    ]


def check(root: pathlib.Path, master: str) -> list[str]:
    tags = plugin_tags(root)
    return tag_problems(root, tags, master) + missing_problems(root, tags, master)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check every plugin release tag against the marketplace on master.")
    parser.add_argument("--master", default=DEFAULT_MASTER, help=f"the master ref, default {DEFAULT_MASTER}")
    args = parser.parse_args(argv)
    try:
        git(ROOT, "rev-parse", "--verify", f"{args.master}^{{commit}}")
        problems = check(ROOT, args.master)
        count = len(plugin_tags(ROOT))
    except TagCheckError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 2
    for problem in problems:
        print(f"::error::{problem}")
    print(f"Checked {count} plugin tags against {args.master}. Violations: {len(problems)}.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
