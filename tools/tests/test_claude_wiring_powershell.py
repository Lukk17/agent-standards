"""Tests for the interpreter pick of the PowerShell part of every Claude Code hook command.

Claude Code runs each hook plugin's command in PowerShell on Windows when Git Bash is not installed, and the PowerShell
part of the command picks the first python3, python, then py at an absolute PATH folder that starts and is 3.9 or
newer, and starts no other Python once one passed (docs/hooks-contract.md, "Claude Code on Windows"). The cases run
the rendered gate handler in every PowerShell installed, with stub interpreters: a Windows Store alias, a Python older
than the floor, none at all, only `py`, a second good Python that records whether it started, and one a relative PATH
entry reaches. On Windows PowerShell finds a stub interpreter as a .cmd file and runs it through cmd.exe, so each stub
has a .cmd form there.
"""

import base64
import json
import os
import pathlib
import shutil
import sys

import pytest

from tests import claude_wiring_support as wiring
from tests.conftest import HOOK_PYTHON, SUBPROCESS_TIMEOUT_SECONDS, hook_python_as
from tests.process_tree import run_bounded

GATE_SCRIPT = "preflight_gate.py"

ON_WINDOWS = sys.platform == "win32"
PYTHON_NAMES = ("python3", "python", "py")
RELATIVE_EXECUTABLE = base64.b64encode(b"bin/python3").decode()
MISSING_EXECUTABLE = base64.b64encode(("C:/no/such/python.exe" if ON_WINDOWS else "/no/such/python3").encode()).decode()
WINDOWS_STUBS = {
    "alias": "@echo Python was not found; run without arguments to install from the Microsoft Store.\r\n@exit /b 9009\r\n",
    "old": '@if "%~3"=="-c" exit /b 1\r\n@echo ran>>"%OLD_OUT%"\r\n',
    "planted": '@echo ran>>"%OLD_OUT%"\r\n',
    "second": f'@echo ran>>"%SECOND_OUT%"\r\n@"{HOOK_PYTHON}" %*\r\n',
    "shim": f'@if "%~3"=="-c" goto probe\r\n@echo ran>>"%OLD_OUT%"\r\n@exit /b 0\r\n:probe\r\n@"{HOOK_PYTHON}" %*\r\n',
    "relative": f'@if "%~3"=="-c" goto probe\r\n@echo ran>>"%OLD_OUT%"\r\n@exit /b 0\r\n:probe\r\n@echo {RELATIVE_EXECUTABLE}\r\n',
    "missing": f'@if "%~3"=="-c" goto probe\r\n@echo ran>>"%OLD_OUT%"\r\n@exit /b 0\r\n:probe\r\n@echo {MISSING_EXECUTABLE}\r\n',
}
POSIX_STUBS = {
    "alias": wiring.STORE_ALIAS,
    "old": wiring.TOO_OLD,
    "planted": wiring.PLANTED,
    "second": f'#!/bin/sh\necho ran >> "$SECOND_OUT"\nexec "{HOOK_PYTHON}" "$@"\n',
    "shim": f'#!/bin/sh\ncase $* in *version_info*) exec "{HOOK_PYTHON}" "$@" ;; esac\necho ran >> "$OLD_OUT"\n',
    "relative": f'#!/bin/sh\ncase $* in *version_info*) echo {RELATIVE_EXECUTABLE}; exit 0 ;; esac\necho ran >> "$OLD_OUT"\n',
    "missing": f'#!/bin/sh\ncase $* in *version_info*) echo {MISSING_EXECUTABLE}; exit 0 ;; esac\necho ran >> "$OLD_OUT"\n',
}


def powershell_interpreter(folder: pathlib.Path, name: str, kind: str) -> None:
    """Put one stub interpreter of the given kind at folder under name: "real", "alias", "old", "planted", "second",
    a real one that records that it started, "shim", which passes the probe as the real one and records a run of a
    script without starting it, or "relative" and "missing", which pass the probe naming a relative or a missing
    interpreter and record a run of a script."""
    folder.mkdir(parents=True, exist_ok=True)
    if ON_WINDOWS:
        text = f'@"{HOOK_PYTHON}" %*\r\n' if kind == "real" else WINDOWS_STUBS[kind]
        (folder / f"{name}.cmd").write_bytes(text.encode("utf-8"))
    elif kind == "real":
        hook_python_as(folder / name)
    else:
        stub = folder / name
        stub.write_text(POSIX_STUBS[kind], encoding="utf-8")
        stub.chmod(0o755)


def holds_a_python(folder: str) -> bool:
    """Whether a PATH folder holds an interpreter either pick could try, under any name and extension Windows runs."""
    return any(os.path.lexists(pathlib.Path(folder) / f"{name}{extension}") for name in PYTHON_NAMES for extension in ("", ".exe", ".cmd", ".bat"))


