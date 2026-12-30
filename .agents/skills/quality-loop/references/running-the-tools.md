# Running the tools

Contents:

- [The three commands](#the-three-commands)
- [Exit codes](#exit-codes)
- [The first run on a machine](#the-first-run-on-a-machine)
- [When the tools are missing](#when-the-tools-are-missing)
- [Windows](#windows)
- [What to commit](#what-to-commit)

How to run Robert C. Martin's crapper, dryer and mutator through the wrapper in this skill's `tools/` folder, and what each run leaves behind.

---

### The three commands

The wrapper is `tools/run` in this skill's folder, the one that holds its `SKILL.md`, and `tools/run.cmd` on Windows. Start it by its path from inside the project: it measures the git repository of the folder it starts in, or that folder outside a repository, and `--root <project>` names another. Outside a repository it refuses the home folder and a file system root, with exit 2, so start it inside the project or pass `--root`. It writes the scores to `.metrics/` at the project root and leaves out the folders agents read their own files from, `.agents`, `.claude`, `.opencode`, `.kilo`, `.codex` and `.github/agents`, so it never measures itself. In a project that holds the skill in `.agents/skills/quality-loop/tools`, on Linux and macOS:

```bash
.agents/skills/quality-loop/tools/run measure
```

```bash
.agents/skills/quality-loop/tools/run summary
```

```bash
.agents/skills/quality-loop/tools/run mutate --changed
```

On Windows, from PowerShell or cmd, call `run.cmd` instead:

```powershell
.agents\skills\quality-loop\tools\run.cmd measure
```

With the skill elsewhere, such as `.opencode/skills/quality-loop`, `~/.config/agents/skills/quality-loop` or the Claude Code plugin cache, put that folder's path in front of `tools/run` instead.

From Git Bash, which is the shell Claude Code's Bash tool runs on Windows, call the POSIX launcher, `.agents/skills/quality-loop/tools/run measure`, which hands the path to `run.py` through Git Bash's own path conversion. When it stops with exit 2 because only the `py` launcher is installed, go through `cmd` instead:

```bash
cmd //c .agents\\skills\\quality-loop\\tools\\run.cmd measure
```

A project imported before the tools moved into the skill keeps a copy in `.metrics/tools`. When this skill's `tools/run` is missing and `.metrics/tools/run` exists, run that one the same way. It measures the project that holds it, wherever it starts.

| Command | Use it for |
|---|---|
| `measure` | The first run and the last one: crapper and dryer over the whole project, then mutator on the coverage crapper wrote. Writes `.metrics/crap.edn`, `.metrics/dry.edn` and `.metrics/mutate/` |
| `mutate --changed` | Each fix round: mutator alone with fresh coverage, on the source files git reports as changed |
| `mutate` | mutator alone on every file. Once a snapshot exists it reruns the survivors and the functions whose text changed |
| `summary` | The worst entries of all three score files as plain text. `--limit N` sets how many per section, 10 by default |

---

### Exit codes

| Code | Meaning | What to do |
|---|---|---|
| 0 | The run finished | Read `summary`. Surviving mutants after `measure` are data, not an error |
| 1 | A tool or a setup step failed | Read the output above the last line: a failing baseline test, a build error, a missing coverage report, or no network for the first run |
| 2 | Usage error, or no Python 3.11 or newer | Fix the command, or install Python |
| 3 | `mutate` left a surviving mutant | Write the test that kills it |

A failing project test makes mutator stop with "Baseline failed". Fix the tests first, because no mutant can be judged against a red suite.

---

### The first run on a machine

The first run needs network access to PyPI and to GitHub releases. The wrapper copies the three tools into this user's cache folder, `~/.cache/agent-standards/quality-loop/` on Linux, `~/Library/Caches/agent-standards/quality-loop/` on macOS and `%LOCALAPPDATA%\agent-standards\quality-loop\` on Windows, and builds one virtual environment per tool there from the pinned `constraints.txt`, so it never writes into the skill's folder. The parsing library downloads its grammars, about 23 MB, into the machine's shared cache once. Later runs reuse both, and a newer Python or a newer copy of the tools builds a new one.

It also readies the project without asking:

- one `target/` line in the root `.gitignore`, because the tools write coverage data and mutation workers into `target/`, unless the project already ignores it
- a `.venv` beside a Python project that has none, with the project's requirements and the pinned `coverage` and `pytest`, because mutator otherwise runs the tests with its own interpreter, and a line for it in the root `.gitignore`, such as `.venv/` or `services/api/.venv/`, unless the project already ignores it
- `npm ci`, or `npm install` without a lockfile, when `node_modules` is missing
- for Gradle, a JaCoCo report block appended once to `build.gradle` or `build.gradle.kts`, which writes the XML where crapper and mutator read it. Commit that change on its own
- `@vitest/coverage-v8` at the project's Vitest version, when the tests run on Vitest and the project has no `coverage` script, installed with `npm install --no-save` against the project's lockfile, with `package.json` and the lockfile restored afterward
- the coverage tool another language needs, such as coverage.py or cargo-llvm-cov, which crapper installs itself

---

### When the tools are missing

This skill's `tools/run` missing means the skill was copied without its `tools/` folder. Get them before anything else, in this order:

1. A project that imports agent-standards with git takes the whole skill folder from its `agent-standards` remote, the tools included: `git checkout agent-standards/master -- .agents/skills/quality-loop`, with the project's own skills folder in place of `.agents/skills` when it keeps them elsewhere.
2. A project imported before the tools moved into the skill still holds them in `.metrics/tools`. Run `.metrics/tools/run` the same way until the project's update moves it to the new layout.
3. None of these works: stop and return the question to the caller. Never fetch the tools from anywhere else or write a substitute.

---

### Windows

The wrapper runs on Windows, and builds each tool's environment with `Scripts\python.exe`. Two things differ:

- mutator runs each mutant in a copy of the project built from symbolic links, and Windows lets an account create one only with Developer Mode on (Settings, System, For developers) or from a terminal started as administrator. The wrapper tries one first. When Windows refuses, it prints the Developer Mode fix, skips mutator and exits 1. Report that message to the caller as the fix, because a subagent cannot change the setting.
- The tools start `mvn`, `npm` and `npx` in a way Windows cannot run, so the wrapper passes its own Maven, npm and Python commands to the tools. A Python project tested from more than one folder gets no working mutator run on Windows, and the wrapper says so.

---

### What to commit

| Path | Commit it |
|---|---|
| `.metrics/crap.edn`, `.metrics/dry.edn`, `.metrics/mutate/` | Yes, from a `measure` run, so later reviews can cite them |
| The skill's `tools/` folder in a project that imports the skills with git | Yes, as the import delivered it, never edited |
| The JaCoCo block in a Gradle build file | Yes, in its own commit |
| The `target/` and `.venv/` lines the wrapper added to the root `.gitignore` | Yes, with the first scores |
| `target/` and the project `.venv` the wrapper created | Never. The ignore lines keep them out. The tools' own environments live in the user's cache folder, outside the project |
