"""Tests for tools/plugin_tags.py, which lists the plugin release tags the Plugins workflow creates."""

import json
import subprocess

import check_tags
import plugin_tags
from tests.conftest import REPO_ROOT

DOCUMENT = {"plugins": [{"name": "python-patterns", "version": "1.2.0"}, {"name": "agent-python-pro", "version": "1.0.0"}]}


def test_every_plugin_version_gets_a_name_dash_dash_v_tag():
    assert plugin_tags.tag_names(DOCUMENT) == ["python-patterns--v1.2.0", "agent-python-pro--v1.0.0"]


def test_only_a_version_with_no_tag_is_listed():
    assert plugin_tags.missing(DOCUMENT, {"python-patterns--v1.1.0", "agent-python-pro--v1.0.0"}) == ["python-patterns--v1.2.0"]


def test_the_existing_tags_are_read_from_git(tmp_path):
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), *identity, "commit", "--quiet", "--allow-empty", "-m", "x"], check=True)
    for tag in ("core--v1.0.0", "v0.2.0"):
        subprocess.run(["git", "-C", str(tmp_path), "tag", tag], check=True)

    assert plugin_tags.existing_tags(tmp_path) == {"core--v1.0.0"}


def test_the_committed_marketplace_yields_one_tag_per_plugin(capsys):
    document = json.loads((REPO_ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))

    assert plugin_tags.main(["--all"]) == 0
    assert capsys.readouterr().out.splitlines() == plugin_tags.tag_names(document)
    assert len(set(plugin_tags.tag_names(document))) == len(document["plugins"])


import pytest  # noqa: E402


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param({"name": "Core", "version": "1.0.0"}, id="not-kebab"),
        pytest.param({"name": "core;rm", "version": "1.0.0"}, id="shell-character"),
        pytest.param({"name": "core", "version": "1.0"}, id="two-part-version"),
        pytest.param({"name": "core", "version": "1.0.0 --force"}, id="option-in-version"),
    ],
)
def test_a_plugin_whose_name_or_version_cannot_be_a_tag_is_refused(entry):
    with pytest.raises(ValueError, match="cannot be tagged"):
        plugin_tags.tag_names({"plugins": [entry]})


def test_the_command_line_exits_1_on_a_bad_entry(tmp_path, monkeypatch, capsys):
    marketplace = tmp_path / "marketplace.json"
    marketplace.write_text(json.dumps({"plugins": [{"name": "Bad Name", "version": "1.0.0"}]}), encoding="utf-8")
    monkeypatch.setattr(plugin_tags, "MARKETPLACE", marketplace)

    assert plugin_tags.main(["--all"]) == 1
    assert "cannot be tagged" in capsys.readouterr().err


def test_a_version_with_a_non_ascii_digit_is_refused():
    with pytest.raises(ValueError, match="cannot be tagged"):
        plugin_tags.tag_names({"plugins": [{"name": "core", "version": "1.0.1\u0661"}]})


def test_the_tag_lister_needs_no_third_party_package():
    # The tag plan job runs it with the runner's own python3, before any pip install
    import subprocess
    import sys

    from tests.conftest import REPO_ROOT

    probe = "import sys, builtins; real = builtins.__import__\n" \
        "def guard(name, *a, **k):\n    assert name != 'yaml', 'yaml imported'\n    return real(name, *a, **k)\n" \
        "builtins.__import__ = guard\nsys.path.insert(0, sys.argv[1])\nimport plugin_tags\n"
    result = subprocess.run([sys.executable, "-c", probe, str(REPO_ROOT / "tools")], capture_output=True, text=True)

    assert result.returncode == 0, result.stderr


def git(root, *args):
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    return subprocess.run(["git", "-C", str(root), *identity, *args], capture_output=True, text=True, check=True).stdout.strip()


def release(root, versions):
    """Commit a marketplace listing these plugin versions and return the commit."""
    path = root / ".claude-plugin" / "marketplace.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"plugins": [{"name": n, "version": v} for n, v in versions.items()]}), encoding="utf-8")
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "-m", "release")
    return git(root, "rev-parse", "HEAD")


def marketplace(root):
    return json.loads((root / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))


def edit(root, text):
    """Commit a change to a plugin's content that leaves the marketplace as it is, and return the commit."""
    path = root / "plugins" / "core" / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "-m", "edit")
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    git(tmp_path, "init", "--quiet", "--initial-branch=master", str(root))
    return root


def test_a_repository_with_no_tag_gets_the_tested_versions_at_the_tested_commit(repo):
    release(repo, {"core": "0.9.0"})
    head = release(repo, {"core": "1.0.0", "skill": "1.0.0"})

    assert plugin_tags.plan(repo, marketplace(repo)) == [f"core--v1.0.0@{head}", f"skill--v1.0.0@{head}"]


