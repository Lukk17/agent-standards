"""Tests for the quality loop entry points: the launchers, run.py and the command line in quality_loop/cli.py."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.conftest import REPO_ROOT, SUBPROCESS_TIMEOUT_SECONDS
from tests.quality_loop_support import QUALITY_TOOLS, git_project

from quality_loop import cli, loop


def test_summary_reads_the_project_named_by_root(tmp_path, capsys):
    (tmp_path / ".metrics").mkdir()
    (tmp_path / ".metrics" / "crap.edn").write_text("{:entries []}\n", encoding="utf-8")

    code = cli.main(["summary", "--root", str(tmp_path)])

    assert code == loop.SUCCESS
    assert capsys.readouterr().out.startswith("CRAP (.metrics/crap.edn): 0 functions")


def test_the_tools_sit_in_the_quality_loop_skill_folder():
    assert cli.TOOLS_DIR == REPO_ROOT / ".agents" / "skills" / "quality-loop" / "tools"


def test_the_default_project_is_the_git_repository_of_the_current_folder(tmp_path):
    project = git_project(tmp_path / "project")
    inside = project / "src" / "deep"
    inside.mkdir(parents=True)

    assert cli.project_root(QUALITY_TOOLS, inside).resolve() == project.resolve()


def test_outside_a_repository_the_default_project_is_the_current_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    folder = tmp_path / "plain"
    folder.mkdir()

    assert cli.project_root(QUALITY_TOOLS, folder) == folder


def test_outside_a_repository_the_home_folder_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    home = tmp_path / "home"
    home.mkdir()

    with pytest.raises(cli.RootError, match="is your home folder and not in a git repository"):
        cli.project_root(QUALITY_TOOLS, home, home=home)


def test_outside_a_repository_a_file_system_root_is_refused(monkeypatch):
    monkeypatch.setattr(cli, "git_toplevel", lambda _folder: None)
    root = Path(Path.cwd().anchor)

    with pytest.raises(cli.RootError, match="is the root of the file system and not in a git repository"):
        cli.project_root(QUALITY_TOOLS, root, home=root / "nobody-home")


def test_a_refused_start_folder_exits_2_naming_root_before_anything_runs(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "git_toplevel", lambda _folder: None)
    monkeypatch.setattr(cli.Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli.loop, "measure", lambda _session: pytest.fail("measured the home folder"))

    assert cli.main(["measure"]) == 2
    assert capsys.readouterr().out == (
        f"quality-loop: {tmp_path.resolve()} is your home folder and not in a git repository. "
        "Start the run inside the project, or name it with --root PROJECT.\n"
    )


def test_a_home_folder_named_with_root_is_measured_as_asked(tmp_path, monkeypatch):
    monkeypatch.setattr(cli.Path, "home", staticmethod(lambda: tmp_path))
    measured = []
    monkeypatch.setattr(cli.loop, "measure", lambda session: measured.append(session.root) or 0)

    assert cli.main(["measure", "--root", str(tmp_path)]) == 0
    assert measured == [tmp_path.resolve()]


def test_without_git_the_default_project_is_the_current_folder(tmp_path, monkeypatch):
    def no_git(*_args, **_kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(cli.subprocess, "run", no_git)

    assert cli.project_root(QUALITY_TOOLS, tmp_path) == tmp_path


def test_a_copy_in_a_projects_old_metrics_folder_measures_that_project_from_anywhere(tmp_path):
    project = tmp_path / "project"
    elsewhere = git_project(tmp_path / "elsewhere")

    assert cli.project_root(project / ".metrics" / "tools", elsewhere) == project


@pytest.mark.parametrize("argv", [["summary", "--limit", "0"], ["mutate", "--everything"], []])
def test_a_usage_error_exits_2(argv):
    with pytest.raises(SystemExit) as raised:
        cli.main(argv)

    assert raised.value.code == 2


@pytest.mark.skipif(os.name == "nt", reason="the POSIX launcher")
def test_the_posix_launcher_starts_the_wrapper(tmp_path):
    launcher = QUALITY_TOOLS / "run"

    result = subprocess.run(
        [str(launcher), "summary", "--root", str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=SUBPROCESS_TIMEOUT_SECONDS,
        check=False,
    )

    assert (result.returncode, result.stderr) == (0, "")
    assert f"Run {launcher} measure." in result.stdout
    assert os.access(launcher, os.X_OK)


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX shell")
def test_the_posix_launcher_is_plain_sh():
    result = subprocess.run(["sh", "-n", str(QUALITY_TOOLS / "run")], capture_output=True, text=True, check=False)

    assert (result.returncode, result.stderr) == (0, "")


@pytest.mark.parametrize(("launcher", "eol"), [("run.cmd", "crlf"), ("run", "lf")])
@pytest.mark.parametrize("folder", [".agents/skills/quality-loop/tools", ".metrics/tools"])
def test_the_tools_folder_alone_sets_each_launchers_line_endings(tmp_path, launcher, eol, folder):
    """A consumer project has no .gitattributes of ours, so the tools folder must carry its own, where it sits now and
    where an older import put it."""
    shutil.copytree(QUALITY_TOOLS, tmp_path / folder, ignore=shutil.ignore_patterns(".venv", "__pycache__"))
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)

    result = subprocess.run(
        ["git", "-C", str(tmp_path), "check-attr", "eol", "--", f"{folder}/{launcher}"],
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == f"{folder}/{launcher}: eol: {eol}"


def test_the_windows_launcher_prefers_python_and_falls_back_to_the_py_launcher():
    text = (QUALITY_TOOLS / "run.cmd").read_text(encoding="utf-8")

    assert text.index('python "%QUALITY_LOOP_RUN%" %*') < text.index('py -3 "%QUALITY_LOOP_RUN%" %*')
    assert "exit /b %ERRORLEVEL%" in text


def test_run_py_is_runnable_by_path_from_any_folder(tmp_path):
    result = subprocess.run(
        [sys.executable, str(QUALITY_TOOLS / "run.py"), "summary", "--root", str(tmp_path), "--limit", "1"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=SUBPROCESS_TIMEOUT_SECONDS,
        check=False,
    )

    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(os.name == "nt", reason="the POSIX launcher")
@pytest.mark.parametrize("folder", [".agents/skills/quality-loop/tools", ".metrics/tools"])
def test_the_launcher_in_a_project_measures_that_project_from_a_subfolder_and_names_itself(tmp_path, folder):
    project = git_project(tmp_path / "project")
    shutil.copytree(QUALITY_TOOLS, project / folder, ignore=shutil.ignore_patterns(".venv", "__pycache__"))
    (project / ".metrics").mkdir(exist_ok=True)
    (project / ".metrics" / "dry.edn").write_text("{:candidates []}\n", encoding="utf-8")
    inside = project / "src"
    inside.mkdir()

    result = subprocess.run(
        [str(project / folder / "run"), "summary"], capture_output=True, text=True, cwd=inside, timeout=SUBPROCESS_TIMEOUT_SECONDS, check=False
    )

    assert (result.returncode, result.stderr) == (0, "")
    assert f"CRAP: no .metrics/crap.edn yet. Run {folder}/run measure." in result.stdout
    assert "Duplicates (.metrics/dry.edn): 0 pairs" in result.stdout