def gate_in_powershell(
    tmp_path, powershell: str, interpreters: dict[str, str], *, before: tuple[str, ...] = (), behind: dict[str, str] | None = None
) -> tuple[object, pathlib.Path]:
    """Run the rendered gate handler in PowerShell on a main-thread source edit, with PATH holding only the given interpreters.

    interpreters maps a name of PYTHON_NAMES to its kind. `before` lists PATH entries put ahead of them, and `behind`
    maps names to kinds in a second folder right after them. Every other PATH folder that holds a Python of its own is
    left out, so only these interpreters can be picked. PowerShell starts in the project, so a relative PATH entry
    resolves there. A "second" stub records its start in tmp_path / "second-ran".
    """
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    folders = []
    for name_of_folder, wanted in (("bin", interpreters), ("behind", behind)):
        if wanted is None:
            continue
        folder = tmp_path / name_of_folder
        folder.mkdir(exist_ok=True)
        for name, kind in wanted.items():
            powershell_interpreter(folder, name, kind)
        folders.append(str(folder))
    system = os.pathsep.join(entry for entry in os.environ["PATH"].split(os.pathsep) if entry and not holds_a_python(entry))
    handler = wiring.wired("PreToolUse", GATE_SCRIPT)[0]
    path = os.pathsep.join([*before, *folders, system])
    records = {"OLD_OUT": str(tmp_path / "old-ran"), "SECOND_OUT": str(tmp_path / "second-ran")}
    environment = wiring.hook_environment(handler, project, {**os.environ, "PATH": path, **records})
    payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Edit", "tool_input": {"file_path": "src/app.py"}, "cwd": str(project)})

    result = run_bounded(wiring.powershell_argv(powershell, handler.command), input=payload, capture_output=True, text=True, encoding="utf-8", env=environment, cwd=project, timeout=SUBPROCESS_TIMEOUT_SECONDS)

    return result, tmp_path / "old-ran"


@pytest.mark.skipif(not wiring.POWERSHELLS, reason="no PowerShell on this machine")
@pytest.mark.parametrize("powershell", wiring.POWERSHELLS, ids=lambda path: pathlib.Path(path).stem)
@pytest.mark.parametrize(
    "interpreters",
    [
        {"python3": "alias", "python": "real"},
        {"python3": "old", "python": "real"},
        {"python": "real"},
        {"py": "real"},
        {"python3": "alias", "python": "old", "py": "real"},
    ],
    ids=["store-alias-python3", "too-old-python3", "python-only", "py-only", "py-behind-an-alias-and-an-old-python"],
)
def test_in_powershell_the_gate_handler_runs_on_the_first_python_that_starts_and_is_new_enough(tmp_path, powershell, interpreters):
    # When the rendered gate handler decides a main-thread source edit in PowerShell
    result, old_ran = gate_in_powershell(tmp_path, powershell, interpreters)

    # Then a working Python ran the gate, which denied the edit, and an older one never ran the script
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny", result.stdout
    assert not old_ran.exists()


@pytest.mark.skipif(not wiring.POWERSHELLS, reason="no PowerShell on this machine")
@pytest.mark.parametrize("powershell", wiring.POWERSHELLS, ids=lambda path: pathlib.Path(path).stem)
@pytest.mark.parametrize(
    "interpreters",
    [{"python3": "alias", "python": "alias", "py": "alias"}, {"python3": "old", "py": "old"}, {}],
    ids=["only-aliases", "only-too-old", "none"],
)
def test_in_powershell_the_gate_handler_allows_quietly_when_no_python_is_usable(tmp_path, powershell, interpreters):
    # When the rendered gate handler runs in PowerShell with no usable Python on PATH
    result, old_ran = gate_in_powershell(tmp_path, powershell, interpreters)

    # Then it exits 0 with no decision, so the call goes ahead
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert not old_ran.exists()


@pytest.mark.skipif(not wiring.POWERSHELLS, reason="no PowerShell on this machine")
@pytest.mark.parametrize("powershell", wiring.POWERSHELLS, ids=lambda path: pathlib.Path(path).stem)
@pytest.mark.parametrize("entry", [".", "", "tools"], ids=["dot", "empty", "relative"])
def test_in_powershell_the_gate_handler_never_runs_a_python3_a_relative_path_entry_finds_in_the_project(tmp_path, powershell, entry):
    # Given a python3 planted in the project, which PowerShell starts in, and a relative PATH entry that reaches it
    powershell_interpreter(tmp_path / "project" / entry, "python3", "planted")

    # When the rendered gate handler decides a main-thread source edit with the relative entry first on PATH
    result, planted_ran = gate_in_powershell(tmp_path, powershell, {"python": "real"}, before=(entry,))

    # Then the real python ran the gate and the planted python3 never started
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny", result.stdout
    assert not planted_ran.exists()


