"""Tests for quality_loop/loop.py in the quality-loop tools: which tool runs when, with which arguments.

The tool environments are replaced by fixed paths and every command goes to a RecordingRunner, so these cases pin
the order and the arguments of the runs without starting a tool.
"""

import subprocess
from pathlib import Path

import pytest
from tests.quality_loop_support import RecordingRunner, git_project, write

from quality_loop import environments, loop
from quality_loop.host import Host

POSIX = Host(windows=False)
WINDOWS = Host(windows=True)
TOOLS = Path(".agents/skills/quality-loop/tools")


@pytest.fixture(autouse=True)
def ready_tool_environments(monkeypatch):
    monkeypatch.setattr(
        environments, "ready_tools", lambda _tools, _host, _run, _say: {tool: Path(f"/envs/{tool}/python") for tool in environments.TOOLS}
    )
    monkeypatch.setattr(loop.prepare, "git_ignores", lambda _root, _folder: True)


def session(root, runner, host=POSIX, said=None):
    return loop.Session(root=root, tools_dir=root / TOOLS, host=host, run=runner, say=(said if said is not None else []).append)


def python_project(root):
    write(root, "pyproject.toml", "[tool.pytest.ini_options]\n")
    write(root, ".venv/bin/python")
    write(root, ".venv/Scripts/python.exe")
    write(root, "src/app.py")


def gradle_project(root):
    write(root, "build.gradle", "plugins { id 'java' }\n")
    write(root, "src/main/java/App.java")


def writes_jacoco(argv, cwd):
    """Answer like Gradle: the report command leaves a JaCoCo XML where the tools read it."""
    if "--coverage-command" in argv and "jacocoTestReport" in argv[argv.index("--coverage-command") + 1]:
        write(cwd, "target/site/jacoco/jacoco.xml", "<report/>")
    return 0


def test_measure_on_python_runs_each_tool_once_in_full_and_never_with_changed(tmp_path):
    python_project(tmp_path)
    runner = RecordingRunner()

    code = loop.measure(session(tmp_path, runner))

    assert code == loop.SUCCESS
    assert runner.tool_runs("crapper") == [[]]
    assert runner.tool_runs("dryer") == [[]]
    assert runner.tool_runs("mutator") == [["--reuse-coverage"]]
    assert not any("--changed" in command for command in runner.commands)


def test_surviving_mutants_are_data_for_measure_and_a_status_for_mutate(tmp_path):
    python_project(tmp_path)

    def survivors(argv, _cwd):
        return loop.MUTATOR_SURVIVED if "mutator" in argv else 0

    git_project(tmp_path)

    assert loop.measure(session(tmp_path, RecordingRunner(survivors))) == loop.SUCCESS
    assert loop.mutate(session(tmp_path, RecordingRunner(survivors)), changed=True) == loop.SURVIVED


def test_a_failed_mutator_baseline_fails_the_run(tmp_path):
    python_project(tmp_path)

    def baseline_fails(argv, _cwd):
        return 2 if "mutator" in argv else 0

    assert loop.mutate(session(tmp_path, RecordingRunner(baseline_fails)), changed=False) == loop.FAILED


def test_gradle_gets_the_report_block_and_the_wrapper_commands(tmp_path):
    gradle_project(tmp_path)
    said = []
    runner = RecordingRunner(writes_jacoco)

    code = loop.measure(session(tmp_path, runner, said=said))

    assert code == loop.SUCCESS
    assert "Added the JaCoCo report block to build.gradle. Commit it on its own." in said
    assert runner.tool_runs("crapper") == [["--coverage-command", "gradle --no-daemon test jacocoTestReport"]]
    assert runner.tool_runs("mutator") == [
        ["--reuse-coverage", "--test-command", "gradle --no-daemon -q --offline --rerun-tasks test", "--timeout-factor", "30"]
    ]


def test_a_stale_gradle_report_is_removed_and_a_missing_new_one_fails_the_measure(tmp_path):
    gradle_project(tmp_path)
    stale = write(tmp_path, "target/site/jacoco/jacoco.xml", "<old/>")
    said = []

    code = loop.measure(session(tmp_path, RecordingRunner(), said=said))

    assert code == loop.FAILED
    assert not stale.exists()
    assert any(message.startswith("No java coverage report was written") for message in said)


