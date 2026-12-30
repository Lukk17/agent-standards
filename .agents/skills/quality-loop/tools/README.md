# Quality tools

The three measuring tools of the quality loop, by Robert C. Martin (Uncle Bob), copied here unchanged so every project measures its code the same way. The method and the tools are his work. agent-standards only packages them.

---

### What is here

| Path | What it is | Author |
| --- | --- | --- |
| [crapper/](crapper/) | Scores every function by complexity and test coverage, the CRAP metric, into `.metrics/crap.edn`. Source: [github.com/unclebob/crapper](https://github.com/unclebob/crapper) | Robert C. Martin, 0BSD |
| [dryer/](dryer/) | Lists pairs of functions with the same structure into `.metrics/dry.edn`. Source: [github.com/unclebob/dryer](https://github.com/unclebob/dryer) | Robert C. Martin, 0BSD |
| [mutator/](mutator/) | Plants small bugs, runs the tests, and records every mutant the tests miss under `.metrics/mutate/`. Source: [github.com/unclebob/mutator](https://github.com/unclebob/mutator) | Robert C. Martin, 0BSD |
| [VERSIONS](VERSIONS) | The upstream repository and the pinned commit of each tool | agent-standards |
| [constraints.txt](constraints.txt) | The pinned Python library versions every tool environment is installed with | agent-standards |
| [.gitignore](.gitignore) | Keeps the `.venv`, caches and build metadata a tool's own launcher or test run leaves here out of git | agent-standards |
| [.gitattributes](.gitattributes) | Checks `run.cmd` out with CRLF and `run` with LF in any project, and marks the folder vendored for GitHub | agent-standards |
| [run](run), [run.cmd](run.cmd), [run.py](run.py), [quality_loop/](quality_loop/) | The wrapper that builds each tool's environment, readies the project and runs the tools | agent-standards |

Each tool keeps its own `LICENSE` file, the BSD Zero Clause License, Copyright Robert C. Martin.

---

### How to run

The `quality-loop` subagent runs these. This folder sits inside the `quality-loop` skill, wherever the skill is installed: `.agents/skills/quality-loop/tools` in a project, under `~/.config/agents/skills/quality-loop/tools` in a global install, or in the Claude Code plugin cache. Start `run` by its path from inside the project. It measures the git repository of the folder it is started in, or that folder outside a repository, and `--root <project>` names another. It leaves out the folders agents read their skills, subagents and settings from (`.agents`, `.claude`, `.opencode`, `.kilo`, `.codex` and `.github/agents`), so it never measures these tools. In a project with the skill in `.agents/skills/quality-loop/tools`, on Linux and macOS:

```bash
.agents/skills/quality-loop/tools/run measure
```

```bash
.agents/skills/quality-loop/tools/run summary
```

```bash
.agents/skills/quality-loop/tools/run mutate --changed
```

On Windows, from PowerShell or cmd:

```powershell
.agents\skills\quality-loop\tools\run.cmd measure
```

From Git Bash, the shell Claude Code's Bash tool uses on Windows, run `.agents/skills/quality-loop/tools/run measure`. With only the `py` launcher installed, `run` stops with exit 2, so go through `cmd`:

```bash
cmd //c .agents\\skills\\quality-loop\\tools\\run.cmd measure
```

A project imported before the tools moved here keeps a copy in `.metrics/tools`. That copy still runs, as `.metrics/tools/run`, and measures the project that holds it, until the project's update moves it to this layout, as [docs/AGENTS-UPDATE.md](https://github.com/Lukk17/agent-standards/blob/master/docs/AGENTS-UPDATE.md) shows.

| Command | What it does |
| --- | --- |
| `measure` | Runs crapper and dryer over the whole project and mutator on the coverage crapper wrote, and writes `.metrics/crap.edn`, `.metrics/dry.edn` and `.metrics/mutate/` |
| `mutate --changed` | Runs mutator alone, with fresh coverage, on the source files git reports as changed |
| `summary` | Prints the worst entries of the three score files as plain text. `--limit N` sets how many per section |

Exit status: 0 the run finished, 1 a tool or a setup step failed, 2 a usage error or no Python 3.11, 3 `mutate` left a surviving mutant.

The first run on a machine needs network access. It copies the three tools into this user's cache folder, `~/.cache/agent-standards/quality-loop/<digest>` on Linux (`$XDG_CACHE_HOME` when it is set), `~/Library/Caches/agent-standards/quality-loop/<digest>` on macOS and `%LOCALAPPDATA%\agent-standards\quality-loop\<digest>` on Windows, and builds a `.venv` for each there with the pinned [constraints.txt](constraints.txt), so nothing is written into this folder and every project with the same copy shares one build. A newer Python, a changed constraint or a changed tool file builds a new entry, and an entry no run used for 30 days is removed. The parsing library downloads about 23 MB of grammars into the machine's shared cache, once per machine. It also readies the project: a `target/` line in `.gitignore`, because the tools write their working files there, a `.venv` beside a Python project that has none, with its own `.gitignore` line, `npm ci` when `node_modules` is missing, and for Gradle a JaCoCo report block appended to `build.gradle` or `build.gradle.kts` once.

---

### What the wrapper fixes

| Problem in running the tools | What the wrapper does |
| --- | --- |
| Each tool's launcher is a POSIX `sh` script that installs loose library versions | Builds each environment itself with the pinned versions, `Scripts\python.exe` on Windows and `bin/python` elsewhere, and starts each tool as `python -m <tool>` |
| Neither crapper nor mutator knows Gradle | Adds the JaCoCo report block and passes `gradle --no-daemon test jacocoTestReport` and `gradle --no-daemon -q --offline --rerun-tasks test`, through `gradlew` when the project has one |
| A Gradle daemon started by a mutant's build outlives it and keeps writing into the worker folder mutator then deletes, which crashes mutator with "Directory not empty" | Passes `--no-daemon` to every Gradle command it builds, on every system |
| A Java mutant whose fresh worker compiles from scratch can outrun ten times an up-to-date baseline, and count as killed | Passes `--rerun-tasks` to Gradle and `--timeout-factor 30` for Java |
| A failed coverage command makes crapper score every function at 0% without failing | Removes stale reports first, and fails the run when no new report was written |
| crapper installs Vitest's coverage provider with `npm install --no-package-lock`, which resolves the whole tree from the registry again, and npm 10 stops in that resolution with "Cannot read properties of null (reading 'edgesOut')" once a newer Vitest is published than the one the project pins ([npm/cli#9787](https://github.com/npm/cli/issues/9787)) | Installs `@vitest/coverage-v8` at the project's Vitest version with `npm install --no-save` against the project's lockfile before crapper runs, on every system, and restores `package.json` and the lockfile |
| A partial crapper run replaces `.metrics/crap.edn` with a subset | Runs crapper in full every time, never with `--changed` |
| The tools skip only their own list of folders, so they would measure these tools and the agents' own folders | Hands every tool the project's folders and source files with `--source-root`, leaving out `.agents`, `.claude`, `.opencode`, `.kilo`, `.codex` and `.github/agents`, and gives `mutate --changed` the changed source files outside them |
| A run started outside a git repository in the home folder or at a file system root would walk all of it, and write `.gitignore` and a `.venv` there | Stops with exit 2 and names `--root` before anything runs. A plain project folder outside git is still measured |
| Two first runs at once would copy and build into the same cache entry, and one could delete the other's work | Holds the entry's lock file, `<entry>.lock`, while it copies and builds, never replaces an entry another run finished first, and prunes only an entry no run holds |
| The cache entry's path is predictable, so a cache folder someone else can write to could hand a run changed tools | On Linux and macOS creates the cache folder for the user alone and refuses one another user owns or others can write to, naming the `chmod 700` that fixes it |
| mutator runs Python tests with its own interpreter when the project has no `.venv` | Creates the project's `.venv` with the pinned `coverage` and `pytest`, and adds it to the root `.gitignore` unless git already ignores it |
| On Windows the tools start `mvn`, `npm` and `npx` without a shell, which cannot run `mvn.cmd` or `npm.cmd`, and look for the project's Python only under `.venv/bin` | Passes the Maven, npm and Python commands through `--coverage-command` and `--test-command`, which run in a shell |
| On Windows mutator stops a timed-out mutant with `os.killpg` and `signal.SIGKILL`, which Python offers on Unix only | Starts mutator through [quality_loop/mutator_windows.py](quality_loop/mutator_windows.py), which kills the process tree with `taskkill` instead |

---

### Windows

mutator runs every mutant in a copy of the project built from symbolic links, and Windows lets an account create one only with Developer Mode on or from a terminal started as administrator: an unelevated process may create one only once "[Developer Mode](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-createsymboliclinkw) must first be enabled on the machine". The wrapper tries one first and, when Windows refuses, prints the fix, skips mutator and exits 1. Turn on Developer Mode in Settings, System, For developers, then open a new terminal. The GitHub Windows runner the agent-standards checks use runs as an elevated administrator, so it needs neither.

The agent-standards checks run Python and Java with Gradle on Windows. Maven, TypeScript and JavaScript take the wrapper's shell commands and Go and Rust ship real executables, but none of them is checked on Windows, and Clojure needs a `clj` executable on `PATH`. On Windows a Python project tested from more than one folder gets no working mutator run, and the wrapper says so.

---

### If your linters see it

This folder holds about 15,700 lines of Python, Robert C. Martin's and the wrapper's, written to their own style rather than your project's. [.gitattributes](.gitattributes) marks every file here `linguist-vendored`, which keeps it out of GitHub's language statistics, but a linter or a scanner pointed at the whole project still reads it. Leave it out in each tool's own setting:

| Tool | Setting | Source |
| --- | --- | --- |
| Ruff | `extend-exclude = [".agents/skills/quality-loop/tools"]` under `[tool.ruff]` | [extend-exclude](https://docs.astral.sh/ruff/settings/#extend-exclude) |
| Black | `extend-exclude = '^/\.agents/skills/quality-loop/tools/'` under `[tool.black]` | [--extend-exclude](https://black.readthedocs.io/en/stable/usage_and_configuration/the_basics.html#extend-exclude) |
| mypy | `exclude = ['^\.agents/skills/quality-loop/tools/']` under `[tool.mypy]` | [exclude](https://mypy.readthedocs.io/en/stable/config_file.html#confval-exclude) |
| CodeQL | `paths-ignore: [.agents/skills/quality-loop/tools]` in the code scanning configuration file | [Specifying directories to scan](https://docs.github.com/en/code-security/code-scanning/creating-an-advanced-setup-for-code-scanning/customizing-your-advanced-setup-for-code-scanning#specifying-directories-to-scan) |

mypy already skips a folder whose name starts with a dot when it walks a directory, so its `exclude` matters only when its `files` setting or its command line names `.agents`. CodeQL honours `paths-ignore` for Python, JavaScript and TypeScript, and for a compiled language only when it analyses without building.

---

### Why the code is copied unchanged

Fixes for running his tools in a project belong in the agent-standards wrapper beside them, never in his code. That keeps every update a plain copy of a newer commit, with no patch to carry forward and nothing to merge.

---

### How to update

Never edit anything under [crapper/](crapper/), [dryer/](dryer/) or [mutator/](mutator/) by hand. In agent-standards, the maintainer script `tools/update_quality_tools.py` copies a newer pinned commit of each repository, rewrites [VERSIONS](VERSIONS) and [constraints.txt](constraints.txt), and runs the checks. A project that imported agent-standards takes the new copy with its normal update, which removes the three tool folders and checks the skill out again, so a file upstream deleted goes too. A new copy raises the `quality-loop` skill's version, because the tools ship inside that skill's plugin. The script replaces only the three tool folders and keeps every other file here.