@pytest.mark.skipif(not ON_WINDOWS, reason="a drive-relative and a current-drive PATH entry exist on Windows only")
@pytest.mark.parametrize("powershell", wiring.POWERSHELLS, ids=lambda path: pathlib.Path(path).stem)
@pytest.mark.parametrize("form", ["drive-relative", "current-drive"])
def test_in_powershell_the_gate_handler_never_runs_a_python3_a_windows_entry_without_drive_and_separator_finds(tmp_path, powershell, form):
    # Given a python3 planted in the project's tools folder, reached by "C:tools" or by "\...\project\tools"
    tools = tmp_path / "project" / "tools"
    powershell_interpreter(tools, "python3", "planted")
    entry = f"{tools.drive}tools" if form == "drive-relative" else str(tools)[len(tools.drive):]

    # When the rendered gate handler decides a main-thread source edit with that entry first on PATH
    result, planted_ran = gate_in_powershell(tmp_path, powershell, {"python": "real"}, before=(entry,))

    # Then the real python ran the gate and the planted python3 never started
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny", result.stdout
    assert not planted_ran.exists()


@pytest.mark.skipif(not wiring.POWERSHELLS, reason="no PowerShell on this machine")
@pytest.mark.parametrize("powershell", wiring.POWERSHELLS, ids=lambda path: pathlib.Path(path).stem)
@pytest.mark.parametrize(
    ("interpreters", "behind"),
    [({"python3": "real", "python": "second", "py": "second"}, None), ({"python3": "real"}, {"python3": "second"})],
    ids=["python-and-py-behind-python3", "python3-in-a-later-folder"],
)
def test_in_powershell_the_pick_starts_no_python_after_the_first_good_one(tmp_path, powershell, interpreters, behind):
    # Given a good python3 first on PATH, and good Pythons after it that record whether they started
    # When the rendered gate handler decides a main-thread source edit in PowerShell
    result, _old_ran = gate_in_powershell(tmp_path, powershell, interpreters, behind=behind)

    # Then the first python3 ran the gate, which denied the edit, and no Python after it was started, not even to probe
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny", result.stdout
    assert not (tmp_path / "second-ran").exists()


@pytest.mark.skipif(not wiring.POWERSHELLS, reason="no PowerShell on this machine")
@pytest.mark.parametrize("powershell", wiring.POWERSHELLS, ids=lambda path: pathlib.Path(path).stem)
@pytest.mark.parametrize("kind", ["shim", "relative", "missing"])
def test_in_powershell_the_hook_runs_on_the_interpreter_the_probe_named_and_never_on_the_name_it_found(tmp_path, powershell, kind):
    # Given a python3 that passes the probe but would only record a run of the hook's script, naming the real
    # interpreter, a relative one or one that does not exist, and a real python after it
    # When the rendered gate handler decides a main-thread source edit in PowerShell
    result, ran = gate_in_powershell(tmp_path, powershell, {"python3": kind, "python": "real"})

    # Then the gate ran on an absolute interpreter that exists, the real one, and the python3 never ran the script
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny", result.stdout
    assert not ran.exists()


REAL_PY = shutil.which("py") if ON_WINDOWS else None


@pytest.mark.skipif(REAL_PY is None, reason="no py launcher on this machine")
@pytest.mark.parametrize("powershell", wiring.POWERSHELLS, ids=lambda path: pathlib.Path(path).stem)
@pytest.mark.parametrize("later", [None, "old"], ids=["py-only", "py-and-a-later-python3-that-fails-the-probe"])
def test_in_powershell_the_gate_handler_runs_on_the_python_the_real_py_launcher_names(tmp_path, powershell, later):
    # Given the py launcher the python.org installer puts on PATH, no other folder that holds a Python, and with
    # "old" a python3 in a later folder that fails the probe and records any run of a script
    probe = run_bounded([REAL_PY, "-S", "-E", "-c", "import sys; sys.exit(sys.version_info < (3, 9))"], capture_output=True, timeout=SUBPROCESS_TIMEOUT_SECONDS)
    if probe.returncode != 0:
        pytest.skip("the py launcher here starts no Python 3.9 or newer")
    project = tmp_path / "project"
    project.mkdir()
    system = [entry for entry in os.environ["PATH"].split(os.pathsep) if entry and not holds_a_python(entry)]
    later_folder = tmp_path / "later"
    if later:
        powershell_interpreter(later_folder, "python3", later)
    handler = wiring.wired("PreToolUse", GATE_SCRIPT)[0]
    path = os.pathsep.join([os.path.dirname(REAL_PY), *system, *([str(later_folder)] if later else [])])
    environment = wiring.hook_environment(handler, project, {**os.environ, "PATH": path, "OLD_OUT": str(tmp_path / "old-ran")})
    payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Edit", "tool_input": {"file_path": "src/app.py"}, "cwd": str(project)})

    # When the rendered gate handler decides a main-thread source edit in PowerShell
    result = run_bounded(wiring.powershell_argv(powershell, handler.command), input=payload, capture_output=True, text=True, encoding="utf-8", env=environment, cwd=project, timeout=SUBPROCESS_TIMEOUT_SECONDS)

    # Then the Python py names ran the gate, which denied the edit, and the later python3 never ran the script
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny", result.stdout
    assert not (tmp_path / "old-ran").exists()