def test_two_languages_where_one_needs_the_wrappers_commands_run_once_per_language(tmp_path):
    python_project(tmp_path)
    gradle_project(tmp_path)
    runner = RecordingRunner(writes_jacoco)

    code = loop.measure(session(tmp_path, runner))

    assert code == loop.SUCCESS
    assert runner.tool_runs("crapper") == [
        ["--coverage-command", "gradle --no-daemon test jacocoTestReport", ".java"],
        [".py"],
        ["--use-existing-coverage"],
    ]
    assert runner.tool_runs("dryer") == [[]]
    assert runner.tool_runs("mutator") == [
        ["--reuse-coverage", "--test-command", "gradle --no-daemon -q --offline --rerun-tasks test", "--timeout-factor", "30", ".java"],
        ["--reuse-coverage", ".py"],
    ]


def test_mutate_changed_produces_its_own_coverage_with_the_wrappers_command(tmp_path):
    gradle_project(git_project(tmp_path))
    runner = RecordingRunner()

    loop.mutate(session(tmp_path, runner), changed=True)

    assert runner.tool_runs("crapper") == []
    assert runner.walked("mutator") == [[]]
    assert runner.tool_runs("mutator") == [
        [
            "--coverage-command",
            "gradle --no-daemon test jacocoTestReport",
            "--test-command",
            "gradle --no-daemon -q --offline --rerun-tasks test",
            "--timeout-factor",
            "30",
            str(tmp_path.resolve() / "src" / "main" / "java" / "App.java"),
        ]
    ]


def test_on_windows_mutator_starts_through_the_process_group_shim(tmp_path):
    python_project(tmp_path)
    runner = RecordingRunner(lambda argv, cwd: write(cwd, "target/coverage/python/lcov.info") and 0)

    loop.measure(session(tmp_path, runner, host=WINDOWS))

    (mutator,) = [command for command in runner.commands if command[0] == "/envs/mutator/python"]
    assert mutator[1] == str(tmp_path / TOOLS / "quality_loop" / "mutator_windows.py")
    assert "--test-command" in mutator


def test_without_symlinks_mutator_is_skipped_with_the_developer_mode_fix(tmp_path, monkeypatch):
    python_project(tmp_path)

    def refuse(_target, _link):
        raise OSError("[WinError 1314] A required privilege is not held by the client")

    monkeypatch.setattr(loop.os, "symlink", refuse)
    said = []
    runner = RecordingRunner()

    code = loop.measure(session(tmp_path, runner, said=said))

    assert code == loop.FAILED
    assert runner.tool_runs("mutator") == []
    assert any("Developer Mode" in message and "WinError 1314" in message for message in said)


def test_a_project_with_no_supported_language_runs_nothing(tmp_path):
    write(tmp_path, "src/Main.kt")
    said = []
    runner = RecordingRunner()

    assert loop.measure(session(tmp_path, runner, said=said)) == loop.SUCCESS
    assert runner.commands == []
    assert said[0].startswith("No Clojure, Go, Java, JavaScript, Python, Rust or TypeScript source")


def test_a_failed_crapper_fails_the_measure(tmp_path):
    python_project(tmp_path)

    def crapper_fails(argv, _cwd):
        return 1 if "crapper" in argv else 0

    assert loop.measure(session(tmp_path, RecordingRunner(crapper_fails))) == loop.FAILED


def test_a_missing_report_in_a_per_language_run_fails_the_measure(tmp_path):
    python_project(tmp_path)
    gradle_project(tmp_path)
    runner = RecordingRunner()

    assert loop.measure(session(tmp_path, runner)) == loop.FAILED
    assert runner.tool_runs("crapper")[-1] == ["--use-existing-coverage"]


def test_a_maven_project_never_gets_a_gradle_build_file(tmp_path):
    write(tmp_path, "pom.xml", "<project/>")
    write(tmp_path, "src/main/java/App.java")
    write(tmp_path, "tools/helper.py")
    write(tmp_path, ".venv/bin/python")

    loop.measure(session(tmp_path, RecordingRunner()))

    assert not (tmp_path / "build.gradle").exists()


def test_a_gradle_build_file_that_is_not_utf8_stops_the_run_before_any_tool(tmp_path):
    (tmp_path / "build.gradle").write_bytes(b"// caf\xe9\nplugins { id 'java' }\n")
    write(tmp_path, "src/main/java/App.java")
    said = []
    runner = RecordingRunner()

    assert loop.measure(session(tmp_path, runner, said=said)) == loop.FAILED
    assert runner.commands == []
    assert any("build.gradle is not UTF-8" in line and "Nothing was measured" in line for line in said)