def test_a_version_raised_again_before_any_run_tagged_it_is_tagged_at_the_last_commit_that_shipped_it(repo):
    # Given a tagged release, then one push of three commits that raise core twice and add a plugin
    first = release(repo, {"core": "1.0.0"})
    git(repo, "tag", "core--v1.0.0", first)
    release(repo, {"core": "1.0.1"})
    last_before_raise = release(repo, {"core": "1.0.1", "skill": "1.0.0"})
    head = release(repo, {"core": "1.1.0", "skill": "1.0.0"})

    # When the run for the last commit plans its tags
    planned = plugin_tags.plan(repo, marketplace(repo))

    # Then the version raised again is tagged at the last commit that still listed it, the current ones at the head
    assert planned == [f"core--v1.0.1@{last_before_raise}", f"core--v1.1.0@{head}", f"skill--v1.0.0@{head}"]


def test_a_version_whose_content_changed_after_the_raise_is_tagged_at_the_finished_content(repo):
    # Given a tagged release, then a raise of core and a later commit on the same change that edits core's content
    first = release(repo, {"core": "1.0.0"})
    git(repo, "tag", "core--v1.0.0", first)
    release(repo, {"core": "1.0.1"})
    edit(repo, "half done\n")
    finished = edit(repo, "finished\n")
    release(repo, {"core": "1.0.2"})

    # When the plan runs
    planned = plugin_tags.plan(repo, marketplace(repo))

    # Then 1.0.1 is tagged at the second edit, the last content master held at that version
    assert f"core--v1.0.1@{finished}" in planned
    assert check_tags.tag_problems(repo, [check_tags.Tag("core--v1.0.1", finished)], "master") == []


def test_a_version_from_a_merged_branch_is_tagged_at_the_merge_master_held_never_on_the_branch(repo):
    # Given a tagged release, and a branch that raises core in two commits, merged into master with a merge commit
    first = release(repo, {"core": "1.0.0"})
    git(repo, "tag", "core--v1.0.0", first)
    git(repo, "checkout", "--quiet", "-b", "feature")
    release(repo, {"core": "1.0.1"})
    edit(repo, "branch work\n")
    git(repo, "checkout", "--quiet", "master")
    git(repo, "merge", "--quiet", "--no-ff", "-m", "merge feature", "feature")
    merge = git(repo, "rev-parse", "HEAD")

    # When the plan runs
    planned = plugin_tags.plan(repo, marketplace(repo))

    # Then the tag goes on the merge, the only commit of the change that was master's tip
    assert planned == [f"core--v1.0.1@{merge}"]


def test_a_version_the_history_walk_misses_is_still_tagged_at_the_tested_commit(repo, monkeypatch):
    # Given a branch forked before the oldest tag that adds a plugin, merged after the tag
    base = release(repo, {"core": "0.9.0"})
    git(repo, "checkout", "--quiet", "-b", "old-branch", base)
    release(repo, {"core": "0.9.0", "extra": "1.0.0"})
    git(repo, "checkout", "--quiet", "master")
    tagged = release(repo, {"core": "1.0.0"})
    git(repo, "tag", "core--v1.0.0", tagged)
    git(repo, "merge", "--quiet", "--no-ff", "-X", "theirs", "-m", "merge old-branch", "old-branch")
    release(repo, {"core": "1.0.0", "extra": "1.0.0"})
    head = git(repo, "rev-parse", "HEAD")
    monkeypatch.setattr(check_tags, "untagged_releases", lambda _root, _tags, _master: [])

    # When the history plan finds nothing, as a walk that misses the merged branch would
    planned = plugin_tags.plan(repo, marketplace(repo))

    # Then the tested marketplace still gets every missing tag, at the tested commit
    assert planned == [f"extra--v1.0.0@{head}"]


def test_the_plan_asks_for_exactly_the_tags_the_tag_check_reports_missing(repo):
    first = release(repo, {"core": "1.0.0", "skill": "1.0.0"})
    git(repo, "tag", "core--v1.0.0", first)
    release(repo, {"core": "1.0.1", "skill": "1.0.0"})
    release(repo, {"core": "1.0.2", "skill": "1.0.1"})
    missing = [line.split()[1].rstrip(":") for line in check_tags.missing_problems(repo, check_tags.plugin_tags(repo), "master")]

    planned = [entry.split("@")[0] for entry in plugin_tags.plan(repo, marketplace(repo))]

    assert sorted(planned) == sorted(missing) == ["core--v1.0.1", "core--v1.0.2", "skill--v1.0.0", "skill--v1.0.1"]


def test_a_fully_tagged_history_plans_nothing(repo):
    first = release(repo, {"core": "1.0.0"})
    git(repo, "tag", "core--v1.0.0", first)
    head = release(repo, {"core": "1.0.1"})
    git(repo, "tag", "core--v1.0.1", head)

    assert plugin_tags.plan(repo, marketplace(repo)) == []


def test_the_command_line_prints_each_planned_tag_with_its_commit(repo, monkeypatch, capsys):
    head = release(repo, {"core": "1.0.0"})
    monkeypatch.setattr(plugin_tags, "ROOT", repo)
    monkeypatch.setattr(plugin_tags, "MARKETPLACE", repo / ".claude-plugin" / "marketplace.json")

    assert plugin_tags.main([]) == 0
    assert capsys.readouterr().out == f"core--v1.0.0@{head}\n"