def agent_folders(root):
    """The folders agents read their skills, subagents and settings from, each holding Python the tools would measure."""
    for folder in (".agents/skills/quality-loop/tools/crapper", ".claude/hooks", ".opencode", ".kilo", ".codex", ".github/agents"):
        write(root, f"{folder}/tool.py")


def test_every_tool_walks_the_project_without_the_agent_folders(tmp_path):
    python_project(tmp_path)
    agent_folders(tmp_path)
    write(tmp_path, ".github/scripts/release.py")
    write(tmp_path, "main.py")
    write(tmp_path, "README.md")
    runner = RecordingRunner()

    assert loop.measure(session(tmp_path, runner)) == loop.SUCCESS

    walked = [".github/scripts", "main.py", "src"]
    assert runner.walked("crapper") == runner.walked("dryer") == runner.walked("mutator") == [walked]


def test_every_run_of_a_per_language_measure_walks_the_same_paths(tmp_path):
    python_project(tmp_path)
    gradle_project(tmp_path)
    agent_folders(tmp_path)

    runner = RecordingRunner(writes_jacoco)
    loop.measure(session(tmp_path, runner))

    assert runner.walked("crapper") == [["src"]] * 3
    assert runner.walked("mutator") == [["src"]] * 2


def test_mutate_changed_mutates_only_the_changed_files_outside_the_agent_folders(tmp_path):
    python_project(git_project(tmp_path))
    agent_folders(tmp_path)
    write(tmp_path, "tests/test_app.py")
    runner = RecordingRunner()

    assert loop.mutate(session(tmp_path, runner), changed=True) == loop.SUCCESS

    assert runner.tool_runs("mutator") == [[str(tmp_path.resolve() / "src" / "app.py")]]


def test_mutate_changed_with_nothing_changed_runs_no_tool(tmp_path):
    git_project(tmp_path)
    write(tmp_path, ".agents/skills/quality-loop/tools/run.py")
    write(tmp_path, "README.md")
    said = []
    runner = RecordingRunner()

    assert loop.mutate(session(tmp_path, runner, said=said), changed=True) == loop.SUCCESS
    assert runner.commands == []
    assert said == ["No changed source file to mutate."]


def test_mutate_changed_outside_a_repository_fails_naming_git(tmp_path):
    python_project(tmp_path)
    said = []

    assert loop.mutate(session(tmp_path, RecordingRunner(), said=said), changed=True) == loop.FAILED
    assert said[0].startswith("mutate --changed reads git status, and git could not:")


def test_mutate_changed_runs_only_the_languages_with_a_changed_file(tmp_path):
    gradle_project(tmp_path)
    write(tmp_path, "pyproject.toml", "[tool.pytest.ini_options]\n")
    write(tmp_path, ".venv/bin/python")
    write(tmp_path, "src/app.py")
    git_project(tmp_path)
    subprocess.run(["git", "-C", str(tmp_path), "add", "src/main"], check=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "--quiet", "-m", "java"],
        check=True,
    )
    runner = RecordingRunner()

    loop.mutate(session(tmp_path, runner), changed=True)

    assert runner.tool_runs("mutator") == [[".py", str(tmp_path.resolve() / "src" / "app.py")]]


def test_a_tools_folder_the_cache_cannot_take_fails_before_any_tool(tmp_path, monkeypatch):
    python_project(tmp_path)

    def full(_tools, _host, _run, _say):
        raise OSError("[Errno 28] No space left on device")

    monkeypatch.setattr(environments, "ready_tools", full)
    said = []
    runner = RecordingRunner()

    assert loop.measure(session(tmp_path, runner, said=said)) == loop.FAILED
    assert runner.tool_runs("crapper") == []
    assert "Could not copy the tools into the cache folder: [Errno 28] No space left on device" in said


def test_the_end_of_a_measure_names_the_launcher_the_user_runs(tmp_path):
    python_project(tmp_path)
    said = []

    loop.measure(session(tmp_path, RecordingRunner(), said=said))

    assert "Scores are in .metrics/. Read the worst with: .agents/skills/quality-loop/tools/run summary" in said
